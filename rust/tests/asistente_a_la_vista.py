"""Quien usa un escritorio ve que el programa de IA de otra persona lo está mirando, y el aula también."""
import asyncio
from contextlib import closing
import hashlib
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, portales, registro, rust

CLAVE="pup_asistente_a_la_vista"


async def asistente(cliente):
    """Quien usa el escritorio ve que el programa de IA de su docente lo está mirando."""
    def inicio(a):
        preparar(a)
        a.hacer("INSERT INTO docencia VALUES(3,'A')")
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e'")
        a.hacer("INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(1,3,'IA',?,'lase','lectura',?,?)",
                hashlib.sha256(("api:"+CLAVE).encode()).hexdigest(),time.time(),time.time()+86400)
    motor=Falso()
    motor.vivos.add("e")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def estado(rol):
                res=[]
                for url in (original,base):
                    async with cliente.get(url+"/api/estado",headers={"Cookie":"vdi_sesion="+sesiones[rol]}) as r:
                        assert r.status==200
                        e=next(e for e in (await r.json())["escritorios"] if e["id"]=="e")
                        res.append((e["mirando"],e.get("dentro") or [],e.get("en_uso") or False))
                assert res[0]==res[1],(rol,res)
                return res[0]
            ws=[await cliente.ws_connect(url+"/api/escritorios/e/aula",headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones["alumno"]}) for url in (original,base)]
            for w in ws:
                assert (await w.receive_json(timeout=5))["dentro"]==[]
            assert await estado("gestor")==(0,[],False)
            for url in (original,base):
                async with cliente.get(url+"/api/escritorios/e/captura",headers={"Authorization":"Bearer "+CLAVE}) as r:
                    assert r.status==200,await r.text()
            ia=[{"nombre":"Docente","modo":"asistente-mira"}]
            for w in ws:
                async with asyncio.timeout(5):
                    while (x:=(await w.receive_json())["dentro"])!=ia:
                        assert x==[],x
            for rol in ("admin","gestor","docente"):
                assert await estado(rol)==(0,ia,False)
            assert (await estado("alumno"))[1]==[]
            for w in ws:
                await w.close()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asistente(cliente)


asyncio.run(principal())
