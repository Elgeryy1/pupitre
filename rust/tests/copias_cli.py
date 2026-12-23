"""Prueba de paridad de `pupitre copias listar|comprobar` frente a `python -m vdi.copias`."""

import hashlib
import json
import os
import pathlib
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


def crear_copia(base: pathlib.Path, nombre: str, disco: bytes, saltados=None) -> pathlib.Path:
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
        "saltados": saltados or [],
        "escritorios": [],
        "base": f_base,
        "datos": f_datos,
    }
    canon = json.dumps(m, sort_keys=True, ensure_ascii=True).encode()
    m["firma"] = hashlib.sha256(canon).hexdigest()
    (d / "manifiesto.json").write_text(json.dumps(m, sort_keys=True, ensure_ascii=False))
    return d


def correr(cmd):
    return subprocess.run(cmd, cwd=RAIZ, text=True, capture_output=True)


class CopiasCliParidad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin = binario_pupitre()
        if not cls.bin.exists():
            raise unittest.SkipTest(f"No existe el binario {cls.bin}")

    def test_listar_paridad(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = pathlib.Path(tmp)
            crear_copia(carpeta, "copia-20260101-100000", b"uno" * 100)
            crear_copia(
                carpeta,
                "copia-20260102-120000",
                b"dos" * 200,
                saltados=[{"volumen": "vdi-x", "nombre": "X", "motivo": "encendido"}],
            )
            (carpeta / "otra-carpeta").mkdir()

            py = correr([sys.executable, "-m", "vdi.copias", "listar", str(carpeta)])
            rs = correr([str(self.bin), "copias", "listar", str(carpeta)])
            self.assertEqual(py.returncode, 0, py.stderr)
            self.assertEqual(rs.returncode, 0, rs.stderr)
            self.assertEqual(rs.stdout, py.stdout)

    def test_comprobar_ok_y_danada(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = pathlib.Path(tmp)
            copia = crear_copia(carpeta, "copia-20260103-090000", b"ok" * 50)

            py = correr([sys.executable, "-m", "vdi.copias", "comprobar", str(copia)])
            rs = correr([str(self.bin), "copias", "comprobar", str(copia)])
            self.assertEqual(py.returncode, 0, py.stderr)
            self.assertEqual(rs.returncode, 0, rs.stderr)
            self.assertEqual(rs.stdout, py.stdout)

            (copia / "disco-0.qcow2.zst").write_bytes(b"corrupto")
            py = correr([sys.executable, "-m", "vdi.copias", "comprobar", str(copia)])
            rs = correr([str(self.bin), "copias", "comprobar", str(copia)])
            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())

    def test_errores_argumentos(self):
        for args in ([], ["listar"], ["otro", "/tmp"]):
            res = correr([str(self.bin), "copias", *args])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Uso: pupitre copias listar <carpeta>", res.stderr)


if __name__ == "__main__":
    unittest.main()
