"""Restauración, puntos y corte cuando cambia el disco. Solo copias marcadas."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET tocado=10,creado=1,disco=40 WHERE id='e'")
    a.hacer("UPDATE escritorios SET plantilla='sin-plantilla' WHERE id='f'")
    a.hacer("UPDATE plantillas SET version=3 WHERE id='base'")
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,quien) VALUES('doc','e','Docente','vdi-doc',30,'mano',2)")
    a.ajustar("puntos",dict(maximo=2,auto=""))


async def pedir(cliente,base,sesiones,ruta,d=None,estado=200,metodo="POST",rol="alumno"):
    h={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]}
    async with cliente.request(metodo,base+"/api/"+ruta,headers=h,json=d) as r:
        res=await r.json()
        assert r.status==estado,(ruta,estado,r.status,res)
        return res


async def ampliar(cliente):
    def cuota(a):
        preparar(a)
        a.hacer("INSERT INTO cuotas VALUES('persona','4',?)",'{"disco":40}')
    motor=Falso()
    motor.nuevo("vdi-base")
    motor.nuevo("vdi-e","vdi-base")
    async with portales(cuota,motor) as (a,original,datos,sesiones):
        async def capacidad(gib,consultar_python=True):
            # Python conserva unos segundos el inventario anterior a restaurar.
            assert motor.volumen(a.escritorio("e")["volumen"])["capacidad"]==gib*2**30
            for url in (original,base) if consultar_python else (base,):
                x=await pedir(cliente,url,sesiones,"discos/e",metodo="GET")
                assert x["capacidad"]==gib*2**30,x
        async def post(ruta,cod=200,rol="alumno",**d):
            return await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,cod)
        ruta="discos/e/ampliar"
        async with rust(datos) as base:
            await capacidad(20)
            await post(ruta,403,gib=40)
            for gib in (0,10,20,201,"30",True,None):
                await post(ruta,400,"admin",gib=gib)
            await post(ruta,409,"admin",gib=41)
            await post("discos/e/liberar",409)
            await capacidad(20)
            await post(ruta,200,"admin",gib=40)
            await capacidad(40,consultar_python=False)
            await post("escritorios/e/restaurar")
            await terminado(a)
            await capacidad(40)
        async with rust(datos) as base:
            await capacidad(40)
            await post("escritorios/e/encender")
            await terminado(a,"listo")
            await post(ruta,409,"admin",gib=50)
            assert await post("discos/e/liberar")=={"liberado":0}
            await capacidad(40)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            assert db.execute("SELECT disco,disco_gb,generacion FROM escritorios WHERE id='e'").fetchone()==(40,0,2)


async def pequeno(cliente):
    def vacio(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET plantilla='sin-plantilla',disco_gb=1 WHERE id='e'")
    async with portales(vacio) as (_,_,datos,sesiones):
        async def ver(gib):
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert x["capacidad"]==gib*2**30,x
            return x
        async with rust(datos) as base:
            await pedir(cliente,base,sesiones,"discos/e/puntos",dict(nombre="Inicial"),202)
            punto=(await ver(1))["puntos"][0]["id"]
            await pedir(cliente,base,sesiones,"discos/e/ampliar",dict(gib=2),rol="admin")
            await ver(2)
        async with rust(datos) as base:
            await ver(2)
            await pedir(cliente,base,sesiones,f"discos/e/puntos/{punto}/volver",{},202)
            await ver(1)
        async with rust(datos) as base:
            await ver(1)


async def comparar(cliente):
    motor=Falso()
    motor.nuevo("vdi-base")
    motor.nuevo("vdi-e","vdi-base",b"texto")
    motor.nuevo("vdi-doc","vdi-base")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def p(ruta,d=None,cod=200,m="POST",rol="alumno"):
                return await igual(cliente,original,base,sesiones,rol,m,ruta,d,cod)
            await p("discos/e",cod=404,m="GET",rol="docente")
            await p("discos/g",cod=404,m="GET",rol="gestor")
            await p("discos/e/puntos/doc",cod=403,m="DELETE")
            await p("discos/f/puntos/doc/volver",{},404)
            await p("escritorios/f/restaurar",{},409)
            await p("discos/e/automaticos",dict(cada="mes"),400)
            for x in ("dia","semana","",None):
                await p("discos/e/automaticos",dict(cada=x))
            await p("discos/e/puntos",dict(nombre="  "),400)
            await p("discos/e/puntos",dict(nombre=" Mi   punto "),202)
            await terminado(a)
            await p("discos/e/puntos",dict(nombre="Otro"),409)
            await p("escritorios/e/restaurar",{})
            await terminado(a)
            await p("escritorios/e/restaurar",{})
            await terminado(a)
            await p("discos/e/puntos/doc/volver",{},202)
            await terminado(a)
            await p("discos/e/puntos/doc",m="DELETE",rol="gestor")
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert [v["nombre"] for v in x["puntos"]]==["Antes de restaurar","Mi punto"],x
            assert all(v["mio"] for v in x["puntos"])
            assert x["maximo"]==2 and x["auto"] is None
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT estado,volumen,generacion,version,disco,tocado FROM escritorios WHERE id='e'",
                        "SELECT nombre,tipo,quien,version,disco FROM puntos ORDER BY creado"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],(sql,db.execute(sql).fetchall(),[tuple(r) for r in a.db.execute(sql)])
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def terminado(a,estado="apagado"):
    for _ in range(250):
        # En Python el escritorio sigue ocupado hasta que acaba su tarea, un poco después de cambiar de estado
        if a.escritorio("e")["estado"]==estado and not any(t.get_coro().__name__=="envuelta" for t in asyncio.all_tasks()):
            return
        await asyncio.sleep(.02)
    raise AssertionError(a.escritorio("e"))


async def caida(cliente):
    def interrumpir(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET estado='restaurando' WHERE id='e'")
        a.hacer("INSERT INTO sobrantes VALUES('vdi-e-g2.qcow2')")
        a.hacer("UPDATE escritorios SET estado='copiando' WHERE id='f'")
    async with portales(interrumpir) as (_,_,datos,sesiones):
        ruta=datos/"portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE UPDATE OF volumen ON escritorios BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT volumen,generacion,estado FROM escritorios WHERE id='e'").fetchone()==("vdi-e",1,"restaurando")
            assert db.execute("SELECT estado,aviso FROM escritorios WHERE id='f'").fetchone()==("apagado","Se interrumpió la copia del disco. No se ha perdido nada: mira sus puntos de recuperación.")
            assert not db.execute("SELECT * FROM puntos WHERE tipo='red'").fetchall()
            assert db.execute("SELECT * FROM sobrantes").fetchall()==[("vdi-e-g2.qcow2",)]
            db.executescript("DROP TRIGGER rechazo")
        async with rust(datos) as base:
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert x["estado"]=="apagado" and x["aviso"]==""
            assert len(x["puntos"])==2 and x["puntos"][0]["tipo"]=="red"
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT volumen,generacion,version FROM escritorios WHERE id='e'").fetchone()==("vdi-e-g2.qcow2",2,3)
            assert db.execute("SELECT volumen FROM puntos WHERE tipo='red'").fetchall()==[("vdi-e",)]
            assert not db.execute("SELECT * FROM sobrantes").fetchall()


async def automaticos(cliente):
    def ajustar(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET tocado=?,puntos_auto='dia' WHERE id='e'",time.time()-1)
        for n in range(4):
            a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES(?,'e','Viejo',?,?,'auto')",str(n),"vdi-"+str(n),n)
        a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,caduca) VALUES('viejo','e','Viejo','vdi-viejo',1,'red',2)")
    async with portales(ajustar) as (_,_,datos,sesiones):
        async with rust(datos):
            pass
        async with rust(datos) as base:
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert [v["nombre"] for v in x["puntos"]]==["Automático","Docente","Viejo","Viejo"]
            await pedir(cliente,base,sesiones,"escritorios/e/encender",{})
            await pedir(cliente,base,sesiones,"discos/e/puntos",dict(nombre="Otro"),409)
            await pedir(cliente,base,sesiones,"discos/e/puntos",dict(nombre="Otro",parar=True),202)
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert x["estado"]=="listo" and x["puntos"][0]["nombre"]=="Otro"


async def despliegue(cliente):
    def asignar(a):
        inicio(a)
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,restaurable) VALUES('d','Clase',2,'general',1,0)")
        a.hacer("UPDATE escritorios SET despliegue='d' WHERE id='e'")
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible) VALUES('h','Oculta',2,'general',1,0)")
        a.hacer("UPDATE escritorios SET despliegue='h' WHERE id='f'")
    async with portales(asignar) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            for ruta in ("escritorios/e/restaurar","discos/e/puntos/doc/volver"):
                await igual(cliente,original,base,sesiones,"alumno","POST",ruta,{},403)
            await igual(cliente,original,base,sesiones,"alumno","GET","discos/f",estado=404)
            await igual(cliente,original,base,sesiones,"alumno","POST","escritorios/f/encender",{},404)
            x=await pedir(cliente,base,sesiones,"discos/e",metodo="GET")
            assert not x["puntos"][0]["mio"]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT volumen,generacion FROM escritorios WHERE id='e'").fetchone()==("vdi-e",1)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await ampliar(cliente)
        await pequeno(cliente)
        await comparar(cliente)
        await caida(cliente)
        await automaticos(cliente)
        await despliegue(cliente)


asyncio.run(principal())
