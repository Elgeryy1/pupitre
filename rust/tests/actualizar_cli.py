"""Prueba de paridad de `pupitre actualizar` frente a `python -m vdi.actualizar`."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

RAIZ = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))


def binario_pupitre():
    env = os.environ.get("PUPITRE_BIN")
    if env:
        return pathlib.Path(env)
    return RAIZ / "rust" / "target" / "debug" / "pupitre"


def correr(cmd, env=None):
    return subprocess.run(cmd, cwd=RAIZ, env=env, text=True, capture_output=True, timeout=30)


def preparar_instalacion(raiz: pathlib.Path):
    portal = raiz / "portal"
    (portal / "vdi").mkdir(parents=True)
    (portal / "vdi" / "__main__.py").write_text("", encoding="utf-8")
    (portal / "vdi" / "version.py").write_text(
        'VERSION = "1.2.0"\nESQUEMA = 12\nFECHA = "2026-12-23"\n',
        encoding="utf-8",
    )
    versiones = raiz / "versiones"
    g1 = versiones / "20260101-100000-1.0.0"
    g2 = versiones / "20260102-120000-1.1.0"
    for g, ver, esq, hasta in (
        (g1, "1.0.0", 10, 1700000000.0),
        (g2, "1.1.0", 11, 1700100000.0),
    ):
        (g / "portal" / "vdi").mkdir(parents=True)
        (g / "portal" / "vdi" / "__main__.py").write_text("", encoding="utf-8")
        (g / "ficha.json").write_text(
            json.dumps({"version": ver, "esquema": esq, "hasta": hasta}),
            encoding="utf-8",
        )
    historial = [
        {
            "cuando": 1700000000.0 + i * 3600,
            "de": f"1.{i}.0",
            "a": f"1.{i + 1}.0",
            "bien": i != 2,
            "motivo": "No arranca." if i == 2 else "",
        }
        for i in range(7)
    ]
    (versiones / "historial.json").write_text(json.dumps(historial), encoding="utf-8")


class ActualizarCliParidad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin = binario_pupitre()
        if not cls.bin.exists():
            raise unittest.SkipTest(f"No existe el binario {cls.bin}")

    def test_lista_paridad(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = pathlib.Path(tmp)
            preparar_instalacion(raiz)

            py = correr([sys.executable, "-m", "vdi.actualizar", "--lista", "--carpeta", str(raiz)])
            rs = correr([str(self.bin), "actualizar", "--lista", "--carpeta", str(raiz)])
            self.assertEqual(py.returncode, 0, py.stderr)
            self.assertEqual(rs.returncode, 0, rs.stderr)
            self.assertEqual(rs.stdout, py.stdout)

    def test_ayuda_y_errores_de_uso(self):
        casos = (
            ["--ayuda"],
            ["-h"],
            ["--desconocida"],
            ["uno", "dos"],
            ["--carpeta"],
            ["--servicio"],
        )
        for args in casos:
            py = correr([sys.executable, "-m", "vdi.actualizar", *args])
            rs = correr([str(self.bin), "actualizar", *args])
            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())

    def test_carpeta_sin_instalacion(self):
        with tempfile.TemporaryDirectory() as tmp:
            py = correr([sys.executable, "-m", "vdi.actualizar", "--lista", "--carpeta", tmp])
            rs = correr([str(self.bin), "actualizar", "--lista", "--carpeta", tmp])
            self.assertNotEqual(py.returncode, 0)
            self.assertNotEqual(rs.returncode, 0)
            self.assertEqual(rs.stderr.strip(), py.stderr.strip())


if __name__ == "__main__":
    unittest.main()
