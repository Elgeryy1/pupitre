"""Una baja pendiente también se lleva los escritorios a medio encender o apagar, como en Python."""
import asyncio
from contextlib import closing
import sqlite3

from solo_base import portales, rust

ESTADOS=("arrancando","apagando","listo")


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','vdi-base','lista',0)")
    # 3 está de baja. 4 no, y conserva los suyos en los mismos estados.
    for dueno in (3,4):
        for estado in ESTADOS:
            i=f"{estado}{dueno}"
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,'base',?,?,1024,1,'aislada',?,0)",i,i,dueno,i,"vdi-"+i,estado)
    a.hacer("UPDATE personas SET activa=0 WHERE id=3")
    a.hacer("INSERT INTO bajas(tipo,clave,quien) VALUES('persona','3',1)")


async def prueba():
    async with portales() as (a,_,datos,_):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            class A:
                hacer=staticmethod(lambda sql,*x: db.execute(sql,x))
            preparar(A)
            db.commit()
        async with rust(datos):
            pass
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            filas=db.execute("SELECT id,estado FROM escritorios ORDER BY id").fetchall()
            assert filas==sorted((f"{e}4",e) for e in ESTADOS),filas
            assert db.execute("SELECT 1 FROM personas WHERE id=3").fetchone() is None
            assert db.execute("SELECT * FROM bajas").fetchall()==[]
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


asyncio.run(prueba())
