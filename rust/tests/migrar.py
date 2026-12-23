"""Poner al día bases anteriores: el esquema que usa Rust sale de Python y el resultado es el mismo. «--generar» reescribe esquema.json."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
for k in [k for k in os.environ if k.startswith("VDI_")]:
    del os.environ[k]
from pruebas.test_portal import Falso
from vdi import almacen, web

ARCHIVO = RAIZ / "rust/src/bin/pupitre/escritura/esquema.json"
MARCA = 0x50555054


def montar(datos):
    """Monta el portal de Python y apunta, en orden, lo que hace con las tablas."""
    pasos, ampliar = [{"sql": almacen.ESQUEMA, "columnas": []}], almacen.Almacen.ampliar

    def apuntar(a, esquema, columnas):
        nuevas = [[t, n, *((v, None) if isinstance(v, str) else v)] for t, x in columnas.items() for n, v in x.items()]
        if esquema or nuevas:
            pasos.append({"sql": esquema, "columnas": nuevas})
        ampliar(a, esquema, columnas)

    almacen.Almacen.ampliar = apuntar
    try:
        web.montar(datos, Falso())[web.PORTAL].a.db.close()
    finally:
        almacen.Almacen.ampliar = ampliar
    return json.dumps(pasos, ensure_ascii=False, indent=1) + "\n"


def forma(ruta):
    with closing(sqlite3.connect(ruta)) as db:
        objetos = db.execute("SELECT type,name,CASE type WHEN 'table' THEN '' ELSE sql END FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY 1,2").fetchall()
        columnas = {n: sorted(f[1:] for f in db.execute(f"PRAGMA table_info({n})")) for t, n, _ in objetos if t == "table"}
        filas = {t: db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("personas", "plantillas", "escritorios", "categorias")}
        claves = {n: db.execute(f"PRAGMA foreign_key_list({n})").fetchall() for n in columnas}
        return objetos, columnas, claves, {t: sorted(map(str, x)) for t, x in filas.items()}, db.execute("PRAGMA user_version").fetchone()


def vieja(ruta):
    with closing(sqlite3.connect(ruta)) as db:
        db.executescript((RAIZ / "pruebas/esquema_primero.sql").read_text("utf-8"))
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(f"PRAGMA application_id={MARCA}")


async def abrir_rust(datos):
    """Arranca el portal y devuelve (ha arrancado, lo que ha dicho)."""
    p = await asyncio.create_subprocess_exec(sys.argv[1], env={**os.environ, "VDI_PUERTO": "0", "VDI_ESCUCHA": "127.0.0.1", "VDI_DATOS": str(datos), "PUPITRE_MODO": "solo"},
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    linea = (await asyncio.wait_for(p.stdout.readline(), 20)).decode()
    if linea.startswith("Pupitre en "):
        p.terminate()
        await p.wait()
        return True, linea
    return False, (await asyncio.wait_for(p.communicate(), 20))[1].decode()


async def main():
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        for n in ("nueva", "python", "rust"):
            (t / n).mkdir()
        texto = montar(t / "nueva")
        if "--generar" in sys.argv:
            ARCHIVO.write_text(texto, "utf-8")
            return
        assert ARCHIVO.read_text("utf-8") == texto, "esquema.json no coincide: python3 tests/migrar.py --generar"
        vieja(t / "python/portal.db")
        shutil.copy(t / "python/portal.db", t / "rust/portal.db")
        montar(t / "python")
        for _ in range(2):          # repetir no cambia nada
            ok, dicho = await abrir_rust(t / "rust")
            assert ok, dicho
            a, b = forma(t / "python/portal.db"), forma(t / "rust/portal.db")
            for x, y in zip(a, b):
                assert x == y, (x, y)
        # Una base más nueva no se toca
        with closing(sqlite3.connect(t / "rust/portal.db")) as db:
            db.execute("PRAGMA user_version=99")
        antes = forma(t / "rust/portal.db")
        ok, dicho = await abrir_rust(t / "rust")
        assert not ok and "más nueva" in dicho, dicho
        assert forma(t / "rust/portal.db") == antes
    print("bases anteriores puestas al día como en Python")


asyncio.run(main())
