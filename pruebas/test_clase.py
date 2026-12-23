"""Pruebas de la parte «clase» con motor, pantalla e invitado simulados. Uso: python -m unittest pruebas.test_clase"""
import asyncio, base64, io, json, os, pathlib, random, shutil, socket, stat, struct, tempfile, threading, time, unittest, zipfile
from vdi import archivos, aula, tareas
from vdi.almacen import Problema
from vdi.rfb import BOTONES_EXTRA, PORTAPAPELES, Filtro, Raro
from pruebas import test_portal

SALUDO = b"RFB 003.008\n\x01\x01"
tecla = lambda k, baja=1: struct.pack(">BBxxI", 4, baja, k)
qemu = lambda c, baja=1: struct.pack(">BBHII", 255, 0, baja, 97, c)
raton = lambda b, x=1, y=2: struct.pack(">BBHH", 5, b, x, y)
codif = lambda *l: struct.pack(f">BxH{len(l)}i", 2, len(l), *l)
texto = lambda t: struct.pack(">Bxxxi", 6, len(t)) + t
PIDE, MEDIDA = struct.pack(">BB4H", 3, 1, 0, 0, 9, 9), struct.pack(">BxHHBx", 251, 8, 8, 1) + bytes(16)


class PruebaFiltro(unittest.TestCase):
    def filtro(self, propia=True, manda=None):
        f = Filtro(propia)
        self.assertEqual(f.pasar(SALUDO), SALUDO)
        if manda is not None: f.mandar(manda)
        return f

    def test_quien_manda_pasa_entero(self):
        todo = codif(7, 0) + bytes(20) + PIDE + tecla(97) + qemu(30) + raton(1) + texto(b"hola") + MEDIDA + struct.pack(">BBHBBI", 255, 1, 2, 3, 2, 44100) + struct.pack(">BBH", 255, 1, 0) + b"\xfa\0\1\2"
        self.assertEqual(self.filtro().pasar(todo), todo)
        for semilla in range(30):                       # da igual cómo lo trocee la red
            f, r, sale, b = self.filtro(), random.Random(semilla), b"", todo
            while b: n = r.randint(1, 13); sale += f.pasar(b[:n]); b = b[n:]
            self.assertEqual(sale, todo)

    def test_quien_mira_no_toca(self):
        f = self.filtro(propia=False)
        self.assertEqual(f.pasar(tecla(97) + qemu(30) + raton(1) + texto(b"x") + MEDIDA + b"\xfa\0\1\2" + PIDE), PIDE)
        self.assertEqual(f.pasar(codif(7, PORTAPAPELES, 0)), codif(7, 0))       # tampoco recibe lo que copie el alumnado
        self.assertEqual(f.mandar(True), codif(7, PORTAPAPELES, 0))
        self.assertEqual(f.pasar(tecla(97)), tecla(97))

    def test_al_bloquear_suelta_lo_pulsado(self):
        f = self.filtro()
        f.pasar(qemu(29) + tecla(65507) + raton(1, 5, 6))
        self.assertEqual(f.mandar(False), qemu(29, 0) + tecla(65507, 0) + raton(0, 5, 6))
        self.assertEqual(f.pasar(qemu(29, 0) + raton(4) + MEDIDA + PIDE), MEDIDA + PIDE)
        self.assertEqual((f.mandar(False), f.mandar(True), f.pasar(raton(4))), (b"", b"", raton(4)))

    def test_no_se_puede_descuadrar(self):
        for malo in (b"RFB 003.003\n", b"RFB 003.008\n\x02", SALUDO + b"\x07", SALUDO + b"\xff\x09", SALUDO + b"\x96" + bytes(9), SALUDO + struct.pack(">Bxxxi", 6, 2**21), SALUDO + struct.pack(">Bxxxi", 6, -2**31)):
            with self.assertRaises(Raro, msg=malo): Filtro().pasar(malo)
        f = self.filtro(propia=False)                   # una tecla escondida dentro de otro mensaje no sale suelta
        self.assertEqual(f.pasar(texto(tecla(97) * 3) + PIDE), PIDE)
        self.assertEqual(self.filtro().pasar(codif(BOTONES_EXTRA, 0)), codif(0))    # cambiaría el tamaño del mensaje de ratón
        self.assertEqual(self.filtro().pasar(raton(0x80) + PIDE), raton(0x80) + PIDE)


class PruebaArchivos(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = pathlib.Path(t.name)

    def test_nombres(self):
        for a, b in {"../../etc/passwd": "etc/passwd", "/etc/x": "etc/x", "..\\..\\x.txt": "x.txt", "C:\\a": "C_/a", "a/./b//c": "a/b/c", "CON.txt": "_CON.txt", "nul": "_nul", "fin. .": "fin", "a\nb\u202e.txt": "a_b_.txt",
                     "..": None, "/": None, "...": None, "año ñ.txt": "año ñ.txt", ".oculto": ".oculto"}.items():
            self.assertEqual(archivos.limpio(a), b, a)
        largo = archivos.limpio("ñ" * 300 + ".pdf"); self.assertTrue(largo.endswith(".pdf") and len(largo.encode()) <= 120)
        u = set(); self.assertEqual([archivos.sin_repetir(x, u) for x in ("a/B.txt", "a/b.TXT", "a/b.txt", "sin", "SIN")], ["a/B.txt", "a/b (2).TXT", "a/b (3).txt", "sin", "SIN (2)"])
        self.assertEqual([tareas.celda(x) for x in ("=1+1", "-2", "Ana", "")], ["'=1+1", "'-2", "Ana", ""])

    def zip(self, cosas):
        with zipfile.ZipFile(self.d / "z", "w", zipfile.ZIP_DEFLATED) as z:
            for n, dato, *modo in cosas:
                i = zipfile.ZipInfo(n); i.compress_type = zipfile.ZIP_DEFLATED
                if modo: i.external_attr = modo[0] << 16
                z.writestr(i, dato)
        (self.d / "s").mkdir(exist_ok=True)
        return self.d / "z", self.d / "s"

    def test_zip_del_docente(self):
        r = archivos.descomprimir(*self.zip([("../../fuera.txt", b"1"), ("a/b.txt", b"22"), ("a/", b""), ("enlace", b"/etc/passwd", stat.S_IFLNK | 0o777), ("__MACOSX/x", b"")]), set(), 100, 10)
        self.assertEqual([(a, n) for a, _, n in r], [("fuera.txt", 1), ("a/b.txt", 2)])
        self.assertTrue(all(s.parent == self.d / "s" for _, s, _ in r)); self.assertEqual(sorted(x.name for x in self.d.iterdir()), ["s", "z"])
        for cosas, hueco, cuantos in (([("bomba", bytes(5 * 2**20))], 2**20, 10), ([(str(i), b"") for i in range(5)], 100, 4)):
            for x in (self.d / "s").iterdir(): x.unlink()
            with self.assertRaises(Problema): archivos.descomprimir(*self.zip(cosas), set(), hueco, cuantos)
            self.assertEqual(list((self.d / "s").iterdir()), [])
        (self.d / "z").write_bytes(b"PK\x03\x04basura")
        with self.assertRaises(Problema): archivos.descomprimir(self.d / "z", self.d / "s", set(), 100, 10)

    class Hostil(archivos.Invitado):
        """El agente lo controla el alumnado: contesta lo que quiere."""
        def __init__(self, lista, lee=None, sale=0): self.lista, self.lee, self.sale, self.pedido, self.vueltas = lista, lee, sale, [], 0
        def ga(self, orden, espera=15, **a):
            if orden == "guest-exec": return {"pid": 1}
            if orden == "guest-exec-status": return {"exited": True, "exitcode": self.sale, "out-data": base64.b64encode(self.lista).decode()}
            if orden == "guest-file-open": self.pedido.append(a["path"]); return 1
            if orden == "guest-file-read": self.vueltas += 1; return self.lee(a["count"])
            return {}

    def test_recoger_de_un_invitado_hostil(self):
        dato = lambda x, eof=True: {"count": len(x), "buf-b64": base64.b64encode(x).decode(), "eof": eof}
        i = self.Hostil(b"/h/E\0" + b"3 ../../../etc/cron.d/x\0" + b"3 a.txt\0" + b"3 A.TXT\0" + b"1 \xff\xfe\0" + b"no-es-numero x\0" + b"3 ..\0", lambda n: dato(b"abc"))
        r, fuera = i.recoger("T", "Entregar", self.d)
        self.assertEqual(([x[0] for x in r], fuera), (["etc/cron.d/x", "a.txt", "A (2).TXT"], 3))
        self.assertEqual(sorted(x.name for x in self.d.iterdir()), ["0", "1", "2"])
        infinito = self.Hostil(b"/h\0" + b"1 a\0", lambda n: dato(b"x" * n, False))
        with unittest.mock.patch.object(archivos, "MAX_ENTREGA", 10**6), self.assertRaises(Problema): infinito.recoger("T", "E", self.nueva())
        self.assertLess(infinito.vueltas, 12)
        for lista, lee in ((b"/h\0" + b"1 a\0" * 501, None), (b"/h\0" + b"%d a\0" % 2**40, None), (b"sin ruta\0", None), (b"/h\0" + b"1 a\0", lambda n: "basura"), (b"/h\0" + b"1 a\0", lambda n: {"buf-b64": "%%%"}),
                           (b"/h\0" + b"1 a\0", lambda n: dato(b"x" * (n + 1)))):
            with self.assertRaises(Problema): self.Hostil(lista, lee).recoger("T", "E", self.nueva())
        with self.assertRaises(Problema): self.Hostil(b"", sale=3).recoger("T", "E", self.nueva())

    def nueva(self):
        return pathlib.Path(tempfile.mkdtemp(dir=self.d))

    def test_zip_de_entregas_sin_volver_atras(self):
        (self.d / "0").write_bytes(b"hola" * 1000)
        lee, escribe = os.pipe(); caja = io.BytesIO()
        def vacia():
            with os.fdopen(lee, "rb") as f: caja.write(f.read())
        h = threading.Thread(target=vacia); h.start()
        with os.fdopen(escribe, "wb") as f: archivos.empaquetar(f, [("Ana/x.txt", self.d / "0", 1.7e9), ("R.csv", b"a;b", 0)])
        h.join()
        with zipfile.ZipFile(caja) as z: self.assertEqual((z.testzip(), z.namelist(), z.read("Ana/x.txt")), (None, ["Ana/x.txt", "R.csv"], b"hola" * 1000))


class Maquina(threading.Thread):
    """Servidor RFB mínimo: 4×2 píxeles, un cuadro por petición. Guarda todo lo que le llega tras el saludo."""
    def __init__(self):
        super().__init__(daemon=True); self.aqui, self.alli = socket.socketpair(); self.recibido = b""; self.start()
    def run(self):
        s = self.aqui
        try:
            s.sendall(b"RFB 003.008\n"); s.recv(12); s.sendall(b"\x01\x01"); s.recv(1); s.sendall(bytes(4)); s.recv(1)
            s.sendall(struct.pack(">HH16sI", 4, 2, bytes(16), 1) + b"q")
            while dato := s.recv(65536):
                self.recibido += dato
                if dato[0] in (0, 3): s.sendall(struct.pack(">BxH4Hi", 0, 1, 0, 0, 4, 2, 0) + bytes([10, 20, 200, 0]) * 8)
        except OSError: pass


class Invitado:
    """El escritorio de cada máquina es una carpeta de aquí."""
    casa, mudo = None, set()
    def __init__(self, uuid): self.d = self.casa / uuid; self.uuid = uuid
    def repartir(self, carpeta, l, dentro):
        if self.uuid in self.mudo: raise archivos.Mudo()
        (self.d / carpeta / dentro).mkdir(parents=True, exist_ok=True)
        for ruta, sitio, _ in l:
            (self.d / carpeta / ruta).parent.mkdir(parents=True, exist_ok=True); shutil.copy(sitio, self.d / carpeta / ruta)
    def recoger(self, carpeta, dentro, destino):
        if self.uuid in self.mudo: raise archivos.Mudo()
        res = []
        for f in sorted((self.d / carpeta / dentro).rglob("*")):
            if f.is_file(): shutil.copy(f, destino / str(len(res))); res.append((str(f.relative_to(self.d / carpeta / dentro)), destino / str(len(res)), f.stat().st_size))
        return res, 0


class Clase(test_portal.Caso):
    async def abrir(self):
        await super().abrir()
        self.c = self.p.por_nombre["clase"]
        Invitado.casa, Invitado.mudo = pathlib.Path(self.tmp.name) / "casas", set()
        self.c.invitado = Invitado
        self.maquinas = {}
        def pantalla(u):
            if u not in self.m.vivos: return None
            self.maquinas.setdefault(u, []).append(Maquina()); return self.maquinas[u][-1].alli.detach()
        self.m.pantalla = pantalla

    async def ped(self, c, metodo, ruta, cuerpo=None, origen=True):
        return await super().ped(c, metodo, ruta, cuerpo or {}, origen)

    async def docente(self, usuario="doc", *grupos):
        c, i = await self.entra(usuario, "docente")
        for g in grupos: self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", i, g)
        return c, i

    async def alum(self, usuario, grupo="G"):
        return await self.entra(usuario, "alumno", grupo)

    async def ok(self, c, m, r, d=None, cod=(200, 201, 202)):
        s, x = await self.ped(c, m, r, d or {}); self.assertIn(s, cod if isinstance(cod, tuple) else (cod,), (r, x)); return x

    async def est(self, c): return await self.ok(c, "GET", "estado")

    async def desplegar(self, c, encender=True, **x):
        pieza = dict(nombre="Práctica", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
        d = await self.ok(c, "POST", "despliegues", {**dict(nombre="Redes", para=[dict(con="grupo", valor="general/G")], piezas=[pieza], encender=encender), **x})
        for e in self.de(d["id"]): await self.hasta(e["id"], "listo" if encender else "apagado")
        return d["id"]

    def de(self, i, dueno=None): return self.p.a.todos("SELECT * FROM escritorios WHERE despliegue=? AND estado<>'papelera' AND (? IS NULL OR dueno=?) ORDER BY dueno, creado", i, dueno, dueno)

    async def quieto(self):
        for _ in range(300):
            if not self.c.copias: return
            await asyncio.sleep(0.01)
        self.fail("copias sin acabar")

    # Despliegues
    async def test_despliegue_completo(self):
        await self.configurar(); self.p.a.ajustar("papelera", dict(horas=0)); doc, d = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); _, otro = await self.alum("otro", "H")
        dos = [dict(nombre=n, plantilla="debian13xfce", ram=1024, cpu=1, red="internet") for n in ("Cliente", "Servidor")]
        i = await self.desplegar(doc, False, piezas=dos)
        self.assertEqual(sorted((e["dueno"], e["nombre"]) for e in self.de(i)), [(a, "Cliente"), (a, "Servidor"), (l, "Cliente"), (l, "Servidor")])
        x = (await self.est(doc))["despliegues"][0]
        self.assertEqual((x["mio"], [g["id"] for g in x["gente"]], len(x["piezas"])), (True, [a, l], 2))
        eva, v = await self.alum("eva")                                          # llega después: se crea solo lo que falta
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/faltan"))["hechos"], 2); self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/faltan"))["hechos"], 0)
        for e in self.de(i): await self.hasta(e["id"], "apagado")
        await self.ok(doc, "POST", f"despliegues/{i}/quitar", dict(persona=l)); await asyncio.sleep(0.05)
        self.assertEqual((len(self.de(i, l)), (await self.ok(doc, "POST", f"despliegues/{i}/faltan"))["hechos"]), (0, 0))
        await self.ok(doc, "POST", f"despliegues/{i}/anadir", dict(para=[dict(con="persona", valor=l)])); self.assertEqual(len(self.de(i, l)), 2)
        for e in self.de(i): await self.hasta(e["id"], "apagado")
        self.assertEqual((await self.ped(doc, "POST", f"despliegues/{i}/anadir", dict(para=[dict(con="persona", valor=otro)])))[0], 400)      # no es de sus grupos
        self.assertEqual((await self.ped(doc, "POST", f"despliegues/{i}/anadir", dict(para=[dict(con="grupo", valor="general/H")])))[0], 400)
        r = await self.ok(doc, "POST", f"despliegues/{i}/encender"); self.assertEqual((r["hechos"], len(r["fallos"])), (6, 0))
        for e in self.de(i): await self.hasta(e["id"], "listo")
        z = x["piezas"][0]
        self.assertEqual((await self.ped(doc, "POST", f"despliegues/{i}/pieza", dict(id=z["id"], nombre="C", ram=2048, cpu=2, red="aislada")))[0], 409)
        await self.ok(doc, "POST", f"despliegues/{i}/apagar")
        for e in self.de(i): await self.hasta(e["id"], "apagado")
        await self.ok(doc, "POST", f"despliegues/{i}/pieza", dict(id=z["id"], nombre="C", ram=2048, cpu=2, red="aislada"))
        self.assertEqual({(e["nombre"], e["ram"], e["red"]) for e in self.de(i)}, {("C", 2048, "aislada"), ("Servidor", 1024, "internet")})
        viejos = {e["volumen"] for e in self.de(i)}; await self.ok(doc, "POST", f"despliegues/{i}/restaurar")
        for e in self.de(i): await self.hasta(e["id"], "apagado")
        self.assertFalse(viejos & {e["volumen"] for e in self.de(i)})
        await self.ok(doc, "POST", f"despliegues/{i}/quitar-pieza", dict(pieza=z["id"])); await asyncio.sleep(0.05); self.assertEqual(len(self.de(i)), 3)
        self.assertEqual((await self.ped(doc, "POST", f"despliegues/{i}/quitar-pieza", dict(pieza=x["piezas"][1]["id"])))[0], 409)
        await self.ok(doc, "DELETE", f"despliegues/{i}"); await asyncio.sleep(0.05); self.c.seguir_borrando()
        self.assertEqual((self.de(i), self.p.a.uno("SELECT 1 FROM despliegues"), self.p.a.uno("SELECT 1 FROM despliegue_para"), self.m.discos), ([], None, None, {test_portal.web.BASE}))

    async def test_oculto_no_existe_para_el_alumnado(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); i = await self.desplegar(doc)
        e = self.de(i, a)[0]["id"]
        ws = await ana.ws_connect(f"/api/escritorios/{e}/pantalla", headers={"Origin": str(self.srv.make_url("")).rstrip("/")}); await ws.receive()
        await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=False, persona=a, parar=False))
        self.assertTrue(await self.cerrado(ws))
        self.assertEqual(((await self.est(ana))["escritorios"], len((await self.est(luis))["escritorios"])), ([], 1))
        for m, r in (("POST", f"escritorios/{e}/encender"), ("POST", f"escritorios/{e}/apagar"), ("GET", f"escritorios/{e}/miniatura"), ("GET", f"escritorios/{e}/pantalla"), ("GET", f"escritorios/{e}/aula"), ("GET", f"escritorios/{e}/emision/pantalla"), ("DELETE", f"escritorios/{e}")):
            self.assertEqual((await self.ped(ana, m, r, {}))[0], 404, r)
        self.assertEqual((await self.ped(ana, "POST", "ayuda", dict(escritorio=e)))[0], 404)
        self.assertEqual({x["id"]: x["oculto"] for x in (await self.est(doc))["escritorios"]}[e], True)
        r = await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=False, parar=True)); self.assertEqual(r["hechos"], 2)
        for x in self.de(i): await self.hasta(x["id"], "apagado")
        self.assertEqual((await self.est(luis))["escritorios"], [])
        await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=True, persona=l))       # solo a Luis
        self.assertEqual((len((await self.est(ana))["escritorios"]), len((await self.est(luis))["escritorios"])), (0, 1))
        await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=True)); self.assertEqual(len((await self.est(ana))["escritorios"]), 1)

    async def test_restaurar_solo_si_se_permite(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); i = await self.desplegar(doc, restaurable=False); e = self.de(i, a)[0]["id"]
        self.assertEqual(((await self.est(ana))["escritorios"][0]["sin_restaurar"], (await self.ped(ana, "POST", f"escritorios/{e}/restaurar"))[0], (await self.ped(ana, "DELETE", f"escritorios/{e}"))[0]), (True, 403, 403))
        await self.ok(doc, "POST", f"despliegues/{i}/editar", dict(nombre="Redes 2", restaurable=True)); await self.ok(ana, "POST", f"escritorios/{e}/restaurar"); await self.hasta(e, "listo")

    async def test_codocentes(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); co, c = await self.docente("co"); ajeno, _ = await self.docente("ajeno", "H"); ana, a = await self.alum("ana"); i = await self.desplegar(doc); e = self.de(i)[0]["id"]
        self.assertEqual(((await self.est(co))["escritorios"], (await self.ped(co, "POST", f"despliegues/{i}/apagar"))[0], (await self.ped(co, "POST", f"escritorios/{e}/apagar"))[0]), ([], 404, 404))
        self.assertEqual((await self.ped(doc, "POST", f"despliegues/{i}/codocentes", dict(personas=[a])))[0], 400)
        await self.ok(doc, "POST", f"despliegues/{i}/codocentes", dict(personas=[c]))
        x = await self.est(co); self.assertEqual((len(x["escritorios"]), x["despliegues"][0]["mio"]), (1, False))
        self.assertEqual([(await self.ped(co, *q))[0] for q in (("DELETE", f"despliegues/{i}"), ("POST", f"despliegues/{i}/codocentes", dict(personas=[])), ("POST", f"despliegues/{i}/dueno", dict(persona=c)))], [403] * 3)
        await self.ok(co, "POST", f"escritorios/{e}/apagar"); await self.hasta(e, "apagado")
        self.assertEqual((await self.ped(ajeno, "POST", f"despliegues/{i}/ver", {}))[0], 404)
        for q in (("POST", "despliegues"), ("POST", f"despliegues/{i}/apagar"), ("GET", "docentes"), ("POST", "aula/bloquear"), ("POST", "tareas"), ("POST", "mensajes"), ("GET", "asistencia")): self.assertEqual((await self.ped(ana, *q, *([{}] if q[0] == "POST" else [])))[0], 403, q)
        await self.ok(doc, "POST", f"despliegues/{i}/dueno", dict(persona=c)); self.assertTrue((await self.est(co))["despliegues"][0]["mio"])
        self.assertEqual((await self.est(doc))["despliegues"], [])
        self.assertEqual((await self.ped(co, "POST", f"despliegues/{i}/enlaces", dict(dias=0)))[0], 400)
        f, = (await self.ok(co, "POST", f"despliegues/{i}/enlaces", dict(dias=7)))["filas"]
        self.assertEqual((f["nombre"], f["usuario"], f["escritorio"], f["enlace"][:8]), ("ana", "ana", "Práctica", "/enlace#"))
        self.p.a.ajustar("visores", {"enlaces": False})
        self.assertEqual(((await self.est(co))["enlaces"], (await self.ped(co, "POST", f"despliegues/{i}/enlaces", {}))[0]), (False, 501))

    async def test_clase_deja_un_despliegue(self):
        await self.configurar(); doc, d = await self.docente("doc")
        pide = dict(grupo="1A", nombres=["Ana Gil", "Luis Mar"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        await self.ok(doc, "POST", "clase", pide); await self.ok(doc, "POST", "clase", {**pide, "nombres": ["Eva Paz"]})
        l = (await self.est(doc))["despliegues"]
        self.assertEqual(([x["nombre"] for x in l], len(l[0]["gente"]), len(self.de(l[0]["id"])), self.c.faltan(l[0]["id"])), (["1A"], 3, 3, []))
        ana, a = await self.alum("ana"); e = await self.crear(a, encender=False)        # nadie se cuela en un despliegue desde la petición
        self.assertIsNone(self.p.a.escritorio(e)["despliegue"])
        i = (await self.ok(self.admin, "POST", "escritorios", dict(nombre="E", dueno=a, plantilla="debian13xfce", ram=1024, cpu=1, red="internet", despliegue=l[0]["id"], pieza=l[0]["piezas"][0]["id"])))["id"]
        self.assertIsNone(self.p.a.escritorio(i)["despliegue"])

    async def test_borrado_a_medias(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); await self.alum("ana"); await self.alum("luis"); i = await self.desplegar(doc); e = self.de(i)[0]["id"]
        self.p.a.hacer("UPDATE despliegues SET borrando=1"); await self.cerrar(); await self.abrir()        # cayó justo tras la orden
        for _ in range(100):
            self.c.seguir_borrando(); await asyncio.sleep(0.01)
            if not self.p.a.uno("SELECT 1 FROM despliegues"): break
        self.assertEqual((self.p.a.uno("SELECT 1 FROM despliegues"), self.p.a.escritorio(e)["estado"], self.p.a.escritorio(e)["despliegue"]), (None, "papelera", None))

    # Aula
    ORIGEN = property(lambda s: {"Origin": str(s.srv.make_url("")).rstrip("/")})

    async def cerrado(self, ws):
        async with asyncio.timeout(3):
            while not ws.closed: await ws.receive()
        return True

    async def pantalla(self, c, e):
        """Abre la pantalla como noVNC y devuelve (ws, máquina)."""
        ws = await c.ws_connect(f"/api/escritorios/{e['id']}/pantalla", headers=self.ORIGEN)
        await ws.send_bytes(SALUDO); await self.calma()
        return ws, self.maquinas[e["uuid"]][-1]

    async def calma(self): await asyncio.sleep(0.12)

    async def canal(self, c, i): return await c.ws_connect(f"/api/escritorios/{i}/aula", headers=self.ORIGEN)

    async def ultimo(self, ws, prueba):
        async with asyncio.timeout(4):
            while not prueba(x := json.loads((await ws.receive()).data)): pass
        return x

    async def test_mirar_controlar_y_parar_la_clase(self):
        await self.configurar(); doc, d = await self.docente("doc", "G"); ana, a = await self.alum("ana"); await self.alum("luis"); i = await self.desplegar(doc); e = self.de(i, a)[0]
        self.assertEqual((await ana.get(f"/api/escritorios/{e['id']}/aula")).status, 403)
        cn = await self.canal(ana, e["id"]); x = await self.ultimo(cn, lambda x: True); self.assertEqual((x["vigilada"], x["dentro"], x["bloqueo"]), (True, [], None))
        wa, ma = await self.pantalla(ana, e); await wa.send_bytes(qemu(30)); await self.calma(); self.assertIn(qemu(30), ma.recibido)
        wd, md = await self.pantalla(doc, e); await self.ultimo(cn, lambda x: x["dentro"] == [{"nombre": "doc", "modo": "mirar"}])
        await wd.send_bytes(qemu(31) + PIDE); await self.calma(); self.assertEqual(md.recibido, PIDE)
        await self.ok(doc, "POST", "aula/modo", dict(escritorio=e["id"], modo="controlar")); await self.ultimo(cn, lambda x: x["dentro"][0]["modo"] == "controlar")
        await wd.send_bytes(qemu(32)); await self.calma(); self.assertIn(qemu(32), md.recibido)
        amb = dict(tipo="grupo", valor="general/G"); await self.ok(doc, "POST", "aula/bloquear", dict(ambito=amb)); await self.ultimo(cn, lambda x: x["bloqueo"] == {"de": "doc"})
        await self.calma(); self.assertIn(qemu(30, 0), ma.recibido)         # la tecla que tenía pulsada se suelta
        antes = ma.recibido; await wa.send_bytes(qemu(33) + raton(1) + PIDE); await self.calma(); self.assertEqual(ma.recibido, antes + PIDE)
        wb, mb = await self.pantalla(ana, e); await wb.send_bytes(qemu(34)); await self.calma(); self.assertEqual(mb.recibido, b"")      # reconectar no lo salta
        await wd.send_bytes(qemu(35)); await self.calma(); self.assertIn(qemu(35), md.recibido)
        b = (await self.est(doc))["bloqueos"][0]; ajeno, _ = await self.docente("ajeno", "H")
        self.assertEqual(((await self.ped(ajeno, "POST", "aula/bloquear", dict(ambito=amb)))[0], (await self.ped(ajeno, "POST", "aula/soltar", dict(id=b["id"])))[0], (await self.est(ajeno))["bloqueos"]), (400, 400, []))
        await self.ok(doc, "POST", "aula/soltar", dict(id=b["id"])); await self.ultimo(cn, lambda x: x["bloqueo"] is None)
        await wa.send_bytes(qemu(36)); await self.calma(); self.assertIn(qemu(36), ma.recibido)
        await self.ok(doc, "POST", "aula/bloquear", dict(ambito=dict(tipo="despliegue", valor=i))); await self.calma()
        self.c.vistos[d] = time.monotonic() - aula.AUSENTE - 1; self.c.tarea_aula(); await self.ultimo(cn, lambda x: x["bloqueo"] is None)      # el docente se ha ido
        q = [x["que"] for x in self.p.a.todos("SELECT que FROM registro")]
        for que in ("Abre la pantalla de ana", "Toma el control de la pantalla de ana", "Para la clase «G»: teclado y ratón bloqueados", "Suelta la clase «Redes»: doc ya no está"): self.assertIn(que, q)
        await wd.send_bytes(b"\x07"); self.assertTrue(await self.cerrado(wd))
        for w in (wa, wb, cn): await w.close()

    async def test_mostrar_a_la_clase(self):
        await self.configurar(); doc, d = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); otro, _ = await self.alum("otro", "H"); i = await self.desplegar(doc)
        ea, el = self.de(i, a)[0], self.de(i, l)[0]; ruta = f"/api/escritorios/{ea['id']}/emision/pantalla"; amb = dict(tipo="grupo", valor="general/G")
        self.assertEqual((await luis.get(ruta, headers=self.ORIGEN)).status, 404)
        ca, cl = await self.canal(ana, ea["id"]), await self.canal(luis, el["id"])
        await self.ok(doc, "POST", "aula/mostrar", dict(ambito=amb, escritorio=ea["id"]))
        x = await self.ultimo(cl, lambda x: x["muestra"]); self.assertEqual(x["muestra"], dict(escritorio=ea["id"], de="doc", titular="ana", ajena=True))
        x = await self.ultimo(ca, lambda x: x["mostrada"]); self.assertEqual((x["mostrada"], x["muestra"]), ("G", None))
        self.assertEqual((await otro.get(ruta, headers=self.ORIGEN)).status, 404)
        w1, w2 = await luis.ws_connect(ruta, headers=self.ORIGEN), await luis.ws_connect(ruta, headers=self.ORIGEN)
        for w in (w1, w2):
            async with asyncio.timeout(3): m = await w.receive()
            self.assertEqual((struct.unpack(">6H", m.data[:12]), m.data[12:15]), ((4, 2, 0, 0, 4, 2), b"\xff\xd8\xff"))
            await w.send_str("tecla")
        self.assertEqual(len(self.maquinas[ea["uuid"]]), 1)       # una sola conexión para todos
        self.assertTrue(all(b[0] in (0, 2, 3) for b in [self.maquinas[ea["uuid"]][0].recibido]))
        m = (await self.est(doc))["muestras"][0]; await self.ok(doc, "POST", "aula/no-mostrar", dict(id=m["id"])); await self.ultimo(cl, lambda x: not x["muestra"])
        with unittest.mock.patch("time.monotonic", lambda real=time.monotonic: real() + 5): self.assertTrue(await self.cerrado(w1) and await self.cerrado(w2))
        await self.ok(doc, "POST", "aula/mostrar", dict(ambito=amb, escritorio=ea["id"])); self.m.vivos.discard(ea["uuid"]); await self.hasta(ea["id"], "apagado"); self.assertEqual(self.c.muestras, [])
        for w in (ca, cl): await w.close()

    async def test_ayuda_y_mensajes(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); i = await self.desplegar(doc); ea, el = self.de(i, a)[0]["id"], self.de(i, l)[0]["id"]
        self.assertEqual((await self.ped(luis, "POST", "ayuda", dict(escritorio=ea)))[0], 404)
        for c, e in ((luis, el), (ana, ea), (luis, el)): await self.ok(c, "POST", "ayuda", dict(escritorio=e, pedir=True))
        cola = (await self.est(doc))["ayudas"]; self.assertEqual([x["nombre"] for x in cola], ["luis", "ana"])
        w = await self.canal(ana, ea); self.assertEqual((await self.ultimo(w, lambda x: True))["ayuda"]["puesto"], 2)
        ajeno, _ = await self.docente("ajeno", "H"); self.assertEqual(((await self.est(ajeno))["ayudas"], (await self.ped(ajeno, "POST", f"ayuda/{cola[0]['id']}/atendida"))[0]), ([], 404))
        await self.ok(doc, "POST", f"ayuda/{cola[0]['id']}/atendida"); self.assertEqual((await self.ultimo(w, lambda x: x["ayuda"]["puesto"] == 1))["ayuda"]["puesto"], 1)
        await self.ok(ana, "POST", "ayuda", dict(escritorio=ea, pedir=False)); self.assertEqual((await self.est(doc))["ayudas"], [])
        await self.ok(doc, "POST", "mensajes", dict(ambito=dict(tipo="grupo", valor="general/G"), texto="Guardad <b>ya</b>")); await self.ok(doc, "POST", "mensajes", dict(escritorio=ea, texto="Muy bien"))
        x = await self.ultimo(w, lambda x: len(x["mensajes"]) == 2); self.assertEqual([m["texto"] for m in x["mensajes"]], ["Muy bien", "Guardad <b>ya</b>"])
        await self.ok(luis, "POST", "mensajes/leidos", dict(ids=[m["id"] for m in x["mensajes"]])); self.assertEqual(len((await self.est(ana))["mensajes"]), 2)       # no se leen los de otra persona
        await self.ok(ana, "POST", "mensajes/leidos", dict(ids=[m["id"] for m in x["mensajes"]])); self.assertEqual((await self.est(ana))["mensajes"], [])
        for malo in (dict(texto="x"), dict(escritorio=ea, texto=""), dict(escritorio=ea, texto="x" * 301), dict(ambito=dict(tipo="grupo", valor="general/H"), texto="x")): self.assertEqual((await self.ped(doc, "POST", "mensajes", malo))[0], 400, malo)
        await w.close()

    async def test_asistencia(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); await self.alum("luis"); i = await self.desplegar(doc); e = self.de(i, a)[0]
        w, _ = await self.pantalla(ana, e); wd, _ = await self.pantalla(doc, e); await w.close(); await wd.close(); await self.calma()
        self.assertEqual([x["persona"] for x in self.p.a.todos("SELECT persona FROM conexiones")], [a])
        self.p.a.hacer("DELETE FROM conexiones")
        for x in ((1000, 1600), (1500, 1900), (3000, 3300), (9000, 9100)): self.p.a.hacer("INSERT INTO conexiones(persona,escritorio,inicio,fin) VALUES(?,?,?,?)", a, e["id"], *x)
        r = await self.ok(doc, "GET", "asistencia?desde=1200&hasta=3100&tipo=grupo&valor=general/G")
        self.assertEqual([(x["nombre"], x["entrada"], x["salida"], x["segundos"]) for x in r["filas"]], [("ana", 1200, 3100, 800), ("luis", None, None, 0)])
        for mal in ("desde=5&hasta=1&tipo=grupo&valor=general/G", "desde=nan&hasta=1", "desde=1&hasta=2&tipo=grupo&valor=general/H"): self.assertEqual((await self.ped(doc, "GET", "asistencia?" + mal))[0], 400, mal)

    # Tareas
    async def sube(self, c, i, nombre, dato, mas=""):
        r = await c.put(f"/api/tareas/{i}/archivos?nombre={nombre}{mas}", data=dato, headers=self.ORIGEN); return r.status

    async def test_reparto_y_entrega(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); i = await self.desplegar(doc); ea, el = self.de(i, a)[0], self.de(i, l)[0]
        await self.ok(luis, "POST", f"escritorios/{el['id']}/apagar"); await self.hasta(el["id"], "apagado")
        pide = dict(titulo="Práctica 1/2", detalle="Lee el guion", recoge=True, escritorios=[ea["id"], el["id"]], despliegue=i); t = (await self.ok(doc, "POST", "tareas", pide))["id"]
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f: f.writestr("datos/a.csv", "1;2"); f.writestr("../../b.txt", "b")
        self.assertEqual([await self.sube(doc, t, "guion.pdf", b"pdf"), await self.sube(doc, t, "../../../x", b"x"), await self.sube(doc, t, "todo.zip", z.getvalue(), "&abrir=1"), await self.sube(ana, t, "x", b"")], [201, 201, 201, 403])
        self.assertEqual((await doc.put(f"/api/tareas/{t}/archivos?nombre=x", data=b"")).status, 403)       # sin origen
        self.assertEqual((await self.est(ana))["tareas"], [])
        await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto(); self.assertEqual(await self.sube(doc, t, "tarde", b""), 409)
        casa = Invitado.casa / ea["uuid"] / "Práctica 1-2"; self.assertEqual(sorted(str(x.relative_to(casa)) for x in casa.rglob("*") if x.is_file()), ["b.txt", "datos/a.csv", "guion.pdf", "x"])
        ver = lambda x: {p["nombre"]: (p["reparto"], p["entrega"]) for p in x["personas"]}
        self.assertEqual(ver(await self.ok(doc, "GET", f"tareas/{t}")), {"ana": ("hecho", ""), "luis": ("pendiente", "")})
        await self.ok(luis, "POST", f"escritorios/{el['id']}/encender"); await self.hasta(el["id"], "listo"); await self.quieto(); self.assertTrue((Invitado.casa / el["uuid"] / "Práctica 1-2/guion.pdf").exists())
        self.assertEqual((await doc.get(f"/api/tareas/{t}/entregas.zip")).status, 409)
        (casa / "Entregar/sub").mkdir(); (casa / "Entregar/sub/hecho.txt").write_text("mío"); await self.ok(ana, "POST", f"tareas/{t}/entregar", dict(escritorio=ea["id"])); await self.quieto()
        self.assertEqual((await self.ped(luis, "POST", f"tareas/{t}/entregar", dict(escritorio=ea["id"])))[0], 404)
        self.assertEqual((await self.ok(doc, "POST", f"tareas/{t}/recoger"))["hechos"], 1); await self.quieto()
        self.assertEqual(ver(await self.ok(doc, "GET", f"tareas/{t}")), {"ana": ("hecho", "hecho"), "luis": ("hecho", "vacia")})
        r = await doc.get(f"/api/tareas/{t}/entregas.zip"); self.assertEqual((r.status, r.content_type), (200, "application/zip"))
        with zipfile.ZipFile(io.BytesIO(await r.read())) as f:
            raiz = "Práctica 1-2 " + time.strftime("%Y-%m-%d"); self.assertEqual((f.testzip(), f.namelist()), (None, [f"{raiz}/Resumen.csv", f"{raiz}/ana (ana)/sub/hecho.txt"])); self.assertIn("ana;ana;G;Sí", f.read(f"{raiz}/Resumen.csv").decode())
        (casa / "Entregar/sub/hecho.txt").unlink(); await self.ok(ana, "POST", f"tareas/{t}/entregar", dict(escritorio=ea["id"])); await self.quieto()       # vaciarla no borra lo entregado
        x = [p for p in (await self.ok(doc, "GET", f"tareas/{t}"))["personas"] if p["nombre"] == "ana"][0]; self.assertEqual((x["entrega"], x["n"]), ("hecho", 1)); self.assertIn("anterior", x["entrega_aviso"])
        shutil.rmtree(casa); await self.ok(doc, "POST", f"escritorios/{ea['id']}/restaurar"); await self.hasta(ea["id"], "listo"); await self.quieto(); self.assertTrue((casa / "guion.pdf").exists())       # vuelve tras restaurar
        self.assertEqual([(await self.ped(c, *q))[0] for c, q in ((ana, ("GET", f"tareas/{t}")), ((await self.docente("ajeno", "H"))[0], ("GET", f"tareas/{t}")))], [403, 404])
        await self.ok(doc, "DELETE", f"tareas/{t}"); self.assertEqual((list((self.dir / "tareas").iterdir()), self.p.a.todos("SELECT * FROM entregas")), ([], []))

    async def test_plazo(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); i = await self.desplegar(doc); ea, el = self.de(i, a)[0], self.de(i, l)[0]
        for mal in (time.time() - 5, "mañana", True, float("1e300")): self.assertEqual((await self.ped(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[ea["id"]], limite=mal)))[0], 400, mal)
        t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[ea["id"], el["id"]], limite=time.time() + 60)))["id"]; await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto()
        for e in (ea, el): (Invitado.casa / e["uuid"] / "T/Entregar/x.txt").write_text(e["id"])
        await self.ok(ana, "POST", f"tareas/{t}/entregar", dict(escritorio=ea["id"])); await self.quieto()
        self.p.a.hacer("UPDATE tareas SET limite=?", time.time() - 1); self.p.a.hacer("UPDATE tarea_para SET entrega_cuando=entrega_cuando-60"); await self.c.tarea_tareas(); await self.quieto()
        self.assertEqual({p["nombre"]: (p["entrega"], p["entrega_por"]) for p in (await self.ok(doc, "GET", f"tareas/{t}"))["personas"]}, {"ana": ("hecho", "alumno"), "luis": ("hecho", "limite")})
        self.assertEqual((await self.ped(ana, "POST", f"tareas/{t}/entregar", dict(escritorio=ea["id"])))[0], 409)
        self.assertEqual((await self.ped(luis, "POST", f"tareas/{t}/entregar", dict(escritorio=el["id"])))[0], 409)       # ni sustituye lo que se recogió a la hora
        self.assertIn("Se ha recogido", (await self.est(luis))["mensajes"][0]["texto"])

    async def test_el_resumen_dice_lo_mismo_que_la_web(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); gente = {n: await self.alum(n) for n in ("ana", "luis", "eva", "leo", "pau")}; i = await self.desplegar(doc)
        e = {n: self.de(i, x[1])[0] for n, x in gente.items()}
        t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[x["id"] for x in e.values()], limite=time.time() + 60)))["id"]; await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto()
        for x in e.values(): (Invitado.casa / x["uuid"] / "T/Entregar/x.txt").write_text("hola")
        await self.ok(gente["ana"][0], "POST", f"tareas/{t}/entregar", dict(escritorio=e["ana"]["id"])); await self.quieto()
        # leo pulsa a tiempo pero apaga antes de que se copie, y no vuelve a encender hasta el día siguiente
        Invitado.mudo.add(e["leo"]["uuid"]); await self.ok(gente["leo"][0], "POST", f"tareas/{t}/entregar", dict(escritorio=e["leo"]["id"])); await self.quieto()
        for n in ("eva", "leo"): await self.ok(gente[n][0], "POST", f"escritorios/{e[n]['id']}/apagar"); await self.hasta(e[n]["id"], "apagado")
        fin = time.time() - 1; self.p.a.hacer("UPDATE tareas SET limite=?", fin); self.p.a.hacer("UPDATE tarea_para SET entrega_cuando=?, entrega_pedida=?, entrega_encendido=? WHERE entrega='hecho'", fin + 40, fin - 20, fin - 100)       # la copia de ana esperó en la cola
        self.p.a.hacer("UPDATE tarea_para SET pedida=? WHERE pide='alumno'", fin - 20); self.p.a.hacer("UPDATE escritorios SET encendido=? WHERE estado='listo'", fin - 100)
        await self.c.tarea_tareas(); await self.quieto(); Invitado.mudo.clear(); self.c.espera.clear()
        for n in ("eva", "leo"):        # encienden después del plazo y cambian la entrega
            (Invitado.casa / e[n]["uuid"] / "T/Entregar/x.txt").write_text("cambiado después"); await self.ok(gente[n][0], "POST", f"escritorios/{e[n]['id']}/encender"); await self.hasta(e[n]["id"], "listo"); await self.quieto()
        await self.c.tarea_tareas(); await self.quieto()
        self.p.a.hacer("UPDATE tarea_para SET lote=NULL, entrega='' WHERE persona=?", gente["pau"][1])
        await self.ok(gente["pau"][0], "POST", f"tareas/{t}/entregar", dict(escritorio=e["pau"]["id"])); await self.quieto()
        sale = {p["nombre"]: p["como"] for p in (await self.ok(doc, "GET", f"tareas/{t}"))["personas"]}
        self.assertEqual(sale, {"ana": "a_tiempo", "luis": "al_acabar", "eva": "tras_plazo", "leo": "tarde", "pau": "tarde"})
        r = await doc.get(f"/api/tareas/{t}/entregas.zip")
        with zipfile.ZipFile(io.BytesIO(await r.read())) as f: filas = [x.split(";") for x in f.read(f.namelist()[0]).decode("utf-8-sig").splitlines()[1:]]
        self.assertEqual({x[0]: x[3] for x in filas}, {n: tareas.COMO[c] for n, c in sale.items()})

    async def test_recoger_despues_no_pisa_lo_que_ya_hay(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); luis, l = await self.alum("luis"); eva, v = await self.alum("eva"); i = await self.desplegar(doc)
        e = {n: self.de(i, x)[0] for n, x in (("ana", a), ("luis", l), ("eva", v))}; pon = lambda n, x: (Invitado.casa / e[n]["uuid"] / "T/Entregar/x.txt").write_text(x)
        t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[x["id"] for x in e.values()], limite=time.time() + 60)))["id"]; await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto()
        for n in ("ana", "luis"): pon(n, "a su hora")
        await self.ok(ana, "POST", f"tareas/{t}/entregar", dict(escritorio=e["ana"]["id"])); await self.quieto()
        self.p.a.hacer("UPDATE tareas SET limite=?", time.time() - 1); await self.c.tarea_tareas(); await self.quieto()      # eva tiene la carpeta vacía
        for n in e: pon(n, "después")
        self.assertEqual((await self.ok(doc, "POST", f"tareas/{t}/recoger"))["hechos"], 1); await self.quieto()
        def hay():
            return {f["escritorio"]: (self.dir / "tareas" / t / "entregas" / f["lote"] / f["archivo"]).read_text() for f in self.p.a.todos("SELECT x.escritorio, x.lote, y.archivo FROM tarea_para x JOIN entregas y ON y.escritorio=x.escritorio AND y.tarea=x.tarea")}
        self.assertEqual(hay(), {e["ana"]["id"]: "a su hora", e["luis"]["id"]: "a su hora", e["eva"]["id"]: "después"})
        for n in ("ana", "luis"): self.assertEqual((await self.ped(doc, "POST", f"tareas/{t}/recoger", dict(escritorio=e[n]["id"])))[0], 409)
        await self.quieto(); self.assertEqual(hay()[e["ana"]["id"]], "a su hora")
        await self.ok(doc, "POST", f"tareas/{t}/recoger", dict(escritorio=e["ana"]["id"], sustituir=True)); await self.quieto(); self.assertEqual(hay()[e["ana"]["id"]], "después")
        self.assertEqual({p["nombre"]: p["como"] for p in (await self.ok(doc, "GET", f"tareas/{t}"))["personas"]}["ana"], "tras_plazo")

    async def test_volver_a_un_punto_vuelve_a_llevar_la_carpeta(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); i = await self.desplegar(doc, False); e = self.de(i, a)[0]
        await self.ok(doc, "POST", f"discos/{e['id']}/puntos", dict(nombre="Antes")); await self.hasta(e["id"], "apagado")
        async def enciende(): await self.ok(ana, "POST", f"escritorios/{e['id']}/encender"); await self.hasta(e["id"], "listo"); await self.quieto()
        await enciende(); t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[e["id"]], limite=time.time() + 60)))["id"]; await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto()
        ver = lambda: self.p.a.uno("SELECT reparto, entrega FROM tarea_para"); self.assertEqual(ver()["reparto"], "hecho")
        await self.ok(ana, "POST", f"escritorios/{e['id']}/apagar"); await self.hasta(e["id"], "apagado"); self.assertEqual(ver()["reparto"], "hecho")      # apagar no cambia nada
        p = (await self.ok(doc, "GET", f"discos/{e['id']}"))["puntos"][0]["id"]
        shutil.rmtree(Invitado.casa / e["uuid"]); await self.ok(ana, "POST", f"discos/{e['id']}/puntos/{p}/volver"); await self.hasta(e["id"], "apagado"); self.assertEqual(ver()["reparto"], "pendiente")
        self.p.a.hacer("UPDATE tareas SET limite=?", time.time() - 1); await self.c.tarea_tareas(); self.assertEqual(ver(), {"reparto": "pendiente", "entrega": "pendiente"})      # aun así cuenta para el plazo
        await enciende(); await self.quieto(); self.assertTrue((Invitado.casa / e["uuid"] / "T/Entregar").is_dir()); self.assertEqual(ver(), {"reparto": "hecho", "entrega": "vacia"})

    async def test_copias_que_fallan_y_caidas(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana"); i = await self.desplegar(doc); e = self.de(i, a)[0]; Invitado.mudo.add(e["uuid"])
        t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", recoge=True, escritorios=[e["id"]])))["id"]; await self.ok(doc, "POST", f"tareas/{t}/repartir"); await self.quieto()
        ver = lambda: self.p.a.uno("SELECT reparto, reparto_aviso, entrega FROM tarea_para")
        self.assertEqual(ver()["reparto"], "pendiente")
        for _ in range(tareas.INTENTOS): self.c.espera = {k: (0, n) for k, (_, n) in self.c.espera.items()}; self.c.despachar(); await self.quieto()
        self.assertEqual((ver()["reparto"], ver()["reparto_aviso"]), ("error", "El escritorio no responde."))
        Invitado.mudo.clear(); await self.ok(doc, "POST", f"tareas/{t}/reintentar"); await self.quieto(); self.assertEqual(ver()["reparto"], "hecho")
        self.p.a.hacer("UPDATE tarea_para SET entrega='copiando', pide='docente'"); resto = self.dir / "tareas" / t / "entregas" / "medias"; resto.mkdir(parents=True); huerfana = self.dir / "tareas" / "nadie"; huerfana.mkdir()
        await self.cerrar(); await self.abrir(); self.assertFalse(resto.exists() or huerfana.exists()); await self.hasta(e["id"], "listo"); await self.c.tarea_tareas(); await self.quieto(); self.assertEqual(ver()["entrega"], "vacia")

    async def test_limites_de_subida(self):
        await self.configurar(); doc, _ = await self.docente("doc", "G"); await self.alum("ana"); i = await self.desplegar(doc); e = self.de(i)[0]["id"]
        t = (await self.ok(doc, "POST", "tareas", dict(titulo="T", escritorios=[e])))["id"]; self.assertEqual((await self.ped(doc, "POST", f"tareas/{t}/repartir"))[0], 400)
        async def trozos():
            for _ in range(5): yield b"x" * 400
        with unittest.mock.patch.object(tareas, "MAX_ARCHIVO", 1000):
            self.assertEqual([await self.sube(doc, t, "a", b"x" * 900), await self.sube(doc, t, "b", b"x" * 101), await self.sube(doc, t, "c", trozos())], [201, 413, 413])
        self.assertEqual(len(list((self.dir / "tareas" / t / "archivos").iterdir())), 1)
        for mal in (dict(titulo=""), dict(titulo="..", escritorios=[e]), dict(titulo="T", escritorios=[]), dict(titulo="T", escritorios="x"), dict(titulo="T", escritorios=[e], limite=time.time() + 99)): self.assertEqual((await self.ped(doc, "POST", "tareas", mal))[0], 400, mal)
        self.assertEqual((await self.ped(doc, "POST", "tareas", dict(titulo="T", escritorios=["nada"])))[0], 404)


for n in [n for n in dir(test_portal.Caso) if n.startswith("test_")]: setattr(Clase, n, None)      # esas ya corren en su módulo

if __name__ == "__main__":
    unittest.main()
