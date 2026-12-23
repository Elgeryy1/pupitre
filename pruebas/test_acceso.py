"""Acceso: proveedores externos, claves, avisos, mantenimiento y HTTPS, con los ataques habituales. Los servidores de prueba están en servicios.py."""
import asyncio, base64, hashlib, html, json, os, pathlib, re, ssl, stat, time, unittest, urllib.parse
from unittest import mock
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer
from yarl import URL
from pruebas import servicios, test_portal
from vdi import acceso_cuentas, externos, tls, web
from vdi.almacen import EXTERNA, Problema

CLAVE = "una clave larga"


class Caso(test_portal.Caso):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar()
        self.x = self.p.por_nombre["acceso"]
        self.base = str(self.srv.make_url("")).rstrip("/")
        self.otros = []
        s, _ = await self.ped(self.admin, "POST", "acceso/ajustes/direccion", dict(direccion=self.base))
        self.assertEqual(s, 200)

    async def asyncTearDown(self):
        for o in self.otros: await o.cerrar()
        await super().asyncTearDown()

    async def servicio(self, o):
        self.otros.append(await o.abrir())
        return o

    async def bien(self, c, metodo, ruta, cuerpo=None, estado=(200, 201, 202)):
        s, d = await self.ped(c, metodo, ruta, cuerpo or {})
        self.assertIn(s, estado, (ruta, d))
        return d

    async def mal(self, estado, c, metodo, ruta, cuerpo=None):
        s, d = await self.ped(c, metodo, ruta, cuerpo)
        self.assertEqual(s, estado, (ruta, d))
        return d

    async def entrar(self, usuario, clave, c=None):
        c = c or await self.cliente()
        return (*await self.ped(c, "POST", "entrar", dict(usuario=usuario, clave=clave)), c)

    async def quien(self, c):
        return (await self.ped(c, "GET", "yo"))[1]["persona"]

    def persona(self, usuario):
        return self.p.a.uno("SELECT * FROM personas WHERE usuario=?", usuario)

    async def api(self, metodo, ruta, ficha, cuerpo=None, **cab):
        c = await self.cliente()
        r = await c.request(metodo, "/api/" + ruta, json=cuerpo, headers={"Authorization": "Bearer " + ficha, **cab})
        return r.status, (await r.json() if r.content_type == "application/json" else None)

    async def docente(self, usuario="profe", grupo="SMX 1A"):
        d = await self.bien(self.admin, "POST", "personas", dict(usuario=usuario, nombre=usuario.title(), grupo="", rol="docente"))
        self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", d["id"], grupo)
        _, _, c = await self.entrar(usuario, d["clave"])
        await self.bien(c, "POST", "clave", dict(actual=d["clave"], nueva=CLAVE))
        return c, d["id"]


class Ldap(Caso):
    async def montar(self, cifrado="ldaps", **aj):
        ctx, self.pem = servicios.autoridad(pathlib.Path(self.tmp.name) / "ca")
        self.l = await self.servicio(servicios.Ldap(ctx, cifrado == "ldaps"))
        base = dict(servidor="127.0.0.1", puerto=self.l.puerto, cifrado=cifrado, ca=self.pem, cuenta=self.l.SERVICIO[0], base=self.l.BASE, alta=True, recalcular=True, rol="",
                    grupo_atributo="departmentNumber", reglas=[dict(valor="alumnado", rol="alumno"), dict(valor="cn=profes,ou=grupos," + self.l.BASE, rol="docente", grupo="Claustro")])
        self.aj = {**base, **aj}
        d = await self.bien(self.admin, "POST", "acceso/proveedores", dict(tipo="ldap", nombre="Centro", activo=True, secreto=self.l.SERVICIO[1], ajustes=self.aj))
        return d["id"]

    async def test_entra_y_reparte(self):
        i = await self.montar()
        s, d, c = await self.entrar("ana", "clave de ana")
        self.assertEqual(s, 200, d)
        p = self.persona("ana")
        self.assertEqual((p["rol"], p["grupo"], p["correo"], p["clave"], p["nombre"]), ("alumno", "SMX 1A", "ana@centro.test", EXTERNA, "Ana Gil"))
        self.assertTrue(all(b[3] for b in self.l.binds), "alguna contraseña ha viajado sin cifrar")
        s, _, b = await self.entrar("BRUNO", "clave de bruno")
        self.assertEqual((s, self.persona("bruno")["rol"], self.persona("bruno")["grupo"]), (200, "docente", "Informática"))
        self.assertEqual({x["grupo"] for x in self.p.a.todos("SELECT grupo FROM docencia WHERE persona=?", self.persona("bruno")["id"])}, {"Informática", "Claustro"})
        self.assertEqual((await self.entrar("clara", "clave de clara"))[0], 403)       # sin grupo que le dé rol
        self.assertIsNone(self.persona("clara"))
        # Segunda entrada: misma cuenta. Lo que cambia en el directorio cambia aquí
        next(e for dn, e in self.l.gente.items() if "bruno" in dn)["memberOf"] = ["cn=alumnado,ou=grupos," + self.l.BASE]
        self.assertEqual((await self.entrar("bruno", "clave de bruno"))[0], 200)
        self.assertEqual(self.persona("bruno")["rol"], "alumno")
        self.assertFalse(self.p.a.uno("SELECT 1 FROM docencia WHERE persona=?", self.persona("bruno")["id"]))
        self.assertEqual(len(self.p.a.todos("SELECT 1 FROM identidades")), 2)
        d = await self.bien(self.admin, "POST", f"acceso/proveedores/{i}/probar", dict(usuario="ana"))
        self.assertEqual(d["toca"], dict(categoria="general", grupo="SMX 1A", rol="alumno"))

    async def test_cuenta_externa_demuestra_que_acaba_de_entrar(self):
        await self.montar()
        _, _, c = await self.entrar("bruno", "clave de bruno")
        k = await self.bien(c, "POST", "acceso/claves", dict(nombre="x", dias=1))
        self.assertEqual(self.p.a.uno("SELECT permiso FROM claves_api")["permiso"], "lectura")      # sin decir cuál, lo mínimo
        for abierta in (time.time() - 601, time.time() + 60, None):         # hace rato, reloj cambiado y sesión de antes de apuntarlo
            self.p.a.hacer("UPDATE plazos SET abierta=?", abierta)
            await self.mal(403, c, "POST", "acceso/claves", dict(nombre="y", dias=1))
            await self.mal(403, c, "POST", "acceso/mudanza/salida", {})
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM claves_api")["n"], 1)
        _, _, c = await self.entrar("bruno", "clave de bruno")
        await self.bien(c, "POST", "acceso/claves", dict(nombre="y", dias=1))

    async def test_alta_externa_no_cifra_con_la_base_cogida(self):
        await self.montar()
        with mock.patch("vdi.almacen.cifrar", side_effect=AssertionError("cifra")):
            self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)
        self.assertEqual(self.persona("ana")["clave"], EXTERNA)

    async def test_starttls(self):
        await self.montar("starttls")
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)
        self.assertTrue(self.l.binds and all(b[3] for b in self.l.binds))

    async def test_active_directory_y_busqueda_de_grupos(self):
        await self.montar(atributo_id="objectGUID", filtro="(&(objectClass=person)(|(uid={usuario})(mail={usuario}@centro.test)))", atributo_grupos="nada", base_grupos="ou=grupos,dc=centro,dc=test")
        dn = next(iter(self.l.gente))
        self.l.gente["cn=alumnado,ou=grupos," + self.l.BASE] = {"objectClass": ["groupOfNames"], "cn": ["alumnado"], "member": [dn]}
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)
        import uuid
        self.assertEqual(self.p.a.uno("SELECT externo FROM identidades")["externo"], str(uuid.uuid5(uuid.NAMESPACE_DNS, "ana")))

    async def test_clave_vacia(self):
        await self.montar()
        for mala in ("", None, "\0", "clave de ana\0", 7, ["x"]):
            self.p.freno.f.clear()
            self.assertEqual((await self.entrar("ana", mala))[0], 401, repr(mala))
        self.assertFalse([b for b in self.l.binds if b[0].startswith("uid=")], "se ha preguntado al directorio con la contraseña vacía")

    async def test_inyeccion(self):
        await self.montar()
        for u in ("*", "a*", "ana)(uid=*", "*)(objectClass=*", "ana)(|(uid=*", "\\2a", "ana\0", "x)(|(uid=ana"):
            self.p.freno.f.clear()
            self.assertEqual((await self.entrar(u, "clave de ana"))[0], 401, u)
        self.assertIsNone(await asyncio.to_thread(externos.ldap, self.x.proveedores()[0]["ajustes"], self.l.SERVICIO[1], "*", "clave de ana"))
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM identidades")["n"], 0)

    async def test_certificado(self):
        i = await self.montar()
        otro, _ = servicios.autoridad(pathlib.Path(self.tmp.name) / "ca2")
        falso = await self.servicio(servicios.Ldap(otro, True))
        # Certificado de otra autoridad, y certificado bueno para otro nombre
        await self.bien(self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=True, secreto="x", ajustes={**self.aj, "puerto": falso.puerto}))
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 503)
        self.assertEqual(falso.binds, [], "ha enviado la contraseña a un servidor sin comprobar")
        ctx3, pem3 = servicios.autoridad(pathlib.Path(self.tmp.name) / "ca3", ("ldap.otro.test",))
        ajeno = await self.servicio(servicios.Ldap(ctx3, True))
        await self.bien(self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=True, secreto="x", ajustes={**self.aj, "puerto": ajeno.puerto, "ca": pem3}))
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 503)
        self.assertEqual(ajeno.binds, [])
        # Solo con elección expresa
        await self.bien(self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=True, secreto=self.l.SERVICIO[1], ajustes={**self.aj, "puerto": ajeno.puerto, "ca": pem3, "comprobar": False}))
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)

    async def test_mismo_usuario_no_se_junta(self):
        await self.montar()
        d = await self.bien(self.admin, "POST", "personas", dict(usuario="ana", nombre="Otra Ana", grupo="G", rol="gestor"))
        s, _, c = await self.entrar("ana", "clave de ana")
        self.assertEqual(s, 200)
        self.assertEqual(((await self.quien(c))["usuario"], (await self.quien(c))["rol"]), ("ana2", "alumno"))
        self.assertEqual((await self.entrar("ana", d["clave"]))[0], 200)
        self.assertEqual(self.persona("ana")["rol"], "gestor")

    async def test_caido_no_estorba(self):
        await self.montar()
        await self.l.cerrar()
        self.assertEqual((await self.entrar("jefa", CLAVE))[0], 200)
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 503)

    async def test_secretos(self):
        i = await self.montar()
        _, d = await self.ped(self.admin, "GET", "acceso/ajustes")
        self.assertNotIn(self.l.SERVICIO[1], json.dumps(d))
        self.assertTrue(d["proveedores"][0]["hay_secreto"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE((self.dir / "secretos.json").stat().st_mode), 0o600)
        for f in self.dir.iterdir():
            if f.is_file() and f.name != "secretos.json": self.assertNotIn(self.l.SERVICIO[1].encode(), f.read_bytes(), f.name)
        # Con el portal abierto en manos de otro no se puede sacar la contraseña apuntando a su servidor
        await self.mal(409, self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=True, ajustes={**self.aj, "servidor": "ladron.test"}))
        await self.mal(409, self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=True, ajustes={**self.aj, "cifrado": "no"}))
        await self.bien(self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro 2", activo=True, ajustes=self.aj))
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)

    async def test_ajustes_malos(self):
        await self.montar()
        for mal in (dict(servidor="ldap://x/"), dict(filtro="(uid=ana)"), dict(filtro="(uid={usuario}"), dict(cifrado=None), dict(categoria="nada"), dict(rol="dios"), dict(grupo_patron="("), dict(ca="hola"), dict(atributo_id="a b"), dict(reglas=[dict(valor="x", rol="dios")])):
            await self.mal(400, self.admin, "POST", "acceso/proveedores", dict(tipo="ldap", nombre="Otro", activo=True, ajustes={**self.aj, **mal}))

    async def test_vincular(self):
        i = await self.montar(alta=False)
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 403)
        c, pid = await self.docente()
        await self.mal(403, c, "POST", f"acceso/vincular/{i}", dict(clave="mal", usuario="ana", clave_externa="clave de ana"))
        await self.mal(403, c, "POST", f"acceso/vincular/{i}", dict(clave=CLAVE, usuario="ana", clave_externa=""))
        await self.bien(c, "POST", f"acceso/vincular/{i}", dict(clave=CLAVE, usuario="ana", clave_externa="clave de ana"))
        # Vinculada a mano: se recalcula también su rol, porque así está configurado
        s, _, e = await self.entrar("ana", "clave de ana")
        self.assertEqual((s, (await self.quien(e))["id"]), (200, pid))
        await self.mal(409, self.admin, "POST", f"acceso/vincular/{i}", dict(clave=CLAVE, usuario="ana", clave_externa="clave de ana"))
        await self.bien(c, "DELETE", f"acceso/vincular/{i}")
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 403)

    async def test_ultimo_admin(self):
        i = await self.montar()
        await self.bien(self.admin, "POST", f"acceso/vincular/{i}", dict(clave=CLAVE, usuario="ana", clave_externa="clave de ana"))
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)
        self.assertEqual(self.persona("jefa")["rol"], "admin")

    async def test_solo_externos(self):
        await self.mal(409, self.admin, "POST", "acceso/ajustes/local", dict(activo=False))
        i = await self.montar()
        c, _ = await self.docente()
        await self.bien(self.admin, "POST", "acceso/ajustes/local", dict(activo=False))
        self.assertEqual((await self.entrar("profe", CLAVE))[0], 401)
        self.assertEqual((await self.entrar("jefa", CLAVE))[0], 200)           # administración nunca se queda fuera
        self.assertEqual((await self.entrar("ana", "clave de ana"))[0], 200)
        await self.mal(409, self.admin, "DELETE", f"acceso/proveedores/{i}")
        await self.mal(409, self.admin, "POST", f"acceso/proveedores/{i}", dict(nombre="Centro", activo=False, ajustes=self.aj))


class Web(Caso):
    """Google y OpenID Connect comparten todo el camino; SAML, la ida y el final."""
    async def montar(self, **aj):
        self.o = await self.servicio(servicios.Oidc())
        self.aj = dict(emisor=self.o.url, cliente=self.o.cliente, alta=True, recalcular=True, rol="alumno", campo_grupos="groups", reglas=[dict(valor="profes", rol="docente", grupo="ASIX")], **aj)
        self.i = (await self.bien(self.admin, "POST", "acceso/proveedores", dict(tipo="oidc", nombre="Cuenta del centro", activo=True, secreto=self.o.secreto, ajustes=self.aj)))["id"]

    async def sigue(self, c, url):
        r = await c.session.get(url, allow_redirects=False)
        return r, r.headers.get("Location", "")

    async def ida(self, c):
        """Hasta que el proveedor devuelve el navegador: la dirección de vuelta, sin abrirla."""
        r, donde = await self.sigue(c, f"{self.base}/api/acceso/ir/{self.i}")
        self.assertTrue(donde.startswith(self.o.url), donde)
        r, donde = await self.sigue(c, donde)
        self.assertTrue(donde.startswith(f"{self.base}/api/acceso/vuelta/{self.i}?"), donde)
        return donde

    async def entra(self, c=None):
        c = c or await self.cliente()
        _, donde = await self.sigue(c, await self.ida(c))
        return donde, c

    async def test_entra(self):
        await self.montar()
        donde, c = await self.entra()
        self.assertEqual(donde, "/")
        p = await self.quien(c)
        self.assertEqual((p["usuario"], p["rol"], p["grupo"], self.persona("eva")["correo"]), ("eva", "docente", "ASIX", "eva@centro.test"))
        # El enlace es por «sub»: cambia el correo y el usuario y sigue siendo la misma cuenta
        self.o.quien |= {"email": "otra@centro.test", "preferred_username": "jefa", "name": "X"}
        _, c2 = await self.entra()
        self.assertEqual((await self.quien(c2))["id"], p["id"])
        # Otra persona con el correo de Eva no entra en su cuenta
        self.o.quien = {"sub": "2002", "email": "eva@centro.test", "email_verified": True, "name": "Falsa", "preferred_username": "eva"}
        _, c3 = await self.entra()
        self.assertEqual((await self.quien(c3))["usuario"], "eva2")

    async def test_galletas(self):
        await self.montar()
        c = await self.cliente()
        r, _ = await self.sigue(c, f"{self.base}/api/acceso/ir/{self.i}")
        g = r.cookies["vdi_ida"]
        self.assertEqual((g["samesite"], bool(g["httponly"]), g["path"]), ("Lax", True, "/api/acceso"))
        r = await c.session.get(f"{self.base}/api/acceso/ir/{self.i}", allow_redirects=False, headers={"X-Forwarded-Proto": "https"})
        self.assertTrue(r.cookies["vdi_ida"]["secure"])

    async def test_state(self):
        await self.montar()
        c = await self.cliente()
        url = URL(await self.ida(c))
        for q in ({**url.query, "state": "otro"}, {k: v for k, v in url.query.items() if k != "state"}):
            _, donde = await self.sigue(c, url.with_query(q))
            self.assertEqual(donde, "/#entrada/caducado")
        # Robo de la vuelta: otro navegador la abre (o la víctima abre la del atacante)
        otro = await self.cliente()
        _, donde = await self.sigue(otro, url)
        self.assertEqual((donde, await self.quien(otro)), ("/#entrada/caducado", None))
        # Y con eso ha quedado gastada para todos
        self.assertEqual((await self.sigue(c, url))[1], "/#entrada/caducado")

    async def test_codigo_reutilizado(self):
        await self.montar()
        c = await self.cliente()
        url = await self.ida(c)
        self.assertEqual((await self.sigue(c, url))[1], "/")
        self.assertEqual((await self.sigue(c, url))[1], "/#entrada/caducado")
        # Un código ya gastado metido en otra ida: el proveedor lo rechaza
        nueva = URL(await self.ida(c))
        self.assertEqual((await self.sigue(c, nueva.update_query(code=URL(url).query["code"])))[1], "/#entrada/proveedor")

    async def test_otro_proveedor(self):
        await self.montar()
        c = await self.cliente()
        url = URL(await self.ida(c))
        self.assertEqual((await self.sigue(c, url.update_query(iss="https://malo.test")))[1], "/#entrada/caducado")
        uno = self.i
        self.i = (await self.bien(self.admin, "POST", "acceso/proveedores", dict(tipo="oidc", nombre="Otro", activo=True, secreto="x", ajustes=self.aj)))["id"]
        url = await self.ida(c)
        self.assertEqual((await self.sigue(c, url.replace(self.i, uno)))[1], "/#entrada/caducado")

    async def test_id_token(self):
        await self.montar()
        t = int(time.time())
        ataques = {"otra audiencia": dict(datos=dict(aud="otra-app")), "varias audiencias sin azp": dict(datos=dict(aud=["pupitre", "otra"])), "azp ajeno": dict(datos=dict(aud=["pupitre", "otra"], azp="otra")),
                   "otro emisor": dict(datos=dict(iss="https://malo.test")), "caducado": dict(datos=dict(exp=t - 3600, iat=t - 7200)), "sin caducidad": dict(quitar=["exp"]), "futuro": dict(datos=dict(iat=t + 7200)),
                   "sin nonce": dict(quitar=["nonce"]), "otro nonce": dict(datos=dict(nonce="x")), "nonce raro": dict(datos=dict(nonce=["x"])), "sin sub": dict(quitar=["sub"]), "at_hash": dict(datos=dict(at_hash="x")),
                   "alg none": dict(firma="none"), "HS256 con la clave pública": dict(firma="HS256"), "otra clave": dict(otra_clave=True), "kid desconocido": dict(otra_clave=True, kid="k9")}
        for nombre, mal in ataques.items():
            self.o.mal = mal
            donde, c = await self.entra()
            self.assertEqual((nombre, donde), (nombre, "/#entrada/permiso"))
            self.assertIsNone(await self.quien(c))
        self.assertIsNone(self.persona("eva"))
        self.o.mal = {}
        self.assertEqual((await self.entra())[0], "/")
        # userinfo de otra persona
        self.o.quien.pop("groups")
        self.o.mal = dict(yo=dict(sub="9", groups=["profes"]))
        self.assertEqual((await self.entra())[0], "/#entrada/permiso")

    async def test_emisor_falso(self):
        await self.montar()
        self.o.mal = dict(emisor="https://malo.test")
        self.x.vivos.clear()
        c = await self.cliente()
        self.assertEqual((await self.sigue(c, f"{self.base}/api/acceso/ir/{self.i}"))[1], "/#entrada/proveedor")

    async def test_dominios(self):
        await self.montar(dominios="centro.test")
        self.assertEqual((await self.entra())[0], "/")
        for cambio in (dict(email="eva@otro.test"), dict(email="eva@centro.test.malo.test"), dict(email="x@malo.test,eva@centro.test", email_verified=False), dict(email="eva@centro.test", email_verified=False), dict(email="eva@centro.test", email_verified="si")):
            self.o.quien |= {"email_verified": True, **cambio}
            self.assertEqual((await self.entra())[0], "/#entrada/permiso", cambio)

    async def test_google_exige_su_organizacion(self):
        aj = dict(cliente="x", alta=True, rol="alumno")
        await self.mal(400, self.admin, "POST", "acceso/proveedores", dict(tipo="google", nombre="Google", activo=True, secreto="s", ajustes=aj))
        await self.mal(400, self.admin, "POST", "acceso/proveedores", dict(tipo="google", nombre="Google", activo=True, secreto="s", ajustes={**aj, "dominios": "centro.test", "reglas": [dict(valor="x", rol="docente")]}))
        await self.bien(self.admin, "POST", "acceso/proveedores", dict(tipo="google", nombre="Google", activo=True, secreto="s", ajustes={**aj, "dominios": "centro.test"}))
        g = externos.Oidc(dict(emisor=externos.GOOGLE, cliente="x", dominios=["centro.test"], campo_grupos="", correo_fiable=False, categoria_atributo="", grupo_atributo=""), "s")
        d = dict(sub="1", email="eva@centro.test", email_verified=True)
        self.assertFalse(g.identidad(d)["correo_fiable"])
        self.assertTrue(g.identidad({**d, "hd": "centro.test"})["correo_fiable"])

    async def test_fijacion_de_sesion(self):
        await self.montar()
        c = await self.cliente()
        c.session.cookie_jar.update_cookies({web.GALLETA: "puesta-por-otro"}, URL(self.base))
        await self.entra(c)
        v = {x.key: x.value for x in c.session.cookie_jar}[web.GALLETA]
        self.assertNotEqual(v, "puesta-por-otro")
        self.assertIsNone(self.p.a.de_sesion("puesta-por-otro"))
        # Entrar otra vez cierra la sesión anterior de ese navegador
        await self.entra(c)
        self.assertIsNone(self.p.a.de_sesion(v))

    async def test_redireccion_abierta(self):
        await self.montar()
        c = await self.cliente()
        for q in ("?siguiente=//malo.test", "?next=https://malo.test", "?redirect_uri=https://malo.test", "?RelayState=https://malo.test"):
            _, donde = await self.sigue(c, f"{self.base}/api/acceso/ir/{self.i}{q}")
            self.assertNotIn("malo.test", donde)
        for ruta in ("vuelta/x?state=a&error=//malo.test", f"vuelta/{self.i}?state=x&error_description=https://malo.test", "fin?f=//malo.test", "ir/..%2f..%2fmalo.test"):
            _, donde = await self.sigue(c, f"{self.base}/api/acceso/{ruta}")
            self.assertTrue(donde.startswith("/#entrada/"), donde)
        # La cabecera Host no decide adónde vuelve el proveedor
        r = await c.session.get(f"{self.base}/api/acceso/ir/{self.i}", allow_redirects=False, headers={"Host": "malo.test"})
        self.assertNotIn("malo.test", r.headers["Location"])

    async def test_clave_de_registro(self):
        await self.montar(dominios="centro.test")
        await self.bien(self.admin, "POST", f"acceso/proveedores/{self.i}", dict(nombre="Centro", activo=True, ajustes={**self.aj, "alta": False}))
        donde, c = await self.entra()
        self.assertEqual((donde, await self.quien(c)), ("/#registro/externo", None))
        k = (await self.bien(self.admin, "POST", "acceso/inscripciones", dict(grupo="SMX 1A", rol="alumno", dias=1, maximo=1)))["clave"]
        self.assertEqual((await self.bien(c, "POST", "acceso/registro/mirar", dict(clave=k)))["externo"]["nombre"], "Eva Ruiz")
        await self.mal(409, await self.cliente(), "POST", "acceso/registro", dict(clave=k, externo=True, nombre="X"))
        await self.bien(c, "POST", "acceso/registro", dict(clave=k, externo=True))
        self.assertEqual(((await self.quien(c))["rol"], (await self.quien(c))["grupo"]), ("alumno", "SMX 1A"))

    async def test_vincular(self):
        await self.montar()
        c, pid = await self.docente()
        await self.mal(403, c, "POST", f"acceso/vincular/{self.i}", dict(clave="mal"))
        d = await self.bien(c, "POST", f"acceso/vincular/{self.i}", dict(clave=CLAVE))
        # El atacante manda a la víctima su propia ida de vincular: sin su galleta no vale
        _, vuelta = await self.sigue(c, d["ir"])
        self.assertEqual((await self.sigue(await self.cliente(), vuelta))[1], "/#entrada/caducado")
        d = await self.bien(c, "POST", f"acceso/vincular/{self.i}", dict(clave=CLAVE))
        _, vuelta = await self.sigue(c, d["ir"])
        self.assertEqual((await self.sigue(c, vuelta))[1], "/#vinculada")
        _, e = await self.entra()
        self.assertEqual((await self.quien(e))["id"], pid)
        self.assertEqual([x["nombre"] for x in (await self.bien(c, "GET", "acceso/cuenta"))["vinculadas"]], ["Cuenta del centro"])

    async def test_inactiva_y_mantenimiento(self):
        await self.montar()
        _, c = await self.entra()
        await self.bien(self.admin, "POST", "acceso/ajustes/mantenimiento", {"global": True})
        self.assertEqual((await self.entra())[0], "/#entrada/mantenimiento")
        await self.bien(self.admin, "POST", "acceso/ajustes/mantenimiento", {"global": False})
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE usuario='eva'")
        self.assertEqual((await self.entra())[0], "/#entrada/inactiva")
        self.assertEqual((await self.ped(c, "GET", "estado"))[0], 401)

    # SAML
    async def saml(self, **aj):
        self.s = await self.servicio(servicios.Saml())
        self.ajs = dict(metadatos_url=self.s.url + "/metadatos", alta=True, rol="", atributo_grupos="grupos", reglas=[dict(valor="profes", rol="docente")], **aj)
        self.i = (await self.bien(self.admin, "POST", "acceso/proveedores", dict(tipo="saml", nombre="Portal del centro", activo=True, ajustes=self.ajs)))["id"]

    async def entra_saml(self, c=None, hasta=None):
        c = c or await self.cliente()
        _, donde = await self.sigue(c, f"{self.base}/api/acceso/ir/{self.i}")
        self.assertTrue(donde.startswith(self.s.url + "/sso?"), donde)
        t = html.unescape(await (await c.session.get(donde)).text())
        acs, resp, relay = re.search('action="([^"]+)"', t)[1], re.search('name="SAMLResponse" value="([^"]+)"', t)[1], re.search('name="RelayState" value="([^"]+)"', t)[1]
        # Llega como un formulario de otra web: sin las galletas del portal y con otro origen
        ajeno = await self.cliente()
        r = await ajeno.session.post(acs, data=dict(SAMLResponse=resp, RelayState=relay), headers={"Origin": self.s.url}, allow_redirects=False)
        self.assertEqual(r.status, 303)
        self.enviado = acs, resp, relay
        donde = r.headers["Location"]
        if donde.startswith("/api/acceso/fin?") and hasta != "fin":
            _, donde = await self.sigue(c, self.base + donde)
        return donde, c

    async def test_saml(self):
        await self.saml()
        donde, c = await self.entra_saml()
        self.assertEqual(donde, "/")
        p = await self.quien(c)
        self.assertEqual((p["usuario"], p["nombre"], p["rol"], self.persona("gil")["correo"]), ("gil", "Gil Roca", "docente", "gil@centro.test"))
        # Repetir la misma respuesta no vale, ni el último paso desde otro navegador
        acs, resp, relay = self.enviado
        r = await c.session.post(acs, data=dict(SAMLResponse=resp, RelayState=relay), allow_redirects=False)
        self.assertEqual(r.headers["Location"], "/#entrada/caducado")
        donde, _ = await self.entra_saml(hasta="fin")
        otro = await self.cliente()
        self.assertEqual((await self.sigue(otro, self.base + donde))[1], "/#entrada/caducado")
        self.assertIsNone(await self.quien(otro))
        r = await c.session.get(f"{self.base}/api/acceso/saml/{self.i}/metadatos")
        self.assertIn("AssertionConsumerService", await r.text())

    async def test_saml_firmando(self):
        await self.saml(firmar=True)
        _, donde = await self.sigue(await self.cliente(), f"{self.base}/api/acceso/ir/{self.i}")
        self.assertIn("Signature=", donde)
        self.assertEqual((await self.entra_saml())[0], "/")

    async def test_saml_ataques(self):
        await self.saml()
        ataques = {"sin firma": dict(sin_firma=True), "otra clave": dict(otra_clave=True), "nombre cambiado": dict(tocar=("id-gil", "id-jefa")), "rol cambiado": dict(tocar=("Gil Roca", "Otro")), "otro destinatario": dict(destinatario="https://otra.test"),
                   "sin destinatario": dict(sin_destinatario=True), "otro emisor": dict(emisor="https://malo.test"), "caducada": dict(desfase=-3600), "futura": dict(desfase=3600), "otra petición": dict(peticion="_otra"), "sin petición": dict(peticion=""),
                   "firma envuelta": dict(envolver="junta"), "entidades": dict(delante='<!DOCTYPE x [<!ENTITY a "b">]>'), "comentario en el nombre": dict(tocar=("id-gil", "id-g<!-- -->il x"))}
        for nombre, mal in ataques.items():
            self.s.mal = mal
            donde, c = await self.entra_saml()
            self.assertEqual((nombre, donde), (nombre, "/#entrada/proveedor"))
            self.assertIsNone(await self.quien(c))
        self.assertIsNone(self.persona("gil"))
        self.s.mal = dict(formato="urn:oasis:names:tc:SAML:2.0:nameid-format:transient")
        self.assertEqual((await self.entra_saml())[0], "/#entrada/proveedor")
        self.s.mal = {}
        self.assertEqual((await self.entra_saml())[0], "/")

    async def test_saml_comentario_firmado(self):
        """El comentario dentro del nombre no debe recortarlo: «id-jefa<!-- -->.malo» no es «id-jefa»."""
        await self.saml()
        self.s.mal = dict(nombre="id-jefa<!-- -->.malo")
        await self.entra_saml()
        ext = [x["externo"] for x in self.p.a.todos("SELECT externo FROM identidades")]
        self.assertFalse([x for x in ext if x.endswith("|id-jefa")], ext)


class Cuentas(Caso):
    async def test_inscripciones(self):
        c, _ = await self.docente()
        for mal, est in ((dict(grupo="Otro"), 403), (dict(rol="docente"), 403), (dict(rol="gestor"), 400), (dict(rol="admin"), 400), (dict(dias=0), 400), (dict(maximo=10**6), 400), (dict(grupo=""), 400)):
            await self.mal(est, c, "POST", "acceso/inscripciones", {**dict(grupo="SMX 1A", rol="alumno", dias=7, maximo=2), **mal})
        k = (await self.bien(c, "POST", "acceso/inscripciones", dict(grupo="SMX 1A", rol="alumno", dias=7, maximo=2)))["clave"]
        n = [await self.cliente() for _ in range(3)]
        d = await self.bien(n[0], "POST", "acceso/registro/mirar", dict(clave=k[:4].lower() + "-" + k[4:]))
        self.assertEqual((d["grupo"], d["rol"], d["externo"]), ("SMX 1A", "alumno", None))
        await self.mal(400, n[0], "POST", "acceso/registro", dict(clave=k, nombre="Uno", usuario="uno", nueva="corta"))
        await self.mal(409, n[0], "POST", "acceso/registro", dict(clave=k, nombre="Uno", usuario="jefa", nueva=CLAVE))
        # A la vez, y ni uno más de los permitidos
        r = await asyncio.gather(*(self.ped(x, "POST", "acceso/registro", dict(clave=k, nombre=f"P{i}", usuario=f"persona{i}", nueva=CLAVE, rol="admin", grupo="Otro")) for i, x in enumerate(n)))
        self.assertEqual(sorted(x[0] for x in r)[:2], [200, 200])
        self.assertIn(sorted(x[0] for x in r)[2], (404, 409))
        l = self.p.a.todos("SELECT rol, grupo FROM personas WHERE usuario LIKE 'persona%'")
        self.assertEqual(l, [dict(rol="alumno", grupo="SMX 1A")] * 2)
        await self.mal(404, await self.cliente(), "POST", "acceso/registro/mirar", dict(clave=k))

    async def test_inscripcion_pierde_valor(self):
        c, pid = await self.docente()
        k = (await self.bien(c, "POST", "acceso/inscripciones", dict(grupo="SMX 1A", rol="alumno", dias=7, maximo=9)))["clave"]
        nadie = await self.cliente()
        self.p.a.hacer("DELETE FROM docencia WHERE persona=?", pid)
        await self.mal(404, nadie, "POST", "acceso/registro/mirar", dict(clave=k))
        self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", pid, "SMX 1A")
        await self.bien(nadie, "POST", "acceso/registro/mirar", dict(clave=k))
        self.p.a.hacer("UPDATE inscripciones SET caduca=?", time.time() - 1)
        await self.mal(404, nadie, "POST", "acceso/registro/mirar", dict(clave=k))
        otro, _ = await self.docente("otro", "ASIX")
        self.assertEqual(await self.bien(otro, "GET", "acceso/inscripciones"), [])
        await self.mal(404, otro, "DELETE", "acceso/inscripciones/1")

    async def test_freno_del_registro(self):
        c = await self.cliente()
        est = [(await self.ped(c, "POST", "acceso/registro/mirar", dict(clave=f"AAAA{i:04}")))[0] for i in range(32)]
        self.assertEqual((est[0], est[-1]), (404, 429))

    async def test_claves_api(self):
        c, pid = await self.docente()
        await self.mal(403, c, "POST", "acceso/claves", dict(nombre="guion", dias=30, clave="mal"))
        k = (await self.bien(c, "POST", "acceso/claves", dict(nombre="guion", dias=30, permiso="todo", clave=CLAVE)))["clave"]
        self.assertNotIn(k.encode(), b"".join(f.read_bytes() for f in self.dir.iterdir() if f.is_file()))
        self.assertNotIn(k, json.dumps(await self.bien(c, "GET", "acceso/claves")))
        s, d = await self.api("GET", "estado", k)
        self.assertEqual((s, d["docencia"]), (200, ["SMX 1A"]))
        # Mismos permisos que la persona, sin Origin
        self.assertEqual((await self.api("POST", "personas", k, dict(usuario="x1", nombre="X", rol="alumno")))[0], 403)
        self.assertEqual((await self.api("POST", "acceso/avisos", k, dict(titulo="Hola", tono="info", destinos=[dict(con="grupo", valor="general/SMX 1A")])))[0], 201)
        self.assertEqual((await self.api("GET", "acceso/ajustes", k))[0], 403)
        # No sirve para quedarse con la cuenta
        for m, r in (("POST", "acceso/claves"), ("POST", "acceso/mudanza/salida"), ("POST", "acceso/cuenta/correo"), ("DELETE", "acceso/claves/1")):
            self.assertEqual((await self.api(m, r, k, dict(nombre="otra", dias=1, clave=CLAVE)))[0], 403, r)
        # Una mala no cae en la sesión del navegador, y esta sigue exigiendo el origen
        r = await c.post("/api/acceso/avisos", json={}, headers={"Authorization": "Bearer pup_mala"})
        self.assertEqual(r.status, 401)
        self.assertEqual((await self.ped(c, "POST", "acceso/avisos", {}, origen=False))[0], 403)
        for mala in ("", "pup_", k[:-1], k + "x", "x" * 5000):
            self.assertEqual((await self.api("GET", "estado", mala))[0], 401)
        rutas = (await self.api("GET", "acceso/rutas", k))[1]
        hay = {(x["metodo"], x["ruta"]) for x in rutas}
        self.assertIn(("POST", "/api/escritorios"), hay)
        self.assertFalse(hay & {("POST", "/api/acceso/claves"), ("POST", "/api/clave"), ("POST", "/api/acceso/recuperar")})
        self.assertFalse([x for x in rutas if x["rol"] in ("gestor", "admin") or not x["que"]])
        # Caduca, y se anula al cambiar la contraseña, al bajar de rol y al desactivar la cuenta
        self.p.a.hacer("UPDATE personas SET rol='alumno' WHERE id=?", pid)
        self.assertEqual((await self.api("GET", "estado", k))[0], 401)
        self.p.a.hacer("UPDATE personas SET rol='docente', activa=0 WHERE id=?", pid)
        self.assertEqual((await self.api("GET", "estado", k))[0], 401)
        self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", pid)
        self.assertEqual((await self.api("GET", "estado", k))[0], 200)
        await self.bien(self.admin, "POST", f"personas/{pid}/clave")
        self.assertEqual((await self.api("GET", "estado", k))[0], 401)
        self.assertEqual(self.p.a.todos("SELECT * FROM claves_api"), [])

    async def test_actividad_dice_con_que_clave(self):
        c, _ = await self.docente()
        k = (await self.bien(c, "POST", "acceso/claves", dict(nombre="Mi guion", dias=30, permiso="todo", clave=CLAVE)))["clave"]
        aviso = dict(tono="info", destinos=[dict(con="grupo", valor="general/SMX 1A")])
        await self.api("POST", "acceso/avisos", k, dict(aviso, titulo="Con clave"))
        await self.bien(c, "POST", "acceso/avisos", dict(aviso, titulo="A mano (con la clave de API Mi guion)"))
        r = await self.bien(self.admin, "GET", "registro")
        con, sin = [next(f for f in r["filas"] if t in f["que"]) for t in ("«Con clave»", "«A mano")]
        self.assertEqual((con["quien"], con["llave"], sin["quien"], sin["llave"]), (con["quien"], f"Mi guion (…{k[-4:]})", con["quien"], None))      # quien escribe el texto no puede fingirla
        self.assertNotIn(k, json.dumps(r))
        self.assertEqual([f["n"] for f in (await self.bien(self.admin, "GET", "registro?texto=mi guion (")) ["filas"] if f["llave"]], [con["n"]])
        x = await self.admin.get("/api/registro?csv=1"); t = (await x.read()).decode("utf-8-sig")
        self.assertIn("clave_de_api", t.splitlines()[0]); self.assertIn("Mi guion (", t); self.assertNotIn(k, t)

    async def test_permiso_de_la_clave(self):
        c, pid = await self.docente()
        ana = self.p.a.crear_persona("ana2", "Ana", "SMX 1A", "alumno", "una clave larga")[0]
        eva = self.p.a.crear_persona("eva2", "Eva", "SMX 9Z", "alumno", "una clave larga")[0]
        mio, suyo, ajeno = [await self.crear(x, encender=False) for x in (pid, ana, eva)]
        for i in (mio, suyo, ajeno): await self.hasta(i, "apagado")
        await self.mal(400, c, "POST", "acceso/claves", dict(nombre="x", dias=1, clave=CLAVE, permiso="root"))
        k = {x: (await self.bien(c, "POST", "acceso/claves", dict(nombre=x, dias=30, clave=CLAVE, permiso=x)))["clave"] for x in ("lectura", "asistente", "todo")}
        # La de antes de este cambio, sin permiso apuntado, sigue valiendo para todo
        self.p.a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca) VALUES(?,?,?,?,?,?)", acceso_cuentas.huella("api", "pup_antigua"), "vieja", "igua", pid, 1, time.time() + 99)
        self.assertEqual((await self.api("POST", "grupo", "pup_antigua", dict(grupo="SMX 1A", accion="apagar")))[0], 200)
        pide = lambda cual, m, r, d=None: self.api(m, r, k[cual], d)
        for cual in k: self.assertEqual((await pide(cual, "GET", "estado"))[0], 200)
        # Leer es leer: ni una sola ruta que cambie algo, ni la pantalla en directo, que deja teclear
        rutas = [(x.method, x.resource.canonical, x.handler) for x in self.app.router.routes() if x.resource and x.resource.canonical.startswith("/api/")]
        self.assertFalse([r for r in rutas if r[0] not in ("GET", "HEAD") and self.p.por_nombre["acceso"].permiso_de(*r) == "lectura"])
        for r in (f"escritorios/{mio}/pantalla", f"escritorios/{mio}/aula", "acceso/avisos", "registro"): self.assertEqual((await pide("lectura", "GET", r))[0], 403, r)
        for m, r in (("POST", f"escritorios/{mio}/encender"), ("POST", "escritorios"), ("DELETE", f"escritorios/{mio}"), ("POST", "clase"), ("POST", "salir"), ("POST", "ayuda")): self.assertEqual((await pide("lectura", m, r, {}))[0], 403, r)
        # El asistente: lo suyo, sin destruir; lo de su alumnado, mirar y encender; lo ajeno no existe
        for m, r in (("DELETE", f"escritorios/{mio}"), ("POST", f"escritorios/{mio}/restaurar"), ("POST", f"escritorios/{mio}/forzar"), ("POST", "grupo"), ("POST", "clase"), ("POST", f"discos/{mio}/puntos/x/volver"),
                     ("DELETE", f"discos/{mio}/puntos/x"), ("POST", "tareas/x/repartir"), ("DELETE", "tareas/x"), ("DELETE", "plantillas/x"), ("POST", "papelera/vaciar"), ("POST", "acceso/avisos")):
            self.assertEqual((await pide("asistente", m, r, {}))[0], 403, r)
        self.assertEqual((await pide("asistente", "POST", f"escritorios/{suyo}/encender", {}))[0], 200); await self.hasta(suyo, "listo")
        s, d = await pide("asistente", "POST", f"escritorios/{suyo}/apagar", {}); self.assertEqual((s, d["falta_permiso"]), (403, suyo))
        self.assertEqual((await pide("asistente", "POST", f"discos/{suyo}/puntos", dict(nombre="p", parar=True)))[0], 403)
        self.assertEqual((await pide("asistente", "POST", "plantillas", dict(escritorio=suyo, nombre="Robada")))[0], 403)
        self.assertEqual((await pide("asistente", "POST", "escritorios", dict(nombre="E", dueno=ana, plantilla="debian13xfce", ram=1024, cpu=1, red="internet")))[0], 403)
        self.assertEqual(self.p.a.escritorio(suyo)["estado"], "listo")
        for r in ("apagar", "encender"): self.assertEqual((await pide("asistente", "POST", f"escritorios/{ajeno}/{r}", {}))[0], 404)
        for r, e in (("encender", "listo"), ("apagar", "apagado")): self.assertEqual((await pide("asistente", "POST", f"escritorios/{mio}/{r}", {}))[0], 200); await self.hasta(mio, e)
        self.assertEqual((await pide("todo", "POST", f"escritorios/{suyo}/apagar", {}))[0], 200)
        # La referencia de cada una solo enseña lo suyo
        n = {x: {(y["metodo"], y["ruta"]) for y in (await pide(x, "GET", "acceso/rutas"))[1]} for x in k}
        self.assertTrue(n["lectura"] < n["asistente"] < n["todo"]); self.assertNotIn(("DELETE", "/api/escritorios/{id}"), n["asistente"])

    async def test_alumnado_sin_api(self):
        c, _ = await self.alumno_listo("ana")
        await self.mal(403, c, "POST", "acceso/claves", dict(nombre="x", dias=1, clave="mi clave propia"))
        await self.mal(403, c, "GET", "acceso/rutas")

    # Correo
    async def smtp(self, modo="starttls"):
        ctx, pem = servicios.autoridad(pathlib.Path(self.tmp.name) / "ca")
        self.m = await self.servicio(servicios.Smtp(ctx, modo, ("pupitre", "clave del correo") if modo != "no" else None))
        await self.bien(self.admin, "POST", "acceso/ajustes/correo", dict(servidor="127.0.0.1", puerto=self.m.puerto, cifrado=modo, ca=pem, usuario="pupitre" if modo != "no" else "", clave="clave del correo" if modo != "no" else None, remitente="pupitre@centro.test"))

    async def cartas(self, n):
        for _ in range(200):
            if len(self.m.cartas) >= n and not self.x.pendientes: break
            await asyncio.sleep(0.02)
        self.assertEqual(len(self.m.cartas), n)
        return self.m.cartas

    async def test_recuperar(self):
        await self.mal(409, self.admin, "POST", "acceso/recuperar", dict(cuenta="ana"))
        await self.smtp()
        c, pid = await self.alumno_listo("ana")
        await self.bien(self.admin, "POST", f"acceso/personas/{pid}", dict(correo="ana@casa.test"))
        nadie = await self.cliente()
        igual = [await self.ped(nadie, "POST", "acceso/recuperar", dict(cuenta=x)) for x in ("ana", "no-existe", "nadie@casa.test", "")]
        self.assertEqual(igual, [igual[0]] * 4)
        [carta] = await self.cartas(1)
        self.assertEqual((carta["para"], carta["cifrada"]), (["ana@casa.test"], True))
        f = re.search(r"#recuperar/(\S+)", carta["texto"])[1]
        self.assertIn(self.base + "/#recuperar/", carta["texto"])
        self.assertNotIn(f.encode(), b"".join(x.read_bytes() for x in self.dir.iterdir() if x.is_file()))
        await self.mal(400, nadie, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva="corta"))
        await self.mal(410, nadie, "POST", "acceso/recuperar/poner", dict(ficha=f + "x", nueva=CLAVE))
        r = await asyncio.gather(*(self.ped(nadie, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva=CLAVE)) for _ in range(3)))
        self.assertEqual(sorted(x[0] for x in r), [200, 410, 410])
        self.assertEqual((await self.ped(c, "GET", "estado"))[0], 401)          # la sesión vieja se cierra
        self.assertEqual((await self.entrar("ana", CLAVE))[0], 200)
        # Un enlace nuevo anula el anterior; caduca a los 30 minutos
        for _ in range(2): await self.bien(nadie, "POST", "acceso/recuperar", dict(cuenta="ANA@casa.test"))
        f1, f2 = (re.search(r"#recuperar/(\S+)", x["texto"])[1] for x in (await self.cartas(3))[1:])
        vivas = [bool(self.x.ficha_ver("clave", x)) for x in (f1, f2)]
        self.assertEqual(sorted(vivas), [False, True])
        self.p.a.hacer("UPDATE fichas SET caduca=caduca-1800")
        await self.mal(410, nadie, "POST", "acceso/recuperar/poner", dict(ficha=f2, nueva=CLAVE))

    async def test_recuperar_no_manda_a_externas_ni_inunda(self):
        await self.smtp("no")
        _, pid = await self.alumno_listo("ana")
        self.p.a.hacer("UPDATE personas SET correo='ana@casa.test', clave=? WHERE id=?", EXTERNA, pid)
        await self.bien(await self.cliente(), "POST", "acceso/recuperar", dict(cuenta="ana"))
        await self.cartas(0)
        self.p.a.hacer("UPDATE personas SET correo='jefa@casa.test' WHERE usuario='jefa'")
        for _ in range(12): await self.bien(await self.cliente(), "POST", "acceso/recuperar", dict(cuenta="jefa"))
        await asyncio.sleep(0.3)
        self.assertLess(len(self.m.cartas), 7)

    async def test_correo_propio(self):
        await self.smtp("tls")
        c, pid = await self.alumno_listo("ana")
        for malo in ("x", "a@b", "a@b.c\r\nBcc: x@y.z", "a b@c.de", "<a@b.cd>"):
            await self.mal(400, c, "POST", "acceso/cuenta/correo", dict(correo=malo, clave="mi clave propia"))
        await self.mal(403, c, "POST", "acceso/cuenta/correo", dict(correo="ana@casa.test", clave="mal"))
        await self.bien(c, "POST", "acceso/cuenta/correo", dict(correo="ana@casa.test", clave="mi clave propia"))
        self.assertEqual(self.persona("ana")["correo"], "")
        f = re.search(r"#correo/(\S+)", (await self.cartas(1))[0]["texto"])[1]
        await self.mal(410, c, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva=CLAVE))        # una ficha de un tipo no vale para otro
        await self.bien(await self.cliente(), "POST", "acceso/correo/confirmar", dict(ficha=f))
        self.assertEqual(self.persona("ana")["correo"], "ana@casa.test")
        await self.mal(410, c, "POST", "acceso/correo/confirmar", dict(ficha=f))

    async def test_correo_sin_cifrar_no_lleva_clave(self):
        await self.mal(400, self.admin, "POST", "acceso/ajustes/correo", dict(servidor="127.0.0.1", cifrado="no", usuario="x", clave="y", remitente="a@b.cd"))
        await self.smtp()
        await self.mal(409, self.admin, "POST", "acceso/ajustes/correo", dict(servidor="ladron.test", cifrado="tls", usuario="pupitre", remitente="a@b.cd"))
        self.assertNotIn("clave del correo", json.dumps(await self.bien(self.admin, "GET", "acceso/ajustes")))

    # Mudanza
    async def test_mudanza(self):
        c1, p1 = await self.docente("vieja")
        c2, p2 = await self.docente("nueva", "ASIX")
        i = await self.crear(p1, encender=False)
        await self.hasta(i, "apagado")
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('t1','T','vdi-plantilla-t1.qcow2','lista',0,?)", p1)
        await self.mal(403, c1, "POST", "acceso/mudanza/salida", dict(clave="mal"))
        viejo = (await self.bien(c1, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        k = (await self.bien(c1, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        await self.mal(404, c2, "POST", "acceso/mudanza/mirar", dict(codigo=viejo))
        await self.mal(409, c1, "POST", "acceso/mudanza/entrada", dict(codigo=k))
        al, _ = await self.alumno_listo("ana")
        await self.mal(409, al, "POST", "acceso/mudanza/entrada", dict(codigo=k))
        self.assertEqual((await self.bien(c2, "POST", "acceso/mudanza/mirar", dict(codigo=k)))["escritorios"], ["E"])
        # Si una cuota lo impide a mitad, no se mueve nada y el código sigue valiendo
        parte = self.p.partes[0]
        def llena(persona, tipo, datos):
            if tipo == "plantilla": raise Problema("No caben más plantillas.", 409)
        with mock.patch.object(parte, "antes_de_crear", llena):
            await self.mal(409, c2, "POST", "acceso/mudanza/entrada", dict(codigo=k))
        self.assertEqual(self.p.a.escritorio(i)["dueno"], p1)
        self.assertEqual(await self.bien(c2, "POST", "acceso/mudanza/entrada", dict(codigo=k)), dict(escritorios=1, plantillas=1))
        self.assertEqual((self.p.a.escritorio(i)["dueno"], self.p.a.uno("SELECT dueno FROM plantillas WHERE id='t1'")["dueno"]), (p2, p2))
        await self.mal(404, c2, "POST", "acceso/mudanza/entrada", dict(codigo=k))

    async def test_mudanza_limites(self):
        c, pid = await self.docente()
        i = await self.crear(pid)
        await self.hasta(i, "listo")
        k = (await self.bien(c, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        await self.mal(409, self.admin, "POST", "acceso/mudanza/entrada", dict(codigo=k))       # encendido
        ka = (await self.bien(self.admin, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        await self.mal(409, c, "POST", "acceso/mudanza/entrada", dict(codigo=ka))               # de administración a docente
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        self.p.a.hacer("UPDATE personas SET categoria='otra' WHERE id=?", pid)
        await self.mal(409, self.admin, "POST", "acceso/mudanza/mirar", dict(codigo=k))
        self.p.a.hacer("UPDATE fichas SET caduca=0")
        await self.mal(404, self.admin, "POST", "acceso/mudanza/mirar", dict(codigo=k))


class Avisos(Caso):
    async def test_destinos(self):
        c, _ = await self.docente()
        al, pid = await self.alumno_listo("ana")
        self.p.a.hacer("UPDATE personas SET grupo='SMX 1A' WHERE id=?", pid)
        otro, _ = await self.alumno_listo("beto")
        a = dict(titulo="Examen", texto="Mañana\na las 9", tono="ojo", destinos=[dict(con="grupo", valor="general/SMX 1A")])
        for d in ([dict(con="todos")], [dict(con="rol", valor="alumno")], [dict(con="categoria", valor="general")], [dict(con="grupo", valor="general/Otro")], [dict(con="grupo", valor="otra/SMX 1A")], [dict(con="persona", valor="1")]):
            await self.mal(403, c, "POST", "acceso/avisos", {**a, "destinos": d})
        await self.mal(403, c, "POST", "acceso/avisos", {**a, "donde": "entrada"})
        await self.mal(403, al, "POST", "acceso/avisos", a)
        for mal in (dict(enlace="javascript:alert(1)"), dict(enlace="//x"), dict(titulo=""), dict(tono="x"), dict(desde=2000, hasta=1000), dict(hasta="mañana")):
            await self.mal(400, c, "POST", "acceso/avisos", {**a, **mal})
        i = (await self.bien(c, "POST", "acceso/avisos", a))["id"]
        ve = lambda x: self.bien(x, "GET", "estado")
        self.assertEqual([x["titulo"] for x in (await ve(al))["avisos"]], ["Examen"])
        self.assertEqual(((await ve(otro))["avisos"], (await ve(self.admin))["avisos"]), ([], []))
        await self.bien(al, "POST", f"acceso/avisos/{i}/visto")
        self.assertEqual((await ve(al))["avisos"], [])
        # Fechas
        await self.bien(c, "POST", f"acceso/avisos/{i}", {**a, "desde": time.time() + 100})
        self.assertEqual((await ve(al))["avisos"], [])
        await self.bien(c, "POST", f"acceso/avisos/{i}", {**a, "desde": time.time() - 100, "hasta": time.time() + 100})
        self.assertEqual(len((await ve(al))["avisos"]), 1)
        ajeno, _ = await self.docente("otro", "ASIX")
        await self.mal(404, ajeno, "DELETE", f"acceso/avisos/{i}")
        await self.bien(self.admin, "POST", "acceso/avisos", dict(titulo="Para todos", tono="info", destinos=[dict(con="todos")]))
        self.assertEqual(len((await ve(self.admin))["avisos"]), 1)

    async def test_mensaje_de_entrada(self):
        await self.bien(self.admin, "POST", "acceso/avisos", dict(donde="entrada", titulo="Obras", tono="mal", texto="<b>x</b>"))
        d = await self.bien(await self.cliente(), "GET", "acceso/entrada")
        self.assertEqual(([x["titulo"] for x in d["mensajes"]], d["formulario"], d["recuperar"]), (["Obras"], True, False))

    async def test_condiciones(self):
        c, _ = await self.alumno_listo("ana")
        await self.bien(self.admin, "POST", "acceso/ajustes/condiciones", dict(activas=True, texto="Uno\n\nDos"))
        s, d = await self.ped(c, "GET", "estado")
        self.assertEqual((s, d["pendiente"]), (403, "condiciones"))
        self.assertEqual((await self.ped(c, "GET", "yo"))[1]["pendiente"], "condiciones")
        await self.mal(403, c, "POST", "escritorios", {})
        v = (await self.bien(c, "GET", "acceso/condiciones"))["version"]
        await self.mal(409, c, "POST", "acceso/condiciones", dict(version=v + 1))
        await self.bien(c, "POST", "acceso/condiciones", dict(version=v))
        await self.bien(c, "GET", "estado")
        await self.bien(self.admin, "GET", "estado")
        await self.bien(self.admin, "POST", "acceso/ajustes/condiciones", dict(activas=True, texto="Uno\n\nDos con una errata menos", repetir=False))
        await self.bien(c, "GET", "estado")
        await self.bien(self.admin, "POST", "acceso/ajustes/condiciones", dict(activas=True, texto="Otras"))
        await self.mal(403, c, "GET", "estado")

    async def test_mantenimiento(self):
        c, pid = await self.alumno_listo("ana")
        i = await self.crear(pid, encender=False)
        await self.hasta(i, "apagado")
        await self.bien(self.admin, "POST", "acceso/ajustes/mantenimiento", {"global": True, "texto": "Volvemos a las 10"})
        self.assertEqual((await self.mal(401, c, "GET", "estado"))["error"], "Volvemos a las 10")
        self.assertIsNone(await self.quien(c))
        ficha = next(x.value for x in c.session.cookie_jar if x.key.startswith("vdi")); r = await (await c.get("/api/yo", headers={web.MARCA: web.marca(ficha)})).json()
        self.assertNotIn("otra", r)         # si se le ofreciera seguir, la página se quedaría dando vueltas
        self.assertEqual((await self.entrar("ana", "mi clave propia"))[0], 503)
        self.assertEqual((await self.entrar("ana", "mal"))[0], 401)
        await self.mal(503, self.admin, "POST", f"escritorios/{i}/encender", {})
        self.assertEqual((await self.bien(await self.cliente(), "GET", "acceso/entrada"))["mantenimiento"], "Volvemos a las 10")
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        await self.bien(self.admin, "POST", "acceso/ajustes/mantenimiento", {"categorias": ["otra"]})
        await self.bien(c, "GET", "estado")
        await self.bien(self.admin, "POST", f"escritorios/{i}/encender", {})
        self.p.a.hacer("UPDATE personas SET categoria='otra' WHERE id=?", pid)
        await self.mal(401, c, "GET", "estado")
        await self.mal(400, self.admin, "POST", "acceso/ajustes/mantenimiento", {"categorias": ["nada"]})

    async def test_solo_admin(self):
        c, _ = await self.docente()
        for m, r in (("GET", "acceso/ajustes"), ("POST", "acceso/ajustes/local"), ("POST", "acceso/proveedores"), ("DELETE", "acceso/proveedores/x"), ("POST", "acceso/proveedores/x/probar"), ("POST", "acceso/correo/probar")):
            await self.mal(403, c, m, r, {})
        for r in ("https://u:p@x.test", "ftp://x", "https://x.test/a", "https://x.test?b", "x"):
            await self.mal(400, self.admin, "POST", "acceso/ajustes/direccion", dict(direccion=r))
        for r in ("http://malo.test", "https://u:p@x.test", "file:///etc/passwd"):
            await self.mal(400, self.admin, "POST", "acceso/proveedores", dict(tipo="oidc", nombre="X", ajustes=dict(emisor=r, cliente="c")))


class Https(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def nuevo(self, **e):
        return tls.desde_entorno({"VDI_TLS": "propio", "VDI_NOMBRES": "localhost,127.0.0.1", **e}.get, self.dir / "datos")

    def test_nada_por_defecto(self):
        self.assertIsNone(tls.desde_entorno({}.get, self.dir))
        for e in ({"VDI_CERT": "x"}, {"VDI_TLS": "si"}, ):
            with self.assertRaises(SystemExit): tls.desde_entorno(e.get, self.dir)

    def test_autoridad(self):
        t = self.nuevo()
        r = self.dir / "datos/tls/raiz.pem"
        if os.name == "posix": self.assertEqual(stat.S_IMODE(r.stat().st_mode), 0o600)
        uno, serv = r.read_bytes(), (self.dir / "datos/tls/servidor.pem").read_bytes()
        self.assertNotIn(b"PRIVATE", t.raiz())
        self.nuevo()
        self.assertEqual((uno, serv), (r.read_bytes(), (self.dir / "datos/tls/servidor.pem").read_bytes()))
        # Otro nombre: la raíz solo vale para los suyos, así que se hace otra
        self.nuevo(VDI_NOMBRES="pupitre.test")
        self.assertNotEqual(uno, r.read_bytes())
        # Un archivo a medias no impide arrancar
        r.write_bytes(b"roto")
        self.nuevo()

    async def test_portal(self):
        t = self.nuevo()
        with mock.patch.dict(os.environ, {}):
            app = web.montar(self.dir / "datos", test_portal.Falso(), tls=t)
        srv = TestServer(app, scheme="https")
        await srv.start_server(ssl=t.ctx)
        ctx = ssl.create_default_context(cadata=t.raiz())
        c = TestClient(srv, cookie_jar=CookieJar(unsafe=True))
        try:
            base = f"https://127.0.0.1:{srv.port}"
            cod = (self.dir / "datos/codigo-instalacion").read_text()
            r = await c.session.post(base + "/api/configurar", json=dict(codigo=cod, usuario="jefa", nombre="J", clave=CLAVE), headers={"Origin": base}, ssl=ctx)
            self.assertEqual(r.status, 200, await r.text())
            self.assertTrue(r.cookies[web.GALLETA]["secure"])
            self.assertNotIn("Strict-Transport-Security", r.headers)
            t.hsts = True
            r = await c.session.get(base + "/", ssl=ctx)
            self.assertIn("max-age", r.headers["Strict-Transport-Security"])
            r = await c.session.get(base + "/raiz.crt", ssl=ctx)
            self.assertEqual((await r.read(), r.content_type), (t.raiz(), "application/x-x509-ca-cert"))
            with self.assertRaises(Exception): await c.session.get(base + "/", ssl=ssl.create_default_context())
        finally:
            await c.close()
            app[web.PORTAL].a.db.close()

    def test_la_raiz_no_firma_para_otros(self):
        """Con la clave de la raíz en la mano, un certificado para otra web no se acepta."""
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization as s
        from cryptography.hazmat.primitives.asymmetric import ec
        t = self.nuevo()
        pem = (self.dir / "datos/tls/raiz.pem").read_bytes()
        raiz, firma = x509.load_pem_x509_certificate(pem), s.load_pem_private_key(pem, None)
        for nombre, vale in (("localhost", True), ("banco.test", False)):
            k, ya = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.UTC)
            c = (x509.CertificateBuilder().subject_name(x509.Name([])).issuer_name(raiz.subject).public_key(k.public_key()).serial_number(5).not_valid_before(ya - tls.DIA).not_valid_after(ya + tls.DIA)
                 .add_extension(x509.SubjectAlternativeName([x509.DNSName(nombre)]), True).add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(raiz.public_key()), False)
                 .add_extension(x509.BasicConstraints(False, None), True).add_extension(x509.KeyUsage(True, *[False] * 8), True).sign(firma, hashes.SHA256()))
            f = self.dir / "falso.pem"
            f.write_bytes(k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()) + c.public_bytes(s.Encoding.PEM))
            srv = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            srv.load_cert_chain(f)
            a, b, x, y = ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO()
            cli = ssl.create_default_context(cadata=t.raiz()).wrap_bio(a, b, server_hostname=nombre)
            ser = srv.wrap_bio(b, a, server_side=True)
            try:
                for _ in range(4):
                    for o in (cli, ser):
                        try: o.do_handshake()
                        except ssl.SSLWantReadError: pass
                bien = True
            except ssl.SSLCertVerificationError:
                bien = False
            self.assertEqual(bien, vale, nombre)


for k in (Caso, Ldap, Web, Cuentas, Avisos):       # las pruebas del núcleo ya corren en test_portal
    for n in dir(test_portal.Caso):
        if n.startswith("test_"): setattr(k, n, None)
del k
