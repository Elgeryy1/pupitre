"""Poner al día bases anteriores: el esquema que usa Rust sale de Python y el resultado es el mismo. «--generar» reescribe esquema.json."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import re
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
# Las tablas que solo tiene Rust no salen de Python.
PROPIAS = tuple(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\(", (RAIZ / "rust/src/bin/pupitre/escritura/propias.sql").read_text("utf-8"))) + ("paradas", "red_cortes", "prevision_disco", "avisos_solos")   # las crea cada parte, como en solo_base.py
# Y los índices y disparadores de ese archivo, que no tienen por qué llamarse como una de sus tablas.
SUELTOS = tuple(re.findall(r"^CREATE (?:UNIQUE )?(?:INDEX|TRIGGER) IF NOT EXISTS (\w+)", (RAIZ / "rust/src/bin/pupitre/escritura/propias.sql").read_text("utf-8"), re.M))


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
        objetos = [o for o in objetos if o[1] not in PROPIAS and not any(o[1].startswith(p + "_") for p in PROPIAS) and not (o[0] in ("index", "trigger") and o[1] in SUELTOS)]
        columnas = {n: sorted(f[1:] for f in db.execute(f"PRAGMA table_info({n})")) for t, n, _ in objetos if t == "table"}
        # Todas las tablas y por nombre de columna: el orden puede no ser el mismo.
        filas = {t: db.execute(f"SELECT {','.join(sorted(f[0] for f in columnas[t]))} FROM {t}").fetchall() for t in columnas}
        # Esto lo pone el portal al abrir, no la puesta al día: Python lo hace en «abrir», que aquí no se llama.
        filas["plazos"] = filas["bienvenidas"] = []
        filas["ajustes"] = [f for f in filas["ajustes"] if f[0] not in ("bienvenida_desde", "conmutador")]
        claves = {n: db.execute(f"PRAGMA foreign_key_list({n})").fetchall() for n in columnas}
        return objetos, columnas, claves, {t: sorted(map(str, x)) for t, x in filas.items()}, db.execute("PRAGMA user_version").fetchone()


def llenar(db):
    """Dos filas inventadas en cada tabla, para ver que al ponerla al día no se pierde ni cambia nada distinto que en Python."""
    db.execute("PRAGMA foreign_keys=OFF")
    for tabla, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'nodo%' ORDER BY rowid").fetchall():
        columnas = db.execute(f"PRAGMA table_info({tabla})").fetchall()
        ajenas = {f[3]: (f[2], f[4]) for f in db.execute(f"PRAGMA foreign_key_list({tabla})")}
        for n in (1, 2):
            valores = []
            for _, nombre, tipo, obliga, defecto, clave in columnas:
                lista = re.search(rf"CHECK\s*\(\s*{nombre}\s+IN\s*\(([^)]*)\)", sql)
                if nombre in ajenas:          # apunta a una fila que existe: Python lo comprueba
                    otra, suya = ajenas[nombre]
                    suya = suya or "id"
                    hay = db.execute(f"SELECT {suya} FROM {otra} ORDER BY 1").fetchall()
                    valores.append(hay[(n - 1) % len(hay)][0] if hay else None)
                elif nombre == "borrando":     # a medio eliminar, el arranque lo terminaría de borrar
                    valores.append(0)
                elif lista:
                    opciones = [x.strip().strip("'") for x in lista[1].split(",")]
                    valores.append(opciones[(n - 1) % len(opciones)])
                elif "INT" in tipo.upper():
                    valores.append(n)
                elif "REAL" in tipo.upper():
                    valores.append(n * 1.5)
                else:
                    valores.append(f"{nombre}{n}")
            db.execute(f"INSERT OR IGNORE INTO {tabla} VALUES({','.join('?' * len(valores))})", valores)
    db.commit()


def vieja(ruta):
    with closing(sqlite3.connect(ruta)) as db:
        db.executescript((RAIZ / "pruebas/esquema_primero.sql").read_text("utf-8"))
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(f"PRAGMA application_id={MARCA}")
        llenar(db)
        # Lo de fábrica, dado por sembrado: aquí se compara la puesta al día, no lo que se añade al abrir.
        db.execute("CREATE TABLE IF NOT EXISTS ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO ajustes VALUES('fabrica_compartida','true'),('reservas_sembradas','true')")
        db.commit()


async def abrir_rust(datos):
    """Arranca el portal y devuelve (ha arrancado, lo que ha dicho)."""
    p = await asyncio.create_subprocess_exec(sys.argv[1], env={**os.environ, "VDI_PRUEBA_HISTORIAL_MS": "0", "VDI_PUERTO": "0", "VDI_ESCUCHA": "127.0.0.1", "VDI_DATOS": str(datos), "PUPITRE_MODO": "solo"},
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode()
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
                assert x == y, {k: (sorted(set(x[k])-set(y[k]))[:2], sorted(set(y[k])-set(x[k]))[:2], len(x[k]), len(y[k])) for k in x if x[k] != y[k]} if isinstance(x, dict) else (x, y)
        # Una base más nueva no se toca
        with closing(sqlite3.connect(t / "rust/portal.db")) as db:
            db.execute("PRAGMA user_version=99")
        antes = forma(t / "rust/portal.db")
        ok, dicho = await abrir_rust(t / "rust")
        assert not ok and "más nueva" in dicho, dicho
        assert forma(t / "rust/portal.db") == antes
    print("bases anteriores puestas al día como en Python")


asyncio.run(main())
