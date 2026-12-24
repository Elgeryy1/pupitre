"""Los errores propios llevan un número y solo quien administra puede buscarlo. Con el motor simulado."""
import asyncio
from contextlib import closing
import re
import sqlite3

import aiohttp
from aula_solo import gente
from solo_base import portales, rust

SECRETO = "no-se-guarda-4711"
NUMERO = re.compile(r"Número para pedir ayuda: (\d{6})\.$")


def base_datos(datos, orden):
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        return db.execute(orden).fetchall()


def inicio(a):
    gente(a)
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('propio','P',4,4,'base','propio','vdi-propio',1024,1,'aislada','listo',0)")


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(inicio) as (_, _, datos, sesiones):
        async def pide(base, rol, metodo, ruta, d=None):
            cab = {"Origin": base, **({"Cookie": "vdi_sesion=" + sesiones[rol]} if rol else {})}
            async with cliente.request(metodo, base + "/api/" + ruta, headers=cab, json=d) as r:
                return r.status, await r.json()

        async def falla(base):
            estado, d = await pide(base, "alumno", "POST", "escritorios/propio/forzar", {"clave": SECRETO})
            assert estado == 500 and NUMERO.search(d["error"]), (estado, d)
            assert "fallo de prueba" not in d["error"], d
            return NUMERO.search(d["error"])[1]

        # El registro de actividad falla: lo que hace el alumno acaba en un error del portal.
        async with rust(datos):
            pass
        base_datos(datos, "CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END")
        async with rust(datos) as base:
            numero = await falla(base)
            for _ in range(30):
                assert await falla(base) == numero, "repetido, el mismo número"
            estado, d = await pide(base, "admin", "GET", "averias/" + numero)
            assert estado == 200, (estado, d)
            assert (d["usuario"], d["metodo"], d["camino"]) == ("alumno", "POST", "/api/escritorios/propio/forzar"), d
            assert "fallo de prueba" in d["detalle"] and SECRETO not in str(d), d
            # Los demás no pueden ni saber si un número existe.
            for rol in ("alumno", "docente", "gestor", None):
                existe = await pide(base, rol, "GET", "averias/" + numero)
                falso = await pide(base, rol, "GET", "averias/000000")
                assert existe[0] == (403 if rol else 401) and existe == falso, (rol, existe, falso)
                assert "fallo de prueba" not in str(existe), existe
            otro = "000000" if numero != "000000" else "000001"
            for ruta in (otro, "x", "%27%20OR%201=1--", "1" * 500):
                assert (await pide(base, "admin", "GET", "averias/" + ruta))[0] == 404, ruta
            assert (await pide(base, "admin", "DELETE", "averias/" + numero))[0] != 200
        assert base_datos(datos, "SELECT COUNT(*) FROM averias") == [(1,)]
        assert SECRETO not in str(base_datos(datos, "SELECT * FROM averias"))

        # Sigue ahí tras reiniciar.
        async with rust(datos) as base:
            assert (await pide(base, "admin", "GET", "averias/" + numero))[0] == 200

        # Si tampoco se puede guardar el error, el número sale igual y el portal sigue.
        base_datos(datos, "DELETE FROM averias")
        base_datos(datos, "CREATE TRIGGER sin_sitio BEFORE INSERT ON averias BEGIN SELECT RAISE(ABORT,'lleno'); END")
        async with rust(datos) as base:
            perdido = await falla(base)
            assert (await pide(base, "admin", "GET", "averias/" + perdido))[0] == 404
            assert (await pide(base, "admin", "GET", "acceso/avisos"))[0] == 200
        base_datos(datos, "DROP TRIGGER sin_sitio")

        # A los 14 días caduca.
        async with rust(datos) as base:
            numero = await falla(base)
        base_datos(datos, "UPDATE averias SET cuando=cuando-15*86400")
        async with rust(datos) as base:
            assert (await pide(base, "admin", "GET", "averias/" + numero))[0] == 404
        assert base_datos(datos, "SELECT COUNT(*) FROM averias") == [(0,)]
    print("Números de error: bien")


asyncio.run(main())
