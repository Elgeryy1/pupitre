"""Un escritorio de usar y tirar que se para en pleno examen queda parado y no se elimina."""
import asyncio
from contextlib import closing
import json
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust
from vdi.partes.examen import FUERA


async def examen(cliente):
    """Un temporal que se para en pleno examen queda parado y no se elimina."""
    def inicio(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET temporal=1,estado='listo',encendido=1 WHERE id='e'")
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) VALUES('e','e',4,'alumno','Alumno','alumno','A','general',1024,1,1,2)")
        a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,?,'{}','curso',1)",
                json.dumps(dict(red="todo",cambios=False,otros=False,**{k:False for k in FUERA})))
        a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','e',4,'E',?,'dentro')",time.time()+86400)
        next(x for x in a.servicio.partes if type(x).__module__=="vdi.partes.examen").cargar()
    motor=Falso()
    motor.vivos.add("e")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"gestor","POST","escritorios/e/forzar",{},200)
            for _ in range(200):
                if a.escritorio("e")["estado"]=="apagado":
                    break
                await asyncio.sleep(.05)
            await asyncio.sleep(3)          # lo que tarda Python en volver a preguntar cómo se apagó
            await igual(cliente,original,base,sesiones,"gestor","DELETE","escritorios/e",None,409)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for sql in ("SELECT estado FROM escritorios WHERE id='e'","SELECT abierto FROM usos","SELECT count(*) FROM papelera"):
                py,rs=(bd.execute(sql).fetchall() for bd in (a.db,db))
                assert [tuple(x) for x in py]==rs,(sql,[tuple(x) for x in py],rs)
            assert db.execute("SELECT estado FROM escritorios WHERE id='e'").fetchone()==("apagado",)
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await examen(cliente)


asyncio.run(principal())
