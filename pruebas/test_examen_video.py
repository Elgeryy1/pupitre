"""Grabación de exámenes: el grabador contra una pantalla de mentira con ffmpeg de verdad, y quién puede ver, conservar y borrar."""
import asyncio, json, os, shutil, socket, stat, struct, tempfile, pathlib, time, unittest
from unittest import mock
from vdi import copias, grabacion, motor
from pruebas import test_examen
from pruebas.test_examen import NADA

HAY = grabacion.disponible()
SI = {**NADA, "red": "todo"}


class Pantalla:
    """Un servidor VNC mínimo. Cada elemento de pasos es (ancho, alto, color) o un recuadro (x, y, w, h, color)."""
    def __init__(self, ancho=320, alto=200):
        self.medida, self.cola, self.s = (ancho, alto), asyncio.Queue(), None

    def abrir(self):
        a, b = socket.socketpair()
        self.lee = b
        self.bucle.call_soon_threadsafe(lambda: setattr(self, "t", asyncio.create_task(self.servir(b))))
        return a.detach()

    async def servir(self, s):
        r, w = await asyncio.open_connection(sock=s)
        try:
            w.write(b"RFB 003.008\n"); await r.readexactly(12); w.write(b"\1\1"); await r.readexactly(1); w.write(bytes(4)); await r.readexactly(1)
            w.write(struct.pack(">HH16sI", *self.medida, bytes(16), 0)); await r.readexactly(20 + 4 + 8)
            primera = True
            while True:
                await r.readexactly(10)
                if primera: d, primera = (0, 0, *self.medida, 90), False
                else: d = await self.cola.get()
                if len(d) == 3:
                    self.medida = d[:2]; w.write(struct.pack(">BxH4Hi", 0, 1, 0, 0, *d[:2], -223)); await r.readexactly(10); d = (0, 0, *d)
                x, y, an, al, color = d
                w.write(struct.pack(">BxH4Hi", 0, 1, x, y, an, al, 0) + bytes([color]) * (an * al * 4)); await w.drain()
        except (OSError, asyncio.IncompleteReadError): pass
        finally: w.close()


class Lista:
    def __init__(self, d): self.d, self.l = pathlib.Path(d), []
    def empieza(self, x): x.id, x.ruta = len(self.l), self.d / f"{len(self.l)}.webm"; grabacion.reservar(x.ruta); self.l.append(x)
    def acaba(self, x): x.acabado = True


@unittest.skipUnless(HAY, "hace falta ffmpeg")
class Grabador(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d); self.v = Pantalla(); self.v.bucle = asyncio.get_running_loop(); self.g = Lista(self.d)

    async def graba(self, s, pasos=(), fps=10, **mas):
        fin = time.time() + s; x = grabacion.Grabadora(self.v.abrir, self.g, fps, lambda: fin, **mas); t = asyncio.create_task(x.correr())
        for espera, paso in pasos: await asyncio.sleep(espera); self.v.cola.put_nowait(paso)
        await t; self.assertTrue(all(getattr(y, "acabado", 0) and y.proc.returncode == 0 for y in self.g.l)); return x

    def dura(self, ruta): return grabacion.reparar(ruta)

    async def test_graba_y_dura_lo_que_debe(self):
        x = await self.graba(4, [(1.3, (10, 10, 20, 20, 200)), (1, (100, 100, 60, 40, 30))]); self.assertEqual(x.fallo, ""); t, = self.g.l
        self.assertEqual(stat.S_IMODE(t.ruta.stat().st_mode), 0o600); s, donde = await asyncio.to_thread(self.dura, t.ruta); self.assertAlmostEqual(s, 4, delta=.6); self.assertEqual([k for k in t.activo if k], [1, 2])
        self.assertEqual(stat.S_IMODE(t.ruta.stat().st_mode), 0o600)

    async def test_lo_que_parpadea_no_es_un_cambio(self):
        cursor = (50, 50, 8, 16); await self.graba(4, [(1.3, (*cursor, 255)), (1, (*cursor, 0)), (1, (*cursor, 255))]); self.assertEqual(self.g.l[0].activo, [0, 1])

    async def test_trozos_y_cambio_de_medida(self):
        with mock.patch.object(grabacion, "TROZO", 1.5), mock.patch.object(grabacion, "ASENTAR", 0): await self.graba(4, [(2, (400, 300, 120))])
        self.assertEqual({(x.ancho, x.alto) for x in self.g.l}, {(320, 200), (400, 300)}); self.assertGreaterEqual(len(self.g.l), 3)
        for a, b in zip(self.g.l, self.g.l[1:]): self.assertLess(abs(b.desde - a.hasta), .3)
        junto = self.g.d / "junto.webm"; await asyncio.to_thread(grabacion.unir, [(x.ruta, x.hasta - x.desde) for x in self.g.l], junto); s, _ = await asyncio.to_thread(self.dura, junto); self.assertAlmostEqual(s, 4, delta=.8)

    async def test_medida_que_no_para_no_llena_de_archivos(self):
        await self.graba(3, [(.3, (300 + 10 * k, 200, 40 + k)) for k in range(8)]); self.assertEqual(len(self.g.l), 1)

    async def test_si_no_da_abasto_baja_el_ritmo(self):
        lento = ["python3", "-c", "import sys,time\nwhile sys.stdin.buffer.read(192000): time.sleep(.5)"]
        with mock.patch.object(grabacion, "orden", lambda *a: lento): x = await self.graba(6, [(.1, (k * 4 % 300, k * 3 % 180, 12, 12, k)) for k in range(50)])
        self.assertLess(x.fps, 10); self.assertTrue(self.g.l[0].lento); self.assertLess(self.g.l[0].fps, 10)

    async def test_ffmpeg_que_se_cae(self):
        with mock.patch.object(grabacion, "orden", lambda *a: ["false"]):
            x = grabacion.Grabadora(self.v.abrir, self.g, 10, lambda: time.time() + 9); await asyncio.wait_for(x.correr(), 8)
        self.assertIn("se ha parado", x.fallo)

    async def test_ffmpeg_que_se_cae_antes_de_la_primera_imagen(self):
        """Con el servidor cargado ya se ha ido cuando se va a preparar su tubo."""
        crear = asyncio.create_subprocess_exec
        async def despacio(*a, **k): p = await crear(*a, **k); await asyncio.sleep(.3); return p
        with mock.patch.object(asyncio, "create_subprocess_exec", despacio): await self.test_ffmpeg_que_se_cae()

    async def test_trozo_cortado_se_recupera(self):
        await self.graba(4, [(.2, (k * 9, k * 7, 40, 30, 10 * k)) for k in range(15)]); r = self.g.l[0].ruta; todo = r.read_bytes(); r.write_bytes(todo[:len(todo) * 6 // 10])
        s, _ = await asyncio.to_thread(self.dura, r); self.assertGreater(s, .5); r.write_bytes(os.urandom(5000)); self.assertIsNone(await asyncio.to_thread(self.dura, r))


class Permisos(test_examen.Examen):
    async def con_video(self, **x):
        """Un examen con un trozo de cada persona, puesto a mano."""
        self.m.pantalla = lambda u: None; self.x.video.puede = True; i = await self.empieza(grabar=True, permite=SI, **x); v = self.x.video; v.carpeta.mkdir(exist_ok=True)
        for q, p, e in ((self.ana, self.a, self.ea), (self.luis, self.l, self.el)):
            await self.ok(q, "POST", f"examenes/escritorio/{e}/enterado", {}); (v.carpeta / f"{e}.webm").write_bytes(b"video de " + e.encode())
            self.p.a.hacer("INSERT INTO examen_videos(examen,escritorio,persona,archivo,desde,hasta,bytes,fps,cerrado) VALUES(?,?,?,?,?,?,30,1,1)", i, e, p, f"{e}.webm", time.time() - 60, time.time())
        return i

    def quedan(self): return sorted(f.name for f in self.x.video.carpeta.glob("*"))
    def actividad(self): return [f["que"] for f in self.p.a.todos("SELECT que FROM registro")]

    async def test_no_entra_ni_se_graba_sin_leer(self):
        await self.aula(); self.x.video.puede = True; i = await self.empieza(grabar=True, permite=SI); v = self.x.video
        self.assertIn("lee el aviso", await self.no(self.ana, "GET", f"escritorios/{self.ea}/pantalla")); await self.no(self.ana, "POST", f"visores/{self.ea}/programa", cod=409)
        v.vuelta(); self.assertEqual(v.activas, {}); e = next(e for e in (await self.ok(self.ana, "GET", "estado"))["escritorios"] if e["id"] == self.ea); self.assertIn("graba tu pantalla", e["no_abre"])
        await self.no(self.luis, "POST", f"examenes/escritorio/{self.ea}/enterado", cod=404); await self.no(self.doc, "POST", f"examenes/escritorio/{self.ea}/enterado", cod=404); self.assertIsNone(self.puesto(i, self.ea)["visto"])
        self.m.pantalla = lambda u: time.sleep(1); await self.ok(self.ana, "POST", f"examenes/escritorio/{self.ea}/enterado", {}); self.assertTrue(self.puesto(i, self.ea)["visto"]); self.assertIsNone(self.puesto(i, self.el)["visto"])
        self.assertEqual([k[1] for k in v.activas], [self.ea]); x = (await self.ok(self.ana, "GET", f"examenes/escritorio/{self.ea}")); self.assertEqual((x["grabar"], x["enterado"], x["dias"]), (True, True, 30))

    async def test_apagada_por_defecto_y_lo_que_no_casa(self):
        await self.aula(); self.x.video.puede = True; await self.no(self.doc, "POST", "examenes", self.datos(grabar=True, permite={**NADA, "enlace": True}), 400)
        await self.no(self.doc, "POST", "examenes", self.datos(grabar=True, permite={k: "todo" if k == "red" else True for k in NADA}), 400)
        self.x.video.puede = False; self.assertIn("ffmpeg", await self.no(self.doc, "POST", "examenes", self.datos(grabar=True)))
        i = await self.empieza(); self.assertEqual(self.p.a.uno("SELECT grabar FROM examenes WHERE id=?", i)["grabar"], 0); self.x.video.vuelta(); self.assertEqual(self.x.video.activas, {}); self.assertEqual(self.p.a.todos("SELECT * FROM examen_marcas"), [])

    async def test_quien_la_ve(self):
        await self.aula(); otro, _ = await self.docente("otro", "G"); i = await self.con_video(); r = f"examenes/{i}/grabacion/{self.ea}"
        for q in (self.ana, self.luis): await self.no(q, "GET", r, cod=403)
        self.assertIn("quien puso el examen", await self.no(otro, "GET", r, cod=403)); await self.no(otro, "GET", r + "/descarga", cod=403); await self.no(otro, "POST", r, {"borrar": True}, 403)
        d = await self.ok(self.doc, "GET", r); self.assertEqual(d["nombre"], self.puesto(i, self.ea)["nombre"]); self.assertNotIn(".webm", json.dumps(d)); t = f"examenes/grabacion/{d['pase']}/{d['trozos'][0]['n']}"
        x = await self.doc.get("/api/" + t); self.assertEqual((x.status, await x.read(), x.headers["Content-Type"], x.headers["Cache-Control"]), (200, b"video de " + self.ea.encode(), "video/webm", "no-store"))
        x = await self.doc.get("/api/" + t, headers={"Range": "bytes=0-4"}); self.assertEqual((x.status, await x.read()), (206, b"video"))
        await self.no(otro, "GET", t, cod=404); await self.no(self.ana, "GET", t, cod=403); await self.no(self.doc, "GET", f"examenes/grabacion/{'x' * 32}/1", cod=404)
        ajeno = self.p.a.uno("SELECT id FROM examen_videos WHERE escritorio=?", self.el)["id"]; await self.no(self.doc, "GET", f"examenes/grabacion/{d['pase']}/{ajeno}", cod=404)
        self.x.video.pases[d["pase"]]["hasta"] = 0; await self.no(self.doc, "GET", t, cod=404); self.assertEqual(sum("Ve la grabación" in q for q in self.actividad()), 1); await self.ok(self.admin, "GET", r)
        p = next(x for x in (await self.ok(otro, "GET", "estado"))["examenes"] if x["id"] == i); self.assertFalse(p["ve_video"]); self.assertTrue(p["puestos"][0]["video"]["hay"])

    async def test_se_borra_sola_salvo_que_se_conserve(self):
        await self.aula(); i = await self.con_video(); r = f"examenes/{i}/grabacion/"; await self.ok(self.doc, "POST", r + self.ea, {"conservar": "Reclamación de la nota"}); self.assertTrue(any("Reclamación" in q for q in self.actividad()))
        self.p.a.hacer("UPDATE examen_videos SET hasta=hasta-29*86400"); self.x.video.podar(); self.assertEqual(len(self.quedan()), 2); self.p.a.hacer("UPDATE examen_videos SET hasta=hasta-2*86400"); (self.x.video.carpeta / "suelto.webm").write_bytes(b"x")
        self.x.video.podar(); self.assertEqual(self.quedan(), [f"{self.ea}.webm"]); await self.ok(self.doc, "POST", r + self.ea, {"conservar": ""}); self.x.video.podar(); self.assertEqual(self.quedan(), [])
        for d in ({}, {"conservar": 5}, {"conservar": "x" * 201}): await self.no(self.doc, "POST", r + self.ea, d, 400)

    async def test_borrar_cuenta_y_examen(self):
        await self.aula(); i = await self.con_video(); otro, _ = await self.docente("otro", "G"); await self.no(self.doc, "POST", f"examenes/{i}/grabacion/{self.ea}", {"borrar": True}); await self.ok(self.doc, "POST", f"examenes/{i}/anular", {}); await asyncio.sleep(.1); await self.x.cables()
        await self.ok(self.doc, "POST", f"examenes/{i}/grabacion/{self.el}", {"conservar": "Duda"}); self.x.al_borrar_persona({"id": self.a}, None); self.assertEqual(self.quedan(), [f"{self.el}.webm"])
        self.assertIn("grabaciones", await self.no(otro, "DELETE", f"examenes/{i}", cod=403)); await self.ok(self.doc, "DELETE", f"examenes/{i}"); self.assertEqual((self.quedan(), self.p.a.todos("SELECT * FROM examen_videos"), self.p.a.todos("SELECT * FROM examen_marcas")), ([], [], []))

    async def test_ajustes_y_sitio(self):
        await self.aula(); await self.no(self.doc, "GET", "examenes/grabaciones", cod=403); await self.ok(self.admin, "GET", "examenes/grabaciones")
        for d in ({"dias": 91, "tope": 20, "fps": 1}, {"dias": 0, "tope": 20, "fps": 1}, {"dias": 30, "tope": 20, "fps": 9}, {"dias": "30", "tope": 20, "fps": 1}): await self.no(self.admin, "POST", "examenes/grabaciones", d, 400)
        await self.ok(self.admin, "POST", "examenes/grabaciones", {"dias": 7, "tope": 1, "fps": 1}); self.x.video.puede = True
        d = await self.ok(self.doc, "POST", "examenes", self.datos(grabar=True, minutos=600, permite=SI, empieza=time.time() + 9e4)); self.assertEqual(d["avisos"], []); self.p.a.hacer("DELETE FROM examenes")
        i = await self.con_video(); self.p.a.hacer("UPDATE examen_videos SET bytes=2000000000"); self.x.video.vuelta_ = 0; self.m.pantalla = lambda u: None; self.x.video.vuelta()
        v = next(x for x in (await self.ok(self.doc, "GET", "examenes")) if x["id"] == i)["puestos"][0]["video"]; self.assertEqual(v["va"], "cortada"); self.assertIn("1 GB", v["por"])
        await self.ok(self.doc, "POST", f"examenes/{i}/anular", {}); await asyncio.sleep(.1); d = await self.ok(self.doc, "POST", "examenes", self.datos(grabar=True, permite=SI)); self.assertIn("puede cortarse", d["avisos"][0])

    async def test_limite_de_pantallas_a_la_vez(self):
        """Al llegar al límite el examen sigue, el docente lo sabe y quien esperaba empieza en cuanto hay hueco."""
        await self.aula(); await self.no(self.admin, "POST", "examenes/grabaciones", {"juntas": 0}, 400); await self.no(self.admin, "POST", "examenes/grabaciones", {"juntas": 201}, 400)
        await self.ok(self.admin, "POST", "examenes/grabaciones", {"juntas": 1}); v = self.x.video; self.assertEqual((v.ajustes()["juntas"], v.ajustes()["dias"]), (1, 30)); v.puede = True; self.m.pantalla = lambda u: time.sleep(.2)
        s = await self.ok(self.doc, "POST", "examenes", self.datos(grabar=True, permite=SI, empieza=time.time() + 9e4)); self.assertIn("Solo se grabará 1 persona de 2", s["avisos"][0]); self.p.a.hacer("DELETE FROM examenes")
        i = await self.empieza(grabar=True, permite=SI)
        for q, e in ((self.ana, self.ea), (self.luis, self.el)): await self.ok(q, "POST", f"examenes/escritorio/{e}/enterado", {})
        v.vuelta(); self.assertEqual([k[1] for k in v.activas], [self.ea]); self.assertEqual(self.puesto(i, self.el)["fase"], "dentro")
        p = {u["escritorio"]: u["video"] for u in next(x for x in (await self.ok(self.doc, "GET", "examenes")) if x["id"] == i)["puestos"]}; self.assertEqual(p[self.el]["va"], "cortada"); self.assertIn("es el límite", p[self.el]["por"]); self.assertNotEqual(p[self.ea]["va"], "cortada")
        await self.ok(self.admin, "POST", "examenes/grabaciones", {"juntas": 2})
        with mock.patch.object(motor, "memoria_libre", lambda: 500): v.vuelta(); self.assertNotIn((i, self.el), v.activas)
        v.vuelta(); self.assertIn((i, self.el), v.activas)

    async def test_fuera_de_las_copias_y_marcas(self):
        self.assertIn("videos", copias.FUERA); await self.aula(); i = await self.con_video(); await self.no(self.ana, "DELETE", f"escritorios/{self.ea}"); await self.ok(self.doc, "POST", f"examenes/{i}/terminar", {})
        t = [f["tipo"] for f in self.p.a.todos("SELECT tipo FROM examen_marcas WHERE escritorio=? ORDER BY cuando", self.ea)]; self.assertEqual(t[0], "entra"); self.assertIn("intento", t); self.assertIn("fin", t)
        for _ in range(600): self.x.video.marca({"examen": i, "escritorio": self.ea, "grabar": 1}, "intento", "x")
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM examen_marcas WHERE escritorio=?", self.ea)["n"], 500)


for n in [n for n in dir(test_examen.Examen) if n.startswith("test_")]:     # las de la clase madre ya tienen su sitio
    setattr(Permisos, n, None)
