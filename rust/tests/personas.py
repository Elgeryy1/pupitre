"""Permisos y atomicidad de altas, normas y contraseñas temporales."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.almacen import cifrar, coincide

CLAVE = "mi prueba de acceso"
ALTA = dict(usuario="laura",nombre="Laura",grupo="a",rol="alumno")
NORMAS = dict(largo=12,minuscula=True,mayuscula=True,numero=2,simbolo=0,sin_usuario=True,dias=90,ultimas=3)


def preparar(a):
    a.hacer("UPDATE personas SET clave=? WHERE usuario='alumno'",cifrar(CLAVE))
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/B',?)",'{"personas":0}')
    a.hacer("INSERT INTO fichas VALUES('prueba','prueba',4,'{}',9999999999)")
    a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca) VALUES('prueba','prueba','fin',4,1,9999999999)")


async def post(cliente,base,sesiones,rol,ruta,d,estado):
    cab = {"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]}
    async with cliente.post(base+"/api/"+ruta,headers=cab,json=d) as r:
        assert r.status==estado, (ruta,rol,r.status,estado)
        return await r.json()


async def probar(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def comparar(rol,ruta,d,estado):
                await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,estado)
            for rol,estado in ((None,401),("alumno",403),("docente",403)):
                await comparar(rol,"personas",ALTA,estado)
            for extras,estado in ((dict(grupo="B"),409),(dict(usuario="ADMIN"),409),
                                  (dict(usuario="."),400),(dict(parar_solo="9"),400),
                                  (dict(rol="admin"),403),(dict(rol="gestor"),403)):
                await comparar("gestor","personas",ALTA|extras,estado)
            await comparar("admin","personas",ALTA|dict(categoria="otra"),400)
            await comparar("gestor","categorias/general/politica/admin",NORMAS,403)
            await comparar("admin","categorias/general/politica/alumno",NORMAS,200)
            await comparar("docente","personas/2/clave",{},404)
            await comparar("gestor","personas/2/clave",{},409)
            await comparar("admin","personas/987/clave",{},404)
            await comparar("alumno","clave",dict(actual=CLAVE,nueva="No vale esta"),400)
            await comparar("alumno","clave",dict(actual=CLAVE,nueva="Incluye Alumno 99"),400)
            await comparar("alumno","clave",dict(actual="mal",nueva="Cambio de clave 23"),403)
            listas=[]
            for url in (original,base):
                inicio=time.time()
                alta=await post(cliente,url,sesiones,"gestor","personas",ALTA,201)
                fin=time.time()
                assert alta["id"]==5 and alta["usuario"]=="laura" and len(alta["clave"])==22
                nueva=await post(cliente,url,sesiones,"docente","personas/4/clave",{},200)
                assert nueva["usuario"]=="alumno" and len(nueva["clave"])==22
                async with cliente.get(url+"/api/personas",headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    assert r.status==200
                    filas=await r.json()
                    laura=next(x for x in filas if x["usuario"]=="laura")
                    assert inicio<=laura.pop("creado")<=fin
                    listas.append(filas)
            assert listas[0]==listas[1]
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=401)

        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            assert db.execute("SELECT grupo FROM personas WHERE id=5").fetchone()==("A",)
            for tabla in ("sesiones","fichas","claves_api"):
                assert not db.execute(f"SELECT 1 FROM {tabla} WHERE persona=4").fetchone()
            assert coincide(nueva["clave"],db.execute("SELECT clave FROM personas WHERE id=4").fetchone()[0])
            assert coincide(CLAVE,db.execute("SELECT clave FROM claves_antes WHERE persona=4").fetchone()[0])


async def fallo(cliente):
    async with portales(preparar) as (_,_,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            for rol,ruta,d in (("admin","personas",ALTA),("docente","personas/4/clave",{}),
                               ("alumno","clave",dict(actual=CLAVE,nueva="Otra de prueba"))):
                await post(cliente,base,sesiones,rol,ruta,d,500)
        async with rust(datos) as base:
            h={"Cookie":"vdi_sesion="+sesiones["alumno"]}
            async with cliente.get(base+"/api/cuota",headers=h) as r:
                assert r.status==200
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT count(*) FROM personas").fetchone()==(4,)
            assert coincide(CLAVE,db.execute("SELECT clave FROM personas WHERE id=4").fetchone()[0])
            for tabla in ("sesiones","fichas","claves_api"):
                assert db.execute(f"SELECT count(*) FROM {tabla} WHERE persona=4").fetchone()==(1,)
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)
        await fallo(cliente)


asyncio.run(principal())
