"""Escribe el esquema y las filas de una base recién creada por Python. Ver la primera línea de puesta.sql."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

from solo_base import Falso, web

falso = Falso()
falso.discos.discard(web.BASE)
with tempfile.TemporaryDirectory() as t:
    web.montar(Path(t), falso)[web.PORTAL].a.db.close()
    with closing(sqlite3.connect(Path(t) / "portal.db")) as db:
        print("-- PYTHONPATH=..:tests python3 tests/generar_puesta.py > src/bin/pupitre/solo/puesta.sql")
        objetos = db.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()
        for tipo, _, sql in objetos:
            if tipo != "trigger":
                print(sql + ";")
        for tipo, nombre, _ in objetos:
            if tipo == "table":
                for fila in db.execute(f"SELECT * FROM {nombre}"):
                    valores = ",".join(db.execute("SELECT " + ",".join(["quote(?)"] * len(fila)), fila).fetchone())
                    print(f"INSERT INTO {nombre} VALUES({valores});")
        for tipo, _, sql in objetos:
            if tipo == "trigger":
                print(sql + ";")
