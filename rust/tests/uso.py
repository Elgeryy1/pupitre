"""Horas por día local, simultaneidad, permisos y descarga."""
import asyncio
from contextlib import closing
import datetime
import os
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.historial import medianoche

os.environ["TZ"]="Europe/Madrid"
time.tzset()


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'G2')")
    marzo=medianoche(datetime.date(2026,3,28))
    octubre=medianoche(datetime.date(2026,10,25))
    for i,(p,g,base,inicio,fin) in enumerate([(4,"G1",marzo,-2,1),(4,"G1",marzo,23,26),(5,"G2",marzo,23.5,24),
                                             (6,"G2",octubre,0,25),(5,"G2",octubre,25,26),(4,"G1",marzo,48,49)]):
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,?,?,?,'alumno',?,?,1024,1,?,?,0)",
                f"e{i}",f"Equipo {i}",p,f"usuario{p}",f"Persona {p}",g,"otra" if p==6 else "general",base+inicio*3600,base+fin*3600)


async def prueba(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def uso(q,rol="admin",cod=200):
                return await igual(cliente,original,base,sesiones,rol,"GET","uso?"+q,estado=cod)
            marzo="desde=2026-03-28&hasta=2026-03-29"
            octubre="desde=2026-10-25&hasta=2026-10-26"
            r=await uso(marzo)
            assert [n for _,n in r["dias"]]==[9000,7200] and r["pico"]==2
            assert (await uso(marzo,"docente"))["segundos"]==1800
            assert (await uso(octubre,"gestor"))["segundos"]==3600
            assert (await uso(octubre))["pico"]==1
            assert (await uso(octubre))["dias"][0][1]==25*3600
            await uso(marzo,"alumno",403)
            await uso("")
            for por in ("persona","grupo","escritorio"):
                await uso(marzo+"&por="+por)
                await uso(marzo+"&por="+por+"&grupo=general%2FG1")
                async def descargar(url):
                    h={"Cookie":"vdi_sesion="+sesiones["admin"]}
                    async with cliente.get(url+"/api/uso?csv=1&por="+por+"&"+marzo,headers=h) as res:
                        assert res.status==200
                        return await res.read(),res.headers["Content-Disposition"],res.headers["Content-Type"]
                assert await descargar(original)==await descargar(base)
            for q in ("por=clave","desde=2020-01-01&hasta=2021-12-01","desde=2026-02-02&hasta=2026-01-01","hasta=ayer"):
                await uso(q,cod=400)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)


async def fallo(cliente):
    async with portales(preparar) as (_,_,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("""UPDATE usos SET abierto=1,desde=1,hasta=2 WHERE escritorio='e0';
                CREATE TRIGGER fallo AFTER UPDATE ON usos BEGIN SELECT RAISE(ABORT,'fallo'); END;""")
            antes=db.execute("SELECT hasta FROM usos WHERE abierto=1").fetchone()
        h={"Cookie":"vdi_sesion="+sesiones["admin"]}
        async with rust(datos) as base:
            async with cliente.get(base+"/api/uso",headers=h) as r:
                assert r.status==500
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT hasta FROM usos WHERE abierto=1").fetchone()==antes
            db.execute("DROP TRIGGER fallo")
        async with rust(datos) as base:
            async with cliente.get(base+"/api/uso",headers=h) as r:
                assert r.status==200
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT hasta FROM usos WHERE abierto=1").fetchone()[0]>antes[0]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
        await fallo(cliente)


asyncio.run(principal())
