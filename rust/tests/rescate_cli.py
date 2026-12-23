"""Paridad de `pupitre rescate` con `python -m vdi.rescate` sobre un portal.db temporal."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
from vdi.almacen import Almacen, coincide

SILABA = r"(?:[bdfglmnprstz][aeiou])"
FORMATO_CLAVE = re.compile(rf"^{SILABA}{{3}}-{SILABA}{{3}}-{SILABA}{{3}}(?:[1-9][0-9])$")
MOTIVO = "Contraseña temporal puesta desde el servidor"


def preparar(dir_datos):
    a = Almacen(str(dir_datos / "portal.db"))
    a.crear_persona("admin1", "Admin Uno", "", "admin", "clave-admin-1")
    id2, _ = a.crear_persona("admin2", "Admin Dos", "", "admin", "clave-admin-2")
    a.hacer("UPDATE personas SET activa=0 WHERE id=?", id2)
    a.crear_persona("docente1", "Docente Uno", "", "docente", "clave-docente-1")
    a.abrir_sesion(id2)
    a.db.close()


def correr(cmd, dir_datos):
    env = {**os.environ, "VDI_DATOS": str(dir_datos)}
    return subprocess.run(cmd, cwd=RAIZ, env=env, text=True, capture_output=True, timeout=15)


def estado_admin(dir_datos, usuario):
    a = Almacen(str(dir_datos / "portal.db"))
    p = a.uno("SELECT * FROM personas WHERE usuario=?", usuario)
    sesiones = a.todos("SELECT * FROM sesiones WHERE persona=?", p["id"])
    registro = a.todos("SELECT quien, que, persona, rol, categoria FROM registro")
    a.db.close()
    return p, sesiones, registro


def main():
    binario = os.path.abspath(sys.argv[1])
    py = [sys.executable, "-m", "vdi.rescate"]
    rs = [binario, "rescate"]

    with tempfile.TemporaryDirectory() as tmp:
        d_py = Path(tmp) / "py"
        d_rs = Path(tmp) / "rs"
        vacia = Path(tmp) / "vacia"
        d_py.mkdir()
        d_rs.mkdir()
        vacia.mkdir()
        preparar(d_py)
        preparar(d_rs)

        # Casos denegados: sin args, demasiados args, portal.db ausente
        for args, carpeta in (([], d_py), (["a", "b"], d_py), (["admin1"], vacia)):
            r_py = correr(py + args, carpeta)
            r_rs = correr(rs + args, carpeta)
            assert r_py.returncode != 0 and r_rs.returncode != 0
            assert "Uso: VDI_DATOS=<carpeta de datos>" in r_py.stderr
            assert "Uso: VDI_DATOS=<carpeta de datos>" in r_rs.stderr

        # Casos denegados: no admin e inexistente
        for usuario in ("docente1", "inexistente"):
            r_py = correr(py + [usuario], d_py)
            r_rs = correr(rs + [usuario], d_rs)
            assert r_py.returncode != 0 and r_rs.returncode != 0
            esperado = "No hay ninguna cuenta de administración con ese usuario. Las que hay: admin1, admin2"
            assert esperado in r_py.stderr, r_py.stderr
            assert esperado in r_rs.stderr, r_rs.stderr

        # Caso permitido: admin inactivo con sesión previa
        r_py = correr(py + ["admin2"], d_py)
        r_rs = correr(rs + ["admin2"], d_rs)
        assert r_py.returncode == 0, r_py.stderr
        assert r_rs.returncode == 0, r_rs.stderr

        prefijo = "Contraseña temporal: "
        assert r_py.stdout.startswith(prefijo), r_py.stdout
        assert r_rs.stdout.startswith(prefijo), r_rs.stdout
        clave_py = r_py.stdout.removeprefix(prefijo).strip()
        clave_rs = r_rs.stdout.removeprefix(prefijo).strip()
        assert FORMATO_CLAVE.fullmatch(clave_py), clave_py
        assert FORMATO_CLAVE.fullmatch(clave_rs), clave_rs

        p_py, s_py, reg_py = estado_admin(d_py, "admin2")
        p_rs, s_rs, reg_rs = estado_admin(d_rs, "admin2")
        assert coincide(clave_py, p_py["clave"])
        assert coincide(clave_rs, p_rs["clave"])
        for p, s, reg in ((p_py, s_py, reg_py), (p_rs, s_rs, reg_rs)):
            assert p["cambiar"] == 1
            assert p["activa"] == 1
            assert p["clave_desde"] is not None
            assert s == []
            assert reg == [{
                "quien": "admin2",
                "que": MOTIVO,
                "persona": p["id"],
                "rol": "admin",
                "categoria": p["categoria"],
            }]


if __name__ == "__main__":
    main()
