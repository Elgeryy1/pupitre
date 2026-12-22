"""LTI 1.3 Advantage: el protocolo con el que Moodle y otras aulas virtuales abren Pupitre. Aquí no se toca la base de datos.
Normas de 1EdTech: Core 1.3, Security 1.0, Deep Linking 2.0, Assignment and Grade Services 2.0 y Names and Role Provisioning 2.0."""
import hashlib, ipaddress, json, logging, re, secrets, socket, time, urllib.parse
import aiohttp
from .almacen import Problema
from .externos import Oidc, contexto, direccion_segura, en_casa

log = logging.getLogger("vdi")
CLAIM, DL = "https://purl.imsglobal.org/spec/lti/claim/", "https://purl.imsglobal.org/spec/lti-dl/claim/"
NOTAS, LISTA = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint", "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroleservice"
VER_NOTAS, PONER_NOTAS, VER_LISTA = ("https://purl.imsglobal.org/spec/lti-" + x for x in ("ags/scope/result.readonly", "ags/scope/score", "nrps/scope/contextmembership.readonly"))
PAPEL = "http://purl.imsglobal.org/vocab/lis/v2/membership#"
RECURSO, ELEGIR = "LtiResourceLinkRequest", "LtiDeepLinkingRequest"
TOPE = 2**20


class Despues(Exception):
    """Ahora no se ha podido, pero repetirlo puede funcionar."""


# Direcciones --------------------------------------------------------------------------------------------------------
def vedada(ip):
    """Direcciones a las que un aula virtual nunca responde: este equipo, las de enlace local (metadatos de la nube) y las que no son de nadie. Las privadas sí valen: el Moodle del centro suele estar en una."""
    try:
        ip = ipaddress.ip_address(str(ip).partition("%")[0])
    except ValueError:
        return True
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved


class Resolutor(aiohttp.ThreadedResolver):
    """Se mira la dirección que se va a usar, no la que tenía el nombre al darlo de alta."""
    async def resolve(self, host, port=0, family=socket.AF_INET):
        l = await super().resolve(host, port, family)
        if not en_casa(host):
            l = [x for x in l if not vedada(x["host"])]
        if not l:
            raise OSError(f"{host} no lleva a una dirección permitida")
        return l


def destino(url, que):
    """https, o http solo hacia este mismo equipo, y nunca a una dirección vedada."""
    nodo = urllib.parse.urlsplit(direccion_segura(url, que)).hostname
    try:
        ipaddress.ip_address(nodo)
    except ValueError:
        return url
    if vedada(nodo) and not en_casa(nodo):
        raise Problema(f"{que} no lleva a un aula virtual.")
    return url


def origen(url):
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.hostname}:{u.port or (443 if u.scheme == 'https' else 80)}".lower()


async def pedir(metodo, url, ca="", tope=TOPE, **x):
    """(estado, cabeceras, texto). Sin redirecciones ni intermediarios del entorno: podrían llevar la petición a otro sitio."""
    donde = urllib.parse.urlsplit(destino(url, "La dirección")).hostname
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12), trust_env=False, connector=aiohttp.TCPConnector(resolver=Resolutor()), cookie_jar=aiohttp.DummyCookieJar()) as s:
            async with s.request(metodo, url, allow_redirects=False, ssl=contexto(ca) if url.startswith("https") else True, **x) as r:
                dato = b""
                while len(dato) <= tope and (mas := await r.content.read(65536)):
                    dato += mas
                if len(dato) > tope:
                    raise Despues("respuesta demasiado grande")
                return r.status, r.headers, dato.decode("utf-8", "replace")
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
        log.warning("%s: %s", donde, type(err).__name__)
        raise Despues("no se puede hablar con el aula virtual") from err


def objeto(texto):
    try:
        d = json.loads(texto)
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {}


# Claves -------------------------------------------------------------------------------------------------------------
def claves_pegadas(texto):
    """Lo que se copia de la página de claves de la plataforma, o una clave pública PEM. Devuelve claves públicas RSA en formato JWK."""
    import jwt
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import rsa
    texto, no = texto.strip() if isinstance(texto, str) else "", Problema("Pega el contenido de la página de claves de la plataforma, o su clave pública RSA (empieza por «-----BEGIN PUBLIC KEY-----»).")
    if len(texto) > 50000 or "PRIVATE" in texto:
        raise Problema("Eso es una clave privada. Pupitre solo necesita la pública." if "PRIVATE" in texto else str(no))
    res = []
    try:
        for x in objeto(texto).get("keys") or [] if texto.startswith("{") else [json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(s.load_pem_public_key(texto.encode())))]:
            if x.get("kty") != "RSA" or x.get("use") not in (None, "sig"):
                continue
            k = jwt.PyJWK(x, algorithm="RS256").key
            if isinstance(k, rsa.RSAPublicKey) and k.key_size >= 2048:
                res.append({c: x[c] for c in ("kty", "n", "e", "kid") if isinstance(x.get(c), str)})
    except Exception:
        raise no
    if not 1 <= len(res) <= 20:
        raise no
    return res


def par():
    """Clave privada con la que firma Pupitre, en PEM."""
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(65537, 2048)
    return k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode()


class Firma:
    def __init__(self, pem):
        import jwt
        from cryptography.hazmat.primitives import serialization as s
        self.k = s.load_pem_private_key(pem.encode(), None)
        self.publica = self.k.public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo).decode()
        self.jwk = {c: v for c, v in json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.k.public_key())).items() if c in ("kty", "n", "e")}
        self.jwk |= {"use": "sig", "alg": "RS256", "kid": hashlib.sha256(json.dumps(self.jwk, sort_keys=True).encode()).hexdigest()[:16]}

    def firmar(self, dura=300, **datos):
        import jwt
        ya = int(time.time())
        return jwt.encode({"iat": ya, "exp": ya + dura, **datos}, self.k, algorithm="RS256", headers={"kid": self.jwk["kid"]})


# Lo que llega --------------------------------------------------------------------------------------------------------
def papel(roles):
    """«docente», «alumno» o None. Solo cuenta el papel en el curso: los de sistema o de institución («Administrator») no dan nada."""
    roles = {x.removeprefix(PAPEL) for x in roles if isinstance(x, str)} if isinstance(roles, list) else set()
    return "docente" if "Instructor" in roles else "alumno" if "Learner" in roles else None


def linea(v, maximo=255):
    """Texto de una sola línea, o vacío si no lo es."""
    v = " ".join(v.split()) if isinstance(v, str) else ""
    return "".join(c for c in v if c.isprintable())[:maximo]


def identificador(v):
    return v if isinstance(v, str) and 1 <= len(v) <= 255 and v.isprintable() else None


class Plataforma(Oidc):
    """Un aula virtual dada de alta. Comprueba lo que firma y le pide permisos para sus servicios. cfg: emisor, cliente, despliegue, entrada, permisos, claves_url, claves, ca."""
    def __init__(self, cfg, firma):
        super().__init__(cfg, None)
        self.firma, self.permisos = firma, {}
        self.suyas = {origen(cfg[k]) for k in ("emisor", "entrada", "permisos")}

    def suya(self, url):
        """Las direcciones que vienen dentro de un mensaje solo valen si son de la propia plataforma."""
        try:
            return isinstance(url, str) and origen(destino(url, "La dirección")) in self.suyas and not urllib.parse.urlsplit(url).fragment
        except (Problema, ValueError):
            return False

    async def configuracion(self):
        return {"jwks_uri": self.c["claves_url"]}

    async def _json(self, metodo, url, **x):
        try:
            estado, _, texto = await pedir(metodo, url, self.c["ca"], **x)
        except Despues:
            estado, texto = 0, ""
        if estado != 200 or not objeto(texto):
            raise Problema("No se han podido leer las claves del aula virtual.", 502)
        return objeto(texto)

    async def _clave(self, kid, alg):
        import jwt
        if not self.c["claves"]:
            return await super()._clave(kid, alg)
        valen = [x for x in self.c["claves"] if kid is None or x.get("kid") in (None, kid)]
        if len(valen) != 1:
            raise Problema("No se ha podido comprobar la firma del aula virtual.", 403)
        return jwt.PyJWK(valen[0], algorithm=alg)

    async def comprobar(self, ficha, nonce, acceso=None):
        """Firma, emisor, cliente, caducidad y nonce (Security 1.0, 5.1.3), y lo que añade LTI: solo RS256 y ninguna otra audiencia."""
        import jwt
        no = Problema("La respuesta del aula virtual no es válida.", 403)
        try:
            if jwt.get_unverified_header(ficha if isinstance(ficha, str) else "").get("alg") != "RS256":
                raise no
        except jwt.PyJWTError:
            raise no
        try:
            d = await super().comprobar(ficha, nonce)
        except Problema as err:
            raise no if err.codigo == 403 else err
        if d["aud"] not in (self.c["cliente"], [self.c["cliente"]]) or time.time() - d["iat"] > 600:
            raise no
        return d

    async def entrada(self, ficha, nonce):
        """Un mensaje de entrada ya comprobado y reducido a lo que se usa."""
        d = await self.comprobar(ficha, nonce)
        c = lambda n, tipo=dict: x if isinstance(x := d.get(CLAIM + n), tipo) else tipo()
        no = lambda t: Problema(t, 403)
        if d.get(CLAIM + "version") != "1.3.0" or d.get(CLAIM + "message_type") not in (RECURSO, ELEGIR):
            raise no("El aula virtual ha enviado un mensaje que Pupitre no entiende.")
        if d.get(CLAIM + "deployment_id") != self.c["despliegue"]:
            raise no("Esta herramienta está instalada en el aula virtual con otro ID de despliegue.")
        rol, curso = papel(d.get(CLAIM + "roles")), identificador(c("context").get("id"))
        if not rol:
            raise no("El aula virtual no dice si en este curso eres docente o alumno.")
        if not curso:
            raise no("El aula virtual no dice desde qué curso entras.")
        lista = d.get(LISTA) if isinstance(d.get(LISTA), dict) else {}
        res = {"tipo": d[CLAIM + "message_type"], "sub": d["sub"], "nombre": linea(d.get("name"), 60), "rol": rol, "destino": d.get(CLAIM + "target_link_uri"), "pupitre": identificador(c("custom").get("pupitre")),
               "curso": {"id": curso, "nombre": linea(c("context").get("label"), 60) or linea(c("context").get("title"), 60), "titulo": linea(c("context").get("title"), 120)},
               "lista": u if self.suya(u := lista.get("context_memberships_url")) else None, "moodle": c("tool_platform").get("product_family_code") == "moodle"}
        if res["tipo"] == RECURSO:
            enlace, notas = c("resource_link"), d.get(NOTAS) if isinstance(d.get(NOTAS), dict) else {}
            puede = notas.get("scope") if isinstance(notas.get("scope"), list) else []
            if not identificador(enlace.get("id")):
                raise no("El aula virtual no dice desde qué actividad entras.")
            return res | {"enlace": enlace["id"], "titulo": linea(enlace.get("title"), 120), "columna": u if PONER_NOTAS in puede and self.suya(u := notas.get("lineitem")) else None}
        a = d.get(DL + "deep_linking_settings")
        if not isinstance(a, dict) or not self.suya(a.get("deep_link_return_url")) or "ltiResourceLink" not in (a.get("accept_types") if isinstance(a.get("accept_types"), list) else []):
            raise no("El aula virtual pide elegir contenido de una forma que Pupitre no admite.")
        return res | {"volver": a["deep_link_return_url"], "datos": a.get("data") if isinstance(a.get("data"), str) else None, "con_nota": a.get("accept_lineitem") is not False}

    # Lo que sale --------------------------------------------------------------------------------------------------------
    def elegido(self, datos, elementos):
        """Respuesta firmada a «elegir contenido». Sin elementos, vuelve sin cambiar nada."""
        x = {"iss": self.c["cliente"], "aud": self.c["emisor"], "nonce": secrets.token_urlsafe(24), CLAIM + "deployment_id": self.c["despliegue"], CLAIM + "message_type": "LtiDeepLinkingResponse", CLAIM + "version": "1.3.0", DL + "content_items": elementos}
        if datos["datos"] is not None:
            x[DL + "data"] = datos["datos"]
        return self.firma.firmar(**x)

    async def permiso(self, ambito):
        """Permiso temporal para un servicio de la plataforma. Se guarda hasta poco antes de que caduque."""
        ficha, hasta = self.permisos.get(ambito, (None, 0))
        if ficha and time.monotonic() < hasta:
            return ficha
        url = self.c["permisos"]
        prueba = self.firma.firmar(iss=self.c["cliente"], sub=self.c["cliente"], aud=url, jti=secrets.token_urlsafe(24))
        estado, _, texto = await pedir("POST", url, self.c["ca"], headers={"Accept": "application/json"}, data={
            "grant_type": "client_credentials", "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer", "client_assertion": prueba, "scope": ambito})
        d = objeto(texto)
        ficha, dura = d.get("access_token"), d.get("expires_in", 3600)
        if estado >= 500 or estado == 429:
            raise Despues(f"el aula virtual responde {estado}")
        if estado != 200 or not isinstance(ficha, str) or not re.fullmatch(r"[\x21-\x7e]{1,4000}", ficha):
            raise Problema({"invalid_scope": "El aula virtual no tiene activado ese servicio para Pupitre.", "invalid_client": "El aula virtual no reconoce el ID de cliente."}.get(d.get("error"), "El aula virtual no acepta la firma de Pupitre. Revisa la clave pública que pusiste allí."), 502)
        self.permisos[ambito] = ficha, time.monotonic() + (min(dura, 3600) - 60 if type(dura) is int else 0)
        return ficha

    async def servicio(self, metodo, url, ambito, tipo, cuerpo=None):
        if not self.suya(url):
            raise Problema("La dirección no es del aula virtual.", 502)
        for otra in (False, True):
            cab = {"Authorization": "Bearer " + await self.permiso(ambito), "Content-Type" if cuerpo else "Accept": tipo}
            estado, cabeceras, texto = await pedir(metodo, url, self.c["ca"], headers=cab, data=json.dumps(cuerpo).encode() if cuerpo else None)
            if estado != 401 or otra:
                break
            self.permisos.pop(ambito, None)         # pudo anularlo antes de tiempo
        if estado >= 500 or estado in (401, 408, 429):
            raise Despues(f"el aula virtual responde {estado}")
        return estado, cabeceras, texto

    async def poner_nota(self, columna, sub, nota, maximo, comentario, sello):
        """Una nota ya publicada. Repetirla no la duplica: el sello es siempre el de la publicación y la plataforma rechaza uno que no sea posterior."""
        cuando = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(int(sello))) + ".000+00:00"
        estado, _, _ = await self.servicio("POST", en_ruta(columna, "scores"), PONER_NOTAS, "application/vnd.ims.lis.v1.score+json", {
            "userId": sub, "timestamp": cuando, "activityProgress": "Completed", **({"gradingProgress": "PendingManual"} if nota is None else      # sin nota, la que hubiera se quita
                                                                                {"scoreGiven": nota, "scoreMaximum": maximo, "comment": comentario, "gradingProgress": "FullyGraded"})})
        if estado in (200, 201, 202, 204):
            return
        if estado == 409:                       # ¿es la nuestra, que llegó aunque se cortara la respuesta, o hay otra más nueva?
            if await self._ya_esta(columna, sub, nota, maximo, comentario):
                return
            raise Problema("El aula virtual ya tiene una nota posterior de esta persona. Publícala otra vez si quieres cambiarla.", 409)
        raise Problema({404: "La actividad ya no existe en el aula virtual.", 403: "El aula virtual no deja poner notas en esa actividad.", 400: "El aula virtual no acepta la nota. Comprueba que esa persona sigue siendo alumna del curso."}.get(estado, f"El aula virtual no acepta la nota ({estado})."), 502)

    async def _ya_esta(self, columna, sub, nota, maximo, comentario):
        estado, _, texto = await self.servicio("GET", en_ruta(columna, "results", user_id=sub), VER_NOTAS, "application/vnd.ims.lis.v2.resultcontainer+json")
        try:
            l = json.loads(texto) if estado == 200 else []
            if nota is None:
                return estado == 200 and all(x.get("resultScore") is None for x in l)
            for x in l:
                if str(x["userId"]) == sub and abs(x["resultScore"] / (x.get("resultMaximum") or 1) - nota / maximo) < 0.0005 and linea(x.get("comment"), 5000) == linea(comentario, 5000):
                    return True
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
        return False

    async def miembros(self, url):
        """{sub: papel} del curso entero. Si falta un trozo, falla: con media lista se daría de baja a quien no toca."""
        res, vistas = {}, 0
        while url:
            vistas += 1
            if vistas > 100:
                raise Despues("lista demasiado larga")
            estado, cab, texto = await self.servicio("GET", url, VER_LISTA, "application/vnd.ims.lti-nrps.v2.membershipcontainer+json")
            l = objeto(texto).get("members")
            if estado != 200 or not isinstance(l, list):
                raise Problema("El aula virtual no deja leer la lista del curso.", 502)
            for x in l:
                if isinstance(x, dict) and x.get("status", "Active") == "Active" and identificador(x.get("user_id")) and (rol := papel(x.get("roles"))):
                    res[x["user_id"]] = rol
            sigue = re.search(r'<([^>]+)>\s*;[^,]*rel="?next"?', ",".join(cab.getall("Link", [])))
            url = sigue and sigue[1]
        return res


def en_ruta(url, trozo, **q):
    """Añade un tramo al camino sin perder lo que haya detrás de «?»: Moodle lleva ahí el número de la herramienta."""
    u = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(u._replace(path=u.path.rstrip("/") + "/" + trozo, query="&".join(x for x in (u.query, urllib.parse.urlencode(q)) if x)))
