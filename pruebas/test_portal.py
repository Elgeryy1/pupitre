"""Pruebas del portal con un motor simulado. No tocan libvirt. Uso: python -m unittest pruebas.test_portal"""
import asyncio, os, pathlib, sqlite3, tempfile, time, unittest
from unittest import mock
from xml.etree import ElementTree
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer
from vdi import motor, permisos, servicio, web
from vdi.almacen import Almacen


class Falso:
    """Almacén y máquinas de mentira. Los discos tienen contenido, base, tamaño y sello, como los de verdad."""
    prefijo = "vdi"
    def __init__(self):
        self.discos, self.vivos, self.prestos, self.fallar, self.quietas = {web.BASE}, set(), True, None, set()
        self.base, self.dentro, self.gib, self.sellos, self.uso, self.libre, self.lento = {}, {web.BASE: b"debian"}, {}, {}, {}, 10**11, 0
    def preparar(self): return []
    def nuevo(self, n, base=None, dentro=b"", gib=20):
        assert n not in self.discos, n
        self.discos.add(n); self.dentro[n], self.gib[n], self.sellos[n] = dentro, gib, 0
        self.base.pop(n, None)
        if base: self.base[n] = base
    def disco_desde(self, base, nuevo, gib=0):
        assert base in self.discos, base
        if nuevo not in self.discos: self.nuevo(nuevo, base, gib=max(20, gib))
    def copiar_disco(self, o, n):
        if self.fallar == "copiar": raise RuntimeError("disco lleno /ruta/secreta")
        self.nuevo(n, dentro=self.entero(o))
    def copiar_capa(self, o, n):
        self.nuevo(n, self.base.get(o), b"a medias", self.gib[o])
        if self.fallar == "capa": raise RuntimeError("disco lleno /ruta/secreta")
        time.sleep(self.lento)
        self.dentro[n] = self.dentro[o]
    def entero(self, n):
        return (self.entero(self.base[n]) if n in self.base else b"") + self.dentro[n]
    def borrar_disco(self, n, ajeno=False):
        assert ajeno or n.startswith("vdi-"), n
        if [x for x in self.discos if self.base.get(x) == n]: raise motor.EnUso(n)
        self.discos.discard(n)
    def existe_disco(self, n): return n in self.discos
    def volumen(self, n):
        assert n in self.discos, n
        return {"capacidad": self.gib.get(n, 20) * 2**30, "ocupado": 1000 + len(self.dentro.get(n, b"")), "largo": len(self.dentro.get(n, b"")),
                "base": "/almacen/" + self.base[n] if n in self.base else None, "sello": str(self.sellos.get(n, 0))}
    def volumenes(self): return {n: self.volumen(n) for n in set(self.discos)}
    def ampliar_disco(self, n, gib): self.gib[n] = max(gib, self.gib.get(n, 20))
    def vaciar_huecos(self, u): return True
    def discos_en_marcha(self): return {n: {"uuid": u, "destino": "vda", "lectura": False} for n, u in self.uso.items() if u in self.vivos}
    def ruta_disco(self, n): return "/almacen/" + n
    def bajar(self, n, poner, cortar):
        for x in (self.dentro[n][:3], self.dentro[n][3:]):
            time.sleep(self.lento); poner(x); cortar()
    def subir(self, n, trozos, capacidad, plantilla):
        self.nuevo(n, dentro=b"a medias", gib=capacidad // 2**30)
        d = b"".join(trozos); self.dentro[n] = d
        if d in self.con_base: self.base[n] = self.con_base[d]
    con_base = {}
    def copia_viva(self, n, nuevo, cortar):
        assert n in self.discos_en_marcha(); self.nuevo(nuevo, dentro=self.entero(n)); return True
    def soltar_copias(self, us): pass
    def espacio(self): return {"total": 10**12, "libre": self.libre}
    def en_marcha(self): return set(self.vivos)
    def congeladas(self): return set(self.quietas)
    def seguir(self, u): self.quietas.discard(u)
    def encender(self, e):
        assert e["volumen"] in self.discos
        self.vivos.add(e["uuid"]); self.uso[e["volumen"]] = e["uuid"]; self.sellos[e["volumen"]] = self.sellos.get(e["volumen"], 0) + 1
    def apagar(self, u): self.vivos.discard(u)
    def final(self, u): return self.finales.get(u, True)
    finales = {}
    forzar = apagar
    def reiniciar(self, u): pass
    def listo(self, u): return self.prestos and u in self.vivos
    def limpiar_identidad(self, u): pass
    def miniatura(self, u, ancho=560): return b"jpg"
    def pantalla(self, u): return None


class Caso(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name) / "datos"
        self.m = Falso()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(servicio, "memoria_libre", lambda: 60000).start()
        await self.abrir()

    async def abrir(self):
        self.app = web.montar(self.dir, self.m, ram_max=6144)
        self.srv = TestServer(self.app)
        await self.srv.start_server()
        self.clientes, self.p = [], self.app[web.PORTAL]
        self.admin = await self.cliente()

    async def asyncTearDown(self):
        await self.cerrar()
        self.tmp.cleanup()

    async def cerrar(self):
        for c in self.clientes: await c.close()
        await self.srv.close()
        self.p.a.db.close()

    async def cliente(self):
        c = TestClient(self.srv, cookie_jar=CookieJar(unsafe=True))
        self.clientes.append(c)
        return c

    async def ped(self, c, metodo, ruta, cuerpo=None, origen=True):
        cab = {"Origin": str(self.srv.make_url("")).rstrip("/")} if origen is True else ({"Origin": origen} if origen else {})
        r = await c.request(metodo, "/api/" + ruta, json=cuerpo if metodo == "POST" else None, headers=cab)
        return r.status, (await r.json() if r.content_type == "application/json" else None)

    async def configurar(self):
        cod = (self.dir / "codigo-instalacion").read_text()
        return await self.ped(self.admin, "POST", "configurar", dict(codigo=cod, usuario="jefa", nombre="Jefa", clave="una clave larga"))

    async def alumno(self, usuario):
        _, d = await self.ped(self.admin, "POST", "personas", dict(usuario=usuario, nombre=usuario.title(), grupo="G", rol="alumno"))
        c = await self.cliente()
        self.assertEqual((await self.ped(c, "POST", "entrar", dict(usuario=usuario, clave=d["clave"])))[0], 200)
        return c, d

    async def alumno_listo(self, usuario):
        c, d = await self.alumno(usuario)
        self.assertEqual((await self.ped(c, "POST", "clave", dict(actual=d["clave"], nueva="mi clave propia")))[0], 200)
        return c, d["id"]

    async def crear(self, dueno, **x):
        s, d = await self.ped(self.admin, "POST", "escritorios", {**dict(nombre="E", dueno=dueno, plantilla="debian13xfce", ram=2048, cpu=2, red="internet", encender=True), **x})
        self.assertEqual(s, 201, d)
        return d["id"]

    async def hasta(self, i, estado):
        for _ in range(100):
            e = self.p.a.escritorio(i)
            if (e and e["estado"]) == estado and i not in self.p.s.ocupados: return e
            await self.p.s.conciliar(); await asyncio.sleep(0.01)
        self.fail(f"{i}: {e and (e['estado'], e['aviso'])}, se esperaba {estado}")

    # Acceso
    async def test_primer_acceso(self):
        self.assertFalse((await self.ped(self.admin, "GET", "yo"))[1]["configurado"])
        s, _ = await self.ped(self.admin, "POST", "configurar", dict(codigo="0", usuario="x1", nombre="X", clave="una clave larga"))
        self.assertEqual(s, 403)
        self.assertEqual((await self.configurar())[0], 200)
        self.assertFalse((self.dir / "codigo-instalacion").exists())
        s, _ = await self.ped(await self.cliente(), "POST", "configurar", dict(codigo="", usuario="x1", nombre="X", clave="una clave larga"))
        self.assertEqual(s, 409)

    async def test_nada_sin_entrar(self):
        for m, r in (("GET", "estado"), ("GET", "registro"), ("POST", "escritorios"), ("POST", "clase"), ("POST", "personas"), ("DELETE", "personas/1"), ("GET", "escritorios/x/pantalla"), ("GET", "escritorios/x/miniatura")):
            self.assertEqual((await self.ped(self.admin, m, r, {}))[0], 401, r)

    async def test_origen(self):
        await self.configurar()
        for o in (False, "http://malo.example", "null"):
            self.assertEqual((await self.ped(self.admin, "POST", "personas", {}, origen=o))[0], 403)
        r = await self.admin.get("/api/escritorios/x/pantalla", headers={"Origin": "http://malo.example"})
        self.assertEqual(r.status, 403)

    async def test_freno_y_claves(self):
        await self.configurar()
        c = await self.cliente()
        est = [(await self.ped(c, "POST", "entrar", dict(usuario="jefa", clave="mal")))[0] for _ in range(6)]
        self.assertEqual(est, [401] * 5 + [429])
        crudo = b"".join(p.read_bytes() for p in self.dir.iterdir() if p.is_file())
        self.assertNotIn(b"una clave larga", crudo)
        for v in [x.value for x in self.admin.session.cookie_jar]:
            self.assertNotIn(v.encode(), crudo)

    async def test_clave_temporal_obliga(self):
        await self.configurar()
        c, d = await self.alumno("ana")
        self.assertEqual((await self.ped(c, "GET", "estado"))[0], 403)
        self.assertEqual((await self.ped(c, "POST", "clave", dict(actual=d["clave"], nueva="corta")))[0], 400)
        self.assertEqual((await self.ped(c, "POST", "clave", dict(actual=d["clave"], nueva="mi clave propia")))[0], 200)
        self.assertEqual((await self.ped(c, "GET", "estado"))[0], 200)

    async def test_renovar_clave_cierra_sesiones(self):
        await self.configurar()
        c, pid = await self.alumno_listo("ana")
        await self.ped(self.admin, "POST", f"personas/{pid}/clave", {})
        self.assertEqual((await self.ped(c, "GET", "estado"))[0], 401)

    # Permisos
    async def test_alumno_solo_lo_suyo(self):
        await self.configurar()
        ana, a = await self.alumno_listo("ana")
        luis, l = await self.alumno_listo("luis")
        i = await self.crear(a); await self.hasta(i, "listo")
        self.assertEqual(len((await self.ped(ana, "GET", "estado"))[1]["escritorios"]), 1)
        d = (await self.ped(luis, "GET", "estado"))[1]
        self.assertEqual((d["escritorios"], d["plantillas"]), ([], []))
        for k in ("personas", "categorias", "docencia", "recursos"): self.assertNotIn(k, d)
        for m, r in (("POST", f"escritorios/{i}/apagar"), ("POST", f"escritorios/{i}/restaurar"), ("GET", f"escritorios/{i}/miniatura"), ("GET", f"escritorios/{i}/pantalla")):
            self.assertEqual((await self.ped(luis, m, r, {}))[0], 404, r)
        for m, r in (("DELETE", f"escritorios/{i}"), ("POST", "personas"), ("POST", "clase"), ("POST", "grupo"), ("POST", "plantillas"), ("GET", "registro"), ("DELETE", f"personas/{l}")):
            self.assertEqual((await self.ped(ana, m, r, {}))[0], 403, r)
        propio = dict(nombre="E", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
        self.assertEqual((await self.ped(ana, "POST", "escritorios", propio))[0], 400)       # no se la han compartido
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", "debian13xfce", [dict(con="persona", valor=a)])
        self.assertEqual((await self.ped(ana, "POST", "escritorios", {**propio, "dueno": l}))[0], 400)
        s, x = await self.ped(ana, "POST", "escritorios", propio); self.assertEqual(s, 201); await self.hasta(x["id"], "apagado")
        self.assertEqual((await self.ped(ana, "DELETE", "escritorios/" + x["id"]))[0], 200)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "listo")
        self.assertNotIn("uuid", (await self.ped(ana, "GET", "estado"))[1]["escritorios"][0])

    async def entra(self, usuario, rol, grupo="", categoria="general"):
        pid = self.p.a.crear_persona(usuario, usuario, grupo, rol, "una clave larga", categoria)[0]
        c = await self.cliente()
        self.assertEqual((await self.ped(c, "POST", "entrar", dict(usuario=usuario, clave="una clave larga")))[0], 200)
        return c, pid

    async def test_alcance_por_rol(self):
        await self.configurar()
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        doc, d = await self.entra("doc", "docente"); ges, g = await self.entra("ges", "gestor")
        a, b, c = [self.p.a.crear_persona(*x[:3], "alumno", "una clave larga", x[3])[0] for x in (("a1", "A", "G1", "general"), ("b1", "B", "G2", "general"), ("c1", "C", "G1", "otra"))]
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G1')", d)
        es = {x: await self.crear(x, ram=1024, encender=False) for x in (1, d, a, b, c)}
        for i in es.values(): await self.hasta(i, "apagado")
        async def ve(cli): return {e["dueno"] for e in (await self.ped(cli, "GET", "estado"))[1]["escritorios"]}
        self.assertEqual((await ve(self.admin), await ve(ges), await ve(doc)), ({1, d, a, b, c}, {d, a, b}, {d, a}))
        self.assertEqual((await self.ped(doc, "POST", f"escritorios/{es[c]}/encender", {}))[0], 404)
        self.assertEqual((await self.ped(ges, "DELETE", "personas/1"))[0], 404)
        self.assertEqual((await self.ped(ges, "POST", "personas", dict(usuario="x9", nombre="X", rol="gestor")))[0], 403)
        self.assertEqual((await self.ped(doc, "POST", f"personas/{b}/clave", {}))[0], 404)
        self.assertEqual((await self.ped(doc, "POST", f"personas/{a}/clave", {}))[0], 200)
        base = dict(nombres=["Eva"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        self.assertEqual((await self.ped(doc, "POST", "clase", {**base, "grupo": "G2"}))[0], 403)
        self.assertEqual((await self.ped(doc, "POST", "clase", {**base, "grupo": "G3"}))[0], 200)
        with self.assertRaises(Exception): permisos.compartir(self.p.a, self.p.a.uno("SELECT * FROM personas WHERE id=?", d), "plantilla", "x", [dict(con="todos")])

    async def test_migra_desde_la_primera_version(self):
        ruta = str(pathlib.Path(self.tmp.name) / "v1.db"); v = sqlite3.connect(ruta)
        v.executescript("""CREATE TABLE personas(id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE, nombre TEXT NOT NULL, grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL CHECK(rol IN('admin','alumno')), clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
          CREATE TABLE plantillas(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', volumen TEXT NOT NULL, estado TEXT NOT NULL, creado REAL NOT NULL);
          CREATE TABLE sesiones(huella TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, caduca REAL NOT NULL);
          CREATE TABLE escritorios(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id), plantilla TEXT NOT NULL REFERENCES plantillas(id), uuid TEXT UNIQUE NOT NULL, volumen TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL CHECK(red IN('internet','aislada')), estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, visto REAL);
          INSERT INTO personas VALUES(1,'jefa','Jefa','','admin','x',0,1); INSERT INTO plantillas VALUES('t','T','','v','lista',1);
          INSERT INTO sesiones VALUES('h',1,9); INSERT INTO escritorios VALUES('e','E',1,'t','u','d',1024,1,'internet','apagado','',1,1,NULL);""")
        v.close(); a = Almacen(ruta)
        self.assertEqual((a.uno("SELECT categoria c FROM personas")["c"], a.escritorio("e")["dueno"], len(a.todos("SELECT * FROM sesiones"))), ("general", 1, 1))
        a.crear_persona("doc", "Doc", "", "docente", "una clave larga")
        with self.assertRaises(sqlite3.IntegrityError): a.hacer("DELETE FROM personas WHERE id=1")
        a.db.close(); Almacen(ruta).db.close()

    # Escritorios
    async def test_vida(self):
        await self.configurar()
        self.p.a.ajustar("papelera", {"horas": 0})      # sin papelera: restaurar y eliminar no guardan nada (con ella, en test_almacenaje)
        i = await self.crear(1); e = await self.hasta(i, "listo")
        await self.ped(self.admin, "POST", f"escritorios/{i}/apagar", {}); await self.hasta(i, "apagado")
        foto = self.dir / "capturas" / (i + ".jpg")
        self.assertEqual((foto.read_bytes(), (await self.ped(self.admin, "GET", f"escritorios/{i}/miniatura"))[0]), (b"jpg", 200))
        self.assertIn(e["volumen"], self.m.discos)
        await self.ped(self.admin, "POST", f"escritorios/{i}/encender", {}); await self.hasta(i, "listo")
        self.m.vivos.clear(); await self.hasta(i, "apagado")
        await self.ped(self.admin, "POST", f"escritorios/{i}/restaurar", {}); n = await self.hasta(i, "apagado")
        self.assertNotEqual(n["volumen"], e["volumen"])
        self.assertFalse(foto.exists())
        self.assertEqual(self.m.discos, {web.BASE, n["volumen"]})
        await self.ped(self.admin, "DELETE", f"escritorios/{i}")
        await asyncio.wait(self.p.s.tareas or [asyncio.create_task(asyncio.sleep(0))])
        self.assertEqual((self.m.discos, self.p.a.escritorio(i)), ({web.BASE}, None))

    async def test_no_listo_hasta_que_lo_diga_el_invitado(self):
        await self.configurar()
        self.m.prestos = False
        i = await self.crear(1)
        for _ in range(5): await self.p.s.conciliar(); await asyncio.sleep(0.01)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "arrancando")
        self.m.vivos.clear(); await self.hasta(i, "error")

    async def test_limite_de_memoria(self):
        await self.configurar()
        ids = [await self.crear(1) for _ in range(5)]
        for _ in range(60): await self.p.s.conciliar(); await asyncio.sleep(0.01)
        est = [self.p.a.escritorio(i)["estado"] for i in ids]
        self.assertEqual((est.count("listo"), est.count("apagado")), (3, 2))
        s, d = await self.ped(self.admin, "POST", f"escritorios/{ids[est.index('apagado')]}/encender", {})
        self.assertEqual(s, 409); self.assertIn("memoria", d["error"])
        with mock.patch.object(servicio, "memoria_libre", lambda: 4000):
            await self.ped(self.admin, "POST", f"escritorios/{ids[est.index('listo')]}/apagar", {}); await self.hasta(ids[est.index("listo")], "apagado")
            self.assertEqual((await self.ped(self.admin, "POST", f"escritorios/{ids[est.index('apagado')]}/encender", {}))[0], 409)

    async def test_la_memoria_cuenta_hasta_que_se_para(self):
        """Guardar una plantilla o un punto tarda en apagar: mientras, su memoria sigue ocupada."""
        await self.configurar()
        a, b, c = [await self.crear(1) for _ in range(3)]
        for i in (a, b, c): await self.hasta(i, "listo")
        d = await self.crear(1, encender=False)
        with mock.patch.object(self.m, "apagar", lambda u: None):       # todavía se está apagando
            for estado in ("guardando", "copiando"):
                self.p.s.marcar(a, estado)
                self.assertEqual(self.p.s.ram_en_uso(), 6144)
                s, r = await self.ped(self.admin, "POST", f"escritorios/{d}/encender", {})
                self.assertEqual(s, 409); self.assertIn("memoria", r["error"])
        self.m.vivos.discard(self.p.a.escritorio(a)["uuid"]); await self.p.s.conciliar()
        self.assertEqual(self.p.s.ram_en_uso(), 4096)                   # ya parada, copiar su disco no gasta memoria
        self.assertEqual((await self.ped(self.admin, "POST", f"escritorios/{d}/encender", {}))[0], 200)

    async def test_datos_invalidos(self):
        await self.configurar()
        for x in (dict(ram=1), dict(ram="2048"), dict(cpu=64), dict(red="puente"), dict(dueno=99), dict(dueno=True), dict(plantilla="no"), dict(nombre=""), dict(nombre="a\0b"), dict(nombre=None)):
            s, _ = await self.ped(self.admin, "POST", "escritorios", {**dict(nombre="E", dueno=1, plantilla="debian13xfce", ram=2048, cpu=2, red="internet"), **x})
            self.assertEqual(s, 400, x)
        self.assertEqual(self.m.discos, {web.BASE})

    async def test_plantilla(self):
        await self.configurar()
        i = await self.crear(1); await self.hasta(i, "listo")
        self.assertEqual((await self.ped(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Con GIMP", detalle="")))[0], 202)
        await self.hasta(i, "apagado")
        t = [p for p in (await self.ped(self.admin, "GET", "estado"))[1]["plantillas"] if not p["fabrica"]][0]
        j = await self.crear(1, plantilla=t["id"]); await self.hasta(j, "listo")
        self.assertEqual((await self.ped(self.admin, "DELETE", "plantillas/" + t["id"]))[0], 409)
        self.assertEqual((await self.ped(self.admin, "DELETE", "plantillas/debian13xfce"))[0], 409)
        self.m.fallar = "copiar"; antes = set(self.m.discos)
        await self.ped(self.admin, "POST", "plantillas", dict(escritorio=j, nombre="Mala"))
        e = await self.hasta(j, "error")
        self.assertNotIn("ruta", e["aviso"]); self.assertEqual(self.m.discos, antes)

    async def test_clase_repetible(self):
        await self.configurar()
        d = dict(grupo="1A", nombres=["Ana Gil", "José Núñez", "Ana Gil", "李"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True)
        s, r = await self.ped(self.admin, "POST", "clase", d)
        self.assertEqual((s, [p["usuario"] for p in r["personas"]]), (200, ["ana.gil", "jose.nunez", "alumno"]))
        self.assertTrue(all(p["clave"] for p in r["personas"]))
        s, r = await self.ped(self.admin, "POST", "clase", {**d, "nombres": d["nombres"] + ["Eva Paz"]})
        self.assertEqual([bool(p["clave"]) for p in r["personas"]], [False, False, False, True])
        self.assertEqual(len(self.p.a.todos("SELECT * FROM escritorios")), 4)
        for e in self.p.a.todos("SELECT id FROM escritorios"): await self.hasta(e["id"], "listo")
        s, r = await self.ped(self.admin, "POST", "grupo", dict(grupo="1A", accion="apagar"))
        self.assertEqual((s, r["hechos"]), (200, 4))

    async def test_persona_con_escritorio_no_se_borra(self):
        await self.configurar()
        _, a = await self.alumno_listo("ana"); await self.crear(a)
        self.assertEqual((await self.ped(self.admin, "DELETE", f"personas/{a}"))[0], 409)
        self.assertEqual((await self.ped(self.admin, "DELETE", "personas/1"))[0], 409)

    # Caídas del portal a medias
    async def test_retoma_tras_caida(self):
        await self.configurar()
        self.p.a.ajustar("papelera", {"horas": 0})
        ids = {x: await self.crear(1, ram=1024) for x in ("creando", "restaurando", "borrando", "guardando", "listo")}
        for i in ids.values(): await self.hasta(i, "listo")
        for est, i in ids.items(): self.p.a.marcar(i, est)
        viejo = self.p.a.escritorio(ids["restaurando"])["volumen"]
        self.m.discos.discard(self.p.a.escritorio(ids["creando"])["volumen"]); self.m.discos.add("vdi-plantilla-rota.qcow2")
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado) VALUES('rota','R','','vdi-plantilla-rota.qcow2','guardando',0)")
        self.p.s.tareas.clear(); await self.cerrar(); await self.abrir()
        await self.hasta(ids["listo"], "listo"); await self.hasta(ids["restaurando"], "apagado"); await self.hasta(ids["guardando"], "listo")
        for _ in range(50):
            if not self.p.a.escritorio(ids["borrando"]): break
            await asyncio.sleep(0.01)
        self.assertIsNone(self.p.a.escritorio(ids["borrando"]))
        self.assertIn(self.p.a.escritorio(ids["creando"])["volumen"], self.m.discos)
        self.assertNotIn(viejo, self.m.discos); self.assertNotIn("vdi-plantilla-rota.qcow2", self.m.discos)
        self.assertEqual(len([x for x in self.m.discos if x != web.BASE]), 4)

    async def test_cabeceras_y_estaticos(self):
        r = await self.admin.get("/")
        self.assertEqual(r.status, 200); self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
        for x in ("/web/../vdi/web.py", "/web/%2e%2e/vdi/web.py", "/datos/portal.db"):
            self.assertEqual((await self.admin.get(x)).status, 404)


class Libvirt:
    """Lo justo para los filtros: uno que usa una máquina no se puede quitar, como en el de verdad."""
    def __init__(self, *hay, usados=()): self.hay, self.usados = {x: "" for x in hay}, set(usados)
    def listNWFilters(self): return list(self.hay)
    def nwfilterDefineXML(self, x):
        n = ElementTree.fromstring(x).get("name"); assert n not in self.hay, "redefinir un filtro corta a quien lo usa"; self.hay[n] = x
    def nwfilterLookupByName(self, n):
        def quitar():
            if n in self.usados: raise motor.libvirt.libvirtError("en uso")
            del self.hay[n]
        return mock.Mock(undefine=quitar)
    def listAllStoragePools(self): return [mock.Mock(**{"name.return_value": motor.POZO})]
    def listAllNetworks(self): return [mock.Mock(**{"name.return_value": motor.RED})]
    storagePoolLookupByName = networkLookupByName = lambda self, _: mock.Mock()


class Filtro(unittest.TestCase):
    def preparar(self, c):
        with mock.patch.object(motor.Motor, "c", c): motor.Motor().preparar()
        return sorted(c.hay)

    def tarjeta(self):
        e = dict(id="a", nombre="E", uuid="abcdef00-0000-4000-8000-000000000001", ram=1024, cpu=1, red="internet")
        return ElementTree.fromstring(motor.xml_dominio(e, "vdi-a", "/d", "/b")).find("devices/interface/filterref")

    def test_cada_tarjeta_atada_a_su_direccion(self):
        f, nuevo = self.tarjeta(), motor.nombre_filtro()
        self.assertEqual(f.get("filter"), nuevo)
        self.assertEqual({x.get("name"): x.get("value") for x in f}, {"CTRL_IP_LEARNING": "dhcp", "DHCPSERVER": motor.PUERTA})       # la aprende del DHCP, no de lo que diga la máquina
        c = Libvirt(); self.preparar(c)
        self.assertLessEqual({"no-mac-spoofing", "no-arp-mac-spoofing", "no-ip-spoofing", "no-arp-ip-spoofing"}, {x.get("filter") for x in ElementTree.fromstring(c.hay[nuevo])})

    def test_tras_una_pausa_vuelve_a_pedir_direccion(self):
        for cable, espera in (("", ["down", "up"]), ("<link state='up'/>", ["down", "up"]), ("<link state='down'/>", [])):
            d = mock.Mock(**{"XMLDesc.return_value": f"<domain><devices><interface type='udp'/><interface type='network'><mac address='a'/>{cable}</interface></devices></domain>"})
            with mock.patch.object(motor.Motor, "dominio", return_value=d), mock.patch.object(motor.time, "sleep"): motor.Motor().seguir("u")
            d.resume.assert_called_once(); self.assertEqual([ElementTree.fromstring(x.args[0]).find("link").get("state") for x in d.updateDeviceFlags.call_args_list], espera)

    def test_actualizar_no_toca_lo_que_esta_en_marcha(self):
        nuevo, ajenos = motor.nombre_filtro(), ["no-ip-spoofing", "vdiotra-alumno", "vdi-alumno-de-otro", "vdi-alumno2"]
        c = Libvirt("vdi-alumno", "vdi-alumno-0123abcd", *ajenos, usados=["vdi-alumno"])
        self.assertEqual(self.preparar(c), sorted(["vdi-alumno", nuevo, *ajenos]))
        self.assertEqual(self.preparar(c), sorted(["vdi-alumno", nuevo, *ajenos]))      # otra vez, y sigue igual
        c.usados.clear(); self.assertEqual(self.preparar(c), sorted([nuevo, *ajenos]))
        c.usados.add(nuevo)
        with mock.patch.object(motor, "ATAR", False):           # vuelta atrás con escritorios en marcha
            viejo = motor.nombre_filtro(); self.assertNotEqual(viejo, nuevo)
            self.assertEqual(self.preparar(c), sorted([viejo, nuevo, *ajenos]))
            self.assertNotIn("ip-spoofing", c.hay[viejo].replace("arp-mac", "")); self.assertEqual((self.tarjeta().get("filter"), len(self.tarjeta())), (viejo, 0))


if __name__ == "__main__":
    unittest.main()
