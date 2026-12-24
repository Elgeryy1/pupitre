"""Al volver el portal: el uso de lo que se apagó mientras tanto se cierra, se limpia lo caducado y sigue el latido."""
import asyncio
from contextlib import closing
import os
import sqlite3
import time

from papelera import preparar
from solo_base import portales, rust


# Reciente: un uso de hace años lo borraría la limpieza del mismo arranque.
AYER = time.time() - 86400


def poner(a):
    preparar(a)
    for i in "ef":
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,4,'u','U','alumno','A','general',1024,1,?,?,1)", i, i, AYER - 10, AYER)
    a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e'")
    a.hacer("INSERT INTO registro(cuando,quien,que) VALUES(1,'u','viejo')")


async def principal():
    os.environ["VDI_PRUEBA_HISTORIAL_MS"] = "100"
    async with portales(poner) as (a, _, datos, _):
        antes = time.time()
        async with rust(datos):
            await asyncio.sleep(1)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            usos = {i: (hasta, abierto) for i, hasta, abierto in db.execute("SELECT escritorio,hasta,abierto FROM usos")}
            assert usos["f"] == (AYER, 0), usos
            assert usos["e"][1] == 1 and usos["e"][0] > antes + .5, usos
            assert not db.execute("SELECT 1 FROM registro WHERE que='viejo'").fetchone()
    print("historial_fondo: bien")


asyncio.run(principal())
