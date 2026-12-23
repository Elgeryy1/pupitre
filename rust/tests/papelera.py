"""Bajas directas, plazos, visibilidad y reanudación de la papelera."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.crear_persona("ajena","Ajena","B","alumno",categoria="otra",cifrada="externa$$")
    a.crear_persona("libre","Libre","A","alumno",cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,2)")
    for i,dueno,creador in (("e",4,4),("f",4,2),("g",5,5)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','apagado',0)",i,i,dueno,creador,i,"vdi-"+i)


def lote(a):
    preparar(a)
    a.hacer("UPDATE plantillas SET estado='papelera' WHERE id='base'")
    a.hacer("UPDATE escritorios SET estado='papelera'")
    for n,i in enumerate(("base","e","f","g"),1):
        a.hacer("INSERT INTO papelera VALUES(?,?,?,?,?,?,?,1,4000000000,?)",n,"plantilla" if n==1 else "escritorio",i,i,[2,4,4,5][n-1],4 if n==2 else 2,"Prueba","base" if n in (2,3) else "")


async def comparar(cliente,preparar):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol,m,r,d=None,cod=200):
                return await igual(cliente,original,base,sesiones,rol,m,r,d,cod)
            if preparar is lote:
                for rol,n in (("admin",4),("alumno",1),("gestor",3),("docente",0)):
                    assert len(await pedir(rol,"GET","papelera"))==n
                await pedir("alumno","DELETE","papelera/3",cod=404)
                await pedir("gestor","DELETE","papelera/1",cod=409)
                await pedir("gestor","POST","papelera/vaciar",{"ids":[True]},400)
                assert (await pedir("gestor","POST","papelera/vaciar",{"ids":[1,1,4]}))["fallos"]
                await pedir("alumno","POST","papelera/2/restaurar",{},409)
                await pedir("gestor","DELETE","personas/4",cod=409)
                assert (await pedir("gestor","POST","papelera/1/restaurar",{}))["escritorios"]==2
                await pedir("gestor","POST","papelera/2/restaurar",{},404)
                await pedir("admin","POST","papelera/4/restaurar",{})
                assert await pedir("admin","GET","papelera")==[]
            else:
                for rol,i,s in (("docente",6,403),("gestor",2,409),("gestor",5,404),("gestor",4,409),("gestor",6,200),("gestor",6,404)):
                    await pedir(rol,"DELETE",f"personas/{i}",cod=s)
                ruta="almacenaje/ajustes"
                for d in ({"horas":True},{"horas":8761},{"categorias":[]},{"puntos":{}},{"puntos":{"auto":"dia","maximo":21}},{"puntos":{"auto":"dia","maximo":1},"disco_maximo":0}):
                    await pedir("admin","POST",ruta,d,400)
                await pedir("admin","GET",ruta)
                await pedir("admin","POST",ruta,dict(horas=12,categorias=dict(otra=4),disco_maximo=50,puntos=dict(auto="semana",maximo=2)))
                await pedir("gestor","POST",ruta,dict(categorias=dict(otra=1)),404)
                await pedir("gestor","POST",ruta,dict(horas=0,categorias=dict(general=3)))
                for rol in ("admin","gestor"):
                    await pedir(rol,"GET",ruta)
                for rol,i,s in (("alumno","f",403),("docente","e",404),("gestor","g",404),("alumno","e",200)):
                    await pedir(rol,"DELETE","escritorios/"+i,cod=s)
                for _ in range(100):
                    if a.escritorio("e")["estado"]=="papelera":
                        break
                    await asyncio.sleep(.01)
                await pedir("alumno","DELETE","escritorios/e",cod=404)
                h={"Cookie":"vdi_sesion="+sesiones["alumno"]}
                async with cliente.get(base+"/api/papelera",headers=h) as r:
                    x,=await r.json()
                    assert x["nombre"]=="e" and abs(x["caduca"]-x["cuando"]-10800)<.01
                await pedir("alumno","POST","papelera/1/restaurar",{})
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT id,estado FROM escritorios ORDER BY id","SELECT id FROM personas ORDER BY id","SELECT id,estado FROM plantillas","SELECT * FROM papelera"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def reinicio(cliente):
    def caida(a):
        lote(a)
        a.hacer("UPDATE escritorios SET estado='desechando' WHERE id='e'")
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='f'")
        a.hacer("UPDATE papelera SET caduca=? WHERE id=1",time.time()-1)
    async with portales(caida) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}
            async with cliente.get(base+"/api/papelera",headers=h) as r:
                assert [x["id"] for x in await r.json()]==[4,1]
            async with cliente.post(base+"/api/papelera/1/restaurar",headers=h,json={}) as r:
                assert r.status==409
            async with cliente.post(base+"/api/papelera/vaciar",headers=h,json={"ids":[4,4,999]}) as r:
                assert await r.json()=={"n":1,"fallos":[]}
        async with rust(datos):
            pass
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert {x[0] for x in db.execute("SELECT id FROM plantillas")}=={"sin-plantilla","debian13xfce"}
            for tabla in ("escritorios","papelera"):
                assert not db.execute("SELECT * FROM "+tabla).fetchall(),(tabla,db.execute("SELECT * FROM "+tabla).fetchall())
            assert db.execute("SELECT * FROM sobrantes").fetchall()==[("vdi-base",)]


async def definitiva(cliente):
    def inicio(a):
        preparar(a)
        a.ajustar("papelera",dict(horas=0,categorias=dict(otra=5)))
        a.hacer("UPDATE escritorios SET estado='borrando',volumen='ajeno' WHERE id='f'")
    async with portales(inicio) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"gestor","DELETE","escritorios/f",estado=409)
            await igual(cliente,original,base,sesiones,"alumno","DELETE","escritorios/e",estado=200)
            await igual(cliente,original,base,sesiones,"admin","DELETE","escritorios/g",estado=200)
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}
            async with cliente.get(base+"/api/papelera",headers=h) as r:
                x,=await r.json()
                assert x["nombre"]=="g" and x["caduca"]-x["cuando"]==18000
            async with cliente.delete(base+"/api/papelera/"+str(x["id"]),headers=h) as r:
                assert r.status==200
            for _ in range(80):
                async with cliente.get(base+"/api/papelera",headers=h) as r:
                    if await r.json()==[]:
                        break
                await asyncio.sleep(.1)
            else:
                raise AssertionError("No se ha vaciado la papelera")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT id,estado FROM escritorios").fetchall()==[("f","borrando")]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await comparar(cliente,preparar)
        await comparar(cliente,lote)
        await reinicio(cliente)
        await definitiva(cliente)


if __name__=="__main__":
    asyncio.run(principal())
