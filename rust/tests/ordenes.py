"""Órdenes del portal, límites compartidos y última plaza en disputa."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust


class Motor(Falso):
    reset=Falso.reiniciar

    def __init__(self):
        super().__init__()
        for i in ("base","e","f","g"):
            self.nuevo("vdi-"+i)


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET so='linux'")
    a.hacer("UPDATE personas SET activa=0 WHERE id=5")


async def esperar(a,i,estado):
    for _ in range(250):
        if (a.escritorio(i) or {}).get("estado")==estado:
            return
        await asyncio.sleep(.02)
    raise AssertionError((i,estado,a.escritorio(i)))


async def ordenes(cliente):
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(i,accion,s=200,rol="alumno"):
                await igual(cliente,original,base,sesiones,rol,"POST",f"escritorios/{i}/{accion}",{},s)
            await pedir("g","encender",404)
            await pedir("g","encender",409,"admin")
            await pedir("e","reiniciar",409)
            await pedir("e","apagar")
            await pedir("e","encender",404,"docente")
            await pedir("e","encender")
            await esperar(a,"e","listo")
            await pedir("e","encender")
            for accion in ("reiniciar","reset"):
                await pedir("e",accion)
                await esperar(a,"e","listo")
            await pedir("e","apagar")
            await esperar(a,"e","apagado")
            await pedir("f","encender")
            await esperar(a,"f","listo")
            await pedir("f","forzar",rol="gestor")
            await esperar(a,"f","apagado")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT id,estado,encendido IS NULL FROM escritorios ORDER BY id","SELECT escritorio,persona,abierto FROM usos ORDER BY n"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql


async def limites(cliente):
    def preparar_limites(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e'")
    motor=Motor()
    motor.vivos.add("e")
    async with portales(preparar_limites,motor) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            for d in (dict(ambito="persona",clave="4",cuota=dict(marcha=1)),
                      dict(ambito="persona",clave="4",cuota=dict(cpu=1)),
                      dict(ambito="persona",clave="4",cuota=dict(ram=1536)),
                      dict(ambito="persona",clave="4",cuota={}),
                      dict(ambito="grupo",clave="general/A",cuota={},limite=dict(marcha=1)),
                      dict(ambito="grupo",clave="general/A",cuota={},limite={}),
                      dict(ambito="categoria",clave="general",cuota={},limite=dict(cpu=1))):
                await igual(cliente,original,base,sesiones,"admin","POST","cuotas",d,200)
                if d.get("limite") or d["cuota"]:
                    await igual(cliente,original,base,sesiones,"admin","POST","escritorios/f/encender",{},409)


async def licencias(cliente):
    t=int(time.time())
    def crear(a):
        inicio(a)
        a.hacer("INSERT INTO recursos VALUES('lic','Licencia','',1,1,1,0)")
        a.hacer("INSERT INTO usa VALUES('e','lic',0),('f','lic',0)")
        a.hacer("INSERT INTO secundarios VALUES(4,'Taller')")
        for ambito,objeto,desde,hasta in (("grupo","general/Taller",-60,600),("escritorio","e",600,900)):
            a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('serie','lic','Aula',3,'general',?,?,1,?,?,0,0)",ambito,objeto,t+desde,t+hasta)
    async with portales(crear,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for i,s in (("e",200),("f",409)):
                await igual(cliente,original,base,sesiones,"alumno","POST",f"escritorios/{i}/encender",{},s)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            sql="SELECT escritorio,hasta FROM usa ORDER BY escritorio"
            assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)]==[("e",t+900),("f",0)]


async def a_la_vez(cliente):
    def una(a):
        inicio(a)
        a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/A',?)",'{"marcha":1}')
        a.hacer("UPDATE escritorios SET temporal=1 WHERE dueno=4")
    async with portales(una) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(i,accion):
                h={"Cookie":"vdi_sesion="+sesiones["alumno"],"Origin":base}
                async with cliente.post(base+"/api/escritorios/"+i+"/"+accion,headers=h,json={}) as r:
                    return r.status
            res=await asyncio.gather(pedir("e","encender"),pedir("f","encender"))
            assert sorted(res)==[200,409],res
            i="ef"[res.index(200)]
            assert await pedir(i,"apagar")==200
            assert await pedir(i,"encender")==404
            assert await pedir("ef"[res.index(409)],"encender")==200
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT estado FROM escritorios WHERE dueno=4").fetchall()==[("listo",)]
            assert not db.execute("SELECT * FROM papelera").fetchall()


async def plazas(cliente):
    t=int(time.time())
    def crear(a):
        inicio(a)
        a.hacer("INSERT INTO recursos VALUES('lic','Licencia','',1,1,1,0)")
        a.hacer("INSERT INTO usa VALUES('e','lic',0)")
        for recurso,objeto,unidades,desde in (("memoria","g",16384,600),("lic","e",1,3600)):
            a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('serie',?,'Aula',3,'general','escritorio',?,?,?, ?,0,0)",recurso,objeto,unidades,t+desde,t+7200)
    async with portales(crear,Motor()) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            for i,texto in (("e","La tuya empieza"),("f","está con reserva")):
                d=await igual(cliente,original,base,sesiones,"alumno","POST",f"escritorios/{i}/encender",{},409)
                assert texto in d["error"]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT * FROM usos").fetchall()
            assert db.execute("SELECT hasta FROM usa").fetchone()==(0,)


async def fallo(cliente):
    async with portales(inicio) as (_,_,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Inicia%' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Cookie":"vdi_sesion="+sesiones["alumno"],"Origin":base}
            async with cliente.post(base+"/api/escritorios/e/encender",headers=h,json={}) as r:
                assert r.status==500
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT estado,encendido FROM escritorios WHERE id='e'").fetchone()==("apagado",None)
            assert not db.execute("SELECT * FROM usos").fetchall()


async def mantenimiento(cliente):
    def configurar(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET dueno=1,creador=1 WHERE id='f'")
    async with portales(configurar,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(ruta,d,cod=200):
                if cod!=503:
                    return await igual(cliente,original,base,sesiones,"admin","POST",ruta,d,cod)
                # igual rechaza todos los 5xx. Aquí se espera expresamente un 503.
                respuestas=[]
                for url in (original,base):
                    h={"Origin":url,"Cookie":"vdi_sesion="+sesiones["admin"]}
                    async with cliente.post(url+"/api/"+ruta,headers=h,json=d) as r:
                        assert r.status==503,(ruta,r.status)
                        respuestas.append(await r.json())
                assert respuestas[0]==respuestas[1],respuestas
            ajuste="acceso/ajustes/mantenimiento"
            await post(ajuste,{"global":True,"texto":"Volvemos mañana"})
            for i in ("e","f"):
                await post(f"escritorios/{i}/encender",{},503)
            await post("escritorios/g/encender",{},409)
            await post(ajuste,dict(categorias=["general"]))
            await post("escritorios/e/encender",{},503)
            await post("escritorios/f/encender",{})
            await esperar(a,"f","listo")
            await post(ajuste,{"global":True})
            await post("escritorios/f/encender",{})
            await post("escritorios/f/apagar",{})
            await esperar(a,"f","apagado")
            await post(ajuste,dict(categorias=["otra"]))
            await post("escritorios/e/encender",{})
            await esperar(a,"e","listo")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            assert db.execute("SELECT escritorio FROM usos ORDER BY rowid").fetchall()==[("f",),("e",)]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await mantenimiento(cliente)
        await ordenes(cliente)
        await limites(cliente)
        await licencias(cliente)
        await a_la_vez(cliente)
        await plazas(cliente)
        await fallo(cliente)


asyncio.run(principal())
