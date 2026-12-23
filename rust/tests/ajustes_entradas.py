"""Ajustes de SSH y webs en los portales sin puertos de entradas."""
import asyncio
from contextlib import closing
import json
import os
import sqlite3
from unittest.mock import patch

import aiohttp
from solo_base import igual, portales, registro, rust


RUTA = "ajustes/entradas"


def preparar(a):
    a.ajustar("entradas", {"ssh": True, "web": True})


def ajustes(bd):
    return json.loads(bd.execute("SELECT valor FROM ajustes WHERE clave='entradas'").fetchone()[0])


def compartidos(bd):
    return [tuple(f) for f in bd.execute(
        "SELECT objeto,con,valor FROM compartido WHERE tipo='entradas' ORDER BY objeto,con,valor"
    )]


async def probar(cliente):
    async with portales(preparar) as (a, original, datos, sesiones):
        archivo = datos / "portal.db"
        async with rust(datos) as base:
            async def comprobar(metodo, d=None, estado=200, rol="admin"):
                return await igual(cliente, original, base, sesiones, rol, metodo, RUTA, d, estado)

            for rol, estado in ((None, 401), ("alumno", 403), ("docente", 403), ("gestor", 403)):
                await comprobar("GET", estado=estado, rol=rol)
                await comprobar("POST", {"ssh": False}, estado, rol)
            g = await comprobar("GET")
            for q in ("ssh", "web"):
                assert g[q] == {"activa": True, "puede": False, "quien": []}
                await comprobar("POST", {q: True}, 409)
            for d in ({"ssh": 1}, {"web": None}, {"otro": False}, {"quien": []},
                      {"quien": {"otra": []}}, {"quien": {"ssh": [{"con": "otra"}]}}):
                await comprobar("POST", d, 400)
            lista = [{"con": "rol", "valor": "alumno"}, {"con": "grupo", "valor": "general/A"}]
            d = {"ssh": False, "web": False, "quien": {"ssh": lista + lista, "web": [{"con": "persona", "valor": 4}]}}
            await comprobar("POST", d)
            await comprobar("POST", {"ssh": False})
            final = await comprobar("GET")
            assert final["ssh"] == {"activa": False, "puede": False, "quien": list(reversed(lista))}
        with closing(sqlite3.connect(archivo)) as bd:
            assert registro(bd) == registro(a.db)
            assert [r[1] for r in registro(bd)] == [
                "Desactiva la entrada por SSH",
                "Desactiva ver las webs de los escritorios",
                "Cambia quién puede entrar por SSH o ver webs",
            ]
            assert compartidos(bd) == compartidos(a.db)
            assert ajustes(bd) == ajustes(a.db) == {"ssh": False, "web": False}
        async with rust(datos) as base:
            assert await comprobar("GET") == final
            c = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}
            d = {"quien": {"ssh": [], "web": [{"con": "otra"}]}}
            async with cliente.post(base + "/api/" + RUTA, headers=c, json=d) as r:
                assert r.status == 400
            assert await comprobar("GET") == final
        with closing(sqlite3.connect(archivo)) as bd:
            bd.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            c = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}
            async with cliente.post(base + "/api/" + RUTA, headers=c, json={"quien": {"ssh": []}}) as r:
                assert r.status == 500
            assert await comprobar("GET") == final
        with closing(sqlite3.connect(archivo)) as bd:
            assert compartidos(bd) == compartidos(a.db)
            assert registro(bd) == registro(a.db)
        # Las variables no hacen aparecer un servidor que el modo solo aún no arranca.
        with patch.dict(os.environ, VDI_PUERTO_SSH="2211", VDI_PUERTOS_WEB="2212-2213"):
            async with rust(datos) as base:
                assert await comprobar("GET") == final
                await comprobar("POST", {"web": True}, 409)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
