"""Servidores de prueba, solo en 127.0.0.1: LDAP, OpenID Connect, SAML y SMTP. Escritos aparte de las librerías que usa el portal, para no probarlas consigo mismas.
Cada uno tiene «mal»: lo que se cambia para imitar un ataque. Aparte: python -m pruebas.servicios <carpeta> los deja en marcha y escribe servicios.json."""
import asyncio, base64, datetime, hashlib, html, json, pathlib, secrets, sys, time, urllib.parse, uuid, zlib
import aiohttp, jwt
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric import rsa
from vdi import tls


def autoridad(carpeta, nombres=("localhost", "127.0.0.1")):
    """(contexto TLS de servidor, PEM de la autoridad) para los servidores de prueba."""
    p = tls.Propia(carpeta, nombres)
    t = tls.Tls(p.ruta("servidor.pem"), p.ruta("servidor.pem"), p)
    pem = p.ruta("raiz.pem").read_text()
    return t.ctx, pem[pem.index("-----BEGIN CERT"):]


# LDAP: BER a mano, lo justo para identificarse, buscar y StartTLS
def tlv(tag, *partes):
    c = b"".join(partes)
    n = len(c)
    return bytes([tag]) + (bytes([n]) if n < 128 else bytes([0x80 | (k := (n.bit_length() + 7) // 8)]) + n.to_bytes(k, "big")) + c


def octetos(x):
    return tlv(4, x if isinstance(x, bytes) else str(x).encode())


def trozos(b):
    res, i = [], 0
    while i < len(b):
        tag, n, i = b[i], b[i + 1], i + 2
        if n & 0x80:
            k = n & 0x7F
            n, i = int.from_bytes(b[i:i + k], "big"), i + k
        res.append((tag, b[i:i + n]))
        i += n
    return res


class Ldap:
    BASE = "dc=centro,dc=test"
    SERVICIO = ("cn=portal,dc=centro,dc=test", "clave de servicio")

    def __init__(self, ctx=None, directo=False):
        self.ctx, self.directo, self.binds, self.filtros, self.remision = ctx, directo, [], [], None
        self.gente = {}
        self.poner("ana", "clave de ana", "Ana Gil", ["cn=alumnado,ou=grupos," + self.BASE], departmentNumber="SMX 1A")
        self.poner("bruno", "clave de bruno", "Bruno Paz", ["cn=profes,ou=grupos," + self.BASE, "cn=ASIX 2,ou=clases," + self.BASE], departmentNumber="Informática")
        self.poner("clara", "clave de clara", "Clara Mas", [])

    def poner(self, uid, clave, nombre, grupos, **mas):
        dn = f"uid={uid},ou=gente,{self.BASE}"
        self.gente[dn] = {"objectClass": ["top", "person"], "uid": [uid], "cn": [nombre], "mail": [f"{uid}@centro.test"], "entryUUID": [str(uuid.uuid5(uuid.NAMESPACE_DNS, uid))],
                          "objectGUID": [uuid.uuid5(uuid.NAMESPACE_DNS, uid).bytes_le], "memberOf": grupos, "clave": clave, **{k: [v] for k, v in mas.items()}}
        return dn

    async def abrir(self, puerto=0):
        self.srv = await asyncio.start_server(self._cliente, "127.0.0.1", puerto, ssl=self.ctx if self.directo else None)
        self.puerto = self.srv.sockets[0].getsockname()[1]
        return self

    async def cerrar(self):
        self.srv.close()

    def casa(self, f, e):
        tag, c = f
        if tag == 0xA0: return all(self.casa(x, e) for x in trozos(c))
        if tag == 0xA1: return any(self.casa(x, e) for x in trozos(c))
        if tag == 0xA2: return not self.casa(trozos(c)[0], e)
        val = lambda a: [v if isinstance(v, bytes) else v.encode() for k, v0 in e.items() if k.lower() == a.decode().lower() and k != "clave" for v in v0]
        if tag == 0x87: return bool(val(c))
        a, resto = trozos(c)[0][1], trozos(c)[1]
        if tag == 0xA3: return any(v.lower() == resto[1].lower() for v in val(a))
        if tag == 0xA4:
            def sub(v):
                v = v.lower()
                for t, x in trozos(resto[1]):
                    x, i = x.lower(), None
                    i = v.find(x)
                    if i < 0 or t == 0x80 and i or t == 0x82 and not v.endswith(x): return False
                    v = v[i + len(x):]
                return True
            return any(sub(v) for v in val(a))
        return False

    async def _cliente(self, lee, escribe):
        quien = ""
        try:
            while True:
                cab = await lee.readexactly(2)
                n = cab[1]
                if n & 0x80:
                    n = int.from_bytes(await lee.readexactly(n & 0x7F), "big")
                (_, num), (op, c) = trozos(await lee.readexactly(n))[:2]
                resp = lambda tag, *x: escribe.write(tlv(0x30, tlv(2, num), tlv(tag, *x)))
                fin = lambda tag, cod, *x: resp(tag, tlv(10, bytes([cod])), octetos(""), octetos(""), *x)
                if op == 0x60:
                    _, (_, dn), (_, clave) = trozos(c)
                    dn, clave = dn.decode(), clave.decode()
                    # Como los directorios de verdad: nombre con contraseña vacía es «correcto» (sin identificar)
                    vale = not clave or (dn, clave) == self.SERVICIO or self.gente.get(dn, {}).get("clave") == clave
                    self.binds.append((dn, bool(clave), vale, escribe.get_extra_info("ssl_object") is not None))
                    quien = dn if vale and clave else ""
                    fin(0x61, 0 if vale else 49)
                elif op == 0x63:
                    (_, base), _, _, (_, tope), _, _, f, (_, pide) = trozos(c)
                    pide = {x.decode().lower() for _, x in trozos(pide)}
                    self.filtros.append(c)
                    if quien != self.SERVICIO[0]:
                        fin(0x65, 50)
                    else:
                        hay = [(dn, e) for dn, e in self.gente.items() if dn.endswith(base.decode()) and self.casa(f, e)]
                        tope = int.from_bytes(tope, "big") or 1000
                        for dn, e in hay[:tope]:
                            resp(0x64, octetos(dn), tlv(0x30, *(tlv(0x30, octetos(k), tlv(0x31, *(octetos(v) for v in vs))) for k, vs in e.items() if k.lower() in pide and vs)))
                        fin(0x65, 4 if len(hay) > tope else 0)
                elif op == 0x77:
                    fin(0x78, 0 if self.ctx else 2)
                    await escribe.drain()
                    if self.ctx:
                        await escribe.start_tls(self.ctx)
                    continue
                else:
                    break
                await escribe.drain()
        except (asyncio.IncompleteReadError, OSError, ValueError):
            pass
        finally:
            escribe.close()


# OpenID Connect
class Oidc:
    def __init__(self):
        self.clave, self.otra = rsa.generate_private_key(65537, 2048), rsa.generate_private_key(65537, 2048)
        self.cliente, self.secreto, self.codigos, self.mal, self.pedidos = "pupitre", "secreto con : y ñ", {}, {}, []
        self.quien = {"sub": "1001", "email": "eva@centro.test", "email_verified": True, "name": "Eva Ruiz", "preferred_username": "eva", "groups": ["profes"]}

    async def abrir(self, puerto=0):
        app = web.Application()
        app.add_routes([web.get("/.well-known/openid-configuration", self.conf), web.get("/autorizar", self.autorizar), web.post("/token", self.token), web.get("/jwks", self.jwks), web.get("/yo", self.yo)])
        self.r = web.AppRunner(app)
        await self.r.setup()
        s = web.TCPSite(self.r, "127.0.0.1", puerto)
        await s.start()
        self.puerto = s._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.puerto}"
        return self

    async def cerrar(self):
        await self.r.cleanup()

    async def conf(self, r):
        return web.json_response({"issuer": self.mal.get("emisor", self.url), "authorization_endpoint": self.url + "/autorizar", "token_endpoint": self.url + "/token", "jwks_uri": self.url + "/jwks", "userinfo_endpoint": self.url + "/yo"})

    async def jwks(self, r):
        return web.json_response({"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.clave.public_key())), "kid": "k1", "use": "sig", "alg": "RS256"}]})

    async def autorizar(self, r):
        q = r.query
        assert q["response_type"] == "code" and q["code_challenge_method"] == "S256" and len(q["state"]) > 30 and len(q["nonce"]) > 30
        codigo = secrets.token_urlsafe(16)
        self.codigos[codigo] = {**q}
        self.pedidos.append(dict(q))
        return web.Response(status=302, headers={"Location": q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": codigo, "state": q["state"], "iss": self.url})})

    async def token(self, r):
        d = await r.post()
        usuario, _, clave = base64.b64decode(r.headers["Authorization"][6:]).decode().partition(":")
        q = self.codigos.pop(d["code"], None)
        reto = base64.urlsafe_b64encode(hashlib.sha256(d.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if (not q or (urllib.parse.unquote_plus(usuario), urllib.parse.unquote_plus(clave)) != (self.cliente, self.secreto) or q["redirect_uri"] != d["redirect_uri"]
                or reto != q["code_challenge"]):
            return web.json_response({"error": "invalid_grant"}, status=400)
        t, acceso = int(time.time()), secrets.token_urlsafe(20)
        medio = base64.urlsafe_b64encode(hashlib.sha256(acceso.encode()).digest()[:16]).rstrip(b"=").decode()
        c = {"iss": self.url, "aud": self.cliente, "iat": t, "exp": t + 300, "nonce": q["nonce"], "at_hash": medio, **self.quien, **self.mal.get("datos", {})}
        for k in self.mal.get("quitar", ()):
            c.pop(k, None)
        firma = self.mal.get("firma", "RS256")
        if firma == "none":
            f = jwt.encode(c, None, algorithm="none", headers={"kid": "k1"})
        elif firma == "HS256":          # la clave pública usada como secreto compartido
            from cryptography.hazmat.primitives import serialization as s
            pub = self.clave.public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo)
            import hmac
            t64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")
            cuerpo = t64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode()) + b"." + t64(json.dumps(c).encode())
            f = (cuerpo + b"." + t64(hmac.digest(pub, cuerpo, "sha256"))).decode()
        else:
            f = jwt.encode(c, self.otra if self.mal.get("otra_clave") else self.clave, algorithm="RS256", headers={"kid": self.mal.get("kid", "k1")})
        self.ultimo = f
        return web.json_response({"access_token": acceso, "token_type": "Bearer", "id_token": f})

    async def yo(self, r):
        return web.json_response({**self.quien, **self.mal.get("yo", {})})


# SAML
class Saml:
    def __init__(self):
        import datetime as dt
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization as s

        def par():
            k, n, t = rsa.generate_private_key(65537, 2048), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "idp")]), dt.datetime.now(dt.UTC)
            c = x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1).not_valid_before(t).not_valid_after(t + dt.timedelta(30)).sign(k, hashes.SHA256())
            return k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(), c.public_bytes(s.Encoding.PEM).decode()
        (self.k, self.cert), self.falso = par(), par()
        self.salidas, self.sin_salida, self.sp = [], False, None     # sp: metadatos del portal, para comprobar su firma
        self.mal, self.quien = {}, {"uid": "gil", "mail": "gil@centro.test", "displayName": "Gil Roca", "grupos": ["profes"]}

    async def abrir(self, puerto=0):
        app = web.Application()
        app.add_routes([web.get("/sso", self.sso), web.get("/slo", self.slo), web.get("/metadatos", self.metadatos)])
        self.r = web.AppRunner(app)
        await self.r.setup()
        s = web.TCPSite(self.r, "127.0.0.1", puerto)
        await s.start()
        self.puerto = s._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.puerto}"
        return self

    async def cerrar(self):
        await self.r.cleanup()

    def xml(self):
        c = "".join(self.cert.split("\n")[1:-2])
        return (f'<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID="{self.url}/idp"><md:IDPSSODescriptor protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
                f'<md:KeyDescriptor use="signing"><ds:KeyInfo xmlns:ds="http://www.w3.org/2000/09/xmldsig#"><ds:X509Data><ds:X509Certificate>{c}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></md:KeyDescriptor>'
                f'{self.fuera()}<md:SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="{self.url}/sso"/></md:IDPSSODescriptor></md:EntityDescriptor>')

    def fuera(self):
        return "" if self.sin_salida else f'<md:SingleLogoutService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="{self.url}/slo"/>'

    async def metadatos(self, r):
        return web.Response(text=self.xml(), content_type="application/samlmetadata+xml")

    async def slo(self, r):
        """Cierre pedido por el portal: comprueba su firma con el certificado de sus metadatos y devuelve el navegador."""
        import re
        import xml.etree.ElementTree as ET
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        x, a = ET.fromstring(zlib.decompress(base64.b64decode(r.query["SAMLRequest"]), -15)), "{urn:oasis:names:tc:SAML:2.0:assertion}"
        async with aiohttp.ClientSession() as s, s.get(self.sp or x.find(a + "Issuer").text) as m:
            sp = await m.text()
        cert = x509.load_der_x509_certificate(base64.b64decode(re.search(r"<ds:X509Certificate>([^<]+)<", sp)[1]))
        crudo = dict(x.split("=", 1) for x in r.rel_url.raw_query_string.split("&"))            # se firma en este orden, lleguen como lleguen
        firmado = "&".join(f"{k}={crudo[k]}" for k in ("SAMLRequest", "RelayState", "SigAlg") if k in crudo)
        cert.public_key().verify(base64.b64decode(r.query["Signature"]), firmado.encode(), padding.PKCS1v15(), hashes.SHA256())
        i = x.find("{urn:oasis:names:tc:SAML:2.0:protocol}SessionIndex")
        self.salidas.append((x.find(a + "NameID").text, i is not None and i.text, x.find(a + "Issuer").text))
        vuelta = re.search(r'SingleLogoutService[^>]*Location="([^"]+)"', sp)[1]
        return web.Response(status=302, headers={"Location": vuelta + "?SAMLResponse=x"})

    def pide_salir(self, vuelta, nombre, indice=None, clave=None, sin_firma=False, caduca=300):
        """Dirección con la que el proveedor pide al portal que cierre la sesión de alguien."""
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        t = datetime.datetime.now(datetime.UTC)
        z = lambda s: (t + datetime.timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")
        x = (f'<samlp:LogoutRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_q{secrets.token_hex(12)}" Version="2.0" IssueInstant="{z(0)}" NotOnOrAfter="{z(caduca)}" Destination="{vuelta}">'
             f'<saml:Issuer>{self.url}/idp</saml:Issuer><saml:NameID>{nombre}</saml:NameID>' + (f"<samlp:SessionIndex>{indice}</samlp:SessionIndex>" if indice else "") + "</samlp:LogoutRequest>")
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        q = urllib.parse.urlencode({"SAMLRequest": base64.b64encode(c.compress(x.encode()) + c.flush()).decode(), "RelayState": "r", "SigAlg": "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"})
        if not sin_firma:
            k = serialization.load_pem_private_key((clave or self.k).encode(), None)
            q += "&" + urllib.parse.urlencode({"Signature": base64.b64encode(k.sign(q.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()})
        return f"{vuelta}?{q}"

    def respuesta(self, peticion):
        """(SAMLResponse, dirección a la que enviarla) para un AuthnRequest."""
        from onelogin.saml2.utils import OneLogin_Saml2_Utils as U
        import xml.etree.ElementTree as ET
        req = ET.fromstring(zlib.decompress(base64.b64decode(peticion), -15))
        sp, acs, m = req.find("{urn:oasis:names:tc:SAML:2.0:assertion}Issuer").text, req.get("AssertionConsumerServiceURL"), self.mal
        t = datetime.datetime.now(datetime.UTC)
        z = lambda s: (t + datetime.timedelta(seconds=s + m.get("desfase", 0))).strftime("%Y-%m-%dT%H:%M:%SZ")
        rid, irt = req.get("ID"), m.get("peticion", req.get("ID"))
        attrs = "".join(f'<saml:Attribute Name="{k}">' + "".join(f'<saml:AttributeValue xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="xs:string">{html.escape(x)}</saml:AttributeValue>' for x in (v if isinstance(v, list) else [v])) + "</saml:Attribute>" for k, v in self.quien.items())
        dest = "" if m.get("sin_destinatario") else f'<saml:AudienceRestriction><saml:Audience>{m.get("destinatario", sp)}</saml:Audience></saml:AudienceRestriction>'
        a = (f'<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_a{secrets.token_hex(12)}" Version="2.0" IssueInstant="{z(0)}"><saml:Issuer>{m.get("emisor", self.url + "/idp")}</saml:Issuer>'
             f'<saml:Subject><saml:NameID Format="{m.get("formato", "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent")}">{m.get("nombre", "id-" + self.quien["uid"])}</saml:NameID><saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
             f'<saml:SubjectConfirmationData NotOnOrAfter="{z(300)}" Recipient="{acs}"{f""" InResponseTo="{irt}" """ if irt else ""}/></saml:SubjectConfirmation></saml:Subject>'
             f'<saml:Conditions NotBefore="{z(-60)}" NotOnOrAfter="{z(300)}">{dest}</saml:Conditions><saml:AuthnStatement AuthnInstant="{z(0)}" SessionIndex="_s-{self.quien["uid"]}"><saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:Password</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>'
             f'<saml:AttributeStatement>{attrs}</saml:AttributeStatement></saml:Assertion>')
        if not m.get("sin_firma"):
            k, c = self.falso if m.get("otra_clave") else (self.k, self.cert)
            a = U.add_sign(a, k, c, sign_algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", digest_algorithm="http://www.w3.org/2001/04/xmlenc#sha256").decode()
        if m.get("tocar"):
            a = a.replace(*m["tocar"])
        if m.get("envolver"):       # la firmada se esconde y delante va otra con el identificador cambiado
            import re
            falsa = re.sub(r"<ds:Signature.*</ds:Signature>", "", a, flags=re.S).replace("id-" + self.quien["uid"], "id-jefa").replace('ID="_a', 'ID="_b')
            a = falsa + f"<saml:Advice xmlns:saml=\"urn:oasis:names:tc:SAML:2.0:assertion\">{a}</saml:Advice>" if m["envolver"] == "consejo" else falsa + a
        x = (f'<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_r{secrets.token_hex(12)}" Version="2.0" IssueInstant="{z(0)}" Destination="{acs}" InResponseTo="{rid}">'
             f'<saml:Issuer>{self.url}/idp</saml:Issuer><samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>{a}</samlp:Response>')
        return base64.b64encode(((m.get("delante") or "") + x).encode()).decode(), acs

    async def sso(self, r):
        resp, acs = self.respuesta(r.query["SAMLRequest"])
        return web.Response(content_type="text/html", text=f'<form method="post" action="{html.escape(acs)}"><input type="hidden" name="SAMLResponse" value="{resp}"><input type="hidden" name="RelayState" value="{html.escape(r.query["RelayState"])}"><button>Seguir</button></form><p>Proveedor de prueba</p>')


# SMTP
class Smtp:
    def __init__(self, ctx=None, modo="no", usuario=None):
        self.ctx, self.modo, self.usuario, self.cartas = ctx, modo, usuario, []

    async def abrir(self, puerto=0):
        self.srv = await asyncio.start_server(self._cliente, "127.0.0.1", puerto, ssl=self.ctx if self.modo == "tls" else None)
        self.puerto = self.srv.sockets[0].getsockname()[1]
        return self

    async def cerrar(self):
        self.srv.close()

    async def _cliente(self, lee, escribe):
        di = lambda t: escribe.write((t + "\r\n").encode())
        cifrado, dentro, para = self.modo == "tls", not self.usuario, []
        di("220 prueba")
        try:
            while linea := (await lee.readline()).decode().rstrip("\r\n"):
                o = linea.upper()
                if o.startswith("EHLO"):
                    di("250-prueba")
                    if self.modo == "starttls" and not cifrado: di("250-STARTTLS")
                    if self.usuario and cifrado: di("250-AUTH PLAIN")
                    di("250 8BITMIME")
                elif o == "STARTTLS":
                    di("220 ya")
                    await escribe.drain()
                    await escribe.start_tls(self.ctx)
                    cifrado = True
                elif o.startswith("AUTH PLAIN"):
                    dentro = base64.b64decode(linea[11:]).decode().split("\0")[1:] == list(self.usuario)
                    di("235 bien" if dentro else "535 mal")
                elif o.startswith("MAIL"):
                    para = []
                    di("250 bien" if dentro else "530 identificate")
                elif o.startswith("RCPT"):
                    para.append(linea.partition("<")[2].partition(">")[0])
                    di("250 bien")
                elif o == "DATA":
                    di("354 dale")
                    dato = b""
                    while (x := await lee.readline()) != b".\r\n":
                        dato += x
                    import email, email.policy
                    m = email.message_from_bytes(dato, policy=email.policy.default)
                    self.cartas.append({"para": para, "asunto": m["Subject"], "texto": m.get_content(), "cifrada": cifrado})
                    di("250 bien")
                elif o == "QUIT":
                    di("221 adios")
                    break
                else:
                    di("250 bien")
                await escribe.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            escribe.close()


async def principal(carpeta):
    carpeta = pathlib.Path(carpeta)
    ctx, pem = autoridad(carpeta / "tls")
    l, o, s, m = await Ldap(ctx).abrir(), await Oidc().abrir(), await Saml().abrir(), await Smtp().abrir()

    async def cartas(r): return web.json_response(m.cartas)
    app = web.Application()
    app.router.add_get("/cartas", cartas)
    r = web.AppRunner(app)
    await r.setup()
    t = web.TCPSite(r, "127.0.0.1", 0)
    await t.start()
    (carpeta / "servicios.json").write_text(json.dumps({"ca": pem, "ldap": l.puerto, "oidc": o.url, "saml": s.url, "smtp": m.puerto, "cartas": f"http://127.0.0.1:{t._server.sockets[0].getsockname()[1]}/cartas"}))
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(principal(sys.argv[1]))
