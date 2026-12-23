"""Suplencias de administración, revocación y vuelta sin prolongar la sesión."""
import asyncio
from contextlib import closing
import hashlib
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust


def preparar(a):
    a.crear_persona("otra","Otra","","admin",cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE id=3")
    a.hacer("UPDATE personas SET cambiar=1 WHERE id=4")


async def pedir(cliente,base,ficha,ruta,estado=200):
    h={"Origin":base,"Cookie":"vdi_sesion="+ficha}
    async with cliente.request("GET" if ruta in ("yo","cuota") else "POST",base+"/api/"+ruta,headers=h,json={}) as r:
        assert r.status==estado,(ruta,estado,r.status)
        d=await r.json()
        cookie=r.cookies.get("vdi_sesion")
        if cookie and cookie.value:
            assert cookie["httponly"] and cookie["samesite"]=="Strict" and cookie["path"]=="/"
            assert d["marca"]==hashlib.sha256(("marca:"+cookie.value).encode()).hexdigest()[:24]
            if ruta.endswith("ver-como"):
                assert cookie["max-age"]=="3600"
        return d,cookie.value if cookie else None


async def recorrido(cliente,base,admin):
    _,vista=await pedir(cliente,base,admin,"personas/4/ver-como")
    yo,_=await pedir(cliente,base,vista,"yo")
    assert yo["persona"]["suplente"]=="admin" and yo["persona"]["cambiar"]==0
    await pedir(cliente,base,vista,"clave",403)
    await pedir(cliente,base,vista,"personas/2/sesiones",403)
    _,nueva=await pedir(cliente,base,vista,"volver")
    assert nueva and nueva not in (vista,admin)
    for vieja in (vista,admin):
        await pedir(cliente,base,vieja,"cuota",401)
    yo,_=await pedir(cliente,base,nueva,"yo")
    assert yo["persona"]["rol"]=="admin"
    return nueva


async def prueba(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for rol,ruta,cod in [("gestor","personas/4/ver-como",403),("admin","volver",409),
                                 ("admin","personas/1/ver-como",409),("admin","personas/5/ver-como",403),
                                 ("admin","personas/3/ver-como",409),("admin","personas/9/ver-como",404)]:
                await igual(cliente,original,base,sesiones,rol,"POST",ruta,{},cod)
            await recorrido(cliente,original,sesiones["admin"])
            nueva=await recorrido(cliente,base,sesiones["admin"])
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            assert db.execute("SELECT COUNT(*) FROM suplencias").fetchone()==(0,)
            assert db.execute("SELECT suplente FROM accesos WHERE suplente IS NOT NULL").fetchall()==[("admin",)]
            fin=db.execute("SELECT fin FROM plazos JOIN sesiones USING(huella) WHERE persona=1").fetchone()[0]
            assert fin<=a.uno("SELECT fin FROM plazos JOIN sesiones USING(huella) WHERE persona=1")["fin"]+1
        async with rust(datos) as base:
            _,vista=await pedir(cliente,base,nueva,"personas/4/ver-como")
            await pedir(cliente,base,vista,"salir")
            await pedir(cliente,base,nueva,"cuota",401)


async def revocada(cliente,cambio,cod):
    async with portales(preparar) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            _,vista=await pedir(cliente,base,sesiones["admin"],"personas/4/ver-como")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute(cambio)
            db.commit()
        async with rust(datos) as base:
            _,vuelta=await pedir(cliente,base,vista,"volver",cod)
            assert not vuelta
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT 1 FROM sesiones JOIN personas ON persona=id WHERE rol='admin' AND caduca>unixepoch()").fetchall()


async def fallo(cliente):
    async with portales(preparar) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            _,vista=await pedir(cliente,base,sesiones["admin"],"personas/4/ver-como")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON sesiones BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            await pedir(cliente,base,vista,"volver",500)
        async with rust(datos) as base:
            yo,_=await pedir(cliente,base,vista,"yo")
            assert yo["persona"]["suplente"]=="admin"
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT COUNT(*) FROM sesiones WHERE persona=1").fetchone()==(1,)
            assert not db.execute("SELECT id FROM registro WHERE que LIKE 'Deja de ver%'").fetchall()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
        await fallo(cliente)
        await revocada(cliente,"UPDATE personas SET rol='docente' WHERE id=1",401)
        await revocada(cliente,"UPDATE sesiones SET caduca=1 WHERE persona=1",200)


asyncio.run(principal())
