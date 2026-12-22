"""Pruebas de la parte «personas» con el motor simulado. Uso: python -m unittest pruebas.test_personas"""
import asyncio, datetime, sqlite3, time, unittest
from vdi import csvs, historial, permisos
from vdi.almacen import Almacen, Problema
from pruebas.test_portal import Caso as Base

CLAVE = "una clave larga"
PROPIO = dict(nombre="E", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")


class Personas(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar()
        self.x = self.p.por_nombre["personas"]

    async def bien(self, c, ruta, d=None, metodo="POST"):
        s, r = await self.ped(c, metodo, ruta, d if d is not None else {})
        self.assertLess(s, 300, (ruta, r))
        return r

    async def mal(self, c, ruta, codigo, d=None, metodo="POST"):
        s, r = await self.ped(c, metodo, ruta, d if d is not None else {})
        self.assertEqual(s, codigo, (ruta, d, r))
        return r["error"]

    async def ve(self, c, ruta):
        return await self.bien(c, ruta, metodo="GET")

    def cuenta(self, usuario, rol="alumno", grupo="G1", categoria="general"):
        return self.p.a.crear_persona(usuario, usuario.title(), grupo, rol, CLAVE, categoria)[0]

    def fila(self, pid):
        return self.p.a.uno("SELECT * FROM personas WHERE id=?", pid)

    def comparte(self, objeto, *con):
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", objeto, [dict(con=c, valor=v) for c, v in con])

    async def sin_bajas(self):
        for _ in range(200):
            self.x.reintento.clear()
            await self.x.tarea()
            if not self.p.a.todos("SELECT * FROM bajas"):
                return
            await asyncio.sleep(0.01)
        self.fail(self.p.a.todos("SELECT * FROM bajas"))

    async def texto(self, c, ruta):
        r = await c.get("/api/" + ruta)
        self.assertEqual((r.status, r.content_type), (200, "text/csv"))
        return (await r.read()).decode("utf-8")

    # Categorías y grupos
    async def test_categorias(self):
        ges, _ = await self.entra("ges", "gestor")
        await self.mal(ges, "categorias", 403, dict(nombre="X"))
        c = (await self.bien(self.admin, "categorias", dict(nombre="Institut Ñ", detalle="d")))["id"]
        self.assertEqual(c, "institut-n")
        await self.mal(self.admin, "categorias", 409, dict(nombre="institut ñ"))
        await self.mal(self.admin, "categorias", 400, dict(nombre="x" * 51))
        await self.bien(self.admin, f"categorias/{c}", dict(nombre="Institut Nou"))
        self.assertEqual([x["id"] for x in await self.ve(ges, "categorias")], ["general"])
        self.assertEqual(len(await self.ve(self.admin, "categorias")), 2)
        await self.mal(ges, f"categorias/{c}/politica", 404, metodo="GET")

    async def test_borrar_categoria_arrastra_todo_y_nada_mas(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        a, b, fuera, jefe = self.cuenta("ana", categoria=c), self.cuenta("doc", "docente", "", c), self.cuenta("eva"), self.cuenta("jefe2", "admin", "", c)
        es = [await self.crear(x, ram=1024, encender=False) for x in (a, b, fuera)]
        for i in es:
            await self.hasta(i, "apagado")
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('tt','T','vdi-plantilla-tt.qcow2','lista',1,?)", b)
        self.comparte("tt", ("grupo", c + "/G1"), ("categoria", c), ("persona", a), ("grupo", "general/G1"))
        await self.bien(self.admin, "cuotas", dict(ambito="grupo", clave=c + "/G1", cuota=dict(marcha=1)))
        van = await self.ve(self.admin, f"categorias/{c}/arrastre")
        self.assertEqual((van["personas"], van["administradores"], van["escritorios"], van["plantillas"]), (2, 1, 2, 1))
        await self.mal(self.admin, "categorias/general/borrar", 409, dict(confirma="General"))
        await self.mal(self.admin, f"categorias/{c}/borrar", 400, dict(confirma="otra"))
        await self.bien(self.admin, f"categorias/{c}/borrar", dict(confirma="Otra"))
        await self.mal(self.admin, "personas", 409, dict(usuario="n1", nombre="N", rol="alumno", categoria=c))
        await self.sin_bajas()
        self.assertEqual({x["usuario"] for x in self.p.a.todos("SELECT usuario FROM personas")}, {"jefa", "eva", "jefe2"})
        self.assertEqual(self.fila(jefe)["categoria"], "general")
        self.assertEqual([e["id"] for e in self.p.a.todos("SELECT id FROM escritorios")], [es[2]])
        self.assertEqual(self.p.a.todos("SELECT con, valor FROM compartido WHERE objeto='tt'"), [dict(con="grupo", valor="general/G1")])
        self.assertEqual(self.p.a.uno("SELECT dueno FROM plantillas WHERE id='tt'")["dueno"], 1)        # la plantilla pasa a quien ha borrado
        self.assertFalse(self.p.a.todos("SELECT * FROM cuotas") or self.p.a.uno("SELECT 1 FROM categorias WHERE id=?", c))

    async def test_baja_sigue_tras_una_caida(self):
        a = self.cuenta("ana")
        i = await self.crear(a, ram=1024)
        await self.hasta(i, "listo")
        self.x.dar_de_baja([a], 1)
        await self.cerrar()
        await self.abrir()
        self.x = self.p.por_nombre["personas"]
        await self.sin_bajas()
        self.assertIsNone(self.fila(a))
        self.assertIsNone(self.p.a.escritorio(i))
        self.assertGreater(self.cuenta("nuevo"), a)        # su número no se vuelve a dar

    async def test_baja_que_falla_se_ve(self):
        a = self.cuenta("ana")

        def no(p, h):
            raise Problema("Tiene una reserva en curso.")
        self.p.partes[0].al_borrar_persona = no
        await self.bien(self.admin, f"personas/{a}/borrar")
        f = next(p for p in await self.ve(self.admin, "personas") if p["id"] == a)
        self.assertEqual((f["baja"], f["baja_aviso"], f["activa"]), (1, "Tiene una reserva en curso.", 0))

    async def test_grupos(self):
        ges, _ = await self.entra("ges", "gestor")
        d, a, b = self.cuenta("doc", "docente", ""), self.cuenta("ana"), self.cuenta("eva")
        await self.bien(self.admin, "categorias", dict(nombre="Otra"))
        c = self.cuenta("cai", categoria="otra")
        await self.bien(ges, "grupos", dict(nombre="Robótica", detalle="Tardes"))
        await self.mal(ges, "grupos", 409, dict(nombre="robotica"))
        await self.mal(ges, "grupos", 404, dict(nombre="Z", categoria="otra"))
        await self.bien(ges, "grupos/docentes", dict(nombre="G1", personas=[d]))
        await self.mal(ges, "grupos/docentes", 400, dict(nombre="G1", personas=[a]))
        doc = await self.cliente()
        await self.bien(doc, "entrar", dict(usuario="doc", clave=CLAVE))
        self.assertEqual({p["id"] for p in await self.ve(doc, "personas")}, {d, a, b})
        self.comparte("tt", ("grupo", "general/G1"))
        await self.bien(ges, "cuotas", dict(ambito="grupo", clave="general/G1", cuota=dict(marcha=1), limite=dict(personas=5)))
        # Cambiar el nombre arrastra docencia, compartidos y cuotas, y solo en su categoría
        await self.bien(ges, "grupos/editar", dict(nombre="G1", nuevo="SMX 1A", detalle="Mañanas"))
        self.assertEqual((self.fila(a)["grupo"], self.fila(c)["grupo"]), ("SMX 1A", "G1"))
        self.assertEqual({p["id"] for p in await self.ve(doc, "personas")}, {d, a, b})
        self.assertTrue(permisos.accesible(self.p.a, self.fila(a), "plantilla", "tt"))
        self.assertFalse(permisos.accesible(self.p.a, self.fila(c), "plantilla", "tt"))
        self.assertEqual(self.x.cuotas.de(self.fila(a))["marcha"], (1, "grupo"))
        await self.mal(ges, "grupos/editar", 409, dict(nombre="SMX 1A", nuevo="robotica"))
        l = {x["nombre"]: x for x in await self.ve(ges, "grupos")}
        self.assertEqual((set(l), l["SMX 1A"]["alumnado"], [x["id"] for x in l["SMX 1A"]["docentes"]], l["SMX 1A"]["detalle"]), ({"SMX 1A", "Robótica"}, 2, [d], "Mañanas"))
        self.assertEqual((await self.bien(ges, "grupos/mover", dict(nombre="SMX 1A", destino="robotica")))["hechos"], 2)
        self.assertEqual(self.fila(a)["grupo"], "Robótica")
        i = await self.crear(a, ram=1024, encender=False)
        await self.hasta(i, "apagado")
        await self.mal(ges, "grupos/vaciar", 400, dict(nombre="Robótica"))
        await self.bien(ges, "grupos/vaciar", dict(nombre="Robótica", confirma="Robótica"))
        await self.sin_bajas()
        self.assertEqual((self.fila(a), self.fila(b), self.p.a.escritorio(i)), (None, None, None))
        self.assertIn("Robótica", [x["nombre"] for x in await self.ve(ges, "grupos")])
        e = self.cuenta("pep", grupo="Robótica")
        await self.bien(ges, "grupos/borrar", dict(nombre="Robótica"))      # sin borrar las cuentas
        self.assertEqual(self.fila(e)["grupo"], "")
        self.assertNotIn("Robótica", [x["nombre"] for x in await self.ve(ges, "grupos")])
        await self.mal(doc, "grupos", 403, metodo="GET")

    async def test_grupo_secundario_comparte_pero_no_da_mando(self):
        a, d = self.cuenta("ana"), self.cuenta("doc", "docente", "")
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G2')", d)
        self.comparte("tt", ("grupo", "general/G2"))
        self.assertFalse(permisos.accesible(self.p.a, self.fila(a), "plantilla", "tt"))
        await self.bien(self.admin, f"personas/{a}", dict(secundarios=["G2", "G1"]))
        self.assertTrue(permisos.accesible(self.p.a, self.fila(a), "plantilla", "tt"))
        self.assertFalse(permisos.alcanza(self.p.a, self.fila(d), a))
        self.assertEqual([x["grupo"] for x in self.p.a.todos("SELECT grupo FROM secundarios")], ["G2"])

    # Cuentas
    async def test_editar_y_desactivar(self):
        await self.bien(self.admin, "categorias", dict(nombre="Otra"))
        ges, g = await self.entra("ges", "gestor")
        ana, a = await self.entra("ana", "alumno", "G1")
        otro, g2 = self.cuenta("cai", categoria="otra"), self.cuenta("ges2", "gestor", "")
        await self.bien(ges, f"personas/{a}", dict(nombre="Ana Gil", rol="docente", docencia=["G1", "G2"]))
        self.assertEqual((self.fila(a)["nombre"], self.fila(a)["rol"], len(self.p.a.todos("SELECT * FROM docencia"))), ("Ana Gil", "docente", 2))
        for pid, d, cod in ((a, dict(rol="gestor"), 403), (a, dict(categoria="otra"), 403), (otro, dict(nombre="X"), 404), (1, dict(nombre="X"), 404), (g2, dict(nombre="X"), 404),
                            (g, dict(nombre="X"), 409), (a, dict(clave="x"), 400), (a, dict(activa="no"), 400), (a, dict(rol=["admin"]), 403), (a, dict(grupo=7), 400)):
            await self.mal(ges, f"personas/{pid}", cod, d)
        await self.mal(ana, f"personas/{otro}", 403, dict(nombre="X"))
        self.comparte("tt", ("persona", a))
        await self.bien(self.admin, f"personas/{a}", dict(categoria="otra", rol="alumno"))
        self.assertEqual((self.fila(a)["categoria"], self.fila(a)["grupo"]), ("otra", ""))
        self.assertEqual((self.p.a.todos("SELECT * FROM docencia"), self.p.a.todos("SELECT * FROM compartido WHERE objeto='tt'")), ([], []))
        await self.ve(ana, "estado")
        await self.bien(self.admin, f"personas/{a}", dict(activa=False))
        await self.mal(ana, "estado", 401, metodo="GET")
        await self.mal(ana, "entrar", 401, dict(usuario="ana", clave=CLAVE))
        await self.bien(self.admin, f"personas/{a}", dict(activa=True))
        await self.bien(ana, "entrar", dict(usuario="ana", clave=CLAVE))
        self.assertEqual((await self.bien(self.admin, f"personas/{a}/sesiones"))["hechos"], 1)
        await self.mal(ana, "estado", 401, metodo="GET")

    async def test_borrar_persona_con_y_sin_escritorios(self):
        a, b = self.cuenta("ana"), self.cuenta("eva")
        i, j = await self.crear(a, ram=1024), await self.crear(b, ram=1024)
        await self.hasta(i, "listo")
        await self.hasta(j, "listo")
        await self.mal(self.admin, f"personas/{a}/borrar", 409)
        await self.mal(self.admin, f"personas/{a}/borrar", 400, dict(destino=a))
        await self.bien(self.admin, f"personas/{a}/borrar", dict(destino=1))
        e = self.p.a.escritorio(i)
        self.assertEqual((self.fila(a), e["dueno"], e["estado"]), (None, 1, "listo"))
        self.assertEqual([(u["usuario"], u["abierto"]) for u in self.p.a.todos("SELECT * FROM usos WHERE escritorio=? ORDER BY n", i)], [("ana", 0), ("jefa", 1)])
        await self.bien(self.admin, f"personas/{b}/borrar", dict(escritorios=True))
        await self.sin_bajas()
        self.assertEqual((self.fila(b), self.p.a.escritorio(j)), (None, None))

    async def test_antes_de_borrar_dice_lo_que_pasa_a_otro(self):
        d, g = self.cuenta("doc", "docente"), self.cuenta("ana")
        i = await self.crear(d, ram=1024)
        await self.hasta(i, "listo")
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('mia','Redes 1','v','lista',1,?)", d)
        self.p.a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d1','Práctica 3',?,'general',1)", d)
        self.p.a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) VALUES('Aula 12','grupo',?,'general','10.9.0.0/24',1),('Suya','personal',?,'general','10.9.1.0/24',1)", d, d)
        r = await self.bien(self.admin, f"personas/{d}/borrar", metodo="GET")
        self.assertEqual(r, {"escritorios": 1, "papelera": 0, "pasan": {"plantillas": ["Redes 1"], "despliegues": ["Práctica 3"], "medios": [], "redes": ["Aula 12"], "prácticas": []}})
        r = await self.bien(self.admin, f"personas/{g}/borrar", metodo="GET")
        self.assertFalse(any(r["pasan"].values()))

    async def test_borrar_pasando_los_escritorios_es_todo_o_nada(self):
        a, b = self.cuenta("ana"), self.cuenta("eva")
        es = [await self.crear(a, ram=1024) for _ in range(2)]
        for i in es: await self.hasta(i, "listo")
        antes = lambda: (self.fila(a)["activa"], sorted(x["dueno"] for x in self.p.a.todos("SELECT dueno FROM escritorios")), self.p.a.todos("SELECT * FROM bajas"))
        real, vez = self.p.cambiar_dueno, []
        def corta(*x):
            vez.append(1)
            if len(vez) == 2: raise RuntimeError("se va la luz")
            return real(*x)
        self.p.cambiar_dueno = corta
        self.assertEqual((await self.ped(self.admin, "POST", f"personas/{a}/borrar", dict(destino=b)))[0], 500)
        self.assertEqual(antes(), (1, [a, a], []))
        self.p.cambiar_dueno = real
        await self.bien(self.admin, f"personas/{a}/borrar", dict(destino=b))
        await self.sin_bajas()
        self.assertEqual((self.fila(a), {x["dueno"] for x in self.p.a.todos("SELECT dueno FROM escritorios")}), (None, {b}))

    async def test_en_bloque(self):
        doc, d = await self.entra("doc", "docente")
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G1')", d)
        a, b, c = self.cuenta("ana"), self.cuenta("eva"), self.cuenta("cai", grupo="G9")
        await self.mal(doc, "personas/bloque", 403, dict(ids=[a], accion="borrar"))
        r = await self.bien(doc, "personas/bloque", dict(ids=[a, b, c, 1, "x", a], accion="claves"))
        self.assertEqual((r["hechos"], {x["usuario"] for x in r["claves"]}, [x["nombre"] for x in r["fallos"]]), (2, {"ana", "eva"}, ["Una cuenta"] * 2))
        self.assertEqual(self.fila(a)["cambiar"], 1)
        for que, v in (("desactivar", None), ("grupo", "G9"), ("anadir", "Taller")):
            await self.bien(self.admin, "personas/bloque", dict(ids=[a, b], accion=que, valor=v))
        self.assertEqual((self.fila(b)["activa"], self.fila(b)["grupo"], len(self.p.a.todos("SELECT * FROM secundarios"))), (0, "G9", 2))
        await self.bien(self.admin, "personas/bloque", dict(ids=[a, b], accion="quitar", valor="Taller"))
        self.assertEqual(self.p.a.todos("SELECT * FROM secundarios"), [])
        for m in (dict(ids="x", accion="activar"), dict(ids=[a], accion="nada"), dict(ids=[a], accion=["borrar"]), dict(ids=list(range(501)), accion="activar")):
            await self.mal(self.admin, "personas/bloque", 400, m)
        await self.bien(self.admin, "personas/bloque", dict(ids=[a, b, 1], accion="borrar"))
        await self.sin_bajas()
        self.assertEqual((self.fila(a), self.fila(b)), (None, None))
        self.assertTrue(self.fila(1))

    # CSV
    async def test_alta_por_csv(self):
        ges, _ = await self.entra("ges", "gestor")
        self.cuenta("ya.esta")
        await self.bien(self.admin, "categorias", dict(nombre="Otra"))
        t = ("\ufeffUsuario;Nombre;Grupo;Rol;Categoría;Grupos secundarios\r\n;Ana Gil;g1;;;Taller|Robótica\r\n;Ana Gil;G2;alumnado;General;\r\nprofe;Pep;;profesorado;;\r\nya.esta;Ya;;;;\r\n"
             "jefe;Jefe;;admin;;\r\nMAL USUARIO;X;;;;\r\nprofe;Otro;;;;\r\n;Zoe;;;Otra;\r\n;;G1;;;\r\nlisto;L;;jefazo;;\r\n")
        antes = len(self.p.a.todos("SELECT * FROM personas"))
        f = (await self.bien(ges, "personas/csv", dict(texto=t)))["filas"]
        self.assertEqual(len(self.p.a.todos("SELECT * FROM personas")), antes)
        self.assertEqual([(x["usuario"], x["ya"], bool(x["error"])) for x in f],
                         [("ana.gil", False, False), ("ana.gil.2", False, False), ("profe", False, False), ("ya.esta", True, False), ("jefe", False, True),
                          ("mal usuario", False, True), ("profe", False, True), ("", False, True), ("", False, True), ("listo", False, True)])
        self.assertEqual((f[0]["grupo"], f[2]["rol"], f[0]["linea"]), ("G1", "docente", 2))
        r = await self.bien(ges, "personas/csv", dict(texto=t, crear=True))
        self.assertEqual((len(r["creadas"]), r["ya"], len(r["fallos"])), (3, 1, 6))
        self.assertEqual(len(self.p.a.todos("SELECT * FROM secundarios")), 2)
        c, u = await self.cliente(), r["creadas"][0]
        await self.bien(c, "entrar", dict(usuario=u["usuario"], clave=u["clave"]))
        await self.mal(c, "estado", 403, metodo="GET")
        self.assertEqual((await self.bien(ges, "personas/csv", dict(texto=t, crear=True)))["creadas"], [])        # repetirlo no duplica
        self.assertIn("una a una", (await self.bien(self.admin, "personas/csv", dict(texto="usuario,nombre,rol\nj2,J J,admin")))["filas"][0]["error"])
        for m in ("", "hola", "nombre\n" + "Ana\n" * 201, 'nombre\n"Ana', "nombre,name\nA,B", 7, "nombre\n\n"):
            await self.mal(ges, "personas/csv", 400, dict(texto=m))

    async def test_exportar_cambiar_y_volver_a_cargar(self):
        ges, _ = await self.entra("ges", "gestor")
        a, b = self.cuenta("ana"), self.cuenta("eva")
        self.cuenta("cai", grupo="G2")
        await self.bien(ges, f"personas/{a}", dict(nombre="=HYPERLINK(\"http://malo\")"))
        t = await self.texto(ges, "personas/csv?grupo=G1")
        self.assertIn("\"'=HYPERLINK(", t)
        for x in ("cai", "jefa", "scrypt"):
            self.assertNotIn(x, t)
        self.assertTrue(all(not x["cambios"] and not x["error"] for x in (await self.bien(ges, "personas/csv/cambios", dict(texto=t)))["filas"]))
        t = "usuario;nombre;grupo;rol;activa;secundarios\nana;Ana;;docente;;\neva;;g2;;no;Taller\nnadie;X;;;;\njefa;X;;;;\nges;X;;;;\ncai;;;gestor;;\n"
        f = (await self.bien(ges, "personas/csv/cambios", dict(texto=t)))["filas"]
        self.assertEqual([bool(x["error"]) for x in f], [False, False, True, True, True, True])
        self.assertEqual(f[1]["cambios"], [["grupo", "G1", "G2"], ["activa", True, False], ["secundarios", [], ["Taller"]]])
        self.assertEqual(self.fila(b)["grupo"], "G1")
        r = await self.bien(ges, "personas/csv/cambios", dict(texto=t, aplicar=True))
        a, b = self.fila(a), self.fila(b)
        self.assertEqual((r["hechos"], a["rol"], a["grupo"], b["grupo"], b["activa"], b["nombre"]), (2, "docente", "G1", "G2", 0, "Eva"))

    def test_csv_no_ejecuta(self):
        t = csvs.escribir(("a",), [["=1+1"], ["+3"], ["-3"], ["@x"], ["\tx"], ["bien"], ['co"mi;lla']])
        self.assertEqual(t.count('"\''), 5)
        self.assertIn('"co""mi;lla"', t)

    # Cuotas
    async def test_cuotas_por_orden(self):
        ana, a = await self.entra("ana", "alumno", "G1")
        self.comparte("debian13xfce", ("todos", ""))
        await self.crear(a, ram=1024, encender=False)          # lo que da el docente no gasta su cuota
        for _ in range(3):
            await self.bien(ana, "escritorios", PROPIO)
        self.assertIn("máximo de 3", await self.mal(ana, "escritorios", 409, PROPIO))
        for amb, cl, n in (("categoria", "general", 4), ("grupo", "general/G1", 5), ("persona", str(a), None)):
            await self.bien(self.admin, "cuotas", dict(ambito=amb, clave=cl, cuota=dict(escritorios=n)))
            self.assertEqual(self.x.cuotas.de(self.fila(a))["escritorios"], (n, amb))
        self.assertEqual(self.x.cuotas.de(self.fila(a))["marcha"], (2, "rol"))
        await self.bien(ana, "escritorios", PROPIO)
        ids = [e["id"] for e in self.p.a.todos("SELECT id FROM escritorios WHERE dueno=? ORDER BY creado", a)]
        for i in ids:
            await self.hasta(i, "apagado")
        for i in ids[1:3]:                                     # los suyos tienen 1 procesador y 1 GB
            await self.bien(ana, f"escritorios/{i}/encender")
        self.assertIn("2 escritorios en marcha", await self.mal(ana, f"escritorios/{ids[3]}/encender", 409))
        r = await self.ve(ana, "cuota")
        self.assertEqual((r["uso"]["marcha"], r["uso"]["escritorios"], r["cuota"]["marcha"], r["cuota"]["escritorios"]), (2, 4, 2, None))
        for cuota, dice in ((dict(marcha=9, ram=2560, cpu=3), "2,5 GB"), (dict(marcha=9, cpu=2), "2 procesadores")):
            await self.bien(self.admin, "cuotas", dict(ambito="persona", clave=str(a), cuota=cuota))
            self.assertIn(dice, await self.mal(ana, f"escritorios/{ids[3]}/encender", 409))
        await self.bien(self.admin, "cuotas", dict(ambito="rol", clave="alumno", cuota=dict(escritorios=0)))
        self.assertEqual(self.x.cuotas.de(self.fila(a))["ram"], (None, ""))
        yo = dict(ambito="persona", clave=str(a))
        for m in ({**yo, "cuota": dict(ram=-1)}, {**yo, "cuota": dict(ram=True)}, {**yo, "cuota": dict(x=1)}, yo, {**yo, "cuota": {}, "limite": {}},
                  dict(ambito="rol", clave="admin", cuota={}), dict(ambito="nada", clave="", cuota={}), dict(ambito=["a"], clave="", cuota={})):
            await self.mal(self.admin, "cuotas", 400, m)

    async def test_limites_conjuntos_y_permisos(self):
        ges, g = await self.entra("ges", "gestor")
        doc, _ = await self.entra("doc", "docente")
        a, b = self.cuenta("ana"), self.cuenta("eva")
        await self.bien(self.admin, "categorias", dict(nombre="Otra"))
        o = self.cuenta("cai", categoria="otra")
        await self.mal(doc, "cuotas", 403, dict(ambito="persona", clave=str(a), cuota={}))
        for amb, cl, cod in (("categoria", "general", 403), ("rol", "alumno", 403), ("persona", str(o), 404), ("persona", str(g), 404), ("grupo", "otra/G1", 404)):
            await self.mal(ges, "cuotas", cod, dict(ambito=amb, clave=cl, cuota={}))
        await self.bien(ges, "cuotas", dict(ambito="grupo", clave="general/G1", cuota={}, limite=dict(escritorios=3, marcha=1)))
        i, j = await self.crear(a, ram=1024), await self.crear(b, ram=1024, encender=False)
        await self.hasta(i, "listo")
        await self.hasta(j, "apagado")
        self.assertIn("grupo G1", await self.mal(self.admin, f"escritorios/{j}/encender", 409))
        await self.crear(b, ram=1024, encender=False)
        self.assertIn("grupo G1", await self.mal(self.admin, "escritorios", 409, {**PROPIO, "dueno": b}))
        clase = dict(grupo="G1", nombres=["Uno", "Dos"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        await self.bien(self.admin, "cuotas", dict(ambito="grupo", clave="general/G1", cuota={}, limite=dict(personas=2)))
        self.assertIn("máximo de 2", await self.mal(self.admin, "clase", 409, clase))
        self.assertIn("máximo de 2", (await self.bien(ges, "personas/csv", dict(texto="nombre;grupo\nTres;G1")))["filas"][0]["error"])
        await self.mal(ges, "personas", 409, dict(usuario="n1", nombre="N", grupo="G1", rol="alumno"))
        self.assertEqual((await self.ve(ges, "cuotas?ambito=grupo&clave=general/G1"))["uso"]["personas"], 2)
        await self.bien(self.admin, "clase", {**clase, "categoria": "otra"})
        self.assertEqual(len(self.p.a.todos("SELECT * FROM personas WHERE categoria='otra'")), 3)

    async def test_plantillas_del_docente(self):
        doc, d = await self.entra("doc", "docente")
        i = await self.crear(d, ram=1024)
        await self.hasta(i, "listo")
        await self.bien(self.admin, "cuotas", dict(ambito="rol", clave="docente", cuota=dict(plantillas=0)))
        self.assertIn("no puede crear plantillas", await self.mal(doc, "plantillas", 409, dict(escritorio=i, nombre="P")))
        await self.bien(self.admin, "cuotas", dict(ambito="persona", clave=str(d), cuota=dict(plantillas=1)))
        await self.bien(doc, "plantillas", dict(escritorio=i, nombre="P"))
        await self.hasta(i, "apagado")
        self.assertEqual((await self.ve(doc, "cuota"))["uso"]["plantillas"], 1)

    # Historial
    async def test_entradas_y_salidas(self):
        ges, _ = await self.entra("ges", "gestor")
        ana, _ = await self.entra("ana", "alumno", "G1")
        await self.bien(self.admin, "categorias", dict(nombre="Otra"))
        await self.entra("cai", "alumno", "G1", "otra")
        l = (await self.ve(ges, "entradas"))["filas"]
        self.assertEqual([(x["usuario"], x["viva"], x["direccion"]) for x in l], [("ana", 1, "127.0.0.1"), ("ges", 1, "127.0.0.1")])
        self.assertNotIn("huella", l[0])
        await self.bien(ana, "salir")
        x = (await self.ve(ges, "entradas?quien=AN"))["filas"][0]
        self.assertTrue(x["hasta"] >= x["desde"] and not x["viva"])
        self.assertIn('"cai"', await self.texto(self.admin, "entradas?csv=1"))
        self.assertNotIn('"cai"', await self.texto(ges, "entradas?csv=1"))
        self.p.a.hacer("UPDATE accesos SET desde=0")
        self.x.historial.limpiar()
        self.assertEqual({x["usuario"] for x in (await self.ve(self.admin, "entradas"))["filas"]}, {"jefa", "ges", "cai"})     # las abiertas se quedan

    async def test_actividad(self):
        ges, _ = await self.entra("ges", "gestor")
        doc, _ = await self.entra("doc", "docente")
        a = self.cuenta("ana")
        await self.bien(ges, f"personas/{a}", dict(nombre="Ana G"))
        l = (await self.ve(ges, "registro"))["filas"]
        self.assertEqual({x["quien"] for x in l}, {"ges", "doc"})       # nada de administración
        await self.mal(doc, "registro", 403, metodo="GET")
        self.assertEqual([x["que"] for x in (await self.ve(self.admin, "registro?accion=Edita&quien=ges"))["filas"]], ["Edita la cuenta ana: nombre"])
        self.assertIn("Configura", (await self.ve(self.admin, "registro"))["verbos"])
        self.assertNotIn("Configura", (await self.ve(ges, "registro"))["verbos"])
        self.assertEqual((await self.ve(ges, f"registro?antes={l[-1]['n']}"))["filas"], [])
        self.assertEqual((await self.ve(self.admin, "registro?desde=2001-01-01&hasta=2001-02-01"))["filas"], [])
        await self.mal(self.admin, "registro?desde=ayer", 400, metodo="GET")
        self.p.a.hacer("INSERT INTO registro(cuando,quien,que) VALUES(1,'x','Muy viejo')")
        self.assertIn("Muy viejo", await self.texto(self.admin, "registro?csv=1"))
        await self.mal(ges, "conservacion", 403, dict(acciones=30, entradas=30, uso=30))
        await self.mal(self.admin, "conservacion", 400, dict(acciones=1, entradas=30, uso=30))
        await self.bien(self.admin, "conservacion", dict(acciones=30, entradas=30, uso=30))
        self.assertNotIn("Muy viejo", await self.texto(self.admin, "registro?csv=1"))

    async def test_horas_de_uso(self):
        a, b = self.cuenta("ana"), self.cuenta("eva", grupo="G2")
        i = await self.crear(a, ram=1024)
        await self.hasta(i, "listo")
        self.assertEqual(self.p.a.uno("SELECT abierto FROM usos")["abierto"], 1)
        await self.bien(self.admin, f"escritorios/{i}/apagar")
        await self.hasta(i, "apagado")
        self.assertEqual([x["abierto"] for x in self.p.a.todos("SELECT abierto FROM usos")], [0])
        self.p.a.hacer("DELETE FROM usos")
        d0 = historial.medianoche(datetime.date(2026, 3, 28))

        def mete(p, u, g, x, y):
            self.p.a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,'E',?,?,?,'alumno',?,'general',1024,1,?,?,0)",
                           "e" + u, p, u, u, g, d0 + x * 3600, d0 + y * 3600)
        mete(a, "ana", "G1", -2, 1)
        mete(a, "ana", "G1", 23, 26)
        mete(b, "eva", "G2", 23.5, 24)
        marzo = "desde=2026-03-28&hasta=2026-03-29"             # el 29 cambia la hora
        r = await self.ve(self.admin, "uso?" + marzo)
        self.assertEqual([x[1] / 3600 for x in r["dias"]], [2.5, 2.0])
        self.assertEqual((r["segundos"] / 3600, r["pico"], r["personas"], r["arranques"]), (4.5, 2, 2, 3))
        self.assertEqual([(x["nombre"], x["segundos"] / 3600, x["veces"]) for x in r["filas"]], [("ana", 4.0, 2), ("eva", 0.5, 1)])
        self.assertEqual([x["nombre"] for x in (await self.ve(self.admin, "uso?por=grupo&" + marzo))["filas"]], ["G1", "G2"])
        doc, d = await self.entra("doc", "docente")
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G2')", d)
        r = await self.ve(doc, "uso?" + marzo)
        self.assertEqual((r["segundos"] / 3600, [x["nombre"] for x in r["filas"]]), (0.5, ["eva"]))
        self.assertIn('"4,00"', await self.texto(self.admin, "uso?csv=1&" + marzo))
        for m in ("uso?desde=2020-01-01", "uso?por=clave", "uso?desde=2026-02-02&hasta=2026-01-01"):
            await self.mal(self.admin, m, 400, metodo="GET")

    async def test_uso_tras_una_caida(self):
        a = self.cuenta("ana")
        i, j = await self.crear(a, ram=1024), await self.crear(a, ram=1024)
        await self.hasta(i, "listo")
        await self.hasta(j, "listo")
        self.p.a.hacer("UPDATE usos SET desde=1000, hasta=2000")
        u, self.x.historial.latido = self.p.a.escritorio(j)["uuid"], lambda: None
        await self.cerrar()
        self.m.vivos.discard(u)
        await self.abrir()
        f = {x["escritorio"]: x for x in self.p.a.todos("SELECT * FROM usos")}
        self.assertEqual((f[j]["hasta"], f[j]["abierto"], f[i]["abierto"]), (2000, 0, 1))
        self.assertGreater(f[i]["hasta"], time.time() - 60)

    # Contraseñas
    async def test_normas_de_contrasena(self):
        ges, _ = await self.entra("ges", "gestor")
        ana, a = await self.entra("ana", "alumno", "G1")
        n = dict(largo=12, minuscula=True, mayuscula=True, numero=True, simbolo=False, sin_usuario=True, dias=90)
        for m in (dict(largo=6), dict(largo=True), dict(dias=5), dict(dias=-5), dict(numero=11), dict(x=1)):
            await self.mal(ges, "categorias/general/politica", 400, {**n, **m})
        await self.bien(ges, "categorias/general/politica", n)
        self.assertIn("mayúscula y un número", (await self.ve(ana, "yo"))["politica"])
        for c in ("sinmayuscula99", "SinNumeroNinguno", "Con-ana-dentro-99"):
            self.assertIn("12 caracteres", await self.mal(ana, "clave", 400, dict(actual=CLAVE, nueva=c)))
        await self.bien(ana, "clave", dict(actual=CLAVE, nueva="Ahora Vale 2026"))
        self.p.a.hacer("UPDATE personas SET clave_desde=? WHERE id=?", time.time() - 91 * 86400, a)
        await self.ve(ana, "estado")                # a media clase no se corta: se pide al volver a entrar
        await self.bien(ana, "entrar", dict(usuario="ana", clave="Ahora Vale 2026"))
        await self.mal(ana, "estado", 403, metodo="GET")
        await self.bien(ana, "clave", dict(actual="Ahora Vale 2026", nueva="Otra Distinta 27"))
        await self.ve(ana, "estado")

    # Ver como otra persona
    async def test_ver_como(self):
        ges, _ = await self.entra("ges", "gestor")
        _, a = await self.entra("ana", "alumno", "G1")
        otro = self.cuenta("jefe2", "admin", "")
        await self.mal(ges, f"personas/{a}/ver-como", 403)
        await self.mal(self.admin, f"personas/{otro}/ver-como", 403)
        await self.mal(self.admin, "personas/1/ver-como", 409)
        await self.mal(self.admin, "volver", 409)
        self.p.a.hacer("UPDATE personas SET cambiar=1 WHERE id=?", a)
        await self.bien(self.admin, f"personas/{a}/ver-como")
        y = (await self.ve(self.admin, "yo"))["persona"]
        self.assertEqual((y["usuario"], y["suplente"], y["cambiar"]), ("ana", "jefa", 0))
        self.assertNotIn("personas", await self.ve(self.admin, "estado"))
        self.assertIn("otra persona", await self.mal(self.admin, "clave", 403, dict(actual=CLAVE, nueva="otra clave larga")))
        self.comparte("debian13xfce", ("todos", ""))
        await self.bien(self.admin, "escritorios", PROPIO)
        q = self.p.a.todos("SELECT quien, que FROM registro ORDER BY id DESC LIMIT 2")
        self.assertEqual((q[0]["quien"], q[0]["que"], q[1]["que"]), ("jefa", "Crea «E» para ana (viendo como ana)", "Ve el portal como ana"))
        await self.bien(self.admin, "volver")
        self.assertEqual((await self.ve(self.admin, "yo"))["persona"]["usuario"], "jefa")
        self.assertEqual((self.p.a.todos("SELECT * FROM suplencias"), len(self.p.a.todos("SELECT * FROM sesiones WHERE persona=1"))), ([], 1))
        self.assertEqual([(x["usuario"], x["suplente"]) for x in (await self.ve(self.admin, "entradas?quien=ana"))["filas"]], [("ana", "jefa"), ("ana", None)])
        # Quien pierde la administración mientras tanto no vuelve; y salir cierra también su sesión de antes.
        await self.bien(self.admin, f"personas/{a}/ver-como")
        self.p.a.hacer("UPDATE personas SET rol='docente' WHERE id=1")
        await self.mal(self.admin, "estado", 401, metodo="GET")         # ni sigue dentro como la otra persona
        await self.mal(self.admin, "volver", 401)
        self.p.a.hacer("UPDATE personas SET rol='admin' WHERE id=1")
        await self.bien(self.admin, "entrar", dict(usuario="jefa", clave=CLAVE))
        await self.bien(self.admin, f"personas/{a}/ver-como")
        await self.bien(self.admin, "salir")
        self.assertEqual(self.p.a.todos("SELECT * FROM sesiones WHERE persona=1"), [])

    async def test_nadie_sin_permiso(self):
        ana, _ = await self.entra("ana", "alumno", "G1")
        nadie, suyas = await self.cliente(), {"/api/cuota", "/api/volver"}
        for ruta in self.x.rutas():
            camino = ruta.path.replace(r"{pid:\d{1,12}}", "1").replace("{cid:[a-z0-9-]{1,40}}", "general").replace("{rol}", "alumno")
            self.assertEqual((await self.ped(nadie, ruta.method, camino[5:], {}))[0], 401, camino)
            if camino not in suyas:
                self.assertEqual((await self.ped(ana, ruta.method, camino[5:], {}))[0], 403, camino)

    async def test_desde_una_base_anterior(self):
        """La base que ya está en uso (versión 2, sin estas columnas) se amplía al abrir."""
        ruta = str(self.dir / "v2.db")
        v = sqlite3.connect(ruta)
        v.executescript("""CREATE TABLE personas(id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE, nombre TEXT NOT NULL, grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL,
            clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, categoria TEXT NOT NULL DEFAULT 'general', activa INTEGER NOT NULL DEFAULT 1);
          CREATE TABLE registro(id INTEGER PRIMARY KEY, cuando REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL); INSERT INTO registro VALUES(1,1,'jefa','Entra');
          INSERT INTO personas VALUES(1,'jefa','Jefa','','admin','x',0,1,'general',1); PRAGMA user_version=2;""")
        v.close()
        a = Almacen(ruta)
        for x in self.p.partes:
            a.ampliar(x.esquema, x.columnas)
        a.anotar("jefa", "Hola")
        a.anotar("nadie", "Hola")
        h = historial.Historial(a)
        self.assertEqual((len(h.acciones(dict(id=1, rol="admin"), {})), a.uno("SELECT rol FROM registro WHERE id=2")["rol"]), (3, "admin"))
        a.abrir_sesion(1)
        self.assertEqual(a.uno("SELECT usuario FROM accesos")["usuario"], "jefa")
        a.poner_clave(1, CLAVE)
        self.assertTrue(a.uno("SELECT hasta FROM accesos")["hasta"])
        a.db.close()


for n in dir(Base):             # las del portal se pasan en su archivo
    if n.startswith("test_"):
        setattr(Personas, n, None)
del Base

if __name__ == "__main__":
    unittest.main()
