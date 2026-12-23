"""Permisos, herencia de cuotas y cierre selectivo de sesiones."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("UPDATE personas SET clave='local',cambiar=0 WHERE id=4")
    a.crear_persona("ajena","Ajena","A","alumno",categoria="otra",cifrada="local")
    a.crear_persona("externa","Externa","A","alumno",cifrada="externa$$")
    a.crear_persona("temporal","Temporal","B","alumno",cifrada="local")
    a.hacer("UPDATE personas SET cambiar=1 WHERE id=7")
    a.abrir_sesion(7)


async def prueba(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(ruta,d,estado=200,rol="gestor"):
                return await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,estado)
            for amb,clave,rol,cod in [
                ("persona",4,"docente",403),("persona",5,"gestor",404),
                ("persona",2,"gestor",404),("grupo","otra/A","gestor",404),
                ("grupo","general/Z","gestor",404),("categoria","general","gestor",403),
                ("rol","admin","admin",400),("rol","alumno","admin",200),
                ("categoria","general","admin",200),("grupo","general/A","gestor",200),
                ("persona","0004","gestor",200)]:
                await post("cuotas",dict(ambito=amb,clave=clave,cuota=dict(cpu=8,temporales=None)),cod,rol)
            grupo=dict(ambito="grupo",clave="general/A")
            await post("cuotas",dict(**grupo,cuota=dict(cpu=5),limite=dict(personas=10000)))
            for limite in (None,dict(personas=True),dict(personas=10001),dict(en_despliegue=1)):
                await post("cuotas",dict(**grupo,cuota={},limite=limite),400)
            for cuota in ([],dict(cpu=-1),dict(cpu=1.5),dict(ram=4194305),dict(personas=0)):
                await post("cuotas",dict(**grupo,cuota=cuota),400)
            await post("cuotas",dict(ambito="persona",clave=4,cuota={}))
            for ruta in ("cuota","cuotas?ambito=persona&clave=4","cuotas?ambito=grupo&clave=general/A"):
                await igual(cliente,original,base,sesiones,"alumno" if ruta=="cuota" else "gestor","GET",ruta,estado=200)
            for d in ({},dict(a="personas",ids=None),dict(a="personas",ids=[4]*501)):
                await post("personas/claves",d,400)
            await post("personas/claves",dict(a="todos"),403,"alumno")
            await post("personas/claves",dict(a="categoria",categoria="otra"),404)
            await post("personas/claves",dict(a="grupo",nombre="Z"),404)
            r=await post("personas/claves",dict(a="grupo",nombre="A"),200,"docente")
            assert r==dict(hechos=1,externas=1)
            await post("personas/claves",dict(a="personas",ids=[4,4,True,"6",5],no=True,ya=True))
            await post("personas/2/sesiones",{},409)
            await post("personas/5/sesiones",{},404)
            await post("personas/4/sesiones",{},200,"docente")
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=401)
            await post("personas/claves",dict(a="categoria",categoria="general",ya=True))
            await post("personas/claves",dict(a="todos"),200,"admin")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            def cuotas(bd):
                return {(a,c):json.loads(v) for a,c,v in bd.execute("SELECT * FROM cuotas")}
            assert cuotas(db)==cuotas(a.db)
            for sql in ("SELECT id,motivo_clave FROM personas ORDER BY id","SELECT persona FROM sesiones ORDER BY persona"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)]
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"admin","GET","cuotas?ambito=grupo&clave=general/A",estado=200)


async def fallo(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            for ruta,d in [("personas/claves",dict(a="todos",ya=True)),("personas/4/sesiones",{}),
                           ("cuotas",dict(ambito="grupo",clave="general/A",cuota=dict(cpu=1),limite=dict(personas=1)))]:
                async with cliente.post(base+"/api/"+ruta,headers=h,json=d) as r:
                    assert r.status==500
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=200)
            await igual(cliente,original,base,sesiones,"gestor","GET","cuotas?ambito=grupo&clave=general/A",estado=200)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT id FROM personas WHERE motivo_clave='pedida'").fetchall()
            assert registro(db)==registro(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
        await fallo(cliente)


asyncio.run(principal())
