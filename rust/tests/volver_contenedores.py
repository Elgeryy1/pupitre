"""contenedores/actualizar.sh con un Docker de mentira: etiquetas, orden de los pasos y cortes. «pupitre volver» es el de verdad.

No construye imágenes ni levanta contenedores: eso se prueba aparte, en una máquina."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

RAIZ = Path(__file__).resolve().parents[2]
BIN = str(Path(sys.argv[1]).resolve())

DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
t = Path(os.environ["MENTIRA"])
e = json.loads((t / "estado.json").read_text())
a = sys.argv[1:]
PARTES = ("red", "portal", "entrada")
etiqueta = os.environ.get("PUPITRE_VERSION", "local")

def guardar():
    (t / "estado.json").write_text(json.dumps(e))

def fin(rc=0, texto=None):
    guardar()
    if texto is not None:
        print(texto)
    sys.exit(rc)

with open(t / "ordenes", "a") as f:
    f.write(" ".join(a) + "\n")
if e.get("falla") and " ".join(a).startswith(e["falla"]):
    fin(1)
if a[:2] == ["compose", "config"]:
    fin(0, "\n".join(f"pupitre/{p}:local" for p in PARTES + ("motor",)))
if a[:2] == ["compose", "build"]:
    for p in PARTES:
        e["imagenes"][f"pupitre/{p}:local"] = f"{p}-{e['codigo']}"
    fin()
if a[:2] == ["compose", "ps"]:
    if "-aq" in a:
        fin(0, "c-" + a[-1] if a[-1] in e["puestos"] else None)
    fin()
if a[0] == "inspect":
    fin(0, e["puestos"][a[-1].removeprefix("c-")])
if a[:2] == ["image", "inspect"]:
    if a[-1] not in e["imagenes"]:
        fin(1)
    fin(0, e["imagenes"][a[-1]])
if a[0] == "tag":
    # Como el almacén de imágenes de containerd: la que se queda sin etiquetas ya no está.
    cual = e["imagenes"].get(a[1], a[1] if a[1] in e["imagenes"].values() else None)
    if cual is None:
        fin(1)
    e["imagenes"][a[2]] = cual
    fin()
if a[:2] == ["compose", "stop"]:
    e["parado"] = True
    fin()
if a[:2] == ["compose", "start"]:
    e["parado"] = False
    fin()
if a[:2] == ["compose", "up"]:
    for p in PARTES:
        e["puestos"][p] = e["imagenes"][f"pupitre/{p}:local"]
    e["parado"] = False
    fin(1 if e["puestos"]["portal"] in e["rotas"] else 0)
if a[:2] == ["compose", "run"]:
    if not e["parado"]:
        fin(1, "database is locked")  # el portal en marcha tiene la base en exclusiva
    assert etiqueta == "nueva" and f"pupitre/portal:nueva" in e["imagenes"], "la orden es la de la versión nueva"
    guardar()
    os.execve(os.environ["BINARIO"], [os.environ["BINARIO"], *a[a.index("pupitre") + 1:]], {**os.environ, "VDI_DATOS": str(t / "datos")})
raise SystemExit("orden no esperada: " + " ".join(a))
'''


class Mentira:
    def __init__(self, t):
        self.t = Path(t)
        (self.t / "contenedores").mkdir()
        shutil.copy(RAIZ / "contenedores/actualizar.sh", self.t / "contenedores")
        (self.t / "bin").mkdir()
        (self.t / "bin/docker").write_text(DOCKER)
        (self.t / "bin/docker").chmod(0o755)
        (self.t / "datos").mkdir()
        with closing(sqlite3.connect(self.t / "datos/portal.db")) as db, db:
            db.executescript("PRAGMA journal_mode=WAL; PRAGMA user_version=5; CREATE TABLE personas(id INTEGER PRIMARY KEY, usuario TEXT);"
                             "CREATE TABLE escritorios(id TEXT PRIMARY KEY, nombre TEXT, volumen TEXT, estado TEXT); INSERT INTO personas VALUES(1,'ana')")
        self.escribir(dict(imagenes={f"pupitre/{p}:local": f"{p}-a" for p in ("red", "portal", "entrada")},
                           puestos={p: f"{p}-a" for p in ("red", "portal", "entrada")}, codigo="a", rotas=[], parado=False))

    def escribir(self, e):
        (self.t / "estado.json").write_text(json.dumps(e))

    def estado(self, **cambios):
        e = json.loads((self.t / "estado.json").read_text())
        e.update(cambios)
        self.escribir(e)
        return e

    def sql(self, orden):
        with closing(sqlite3.connect(self.t / "datos/portal.db")) as db, db:
            return db.execute(orden).fetchall()

    def llamar(self, *args, bien=True, dice=""):
        p = subprocess.run(["bash", str(self.t / "contenedores/actualizar.sh"), *args], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, env={**os.environ, "PATH": f"{self.t / 'bin'}:{os.environ['PATH']}",
                                                          "MENTIRA": str(self.t), "BINARIO": BIN})
        sale = p.stdout + p.stderr
        assert (p.returncode == 0) == bien and dice in sale, (args, p.returncode, sale)
        return sale

    def puesta(self):
        return {v.split("-")[1] for v in self.estado()["puestos"].values()}


def main():
    with tempfile.TemporaryDirectory() as t:
        m = Mentira(t)
        m.llamar("volver", "--si", bien=False, dice="No hay una versión de antes")
        m.llamar(dice="Ya está puesta")
        m.estado(codigo="b")

        # Sin sitio para guardar la base: no se cambia nada.
        m.estado(falla="compose run")
        m.llamar(bien=False, dice="No se ha podido guardar")
        assert m.puesta() == {"a"} and not m.estado()["parado"] and not (m.t / ".actualizando").exists()

        # Cortado al levantar: repetir la orden no toma la nueva por la de antes.
        m.estado(falla="compose up")
        m.llamar(bien=False)
        m.estado(falla="", puestos={p: f"{p}-b" for p in ("red", "portal", "entrada")})
        m.llamar(dice="Hecho")
        assert m.puesta() == {"b"} and m.estado()["imagenes"]["pupitre/portal:anterior"] == "portal-a"

        # Volver y deshacer. Lo hecho después se conserva.
        m.sql("CREATE TABLE guias(id TEXT PRIMARY KEY)")
        m.sql("INSERT INTO guias VALUES('g')")
        m.sql("INSERT INTO personas VALUES(2,'eva')")
        m.llamar("volver", bien=False, dice="No se ha cambiado nada")
        m.llamar("volver", "--si", dice="Puesta la versión de antes")
        assert m.puesta() == {"a"} and m.sql("SELECT COUNT(*) FROM personas") == [(2,)]
        assert m.sql("SELECT * FROM apartado_guias") == [("g",)]
        m.llamar("volver", "--si", dice="Puesta la versión de antes")
        m.llamar("deshacer", "--si", dice="Puesta otra vez la versión nueva")
        assert m.puesta() == {"b"} and m.sql("SELECT * FROM guias") == [("g",)]

        # La de antes no arranca: se deja la de ahora, con su base.
        m.estado(rotas=["portal-a"])
        m.llamar("volver", "--si", bien=False, dice="Se deja la de ahora")
        assert m.puesta() == {"b"} and m.sql("SELECT * FROM guias") == [("g",)]

        # La nueva no arranca al actualizar: vuelve sola la de antes.
        m.estado(rotas=["portal-c"], codigo="c")
        m.llamar(bien=False, dice="La versión nueva no arranca")
        assert m.puesta() == {"b"} and not (m.t / ".actualizando").exists()
        assert m.sql("SELECT COUNT(*) FROM personas") == [(2,)]
    print("bien")


main()
