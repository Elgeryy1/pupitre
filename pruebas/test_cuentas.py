"""Cuentas: sesiones que se cierran solas, normas de contraseña, cuotas, topes de los proveedores, correo obligatorio, salida SAML, descripción de la API y mudanzas."""
import asyncio, re, time
from yarl import URL
from pruebas import test_acceso, test_personas
from pruebas.test_acceso import CLAVE
from vdi.almacen import EXTERNA


class Caso(test_acceso.Caso):
    async def alguien(self, usuario, rol="alumno", grupo="G", categoria="general"):
        pid = self.p.a.crear_persona(usuario, usuario.title(), grupo, rol, CLAVE, categoria)[0]
        s, d, c = await self.entrar(usuario, CLAVE)
        self.assertEqual(s, 200, d)
        return c, pid

    async def ver(self, c, ruta):
        return await self.bien(c, "GET", ruta)


class Sesion(Caso):
    def adelanta(self, s):
        """Como si hubiera pasado ese tiempo: se acercan todos los plazos."""
        self.p.a.hacer("UPDATE sesiones SET caduca=caduca-?", s)
        self.p.a.hacer("UPDATE plazos SET fin=fin-?", s)

    async def ajustar(self, horas, inactiva):
        await self.bien(self.admin, "POST", "acceso/ajustes/sesion", dict(horas=horas, inactiva=inactiva))

    async def test_se_cierra_sola_si_nadie_toca_nada(self):
        c, _ = await self.alguien("ana")
        x = await self.ver(c, "acceso/sesion")
        self.assertTrue(7190 <= x["quedan"] <= 7200 and 43190 <= x["fin"] <= 43200 and x["inactiva"] == 7200 and x["renovable"], x)
        self.adelanta(7000)
        await self.ver(c, "estado")                                 # mirar cómo van los escritorios no es estar delante
        self.assertLessEqual((await self.ver(c, "acceso/sesion"))["quedan"], 200)
        self.assertGreater((await self.bien(c, "POST", "acceso/sesion"))["quedan"], 7100)
        self.adelanta(7100)
        self.assertIsNotNone(await self.quien(c))
        self.adelanta(200)
        self.assertIsNone(await self.quien(c))
        await self.mal(401, c, "POST", "acceso/sesion", {})         # caducada ya no se alarga
        self.assertIsNone(await self.quien(c))

    async def test_tope_y_contrasena_para_seguir(self):
        c, pid = await self.alguien("ana")
        for _ in range(6):
            await self.bien(c, "POST", "acceso/sesion")
            self.adelanta(7100)
        x = await self.bien(c, "POST", "acceso/sesion")
        self.assertEqual(x["quedan"], x["fin"])                     # por mucho que se use, el tope no se mueve
        self.assertLess(x["fin"], 700)
        await self.mal(403, c, "POST", "acceso/sesion/seguir", dict(clave="otra cosa distinta"))
        self.assertLess((await self.ver(c, "acceso/sesion"))["fin"], 700)
        antes = self.p.a.uno("SELECT huella FROM sesiones WHERE persona=?", pid)
        r = await c.post("/api/acceso/sesion/seguir", json=dict(clave=CLAVE), headers={"Origin": self.base})
        self.assertEqual((r.status, r.cookies["vdi_sesion"]["max-age"]), (200, "43200"))
        self.assertGreater((await self.ver(c, "acceso/sesion"))["fin"], 43100)
        self.assertEqual(self.p.a.uno("SELECT huella FROM sesiones WHERE persona=?", pid), antes)       # la misma: lo que tenía abierto no se corta

    async def test_ajuste(self):
        c, _ = await self.alguien("ana")
        await self.mal(403, c, "POST", "acceso/ajustes/sesion", dict(horas=1, inactiva=0))
        for mal in (dict(), dict(horas=0, inactiva=0), dict(horas=169, inactiva=0), dict(horas=2.5, inactiva=0), dict(horas=True, inactiva=0), dict(horas=8, inactiva=9), dict(horas=8, inactiva=721), dict(horas="8", inactiva=30)):
            await self.mal(400, self.admin, "POST", "acceso/ajustes/sesion", mal)
        await self.ajustar(8, 0)
        x = await self.ver(c, "acceso/sesion")                      # sin cierre por inactividad dura hasta el tope, que baja también a quien ya estaba dentro
        self.assertTrue(x["quedan"] == x["fin"] and 28700 < x["fin"] <= 28800 and x["inactiva"] == 0, x)
        await self.ajustar(12, 15)
        x = await self.ver(c, "acceso/sesion")
        self.assertTrue(890 <= x["quedan"] <= 900 and x["fin"] <= 28800, x)
        self.assertEqual((await self.ver(self.admin, "acceso/ajustes"))["sesion"], dict(horas=12, inactiva=15))
        r = await (await self.cliente()).post("/api/entrar", json=dict(usuario="ana", clave=CLAVE), headers={"Origin": self.base})
        self.assertEqual(r.cookies["vdi_sesion"]["max-age"], "43200")

    async def test_ver_como_no_cierra_la_de_administracion(self):
        _, pid = await self.alguien("ana")
        await self.bien(self.admin, "POST", f"personas/{pid}/ver-como")
        x = await self.ver(self.admin, "acceso/sesion")
        self.assertTrue(3590 <= x["fin"] <= 3600 and x["inactiva"] == 0 and not x["renovable"], x)
        self.p.a.hacer("UPDATE sesiones SET caduca=caduca-7000 WHERE huella=(SELECT volver FROM suplencias)")
        await self.bien(self.admin, "POST", "acceso/sesion")
        self.assertLessEqual((await self.ver(self.admin, "acceso/sesion"))["fin"], 3600)                # su hora no se alarga
        await self.mal(403, self.admin, "POST", "acceso/sesion/seguir", dict(clave=CLAVE))
        await self.bien(self.admin, "POST", "volver")
        x = await self.ver(self.admin, "acceso/sesion")
        self.assertTrue(x["quedan"] > 7000 and x["fin"] > 43000 and x["renovable"], x)

    async def test_claves_de_api_y_sesiones_de_antes(self):
        c, _ = await self.docente()
        k = await self.bien(c, "POST", "acceso/claves", dict(nombre="k", permiso="todo", dias=7, clave=CLAVE))
        self.assertEqual((await self.api("GET", "acceso/sesion", k["clave"]))[0], 409)
        self.adelanta(10**6)
        self.assertEqual((await self.api("GET", "estado", k["clave"]))[0], 200)                         # una clave de API no caduca por no tocar el ratón
        _, _, d = await self.entrar("profe", CLAVE)
        self.p.a.hacer("DELETE FROM plazos")                        # como si la hubiera abierto la versión anterior
        self.x.retomar_sesiones()
        x = await self.ver(d, "acceso/sesion")
        self.assertTrue(7000 < x["quedan"] <= 7200 and x["fin"] >= x["quedan"], x)

    async def test_una_clave_de_api_no_da_mando(self):
        """Ni creando la cuenta ni ascendiéndola después, una a una o con un CSV. Desde el portal, sí."""
        k = (await self.bien(self.admin, "POST", "acceso/claves", dict(nombre="k", permiso="todo", dias=7, clave=CLAVE)))["clave"]
        no = (403, "Con una clave de API solo se crean cuentas de alumnado y docentes.")
        s, x = await self.api("POST", "personas", k, dict(usuario="nueva", nombre="Nueva", grupo="", rol="docente")); self.assertEqual(s, 201); i = x["id"]
        for rol in ("gestor", "admin"):
            for r, d in (("personas", dict(usuario="otra", nombre="Otra", grupo="", rol=rol)), (f"personas/{i}", dict(rol=rol))):
                s, x = await self.api("POST", r, k, d); self.assertEqual((s, x["error"]), no)
        for r, d in (("personas/csv", dict(texto="nombre;usuario;tipo\nOtra;otra;gestor\n", crear=True)), ("personas/csv/cambios", dict(texto="usuario;tipo\nnueva;gestor\n", aplicar=True))):
            s, x = await self.api("POST", r, k, d); self.assertEqual(([f["error"] for f in x["fallos"]], x.get("creadas", []), x.get("hechos", 0)), ([no[1]], [], 0))
        self.assertEqual([tuple(x.values()) for x in self.p.a.todos("SELECT usuario, rol FROM personas WHERE usuario IN('nueva','otra')")], [("nueva", "docente")])
        self.assertEqual((await self.api("POST", f"personas/{i}", k, dict(rol="alumno")))[0], 200)
        await self.bien(self.admin, "POST", f"personas/{i}", dict(rol="gestor"))
        self.assertEqual((await self.api("POST", f"personas/{i}", k, dict(rol="gestor", nombre="Quien ya mandaba")))[0], 200)

    async def test_el_registro_apunta_cuando_se_cerro(self):
        c, pid = await self.alguien("ana")
        self.p.a.hacer("UPDATE accesos SET desde=desde-9000")
        self.adelanta(8000)
        self.p.por_nombre["personas"].historial.limpiar()
        x = self.p.a.uno("SELECT * FROM accesos WHERE persona=?", pid)
        self.assertAlmostEqual(x["hasta"], time.time() - 800, delta=30)
        self.assertEqual(self.p.a.todos("SELECT * FROM plazos WHERE huella NOT IN(SELECT huella FROM sesiones)"), [])


class Claves(Caso):
    NORMAS = dict(largo=10, minuscula=0, mayuscula=0, numero=0, simbolo=0, sin_usuario=True, dias=0, ultimas=0)

    async def normas(self, rol="", c=None, **x):
        await self.bien(c or self.admin, "POST", "categorias/general/politica" + (rol and "/" + rol), {**self.NORMAS, **x})

    async def cambia(self, c, actual, nueva, estado=200):
        return await (self.bien(c, "POST", "clave", dict(actual=actual, nueva=nueva)) if estado == 200 else self.mal(estado, c, "POST", "clave", dict(actual=actual, nueva=nueva)))

    async def test_cuantos_de_cada_clase(self):
        c, _ = await self.alguien("ana")
        for mal in (dict(numero=11), dict(numero=-1), dict(numero="2"), dict(numero=5, simbolo=6), dict(ultimas=11), dict(ultimas=True), dict(ultimas=-1), dict(largo=65), dict(dias=10), dict(propia=False)):
            await self.mal(400, self.admin, "POST", "categorias/general/politica", {**self.NORMAS, **mal})
        await self.normas(numero=3, mayuscula=1, simbolo=2)
        self.assertEqual((await self.ver(c, "yo"))["politica"], "Al menos 10 caracteres, con una mayúscula, 3 números y 2 símbolos. No puede contener tu usuario.")
        for mal in ("Una clave 12!?", "una clave 123!?", "Una clave 123!"):
            self.assertIn("3 números", (await self.cambia(c, CLAVE, mal, 400))["error"])
        await self.cambia(c, CLAVE, "Una clave 1b2a3!?")

    async def test_lo_guardado_por_la_version_anterior(self):
        """Las clases eran un sí o un no, en la base y en las peticiones."""
        antes = dict(largo=12, minuscula=True, mayuscula=False, numero=True, simbolo=False, sin_usuario=True, dias=0)
        self.p.a.ajustar("politica:general", antes)
        c, _ = await self.alguien("ana")
        self.assertIn("12 caracteres, con una minúscula y un número", (await self.ver(c, "yo"))["politica"])
        x = await self.ver(self.admin, "categorias/general/politica")
        self.assertEqual((x["numero"], x["mayuscula"], x["ultimas"], x["sin_usuario"]), (1, 0, 0, True))
        await self.bien(self.admin, "POST", "categorias/general/politica", antes)

    async def test_por_tipo_de_cuenta(self):
        a, _ = await self.alguien("ana")
        d, _ = await self.docente()
        g, _ = await self.alguien("ges", "gestor", "")
        await self.normas("docente", largo=20)
        self.assertIn("20", (await self.ver(d, "yo"))["politica"])
        self.assertIn("10", (await self.ver(a, "yo"))["politica"])
        await self.cambia(d, CLAVE, "corta pero va", 400)
        await self.cambia(a, CLAVE, "corta pero va")
        self.assertEqual([x["politica_propia"] for x in await self.ver(self.admin, "categorias")], [["docente"]])
        self.assertTrue((await self.ver(g, "categorias/general/politica/docente"))["propia"])
        self.assertFalse((await self.ver(g, "categorias/general/politica/alumno"))["propia"])
        await self.mal(403, g, "POST", "categorias/general/politica/admin", {**self.NORMAS, "largo": 64})          # gestión no decide sobre administración
        await self.mal(403, d, "POST", "categorias/general/politica/alumno", self.NORMAS)
        self.assertEqual((await self.ped(g, "GET", "categorias/general/politica/jefe"))[0], 404)
        await self.bien(g, "POST", "categorias/general/politica/docente", dict(propia=False))
        await self.cambia(d, CLAVE, "corta pero va")
        cid = (await self.bien(self.admin, "POST", "categorias", dict(nombre="Otra")))["id"]
        await self.bien(self.admin, "POST", f"categorias/{cid}/politica/alumno", self.NORMAS)
        await self.bien(self.admin, "POST", f"categorias/{cid}/borrar", dict(confirma="Otra"))
        await self.p.por_nombre["personas"].despedir()
        self.assertEqual(self.p.a.todos("SELECT clave FROM ajustes WHERE clave LIKE 'politica:%'"), [])

    async def test_no_repetir_las_anteriores(self):
        c, pid = await self.alguien("ana")
        await self.cambia(c, CLAVE, "clave numero uno")
        self.assertEqual(self.p.a.todos("SELECT * FROM claves_antes"), [])           # si nadie lo pide, no se guarda ninguna
        await self.normas(ultimas=3)
        for antes, nueva in (("uno", "dos"), ("dos", "tres")):
            await self.cambia(c, "clave numero " + antes, "clave numero " + nueva)
        for ya in ("uno", "dos"):
            self.assertIn("ya la has usado", (await self.cambia(c, "clave numero tres", "clave numero " + ya, 400))["error"])
        r = await self.bien(self.admin, "POST", f"personas/{pid}/clave")               # ni pasando por una temporal
        _, _, c = await self.entrar("ana", r["clave"])
        await self.cambia(c, r["clave"], "clave numero tres", 400)
        await self.cambia(c, r["clave"], "clave numero cuatro")
        await self.cambia(c, "clave numero cuatro", "clave numero uno")                # ya no está entre las tres últimas
        for i in range(12):
            self.p.a.poner_clave(pid, f"otra clave mas {i:02}")
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM claves_antes")["n"], 10)
        self.assertNotIn("claves_antes", str(await self.ver(self.admin, "personas")))
        await self.normas()
        self.assertEqual(self.p.a.todos("SELECT * FROM claves_antes"), [])

    async def test_normas_al_registrarse(self):
        d, _ = await self.docente()
        await self.normas("alumno", numero=2)
        k = (await self.bien(d, "POST", "acceso/inscripciones", dict(grupo="SMX 1A", rol="alumno", dias=1, maximo=5)))["clave"]
        n = await self.cliente()
        self.assertIn("2 números", (await self.bien(n, "POST", "acceso/registro/mirar", dict(clave=k)))["politica"])
        alta = dict(clave=k, nombre="Nora", usuario="nora")
        for mal in ("sin numeros aqui", "Nora 12 dentro", "nora12345678"):
            await self.mal(400, n, "POST", "acceso/registro", {**alta, "nueva": mal})
        self.assertEqual(self.p.a.uno("SELECT usos FROM inscripciones")["usos"], 0)
        await self.bien(n, "POST", "acceso/registro", {**alta, "nueva": "con dos 1 y 2"})

    async def test_recuperar_no_gasta_el_enlace_si_no_cumple(self):
        _, pid = await self.alguien("ana")
        await self.normas(numero=2)
        f = self.x.ficha_nueva("clave", {}, 600, pid)
        n = await self.cliente()
        await self.mal(400, n, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva="sin numeros aqui"))
        await self.bien(n, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva="con numeros 12"))
        await self.mal(410, n, "POST", "acceso/recuperar/poner", dict(ficha=f, nueva="con numeros 13"))

    async def test_pedir_que_la_cambien(self):
        a, ana = await self.alguien("ana", grupo="SMX 1A")
        b, bea = await self.alguien("bea", grupo="Otro")
        d, _ = await self.docente()
        g, ges = await self.alguien("ges", "gestor", "")
        ext, _ = await self.alguien("ext", grupo="SMX 1A")
        self.p.a.hacer("UPDATE personas SET clave=? WHERE usuario='ext'", EXTERNA)
        for mal in ({}, dict(a="nadie"), dict(a="personas"), dict(a="personas", ids="1")):
            await self.mal(400, d, "POST", "personas/claves", mal)
        await self.mal(403, a, "POST", "personas/claves", dict(a="todos"))
        r = await self.bien(d, "POST", "personas/claves", dict(a="grupo", nombre="SMX 1A"))
        self.assertEqual(r, dict(hechos=1, externas=1))                                # ni otro grupo, ni él mismo, ni quien no tiene contraseña aquí
        await self.ver(a, "estado")                                                   # a media clase no se corta
        _, _, a2 = await self.entrar("ana", CLAVE)
        y = await self.ver(a2, "yo")
        self.assertEqual((y["persona"]["cambiar"], y["persona"]["motivo"]), (1, "Te han pedido que elijas una contraseña nueva."))
        await self.mal(403, a2, "GET", "estado")
        await self.cambia(a2, CLAVE, CLAVE, 400)
        await self.cambia(a2, CLAVE, "otra clave buena")
        await self.ver(a2, "estado")
        _, _, a3 = await self.entrar("ana", "otra clave buena")
        await self.ver(a3, "estado")                                                  # una vez y ya está
        # Gestión, a su categoría: nadie por encima. Cerrando sesiones es para ahora mismo
        r = await self.bien(g, "POST", "personas/claves", dict(a="categoria", categoria="general", ya=True))
        self.assertEqual(r["hechos"], 3)
        self.assertIsNone(await self.quien(b))
        self.assertEqual({x["usuario"] for x in self.p.a.todos("SELECT usuario FROM personas WHERE motivo_clave='pedida'")}, {"ana", "bea", "profe"})
        await self.bien(g, "POST", "personas/claves", dict(a="personas", ids=[bea, 1, ges], no=True))
        self.assertEqual({x["usuario"] for x in self.p.a.todos("SELECT usuario FROM personas WHERE motivo_clave='pedida'")}, {"ana", "profe"})
        # Todo el mundo, menos quien lo pide
        self.p.a.crear_persona("jefe2", "Jefe", "", "admin", CLAVE)
        await self.bien(self.admin, "POST", "personas/claves", dict(a="todos", ya=True))
        self.assertEqual({x["usuario"] for x in self.p.a.todos("SELECT usuario FROM personas WHERE motivo_clave=''")}, {"jefa", "ext"})
        await self.ver(self.admin, "estado")
        # Una temporal manda más que la petición: el texto es el de siempre
        r = await self.bien(self.admin, "POST", f"personas/{ana}/clave")
        _, _, a = await self.entrar("ana", r["clave"])
        self.assertEqual((await self.ver(a, "yo"))["persona"]["motivo"], "")

    async def test_caducada_lo_dice(self):
        _, pid = await self.alguien("ana")
        await self.normas("alumno", dias=90)
        self.p.a.hacer("UPDATE personas SET clave_desde=? WHERE id=?", time.time() - 91 * 86400, pid)
        _, _, c = await self.entrar("ana", CLAVE)
        self.assertIn("90 días", (await self.ver(c, "yo"))["persona"]["motivo"])


class PorFuera(Caso):
    """Entradas con un proveedor simulado (servicios.py)."""
    montar, sigue, ida, entra = (getattr(test_acceso.Web, x) for x in ("montar", "sigue", "ida", "entra"))

    async def test_quien_entra_por_otra_web_no_cambia_la_de_aqui(self):
        """Tiene las dos y entra por la de fuera: pedirle la de aquí, que quizá no recuerda, lo dejaría en la puerta."""
        await self.montar()
        await self.entra()
        self.p.a.poner_clave(self.persona("eva")["id"], CLAVE)
        await self.bien(self.admin, "POST", "personas/claves", dict(a="todos"))
        self.assertEqual((await self.entrar("eva", CLAVE))[0], 200)
        self.assertEqual(self.persona("eva")["cambiar"], 1)
        donde, c = await self.entra()
        self.assertEqual((donde, (await self.quien(c))["cambiar"]), ("/", 0))
        await self.ver(c, "estado")

    async def test_tipo_maximo(self):
        await self.montar(rol_maximo="docente")
        # Lo que no cuadra se dice al configurarlo
        for mal in (dict(rol="gestor"), dict(reglas=[dict(valor="dir", rol="admin")]), dict(rol_maximo="jefe"), dict(rol_maximo=["admin"])):
            await self.mal(400, self.admin, "POST", f"acceso/proveedores/{self.i}", dict(nombre="Centro", activo=True, ajustes={**self.aj, **mal}))
        # Y aunque la base dijera otra cosa, nadie recibe más
        aj = self.x.proveedor(self.i)["ajustes"]
        self.x._ajustes_de(self.i, {**aj, "reglas": [dict(valor="profes", rol="admin", grupo="ASIX")]})
        await self.entra()
        self.assertEqual(self.persona("eva")["rol"], "docente")
        # Un nivel mayor, puesto a mano, no lo quita quien no puede darlo; lo de debajo sí lo pone al día
        self.p.a.hacer("UPDATE personas SET rol='gestor' WHERE usuario='eva'")
        _, c = await self.entra()
        self.assertEqual((await self.quien(c))["rol"], "gestor")
        self.p.a.hacer("UPDATE personas SET rol='alumno' WHERE usuario='eva'")
        _, c = await self.entra()
        self.assertEqual((await self.quien(c))["rol"], "docente")
        # Los proveedores de la versión anterior no llevan el dato: siguen igual, y una petición sin él conserva el que hubiera
        await self.bien(self.admin, "POST", f"acceso/proveedores/{self.i}", dict(nombre="Centro", activo=True, ajustes={k: v for k, v in self.aj.items() if k != "rol_maximo"}))
        self.assertEqual(self.x.proveedor(self.i)["ajustes"]["rol_maximo"], "docente")
        self.x._ajustes_de(self.i, {k: v for k, v in {**aj, "reglas": [dict(valor="profes", rol="gestor", grupo="ASIX")]}.items() if k != "rol_maximo"})
        _, c = await self.entra()
        self.assertEqual((await self.quien(c))["rol"], "gestor")

    # SAML: salir también allí
    saml, entra_saml = test_acceso.Web.saml, test_acceso.Web.entra_saml

    async def salir(self, c):
        return (await self.bien(c, "POST", "salir")).get("ir")

    async def test_salir_tambien_del_proveedor(self):
        await self.saml()
        self.s.sp = f"{self.base}/api/acceso/saml/{self.i}/metadatos"
        _, c = await self.entra_saml()
        ir = await self.salir(c)
        self.assertIsNone(await self.quien(c))                                 # la de aquí, cerrada ya
        self.assertTrue(ir.startswith(self.s.url + "/slo?"), ir)
        _, donde = await self.sigue(c, URL(ir, encoded=True))                                     # el simulado comprueba la firma
        self.assertEqual(self.s.salidas, [("id-gil", "_s-gil", self.s.sp)])
        self.assertTrue(donde.startswith(self.base), donde)
        self.assertEqual((await self.sigue(c, donde))[1], "/")
        # Quien entra con su contraseña, administración viendo como otra persona o con la opción quitada: solo aquí
        self.assertIsNone(await self.salir((await self.alguien("ana"))[0]))
        _, c = await self.entra_saml()
        await self.bien(self.admin, "POST", f"personas/{self.persona('gil')['id']}/ver-como")
        self.assertIsNone(await self.salir(self.admin))
        await self.entrar("jefa", CLAVE)
        aj = self.x.proveedor(self.i)["ajustes"]
        self.x._ajustes_de(self.i, {**aj, "salir": False})
        self.assertIsNone(await self.salir(c))
        # Un proveedor que no sabe cerrar, y los guardados por la versión anterior, que no lo dicen
        for idp in ({**aj["idp"], "salida": ""}, {k: v for k, v in aj["idp"].items() if k != "salida"}):
            self.x._ajustes_de(self.i, {**{k: v for k, v in aj.items() if k != "salir"}, "idp": idp})
            _, c = await self.entra_saml()
            self.assertIsNone(await self.salir(c))

    async def test_el_proveedor_cierra_la_sesion(self):
        await self.saml()
        vuelta = f"{self.base}/api/acceso/saml/{self.i}/salida"
        _, c = await self.entra_saml()
        ana, _ = await self.alguien("ana")
        otro = await self.cliente()
        for mal in (self.s.pide_salir(vuelta, "id-gil", sin_firma=True), self.s.pide_salir(vuelta, "id-gil", clave=self.s.falso[0]), self.s.pide_salir(vuelta, "id-gil", caduca=-600),
                    self.s.pide_salir(vuelta, "id-gil").replace("RelayState=r", "RelayState=x"), vuelta + "?SAMLRequest=x&Signature=x", vuelta + "?SAMLRequest=" + "A" * 3000):
            r = await otro.session.get(URL(mal, encoded=True), allow_redirects=False)
            self.assertEqual(r.status, 403, mal)
        for nada in (self.s.pide_salir(vuelta, "id-otro"), self.s.pide_salir(vuelta, "id-gil", "_s-otra")):
            self.assertTrue((await self.sigue(otro, URL(nada, encoded=True)))[1].startswith(self.s.url + "/slo?SAMLResponse="))
        self.assertEqual((await self.quien(c))["usuario"], "gil")
        _, donde = await self.sigue(otro, URL(self.s.pide_salir(vuelta, "id-gil", "_s-gil"), encoded=True))
        self.assertIn("Signature=", donde)
        self.assertIsNone(await self.quien(c))
        self.assertEqual((await self.quien(ana))["usuario"], "ana")


class Mudanzas(Caso):
    montar, sigue, ida, entra = (getattr(test_acceso.Web, x) for x in ("montar", "sigue", "ida", "entra"))

    async def estado_de(self):
        return [(x["de"], x["a"], x["estado"]) for x in (await self.ver(self.admin, "acceso/mudanzas"))["mudanzas"]]

    async def test_verlas_y_anularlas(self):
        a, _ = await self.alguien("ana")
        b, _ = await self.alguien("bea")
        d, _ = await self.docente()
        k = (await self.bien(a, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        l = await self.ver(self.admin, "acceso/mudanzas")
        self.assertNotIn(k, str(l))
        self.assertEqual((l["mudanzas"][0]["de"], l["mudanzas"][0]["estado"]), ("ana", "pedida"))
        i = l["mudanzas"][0]["id"]
        await self.mal(403, d, "GET", "acceso/mudanzas")
        await self.mal(403, d, "DELETE", f"acceso/mudanzas/{i}")
        await self.bien(self.admin, "DELETE", f"acceso/mudanzas/{i}")
        await self.mal(404, b, "POST", "acceso/mudanza/mirar", dict(codigo=k))
        await self.mal(409, self.admin, "DELETE", f"acceso/mudanzas/{i}")
        k = (await self.bien(a, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        k = (await self.bien(a, "POST", "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]          # pedir otro anula el anterior
        await self.bien(b, "POST", "acceso/mudanza/entrada", dict(codigo=k))
        self.assertEqual(await self.estado_de(), [("ana", "bea", "hecha"), ("ana", "", "anulada"), ("ana", "", "anulada")])
        await self.bien(b, "POST", "acceso/mudanza/salida", dict(clave=CLAVE))
        self.p.a.hacer("UPDATE fichas SET caduca=0")
        self.p.a.hacer("UPDATE mudanzas SET caduca=0 WHERE estado='pedida'")
        self.assertEqual((await self.estado_de())[0], ("bea", "", "caducada"))

    async def test_al_cambiar_de_proveedor(self):
        vieja, pid = await self.alguien("evita", "docente", "")
        self.p.a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,creador) SELECT 'abc123abc123','Redes',?,id,'u','v',1024,1,'internet','apagado',1,? FROM plantillas LIMIT 1", pid, pid)
        await self.montar(mudanza=True)
        _, c = await self.entra()
        self.assertEqual((await self.ver(c, "yo"))["pendiente"], "mudanza")
        await self.mal(403, c, "GET", "estado")
        self.assertEqual([x["usuario"] for x in (await self.ver(self.admin, "acceso/mudanzas"))["esperan"]], ["eva"])
        await self.bien(c, "POST", "acceso/mudanza/anterior", dict(luego=True))
        await self.ver(c, "estado")
        self.p.a.hacer("UPDATE personas SET mudar=1 WHERE usuario='eva'")
        for mal in (dict(usuario="evita", clave="no es esta"), dict(usuario="nadie", clave=CLAVE), dict(usuario=["evita"], clave=CLAVE), dict(usuario="evita"), {}):
            await self.mal(403, c, "POST", "acceso/mudanza/anterior", mal)
            self.p.freno.f.clear()
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", pid)              # desactivada: lo dice, y no con un 401, que cerraría la sesión de ahora
        self.assertIn("desactivada", (await self.mal(409, c, "POST", "acceso/mudanza/anterior", dict(usuario="evita", clave=CLAVE)))["error"])
        self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", pid)
        # Lo de una cuenta de administración no pasa a otra que no lo es
        await self.mal(409, c, "POST", "acceso/mudanza/anterior", dict(usuario="jefa", clave=CLAVE))
        r = await self.bien(c, "POST", "acceso/mudanza/anterior", dict(usuario="evita", clave=CLAVE))
        self.assertEqual(r["escritorios"], 1)
        nueva = self.persona("eva")
        self.assertEqual(self.p.a.uno("SELECT dueno, creador FROM escritorios WHERE id='abc123abc123'"), {"dueno": nueva["id"], "creador": nueva["id"]})
        self.assertEqual((nueva["mudar"], self.persona("evita")["activa"]), (0, 0))
        self.assertIsNone(await self.quien(vieja))
        await self.ver(c, "estado")
        self.assertEqual(await self.estado_de(), [("evita", "eva", "hecha")])
        await self.mal(409, c, "POST", "acceso/mudanza/anterior", dict(usuario="jefa", clave=CLAVE))     # contestada, ya no es una puerta para probar contraseñas

    async def test_no_tenia_cuenta_y_frenos(self):
        await self.montar(mudanza=True)
        _, c = await self.entra()
        l = await asyncio.gather(*(self.ped(c, "POST", "acceso/mudanza/anterior", dict(usuario="jefa", clave=f"clave {i}")) for i in range(20)))
        self.assertLessEqual(sum(s == 403 for s, _ in l), 5)
        for _ in range(12):
            s, _d = await self.ped(c, "POST", "acceso/mudanza/anterior", dict(usuario="jefa", clave="a ver si es"))
            if s == 429:
                break
        self.assertEqual(s, 429)
        await self.bien(c, "POST", "acceso/mudanza/anterior", dict(no=True))
        await self.ver(c, "estado")
        _, c = await self.entra()                                               # y no se lo vuelve a preguntar
        await self.ver(c, "estado")


class Descripcion(Caso):
    async def test_openapi(self):
        d, _ = await self.docente()
        x, rutas = await self.ver(d, "acceso/openapi.json"), await self.ver(d, "acceso/rutas")
        self.assertEqual((x["openapi"], x["servers"][0]["url"]), ("3.1.0", self.base))
        ops = [(m.upper(), r, o) for r, c in x["paths"].items() for m, o in c.items() if m != "parameters"]
        self.assertEqual({(m, r) for m, r, _ in ops}, {(y["metodo"], y["ruta"]) for y in rutas})
        self.assertEqual(len({o["operationId"] for _, _, o in ops}), len(ops))
        for m, r, o in ops:
            self.assertEqual({p["name"] for p in x["paths"][r].get("parameters", [])}, set(re.findall(r"{(\w+)}", r)))
            for ref in re.findall(r"#/components/(\w+)/(\w+)", str(o)):
                self.assertIn(ref[1], x["components"][ref[0]])
        crear = x["paths"]["/api/escritorios"]["post"]
        self.assertLessEqual({"nombre", "plantilla", "ram", "cpu", "red"}, set(crear["requestBody"]["content"]["application/json"]["schema"]["properties"]))
        self.assertNotIn("/api/acceso/ajustes", x["paths"])                    # lo de administración, solo a administración
        self.assertIn("/api/acceso/ajustes", (await self.ver(self.admin, "acceso/openapi.json"))["paths"])
        a, _ = await self.alguien("ana")
        await self.mal(403, a, "GET", "acceso/openapi.json")
        # Con una clave de solo lectura también se puede pedir, y dice solo lo suyo
        k = (await self.bien(d, "POST", "acceso/claves", dict(nombre="k", dias=1, permiso="lectura", clave=CLAVE)))["clave"]
        r = await (await self.cliente()).session.get(f"{self.base}/api/acceso/openapi.json", headers={"Authorization": "Bearer " + k})
        self.assertEqual(r.status, 200)
        self.assertEqual({y["x-permiso"] for c in (await r.json())["paths"].values() for m, y in c.items() if m != "parameters"}, {"lectura"})

    def test_campos(self):
        from vdi.openapi import campos
        self.assertEqual(campos("Crea una clave: nombre, dias, permiso (lectura, asistente o todo), clave (tu contraseña)"), {"nombre": "", "dias": "", "permiso": "lectura, asistente o todo", "clave": "tu contraseña"})
        self.assertEqual(campos("Reparte: nombre, para [{con, valor}], encender"), {"nombre": "", "para": "[{con, valor}]", "encender": ""})
        for nada in ("Quién eres", "Esta lista: todo lo que puedes pedir con una clave", "Ajuste: local, o lo que sea."):
            self.assertEqual(campos(nada), {})


class Correo(Caso):
    smtp, cartas = test_acceso.Cuentas.smtp, test_acceso.Cuentas.cartas

    async def test_obligatorio(self):
        ana, pid = await self.alguien("ana")
        pide = lambda roles, codigo=None: self.mal(codigo, self.admin, "POST", "acceso/ajustes/correo_obligatorio", dict(roles=roles)) if codigo else self.bien(self.admin, "POST", "acceso/ajustes/correo_obligatorio", dict(roles=roles))
        await pide(["alumno"], 409)                                                       # sin servidor de correo
        await self.smtp()
        await pide(["alumno"], 409)                                                       # sin el correo de quien lo activa
        self.p.a.hacer("UPDATE personas SET correo='jefa@centro.test' WHERE id=1")
        for mal in (["admin"], ["alumno", "admin"], "alumno", [1], [["alumno"]]):
            await pide(mal, 400)
        await pide(["alumno"])
        await self.ver(ana, "estado")                                                     # a media clase no
        _, _, ana = await self.entrar("ana", CLAVE)
        self.assertEqual((await self.ver(ana, "yo"))["pendiente"], "correo")
        self.assertEqual((await self.mal(403, ana, "GET", "estado"))["pendiente"], "correo")
        # Para luego, mientras queden días
        await self.bien(ana, "POST", "acceso/cuenta/correo/luego")
        await self.ver(ana, "estado")
        self.p.a.hacer("UPDATE personas SET correo_luego=0 WHERE id=?", pid)
        await self.mal(403, ana, "POST", "acceso/cuenta/correo", dict(correo="ana@centro.test", clave="no es"))
        r = await self.bien(ana, "POST", "acceso/cuenta/correo", dict(correo="ana@centro.test", clave=CLAVE))
        self.assertTrue(r["enviado"])
        await self.mal(403, ana, "GET", "estado")                                         # hasta que lo confirme
        self.assertEqual((await self.ver(ana, "acceso/cuenta"))["esperando"], "ana@centro.test")
        self.p.a.hacer("UPDATE personas SET correo_pedido=correo_pedido-8*86400 WHERE id=?", pid)
        await self.mal(409, ana, "POST", "acceso/cuenta/correo/luego", {})
        ficha = re.search(r"#correo/(\S+)", (await self.cartas(2))[-1]["texto"])[1]          # la primera era la de prueba
        await self.bien(await self.cliente(), "POST", "acceso/correo/confirmar", dict(ficha=ficha))
        await self.ver(ana, "estado")
        # A administración nunca, y lo que ponga el docente vale
        self.p.a.hacer("UPDATE personas SET correo='' WHERE id=1")
        _, _, j = await self.entrar("jefa", CLAVE)
        self.assertIsNone((await self.ver(j, "yo"))["pendiente"])
        _, bea = await self.alguien("bea")
        _, _, b = await self.entrar("bea", CLAVE)
        await self.mal(403, b, "GET", "estado")
        await self.bien(self.admin, "POST", f"acceso/personas/{bea}", dict(correo="bea@centro.test"))
        await self.ver(b, "estado")

    async def test_obligatorio_y_el_correo_no_va(self):
        await self.smtp()
        self.p.a.hacer("UPDATE personas SET correo='jefa@centro.test' WHERE id=1")
        await self.bien(self.admin, "POST", "acceso/ajustes/correo_obligatorio", dict(roles=["alumno"]))
        await self.alguien("ana")
        _, _, ana = await self.entrar("ana", CLAVE)
        await self.m.cerrar()
        r = await self.bien(ana, "POST", "acceso/cuenta/correo", dict(correo="ana@centro.test", clave=CLAVE))
        self.assertTrue(r["fallo"])
        await self.ver(ana, "estado")                                                     # nadie se queda fuera por eso
        self.assertEqual(self.p.a.todos("SELECT * FROM fichas WHERE tipo='correo'"), [])
        self.x.correo_mal = 0
        await self.mal(403, ana, "GET", "estado")
        self.p.a.ajustar("correo", {})                                                   # ni si se quita el servidor
        await self.ver(ana, "estado")

    async def test_quien_llega_con_correo_no_lo_escribe(self):
        x = PorFuera
        for n in ("montar", "sigue", "ida", "entra"):
            setattr(self, n, getattr(x, n).__get__(self))
        await self.smtp()
        self.p.a.ajustar("correo_obligatorio", ["docente"])
        await self.montar()
        await self.entra()
        self.p.a.hacer("UPDATE personas SET correo='' WHERE usuario='eva'")
        _, c = await self.entra()
        self.assertEqual(self.persona("eva")["correo"], "eva@centro.test")
        await self.ver(c, "estado")


class Cuotas(Caso):
    bien, mal, ve, cuenta, comparte, fila = (getattr(test_personas.Personas, x) for x in ("bien", "mal", "ve", "cuenta", "comparte", "fila"))
    PROPIO = {**test_personas.PROPIO, "encender": False}

    async def cuota(self, ambito, clave, limite=None, **cuota):
        await self.bien(self.admin, "cuotas", dict(ambito=ambito, clave=str(clave), cuota=cuota, **({"limite": limite} if limite else {})))

    async def test_temporales_aparte(self):
        ana, a = await self.entra("ana", "alumno", "G1")
        self.comparte("debian13xfce", ("todos", ""))
        usar = {**self.PROPIO, "temporal": True}
        # De fábrica, y con las cuotas guardadas por la versión anterior, van todos juntos
        for d in (usar, usar, self.PROPIO):
            i = (await self.bien(ana, "escritorios", d))["id"]
        self.assertIn("máximo de 3 escritorios", await self.mal(ana, "escritorios", 409, usar))
        r = await self.ve(ana, "cuota")
        self.assertEqual((r["aparte"], r["uso"]["escritorios"], r["uso"]["temporales"]), (False, 3, 2))
        # Con su máximo, cada uno con los suyos: tener los fijos completos no impide los de usar y tirar
        await self.cuota("persona", a, escritorios=1, temporales=3)
        self.assertIn("máximo de 1 escritorio.", await self.mal(ana, "escritorios", 409, self.PROPIO))
        await self.bien(ana, "escritorios", usar)
        self.assertIn("3 escritorios de usar y tirar", await self.mal(ana, "escritorios", 409, usar))
        r = await self.ve(ana, "cuota")
        self.assertEqual((r["aparte"], r["uso"]["escritorios"], r["uso"]["temporales"]), (True, 1, 3))
        # Ni cambiándolos de tipo después
        t = self.p.a.uno("SELECT id FROM escritorios WHERE temporal=1")["id"]
        await self.hasta(i, "apagado")
        await self.hasta(t, "apagado")
        self.assertIn("1 escritorio para guardar", await self.mal(ana, f"equipos/{t}", 409, dict(temporal=False)))
        self.assertIn("de usar y tirar", await self.mal(ana, f"equipos/{i}", 409, dict(temporal=True)))
        await self.cuota("persona", a, escritorios=2, temporales=3)
        await self.bien(ana, f"equipos/{t}", dict(temporal=False))
        await self.cuota("persona", a, temporales=0)
        self.assertIn("no puede crear escritorios de usar y tirar", await self.mal(ana, "escritorios", 409, usar))
        await self.cuota("persona", a, escritorios=2, temporales=None)          # sin límite no es lo mismo que sin decir
        for _ in range(3):
            await self.bien(ana, "escritorios", usar)
        # Entre todas las personas de un grupo
        await self.cuota("grupo", "general/G1", limite=dict(temporales=5))
        self.assertIn("grupo G1", await self.mal(ana, "escritorios", 409, usar))
        await self.mal(self.admin, "cuotas", 400, dict(ambito="grupo", clave="general/G1", cuota={}, limite=dict(en_despliegue=5)))

    async def test_topes_por_despliegue(self):
        doc, d = await self.entra("doc", "docente", "")
        gente = [self.cuenta(f"al{i}") for i in range(4)]
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G1')", d)
        self.comparte("debian13xfce", ("todos", ""))
        pieza = dict(nombre="Uno", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
        reparte = dict(nombre="D", para=[dict(con="grupo", valor="general/G1")], piezas=[pieza], encender=False)
        await self.cuota("persona", d, gente_despliegue=3)
        self.assertIn("4 personas y tu máximo en cada despliegue es de 3", await self.mal(doc, "despliegues", 409, reparte))
        await self.cuota("persona", d, en_despliegue=7)
        self.assertIn("8 escritorios", await self.mal(doc, "despliegues", 409, {**reparte, "piezas": [pieza, {**pieza, "nombre": "Dos"}]}))
        self.assertEqual(self.p.a.todos("SELECT * FROM despliegues"), [])
        i = (await self.bien(doc, "despliegues", reparte))["id"]
        # Ampliarlo después tampoco se lo salta; administración no tiene tope
        await self.mal(doc, f"despliegues/{i}/pieza", 409, {**pieza, "nombre": "Dos"})
        await self.cuota("persona", d, gente_despliegue=4)
        self.assertEqual(len(self.p.a.todos("SELECT * FROM despliegue_piezas")), 1)
        nueva = self.cuenta("al9")
        suelta = self.cuenta("sue", grupo="")
        self.p.a.hacer("INSERT INTO secundarios VALUES(?,'G1')", suelta)
        await self.mal(doc, f"despliegues/{i}/anadir", 409, dict(para=[dict(con="persona", valor=str(nueva))]))
        self.assertEqual(self.p.a.todos("SELECT con FROM despliegue_para"), [{"con": "grupo"}])
        self.p.a.hacer("DELETE FROM personas WHERE id=?", suelta)
        await self.mal(doc, f"despliegues/{i}/faltan", 409)
        self.assertEqual((await self.bien(self.admin, f"despliegues/{i}/faltan"))["hechos"], 1)
        # «Preparar una clase», que los da de uno en uno
        await self.cuota("persona", d, en_despliegue=2)
        r = await self.bien(doc, "clase", dict(grupo="G1", nombres=[f"Nuevo {x}" for x in "ABCD"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False))
        self.assertIn("tu máximo en cada despliegue", str(r))
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE d.clase IS NOT NULL")["n"], 2)
        self.assertTrue(gente and nueva)
