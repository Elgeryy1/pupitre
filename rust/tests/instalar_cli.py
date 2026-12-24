"""`pupitre instalar`: las órdenes que hoy dan a Python `instalar.sh` y `desinstalar.sh`. Solo usa `test:///default`, en la memoria de cada proceso."""
import contextlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vdi import web

binario = sys.argv[1]
base = {k: v for k, v in os.environ.items() if not k.startswith(("VDI_", "PUPITRE_"))}
RUST = Path(__file__).resolve().parents[1]


def pide(*args, uri="test:///default"):
    r = subprocess.run([binario, "instalar", *map(str, args)], env=base | ({"PUPITRE_LIBVIRT": uri} if uri else {}), capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


# El nombre es el que da de alta Python al arrancar.
assert f'"{web.BASE}"' in (RUST / "src/bin/pupitre/motor/instalar.rs").read_text()
for mal in ((), ("otra",), ("plantilla",), ("preparar", "algo"), ("olvidar-tpm", "vdi")):
    cod, sale, error = pide(*mal)
    assert cod == 1 and not sale and error.startswith("Uso:"), (mal, cod, sale, error)
# Sin decir a qué libvirt, no se elige uno.
with tempfile.TemporaryDirectory(prefix="pupitre-instalar-") as t:
    t = Path(t)
    disco = t / "p.qcow2"
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", disco, "20G"], check=True)
    for o in (("preparar",), ("plantilla", disco), ("firmware",)):
        cod, sale, error = pide(*o, uri=None)
        assert cod == 1 and not sale and "PUPITRE_LIBVIRT" in error, (o, cod, sale, error)
    # Este controlador no sube discos: tiene que fallar y decirlo.
    cod, sale, error = pide("plantilla", disco)
    assert cod == 1 and not sale and error, (cod, sale, error)
    # El firmware con logotipo no se puede guardar aquí: avisa y da el de Ubuntu.
    cod, sale, error = pide("firmware")
    assert cod == 0 and sale.startswith("UEFI: ") and len(sale.split()) == 3 and error, (cod, sale, error)
    # Sin nada que olvidar no hace falta libvirt, y la base ni se crea ni cambia.
    falta = t / "falta.db"
    assert pide("olvidar-tpm", "vdi", falta, uri=None) == (0, "", "") and not falta.exists()
    bd = t / "portal.db"
    with contextlib.closing(sqlite3.connect(bd)) as c:
        c.executescript("CREATE TABLE escritorios(uuid,tpm); CREATE TABLE tpm_sobrantes(uuid);")
        c.commit()
        antes = bd.read_bytes()
        assert pide("olvidar-tpm", "vdi", bd, uri=None) == (0, "", "")
        c.execute("INSERT INTO tpm_sobrantes VALUES('no-es-un-uuid')")
        c.commit()
        cod, sale, error = pide("olvidar-tpm", "vdi", bd)
        assert cod == 1 and not sale and "no-es-un-uuid" in error, (cod, sale, error)
        c.execute("DELETE FROM tpm_sobrantes")
        c.commit()
    assert len(bd.read_bytes()) == len(antes)
print("instalar: bien")
