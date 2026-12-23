"""Bajas, traslado de escritorios y reintento tras fallar la retirada de una cuenta."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust


def datos_base(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','base','lista',0,4)")
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.crear_persona("ajena","Ajena","A","alumno",categoria="otra",cifrada="externa$$")
    a.crear_persona("eva","Eva","B","alumno",cifrada="externa$$")
    a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) VALUES('Aula','grupo',4,'general','prueba',0),('Personal','personal',4,'general','prueba2',0)")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/B',?)",'{"escritorios":1}')
    a.hacer("INSERT INTO cuotas VALUES('persona','4',?)",'{"cpu":2}')
    a.hacer("INSERT INTO secundarios VALUES(4,'Taller')")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Clase',4,'general',1)")


def escritorios(a):
    datos_base(a)
    for i in ("e","f"):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue) VALUES(?,?,4,4,'base',?,?,1024,1,'aislada','listo',0,'d')",i,i,i,"vdi-"+i)
        a.hacer("INSERT INTO enlaces VALUES(?,?,0,NULL,1)",i,i)
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) VALUES(?,?,4,'alumno','Alumno','alumno','A','general',1024,1,1,1)",i,i)


async def trasladar(cliente):
    async with portales(escritorios) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(id,d,cod,rol="gestor"):
                await igual(cliente,original,base,sesiones,rol,"POST",f"personas/{id}/borrar",d,cod)
            await post(4,{},403,"docente")
            await post(5,{},404)
            await post(2,{},409)
            await post(4,{},409)
            for x in (4,5,True,"6",99):
                await post(4,dict(destino=x),400)
            await post(4,dict(destino=6),409)
            await post(4,dict(destino=1),202,"admin")
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=401)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT * FROM bajas").fetchall()==[]
            assert registro(db)==registro(a.db)
            for sql in ("SELECT id,dueno,creador,despliegue,estado FROM escritorios ORDER BY id",
                        "SELECT id,dueno FROM plantillas","SELECT id,dueno FROM redes","SELECT id,dueno FROM despliegues",
                        "SELECT persona,escritorio,abierto FROM usos ORDER BY n","SELECT id FROM personas ORDER BY id",
                        "SELECT * FROM secundarios","SELECT * FROM enlaces","SELECT * FROM cuotas"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


async def eliminar(cliente,ruta,d,cod):
    async with portales(escritorios) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            async with cliente.post(base+"/api/"+ruta,headers=h,json=d) as r:
                assert r.status==cod,(ruta,r.status,await r.text())
                res=await r.json()
                if "hechos" in res:
                    assert res["hechos"]==1,res
        async with rust(datos):
            pass
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT * FROM bajas").fetchall()
            assert db.execute("SELECT id FROM personas ORDER BY id").fetchall()==[(1,),(2,),(3,),(5,),(6,)]
            assert not db.execute("SELECT 1 FROM escritorios").fetchall()
            assert db.execute("SELECT dueno FROM plantillas WHERE id='base'").fetchone()==(2,)
            assert db.execute("SELECT dueno FROM redes").fetchall()==[(2,)]
            if ruta.startswith("grupos/"):
                assert db.execute("SELECT grupo FROM personas WHERE id=2").fetchone()==(("" if ruta.endswith("borrar") else "A"),)
                assert db.execute("SELECT COUNT(*) FROM grupos WHERE nombre='A'").fetchone()==(int(ruta.endswith("vaciar")),)
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


async def fallo(cliente):
    async with portales(escritorios) as (_,_,datos,sesiones):
        ruta=datos/"portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE UPDATE OF dueno ON escritorios WHEN OLD.id='f' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}
            async with cliente.post(base+"/api/personas/4/borrar",headers=h,json=dict(destino=1)) as r:
                assert r.status==500
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT dueno FROM escritorios").fetchall()==[(4,),(4,)]
            assert db.execute("SELECT COUNT(*) FROM enlaces").fetchone()==(2,)
            assert not db.execute("SELECT * FROM bajas").fetchall()
            db.executescript("DROP TRIGGER rechazo; CREATE TRIGGER rechazo BEFORE DELETE ON personas BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h["Origin"]=base
            async with cliente.post(base+"/api/personas/4/borrar",headers=h,json=dict(escritorios=True)) as r:
                assert r.status==202
            async with cliente.get(base+"/api/cuota",headers={"Cookie":"vdi_sesion="+sesiones["alumno"]}) as r:
                assert r.status==401
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT activa FROM personas WHERE id=4").fetchone()==(0,)
            assert db.execute("SELECT aviso FROM bajas WHERE clave='4'").fetchone()[0]
            assert db.execute("SELECT dueno FROM plantillas WHERE id='base'").fetchone()==(4,)
            db.execute("DROP TRIGGER rechazo")
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert not db.execute("SELECT id FROM personas WHERE id=4").fetchall()
            assert db.execute("SELECT dueno FROM plantillas WHERE id='base'").fetchone()==(1,)
            assert not db.execute("SELECT * FROM bajas").fetchall()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await trasladar(cliente)
        await eliminar(cliente,"personas/4/borrar",dict(escritorios=True),202)
        await eliminar(cliente,"personas/bloque",dict(ids=[4,4,1,5,2],accion="borrar"),200)
        for accion in ("vaciar","borrar"):
            await eliminar(cliente,"grupos/"+accion,dict(nombre="A",cuentas=True,confirma="A"),202)
        await fallo(cliente)


asyncio.run(principal())
