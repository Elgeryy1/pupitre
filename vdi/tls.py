"""HTTPS del portal: con un certificado dado o con una autoridad propia guardada en la carpeta de datos."""
import datetime, hashlib, ipaddress, logging, os, pathlib, re, socket, ssl

log = logging.getLogger("vdi")
DIA = datetime.timedelta(days=1)


def escribir(ruta, contenido, modo=0o600):
    """Sustituye el archivo de golpe y sin que nadie más llegue a leerlo."""
    tmp = ruta.with_name(ruta.name + ".nuevo")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modo), "wb") as f:
        f.write(contenido)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def separar(nombres):
    """(nombres DNS, direcciones IP) sin repetir. Error si alguno no vale para un certificado."""
    dns, ips = [], []
    for n in nombres:
        n = n.strip().lower().rstrip(".")
        if not n:
            continue
        try:
            ips.append(ipaddress.ip_address(n))
        except ValueError:
            if len(n) > 250 or not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*", n):
                raise ValueError(f"«{n}» no sirve como nombre del servidor")
            dns.append(n)
    return list(dict.fromkeys(dns)), list(dict.fromkeys(ips))


class Propia:
    """Autoridad del centro. Solo puede firmar para los nombres de este servidor: aunque le roben la clave, no sirve para suplantar otras webs."""
    def __init__(self, carpeta, nombres):
        self.d = pathlib.Path(carpeta)
        self.d.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.dns, self.ips = separar(nombres)
        if not self.dns:
            self.dns = separar([socket.gethostname().split(".")[0] or "pupitre"])[0]

    def ruta(self, n):
        return self.d / n

    def _cert(self, n):
        from cryptography import x509
        try:
            return x509.load_pem_x509_certificate(self.ruta(n).read_bytes())
        except (OSError, ValueError):
            return None

    def _guardar(self, n, clave, cert):
        from cryptography.hazmat.primitives import serialization as s
        # Clave y certificado en un solo archivo: nunca quedan descabalados si se corta a medias.
        escribir(self.ruta(n + ".pem"), clave.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()) + cert.public_bytes(s.Encoding.PEM))

    def permitidos(self, raiz):
        from cryptography import x509
        try:
            zonas = raiz.extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees or []
        except x509.ExtensionNotFound:
            return False
        valores = [z.value for z in zonas]
        return all(n in valores for n in self.dns) and all(ipaddress.ip_network(i) in valores for i in self.ips)

    def _raiz(self, ahora):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        clave = ec.generate_private_key(ec.SECP256R1())
        nombre = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, f"Pupitre de {self.dns[0]} {ahora:%Y-%m-%d}"[:64])])
        vacias = [] if self.ips else [x509.IPAddress(ipaddress.ip_network(x)) for x in ("0.0.0.0/0", "::/0")]
        cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre).public_key(clave.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(ahora - DIA).not_valid_after(ahora + 3650 * DIA)
                .add_extension(x509.BasicConstraints(True, 0), True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
                .add_extension(x509.NameConstraints([x509.DNSName(n) for n in self.dns] + [x509.IPAddress(ipaddress.ip_network(i)) for i in self.ips], vacias or None), True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False).sign(clave, hashes.SHA256()))
        self._guardar("raiz", clave, cert)
        return cert

    def poner_al_dia(self):
        """Crea o renueva lo que haga falta. Devuelve True si ha cambiado algo."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        ahora, cambio = datetime.datetime.now(datetime.UTC).replace(microsecond=0), False
        raiz = self._cert("raiz.pem")
        if not raiz or raiz.not_valid_after_utc < ahora + 60 * DIA or not self.permitidos(raiz):
            if raiz:
                log.warning("Autoridad propia nueva: hay que volver a instalar su raíz en los equipos.")
            raiz, cambio = self._raiz(ahora), True
        serv = self._cert("servidor.pem")
        sans = [x509.DNSName(n) for n in self.dns] + [x509.IPAddress(i) for i in self.ips]
        vale = (not cambio and serv and serv.issuer == raiz.subject and serv.not_valid_after_utc > ahora + 30 * DIA
                and list(serv.extensions.get_extension_for_class(x509.SubjectAlternativeName).value) == sans)
        if vale:
            return False
        firma = serialization.load_pem_private_key(self.ruta("raiz.pem").read_bytes(), None)
        clave = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, self.dns[0][:64])])).issuer_name(raiz.subject)
                .public_key(clave.public_key()).serial_number(x509.random_serial_number()).not_valid_before(ahora - DIA)
                .not_valid_after(min(ahora + 397 * DIA, raiz.not_valid_after_utc))
                .add_extension(x509.BasicConstraints(False, None), True)
                .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
                .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), False)
                .add_extension(x509.SubjectAlternativeName(sans), False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(raiz.public_key()), False).sign(firma, hashes.SHA256()))
        self._guardar("servidor", clave, cert)
        return True


class Tls:
    def __init__(self, cert, clave, propia=None, hsts=False):
        self.cert, self.clave, self.propia, self.hsts = pathlib.Path(cert), pathlib.Path(clave), propia, hsts
        if propia:
            propia.poner_al_dia()
        elif self.clave.stat().st_mode & 0o077:
            log.warning("Otras cuentas del servidor pueden leer la clave del certificado (%s).", self.clave)
        self.ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self.ctx.set_alpn_protocols(["http/1.1"])
        self._cargar()

    def _cargar(self):
        # Primero en uno de usar y tirar: si la pareja no casa, cargarla dejaría al portal sin el certificado que tenía.
        ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(self.cert, self.clave)
        self.ctx.load_cert_chain(self.cert, self.clave)
        self.visto = self.cert.stat().st_mtime_ns

    def renovar(self):
        """Se llama a diario: renueva el propio o vuelve a leer el dado si lo han cambiado. Las conexiones abiertas siguen."""
        if (self.propia and self.propia.poner_al_dia()) or self.cert.stat().st_mtime_ns != self.visto:
            self._cargar()
            log.info("certificado del portal actualizado")

    def raiz(self):
        """La autoridad propia en DER, lista para instalar en un equipo."""
        if not self.propia:
            return None
        from cryptography.hazmat.primitives.serialization import Encoding
        return self.propia._cert("raiz.pem").public_bytes(Encoding.DER)

    def ficha(self):
        from cryptography import x509
        c = x509.load_pem_x509_certificates(self.cert.read_bytes())[0]
        try:
            nombres = [str(x.value) for x in c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value]
        except x509.ExtensionNotFound:
            nombres = []
        der = self.raiz()
        h = der and hashlib.sha256(der).hexdigest().upper()
        return {"propia": bool(self.propia), "nombres": nombres, "caduca": c.not_valid_after_utc.timestamp(), "hsts": self.hsts,
                "raiz": h and ":".join(h[i:i + 2] for i in range(0, 64, 2))}


def desde_entorno(e, datos, escucha=""):
    """VDI_CERT y VDI_CLAVE_CERT, o VDI_TLS=propio con VDI_NOMBRES. Sin nada de eso, None: el portal va sin cifrar."""
    cert, clave, modo, hsts = e("VDI_CERT"), e("VDI_CLAVE_CERT"), e("VDI_TLS", ""), e("VDI_HSTS")
    if modo not in ("", "no", "propio"):
        raise SystemExit("VDI_TLS solo admite «propio» o «no»")
    if bool(cert) != bool(clave):
        raise SystemExit("VDI_CERT y VDI_CLAVE_CERT van juntas")
    if cert:
        return Tls(cert, clave, hsts=hsts != "0")
    if modo == "propio":
        nombres = [n for n in e("VDI_NOMBRES", "").split(",") if n.strip()] or [socket.gethostname(), escucha]
        nombres = [n for n in nombres if n not in ("", "0.0.0.0", "::")]
        p = Propia(pathlib.Path(datos) / "tls", nombres)
        # Con autoridad propia, HSTS solo si se pide: obligaría a los equipos aunque se volviera atrás.
        return Tls(p.ruta("servidor.pem"), p.ruta("servidor.pem"), p, hsts == "1")
    return None
