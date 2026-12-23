"""Cambio de versión sin systemd ni libvirt: qué se acepta, qué se cambia y que todo vuelve a su sitio. La prueba entera, con un portal de verdad, es real_actualizar.py."""
import contextlib, io, os, pathlib, sqlite3, stat, tarfile, tempfile, time, unittest, zipfile
from unittest import mock
from vdi import actualizar
from vdi.actualizar import Alto, Cambio, NoVa


def poner(d, version="0.9.0", esquema=3, marca="", requisitos="aiohttp==3\n"):
    for x in ("vdi", "web/novnc/core"): (d / x).mkdir(parents=True, exist_ok=True)
    (d / "vdi/__main__.py").write_text("print('hola')\n"); (d / "requisitos.txt").write_text(requisitos); (d / "marca").write_text(marca or version); (d / "web/novnc/core/rfb.js").write_text("")
    (d / "instalar.sh").write_text("#!/bin/bash\nexit 0\n")
    if version: (d / "vdi/version.py").write_text(f'VERSION = "{version}"\nFECHA = "x"\nESQUEMA = {esquema}\n')
    return d


class Simulado(Cambio):
    """systemctl, el portal y virsh, de mentira. «falla»: el motivo por el que la versión nueva no vale."""
    falla, vivos, ordenes = None, {"u1"}, ()
    pid = 10
    def sc(self, *x): self.ordenes = [*self.ordenes, x[0]]; self.pid = {"stop": 0, "start": 10}.get(x[0], self.pid); return mock.Mock(returncode=0, stdout="")
    def situacion(self): return self.pid, "active" if self.pid else "inactive", ""
    def contesta(self): return {"configurado": True} if self.pid else None
    def encendidos(self): return set(self.vivos)
    def estado(self, pid): return {"pantallas": 0, "trabajos": 0}
    def ensayar(self, nueva, venv): pass
    def comprobar(self, version, estaba, antes):
        with sqlite3.connect(self.base) as db: db.execute("UPDATE cosas SET x='tocado por la nueva'"); db.execute("PRAGMA user_version=9")
        db.close()
        if self.falla: raise self.falla


class Caso(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.r = pathlib.Path(t.name)
        for d in ("raiz/datos", "raiz/venv/bin", "raiz/versiones", "unidades"): (self.r / d).mkdir(parents=True)
        (self.r / "raiz/venv/bin/python").write_text(""); (self.r / "raiz/venv/marca").write_text("venv viejo"); poner(self.r / "raiz/portal"); (self.r / "raiz/portal.conf").write_text("VDI_PUERTO=1\n"); (self.r / "unidades/s.service").write_text("de antes")
        self.base = self.r / "raiz/datos/portal.db"
        with sqlite3.connect(self.base) as db:
            db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE cosas(x); INSERT INTO cosas VALUES('lo mío'); CREATE TABLE escritorios(id,uuid,nombre,estado,aviso); INSERT INTO escritorios VALUES('e1','u1','Uno','listo',''),('e2','u2','Dos','apagado',''); "
                             "CREATE TABLE registro(cuando,que); PRAGMA user_version=3;")
        db.close()
        for p in (mock.patch.dict(os.environ, {"UNIDADES": str(self.r / "unidades")}), mock.patch("signal.signal"), mock.patch.object(actualizar, "di", lambda x: self.dicho.append(x))): p.start(); self.addCleanup(p.stop)
        self.dicho = []; self.c = self.nuevo()

    def nuevo(self, **x): return Simulado(self.r / "raiz", "s", si=True, **x)
    def cosa(self): return actualizar.consulta(self.base, "SELECT x FROM cosas")[0]["x"]
    def como_antes(self):
        self.assertEqual((self.r / "raiz/portal/marca").read_text(), "0.9.0"); self.assertEqual((self.r / "raiz/venv/marca").read_text(), "venv viejo"); self.assertEqual(self.cosa(), "lo mío"); self.assertEqual(self.c.numero(), 3)
        self.assertEqual((self.r / "unidades/s.service").read_text(), "de antes"); self.assertFalse((self.r / "raiz/versiones/.en-curso.json").exists()); self.assertEqual(self.c.guardadas(), []); self.assertTrue(self.c.pid)

    def test_buena_y_solo_tres(self):
        for n in range(1, 6):
            self.assertTrue(self.c.actualizar(poner(self.r / f"n{n}", f"0.9.{n}", 9))); time.sleep(1.01)
        self.assertEqual((self.r / "raiz/portal/marca").read_text(), "0.9.5"); self.assertEqual([actualizar.version_de(d / "portal")[0] for d in self.c.guardadas()], ["0.9.4", "0.9.3", "0.9.2"])
        self.assertEqual(len(actualizar.leer(self.r / "raiz/versiones/historial.json")), 5); self.assertEqual(stat.S_IMODE((self.c.guardadas()[0] / "portal.db").stat().st_mode), 0o600); self.assertTrue((self.r / "n5/marca").exists(), "el original no se toca")

    def test_rota_vuelve_con_su_base(self):
        for f in (NoVa("no contesta"), RuntimeError("raro"), KeyboardInterrupt()):
            self.c.falla = f; self.assertFalse(self.c.actualizar(poner(self.r / "n", "1.0.0", 9))); self.como_antes(); h = actualizar.leer(self.r / "raiz/versiones/historial.json"); self.assertFalse(h[-1]["bien"])

    def test_otras_bibliotecas(self):
        def piezas(nueva):
            v = self.c.obra / "venv"; (v / "bin").mkdir(parents=True); (v / "bin/python").write_text(""); (v / "marca").write_text("venv nuevo"); return v
        self.c.piezas = piezas; n = poner(self.r / "n", "1.0.0", 9, requisitos="aiohttp==4\n"); self.c.falla = NoVa("x"); self.assertFalse(self.c.actualizar(n)); self.como_antes()
        self.c.falla = None; self.assertTrue(self.c.actualizar(n)); self.assertEqual((self.r / "raiz/venv/marca").read_text(), "venv nuevo"); self.assertEqual((self.c.guardadas()[0] / "venv/marca").read_text(), "venv viejo")
        self.assertTrue(self.nuevo(perder=True).volver()); self.assertEqual((self.r / "raiz/venv/marca").read_text(), "venv viejo"); self.assertEqual((self.r / "raiz/portal/marca").read_text(), "0.9.0")

    def test_volver_a_mano(self):
        self.assertRaises(Alto, self.c.volver); self.assertTrue(self.c.actualizar(poner(self.r / "n", "1.0.0", 9)))
        with self.assertRaises(Alto): self.c.volver()               # la base de ahora es más nueva: hay que aceptar que se pierde lo hecho
        self.assertIn("OJO", "".join(self.dicho)); time.sleep(1.01); self.assertTrue(self.nuevo(perder=True).volver()); self.assertEqual((self.r / "raiz/portal/marca").read_text(), "0.9.0")
        self.assertEqual([actualizar.version_de(d / "portal")[0] for d in self.c.guardadas()], ["1.0.0"], "la que se deja también se guarda")

    def test_se_va_la_luz(self):
        """El proceso muere en cada paso y la siguiente orden lo arregla."""
        class Luz(BaseException): pass
        real, n = actualizar.canjear, poner(self.r / "n", "1.0.0", 9)
        for donde in ("antes del canje", "tras el canje", "al arrancar"):
            c = self.nuevo(); c.deshacer = mock.Mock(side_effect=Luz)
            def corta(a, b):
                if donde != "antes del canje": real(a, b)
                if donde != "al arrancar": raise Luz()
            if donde == "al arrancar": c.falla = Luz()
            with self.subTest(donde), mock.patch.object(actualizar, "canjear", corta), contextlib.suppress(Luz): c.actualizar(n)
            self.assertTrue((self.r / "raiz/versiones/.en-curso.json").exists()); self.c = self.nuevo(); self.c.terminar_lo_de_antes(); self.como_antes()

    def test_lo_que_no_se_acepta(self):
        n = self.r / "n"
        for que, crea in (("anterior", lambda: poner(n, "0.8.0")), ("anterior", lambda: poner(n, "")), ("anterior", lambda: poner(n, "1.0.0", 2)), ("dañada", lambda: poner(n, "1.0.0") and (n / "vdi/x.py").write_text("def (")), ("no hay una versión", lambda: n.mkdir())):
            __import__("shutil").rmtree(n, ignore_errors=True); crea()
            with self.assertRaises(Alto) as e: self.c.actualizar(n)
            self.assertIn(que, str(e.exception)); self.assertNotIn("stop", self.c.ordenes)
        poner(n, "1.0.0")
        with mock.patch("shutil.disk_usage", lambda p: mock.Mock(free=10**6)), self.assertRaises(Alto) as e: self.c.actualizar(n)
        self.assertIn("No hay sitio", str(e.exception)); self.assertNotIn("stop", self.c.ordenes)

    def test_gente_dentro(self):
        n = poner(self.r / "n", "1.0.0", 9)
        for x, dice in (({"pantallas": 2, "trabajos": 0}, "2 pantallas abiertas"), ({"pantallas": 0, "trabajos": 1}, "1 tarea a medias")):
            with mock.patch.object(Simulado, "estado", lambda s, pid, x=x: x):
                with self.assertRaises(Alto) as e: self.c.actualizar(n)
                self.assertIn(dice, str(e.exception)); self.assertNotIn("stop", self.c.ordenes)
        with mock.patch.object(Simulado, "estado", lambda s, pid: None), self.assertRaises(Alto): self.c.actualizar(n)      # no se sabe
        c = self.nuevo(); c.si = False
        with mock.patch.object(Simulado, "estado", lambda s, pid: {"pantallas": 0, "trabajos": 0}), mock.patch("sys.stdin", io.StringIO("")), self.assertRaises(Alto) as e: c.actualizar(n)
        self.assertIn("terminal", str(e.exception))

    def test_archivos(self):
        poner(self.r / "x/pupitre-1.0.0", "1.0.0")
        with tarfile.open(self.r / "a.tar.gz", "w:gz") as t: t.add(self.r / "x/pupitre-1.0.0", "pupitre-1.0.0")
        with zipfile.ZipFile(self.r / "a.zip", "w") as z:
            for f in (self.r / "x/pupitre-1.0.0").rglob("*"): z.write(f, f.relative_to(self.r / "x/pupitre-1.0.0"))
        for a in ("a.tar.gz", "a.zip"): self.assertEqual(actualizar.version_de(self.c.traer(self.r / a)), ("1.0.0", 3), a)
        with tarfile.open(self.r / "malo.tar", "w") as t:
            i = tarfile.TarInfo("../../fuera"); i.size = 1; t.addfile(i, io.BytesIO(b"x"))
        (self.r / "roto.tar.gz").write_bytes(b"nada")
        for a in ("malo.tar", "roto.tar.gz", "no-existe"): self.assertRaises(Alto, self.c.traer, self.r / a)
        self.assertFalse((self.r / "raiz/fuera").exists() or (self.r / "raiz/versiones/fuera").exists())


class Comprobar(Caso):
    """Lo que se mira después de arrancar."""
    def test_escritorios(self):
        c = Cambio(self.r / "raiz", "s", si=True); c.calma = 0; antes = {"u1": ("e1", "Uno")}
        c.situacion, c.contesta, c.estado = lambda: (5, "active", "running"), lambda: {"configurado": True}, lambda pid: {"listo": True, "version": "1", "fallo": ""}
        c.encendidos = lambda: {"u1"}; c.comprobar("1", {"configurado": True}, antes)
        c.encendidos = lambda: set(); self.assertRaisesRegex(NoVa, "un escritorio", c.comprobar, "1", None, antes)
        def ejecuta(sql, *a):
            with sqlite3.connect(self.base) as db: db.execute(sql, a)
            db.close()
        ejecuta("INSERT INTO registro VALUES(?,?)", time.time(), "Para «Uno»"); c.comprobar("1", None, antes)       # lo ha parado alguien mientras tanto
        c.encendidos = lambda: {"u1"}; ejecuta("UPDATE escritorios SET estado='error'"); self.assertRaisesRegex(NoVa, "no reconoce", c.comprobar, "1", None, antes)
        self.assertRaisesRegex(NoVa, "cuentas", c.comprobar, "1", {"configurado": False}, {})
        c.estado = lambda pid: {"listo": True, "version": "1", "fallo": "x"}; self.assertRaisesRegex(NoVa, "página principal", c.comprobar, "1", None, {})
        c.situacion = lambda: (0, "activating", "auto-restart"); self.assertRaisesRegex(NoVa, "se cierra", c.comprobar, "1", None, {})


for n in [n for n in dir(Caso) if n.startswith("test_")]: setattr(Comprobar, n, None)

if __name__ == "__main__":
    unittest.main()
