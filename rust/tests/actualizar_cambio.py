"""`pupitre actualizar` de principio a fin en una carpeta temporal: systemd, libvirt y el portal son de mentira y no se ve ninguno de verdad."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile

BIN = os.path.abspath(sys.argv[1])
# Lo que hacen instalar.sh, el portal y el entorno de Python: basta para ver qué carpeta manda.
PORTAL = r'''
import http.server, json, os, pathlib, sqlite3, sys, time
r = pathlib.Path(sys.argv[1]); marca = (r / "portal/marca").read_text(); falla = (r / "portal/falla").read_text() if (r / "portal/falla").exists() else ""
if falla == "se cierra": sys.exit(1)
if marca != "0.9.0":
    db = sqlite3.connect(r / "datos/portal.db"); db.execute("UPDATE cosas SET x='tocado por la nueva'"); db.execute("PRAGMA user_version=9")
    if falla == "escritorio": db.execute("UPDATE escritorios SET estado='error' WHERE id='e1'")
    db.commit(); db.close(); (r / "datos/secretos.json").write_text("nuevo")
class M(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def do_GET(self):
        b = json.dumps({"configurado": True}).encode(); self.send_response(500 if falla == "500" else 200); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
s = http.server.HTTPServer(("127.0.0.1", int(sys.argv[2])), M); s.timeout = 0.2
while True:
    d = {"pid": os.getpid(), "cuando": time.time(), "listo": True, "version": marca, "fallo": "", "pantallas": 0, "trabajos": 0}
    if (r / "gente").exists(): d.update(json.loads((r / "gente").read_text()))
    t = r / "datos/.estado.tmp"; t.write_text(json.dumps(d)); t.replace(r / "datos/.estado.json"); s.handle_request()
'''
SYSTEMCTL = r'''#!PYTHON
import os, pathlib, signal, subprocess, sys, time
r = pathlib.Path(os.environ["FALSO"]); o = sys.argv[2]; f = r / "pid"
with open(r / "ordenes", "a") as g: g.write(o + "\n")
if (r / "sin-systemd").exists(): sys.exit(1)
pid = int(f.read_text()) if f.exists() else 0
def vivo():
    try: return pid and open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError: return False
if o == "stop" and vivo() and not (r / "terco").exists():
    os.kill(pid, signal.SIGKILL)
    while vivo(): time.sleep(0.01)
    f.unlink()
elif o == "start" and not vivo():
    if (r / "al-arrancar").exists(): subprocess.run(["bash", str(r / "al-arrancar")])
    p = subprocess.Popen([sys.executable, str(r / "portal.py"), str(r / "raiz"), os.environ["PUERTO"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); f.write_text(str(p.pid))
elif o == "show":
    if vivo(): print(f"MainPID={pid}\nActiveState=active\nSubState=running")
    else: print("MainPID=0\nActiveState=" + ("failed" if f.exists() else "inactive") + "\nSubState=dead")
'''
INSTALAR = '#!/bin/bash\n[ "$1" != --preparar ] || { mkdir -p "$VENV/bin"; cp "$FALSO/python-falso" "$VENV/bin/python"; echo nuevo > "$VENV/marca"; }\n[ "$1" != --configurar ] || echo "de ahora" > "$UNIDADES/$SERVICIO.service"\n'


def poner(d, version="0.9.0", esquema=3, falla="", requisitos="aiohttp==3\n"):
    for x in ("vdi", "web/novnc/core"):
        (d / x).mkdir(parents=True, exist_ok=True)
    for f, t in (("vdi/__main__.py", "print('hola')\n"), ("requisitos.txt", requisitos), ("marca", version), ("web/novnc/core/rfb.js", ""), ("instalar.sh", INSTALAR), ("falla", falla)):
        (d / f).write_text(t)
    if version:
        (d / "vdi/version.py").write_text(f'VERSION = "{version}"\nFECHA = "x"\nESQUEMA = {esquema}\n')
    return d


def consulta(base, sql):
    with contextlib.closing(sqlite3.connect(base)) as db:
        return db.execute(sql).fetchall()


class Caso(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.r = r = pathlib.Path(t.name)
        for d in ("raiz/datos", "raiz/venv/bin", "unidades", "bin", "casa"):
            (r / d).mkdir(parents=True)
        poner(r / "raiz/portal")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            puerto = s.getsockname()[1]
        (r / "raiz/portal.conf").write_text(f"VDI_PUERTO={puerto}\n")
        (r / "unidades/prueba.service").write_text("de antes")
        (r / "raiz/datos/secretos.json").write_text("viejo")
        (r / "python-falso").write_text("#!/bin/bash\n[ ! -e \"$FALSO/ensayo-mal\" ] || { echo no cuadra; exit 1; }\n")
        (r / "python-falso").chmod(0o755)
        shutil.copy(r / "python-falso", r / "raiz/venv/bin/python")
        (r / "raiz/venv/marca").write_text("viejo")
        (r / "portal.py").write_text(PORTAL)
        # Solo estas órdenes existen para el programa: las de verdad no están en su PATH.
        for n, texto in (("systemctl", SYSTEMCTL.replace("PYTHON", sys.executable)), ("virsh", '#!/bin/bash\n[ ! -e "$FALSO/sin-virsh" ] || exit 1\ncat "$FALSO/vivos"\n'), ("journalctl", "#!/bin/bash\necho lo que dijo\n")):
            (r / "bin" / n).write_text(texto)
            (r / "bin" / n).chmod(0o755)
        (r / "bin/python3").write_text(f'#!/bin/bash\nexec {sys.executable} "$@"\n')
        (r / "bin/python3").chmod(0o755)
        for n in ("bash", "mkdir", "cp", "cat", "sleep", "kill", "touch"):
            (r / "bin" / n).symlink_to(shutil.which(n))
        (r / "vivos").write_text("u1\n")
        self.base = r / "raiz/datos/portal.db"
        with contextlib.closing(sqlite3.connect(self.base)) as db:
            db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE cosas(x); INSERT INTO cosas VALUES('lo mío'); CREATE TABLE escritorios(id TEXT,uuid TEXT,nombre TEXT,estado TEXT,aviso TEXT);"
                             "INSERT INTO escritorios VALUES('e1','u1','Uno','listo',''),('e2','u2','Dos','apagado',''); CREATE TABLE registro(cuando,que); PRAGMA user_version=3;")
        self.env = {"PATH": str(r / "bin"), "HOME": str(r / "casa"), "UNIDADES": str(r / "unidades"), "PUPITRE_CALMA": "0", "FALSO": str(r), "PUERTO": str(puerto), "LANG": "C.UTF-8"}
        self.addCleanup(self.sc, "stop")
        self.sc("start")
        self.espera(lambda: (r / "raiz/datos/.estado.json").exists())
        (r / "ordenes").unlink()

    def sc(self, o):
        (self.r / "terco").unlink(missing_ok=True)
        subprocess.run([self.r / "bin/systemctl", "--user", o], env=self.env, check=True)

    def espera(self, f):
        fin = time.monotonic() + 20
        while not f():
            self.assertLess(time.monotonic(), fin, "no llega")
            time.sleep(0.02)

    def orden(self, *x):
        return [BIN, "actualizar", "--carpeta", str(self.r / "raiz"), "--servicio", "prueba", "--si", *map(str, x)]

    def corre(self, *x, bien=True, dice=""):
        p = subprocess.run(self.orden(*x), env=self.env, cwd=self.r / "casa", text=True, capture_output=True, timeout=60)
        self.assertEqual(p.returncode == 0, bien, p.stdout + p.stderr)
        self.assertIn(dice, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def lee(self, f):
        return (self.r / f).read_text()

    def guardadas(self):
        return sorted((d for d in (self.r / "raiz/versiones").glob("[!.]*") if d.is_dir()), reverse=True)

    def paradas(self):
        return self.lee("ordenes").split().count("stop") if (self.r / "ordenes").exists() else 0

    def como_antes(self):
        self.assertEqual((self.lee("raiz/portal/marca"), self.lee("raiz/venv/marca"), self.lee("unidades/prueba.service"), self.lee("raiz/datos/secretos.json")), ("0.9.0", "viejo", "de antes", "viejo"))
        self.assertEqual((consulta(self.base, "SELECT x FROM cosas"), consulta(self.base, "PRAGMA user_version")), ([("lo mío",)], [(3,)]))
        self.assertFalse((self.r / "raiz/versiones/.en-curso.json").exists() or (self.r / "raiz/versiones/.nueva").exists())
        self.assertEqual(self.guardadas(), [])
        self.assertTrue((self.r / "pid").exists(), "el portal sigue en marcha")

    def test_buena_solo_tres_y_volver(self):
        self.corre("--volver", bien=False, dice="No hay ninguna versión guardada")
        for n in range(1, 6):
            self.corre(poner(self.r / f"n{n}", f"0.9.{n}", 9), dice="1 escritorio sigue en marcha")
            time.sleep(1.01)
        self.assertEqual([(d / "portal/marca").read_text() for d in self.guardadas()], ["0.9.4", "0.9.3", "0.9.2"])
        self.assertEqual(self.lee("raiz/portal/marca"), "0.9.5")
        self.assertTrue((self.r / "n5/marca").exists(), "el original no se toca")
        for f in ("portal.db", "secretos.json", "ficha.json", "servicio"):
            self.assertEqual(stat.S_IMODE((self.guardadas()[0] / f).stat().st_mode), 0o600, f)
        self.assertEqual(len(json.loads(self.lee("raiz/versiones/historial.json"))), 5)
        # Las dos entienden los mismos datos: se conserva lo de ahora.
        self.corre("--volver", dice="Se conservan las cuentas")
        self.assertEqual(self.lee("raiz/portal/marca"), "0.9.4")

    def test_volver_perdiendo_lo_nuevo(self):
        self.corre(poner(self.r / "n", "1.0.0", 9, requisitos="aiohttp==4\n"))
        self.assertEqual((self.lee("raiz/venv/marca"), self.lee("unidades/prueba.service")), ("nuevo\n", "de ahora\n"))
        with contextlib.closing(sqlite3.connect(self.base)) as db:
            db.execute("INSERT INTO escritorios VALUES('e3','u3','Tres','listo','')")
            db.commit()
        n = self.paradas()
        self.corre("--volver", bien=False, dice="también los 1 escritorios creados después")
        self.assertEqual(self.paradas(), n)
        # Sin la base antigua no hay a qué volver, y se dice antes de parar nada.
        vieja = self.guardadas()[0] / "portal.db"
        vieja.rename(self.r / "aparte")
        self.corre("--volver", "--perder-lo-nuevo", bien=False)
        self.assertEqual(self.paradas(), n)
        (self.r / "aparte").rename(vieja)
        time.sleep(1.01)
        self.corre("--volver", "--perder-lo-nuevo")
        self.assertEqual((self.lee("raiz/portal/marca"), self.lee("raiz/venv/marca"), self.lee("unidades/prueba.service")), ("0.9.0", "viejo", "de antes"))
        self.assertEqual(consulta(self.base, "SELECT x FROM cosas"), [("lo mío",)])
        self.assertEqual([(d / "portal/marca").read_text() for d in self.guardadas()], ["1.0.0"], "la que se deja también se guarda")

    def test_rota_vuelve_con_su_base(self):
        for falla, dice in (("se cierra", "se cierra sola"), ("escritorio", "no reconoce los escritorios")):
            with self.subTest(falla):
                self.corre(poner(self.r / "n", "1.0.0", 9, falla, "aiohttp==4\n"), bien=False, dice=dice)
                self.como_antes()
        # Se apaga un escritorio mientras se cambia: es culpa de la versión, salvo que lo haya parado alguien.
        (self.r / "al-arrancar").write_text(': > "$FALSO/vivos"\n')
        self.corre(poner(self.r / "n", "1.0.0", 9), bien=False, dice="Se ha parado un escritorio")
        self.como_antes()
        (self.r / "vivos").write_text("u1\n")
        with contextlib.closing(sqlite3.connect(self.base)) as db:
            db.execute("INSERT INTO registro VALUES(?,?)", (time.time(), "Para «Uno»"))
            db.commit()
        self.corre(poner(self.r / "n", "1.0.0", 9))

    def test_un_error_no_es_una_respuesta(self):
        """Con un 500 en /api/yo no se da por buena, aunque el cuerpo parezca el de siempre. Tarda lo que se espera a una versión: 90 segundos."""
        p = subprocess.run(self.orden(poner(self.r / "n", "1.0.0", 9, "500")), env=self.env, cwd=self.r / "casa", text=True, capture_output=True, timeout=150)
        self.assertIn("La versión nueva no contesta", p.stdout)
        self.assertEqual(p.returncode, 1)
        self.como_antes()

    def test_corte_de_luz(self):
        """Se mata el programa con el portal recién cambiado. La orden siguiente lo deja como estaba, o no toca nada si no puede."""
        n = poner(self.r / "n", "1.0.0", 9, requisitos="aiohttp==4\n")
        (self.r / "al-arrancar").write_text('touch "$FALSO/aqui"; sleep 3\n')
        p = subprocess.Popen(self.orden(n), env=self.env, cwd=self.r / "casa", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.espera((self.r / "aqui").exists)
        p.kill()
        p.wait()
        (self.r / "al-arrancar").unlink()
        self.espera(lambda: (self.r / "pid").exists())
        self.sc("stop")
        curso, guarda = self.r / "raiz/versiones/.en-curso.json", self.guardadas()[0]
        self.assertTrue(curso.exists())
        self.assertEqual((guarda / "portal/marca").read_text(), "0.9.0")

        # No aparece la carpeta de antes: se dice y no se pierde ni la marca ni la copia.
        (guarda / "portal").rename(self.r / "aparte")
        self.corre("--volver", bien=False, dice="Lo de antes sigue guardado")
        self.assertTrue(curso.exists() and (guarda / "portal.db").exists())
        (self.r / "aparte").rename(guarda / "portal")
        # El portal no se deja parar: con él en marcha no se toca su base.
        self.sc("start")
        (self.r / "terco").touch()
        self.espera(lambda: json.loads(self.lee("raiz/datos/.estado.json"))["pid"] == int(self.lee("pid")))
        apunte = curso.read_text()
        curso.write_text(json.dumps({**json.loads(apunte), "a": "otra"}))
        self.corre("--volver", bien=False, dice="no se ha dejado parar")
        self.assertEqual(consulta(self.base, "SELECT x FROM cosas"), [("tocado por la nueva",)])
        self.assertTrue(curso.exists() and (guarda / "portal.db").exists())
        (self.r / "terco").unlink()
        # Una marca que no se entiende tampoco se ignora: la obra puede tener la única copia.
        curso.write_text("{")
        self.corre(n, bien=False, dice="no se entiende")
        # Ha pasado un rato: puede haber trabajo hecho.
        curso.write_text(json.dumps({**json.loads(apunte), "a": "otra", "cuando": time.time() - 3600}))
        self.corre("--volver", bien=False, dice="--perder-lo-nuevo")
        curso.write_text(json.dumps({**json.loads(apunte), "a": "otra"}))
        self.corre("--volver", bien=False, dice="No hay ninguna versión guardada")
        self.como_antes()

    def test_no_se_corta_a_mitad(self):
        """Ctrl+C, un kill o cerrar la terminal con el portal parado no dejan el cambio a medias, ni a sus hijos."""
        (self.r / "al-arrancar").write_text('touch "$FALSO/aqui"; sleep 1; touch "$FALSO/acaba"\n')
        p = subprocess.Popen(self.orden(poner(self.r / "n", "1.0.0", 9)), env=self.env, cwd=self.r / "casa", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.espera((self.r / "aqui").exists)
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            os.killpg(p.pid, s)
        sale = p.communicate(timeout=60)[0]
        self.assertEqual(p.returncode, 0, sale)
        self.assertTrue((self.r / "acaba").exists())
        self.assertEqual(self.lee("raiz/portal/marca"), "1.0.0")

    def test_lo_que_no_se_acepta(self):
        n = self.r / "n"
        for que, crea in (("anterior", lambda: poner(n, "0.8.0")), ("anterior", lambda: poner(n, "")), ("anterior", lambda: poner(n, "1.0.0", 2)),
                          ("dañada (vdi/x.py)", lambda: poner(n, "1.0.0") and (n / "vdi/x.py").write_text("def (")), ("no hay una versión", lambda: n.mkdir()), ("No existe", lambda: None)):
            shutil.rmtree(n, ignore_errors=True)
            crea()
            self.corre(n, bien=False, dice=que)
        poner(n, "1.0.0", 9)
        self.corre(self.r / "raiz/portal", bien=False, dice="Di dónde está")
        for archivo, dice in (("ensayo-mal", "ha fallado el ensayo"), ("sin-virsh", "libvirt"), ("sin-systemd", "systemd")):
            (self.r / archivo).touch()
            self.corre(n, bien=False, dice=dice)
            (self.r / archivo).unlink()
        for gente, dice in (({"pantallas": 2}, "2 pantallas abiertas"), ({"trabajos": 1}, "1 tarea a medias")):
            (self.r / "raiz/gente").write_text(json.dumps(gente))
            self.espera(lambda: gente.items() <= json.loads(self.lee("raiz/datos/.estado.json")).items())
            self.corre(n, bien=False, dice=dice)
        # Una base que no se deja leer no es una base sin escritorios.
        entera = self.base.read_bytes()
        self.assertEqual(self.paradas(), 0)
        self.sc("stop")
        for x in ("-wal", "-shm"):
            pathlib.Path(f"{self.base}{x}").unlink(missing_ok=True)
        self.base.write_bytes(b"x" * 4096)
        self.corre(n, bien=False)
        self.base.write_bytes(entera)
        self.assertEqual(self.lee("raiz/portal/marca"), "0.9.0")

    def test_no_se_deja_parar(self):
        (self.r / "terco").touch()
        self.corre(poner(self.r / "n", "1.0.0", 9), bien=False, dice="no se ha dejado parar. No se ha cambiado nada")
        self.como_antes()

    def test_archivos(self):
        dentro = poner(self.r / "x/pupitre-1.0.0", "1.0.0", 9)
        (self.r / "fuera.txt").write_text("de fuera")
        with tarfile.open(self.r / "a.tar.gz", "w:gz", format=tarfile.PAX_FORMAT) as t:
            t.add(dentro, "pupitre-1.0.0")
            i = tarfile.TarInfo("pupitre-1.0.0/" + "ñ" * 120)       # un nombre que solo cabe en la cabecera extendida
            t.addfile(i, io.BytesIO())
        entero = (self.r / "a.tar.gz").read_bytes()
        (self.r / "cortado.tar.gz").write_bytes(entero[: len(entero) // 2])
        (self.r / "roto.tar.gz").write_bytes(b"nada")
        for nombre, info in (("sale.tar", tarfile.TarInfo("../../fuera")), ("enlace.tar", tarfile.TarInfo("pupitre/x"))):
            if nombre == "enlace.tar":
                info.type, info.linkname = tarfile.SYMTYPE, "../../../fuera.txt"
            with tarfile.open(self.r / nombre, "w") as t:
                t.addfile(info, io.BytesIO())
        for a in ("cortado.tar.gz", "roto.tar.gz", "sale.tar", "enlace.tar"):
            self.corre(self.r / a, bien=False, dice="está dañado")
        self.assertEqual(self.paradas(), 0)
        self.assertFalse((self.r / "raiz/fuera").exists() or (self.r / "raiz/versiones/fuera").exists())
        self.corre(self.r / "a.tar.gz")
        self.assertTrue((self.r / "raiz/portal" / ("ñ" * 120)).exists())
        poner(dentro, "1.0.1", 9)
        with zipfile.ZipFile(self.r / "a.zip", "w") as z:
            for f in dentro.rglob("*"):
                z.write(f, f.relative_to(dentro))
        time.sleep(1.01)
        self.corre(self.r / "a.zip")
        self.assertEqual(self.lee("raiz/portal/marca"), "1.0.1")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *(f"Caso.test_{x}" for x in sys.argv[2:])])
