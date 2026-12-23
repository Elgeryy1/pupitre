"""Bajas interrumpidas en una copia marcada, sin discos del servidor."""
import asyncio
from contextlib import closing
import sqlite3

from solo_base import portales, rust


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','vdi-base','lista',0)")
    for i,disco,estado in (("e","vdi-uno","borrando"),("f","vdi-dos","listo"),("g","vdi-base","borrando"),("h","vdi-dos","borrando"),("i","otra-copia","borrando")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,4,'base',?,?,1024,1,'aislada',?,0)",i,i,i,disco,estado)
    a.hacer("UPDATE escritorios SET disco2='segundo',nvram='nv',tpm=1 WHERE id='e'")
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('p','e','Prueba','punto',1,'manual')")
    a.hacer("INSERT INTO enlaces VALUES('e','prueba',0,NULL,1)")
    a.hacer("INSERT INTO web_compartida VALUES('e',80,1,1)")
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('e','r')")
    a.hacer("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(4,'e',1)")
    a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','r','Aula',4,'general','escritorio','e',1,4000000000,4000000060,1,0)")


async def prueba():
    async with portales(preparar) as (_,_,datos,_):
        ruta=datos/"portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE DELETE ON escritorios BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT COUNT(*) FROM escritorios").fetchone()==(5,)
            for tabla in ("puntos","enlaces","web_compartida","usa","ayudas","reservas"):
                assert db.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()==(1,),tabla
            for tabla in ("sobrantes","recados","tpm_sobrantes"):
                assert db.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()==(0,),tabla
            db.execute("DROP TRIGGER rechazo")
        for _ in range(2):
            async with rust(datos):
                pass
            with closing(sqlite3.connect(ruta)) as db:
                filas=db.execute("SELECT id,estado,aviso FROM escritorios ORDER BY id").fetchall()
                assert [r[0] for r in filas]==["f","g","h","i"],filas
                assert filas[0][1]=="listo" and all(r[2] for r in filas[1:])
                assert db.execute("SELECT volumen FROM plantillas WHERE id='base'").fetchone()==("vdi-base",)
                assert db.execute("SELECT volumen FROM sobrantes ORDER BY volumen").fetchall()==[("nv",),("punto",),("segundo",)]
                assert db.execute("SELECT uuid FROM tpm_sobrantes").fetchall()==[("e",)]
                assert db.execute("SELECT COUNT(*) FROM recados").fetchone()==(1,)
                for tabla in ("puntos","enlaces","web_compartida","usa","ayudas","reservas"):
                    assert db.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()==(0,),tabla
                assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


asyncio.run(prueba())
