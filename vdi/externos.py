"""Comprobar quién es alguien con un servicio de fuera: LDAP, OpenID Connect y SAML. Aquí no se toca la base de datos.
Todo acaba en una identidad: {externo, usuario, nombre, correo, correo_fiable, grupos, atributos}. «externo» no cambia aunque cambien el correo o el nombre."""
import base64, hashlib, hmac, ipaddress, json, logging, re, ssl, time, urllib.parse, uuid, zlib
import aiohttp
from .almacen import Problema
from .csvs import llano

log = logging.getLogger("vdi")
FIRMAS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")     # nunca «none» ni las de clave compartida
GOOGLE = "https://accounts.google.com"


def contexto(ca="", comprobar=True):
    """TLS de cliente: comprueba el certificado y el nombre salvo elección expresa."""
    ctx = ssl.create_default_context(cadata=ca or None)
    if ca:
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT     # muchas autoridades de centro no cumplen el modo estricto de Python
    if not comprobar:
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx


def en_casa(nodo):
    if nodo == "localhost":
        return True
    try:
        return ipaddress.ip_address(nodo or "").is_loopback
    except ValueError:
        return False


def direccion_segura(url, que="La dirección"):
    """https, o http solo hacia este mismo equipo."""
    try:
        u = urllib.parse.urlsplit(url if isinstance(url, str) else "")
        u.port
    except ValueError:
        raise Problema(f"{que} no es válida.")
    if not u.hostname or u.username or u.password or len(url) > 1000 or not url.isprintable() or " " in url:
        raise Problema(f"{que} no es válida.")
    if u.scheme != "https" and not (u.scheme == "http" and en_casa(u.hostname)):
        raise Problema(f"{que} debe empezar por https://")
    return url


def lista(v):
    vale = lambda x: isinstance(x, (str, int)) and not isinstance(x, bool)
    return [str(x) for x in v if vale(x)] if isinstance(v, (list, tuple)) else [str(v)] if vale(v) else []


def primero(d, campo):
    return next(iter(lista(d.get(campo) if campo else None)), "")


def primer_rdn(v):
    """«CN=Profes,OU=Grupos,DC=…» → «Profes». Lo que no es un DN se queda igual."""
    if "=" not in v:
        return v
    try:
        from ldap3.utils.dn import parse_dn
        return re.sub(r"\\([,\\#+<>;\"= ])", r"\1", parse_dn(v)[0][1])
    except Exception:
        return v


# LDAP ---------------------------------------------------------------------------------------------------------------
def _ldap3():
    try:
        import ldap3
        return ldap3
    except ImportError:
        raise Problema("Falta instalar ldap3 en el servidor.", 503)


def filtro_para(plantilla, **valores):
    """Mete los valores en el filtro con todos sus caracteres especiales escapados."""
    from ldap3.utils.conv import escape_filter_chars
    return re.sub(r"\{(\w+)\}", lambda m: escape_filter_chars(valores[m[1]]) if m[1] in valores else m[0], plantilla)


def comprobar_filtro(plantilla, campo):
    _ldap3()
    from ldap3.operation.search import parse_filter
    if not isinstance(plantilla, str) or "{%s}" % campo not in plantilla or len(plantilla) > 500:
        raise Problema("El filtro debe contener {%s}." % campo)
    try:
        parse_filter(filtro_para(plantilla, usuario="a", dn="cn=a"), None, None, None, None, None)
    except Exception:
        raise Problema("El filtro no está bien escrito. Revisa los paréntesis.")
    return plantilla


def _tls(cfg):
    import ldap3
    ctx, nodo = contexto(cfg.get("ca"), cfg.get("comprobar", True)), cfg["servidor"]

    class Comprobado(ldap3.Tls):
        # El de ldap3 mira el nombre por su cuenta y no entiende direcciones IP: aquí lo comprueba OpenSSL durante la conexión.
        def wrap_socket(self, connection, do_handshake=False):
            connection.socket = ctx.wrap_socket(connection.socket, server_hostname=nodo, do_handshake_on_connect=do_handshake)
    return Comprobado()


def _conectar(cfg, quien, clave):
    """Conexión ya identificada, o None si el directorio rechaza la contraseña."""
    ldap3 = _ldap3()
    from ldap3.core.exceptions import LDAPException
    tls = _tls(cfg) if cfg["cifrado"] != "no" else None
    servidor = ldap3.Server(cfg["servidor"], cfg["puerto"], use_ssl=cfg["cifrado"] == "ldaps", tls=tls, get_info=ldap3.NONE, connect_timeout=5)
    # Sin seguir remisiones: mandarían la contraseña a otro servidor.
    c = ldap3.Connection(servidor, quien or None, clave or None, authentication=ldap3.SIMPLE if quien else ldap3.ANONYMOUS, auto_referrals=False, receive_timeout=8, raise_exceptions=False)
    try:
        c.open()
        if cfg["cifrado"] == "starttls":
            c.start_tls()
        if not c.bind():
            c.unbind()
            return None
        return c
    except LDAPException:
        try:
            c.unbind()
        except Exception:
            pass
        raise


def _buscar(c, base, filtro, atributos, tope):
    ldap3 = _ldap3()
    c.search(base, filtro, ldap3.SUBTREE, attributes=list(dict.fromkeys(a for a in atributos if a)) or ["1.1"], size_limit=tope, time_limit=6)
    if c.result["result"] not in (0, 4):
        raise Problema("El directorio no ha aceptado la búsqueda. Revisa la base y los permisos de la cuenta de servicio.", 502)
    return [(x["dn"], {k.lower(): v for k, v in x["raw_attributes"].items()}) for x in c.response or [] if x["type"] == "searchResEntry"]


def _valor(attrs, nombre):
    res = []
    for b in attrs.get((nombre or "").lower(), []):
        if nombre.lower() == "objectguid" and len(b) == 16:
            res.append(str(uuid.UUID(bytes_le=b)))
        else:
            try:
                res.append(b.decode())
            except UnicodeDecodeError:
                res.append(b.hex())
    return res


def ldap(cfg, secreto, usuario, clave, probar=False):
    """Busca a la persona con la cuenta de servicio y comprueba su contraseña identificándose como ella. Bloquea: llamar en otro hilo.
    None si no existe, hay más de una o la contraseña no vale. Con probar=True no hace falta contraseña."""
    _ldap3()
    from ldap3.core.exceptions import LDAPException
    if not isinstance(usuario, str) or not 1 <= len(usuario) <= 128 or not usuario.isprintable():
        return None
    # Con la contraseña vacía casi todos los directorios contestan «correcto» a cualquiera (RFC 4513, 5.1.2).
    if not probar and (not isinstance(clave, str) or not clave or "\0" in clave):
        return None
    try:
        c = _conectar(cfg, cfg["cuenta"], secreto)
        if not c:
            raise Problema("El directorio no acepta la cuenta de servicio.", 502)
        try:
            campos = [cfg[k] for k in ("atributo_id", "atributo_usuario", "atributo_nombre", "atributo_correo", "atributo_grupos", "categoria_atributo", "grupo_atributo")]
            hay = _buscar(c, cfg["base"], filtro_para(cfg["filtro"], usuario=usuario), campos, 2)
            if len(hay) != 1 or not hay[0][0]:
                return None
            dn, attrs = hay[0]
            grupos = _valor(attrs, cfg["atributo_grupos"])
            if cfg["base_grupos"]:
                grupos += [g for g, _ in _buscar(c, cfg["base_grupos"], filtro_para(cfg["filtro_grupos"], dn=dn, usuario=usuario), [], 500)]
        finally:
            c.unbind()
        if not probar:
            suya = _conectar(cfg, dn, clave)
            if not suya:
                return None
            suya.unbind()
    except (LDAPException, OSError) as err:
        log.warning("directorio %s: %s", cfg["servidor"], type(err).__name__)
        raise Problema("No se puede consultar el directorio del centro. Inténtalo dentro de un momento.", 503) from err
    ident = _valor(attrs, cfg["atributo_id"])
    if len(ident) != 1 or not ident[0]:
        log.warning("directorio %s: la persona no tiene un único «%s»", cfg["servidor"], cfg["atributo_id"])
        raise Problema(f"El directorio no da el identificador «{cfg['atributo_id']}» de esta persona. Avisa a administración.", 502)
    uno = lambda n: next(iter(_valor(attrs, n)), "")
    return {"externo": ident[0], "usuario": uno(cfg["atributo_usuario"]) or usuario, "nombre": uno(cfg["atributo_nombre"]), "correo": uno(cfg["atributo_correo"]), "correo_fiable": True,
            "grupos": grupos, "atributos": {n: _valor(attrs, n) for n in (cfg["categoria_atributo"], cfg["grupo_atributo"]) if n}}


# Consultas web ------------------------------------------------------------------------------------------------------
TOPE = 2**20


async def bajar(metodo, url, ca="", **x):
    """Cuerpo de hasta 1 MB, sin seguir redirecciones ni usar intermediarios del entorno."""
    donde = urllib.parse.urlsplit(url).hostname
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), trust_env=False) as s:
            async with s.request(metodo, url, allow_redirects=False, ssl=contexto(ca) if url.startswith("https") else True, **x) as r:
                dato = b""
                while len(dato) <= TOPE and (mas := await r.content.read(65536)):
                    dato += mas
                if r.status != 200 or len(dato) > TOPE:
                    log.warning("%s responde %s", donde, r.status)
                    raise Problema("El proveedor de acceso no ha respondido como se esperaba.", 502)
                return dato.decode()
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
        log.warning("%s: %s", donde, type(err).__name__)
        raise Problema("No se puede hablar con el proveedor de acceso. Inténtalo dentro de un momento.", 502) from err


# OpenID Connect -----------------------------------------------------------------------------------------------------
def en64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Oidc:
    """Un proveedor OpenID Connect. Guarda un rato su configuración y sus claves públicas."""
    def __init__(self, cfg, secreto):
        self.c, self.secreto = cfg, secreto
        self.conf, self.claves, self.hasta, self.mirado = None, [], 0, 0

    async def _json(self, metodo, url, **x):
        try:
            d = json.loads(await bajar(metodo, url, self.c.get("ca"), **x))
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Problema("El proveedor de acceso no ha respondido como se esperaba.", 502)
        return d

    async def configuracion(self):
        if self.conf and time.monotonic() < self.hasta:
            return self.conf
        emisor = self.c["emisor"]
        d = await self._json("GET", emisor.rstrip("/") + "/.well-known/openid-configuration")
        if d.get("issuer") != emisor:
            raise Problema("El proveedor se presenta con otro nombre de emisor. Copia el que publica en su configuración.", 502)
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri") + (("userinfo_endpoint",) if d.get("userinfo_endpoint") else ()):
            direccion_segura(d.get(k), "Una dirección que publica el proveedor")
        self.conf, self.hasta, self.claves = d, time.monotonic() + 3600, []
        return d

    async def _clave(self, kid, alg):
        import jwt
        conf = await self.configuracion()

        def busca():
            valen = [k for k, x in self.claves if (kid is None or x.get("kid") == kid) and x.get("use") in (None, "sig") and x.get("alg") in (None, alg)]
            return valen[0] if len(valen) == 1 else None
        k = busca()
        if not k and (not self.claves or time.monotonic() - self.mirado > 60):       # el proveedor puede haber cambiado de clave
            d, self.mirado, res = await self._json("GET", conf["jwks_uri"]), time.monotonic(), []
            for x in d["keys"][:50] if isinstance(d.get("keys"), list) else []:
                try:
                    if x.get("kty") in ("RSA", "EC", "OKP"):
                        res.append((jwt.PyJWK(x, algorithm=x.get("alg") or (alg if x["kty"] == "RSA" else None)), x))
                except Exception:
                    continue
            self.claves = res
            k = busca()
        if not k:
            raise Problema("No se ha podido comprobar la firma del proveedor de acceso.", 403)
        return k

    async def ida(self, vuelta, state, nonce, verificador):
        conf = await self.configuracion()
        q = {"response_type": "code", "client_id": self.c["cliente"], "redirect_uri": vuelta, "scope": self.c["ambitos"], "state": state, "nonce": nonce,
             "code_challenge": en64(hashlib.sha256(verificador.encode()).digest()), "code_challenge_method": "S256"}
        if self.c["emisor"] == GOOGLE:
            q["prompt"] = "select_account"
            if len(self.c["dominios"]) == 1:
                q["hd"] = self.c["dominios"][0]
        url = conf["authorization_endpoint"]
        return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(q)

    async def canjear(self, codigo, vuelta, nonce, verificador):
        """Cambia el código por el id_token, lo comprueba entero y devuelve la identidad."""
        conf = await self.configuracion()
        d = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": vuelta, "code_verifier": verificador, "client_id": self.c["cliente"]}
        cab, modos = {"Accept": "application/json"}, conf.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        if self.secreto and "client_secret_basic" in modos:
            par = ":".join(urllib.parse.quote_plus(x) for x in (self.c["cliente"], self.secreto))
            cab["Authorization"] = "Basic " + base64.b64encode(par.encode()).decode()
        elif self.secreto:
            d["client_secret"] = self.secreto
        res = await self._json("POST", conf["token_endpoint"], data=d, headers=cab)
        acceso = res.get("access_token") if isinstance(res.get("access_token"), str) else None
        datos = await self.comprobar(res.get("id_token"), nonce, acceso)
        falta = [k for k in ("email", "name", self.c["campo_grupos"], self.c["categoria_atributo"], self.c["grupo_atributo"]) if k and k not in datos]
        if falta and conf.get("userinfo_endpoint") and acceso:
            mas = await self._json("GET", conf["userinfo_endpoint"], headers={"Authorization": "Bearer " + acceso})
            if mas.get("sub") != datos["sub"]:
                raise Problema("El proveedor de acceso ha dado datos de otra persona.", 403)
            datos = {**mas, **datos}
        return self.identidad(datos)

    async def comprobar(self, ficha, nonce, acceso=None):
        import jwt
        no = Problema("La respuesta del proveedor de acceso no es válida.", 403)
        try:
            cab = jwt.get_unverified_header(ficha if isinstance(ficha, str) else "")
        except jwt.PyJWTError:
            raise no
        alg, kid = cab.get("alg"), cab.get("kid")
        if alg not in FIRMAS or kid is not None and not isinstance(kid, str):
            raise no
        k = await self._clave(kid, alg)
        try:
            d = jwt.decode(ficha, k.key, algorithms=[alg], audience=self.c["cliente"], issuer=self.c["emisor"], leeway=60, options={"require": ["iss", "sub", "aud", "exp", "iat"]})
        except Exception as err:            # también una clave de otro tipo que el algoritmo
            log.warning("id_token de %s: %s", self.c["emisor"], type(err).__name__)
            raise no
        aud = d["aud"] if isinstance(d["aud"], list) else [d["aud"]]
        if (not isinstance(d["sub"], str) or not 1 <= len(d["sub"]) <= 255 or not isinstance(d.get("nonce"), str) or not hmac.compare_digest(d["nonce"].encode(), nonce.encode())
                or len(aud) > 1 and "azp" not in d or "azp" in d and d["azp"] != self.c["cliente"] or time.time() - d["iat"] > 3600):
            raise no
        h = {"256": hashlib.sha256, "384": hashlib.sha384, "512": hashlib.sha512}.get(alg[2:])
        if "at_hash" in d and acceso and h:
            x = h(acceso.encode()).digest()
            if not isinstance(d["at_hash"], str) or not hmac.compare_digest(en64(x[:len(x) // 2]).encode(), d["at_hash"].encode()):
                raise no
        return d

    def identidad(self, d):
        correo = d["email"] if isinstance(d.get("email"), str) else ""
        fiable = d.get("email_verified") in (True, "true") or self.c["correo_fiable"]
        if self.c["emisor"] == GOOGLE and self.c["dominios"] and str(d.get("hd", "")).lower() not in self.c["dominios"]:
            fiable = False      # Google solo responde del dominio si la cuenta es de esa organización
        return {"externo": f"{self.c['emisor']}|{d['sub']}", "usuario": primero(d, "preferred_username"), "nombre": primero(d, "name"), "correo": correo, "correo_fiable": fiable,
                "grupos": lista(d.get(self.c["campo_grupos"])) if self.c["campo_grupos"] else [],
                "atributos": {n: lista(d.get(n)) for n in (self.c["categoria_atributo"], self.c["grupo_atributo"]) if n}}


# SAML 2.0 -----------------------------------------------------------------------------------------------------------
NOMBRES_SAML = {
    "usuario": ("uid", "urn:oid:0.9.2342.19200300.100.1.1", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name"),
    "nombre": ("displayName", "cn", "urn:oid:2.16.840.1.113730.3.1.241", "urn:oid:2.5.4.3", "http://schemas.microsoft.com/identity/claims/displayname"),
    "correo": ("mail", "email", "urn:oid:0.9.2342.19200300.100.1.3", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress")}


def _saml():
    try:
        from onelogin.saml2 import auth, idp_metadata_parser, response, settings
        return auth.OneLogin_Saml2_Auth, idp_metadata_parser.OneLogin_Saml2_IdPMetadataParser, settings.OneLogin_Saml2_Settings, response.OneLogin_Saml2_Response
    except ImportError:
        raise Problema("Falta instalar python3-saml en el servidor.", 503)


def leer_metadatos(xml):
    """Lo que hace falta del proveedor SAML: quién es, dónde se entra y con qué certificados firma."""
    lector = _saml()[1]
    if not isinstance(xml, str) or not 50 <= len(xml) <= TOPE or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise Problema("Los metadatos del proveedor no son válidos.")
    try:
        idp = lector.parse(xml.encode())["idp"]
        certs = (idp.get("x509certMulti") or {}).get("signing") or [idp["x509cert"]]
        res = {"entityId": idp["entityId"], "url": idp["singleSignOnService"]["url"], "certs": certs, "salida": (idp.get("singleLogoutService") or {}).get("url") or ""}
    except Exception:
        raise Problema("En los metadatos falta el nombre del proveedor, su dirección de entrada o su certificado.")
    direccion_segura(res["url"], "La dirección de entrada del proveedor")
    try:                        # salir allí es una comodidad: si esa dirección no vale, se entra igual
        res["salida"] = res["salida"] and direccion_segura(res["salida"])
    except Problema:
        res["salida"] = ""
    from cryptography import x509
    for c in certs:
        try:
            x509.load_der_x509_certificate(base64.b64decode(c))
        except Exception:
            raise Problema("El certificado que aparece en los metadatos no se puede leer.")
    return res


class Saml:
    def __init__(self, cfg, clave, cert, entidad, vuelta):
        """entidad: nombre con el que se presenta el portal. vuelta: dirección a la que el proveedor envía la respuesta."""
        self.c, self.entidad, self.vuelta, idp = cfg, entidad, vuelta, cfg["idp"]
        self.ajustes = {
            "strict": True, "debug": False,
            "sp": {"entityId": entidad, "assertionConsumerService": {"url": vuelta, "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"},
                   "singleLogoutService": {"url": vuelta + "/salida", "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"},
                   "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified", "x509cert": cert, "privateKey": clave},
            "idp": {"entityId": idp["entityId"], "singleSignOnService": {"url": idp["url"], "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"},
                    "x509certMulti": {"signing": idp["certs"]}, "x509cert": idp["certs"][0], **({"singleLogoutService": {"url": idp["salida"], "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"}} if idp.get("salida") else {})},
            "security": {"authnRequestsSigned": bool(cfg.get("firmar")), "logoutRequestSigned": True, "logoutResponseSigned": True, "wantAssertionsSigned": True, "wantNameId": True, "requestedAuthnContext": False, "wantAttributeStatement": False,
                         "signatureAlgorithm": "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "digestAlgorithm": "http://www.w3.org/2001/04/xmlenc#sha256",
                         "rejectDeprecatedAlgorithm": True, "allowRepeatAttributeName": True}}

    def _peticion(self):
        # La dirección sale de la configuración, no de lo que diga la petición.
        u = urllib.parse.urlsplit(self.vuelta)
        return {"https": "on" if u.scheme == "https" else "off", "http_host": u.netloc, "script_name": u.path, "get_data": {}, "post_data": {}}

    def ida(self, state):
        a = _saml()[0](self._peticion(), self.ajustes)
        return a.login(return_to=state), a.get_last_request_id()

    def salir(self, s):
        """La dirección del proveedor que cierra allí esa misma sesión. s: lo que guardó «comprobar» al entrar."""
        return _saml()[0](self._peticion(), self.ajustes).logout(return_to="salir", name_id=s["n"], session_index=s["i"], nq=s["q"], name_id_format=s["f"], spnq=s["s"])

    def pide_salir(self, consulta, datos):
        """El proveedor cierra la sesión de alguien: ((identificador, sesiones o []), dirección a la que contestar). Solo si viene firmado por él."""
        from onelogin.saml2.logout_request import OneLogin_Saml2_Logout_Request as Peticion
        x, p = self.ajustes, self._peticion()
        x = {**x, "security": {**x["security"], "wantMessagesSigned": True}}
        a = _saml()[0]({**p, "script_name": p["script_name"] + "/salida", "get_data": datos, "query_string": consulta, "validate_signature_from_qs": True}, x)
        try:
            crudo = zlib.decompressobj(-15).decompress(base64.b64decode(datos["SAMLRequest"]), 100000)
            if b"<!DOCTYPE" in crudo or b"<!ENTITY" in crudo:
                raise ValueError("DTD")
            vuelve = a.process_slo(keep_local_session=True)
            if a.get_errors():
                raise ValueError(a.get_last_error_reason() or ", ".join(a.get_errors()))
            return (Peticion.get_nameid(crudo), Peticion.get_session_indexes(crudo)), vuelve
        except Exception as err:
            log.warning("salida SAML de %s: %s", self.c["idp"]["entityId"], str(err)[:200])
            raise Problema("La petición del proveedor de acceso no es válida.", 403) from err

    def metadatos(self):
        return _saml()[2](self.ajustes).get_sp_metadata()

    def comprobar(self, respuesta, peticion):
        _, _, ajustes, lectura = _saml()
        try:
            crudo = base64.b64decode(respuesta)
            if b"<!DOCTYPE" in crudo or b"<!ENTITY" in crudo:
                raise ValueError("DTD")
            r = lectura(ajustes(self.ajustes), respuesta)
            r.is_valid(self._peticion(), peticion, raise_exceptions=True)
            # La librería da por buenas las respuestas sin destinatario o que no dicen a qué petición contestan. Aquí no, y se mira en lo firmado.
            if self.entidad not in r.get_audiences():
                raise ValueError("sin destinatario")
            datos = r._query_assertion("/saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData")
            if not datos or any(x.get("InResponseTo") != peticion or x.get("Recipient") != self.vuelta or not x.get("NotOnOrAfter") for x in datos):
                raise ValueError("responde a otra petición o a otro sitio")
            salida = {"n": r.get_nameid(), "f": r.get_nameid_format(), "q": r.get_nameid_nq(), "s": r.get_nameid_spnq(), "i": r.get_session_index()}
            attrs, nombre, formato = {**r.get_friendlyname_attributes(), **r.get_attributes()}, r.get_nameid(), r.get_nameid_format()
        except Exception as err:
            log.warning("SAML de %s: %s", self.c["idp"]["entityId"], str(err)[:200])
            raise Problema("La respuesta del proveedor de acceso no es válida.", 403) from err
        uno = lambda campo: next((x for n in ((self.c["atributo_" + campo],) if self.c["atributo_" + campo] else NOMBRES_SAML[campo]) if (x := primero(attrs, n))), "")
        externo = primero(attrs, self.c["atributo_id"]) if self.c["atributo_id"] else nombre
        if not externo or not self.c["atributo_id"] and (formato or "").endswith(":transient"):
            raise Problema("El proveedor no da un identificador fijo de la persona. Hay que elegir otro atributo en la configuración.", 502)
        return {"externo": f"{self.c['idp']['entityId']}|{externo}", "usuario": uno("usuario"), "nombre": uno("nombre"), "correo": uno("correo"), "correo_fiable": True, "salida": salida,
                "grupos": lista(attrs.get(self.c["atributo_grupos"])) if self.c["atributo_grupos"] else [],
                "atributos": {n: lista(attrs.get(n)) for n in (self.c["categoria_atributo"], self.c["grupo_atributo"]) if n}}


# Reparto: qué cuenta le toca a una identidad ------------------------------------------------------------------------
NIVELES = ("alumno", "docente", "gestor", "admin")


def extraer(patron, valor):
    """El primer grupo del patrón, o lo que coincida entero. Sin patrón, el valor tal cual (de un DN, su primer nombre)."""
    if not patron:
        return primer_rdn(valor)
    m = re.search(patron, valor[:500])
    return (m[1] if m.re.groups else m[0]) if m else None


FUERA = "Tu cuenta es correcta, pero no tiene permiso para entrar en este portal. Avisa a administración."


def comprobar_dominio(cfg, ident):
    if cfg["dominios"] and (not ident["correo_fiable"] or ident["correo"].rpartition("@")[2].lower() not in cfg["dominios"]):
        raise Problema(FUERA, 403)


def repartir(cfg, ident, categorias):
    """(categoría, grupo, rol, grupos de docencia). Si no le toca nada, Problema: es mejor no entrar que entrar de más."""
    comprobar_dominio(cfg, ident)
    fuera, cat = Problema(FUERA, 403), cfg["categoria"]
    if cfg["categoria_atributo"]:
        vals = {(extraer(cfg["categoria_patron"], v) or "").casefold() for v in ident["atributos"].get(cfg["categoria_atributo"], [])} - {""}
        cat = next((c["id"] for c in categorias if c["id"].casefold() in vals or c["nombre"].casefold() in vals), None)
        if not cat:
            raise fuera
    suyos, cortos = {v.casefold() for v in ident["grupos"]}, {primer_rdn(v).casefold() for v in ident["grupos"]}
    # Una regla con el DN completo exige ese DN; con un nombre suelto basta el primer nombre del grupo.
    reglas = [x for x in cfg["reglas"] if x["valor"].casefold() in (suyos if "=" in x["valor"] else suyos | cortos)]
    rol = max((x["rol"] for x in reglas if x["rol"]), key=NIVELES.index, default=cfg["rol"])
    if not rol:
        raise fuera
    rol = min(rol, cfg.get("rol_maximo") or "admin", key=NIVELES.index)
    grupos = [g for v in ident["atributos"].get(cfg["grupo_atributo"], []) if (g := extraer(cfg["grupo_patron"], v))] if cfg["grupo_atributo"] else []
    grupos += [x["grupo"] for x in reglas if x["grupo"]]
    limpios = [" ".join("".join(c if c.isprintable() else " " for c in g).split())[:30].strip() for g in grupos]
    vistos = {}
    for g in filter(None, limpios):
        vistos.setdefault(llano(g), g)      # «1A» y «1a» son el mismo
    grupos = list(vistos.values())
    return cat, (grupos or [cfg["grupo"]])[0], rol, grupos if rol == "docente" else []
