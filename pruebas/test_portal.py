"""Pruebas del portal con un motor simulado. No tocan libvirt. Uso: python -m unittest pruebas.test_portal"""
import asyncio, os, pathlib, sqlite3, tempfile, unittest
from unittest import mock
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer
from vdi import servicio, web


class Falso:
    prefijo = "vdi"
    def __init__(self):
        self.discos, self.vivos, self.prestos, self.fallar = {web.BASE}, set(), True, None
    def preparar(self): return []
    def disco_desde(self, base, nuevo):
        assert base in self.discos, base
        self.discos.add(nuevo)
    def copiar_disco(self, o, n):
        if self.fallar == "copiar": raise RuntimeError("disco lleno /ruta/secreta")
        self.discos.add(n)
    def borrar_disco(self, n):
        assert n.startswith("vdi-"), n
        self.discos.discard(n)
    def existe_disco(self, n): return n in self.discos
    def espacio(self): return {"total": 10**12, "libre": 10**11}
    def en_marcha(self): return set(self.vivos)
    def encender(self, e):
        assert e["volumen"] in self.discos
        self.vivos.add(e["uuid"])
    def apagar(self, u): self.vivos.discard(u)
    forzar = apagar
    def reiniciar(self, u): pass
    def listo(self, u): return self.prestos and u in self.vivos
    def limpiar_identidad(self, u): pass
    def miniatura(self, u): return b"jpg"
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
        self.assertEqual(d, {"escritorios": []})
        for m, r in (("POST", f"escritorios/{i}/apagar"), ("POST", f"escritorios/{i}/restaurar"), ("GET", f"escritorios/{i}/miniatura"), ("GET", f"escritorios/{i}/pantalla")):
            self.assertEqual((await self.ped(luis, m, r, {}))[0], 404, r)
        for m, r in (("DELETE", f"escritorios/{i}"), ("POST", "escritorios"), ("POST", "personas"), ("POST", "clase"), ("POST", "grupo"), ("POST", "plantillas"), ("GET", "registro"), ("DELETE", f"personas/{l}")):
            self.assertEqual((await self.ped(ana, m, r, {}))[0], 403, r)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "listo")
        self.assertNotIn("uuid", (await self.ped(ana, "GET", "estado"))[1]["escritorios"][0])

    # Escritorios
    async def test_vida(self):
        await self.configurar()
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
        ids = {x: await self.crear(1, ram=1024) for x in ("creando", "restaurando", "borrando", "guardando", "listo")}
        for i in ids.values(): await self.hasta(i, "listo")
        for est, i in ids.items(): self.p.a.marcar(i, est)
        viejo = self.p.a.escritorio(ids["restaurando"])["volumen"]
        self.m.discos.discard(self.p.a.escritorio(ids["creando"])["volumen"]); self.m.discos.add("vdi-plantilla-rota.qcow2")
        self.p.a.hacer("INSERT INTO plantillas VALUES('rota','R','','vdi-plantilla-rota.qcow2','guardando',0)")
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


if __name__ == "__main__":
    unittest.main()
