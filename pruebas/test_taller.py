"""Taller de averías con el motor simulado: quién puede, qué se contesta y que nada se guarda. Lo que pasa dentro de la máquina lo prueba real_taller.py.
Uso: python -m unittest pruebas.test_taller"""
import asyncio, base64, json, re, shutil, subprocess, threading, unittest
from vdi import averias
from vdi.almacen import Problema
from vdi.archivos import Mudo
from pruebas import test_clase

A = averias.AVERIAS["servicio-parado"]
WEB = b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<h1>Tabl\xc3\xb3n del aula</h1>"
# (servicio, se inicia solo, la página)
ESTADOS = {"rota": (b"failed\ndisabled\n", b"curl: (7) no"), "a mano": (b"active\ndisabled\n", WEB), "arreglada": (b"active\nenabled\n", WEB), "otra página": (b"active\nenabled\n", WEB.replace(b"Tabl", b"Otra"))}


class Falso:
    """Un escritorio del que solo se sabe en qué estado está: ESTADOS, None (sin avería), «ajeno» (hay archivos de otra persona) o «mudo»."""
    def __init__(self, como=None, rompe="rota", limpia=0):
        self.como, self.rompe, self.limpia, self.veces, self.pausa, self.sale = como, rompe, limpia, [], None, b""

    def guion(self, texto, *args, espera=60):
        cual = next(k for k in ("puesta", "romper", "limpiar") if texto == averias.BASE + A[k]); self.veces.append(cual)
        if self.pausa: self.pausa.wait(10)
        if self.como == "mudo": raise Mudo("El escritorio no responde.")
        if cual == "puesta": return (0 if self.como in ESTADOS else 3), b""
        if cual == "romper":
            if self.como == "ajeno": return averias.OCUPADO, b""
            if isinstance(self.rompe, int): return self.rompe, b""
            self.como = self.rompe
        elif not self.limpia: self.como = None
        return (self.limpia if cual == "limpiar" else 0), b""

    def ga(self, orden, espera=15, **a):
        if orden == "guest-exec":
            servicio, pagina = ESTADOS.get(self.como, ESTADOS["rota"]); self.sale = pagina if any("curl" in x for x in a["arg"]) else servicio; return {"pid": 1}
        return {"exited": True, "exitcode": 0, "out-data": base64.b64encode(self.sale).decode()}


class Averia(unittest.TestCase):
    def test_nota_solo_si_esta_arreglada(self):
        for como, arreglada, nota in (("rota", False, 0), ("a mano", False, 8), ("otra página", False, 6), ("arreglada", True, 10)):
            with self.subTest(como):
                r = averias.comprobar(Falso(como), A); self.assertEqual((r["arreglada"], r["propuesta"], r["dudas"]), (arreglada, nota, 0))
                self.assertEqual(["pista" in x for x in r["criterios"]], [not x["pasa"] for x in r["criterios"]])       # la pista, solo de lo que falta

    def test_lo_que_no_se_ha_mirado_no_es_arreglado(self):
        i = Falso("arreglada"); i.ga = lambda *a, **k: {}
        r = averias.comprobar(i, A); self.assertEqual((r["arreglada"], r["propuesta"], r["dudas"]), (False, 0, 3))

    def test_si_no_queda_rota_se_quita(self):
        for i in (Falso(rompe="arreglada"), Falso(rompe="a mano"), Falso(rompe=1), Falso(rompe=5)):
            with self.assertRaises(Problema): averias.romper(i, A)
            self.assertEqual((i.como, i.veces), (None, ["romper", "limpiar"]))

    def test_lo_ajeno_no_se_toca(self):
        for i in (Falso("ajeno"), Falso(rompe=averias.FALTA), Falso(rompe=averias.OTRO)):
            with self.assertRaises(Problema): averias.romper(i, A)
            self.assertEqual(i.veces, ["romper"])

    def test_si_no_se_puede_limpiar_se_dice(self):
        with self.assertRaisesRegex(Problema, "restáuralo"): averias.limpiar(Falso("rota", limpia=5), A)

    def test_solo_borra_rutas_enteras(self):
        borra = [l for l in averias.BASE.splitlines() if re.search(r"\brm\b", l)]; self.assertEqual(len(borra), 3)
        for l in borra: self.assertNotRegex(l.split("rm ", 1)[1], r"[$*?`]")
        for x in ("puesta", "romper", "arreglar", "limpiar"): self.assertNotRegex(A[x], r"\brm\b")

    @unittest.skipUnless(shutil.which("sh"), "hace falta sh")
    def test_los_guiones_se_entienden(self):
        for x in ("puesta", "romper", "arreglar", "limpiar"):
            r = subprocess.run(["sh", "-n"], input=(averias.BASE + A[x]).encode(), capture_output=True); self.assertEqual((r.returncode, r.stderr), (0, b""), x)


class Taller(test_clase.Clase):
    async def abrir(self):
        await super().abrir()
        self.t, self.dentro = self.p.por_nombre["taller"], {}
        self.t.invitado = lambda uuid: self.dentro.setdefault(uuid, Falso())

    async def montar(self):
        await self.configurar(); self.ana, self.a_ = await self.alum("ana"); self.luis, _ = await self.alum("luis")
        self.i = await self.crear(self.a_, ram=1024); e = await self.hasta(self.i, "listo"); self.inv = self.dentro[e["uuid"]] = Falso(); self.r = f"taller/servicio-parado/{self.i}"

    async def test_un_intento_entero(self):
        await self.montar(); l = (await self.ok(self.ana, "GET", "taller"))["averias"]
        self.assertEqual([(x["id"], [c["puntos"] for c in x["criterios"]]) for x in l], [("servicio-parado", [4, 4, 2])])
        for secreto in ("tablon-2024", "pista", "arreglar"): self.assertNotIn(secreto, json.dumps(l))                      # la solución no se enseña
        self.assertEqual(await self.ok(self.ana, "GET", self.r), {"puesta": False})
        self.assertEqual((await self.ped(self.ana, "POST", self.r + "/comprobar"))[0], 409)
        await self.ok(self.ana, "POST", self.r + "/empezar"); self.assertEqual(await self.ok(self.ana, "GET", self.r), {"puesta": True})
        r = await self.ok(self.ana, "POST", self.r + "/comprobar"); self.assertEqual((r["arreglada"], r["propuesta"]), (False, 0))
        self.inv.como = "arreglada"; r = await self.ok(self.ana, "POST", self.r + "/comprobar"); self.assertEqual((r["arreglada"], r["propuesta"]), (True, 10)); self.assertNotIn("salida", json.dumps(r))
        await self.ok(self.ana, "POST", self.r + "/empezar"); self.assertEqual(self.inv.como, "rota")
        self.assertEqual(await self.ok(self.ana, "DELETE", self.r), {"puesta": False}); self.assertIsNone(self.inv.como)
        # Ni tablas propias ni la nota en Actividad
        self.assertEqual(self.p.a.todos("SELECT name FROM sqlite_master WHERE name LIKE '%taller%' OR name LIKE '%averia%'"), [])
        que = [x["que"] for x in self.p.a.todos("SELECT que FROM registro ORDER BY id") if "avería" in x["que"]]; self.assertEqual([x.split()[0] for x in que], ["Pone", "Pone", "Quita"]); self.assertNotRegex(" ".join(que), "nota|10")

    async def test_quien_no_puede(self):
        await self.montar()
        for c, cod in ((self.luis, 404), (await self.cliente(), 401)):
            for m, r in (("GET", self.r), ("POST", self.r + "/empezar"), ("POST", self.r + "/comprobar"), ("DELETE", self.r)): self.assertEqual((await self.ped(c, m, r))[0], cod, (m, r))
        self.assertEqual((await self.ped(await self.cliente(), "GET", "taller"))[0], 401)
        self.assertEqual((await self.ped(self.ana, "GET", f"taller/no-existe/{self.i}"))[0], 404); self.assertEqual((await self.ped(self.ana, "GET", "taller/servicio-parado/nada"))[0], 404)
        self.assertEqual(self.inv.veces, [])

    async def test_escritorios_que_no_valen(self):
        await self.montar()
        for sql, vuelve in (("so='win11'", "so='debian13'"), ("edita='x'", "edita=''")):
            self.p.a.hacer(f"UPDATE escritorios SET {sql} WHERE id=?", self.i); self.assertEqual((await self.ped(self.ana, "POST", self.r + "/empezar"))[0], 409, sql); self.p.a.hacer(f"UPDATE escritorios SET {vuelve} WHERE id=?", self.i)
        j = await self.crear(self.a_, ram=1024, encender=False); await self.hasta(j, "apagado"); s, d = await self.ped(self.ana, "POST", f"taller/servicio-parado/{j}/empezar"); self.assertEqual(s, 409); self.assertIn("Inicia", d["error"])
        self.assertEqual(self.inv.veces, [])

    async def test_en_un_examen_no(self):
        await self.montar(); visto = []
        def al_usar(p, e, que):
            visto.append(que)
            if que == "cambiar": raise Problema("Estás en un examen.", 409)
        self.p.por_nombre["examen"].al_usar = al_usar                    # lo que un examen cierra es «cambiar»
        for m, r in (("POST", self.r + "/empezar"), ("DELETE", self.r)): self.assertEqual((await self.ped(self.ana, m, r))[0], 409)
        self.assertEqual((visto, self.inv.veces), (["cambiar"] * 2, []))

    async def test_una_cosa_cada_vez(self):
        await self.montar(); self.inv.pausa = threading.Event(); uno = asyncio.ensure_future(self.ped(self.ana, "POST", self.r + "/empezar"))
        for _ in range(200):
            if self.inv.veces: break
            await asyncio.sleep(0.01)
        for m, r in (("POST", self.r + "/comprobar"), ("DELETE", self.r), ("GET", self.r)): self.assertEqual((await self.ped(self.ana, m, r))[0], 409)
        self.inv.pausa.set(); self.assertEqual((await uno)[0], 200); self.assertEqual(await self.ok(self.ana, "GET", self.r), {"puesta": True}); self.assertEqual(self.t.ocupados, set())

    async def test_si_el_escritorio_no_contesta(self):
        await self.montar(); self.inv.como = "mudo"
        s, d = await self.ped(self.ana, "GET", self.r); self.assertTrue(400 <= s < 600 and d["error"], (s, d)); self.assertEqual(self.t.ocupados, set())


for n in [n for n in dir(test_clase.Clase) if n.startswith("test_")]: setattr(Taller, n, None)      # esas ya corren en su módulo
