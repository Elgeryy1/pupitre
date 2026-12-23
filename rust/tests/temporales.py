"""Recupera el temporal por HTTP y comprueba que no vuelve a caer al reiniciar."""
import asyncio
from contextlib import closing
import hashlib
from pathlib import Path
import secrets
import sqlite3
import sys
import time

import aiohttp
from papelera import preparar
from solo_base import MARCA, portales, rust


async def recuperar(datos,rol,ficha):
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with rust(datos) as base:
            h={"Cookie":"vdi_sesion="+ficha,"Origin":base}
            async with cliente.get(base+"/api/papelera",headers=h) as r:
                assert r.status==200
                x,=await r.json()
                assert x["quien_nombre"]=="El portal" and x["nombre"].lower()=="e" and not x["borrando"]
            async with cliente.post(base+f"/api/papelera/{x['id']}/restaurar",headers=h,json={}) as r:
                assert r.status==200 and await r.json()=={"ok":True,"escritorios":1}
        async with rust(datos) as base:
            h["Origin"]=base
            async with cliente.get(base+"/api/papelera",headers=h) as r:
                assert r.status==200 and await r.json()==[]
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert db.execute("SELECT estado,encendido FROM escritorios WHERE id='e'").fetchone()==("apagado",None)
        assert db.execute("SELECT count(*) FROM registro WHERE quien='portal' AND que LIKE 'Lleva a la papelera%'").fetchone()==(1,)
        assert db.execute("SELECT rol FROM registro WHERE que LIKE 'Recupera%'").fetchone()==(rol,)


async def simulado():
    def inicio(a):
        preparar(a)
        for inicio,fin in ((1,2),(3,4000000000),(4000000001,4000000002)):
            a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('serie','ram','Aula',4,'general','escritorio','e',1,?,?,0,0)",inicio,fin)
        a.hacer("UPDATE escritorios SET temporal=1,encendido=1 WHERE id='e'")
        a.hacer("UPDATE escritorios SET temporal=1 WHERE id='f'")
        a.hacer("UPDATE escritorios SET temporal=1,estado='listo',encendido=1 WHERE id='g'")
    async with portales(inicio) as (_,_,datos,sesiones):
        await recuperar(datos,"gestor",sesiones["gestor"])
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            reservas=db.execute("SELECT inicio,fin FROM reservas ORDER BY inicio").fetchall()
            assert len(reservas)==2 and reservas[0]==(1,2) and 3<reservas[1][1]<=time.time()
            assert db.execute("SELECT count(*) FROM recados WHERE persona=4").fetchone()==(1,)
            assert db.execute("SELECT id,estado FROM escritorios ORDER BY id").fetchall()==[("e","apagado"),("f","apagado"),("g","listo")]


if len(sys.argv)==2:
    asyncio.run(simulado())
else:
    datos=Path(sys.argv[2])
    ficha=secrets.token_urlsafe(32)
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert db.execute("PRAGMA application_id").fetchone()==(MARCA,)
        db.execute("INSERT INTO sesiones SELECT ?,id,? FROM personas WHERE usuario='ana'",(hashlib.sha256(ficha.encode()).hexdigest(),time.time()+300))
        db.commit()
    asyncio.run(recuperar(datos,"docente",ficha))
