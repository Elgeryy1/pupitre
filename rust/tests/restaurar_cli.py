"""Prueba de paridad de `pupitre copias restaurar` frente a `python -m vdi.copias restaurar` (sin libvirt ni KVM)."""

import fcntl
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from compression import zstd

RAIZ = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))


def binario_pupitre():
    env = os.environ.get("PUPITRE_BIN")
    if env:
        return pathlib.Path(env)
    return RAIZ / "rust" / "target" / "debug" / "pupitre"


def escribir_zst(carpeta: pathlib.Path, nombre: str, contenido: bytes) -> dict:
    comprimido = zstd.compress(contenido)
    (carpeta / nombre).write_bytes(comprimido)
    return {
        "archivo": nombre,
        "bytes": len(comprimido),
        "sha256": hashlib.sha256(comprimido).hexdigest(),
        "largo": len(contenido),
        "sha256_dentro": hashlib.sha256(contenido).hexdigest(),
    }


def crear_copia(base: pathlib.Path, nombre: str, disco: bytes) -> pathlib.Path:
    d = base / nombre
    d.mkdir(parents=True, exist_ok=True)
    f_base = escribir_zst(d, "base.db.zst", b"SQLite format 3\x00")
    f_datos = escribir_zst(d, "datos.tar.zst", b"\x00" * 1024)
    f_disco = escribir_zst(d, "disco-0.qcow2.zst", disco)
    m = {
        "formato": 1,
        "cuando": 1700000000.0,
        "quien": "admin",
        "prefijo": "vdi",
        "discos": [
            {
                "volumen": "vdi-escritorio-1.qcow2",
                "nombre": "Escritorio 1",
                "como": "escritorio",
                "capacidad": 1024,
                "base": None,
                "sello": "1/1",
                **f_disco,
            }
        ],
        "saltados": [],
        "escritorios": [],
        "base": f_base,
        "datos": f_datos,
    }
    canon = json.dumps(m, sort_keys=True, ensure_ascii=True).encode()
    m["firma"] = hashlib.sha256(canon).hexdigest()
    (d / "manifiesto.json").write_text(json.dumps(m, sort_keys=True, ensure_ascii=False))
    return d


def correr(cmd, datos: pathlib.Path, prefijo: str = "vdi"):
    env = {**os.environ, "VDI_DATOS": str(datos), "VDI_PREFIJO": prefijo}
    return subprocess.run(cmd, cwd=RAIZ, env=env, text=True, capture_output=True, timeout=15)


class RestaurarCliParidad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin = binario_pupitre()
        if not cls.bin.exists():
            raise unittest.SkipTest(f"No existe el binario {cls.bin}")

    def test_bloqueo_en_uso(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = pathlib.Path(tmp)
            copia = crear_copia(carpeta, "copia-20260101-100000", b"uno" * 100)
            datos = carpeta / "datos"
            datos.mkdir()
            with open(datos / ".en-uso", "w") as llave:
                fcntl.flock(llave, fcntl.LOCK_EX | fcntl.LOCK_NB)
                py = correr([sys.executable, "-m", "vdi.copias", "restaurar", str(copia)], datos)
                rs = correr([str(self.bin), "copias", "restaurar", str(copia)], datos)

            esperado = "El portal está en marcha con esos datos. Páralo antes."
            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertEqual(py.stderr.strip(), esperado)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())

    def test_portal_db_con_cuentas(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = pathlib.Path(tmp)
            copia = crear_copia(carpeta, "copia-20260102-110000", b"dos" * 100)
            datos = carpeta / "datos"
            datos.mkdir()
            with sqlite3.connect(datos / "portal.db") as db:
                db.execute("CREATE TABLE personas (id INTEGER PRIMARY KEY, usuario TEXT)")
                db.execute("INSERT INTO personas (usuario) VALUES ('admin')")
                db.commit()

            py = correr([sys.executable, "-m", "vdi.copias", "restaurar", str(copia)], datos)
            rs = correr([str(self.bin), "copias", "restaurar", str(copia)], datos)

            esperado = f"En {datos} ya hay un portal con cuentas. Restaura en una instancia vacía."
            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertEqual(py.stderr.strip(), esperado)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())

    def test_copia_danada(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = pathlib.Path(tmp)
            copia = crear_copia(carpeta, "copia-20260103-120000", b"tres" * 100)
            datos = carpeta / "datos"
            datos.mkdir()
            (copia / "disco-0.qcow2.zst").write_bytes(b"corrupto")

            py = correr([sys.executable, "-m", "vdi.copias", "restaurar", str(copia)], datos)
            rs = correr([str(self.bin), "copias", "restaurar", str(copia)], datos)

            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertTrue(py.stderr.strip().startswith("La copia está dañada: "), py.stderr)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())


if __name__ == "__main__":
    unittest.main()
