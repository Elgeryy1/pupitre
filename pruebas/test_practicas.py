"""Prácticas: los guiones se ejecutan de verdad con sh en una carpeta temporal; el resto, con el motor simulado. Uso: python -m unittest pruebas.test_practicas"""
import asyncio, base64, csv, io, json, pathlib, subprocess, tempfile, threading, time, unittest
from unittest import mock
from vdi import comprobaciones as c
from vdi.almacen import Problema
from vdi.archivos import Mudo
from vdi.partes import practicas
from pruebas import test_clase, test_portal

CLAVE = "una clave larga"


def crit(tipo, puntos=1, texto="Algo", **x):
    fuera = {k: x.pop(k) for k in ("oculto", "pista", "tiempo", "id") if k in x}
    return {"texto": texto, "puntos": puntos, **fuera, "comprobacion": {"tipo": tipo, **x}}


class Local:
    """Un «escritorio» que es este mismo equipo, sin privilegios."""
    def __init__(self): self.p, self.n = {}, 0
    def ga(self, orden, espera=15, **a):
        if orden == "guest-exec":
            self.n += 1; self.p[self.n] = subprocess.Popen([a["path"], *a["arg"]], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            self.p[self.n].sale = b""
            def leer(p=self.p[self.n]): p.sale = p.stdout.read(); p.stdout.close()
            self.p[self.n].hilo = threading.Thread(target=leer); self.p[self.n].hilo.start()
            return {"pid": self.n}
        p = self.p[a["pid"]]
        if p.poll() is None: return {"exited": False}
        p.hilo.join(5)
        return {"exited": True, "exitcode": p.returncode, "out-data": base64.b64encode(p.sale).decode()}


class Guiones(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = pathlib.Path(t.name)

    def uno(self, tipo, **x):
        r = c.ejecutar(Local, c.revisar([crit(tipo, **x)]))[0]; self.ultimo = r
        return r["pasa"]

    def test_archivo(self):
        f = self.d / "con espacio; touch x"; f.write_text("Hola\n  $(id)   mundo\n")
        self.assertIs(self.uno("archivo", ruta=str(f)), True)
        self.assertIs(self.uno("archivo", ruta=str(f), contiene="hola"), False)
        self.assertIs(self.uno("archivo", ruta=str(f), contiene="$(id) mundo"), True); self.assertIn("$(id)", self.ultimo["salida"])
        self.assertIs(self.uno("archivo", ruta=str(self.d / "nada")), False)
        self.assertIs(self.uno("archivo", ruta=str(self.d), contiene="x"), False)
        self.assertIs(self.uno("archivo", ruta=str(self.d)), True)
        g = self.d / "grande"; g.write_bytes(b"a" * c.LEIDO * 2 + b"fin")
        self.assertIs(self.uno("archivo", ruta=str(g), contiene="fin"), None); self.assertIn("(recortado)", self.ultimo["salida"]); self.assertLess(len(self.ultimo["salida"]), c.ENSENADO + 40)
        self.assertEqual(list(pathlib.Path(".").glob("x")), [])

    def test_permisos(self):
        f = self.d / "f"; f.write_text(""); f.chmod(0o750); yo = f.owner()
        self.assertIs(self.uno("permisos", ruta=str(f), modo="0750", dueno=yo), True)
        self.assertIs(self.uno("permisos", ruta=str(f), modo="640"), False); self.assertIn("los permisos", self.ultimo["dice"])
        self.assertIs(self.uno("permisos", ruta=str(f), dueno="nadie"), False)
        self.assertIs(self.uno("permisos", ruta=str(self.d / "no"), modo="640"), False)

    def test_cuentas_y_paquetes(self):
        self.assertIs(self.uno("usuario", usuario="root", grupo="root"), True)
        self.assertIs(self.uno("usuario", usuario="root", grupo="ventas"), False)
        self.assertIs(self.uno("usuario", usuario="noexiste99"), False)
        self.assertIs(self.uno("grupo", grupo="root"), True); self.assertIs(self.uno("grupo", grupo="noexiste99"), False)
        self.assertIsNot(self.uno("paquete", paquete="noexiste99"), True)
        self.assertIsNot(self.uno("servicio", servicio="noexiste99"), True)

    def test_web_y_puerto(self):
        import http.server
        class M(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                t = ("Tienda " if self.headers["Host"] == "tienda.local" else "Otra ") + self.path
                self.send_response(404 if self.path == "/no" else 200); self.send_header("X-Pista", "solo en la cabecera"); self.end_headers(); self.wfile.write(t.encode())
            def log_message(self, *a): pass
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), M); self.addCleanup(s.server_close); self.addCleanup(s.shutdown); threading.Thread(target=s.serve_forever, daemon=True).start()
        n = s.server_address[1]
        self.assertIs(self.uno("puerto", puerto=n), True); self.assertIs(self.uno("web", puerto=n, contiene="Otra /"), True)
        self.assertIs(self.uno("web", puerto=n, sitio="tienda.local", contiene="Tienda"), True)
        self.assertIs(self.uno("web", puerto=n, contiene="solo en la cabecera"), False)
        self.assertIs(self.uno("web", puerto=n, camino="/no"), False); self.assertIn("404", self.ultimo["dice"])
        self.assertIs(self.uno("web", puerto=1), False); self.assertIs(self.uno("puerto", puerto=1), False)

    def test_orden(self):
        self.assertIs(self.uno("orden", orden="echo uno; echo dos >&2; exit 3", codigo=3, salida="uno dos"), True)         # también la salida de error
        self.assertIs(self.uno("orden", orden="false", codigo=0), False); self.assertIn("código 1", self.ultimo["dice"])
        self.assertIs(self.uno("orden", orden="echo a b", codigo=None, salida="a", compara="igual"), False)
        self.assertIs(self.uno("orden", orden="echo 'a   b'", codigo=0, salida="a b", compara="igual"), True)
        self.assertIs(self.uno("orden", orden="[[ a == a ]] && exit 124", codigo=124), True)                                # no se confunde con el tiempo
        t = time.monotonic(); self.assertIs(self.uno("orden", orden="yes", codigo=None, tiempo=1), None)                    # salida sin fin
        self.assertLess(time.monotonic() - t, 6); self.assertIn("(recortado)", self.ultimo["salida"]); self.assertIn("1 segundos", self.ultimo["dice"])

    def test_lo_que_se_pasa_de_tiempo_se_mata(self):
        marca = self.d / "vivo"
        self.assertIs(self.uno("orden", orden=f"trap '' TERM; (sleep 4; touch {marca}) & echo empieza; while :; do sleep 0.2; done", codigo=0, tiempo=1), None)
        self.assertIn("empieza", self.ultimo["salida"]); time.sleep(3.5); self.assertFalse(marca.exists())
        t = time.monotonic(); self.assertIs(self.uno("orden", orden=f"(sleep 4; touch {marca}) & echo ya", codigo=0, salida="ya", tiempo=9), True)     # lo que deja detrás tampoco sigue
        self.assertLess(time.monotonic() - t, 3); time.sleep(4); self.assertFalse(marca.exists())

    def test_un_fallo_no_para_a_los_demas(self):
        r = c.ejecutar(Local, c.revisar([crit("orden", orden="sleep 9", tiempo=1), crit("grupo", grupo="root"), crit("orden", orden="kill -9 $$"), crit("grupo", grupo="root")]))
        self.assertEqual([x["pasa"] for x in r], [None, True, False, True])

    def test_invitado_hostil(self):
        l = c.revisar([crit("grupo", grupo="root", tiempo=1)] * 4)
        for malo in (None, [], {}, {"exited": True, "out-data": "%%%"}, {"exited": True, "exitcode": 10**30}, {"exited": True, "exitcode": "x"}, {"exited": True, "exitcode": -1}, {"exited": True, "exitcode": 0, "out-data": 7}):
            r = c.ejecutar(lambda: mock.Mock(ga=lambda o, **a: {"pid": 1} if o == "guest-exec" else malo), l)
            self.assertNotIn(True, [x["pasa"] for x in r], malo)
        inv = mock.Mock(); inv.ga.side_effect = Mudo("no"); r = c.ejecutar(lambda: inv, l)
        self.assertEqual(([x["pasa"] for x in r], inv.ga.call_count), ([None] * 4, 2))                      # no se insiste
        sucio = c.ensenar(b"\x1b[31mrojo\x1b[0m \x07\x00 \xff\xfe \xe2\x80\xae<img src=x onerror=1>\n" + b"x\n" * 500)
        self.assertNotRegex(sucio, "[\x00-\x08\x0b-\x1f\u202e]"); self.assertTrue(sucio.startswith("rojo ") and sucio.endswith("(recortado)")); self.assertEqual(sucio.count("\n"), c.LINEAS)

    def test_criterios_que_no_valen(self):
        for x in (crit("archivo", ruta="relativa"), crit("archivo", ruta="/a\x07b"), crit("archivo"), crit("paquete", paquete="a; id"), crit("paquete", paquete="-W"), crit("servicio", servicio="--now"), crit("puerto", puerto=0), crit("puerto", puerto=True),
                  crit("puerto", puerto="80"), crit("web", puerto=80, camino="sin barra"), crit("web", puerto=80, sitio="a\r\nX: y"), crit("usuario", usuario="a b"), crit("permisos", ruta="/a"), crit("permisos", ruta="/a", modo="999"), crit("orden", orden=""),
                  crit("orden", orden="a\0b"), crit("orden", orden="a", como="otro"), crit("orden", orden="a", codigo=256), crit("nada"), crit("grupo", 0, grupo="a"), crit("grupo", float("nan"), grupo="a"), crit("grupo", 101, grupo="a"), crit("grupo", grupo="a", tiempo=61), crit("grupo", texto="", grupo="a"), None, {}, 7):
            with self.assertRaises(Problema, msg=x): c.revisar([x])
        for l in ("x", {}, [crit("grupo", grupo="a")] * 31, [crit("grupo", grupo="a", tiempo=60)] * 6):
            with self.assertRaises(Problema): c.revisar(l)
        l = c.revisar([crit("grupo", grupo="a", id="abcdefgh"), crit("grupo", grupo="a", id="abcdefgh", de_mas=1)])
        self.assertEqual(l[0]["id"], "abcdefgh"); self.assertNotEqual(l[1]["id"], "abcdefgh"); self.assertNotIn("de_mas", l[1])

    def test_nota(self):
        l = c.revisar([crit("grupo", 3, grupo="a"), crit("grupo", 1, grupo="b")])
        self.assertEqual(c.puntuar(l, [{"id": l[0]["id"], "pasa": True}, {"id": l[1]["id"], "pasa": None}]), {"puntos": 3, "maximo": 4, "propuesta": 7.5, "dudas": 1})
        self.assertEqual(c.puntuar(l, [])["propuesta"], 0)


class Practicas(test_clase.Clase):
    async def abrir(self):
        await super().abrir()
        self.q = self.p.por_nombre["practicas"]
        self.pasa, self.visto, self.rato, self.mudos = {}, [], 0, set()            # {uuid: {grupo que existe}}
        yo = self
        class Inv:
            def __init__(s, u): s.u, s.r = u, None
            def ga(s, orden, espera=15, **a):
                if s.u in yo.mudos: raise Mudo("El escritorio no responde.")
                if orden == "guest-exec":
                    time.sleep(yo.rato); g = a["arg"][-1]; yo.visto.append((s.u, g)); s.r = g in yo.pasa.get(s.u, ()); return {"pid": 1}
                return {"exited": True, "exitcode": 0 if s.r else 3, "out-data": base64.b64encode(b"<b>SALIDA</b>").decode()}
        self.q.invitado = Inv

    CRITERIOS = [crit("grupo", 6, "Grupo uno", grupo="uno", pista="Mira addgroup"), crit("grupo", 2, "Grupo dos", grupo="dos"), crit("grupo", 2, "SECRETO", grupo="ocultisimo", oculto=True)]

    async def montar(self, **op):
        """Docente con una práctica repartida a ana (la hace entera) y luis (solo el primero)."""
        await self.configurar(); self.doc, self.d = await self.docente("doc", "G"); self.ana, self.a_ = await self.alum("ana"); self.luis, self.l_ = await self.alum("luis")
        self.i = (await self.ok(self.doc, "POST", "practicas", dict(titulo="Grupos", enunciado="Crea\ndos grupos", plantilla="debian13xfce", criterios=self.CRITERIOS)))["id"]
        r = await self.ok(self.doc, "POST", f"practicas/{self.i}/repartir", {**dict(para=[dict(con="grupo", valor="general/G")], ram=1024, cpu=1, red="internet", encender=True, comprobar=True), **op})
        self.r = r["id"]; self.x = self.p.a.uno("SELECT * FROM practica_repartos WHERE id=?", self.r)
        for e in self.de(self.x["despliegue"]): await self.hasta(e["id"], "listo" if op.get("encender", True) else "apagado")
        self.ea, self.el = self.de(self.x["despliegue"], self.a_)[0], self.de(self.x["despliegue"], self.l_)[0]
        self.pasa.update({self.ea["uuid"]: {"uno", "dos", "ocultisimo"}, self.el["uuid"]: {"uno"}})

    async def calma(self):
        for _ in range(400):
            if not self.p.a.uno(f"SELECT 1 FROM practica_alumnos WHERE estado IN {practicas.SQL_EN_MARCHA}") and not self.q.propias: return
            self.q.despachar(); await self.p.s.conciliar(); await asyncio.sleep(0.01)
        self.fail(self.p.a.todos("SELECT * FROM practica_alumnos"))

    async def corrige(self, **x):
        r = await self.ok(self.doc, "POST", f"repartos/{self.r}/corregir", x); await self.calma(); return r

    async def tabla(self): return {x["usuario"]: x for x in (await self.ok(self.doc, "GET", f"repartos/{self.r}"))["personas"]}

    async def clave_api(self, cliente):
        return (await self.ok(cliente, "POST", "acceso/claves", dict(nombre="agente", dias=30, permiso="todo", clave=CLAVE)))["clave"]

    async def con_clave(self, k, metodo, ruta, cuerpo=None):
        s = await self.cliente(); r = await s.request(metodo, "/api/" + ruta, json=cuerpo if metodo == "POST" else None, headers={"Authorization": "Bearer " + k})
        return r.status, await r.json()

    async def test_corregir_aprobar_publicar(self):
        await self.montar(); r = await self.corrige(); self.assertEqual((r["hechos"], r["parados"]), (2, 0))
        t = await self.tabla(); self.assertEqual([(t[u]["estado"], t[u]["propuesta"], t[u]["dudas"], t[u]["aprobada"]) for u in ("ana", "luis")], [("hecha", 10, 0, None), ("hecha", 6, 0, None)])
        d = await self.ok(self.doc, "GET", f"repartos/{self.r}/personas/{self.l_}"); self.assertEqual([x["pasa"] for x in d["resultados"]], [True, False, False]); self.assertIn("<b>SALIDA</b>", d["resultados"][0]["salida"])
        # Nada se publica sin aprobar, ni el alumnado ve nada todavía
        self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/publicar", dict(personas=[self.a_, self.l_])))[0], 409)
        self.assertNotIn("publicado", (await self.ok(self.luis, "GET", "repartos/mios"))[0])
        await self.ok(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.l_, nota=6.5, comentario="Te falta\nel segundo", cuando=d["cuando"]))
        self.assertNotIn("6.5", json.dumps(await self.ok(self.luis, "GET", "repartos/mios")))
        self.assertEqual((await self.ok(self.doc, "POST", f"repartos/{self.r}/publicar", dict(personas=[self.a_, self.l_])))["hechos"], 1)       # solo la aprobada
        p = (await self.ok(self.luis, "GET", "repartos/mios"))[0]["publicado"]
        self.assertEqual((p["nota"], p["comentario"], [x["pasa"] for x in p["criterios"]], p["otros"]), (6.5, "Te falta\nel segundo", [True, False], {"puntos": 0, "maximo": 2}))
        self.assertNotIn("publicado", (await self.ok(self.ana, "GET", "repartos/mios"))[0])
        # Cambiarla después no se ve hasta volver a publicar; retirarla sí es inmediato
        await self.ok(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.l_, nota=3)); self.assertEqual((await self.ok(self.luis, "GET", "repartos/mios"))[0]["publicado"]["nota"], 6.5); self.assertTrue((await self.tabla())["luis"]["sin_publicar"])
        await self.ok(self.doc, "POST", f"repartos/{self.r}/retirar", dict(personas=[self.l_])); self.assertNotIn("publicado", (await self.ok(self.luis, "GET", "repartos/mios"))[0])
        # Si al volver a corregir sale otra cosa, hay que mirarla y aprobarla otra vez
        await self.corrige(); self.assertIsNotNone((await self.tabla())["luis"]["aprobada"])
        self.pasa[self.el["uuid"]] = {"uno", "dos"}; await self.corrige(personas=[self.l_]); t = await self.tabla(); self.assertEqual((t["luis"]["aprobada"], t["luis"]["propuesta"], t["luis"]["sin_publicar"]), (None, 8, False))
        self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.l_, nota=5, cuando=1)))[0], 409)
        for mal in (dict(persona=self.l_, nota=11), dict(persona=self.l_, nota=True), dict(persona=self.l_, nota="5"), dict(persona=self.l_)): self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/aprobar", mal))[0], 400)
        self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.d, nota=5)))[0], 404)

    async def test_el_alumnado_no_ve_lo_que_no_debe(self):
        await self.montar(); await self.corrige()
        for u in (self.ana, self.luis):
            s = json.dumps(await self.ok(u, "GET", "repartos/mios")) + json.dumps(await self.est(u))
            for x in ("SECRETO", "ocultisimo", "comprobacion", "Mira addgroup", "SALIDA", "propuesta"): self.assertNotIn(x, s)
            for m, r in (("GET", "practicas"), ("GET", "practicas/tipos"), ("GET", f"practicas/{self.i}"), ("GET", f"practicas/{self.i}/exportar"), ("GET", f"repartos/{self.r}"), ("GET", f"repartos/{self.r}/notas.csv"), ("GET", f"repartos/{self.r}/personas/{self.a_}"),
                         ("POST", f"repartos/{self.r}/corregir"), ("POST", f"repartos/{self.r}/aprobar"), ("POST", f"repartos/{self.r}/publicar"), ("POST", f"repartos/{self.r}/opciones"), ("POST", f"repartos/{self.r}/propuestas"), ("POST", "practicas"), ("DELETE", f"repartos/{self.r}")):
                self.assertIn((await self.ped(u, m, r))[0], (403, 404), (m, r))
        self.visto.clear(); await self.ok(self.luis, "POST", f"repartos/{self.r}/comprobar"); await self.calma()
        self.assertEqual(self.visto, [(self.el["uuid"], "uno"), (self.el["uuid"], "dos")])           # el oculto ni se ejecuta, y solo en lo suyo
        x = (await self.ok(self.luis, "GET", "repartos/mios"))[0]; self.assertEqual([(y["pasa"], y.get("pista")) for y in x["criterios"]], [(True, None), (False, None)]); self.assertNotIn("SALIDA", json.dumps(x))
        self.pasa[self.el["uuid"]] = set(); await self.ok(self.luis, "POST", f"repartos/{self.r}/comprobar"); await self.calma()
        self.assertEqual((await self.ok(self.luis, "GET", "repartos/mios"))[0]["criterios"][0]["pista"], "Mira addgroup")
        self.assertEqual((await self.tabla())["luis"]["propuesta"], 6)                                 # comprobarse no cambia lo corregido
        await self.ok(self.luis, "POST", f"repartos/{self.r}/comprobar"); await self.calma()
        s, d = await self.ped(self.luis, "POST", f"repartos/{self.r}/comprobar"); self.assertEqual(s, 429, d)
        await self.ok(self.ana, "POST", f"repartos/{self.r}/comprobar"); await self.calma()           # el límite es de cada cual
        await self.ok(self.doc, "POST", f"repartos/{self.r}/opciones", dict(ver_criterios=True, comprobar=False, por_minuto=3)); self.assertEqual((await self.ped(self.ana, "POST", f"repartos/{self.r}/comprobar"))[0], 403)
        await self.ok(self.doc, "POST", f"repartos/{self.r}/opciones", dict(ver_criterios=False, comprobar=True, por_minuto=3)); x = (await self.ok(self.ana, "GET", "repartos/mios"))[0]; self.assertEqual((x["criterios"], x["comprobar"]), ([], False))
        await self.ok(self.doc, "POST", f"despliegues/{self.x['despliegue']}/ver", dict(visible=False)); self.assertEqual(await self.ok(self.ana, "GET", "repartos/mios"), [])
        self.assertEqual((await self.ped(self.ana, "POST", f"repartos/{self.r}/comprobar"))[0], 404)
        otra, _ = await self.alum("eva", "H"); self.assertEqual((await self.ok(otra, "GET", "repartos/mios"), (await self.ped(otra, "POST", f"repartos/{self.r}/comprobar"))[0]), ([], 404))

    async def test_otro_docente(self):
        await self.montar(); otro, o = await self.docente("otro", "G")
        for m, r in (("GET", f"practicas/{self.i}"), ("POST", f"practicas/{self.i}"), ("DELETE", f"practicas/{self.i}"), ("GET", f"practicas/{self.i}/exportar"), ("POST", f"practicas/{self.i}/repartir"), ("GET", f"repartos/{self.r}"), ("POST", f"repartos/{self.r}/corregir"), ("GET", f"repartos/{self.r}/notas.csv"), ("POST", f"practicas/{self.i}/propuestas"), ("POST", f"repartos/{self.r}/propuestas")):
            self.assertEqual((await self.ped(otro, m, r, dict(titulo="x", criterios=self.CRITERIOS)))[0], 404, (m, r))
        self.assertEqual(await self.ok(otro, "GET", "practicas"), {"practicas": [], "repartos": []})
        n = (await self.ok(otro, "POST", "practicas", dict(titulo="Mía", plantilla="debian13xfce", criterios=self.CRITERIOS)))["id"]
        self.assertEqual((await self.ped(otro, "POST", f"practicas/{n}/repartir", dict(despliegue=self.x["despliegue"])))[0], 404)          # no manda en esos escritorios
        self.assertEqual((await self.ped(otro, "POST", f"practicas/{n}/probar", dict(escritorio=self.ea["id"])))[0], 404); self.assertEqual(self.visto, [])
        self.p.a.hacer("INSERT INTO codocentes(despliegue,persona) VALUES(?,?)", self.x["despliegue"], o); await self.ok(otro, "GET", f"repartos/{self.r}")      # quien da clase con él, sí

    async def test_apagados(self):
        await self.montar(encender=False); r = await self.corrige(); self.assertEqual((r["hechos"], r["parados"]), (0, 2)); t = await self.tabla()
        self.assertEqual((t["ana"]["estado"], t["ana"]["cuando"], t["ana"]["propuesta"]), ("apagado", None, None)); self.assertIn("parado", t["ana"]["aviso"]); self.assertEqual(self.visto, [])
        r = await self.corrige(encender=True); self.assertEqual(r["hechos"], 2)
        self.assertEqual({k: v["propuesta"] for k, v in (await self.tabla()).items()}, {"ana": 10, "luis": 6})
        for e in (self.ea, self.el): await self.hasta(e["id"], "apagado")                             # se quedan como estaban

    async def test_turnos_y_memoria(self):
        await self.montar(encender=False)
        with mock.patch.object(practicas, "A_LA_VEZ", 1):
            await self.ok(self.doc, "POST", f"repartos/{self.r}/corregir", dict(encender=True))
            self.assertEqual(sorted(x["estado"] for x in (await self.tabla()).values()), ["encender", "encendiendo"]); await self.calma()
        self.assertEqual({k: v["estado"] for k, v in (await self.tabla()).items()}, {"ana": "hecha", "luis": "hecha"})
        for e in (self.ea, self.el): await self.hasta(e["id"], "apagado")
        with mock.patch.object(self.p.s, "encender", side_effect=Problema("No queda memoria.")): await self.corrige(encender=True)
        t = await self.tabla(); self.assertEqual((t["ana"]["estado"], t["ana"]["aviso"], t["ana"]["propuesta"]), ("apagado", "No queda memoria.", 10))       # lo anterior se conserva

    async def test_no_responde_ni_bloquea(self):
        await self.montar(); await self.corrige(); self.mudos.add(self.el["uuid"]); await self.corrige(); t = await self.tabla()
        self.assertEqual((t["ana"]["estado"], t["luis"]["estado"], t["luis"]["propuesta"]), ("hecha", "error", 6)); self.assertIn("no responde", t["luis"]["aviso"])
        self.mudos.clear(); self.rato = 0.3; await self.ok(self.doc, "POST", f"repartos/{self.r}/corregir"); t = time.monotonic()
        for _ in range(5): await self.est(self.doc)
        self.assertLess(time.monotonic() - t, 0.25)                                                   # el portal sigue contestando
        self.assertEqual((await self.ok(self.doc, "POST", f"repartos/{self.r}/corregir"))["hechos"], 0); self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.a_, nota=5)))[0], 409)
        await self.calma()

    async def test_caida_a_medias(self):
        await self.montar(); self.p.a.hacer("INSERT INTO practica_alumnos(reparto,persona,nombre,usuario,grupo,escritorio,estado) VALUES(?,?,'Ana','ana','G',?,'corrigiendo')", self.r, self.a_, self.ea["id"])
        await self.q.abrir(); await self.calma(); self.assertEqual((await self.tabla())["ana"]["propuesta"], 10)
        self.p.a.hacer("UPDATE practica_alumnos SET estado='espera', escritorio='nada'"); await self.calma(); self.assertEqual((await self.tabla())["ana"]["estado"], "error")

    async def test_probar_en_dos_pasadas(self):
        await self.montar(); s, e = await self.ped(self.doc, "POST", "escritorios", dict(nombre="Mío", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True)); self.assertEqual(s, 201, e)
        e = await self.hasta(e["id"], "listo")
        async def pasada(cual, *hay):
            self.pasa[e["uuid"]] = set(hay); await self.ok(self.doc, "POST", f"practicas/{self.i}/probar", dict(escritorio=e["id"], pasada=cual))
            for _ in range(200):
                r = await self.ok(self.doc, "GET", f"practicas/{self.i}/prueba")
                if r["estado"] != "probando": return r
                await asyncio.sleep(0.01)
        r = await pasada("vacia", "dos"); l = (await self.ok(self.doc, "GET", f"practicas/{self.i}")); ids = [x["id"] for x in l["criterios"]]
        self.assertEqual((r["estado"], r["pasadas"]["vacia"]["criterios"]), ("hecha", dict(zip(ids, [False, True, False]))))
        r = await pasada("resuelta", "uno", "dos", "ocultisimo"); self.assertEqual((r["propuesta"], set(r["pasadas"])), (10, {"vacia", "resuelta"}))
        l["criterios"][1]["comprobacion"]["grupo"] = "tres"; await self.ok(self.doc, "POST", f"practicas/{self.i}", l)      # lo probado con otra comprobación no vale
        self.assertEqual(set((await self.ok(self.doc, "GET", f"practicas/{self.i}"))["pasadas"]["vacia"]["criterios"]), {ids[0], ids[2]})
        self.assertEqual((await self.ped(self.doc, "POST", f"practicas/{self.i}/probar", dict(escritorio=self.ea["id"])))[0], 404)
        self.assertEqual((await self.ped(self.doc, "POST", f"practicas/{self.i}", {**l, "cambiado": 5}))[0], 409)

    async def test_exportar_e_importar(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); await self.alum("ana")
        l = [*self.CRITERIOS, crit("orden", 1, "Libre", orden="echo hola\nid", salida="hola")]
        i = (await self.ok(doc, "POST", "practicas", dict(titulo="Con órdenes", enunciado="Haz", plantilla="debian13xfce", criterios=l)))["id"]
        r = await doc.get(f"/api/practicas/{i}/exportar"); d = json.loads(await r.text()); self.assertIn("attachment", r.headers["Content-Disposition"]); self.assertEqual((d["formato"], d["version"], len(d["criterios"])), ("pupitre-practica", 1, 4))
        otro, _ = await self.docente("otro", "G"); n = await self.ok(otro, "POST", "practicas/importar", d); x = await self.ok(otro, "GET", f"practicas/{n['id']}")
        quita = lambda l: [{k: v for k, v in y.items() if k != "id"} for y in l]
        self.assertEqual((quita(x["criterios"]), x["enunciado"], x["plantilla"], x["revisar"], n["aviso"]), (d["criterios"], "Haz", "debian13xfce", 1, ""))
        para = dict(para=[dict(con="grupo", valor="general/G")], ram=1024, cpu=1, red="internet")
        s, e = await self.ped(otro, "POST", f"practicas/{n['id']}/repartir", para); self.assertEqual(s, 409); self.assertIn("revisado", e["error"])
        copia = (await self.ok(otro, "POST", f"practicas/{n['id']}/duplicar"))["id"]; self.assertEqual((await self.ped(otro, "POST", f"practicas/{copia}/repartir", para))[0], 409)
        await self.ok(otro, "POST", f"practicas/{n['id']}/revisada"); await self.ok(otro, "POST", f"practicas/{n['id']}/repartir", para)
        n = await self.ok(otro, "POST", "practicas/importar", {**d, "plantilla": "La de otro centro", "criterios": l[:1]}); self.assertIn("La de otro centro", n["aviso"]); self.assertEqual((await self.ok(otro, "GET", f"practicas/{n['id']}"))["revisar"], 0)
        for malo in ({**d, "formato": "x"}, {**d, "version": 2}, {**d, "version": "1"}, {**d, "criterios": [{"texto": "x"}]}, {**d, "titulo": 7}, {**d, "enunciado": "x" * 30000}): self.assertEqual((await self.ped(otro, "POST", "practicas/importar", malo))[0], 400)

    async def test_agente_externo(self):
        await self.montar(); await self.corrige(); k = await self.clave_api(self.doc)
        self.assertEqual((await self.con_clave(k, "GET", "practicas/tipos"))[0], 200)
        s, d = await self.con_clave(k, "POST", f"practicas/{self.i}/propuestas", dict(de="Agente", motivo="Falta uno", criterios=[crit("orden", 1, "Propuesto", orden="id")])); self.assertEqual(s, 201, d)
        s, e = await self.con_clave(k, "POST", f"repartos/{self.r}/propuestas", dict(de="Agente", persona=self.l_, comentario="Repasa el segundo grupo", nota=6)); self.assertEqual(s, 201, e)
        x = await self.ok(self.doc, "GET", f"practicas/{self.i}"); self.assertEqual((len(x["criterios"]), len(x["propuestas"])), (3, 1))                           # no cambia nada por sí sola
        self.assertEqual((await self.ok(self.doc, "GET", f"repartos/{self.r}/personas/{self.l_}"))["propuestas"][0]["datos"]["nota"], 6); self.assertNotIn("Repasa", json.dumps(await self.ok(self.luis, "GET", "repartos/mios")))
        for r, c_ in ((f"propuestas/{d['id']}/aceptar", {}), (f"repartos/{self.r}/aprobar", dict(persona=self.l_, nota=9)), (f"repartos/{self.r}/publicar", dict(personas=[self.l_])), (f"practicas/{self.i}/revisada", {})):
            self.assertEqual((await self.con_clave(k, "POST", r, c_))[0], 403, r)                          # decidir es cosa de una persona
        await self.ok(self.doc, "POST", f"propuestas/{d['id']}/aceptar"); x = await self.ok(self.doc, "GET", f"practicas/{self.i}"); self.assertEqual((len(x["criterios"]), x["propuestas"]), (4, []))
        otro, _ = await self.docente("otro", "G"); self.assertEqual((await self.ped(otro, "POST", f"propuestas/{e['id']}/descartar"))[0], 404); await self.ok(self.doc, "POST", f"propuestas/{e['id']}/descartar")
        s, n = await self.con_clave(k, "POST", "practicas", dict(titulo="De un agente", plantilla="debian13xfce", criterios=[crit("orden", orden="id")])); self.assertEqual(s, 201, n); self.assertEqual((await self.ok(self.doc, "GET", f"practicas/{n['id']}"))["revisar"], 1)
        self.assertEqual((await self.con_clave(k, "POST", f"practicas/{n['id']}/repartir", dict(despliegue=self.x["despliegue"])))[0], 409)

    async def test_csv_y_actualizar(self):
        await self.montar(); await self.corrige(personas=[self.l_]); await self.ok(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.l_, nota=6.25, comentario="=1+1\nmal"))
        r = await self.doc.get(f"/api/repartos/{self.r}/notas.csv"); t = (await r.read()).decode("utf-8-sig"); f = list(csv.reader(io.StringIO(t), delimiter=";")); luis = next(x for x in f if x[1] == "luis")
        self.assertEqual((luis[4:9], luis[9][:1], luis[10:]), (["6", "10", "6", "6,25", "No"], "'", ["Sí", "No", "No"])); self.assertEqual(next(x for x in f if x[1] == "ana")[4], "")
        x = await self.ok(self.doc, "GET", f"practicas/{self.i}"); x["criterios"].pop(); await self.ok(self.doc, "POST", f"practicas/{self.i}", x)
        d = await self.ok(self.doc, "GET", f"repartos/{self.r}"); self.assertEqual((d["atrasada"], len(d["criterios"])), (True, 3))                                 # lo repartido no cambia solo
        await self.ok(self.doc, "POST", f"repartos/{self.r}/actualizar"); d = await self.ok(self.doc, "GET", f"repartos/{self.r}"); self.assertEqual((d["atrasada"], len(d["criterios"]), [y["aprobada"] for y in d["personas"]]), (False, 2, [None, None]))
        await self.ok(self.doc, "DELETE", f"practicas/{self.i}"); await self.ok(self.doc, "GET", f"repartos/{self.r}"); await self.ok(self.doc, "DELETE", f"repartos/{self.r}"); self.assertEqual(self.p.a.todos("SELECT * FROM practica_alumnos"), [])
        self.assertEqual(self.p.a.escritorio(self.ea["id"])["estado"], "listo")

    async def test_nota_publicada_sin_escritorio(self):
        await self.montar(); await self.corrige(); await self.ok(self.doc, "POST", f"repartos/{self.r}/aprobar", dict(persona=self.a_, nota=10)); await self.ok(self.doc, "POST", f"repartos/{self.r}/publicar", dict(personas=[self.a_]))
        await self.ok(self.doc, "DELETE", f"despliegues/{self.x['despliegue']}"); await asyncio.sleep(0.05); self.c.seguir_borrando()
        x = await self.ok(self.ana, "GET", "repartos/mios"); self.assertEqual((len(x), x[0]["publicado"]["nota"]), (1, 10)); self.assertEqual(len((await self.tabla())), 2)
        self.assertEqual((await self.ped(self.doc, "POST", f"repartos/{self.r}/corregir"))[0], 409)


for n in [n for n in dir(test_clase.Clase) if n.startswith("test_")]: setattr(Practicas, n, None)      # esas ya corren en su módulo

if __name__ == "__main__":
    unittest.main()
