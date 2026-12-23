"""LTI 1.3 con un aula virtual de mentira que también ataca. Uso: python -m unittest pruebas.test_lti"""
import asyncio, base64, hashlib, hmac, html, json, re, secrets, threading, time, unittest, urllib.parse
from unittest import mock
import jwt
from aiohttp import web as aio
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives import serialization
from pruebas import test_acceso
from vdi import lti, moodle_plugin
from vdi.almacen import EXTERNA, Problema

CLAVE, FORM = test_acceso.CLAVE, {"Content-Type": "application/x-www-form-urlencoded"}
CLIENTE, DESPLIEGUE = "cliente-7", "3"
DOCENTE, ALUMNO = lti.PAPEL + "Instructor", lti.PAPEL + "Learner"
ADMIN = ["http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator", "http://purl.imsglobal.org/vocab/lis/v2/system/person#Administrator"]
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Aula:
    """Un Moodle en pequeño: firma entradas, da permisos, guarda notas y rechaza una con sello no posterior."""
    def __init__(self):
        self.firma, self.notas, self.lista, self.pedidas, self.averia, self.jtis, self.fichas = lti.Firma(lti.par()), {}, {}, [], None, set(), {}
        self.publica = None                      # la de Pupitre, pegada como en Moodle

    async def abrir(self):
        app = aio.Application()
        app.add_routes([aio.get("/mod/lti/certs.php", self.claves), aio.post("/mod/lti/token.php", self.permiso), aio.post("/notas/{n}/lineitem/scores", self.poner), aio.get("/notas/{n}/lineitem/results", self.ver), aio.get("/lista", self.gente), aio.get("/salta", self.salta)])
        self.srv = TestServer(app); await self.srv.start_server()
        self.url = str(self.srv.make_url("")).rstrip("/")
        return self

    async def cerrar(self): await self.srv.close()

    async def claves(self, r):
        self.pedidas.append("claves"); return aio.json_response({"keys": [self.firma.jwk]})

    async def salta(self, r): raise aio.HTTPFound(self.url + "/mod/lti/certs.php")

    async def permiso(self, r):
        d = await r.post(); self.pedidas.append("permiso")
        try:
            x = jwt.decode(d["client_assertion"], self.publica, algorithms=["RS256"], audience=self.url + "/mod/lti/token.php", options={"require": ["exp", "iat", "jti", "iss", "sub"]})
            assert x["iss"] == x["sub"] == CLIENTE and x["jti"] not in self.jtis and d["grant_type"] == "client_credentials"
        except Exception: return aio.json_response({"error": "invalid_client"}, status=400)
        self.jtis.add(x["jti"]); f = "f" + str(len(self.fichas)); self.fichas[f] = d["scope"]
        return aio.json_response({"access_token": f, "token_type": "bearer", "expires_in": 3600, "scope": d["scope"]})

    def puede(self, r, ambito): return self.fichas.get(r.headers.get("Authorization", "")[7:]) == ambito

    async def poner(self, r):
        self.pedidas.append("nota")
        if self.averia == "500": return aio.Response(status=500)
        if not self.puede(r, lti.PONER_NOTAS) or r.query.get("type_id") != DESPLIEGUE: return aio.Response(status=401)
        d = await r.json(); k, s = (r.match_info["n"], d["userId"]), time.mktime(time.strptime(d["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
        if self.averia == "400": return aio.Response(status=400)
        if k in self.notas and self.notas[k][-1]["s"] >= s: return aio.Response(status=409)
        self.notas.setdefault(k, []).append({**d, "s": s})
        if self.averia == "cortar": r.transport.close()       # la nota ha llegado, la respuesta no
        return aio.Response(status=200)

    async def ver(self, r):
        if not self.puede(r, lti.VER_NOTAS): return aio.Response(status=401)
        l = self.notas.get((r.match_info["n"], r.query["user_id"]))
        return aio.json_response([{"userId": r.query["user_id"], "resultScore": l[-1].get("scoreGiven"), "resultMaximum": l[-1].get("scoreMaximum"), "comment": l[-1].get("comment")}] if l else [])

    async def gente(self, r):
        if not self.puede(r, lti.VER_LISTA): return aio.Response(status=401)
        l, n = [{"user_id": s, "roles": [x], "status": "Active"} for s, x in self.lista.items()], int(r.query.get("n", 0))
        if self.averia == "media" and n: return aio.Response(status=500)
        return aio.json_response({"members": l[n:n + 2]}, headers={"Link": f'<{self.url}/lista?n={n + 2}>; rel="next"'} if n + 2 < len(l) else {})

    def datos(self, base, nonce, sub="10", rol=ALUMNO, curso="5", enlace="77", pupitre=None, elegir=False, nombre="Ana Gil", **x):
        ya = int(time.time())
        d = {"iss": self.url, "aud": CLIENTE, "sub": sub, "nonce": nonce, "iat": ya, "exp": ya + 60, "name": nombre, "email": "jefa@centro.test", lti.CLAIM + "deployment_id": DESPLIEGUE, lti.CLAIM + "version": "1.3.0", lti.CLAIM + "message_type": lti.ELEGIR if elegir else lti.RECURSO,
             lti.CLAIM + "roles": [rol] if isinstance(rol, str) else rol, lti.CLAIM + "context": {"id": curso, "label": "SMX " + curso, "title": "Sistemas " + curso}, lti.CLAIM + "target_link_uri": base + "/", lti.CLAIM + "tool_platform": {"product_family_code": "moodle"},
             lti.CLAIM + "custom": {"pupitre": pupitre} if pupitre else {}, lti.LISTA: {"context_memberships_url": self.url + "/lista", "service_versions": ["2.0"]}}
        if elegir: d[lti.DL + "deep_linking_settings"] = {"deep_link_return_url": self.url + "/mod/lti/contentitem_return.php?course=" + curso, "accept_types": ["ltiResourceLink"], "accept_presentation_document_targets": ["iframe"], "data": "mi dato"}
        else:
            d[lti.CLAIM + "resource_link"] = {"id": enlace, "title": "Práctica 1"}
            d[lti.NOTAS] = {"scope": [lti.PONER_NOTAS, lti.VER_NOTAS], "lineitem": f"{self.url}/notas/{enlace}/lineitem?type_id={DESPLIEGUE}"}
        return {**d, **x}


class Caso(test_acceso.Caso):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.o, self.l = await self.servicio(Aula()), self.p.por_nombre["moodle"]
        self.o.publica = self.l.firma.publica
        self.cfg = dict(nombre="Aula", emisor=self.o.url, cliente=CLIENTE, despliegue=DESPLIEGUE, docentes=True)
        self.plat = (await self.bien(self.admin, "POST", "lti/plataformas", self.cfg))["id"]

    async def ir(self, c, **x):
        """Primer paso. Devuelve los datos con los que se pide entrar a la plataforma."""
        q = {"iss": self.o.url, "login_hint": "10", "target_link_uri": self.base + "/", "lti_message_hint": '{"cmid":9,"launchid":"a"}', "client_id": CLIENTE, "lti_deployment_id": DESPLIEGUE, **x}
        r = await c.get("/api/lti/entrar", params={k: v for k, v in q.items() if v is not None}, allow_redirects=False)
        return r.status, dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r.headers.get("Location", "")).query)), r

    async def volver(self, c, state, ficha, **cab):
        return await c.post("/api/lti/vuelta", data={"state": state, "id_token": ficha}, headers={"Origin": self.o.url, **cab}, allow_redirects=False)

    async def llegar(self, c=None, cab=None, **x):
        """Entrada entera hasta donde deja al navegador."""
        c = c or await self.cliente()
        s, q, _ = await self.ir(c); self.assertEqual(s, 303)
        r = await self.volver(c, q["state"], self.o.firma.firmar(60, **self.o.datos(self.base, q["nonce"], **x)), **(cab or {}))
        if r.status == 303: r = await c.get(r.headers["Location"], allow_redirects=False)
        return c, r

    async def alta(self, **x):
        """Primera entrada con cuenta nueva: (navegador, dónde acaba)."""
        c, r = await self.llegar(**x); self.assertEqual((r.status, r.headers.get("Location")), (303, "/#moodle-alta"), await r.text())
        return c, (await self.bien(c, "POST", "lti/alta"))["ir"]

    async def mal(self, estado, c, metodo, ruta, cuerpo=None): return await super().mal(estado, c, metodo, ruta, cuerpo or {})

    def cuentas(self): return self.p.a.uno("SELECT COUNT(*) n FROM personas")["n"]
    def id(self, sub, plat=None): return self.p.a.uno("SELECT persona FROM lti_identidades WHERE sub=? AND plataforma=?", sub, plat or self.plat)["persona"]

    async def ficha_hueco(self, **x):
        c, r = await self.llegar(**{**dict(sub="20", rol=DOCENTE, nombre="Pau Docente", elegir=True), **x})
        self.assertEqual(r.status, 200, await r.text())
        return c, re.search(r'data-ficha="([^"]+)"', await r.text())[1], r

    async def enlazar(self, curso="5", tipo="plantilla", cual="debian13xfce", **x):
        """El docente elige contenido. Devuelve el dato que Moodle guardará en la actividad."""
        c, f, _ = await self.ficha_hueco(curso=curso)
        if (await self.bien(c, "POST", "lti/hueco/ver", dict(ficha=f))).get("falta"): await self.bien(c, "POST", "lti/hueco/cuenta", dict(ficha=f))
        d = await self.bien(c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo=tipo, id=cual, titulo="Mi práctica", ram=1024, cpu=2, red="internet", con_nota=True, **x))
        return self.leer(d)[lti.DL + "content_items"][0]["custom"]["pupitre"]

    def leer(self, d):
        self.assertTrue(d["destino"].startswith(self.o.url + "/"))
        return jwt.decode(d["jwt"], self.o.publica, algorithms=["RS256"], audience=self.o.url, issuer=CLIENTE)

    async def cola(self):
        self.p.a.hacer("UPDATE lti_notas SET proxima=0"); await self.l.enviar()


class Entrada(Caso):
    async def test_alumno_entra_y_vuelve(self):
        c, ir = await self.alta()
        p = await self.quien(c)
        self.assertEqual((ir, p["nombre"], p["rol"], p["grupo"]), ("/", "Ana Gil", "alumno", "SMX 5"))
        self.assertEqual(self.persona(p["usuario"])["clave"], EXTERNA)
        n = self.cuentas()
        c, r = await self.llegar(nombre="Otro nombre")
        self.assertEqual((r.status, r.headers["Location"], (await self.quien(c))["id"], self.cuentas()), (303, "/", p["id"], n))
        self.assertFalse([k for k in c.session.cookie_jar if k.key.startswith("vdi_lti")])

    async def test_ataques_a_la_firma(self):
        """Nada de esto abre una sesión ni crea una cuenta."""
        otra, n = lti.Firma(lti.par()), self.cuentas()
        otra.jwk["kid"] = self.o.firma.jwk["kid"]
        yo = self.o.firma
        cab = lambda alg: b64(json.dumps({"alg": alg, "typ": "JWT", "kid": yo.jwk["kid"]}).encode())
        cuerpo = lambda d: b64(json.dumps(d).encode())
        def hs(d, clave):
            t = cab("HS256") + "." + cuerpo(d); return t + "." + b64(hmac.new(clave, t.encode(), hashlib.sha256).digest())
        def cambiada(d):
            a, _, s = yo.firmar(60, **d).split("."); return ".".join((a, cuerpo({**d, "sub": "1"}), s))
        def incrustada(d):
            return jwt.encode(d, otra.k, algorithm="RS256", headers={"kid": "nueva", "jwk": otra.jwk, "jku": self.o.url + "/mod/lti/certs.php"})
        ya = time.time()
        casos = {
            "otra clave": lambda d: otra.firmar(60, **d), "cuerpo cambiado": cambiada, "clave incrustada": incrustada, "sin firma": lambda d: cab("none") + "." + cuerpo(d) + ".", "None": lambda d: cab("None") + "." + cuerpo(d) + ".",
            "hmac con la pública": lambda d: hs(d, yo.publica.encode()), "hmac con el módulo": lambda d: hs(d, yo.jwk["n"].encode()), "RS512": lambda d: jwt.encode(d, yo.k, algorithm="RS512", headers={"kid": yo.jwk["kid"]}), "basura": lambda d: "a.b.c", "vacía": lambda d: "",
            **{t: (lambda x: lambda d: yo.firmar(60, **{**d, **x}))(x) for t, x in {
                "otro emisor": {"iss": "https://moodle.malo.test"}, "otro cliente": {"aud": "otro"}, "audiencia de más": {"aud": [CLIENTE, "otro"]}, "otro nonce": {"nonce": "repetido"}, "sin nonce": {"nonce": None}, "caducada": {"iat": int(ya) - 400, "exp": int(ya) - 300},
                "del futuro": {"iat": int(ya) + 900, "exp": int(ya) + 960}, "vieja con plazo largo": {"iat": int(ya) - 4000, "exp": int(ya) + 9000}, "otro despliegue": {lti.CLAIM + "deployment_id": "4"}, "sin despliegue": {lti.CLAIM + "deployment_id": None}, "sin persona": {"sub": ""},
                "otra versión": {lti.CLAIM + "version": "1.1"}, "otro mensaje": {lti.CLAIM + "message_type": "LtiSubmissionReviewRequest"}, "destino ajeno": {lti.CLAIM + "target_link_uri": "https://malo.test/"}, "destino parecido": {lti.CLAIM + "target_link_uri": self.base + "@malo.test/"},
                "solo administración del sitio": {lti.CLAIM + "roles": ADMIN}, "papel inventado": {lti.CLAIM + "roles": ["admin", "Administrator", lti.PAPEL + "Administrator", "Instructor2"]}, "papeles que no son lista": {lti.CLAIM + "roles": "x" + DOCENTE}, "sin papeles": {lti.CLAIM + "roles": None}, "sin curso": {lti.CLAIM + "context": None},
                "sin actividad": {lti.CLAIM + "resource_link": {}}}.items()}}
        for t, hace in casos.items():
            with self.subTest(t):
                c = await self.cliente(); _, q, _ = await self.ir(c)
                r = await self.volver(c, q["state"], hace(self.o.datos(self.base, q["nonce"])))
                self.assertIn(r.status, (400, 403), t); self.assertNotIn("Location", r.headers)
                self.assertIsNone(await self.quien(c)); self.assertEqual(self.cuentas(), n)
                self.assertEqual((await self.volver(c, q["state"], self.o.firma.firmar(60, **self.o.datos(self.base, q["nonce"])))).status, 403, "la ficha se gasta aunque falle")

    async def test_mudanza(self):
        """Con un código, la entrada desde Moodle se queda: si no, el alumno que lo pide entraría como el docente que lo acepta."""
        c, _ = await self.alta(); q = await self.quien(c); d, doc = await self.docente("nuevo")
        k = (await self.bien(c, "POST", "acceso/mudanza/salida"))["codigo"]
        await self.bien(d, "POST", "acceso/mudanza/entrada", dict(codigo=k))
        c, _ = await self.llegar(); self.assertEqual((await self.quien(c))["id"], q["id"])
        self.assertEqual([x["persona"] for x in self.p.a.todos("SELECT persona FROM lti_miembros")], [q["id"]])
        # Con las dos cuentas demostradas sí va con su dueño, pero solo si tienen el mismo rol
        de = dict(usuario=q["usuario"], clave=CLAVE); self.p.a.poner_clave(q["id"], CLAVE)
        for rol, tiene in (("docente", q["id"]), ("alumno", doc)):
            self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", q["id"]); self.p.a.hacer("UPDATE personas SET rol=?, mudar=1 WHERE id=?", rol, doc)
            await self.bien(d, "POST", "acceso/mudanza/anterior", de); self.assertEqual(self.id("10"), tiene)
        c, _ = await self.llegar(); self.assertEqual((await self.quien(c))["id"], doc)

    async def test_no_se_repite(self):
        c = await self.cliente(); _, q, _ = await self.ir(c)
        f = self.o.firma.firmar(60, **self.o.datos(self.base, q["nonce"]))
        r = await self.volver(c, q["state"], f); self.assertEqual(r.status, 303)
        self.assertEqual((await self.volver(c, q["state"], f)).status, 403)
        _, q2, _ = await self.ir(c)                             # la misma firma con otra petición: el nonce ya no es el suyo
        self.assertEqual((await self.volver(c, q2["state"], f)).status, 403)
        self.assertEqual((await self.volver(c, "inventado", f)).status, 403)
        self.assertEqual((await c.get(r.headers["Location"], allow_redirects=False)).status, 303)
        self.assertEqual((await c.get(r.headers["Location"], allow_redirects=False)).status, 403)

    async def test_no_se_entra_en_el_navegador_de_otro(self):
        malo, victima = await self.cliente(), await self.cliente()
        _, q, _ = await self.ir(malo)
        r = await self.volver(malo, q["state"], self.o.firma.firmar(60, **self.o.datos(self.base, q["nonce"])))
        r = await victima.get(r.headers["Location"], allow_redirects=False)
        self.assertEqual(r.status, 403); self.assertIsNone(await self.quien(victima))
        self.assertFalse(self.p.a.uno("SELECT 1 FROM lti_identidades"))

    async def test_primer_paso(self):
        c = await self.cliente()
        for x in ({"iss": "https://otro.test"}, {"client_id": "otro"}, {"lti_deployment_id": "9"}, {"target_link_uri": "https://malo.test/"}, {"target_link_uri": None}, {"login_hint": None}):
            s, _, r = await self.ir(c, **x); self.assertEqual(s, 403, x); self.assertNotIn("Location", r.headers)
        s, q, r = await self.ir(c)
        self.assertTrue(r.headers["Location"].startswith(self.o.url + "/mod/lti/auth.php?"))
        self.assertEqual({k: q[k] for k in ("scope", "response_type", "response_mode", "prompt", "client_id", "redirect_uri", "login_hint", "lti_message_hint")},
                         dict(scope="openid", response_type="id_token", response_mode="form_post", prompt="none", client_id=CLIENTE, redirect_uri=self.base + "/api/lti/vuelta", login_hint="10", lti_message_hint='{"cmid":9,"launchid":"a"}'))
        g = r.headers.getall("Set-Cookie"); self.assertTrue(len(g) == 1 and "HttpOnly" in g[0] and "SameSite=Lax" in g[0] and "Path=/api/lti" in g[0], g)
        r = await c.post("/api/lti/entrar", data={"iss": self.o.url, "login_hint": "10", "target_link_uri": self.base + "/"}, headers={"Origin": self.o.url}, allow_redirects=False)
        self.assertEqual(r.status, 303)                          # la norma también permite POST y omitir cliente y despliegue
        await self.bien(self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "activa": False})
        self.assertEqual((await self.ir(c))[0], 403)

    async def test_clave_que_cambia(self):
        await self.alta()
        self.o.firma = lti.Firma(lti.par())                     # la plataforma renueva la suya: Pupitre la vuelve a pedir, como mucho una vez por minuto
        _, r = await self.llegar(); self.assertEqual(r.status, 403)
        self.l.vivas[self.plat].mirado -= 61
        _, r = await self.llegar(); self.assertEqual(r.status, 303)

    async def test_clave_pegada(self):
        await self.bien(self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "claves": self.o.firma.publica})
        self.o.pedidas.clear(); await self.alta(); self.assertNotIn("claves", self.o.pedidas)
        await self.bien(self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "claves": json.dumps({"keys": [self.o.firma.jwk]})})
        _, r = await self.llegar(); self.assertEqual(r.status, 303)
        self.o.firma = lti.Firma(lti.par()); _, r = await self.llegar(); self.assertEqual(r.status, 403)
        for malo in ("hola", self.o.firma.k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode(), '{"keys":[]}', '{"keys":[{"kty":"oct","k":"aaaa"}]}'):
            await self.mal(400, self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "claves": malo})

    async def test_dentro_de_un_marco(self):
        c, r = await self.llegar(cab={"Sec-Fetch-Dest": "iframe"})
        t = await r.text()
        self.assertEqual(r.status, 200); self.assertIn(html.escape(self.o.url + "/mod/lti/launch.php?id=9"), t); self.assertIn('target="_blank"', t); self.assertNotIn("<script", t)
        self.assertIn("frame-ancestors " + self.o.url + ";", r.headers["Content-Security-Policy"] + ";"); self.assertNotIn("X-Frame-Options", r.headers); self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM lti_identidades")["n"], 0)
        for ruta in ("/", "/consola", "/api/yo"):                 # el resto del portal no se deja meter en ningún marco
            r = await c.get(ruta); self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"]); self.assertEqual(r.headers["X-Frame-Options"], "DENY")


class Cuentas(Caso):
    async def test_ni_correo_ni_nombre_dan_una_cuenta(self):
        self.p.a.hacer("UPDATE personas SET correo='jefa@centro.test' WHERE usuario='jefa'")
        c, _ = await self.alta(sub="99", nombre="Jefa", rol=[DOCENTE, *ADMIN], preferred_username="jefa")
        p = await self.quien(c)
        self.assertNotEqual(p["usuario"], "jefa"); self.assertEqual(p["rol"], "docente")
        await self.mal(403, c, "GET", "lti/plataformas"); await self.mal(403, c, "POST", "lti/plataformas", self.cfg)

    async def test_administracion_no_se_hereda(self):
        for rol in ("admin", "gestor"):
            with self.subTest(rol):
                if rol == "gestor": await self.bien(self.admin, "POST", "personas", dict(usuario="gema", nombre="G", grupo="", rol="gestor"))
                c, _ = await self.llegar(sub="50" + rol, rol=DOCENTE)
                u, k = ("jefa", CLAVE) if rol == "admin" else ("gema", None)
                if k: await self.bien(c, "POST", "entrar", dict(usuario=u, clave=k)); await self.mal(403, c, "POST", "lti/enlazar", dict(clave=k))
                with self.assertRaises(Problema): self.l._admite(self.l.plataforma(self.plat), self.persona(u))
        self.assertFalse(self.p.a.uno("SELECT 1 FROM lti_identidades"))
        # Una cuenta unida a la que después ascienden deja de entrar por aquí
        c, _ = await self.alta(sub="60", rol=DOCENTE); i = self.id("60")
        for rol in ("gestor", "admin"):
            self.p.a.hacer("UPDATE personas SET rol=? WHERE id=?", rol, i)
            c, r = await self.llegar(sub="60", rol=DOCENTE); self.assertEqual(r.status, 403); self.assertIsNone(await self.quien(c))
            c, r = await self.llegar(sub="60", rol=ALUMNO); self.assertEqual(r.status, 403)
            c, f, _ = await self.ficha_hueco(sub="60"); await self.mal(403, c, "POST", "lti/hueco/ver", dict(ficha=f))
            self.assertEqual(self.p.a.uno("SELECT rol FROM personas WHERE id=?", i)["rol"], rol)

    async def test_techo_de_alumnado(self):
        await self.bien(self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "docentes": False})
        _, r = await self.llegar(rol=DOCENTE); self.assertEqual(r.status, 403)
        c, r = await self.llegar(rol=DOCENTE, elegir=True); self.assertEqual(r.status, 403)
        c, _ = await self.alta(); self.assertEqual((await self.quien(c))["rol"], "alumno")
        d, _ = await self.docente(); _, r = await self.llegar(c=d, sub="31")     # una cuenta de docente ya existente tampoco
        await self.mal(403, d, "POST", "lti/enlazar", dict(clave=CLAVE))

    async def test_unir_la_cuenta_que_ya_se_tenia(self):
        a, i = await self.alumno_listo("berta")
        _, r = await self.llegar(c=a, sub="30"); self.assertEqual(r.headers["Location"], "/#moodle-alta")
        self.assertEqual((await self.bien(a, "GET", "lti/alta"))["curso"], "SMX 5")
        await self.mal(403, a, "POST", "lti/enlazar", dict(clave="otra clave que no es"))
        otro = await self.cliente(); await self.ped(otro, "POST", "entrar", dict(usuario="berta", clave="mi clave propia"))
        await self.mal(403, otro, "POST", "lti/enlazar", dict(clave="mi clave propia"))          # sin venir del aula virtual
        await self.bien(a, "POST", "lti/enlazar", dict(clave="mi clave propia"))
        self.assertEqual((self.id("30"), (await self.quien(a))["grupo"]), (i, "G"))               # su grupo de siempre no se toca…
        self.assertEqual([x["grupo"] for x in self.p.a.todos("SELECT grupo FROM secundarios WHERE persona=?", i)], ["SMX 5"])      # …y el curso se añade
        _, r = await self.llegar(c=a, sub="31"); await self.mal(409, a, "POST", "lti/enlazar", dict(clave="mi clave propia"))
        await self.bien(self.admin, "DELETE", f"lti/plataformas/{self.plat}/cuentas/{i}")
        self.assertFalse(self.p.a.todos("SELECT 1 FROM secundarios WHERE persona=?", i)); self.assertEqual(self.persona("berta")["activa"], 1)
        _, r = await self.llegar(sub="30"); self.assertEqual(r.headers["Location"], "/#moodle-alta")

    async def test_alta_de_un_solo_uso(self):
        await self.mal(403, await self.cliente(), "POST", "lti/alta")
        c, _ = await self.alta(); await self.mal(403, c, "POST", "lti/alta")
        a, b = await self.llegar(sub="40"), await self.llegar(sub="40")                          # dos pestañas a la vez: una sola cuenta
        n = self.cuentas(); await asyncio.gather(self.bien(a[0], "POST", "lti/alta"), self.bien(b[0], "POST", "lti/alta"))
        self.assertEqual(self.cuentas(), n + 1)

    async def test_desactivada(self):
        c, _ = await self.alta(); i = self.id("10")
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", i)
        _, r = await self.llegar(); self.assertEqual(r.status, 403)

    async def test_dos_plataformas_no_se_mezclan(self):
        otra = await self.servicio(Aula()); otra.publica = self.o.publica
        cat = (await self.bien(self.admin, "POST", "categorias", dict(nombre="Batxillerat")))["id"]
        i = (await self.bien(self.admin, "POST", "lti/plataformas", {**self.cfg, "emisor": otra.url, "nombre": "Otra", "categoria": cat}))["id"]
        await self.alta(); mia, self.o = self.o, otra
        c, _ = await self.alta(rol=DOCENTE); q = await self.quien(c)
        self.assertNotEqual(self.id("10"), self.id("10", i)); self.assertEqual(self.persona(q["usuario"])["categoria"], cat)
        self.p.a.hacer("UPDATE personas SET categoria='general' WHERE id=?", self.id("10", i))    # cambió de categoría sin pasar por el portal
        _, r = await self.llegar(rol=DOCENTE); self.assertEqual(r.status, 403)
        await self.mal(409, self.admin, "POST", "lti/plataformas", {**self.cfg, "nombre": "Repetida", "emisor": mia.url})
        await self.mal(409, self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "emisor": "https://otro.test"})
        await self.mal(409, self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "categoria": cat})

    async def test_un_curso_no_gana_un_grupo_que_ya_existe(self):
        await self.alumno("carla"); await self.docente("marta", "SMX 5")
        c, _ = await self.alta(sub="20", rol=DOCENTE)
        self.assertEqual([x["grupo"] for x in self.p.a.todos("SELECT grupo FROM docencia WHERE persona=?", self.id("20"))], ["SMX 5 2"])
        k = self.p.a.uno("SELECT id FROM lti_cursos")["id"]
        await self.mal(403, c, "POST", f"lti/cursos/{k}", dict(grupo="SMX 5"))
        await self.bien(self.admin, "POST", f"lti/cursos/{k}", dict(grupo="SMX 5"))               # administración sí puede asociarlo
        self.assertEqual([x["grupo"] for x in self.p.a.todos("SELECT grupo FROM docencia WHERE persona=?", self.id("20"))], ["SMX 5"])

    async def test_papel_y_baja_segun_el_curso(self):
        c, _ = await self.alta(sub="20", rol=DOCENTE); await self.alta(sub="10"); await self.alta(sub="11", nombre="Biel")
        k = self.p.a.uno("SELECT id FROM lti_cursos")["id"]; ruta = f"lti/cursos/{k}/revisar"
        self.o.lista = {"20": DOCENTE, "10": ALUMNO, "11": ALUMNO, "12": ALUMNO}
        self.assertEqual(await self.bien(c, "POST", ruta), dict(bajas=0, cambios=0)); self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM lti_identidades")["n"], 3)
        self.o.averia = "media"; del self.o.lista["10"]; await self.mal(502, c, "POST", ruta)     # media lista no da de baja a nadie
        self.o.averia, guarda, self.o.lista = None, self.o.lista, {}; await self.mal(502, c, "POST", ruta)
        self.o.lista = {**guarda, "11": DOCENTE}
        self.assertEqual(await self.bien(c, "POST", ruta), dict(bajas=1, cambios=1))
        f = lambda s: self.p.a.uno("SELECT activa, grupo, rol FROM personas WHERE id=?", self.id(s))
        self.assertEqual(f("10"), dict(activa=0, grupo="", rol="alumno")); self.assertEqual(f("11"), dict(activa=1, grupo="", rol="docente"))
        await self.mal(404, (await self.alta(sub="21", rol=DOCENTE, curso="6"))[0], "POST", ruta)
        _, r = await self.llegar(sub="10"); self.assertEqual(r.status, 303); self.assertEqual(f("10"), dict(activa=1, grupo="SMX 5", rol="alumno"))   # vuelve al curso
        _, r = await self.llegar(sub="11"); self.assertEqual(f("11"), dict(activa=1, grupo="SMX 5", rol="alumno"))
        self.assertFalse(self.p.a.todos("SELECT 1 FROM docencia WHERE persona=?", self.id("11")))
        self.o.lista = {"20": DOCENTE, "10": ALUMNO, "11": ALUMNO}; self.p.a.hacer("UPDATE lti_cursos SET mirado=0")
        await self.l.tarea(); await self.l.tarea()
        self.assertEqual(self.p.a.uno("SELECT activa FROM personas WHERE id=?", self.id("10"))["activa"], 1)

    async def test_baja_masiva_no_es_automatica(self):
        for n in range(6): await self.alta(sub=str(100 + n), nombre=f"P {n}")
        self.o.lista = {"100": ALUMNO}; c = self.p.a.uno("SELECT * FROM lti_cursos")
        with self.assertRaises(Problema): await self.l.revisar(c)
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM personas WHERE activa=0")["n"], 0)
        self.assertIn("5 de 6", self.p.a.uno("SELECT fallo FROM lti_cursos")["fallo"])
        self.assertEqual((await self.l.revisar(c, True))["bajas"], 5)

    async def test_quien_da_clase_en_un_curso_y_estudia_en_otro(self):
        await self.alta(sub="20", rol=DOCENTE); _, r = await self.llegar(sub="20", curso="6")
        i = self.id("20"); self.assertEqual(self.p.a.uno("SELECT rol FROM personas WHERE id=?", i)["rol"], "docente")
        await self.mal(404, self.clientes[-1], "GET", f"lti/actividades/{self.p.a.uno('SELECT id FROM lti_actividades WHERE curso=(SELECT id FROM lti_cursos WHERE contexto=6)')['id']}")

    async def test_borrar_y_cambiar_de_categoria(self):
        await self.alta(); i = self.id("10")
        cat = (await self.bien(self.admin, "POST", "categorias", dict(nombre="Otra")))["id"]
        with self.x.transaccion(): self.l.al_cambiar_categoria(self.p.a.uno("SELECT * FROM personas WHERE id=?", i), cat)
        self.assertFalse(self.p.a.uno("SELECT 1 FROM lti_identidades") or self.p.a.uno("SELECT 1 FROM lti_miembros"))
        self.l.al_borrar_categoria("general"); self.assertEqual((await self.ir(await self.cliente()))[0], 403)
        await self.bien(self.admin, "DELETE", "lti/plataformas/" + self.plat); self.assertFalse(self.p.a.uno("SELECT 1 FROM lti_cursos"))
        self.assertTrue(self.p.a.uno("SELECT 1 FROM personas WHERE id=?", i))


class Contenido(Caso):
    async def test_elegir_y_abrir(self):
        d = await self.enlazar()
        self.assertFalse(self.p.a.todos("SELECT 1 FROM despliegues"), "hasta que alguien entra no se crea nada")
        c, ir = await self.alta(pupitre=d)
        e = self.p.a.uno("SELECT * FROM escritorios WHERE dueno=?", self.id("10"))
        self.assertEqual((ir, e["ram"], e["red"]), ("/consola?id=" + e["id"], 1024, "internet"))
        await self.llegar(pupitre=d); await self.alta(sub="11", pupitre=d, nombre="Biel")
        self.assertEqual([self.p.a.uno("SELECT COUNT(*) n FROM " + t)["n"] for t in ("despliegues", "escritorios")], [1, 2])
        p, r = await self.llegar(sub="20", rol=DOCENTE, pupitre=d)
        self.assertRegex(r.headers["Location"], r"^/#moodle/\d+$")
        a = await self.bien(p, "GET", "lti/actividades/" + r.headers["Location"].split("/")[-1])
        self.assertEqual({x["nombre"]: bool(x["escritorio"]) for x in a["alumnos"]}, {"Ana Gil": True, "Biel": True})
        o, _ = await self.alta(sub="21", rol=DOCENTE, pupitre=d, nombre="Otra docente")          # quien también da clase en el curso puede verlos
        self.assertEqual((await self.ped(o, "GET", f"escritorios/{e['id']}"))[0] in (200, 404, 405), True)
        self.assertEqual(len((await self.bien(o, "GET", "estado"))["escritorios"]), 2)
        self.assertEqual(len((await self.bien(c, "GET", "estado"))["escritorios"]), 1)

    async def test_respuesta_a_moodle(self):
        c, f, r = await self.ficha_hueco()
        csp = r.headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors " + self.o.url, csp); self.assertIn("form-action " + self.o.url, csp); self.assertNotIn("unsafe", csp); self.assertNotIn("Set-Cookie", r.headers)
        self.assertTrue((await self.bien(c, "POST", "lti/hueco/ver", dict(ficha=f)))["falta"])
        await self.mal(400, c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="plantilla", id="debian13xfce"))
        v = await self.bien(c, "POST", "lti/hueco/cuenta", dict(ficha=f))
        self.assertIsNone(await self.quien(c), "elegir contenido no abre sesión")
        self.assertIn(("plantilla", "debian13xfce"), [(x["tipo"], x["id"]) for x in v["lista"]])
        await self.mal(400, c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="plantilla", id="no-existe"))
        await self.mal(400, c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="plantilla", id="debian13xfce", ram=999999, cpu=2, red="internet"))
        d = self.leer(await self.bien(c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="plantilla", id="debian13xfce", titulo="Redes <b>", ram=1024, cpu=2, red="aislada", con_nota=True)))
        x = d[lti.DL + "content_items"][0]
        self.assertEqual((d[lti.DL + "data"], d[lti.CLAIM + "deployment_id"], d[lti.CLAIM + "message_type"], x["type"], x["title"], x["lineItem"]["scoreMaximum"], "url" in x), ("mi dato", DESPLIEGUE, "LtiDeepLinkingResponse", "ltiResourceLink", "Redes <b>", 10, False))
        await self.mal(403, c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="plantilla", id="debian13xfce"))        # de un solo uso
        c, f, _ = await self.ficha_hueco(); self.assertEqual(self.leer(await self.bien(c, "POST", "lti/hueco/nada", dict(ficha=f)))[lti.DL + "content_items"], [])
        await self.mal(403, c, "POST", "lti/hueco/ver", dict(ficha="inventada"))

    async def test_elegir_solo_docentes_y_a_su_casa(self):
        _, r = await self.llegar(elegir=True); self.assertEqual(r.status, 403)
        bueno = lambda **y: {lti.DL + "deep_linking_settings": {"deep_link_return_url": self.o.url + "/x", "accept_types": ["ltiResourceLink"], **y}}
        for u in ("https://malo.test/robar", self.o.url + "@malo.test/", self.o.url + ".malo.test/", "javascript:alert(1)", "//malo.test", self.o.url + "/x#y", None, 7):
            _, r = await self.llegar(sub="20", rol=DOCENTE, elegir=True, **bueno(deep_link_return_url=u)); self.assertEqual(r.status, 403, u)
        _, r = await self.llegar(sub="20", rol=DOCENTE, elegir=True, **bueno(accept_types=["html"])); self.assertEqual(r.status, 403)

    async def test_un_enlace_no_vale_en_otro_curso(self):
        d = await self.enlazar(); n = self.p.a.uno("SELECT COUNT(*) n FROM escritorios")["n"]
        for x in (dict(curso="6", pupitre=d), dict(pupitre="inventado"), dict(curso="6", sub="22", rol=DOCENTE, pupitre=d)):
            _, ir = await self.alta(**{"sub": "3" + str(len(x)), **x}); self.assertEqual(ir, "/#moodle-fallo/ajeno")
            self.p.a.hacer("DELETE FROM lti_identidades WHERE sub<>'20'")
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM escritorios")["n"], n)

    async def test_despliegue_que_ya_existe(self):
        d = await self.enlazar(); await self.alta(pupitre=d); x = self.p.a.uno("SELECT * FROM despliegues")
        r = await self.enlazar(tipo="despliegue", cual=x["id"]); _, ir = await self.alta(sub="12", enlace="78", pupitre=r, nombre="Cesc"); self.assertIn("/consola", ir)
        self.p.a.hacer("UPDATE despliegues SET visible=0"); _, r2 = await self.llegar(sub="12", enlace="78", pupitre=r); self.assertEqual(r2.headers["Location"], "/#moodle-fallo/oculto")
        self.p.a.hacer("UPDATE despliegues SET visible=1"); self.p.a.hacer("INSERT INTO despliegue_para VALUES(?,'sin',?)", x["id"], str(self.id("10")))
        _, r2 = await self.llegar(pupitre=d); self.assertEqual(r2.headers["Location"], "/#moodle-fallo/oculto")
        self.p.a.hacer("UPDATE despliegues SET borrando=1"); _, r2 = await self.llegar(sub="12", enlace="78", pupitre=r); self.assertEqual(r2.headers["Location"], "/#moodle-fallo/sin")
        # Lo de otro docente ni se ofrece ni se puede pedir
        self.p.a.hacer("UPDATE despliegues SET borrando=0"); c, f, _ = await self.ficha_hueco(sub="29", curso="8"); v = await self.bien(c, "POST", "lti/hueco/cuenta", dict(ficha=f))
        self.assertFalse([y for y in v["lista"] if y["tipo"] == "despliegue"]); await self.mal(400, c, "POST", "lti/hueco/elegir", dict(ficha=f, tipo="despliegue", id=x["id"]))


class Notas(Caso):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.alu, _ = await self.alta(); self.i = self.id("10")
        self.pau, ir = await self.alta(sub="20", rol=DOCENTE, nombre="Pau"); self.act = ir.split("/")[-1]; self.r = f"lti/actividades/{self.act}"
        self.k = ("77", "10")

    async def pon(self, nota, com="", publicar=True): return await self.bien(self.pau, "POST", self.r + "/notas", dict(publicar=publicar, notas=[dict(persona=self.i, nota=nota, comentario=com)]))
    async def fila(self): return (await self.bien(self.pau, "GET", self.r))["alumnos"][0]

    async def test_solo_al_publicar(self):
        await self.pon(6.5, "Casi", False); await self.cola(); self.assertEqual(self.o.notas, {})
        f = await self.fila(); self.assertEqual((f["nota"], f["estado"], f["pub_nota"]), (6.5, "", None))
        await self.pon(7.25, "Bien\nhecho"); await self.cola()
        x = self.o.notas[self.k]; self.assertEqual(len(x), 1)
        self.assertEqual({k: x[0][k] for k in ("userId", "scoreGiven", "scoreMaximum", "comment", "activityProgress", "gradingProgress")}, dict(userId="10", scoreGiven=7.25, scoreMaximum=10, comment="Bien\nhecho", activityProgress="Completed", gradingProgress="FullyGraded"))
        self.assertEqual((await self.fila())["estado"], "enviada")
        await self.pon(3, "otra cosa", False); await self.cola(); self.assertEqual(len(self.o.notas[self.k]), 1)      # el borrador posterior no sale
        for _ in range(3): await self.cola()
        self.assertEqual(self.o.pedidas.count("nota"), 1)
        antes = (await self.bien(self.pau, "GET", "estado"))["moodle"]
        await self.pon(8); await self.cola(); self.assertNotEqual((await self.bien(self.pau, "GET", "estado"))["moodle"], antes); self.assertEqual([y["scoreGiven"] for y in self.o.notas[self.k]], [7.25, 8])                 # en el mismo segundo: el sello crece igual

    async def test_se_corta_la_respuesta(self):
        self.o.averia = "cortar"; await self.pon(5, "x"); await self.cola()
        f = await self.fila(); self.assertEqual((f["estado"], len(self.o.notas[self.k])), ("espera", 1)); self.assertIn("No ha llegado", f["error"])
        self.o.averia = None; await self.cola()
        self.assertEqual(((await self.fila())["estado"], len(self.o.notas[self.k])), ("enviada", 1))       # estaba: no se duplica

    async def test_reintenta_y_sobrevive_a_un_reinicio(self):
        self.o.averia = "500"; await self.pon(9); await self.cola(); n = self.o.pedidas.count("nota"); await self.l.enviar()
        self.assertEqual(self.o.pedidas.count("nota"), n, "espera su turno")
        for _ in range(12): await self.cola()
        self.assertEqual((await self.fila())["estado"], "fallo"); await self.cola()
        self.o.averia = None; await self.bien(self.pau, "POST", self.r + "/reintentar"); await self.cola()
        self.assertEqual(((await self.fila())["estado"], self.o.notas[self.k][0]["scoreGiven"]), ("enviada", 9))
        self.p.a.hacer("UPDATE lti_notas SET estado='espera'"); self.l.vivas.clear(); await self.cola()        # cayó antes de apuntar que había llegado
        self.assertEqual(((await self.fila())["estado"], len(self.o.notas[self.k])), ("enviada", 1))

    async def test_nota_posterior_en_moodle_no_se_pisa(self):
        self.o.notas[self.k] = [dict(scoreGiven=2, scoreMaximum=10, comment="a mano", s=time.time() + 99999)]
        await self.pon(9); await self.cola(); f = await self.fila()
        self.assertEqual((f["estado"], len(self.o.notas[self.k])), ("fallo", 1)); self.assertIn("posterior", f["error"])

    async def test_cambia_mientras_se_envia(self):
        v = self.l.cliente(self.l.plataforma(self.plat)); bueno = v.poner_nota
        async def lento(*a):
            v.poner_nota = bueno; self.l._borrador(int(self.act), self.i, 10, "nueva"); self.l._a_la_cola(int(self.act), self.i, 10, 10, "nueva", 1); await bueno(*a)
        await self.pon(4, publicar=False); self.l._a_la_cola(int(self.act), self.i, 4, 10, "", 1); v.poner_nota = lento
        await self.cola(); self.assertEqual((await self.fila())["estado"], "espera"); await self.cola()
        self.assertEqual([x["scoreGiven"] for x in self.o.notas[self.k]], [4, 10]); self.assertEqual((await self.fila())["estado"], "enviada")

    async def test_quien_puede(self):
        cuerpo = dict(publicar=True, notas=[dict(persona=self.i, nota=10)])
        await self.mal(403, self.alu, "POST", self.r + "/notas", cuerpo); await self.mal(403, self.alu, "GET", self.r)
        for c in ((await self.docente())[0], (await self.alta(sub="21", rol=DOCENTE, curso="6"))[0]):
            for m, r in (("GET", ""), ("POST", "/notas"), ("POST", "/reintentar")): await self.mal(404, c, m, self.r + r, cuerpo)
        otra, _ = await self.alta(sub="11", curso="6")
        await self.mal(404, self.pau, "POST", self.r + "/notas", dict(publicar=True, notas=[dict(persona=self.id("11"), nota=10)]))
        for n in (11, -1, "9", None, True, float("1e9")): await self.mal(400, self.pau, "POST", self.r + "/notas", dict(publicar=True, notas=[dict(persona=self.i, nota=n)]))
        self.assertEqual(self.o.notas, {})

    async def test_columna_ajena_o_sin_columna(self):
        for t, notas in enumerate(({}, {"scope": [lti.PONER_NOTAS], "lineitem": "https://malo.test/robar"}, {"scope": [lti.PONER_NOTAS], "lineitem": "http://169.254.169.254/latest"}, {"scope": [], "lineitem": self.o.url + "/x"}, {"scope": lti.PONER_NOTAS, "lineitem": self.o.url + "/x"})):
            _, r = await self.llegar(sub="20", rol=DOCENTE, enlace=f"9{t}", **{lti.NOTAS: notas}); await self.llegar(enlace=f"9{t}", **{lti.NOTAS: notas})
            await self.mal(409, self.pau, "POST", f"lti/actividades/{r.headers['Location'].split('/')[-1]}/notas", dict(publicar=True, notas=[dict(persona=self.i, nota=5)]))

    async def test_practica(self):
        """Lo que se propone o solo se aprueba no sale; lo publicado, sí; lo retirado se quita."""
        pr = (await self.bien(self.pau, "POST", "practicas", dict(titulo="Grupos", plantilla="debian13xfce", criterios=[dict(texto="Hay grupo", puntos=5, comprobacion=dict(tipo="grupo", grupo="dos"))])))["id"]
        rec = await self.enlazar(tipo="practica", cual=pr); self.assertEqual(self.p.a.todos("SELECT 1 FROM practica_repartos"), [])
        _, r = await self.llegar(pupitre=rec); self.assertRegex(r.headers["Location"], r"^/consola\?id=")
        await self.llegar(pupitre=rec); l = self.p.a.todos("SELECT * FROM practica_repartos"); self.assertEqual((len(l), l[0]["practica"]), (1, pr)); x = l[0]["id"]
        self.assertEqual((await self.bien(self.alu, "GET", "repartos/mios"))[0]["titulo"], "Grupos"); self.assertEqual((await self.bien(self.pau, "GET", self.r))["practica"], x)
        await self.bien(self.pau, "POST", f"repartos/{x}/aprobar", dict(persona=self.i, nota=7.5, comentario="Casi")); await self.cola(); self.assertEqual((self.o.notas, await self.fila() and self.p.a.todos("SELECT 1 FROM lti_notas")), ({}, []))
        await self.bien(self.pau, "POST", f"repartos/{x}/publicar", dict(personas=[self.i])); await self.cola()
        n = self.o.notas[self.k]; self.assertEqual((len(n), n[0]["scoreGiven"], n[0]["scoreMaximum"], n[0]["comment"], (await self.fila())["estado"]), (1, 7.5, 10, "Casi", "enviada"))
        await self.bien(self.pau, "POST", f"repartos/{x}/aprobar", dict(persona=self.i, nota=9, comentario="")); await self.cola(); self.assertEqual(len(n), 1)
        self.o.averia = "cortar"; await self.bien(self.pau, "POST", f"repartos/{x}/retirar", dict(personas=[self.i])); await self.cola(); self.o.averia = None; await self.cola()
        f = await self.fila(); self.assertEqual((len(n), "scoreGiven" in n[1], n[1]["gradingProgress"], f["nota"], f["pub_nota"], f["estado"]), (2, False, "PendingManual", None, None, "enviada"))
        await self.bien(self.pau, "POST", f"repartos/{x}/retirar", dict(personas=[self.i])); await self.cola(); self.assertEqual(len(n), 2)
        d = l[0]["despliegue"]; self.p.a.hacer("INSERT INTO practica_repartos SELECT 'otra',practica,titulo,enunciado,criterios,despliegue,pieza,autor,creado,1,0,3 FROM practica_repartos WHERE id=?", x)
        await self.bien(self.pau, "POST", f"repartos/{x}/publicar", dict(personas=[self.i])); await self.cola(); self.assertEqual(len(n), 2)      # dos prácticas y una columna: no se adivina
        self.assertIsNone((await self.bien(self.pau, "GET", self.r))["practica"]); self.assertTrue(d)

    async def test_practica_que_ya_no_se_puede(self):
        cr = [dict(texto="x", puntos=1, comprobacion=dict(tipo="grupo", grupo="dos"))]
        pr = (await self.bien(self.pau, "POST", "practicas", dict(titulo="A", plantilla="debian13xfce", criterios=cr)))["id"]; await self.bien(self.pau, "POST", "practicas", dict(titulo="Sin plantilla", criterios=cr))
        q = self.p.a.uno("SELECT * FROM personas WHERE id=?", self.id("20")); self.assertEqual([x["id"] for x in self.l.ofrece(q, self.l.plataforma(self.plat)) if x["tipo"] == "practica"], [pr])
        rec = await self.enlazar(tipo="practica", cual=pr); await self.bien(self.pau, "DELETE", "practicas/" + pr)
        _, r = await self.llegar(pupitre=rec); self.assertEqual(r.headers["Location"], "/#moodle-fallo/sin"); self.assertEqual(self.p.a.todos("SELECT 1 FROM despliegues"), [])

    async def test_enlazar_una_entrega(self):
        g = self.p.a.uno("SELECT grupo FROM lti_cursos")["grupo"]; e = (await self.bien(self.pau, "POST", "entregas", dict(titulo="Tu máquina", ambito=dict(tipo="grupo", valor="general/" + g))))["id"]
        rec = await self.enlazar(tipo="entrega", cual=e); _, r = await self.llegar(pupitre=rec); self.assertEqual(r.headers["Location"], "/#entregas")
        await self.bien(self.pau, "DELETE", "entregas/" + e); _, r = await self.llegar(pupitre=rec); self.assertEqual(r.headers["Location"], "/#moodle-fallo/sin")

    async def test_grupo_secundario(self):
        """Quien ya tiene otro grupo recibe el del curso como secundario, y su docente le puede dar el escritorio igual."""
        self.p.a.hacer("UPDATE personas SET grupo='OTRO' WHERE id=?", self.i); self.p.a.hacer("INSERT OR IGNORE INTO secundarios(persona,grupo) VALUES(?,(SELECT grupo FROM lti_cursos))", self.i)
        rec = await self.enlazar(); _, r = await self.llegar(pupitre=rec); self.assertRegex(r.headers["Location"], r"^/consola")


class Direcciones(Caso):
    async def test_vedadas(self):
        for u in ("http://moodle.test", "https://169.254.169.254/", "https://[fe80::1]/", "https://0.0.0.0/", "https://[::ffff:169.254.169.254]/", "https://224.0.0.1/", "ftp://x.test", "file:///etc/passwd", "https://usuario:clave@moodle.test", "https://", "x" * 400):
            for k in ("emisor", "entrada", "permisos", "claves_url"):
                await self.mal(400, self.admin, "POST", "lti/plataformas", {**self.cfg, "cliente": "otro", k: u})
        for ip in ("10.0.0.4", "192.168.1.20", "8.8.8.8"): self.assertFalse(lti.vedada(ip))

    async def test_nombre_que_apunta_dentro(self):
        import aiohttp
        async def dentro(self, host, port=0, family=0): return [dict(hostname=host, host=ip, port=port, family=family, proto=0, flags=0) for ip in ips]
        with mock.patch.object(aiohttp.ThreadedResolver, "resolve", dentro):
            for ips in (["127.0.0.1"], ["169.254.169.254"], ["::1"], ["0.0.0.0"]):
                with self.assertRaises(OSError): await lti.Resolutor().resolve("moodle.malo.test", 443)
                with self.assertRaises(lti.Despues): await lti.pedir("GET", "https://moodle.malo.test/")
            ips = ["127.0.0.1", "10.1.1.1"]; self.assertEqual([x["host"] for x in await lti.Resolutor().resolve("moodle.malo.test", 443)], ["10.1.1.1"])

    async def test_no_sigue_saltos_ni_respuestas_enormes(self):
        self.assertEqual((await lti.pedir("GET", self.o.url + "/salta"))[0], 302)
        with self.assertRaises(lti.Despues): await lti.pedir("GET", self.o.url + "/mod/lti/certs.php", tope=10)

    async def test_sin_cifrar_no(self):
        await self.bien(self.admin, "POST", "acceso/ajustes/direccion", dict(direccion="http://pupitre.centro.test"))
        d = await self.mal(409, self.admin, "POST", "lti/plataformas", {**self.cfg, "cliente": "otro"}); self.assertIn("VDI_TLS", d["error"])
        s, _, r = await self.ir(await self.cliente()); self.assertEqual(s, 409)

    async def test_probar(self):
        l = await self.bien(self.admin, "POST", f"lti/plataformas/{self.plat}/probar"); self.assertEqual([x["bien"] for x in l], [True] * 3)
        self.o.publica = lti.Firma(lti.par()).publica
        l = await self.bien(self.admin, "POST", f"lti/plataformas/{self.plat}/probar"); self.assertEqual([x["bien"] for x in l], [True, False, False]); self.assertIn("ID de cliente", l[1]["texto"])

    async def test_solo_administracion(self):
        d, _ = await self.docente()
        for m, r in (("GET", "lti/plataformas"), ("POST", "lti/plataformas"), ("POST", "lti/plataformas/" + self.plat), ("DELETE", "lti/plataformas/" + self.plat), ("POST", f"lti/plataformas/{self.plat}/probar")): await self.mal(403, d, m, r, {})
        t = json.dumps(await self.bien(self.admin, "GET", "lti/plataformas")); self.assertNotIn("PRIVATE", t)
        self.assertIn("PUBLIC KEY", t); k = (await self.bien(await self.cliente(), "GET", "lti/claves"))["keys"][0]; self.assertEqual(set(k), {"kty", "n", "e", "use", "alg", "kid"})


class ElPlugin(Caso):
    """Lo mismo que hace moodle/plugins/assignsubmission_pupitre, firmas incluidas."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.con = await self.bien(self.admin, "POST", f"lti/plataformas/{self.plat}/plugin")

    async def pide(self, que, d=None, antes=0, enviado=None, **x):
        x = {"secreto": self.con["secreto"], "conexion": self.con["conexion"], "ruta": "/api/moodle/v1/" + que, "fecha": int(time.time()) - antes, "unica": secrets.token_hex(16), **x}
        cuerpo = json.dumps(d or {}).encode()
        mac = lambda *l: hmac.new(x["secreto"].encode(), "\n".join(["PUPITRE-MOODLE-1", *map(str, l)]).encode(), "sha256").hexdigest()
        cab = {"Content-Type": "application/json", "X-Pupitre-Conexion": x["conexion"], "X-Pupitre-Fecha": str(x["fecha"]), "X-Pupitre-Unica": x["unica"], "X-Pupitre-Firma": x.get("firma", mac("peticion", x["conexion"], "POST", x["ruta"], x["fecha"], x["unica"], hashlib.sha256(cuerpo).hexdigest()))}
        r = await (await self.cliente()).post("/api/moodle/v1/" + que, data=enviado or cuerpo, headers=cab); t = await r.read()
        firmada = r.headers.get("X-Pupitre-Firma") == mac("respuesta", x["conexion"], x["unica"], r.status, hashlib.sha256(t).hexdigest())
        self.assertEqual(firmada, r.status != 401 and r.status != 429, (que, r.status, t))
        return r.status, json.loads(t)

    @staticmethod
    def yo(i="10", rol="alumno", **x): return dict(persona=dict(id=i, rol=rol, nombre="Ana Gil" if rol == "alumno" else "Marta Vidal"), **x)

    async def test_recorrido(self):
        self.assertEqual(await self.pide("estado"), (200, dict(nombre="Pupitre", categoria="General", version="1")))
        self.assertIn("debian13xfce", [x["id"] for x in (await self.pide("plantillas"))[1]["plantillas"]])
        n = self.cuentas(); self.assertEqual((await self.pide("escritorios", self.yo(plantilla="")))[1], dict(escritorios=[])); self.assertEqual(self.cuentas(), n)
        for _ in range(2): self.assertEqual(await self.pide("preparar", self.yo(plantilla="debian13xfce")), (200, {}))      # pedirlo dos veces no crea dos
        s, d = await self.pide("escritorios", self.yo(plantilla="debian13xfce")); self.assertEqual((s, len(d["escritorios"]), self.cuentas()), (200, 1, n + 1))
        self.assertEqual((await self.pide("escritorios", self.yo(plantilla="otra")))[1], dict(escritorios=[]))
        e = d["escritorios"][0]; self.assertEqual((e["encendido"], type(e["bytes"])), (False, int))
        c, r = await self.llegar(); self.assertEqual((r.headers["Location"], (await self.quien(c))["id"]), ("/", self.id("10")))    # por LTI es la misma persona
        self.assertEqual((await self.pide("preparar", self.yo(plantilla="nada")))[0], 404)
        self.assertEqual([(await self.pide(q, self.yo(peticion="x")))[0] for q in ("entregar", "entrega")], [400, 404])
        self.assertEqual(await self.pide("soltar", dict(peticiones=["x"])), (200, {})); self.assertEqual((await self.pide("borrar"))[0], 404)

    async def test_pase(self):
        await self.pide("preparar", self.yo(plantilla="debian13xfce")); await self.pide("preparar", self.yo("11", plantilla="debian13xfce"))
        i = (await self.pide("escritorios", self.yo()))[1]["escritorios"][0]["id"]
        self.assertEqual((await self.pide("entrada", self.yo("11", escritorio=i)))[0], 404)         # el de otra persona
        pase = (await self.pide("entrada", self.yo(escritorio=i)))[1]["pase"]; self.assertRegex(pase, r"^[A-Za-z0-9_-]{32,128}$")
        c = await self.cliente(); r = await c.get("/moodle/entrar", params=dict(pase=pase), allow_redirects=False); self.assertEqual((r.status, r.headers["Location"]), (303, "/#moodle-pase/" + pase)); self.assertNotIn("Set-Cookie", r.headers)
        r = await c.get("/moodle/entrar", params=dict(pase="//malo.test"), allow_redirects=False); self.assertEqual(r.headers["Location"], "/#moodle-pase/x")
        self.assertEqual(await self.bien(c, "POST", "moodle/pase/ver", dict(pase=pase)), dict(nombre="Ana Gil", plataforma="Aula", dentro=False)); self.assertIsNone(await self.quien(c))
        s, _ = await self.ped(c, "POST", "moodle/pase", dict(pase=pase), origen="https://malo.test"); self.assertEqual(s, 403)
        self.assertEqual(await self.bien(c, "POST", "moodle/pase", dict(pase=pase)), dict(ir="/consola?id=" + i)); self.assertEqual((await self.quien(c))["id"], self.id("10"))
        await self.mal(403, c, "POST", "moodle/pase", dict(pase=pase))
        pase = (await self.pide("entrada", self.yo(escritorio=i)))[1]["pase"]; self.assertTrue((await self.bien(c, "POST", "moodle/pase/ver", dict(pase=pase)))["dentro"])
        self.p.a.hacer("UPDATE personas SET rol='gestor' WHERE id=?", self.id("10")); await self.mal(403, c, "POST", "moodle/pase", dict(pase=pase))      # ascendida entretanto

    async def test_ataques(self):
        u = secrets.token_hex(16); self.assertEqual((await self.pide("estado", unica=u))[0], 200)
        for t, x in {"repetida": dict(unica=u), "otro secreto": dict(secreto="x" * 43), "secreto vacío": dict(secreto=""), "otra conexión": dict(conexion="moodle-000000000000"), "sin conexión": dict(conexion=""), "otra ruta": dict(ruta="/api/moodle/v1/plantillas"), "otro cuerpo": dict(enviado=b'{"a":1}'),
                     "vieja": dict(antes=61), "del futuro": dict(antes=-62), "fecha rara": dict(fecha="1e9"), "número raro": dict(unica="a"), "firma vacía": dict(firma=""), "firma rara": dict(firma="\u00f1")}.items():
            with self.subTest(t): self.p.freno.acierto("ip:plugin:127.0.0.1"); self.assertEqual((await self.pide("estado", **x))[0], 401)
        for _ in range(31): s, _ = await self.pide("estado", secreto="malo")
        self.assertEqual(s, 429); self.p.freno.acierto("ip:plugin:127.0.0.1")
        viejo = self.con["secreto"]; self.con = await self.bien(self.admin, "POST", f"lti/plataformas/{self.plat}/plugin")
        self.assertEqual((await self.pide("estado", secreto=viejo))[0], 401); self.assertEqual((await self.pide("estado"))[0], 200)
        await self.bien(self.admin, "DELETE", f"lti/plataformas/{self.plat}/plugin"); self.assertEqual((await self.pide("estado"))[0], 401); self.assertEqual((await self.pide("estado", secreto=""))[0], 401)
        self.assertNotIn(self.con["secreto"], json.dumps(await self.bien(self.admin, "GET", "lti/plataformas")))

    async def test_solo_su_categoria_y_su_techo(self):
        await self.alta(); i = self.id("10"); n = self.cuentas()
        for p in (dict(id="10", rol="admin"), dict(id="10", rol="docente"), dict(id=10, rol="alumno"), dict(id="1 OR 1", rol="alumno"), "10", None): self.assertEqual((await self.pide("preparar", dict(persona=p, plantilla="debian13xfce")))[0], 403, p)
        for rol, cat in (("gestor", "general"), ("admin", "general"), ("alumno", "x")):
            self.p.a.hacer("UPDATE personas SET rol=?, categoria=? WHERE id=?", rol, cat, i); self.assertEqual((await self.pide("escritorios", self.yo()))[0], 403)
        await self.bien(self.admin, "POST", "lti/plataformas/" + self.plat, {**self.cfg, "docentes": False}); self.assertEqual((await self.pide("entrada", self.yo("20", "docente", peticion="x")))[0], 404)
        self.assertEqual((self.cuentas(), self.p.a.uno("SELECT rol FROM personas WHERE id=?", self.id("20"))["rol"]), (n + 1, "alumno"))
        cat = (await self.bien(self.admin, "POST", "categorias", dict(nombre="Otra")))["id"]          # una plantilla de otra categoría ni se ve ni se puede pedir
        self.p.a.hacer("DELETE FROM compartido WHERE tipo='plantilla'"); self.p.a.hacer("INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla','debian13xfce','categoria',?)", cat)
        self.assertEqual((await self.pide("plantillas"))[1], dict(plantillas=[])); self.assertEqual((await self.pide("preparar", self.yo("30", plantilla="debian13xfce")))[0], 404)

    async def quieto(self):
        for _ in range(500):
            if not self.p.s.ocupados and not [t for t in self.p.s.tareas if not t.done()]: return
            await asyncio.sleep(0.01)
        self.fail("sigue ocupado")

    async def test_entregar(self):
        P, Q = "0b0e7d1a-5f64-4c0e-9d5a-0123456789ab", "1b0e7d1a-5f64-4c0e-9d5a-0123456789ab"; a = self.p.a
        await self.pide("preparar", self.yo(plantilla="debian13xfce")); await self.quieto(); e = a.uno("SELECT * FROM escritorios"); self.m.dentro[e["volumen"]] = b"apuntes"
        self.assertEqual((await self.pide("escritorios", self.yo()))[1]["escritorios"][0]["pega"], "")
        ayer = int(time.time()) - 86400; x = self.yo(peticion=P, escritorio=e["id"], titulo="Servidor web", solicitada=ayer)
        self.assertEqual((await self.pide("entregar", {**x, **self.yo("11")}))[0], 404)      # con el escritorio de otra persona
        copiar, sigue = self.m.copiar_capa, threading.Event()
        with mock.patch.object(self.m, "copiar_capa", lambda *z: sigue.wait(10) and copiar(*z)):        # mientras se copia
            for _ in range(2): self.assertEqual(await self.pide("entregar", x), (200, dict(estado="guardando")))
            self.assertEqual((await self.pide("entregar", {**x, "peticion": Q}))[0], 409)
            self.assertEqual((await self.pide("escritorios", self.yo()))[1]["escritorios"][0]["pega"], "Ya se está guardando."); sigue.set(); await self.quieto()
        s, r = await self.pide("entrega", dict(peticion=P)); self.assertEqual((s, r["estado"], len(r["huella"]), r["congelada"] > ayer, r["se_borra"] > time.time()), (200, "guardada", 64, True, True))
        self.assertEqual((await self.pide("entregar", {**x, **self.yo("11")}))[0], 404); self.assertEqual((await self.pide("entregar", x))[1], r); self.assertEqual(a.uno("SELECT COUNT(*) n FROM maquinas_entregadas")["n"], 1)         # repetida: el mismo recibo
        self.assertEqual(a.uno("SELECT solicitada s FROM maquinas_entregadas")["s"], ayer); self.assertEqual((await self.bien(self.admin, "GET", "entregas")), [])
        await self.pide("entregar", {**x, "peticion": Q}); await self.quieto(); self.assertEqual(a.uno("SELECT COUNT(*) n FROM maquinas_entregadas")["n"], 2)       # otro intento no pisa el primero
        n = self.cuentas(); self.assertEqual((await self.pide("entrada", self.yo("10", "docente", peticion=P)))[0], 200)       # alumno en un curso y docente en otro: Moodle decide si la ve, y su cuenta no asciende
        self.assertEqual((self.cuentas(), a.uno("SELECT rol FROM personas WHERE id=?", self.id("10"))["rol"]), (n, "alumno")); await self.quieto()
        s, d = await self.pide("entrada", self.yo("20", "docente", peticion=P, rotulo="Participante 7")); self.assertEqual(s, 200)
        c = await self.cliente(); i = (await self.bien(c, "POST", "moodle/pase", dict(pase=d["pase"])))["ir"].split("=")[1]; y = a.escritorio(i); self.assertEqual((y["nombre"], y["dueno"], y["red"], y["temporal"]), ("Entrega de Participante 7", self.id("20"), "aislada", 1))
        await self.quieto(); self.assertNotIn("Ana", json.dumps(await self.bien(c, "GET", "estado"))); await self.mal(404, (await self.alta(sub="11", nombre="Otro"))[0], "DELETE", "escritorios/" + i)
        otra = (await self.bien(self.admin, "POST", "lti/plataformas", {**self.cfg, "cliente": "otro"}))["id"]; mia, self.con = self.con, await self.bien(self.admin, "POST", f"lti/plataformas/{otra}/plugin")
        self.assertEqual([(await self.pide("entrega", dict(peticion=P)))[0], (await self.pide("soltar", dict(peticiones=[P])))[0]], [404, 200]); self.con = mia           # otra conexión ni la ve ni la borra
        self.assertEqual((await self.pide("entrega", dict(peticion=P)))[1], r)
        self.assertEqual(await self.pide("soltar", dict(peticiones=[P, "x", None])), (200, {})); self.assertEqual((await self.pide("entrega", dict(peticion=P)))[0], 404)
        self.assertEqual((a.uno("SELECT COUNT(*) n FROM maquinas_entregadas")["n"], a.todos("SELECT * FROM sobrantes")), (1, []))

    async def test_sustituir_y_soltar_a_medias(self):
        l = [f"{n}b0e7d1a-5f64-4c0e-9d5a-0123456789ab" for n in range(4)]; a = self.p.a
        await self.pide("preparar", self.yo(plantilla="debian13xfce")); await self.quieto(); e = a.uno("SELECT id FROM escritorios")["id"]
        async def da(i, intento, **x): await self.pide("entregar", self.yo(peticion=l[i], escritorio=e, titulo="A", solicitada=1, tarea="7", intento=intento, **x)); await self.quieto(); await self.l.barrer_entregas()
        async def pronto():                      # recién pedido, aún sin disco
            await self.pide("preparar", self.yo("12", plantilla="debian13xfce")); i = (await self.pide("escritorios", self.yo("12")))[1]["escritorios"][0]["id"]; self.p.s.ocupados.add(i)
            self.assertEqual((await self.pide("entregar", self.yo("12", peticion=l[3], escritorio=i, titulo="A", solicitada=1)))[1], dict(estado="guardando")); self.p.s.ocupados.discard(i); await self.quieto()
            await self.p.por_nombre["entregas"].tarea(); await self.quieto(); self.assertEqual((await self.pide("entrega", dict(peticion=l[3])))[1]["estado"], "guardada"); await self.pide("soltar", dict(peticiones=[l[3]]))
        await pronto()
        async def hay(): return [(await self.pide("entrega", dict(peticion=i)))[0] for i in l]
        await da(0, 1); await da(1, 2); self.assertEqual(await hay(), [200, 200, 404, 404])           # otro intento no sustituye
        with mock.patch.object(self.m, "copiar_capa", side_effect=OSError("no")): await da(2, 2)
        self.assertEqual(await hay(), [200, 200, 200, 404]); await da(3, 2); self.assertEqual(await hay(), [200, 404, 404, 200])      # la que falla no se lleva a la buena
        copiar, sigue = self.m.copiar_capa, threading.Event(); await self.pide("soltar", dict(peticiones=l)); self.assertEqual((await hay(), a.todos("SELECT * FROM maquinas_pedidas")), ([404] * 4, []))
        with mock.patch.object(self.m, "copiar_capa", lambda *z: sigue.wait(10) and copiar(*z)):
            await self.pide("entregar", self.yo(peticion=l[0], escritorio=e, titulo="A", solicitada=1)); self.assertEqual((await self.pide("soltar", dict(peticiones=l)))[0], 200); self.assertEqual((await hay())[0], 404)
            sigue.set(); await self.quieto()
        await self.l.tarea(); self.assertEqual((a.todos("SELECT * FROM maquinas_entregadas"), a.todos("SELECT * FROM lti_entregas"), a.todos("SELECT * FROM sobrantes"), a.escritorio(e)["estado"]), ([], [], [], "apagado"))

    async def test_firma_del_trato(self):
        """Los valores de ejemplo de moodle/PUPITRE.md."""
        f, h, u = moodle_plugin.firma, lambda b: hashlib.sha256(b).hexdigest(), "000102030405060708090a0b0c0d0e0f"
        self.assertEqual(f("secreto-de-ejemplo", "peticion", "moodle-1", "POST", "/api/moodle/v1/estado", 1800000000, u, h(b"{}")), "b9cfd985864156edbcaaf2e6c51f4933dc8b3b65a54232cb907e736d212b1319")
        self.assertEqual(f("secreto-de-ejemplo", "respuesta", "moodle-1", u, 200, h(b'{"nombre":"Aula"}')), "4d9ae4778f24bd84a991e9989141bfa7971ea2a9491562c0c2d2f4d9680d67d2")

    async def test_entrega_que_falla(self):
        P = "0b0e7d1a-5f64-4c0e-9d5a-0123456789ab"
        await self.pide("preparar", self.yo(plantilla="debian13xfce")); await self.quieto(); e = self.p.a.uno("SELECT * FROM escritorios")
        with mock.patch.object(self.m, "copiar_capa", side_effect=OSError("no")): await self.pide("entregar", self.yo(peticion=P, escritorio=e["id"], titulo="A", solicitada=1)); await self.quieto()
        s, d = await self.pide("entrega", dict(peticion=P)); self.assertEqual((s, d["estado"]), (200, "fallo")); self.assertIn("No se ha podido", d["motivo"]); self.assertEqual(self.p.a.escritorio(e["id"])["estado"], "apagado")
        self.assertEqual((await self.pide("soltar", dict(peticiones=[P])))[0], 200)


if __name__ == "__main__":
    unittest.main()
