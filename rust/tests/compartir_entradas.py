"""Retirada de webs de aula con el servicio apagado y fallo de registro."""
import asyncio
from contextlib import closing
import sqlite3
from unittest.mock import patch

import aiohttp
from fichas_entradas import preparar, preparar_examen, Examen
from solo_base import igual, portales, registro, rust


RUTA = "entradas/compartir"


def preparar_lote(a):
    preparar(a)
    a.hacer("INSERT INTO web_compartida VALUES('f',8001,2,1),('g',8002,2,1)")


def compartidas(bd):
    return [tuple(f) for f in bd.execute("SELECT escritorio,puerto,quien,cuando FROM web_compartida ORDER BY escritorio")]


async def comparar(cliente):
    async with portales(preparar_lote) as (a, original, datos, sesiones):
        archivo = datos / "portal.db"
        async with rust(datos) as base:
            async def post(d, estado=200, rol="admin"):
                return await igual(cliente, original, base, sesiones, rol, "POST", RUTA, d, estado)

            valido = {"escritorios": ["e"], "puerto": None}
            await post(valido, 401, None)
            await post(valido, 403, "alumno")
            for ids in (None, [], "e", [True], [42], ["e", None], ["e"] * 401):
                assert await post({"escritorios": ids}, 400) == {"error": "Elige al menos un escritorio."}
            for puerto in (True, 1.0, "80", -1, 0, 65536):
                assert await post({"escritorios": ["e"], "puerto": puerto}, 400) == {
                    "error": "El puerto es un número entre 1 y 65535."
                }
            for puerto in (1, 8000, 65535):
                assert await post({"escritorios": ["e", "nada"], "puerto": puerto}, 403) == {
                    "error": "Aquí no se puede entrar así."
                }
            for rol, ids in (("gestor", ["e", "g"]), ("admin", ["e", "nada"]), ("admin", ["e", "p"]), ("admin", [""])):
                assert await post({"escritorios": ids}, 404, rol) == {"error": "Ese escritorio no existe."}
        with closing(sqlite3.connect(archivo)) as bd:
            assert [r[0] for r in compartidas(bd)] == ["e", "f", "g", "l"]
            assert compartidas(bd) == compartidas(a.db)
            assert registro(bd) == registro(a.db) == []
        async with rust(datos) as base:
            await post({"escritorios": ["g", "g"], "puerto": None}, rol="docente")
            await post({"escritorios": ["e", "e", "l"], "puerto": None}, rol="gestor")
            await post({"escritorios": ["f"] * 400})
        with closing(sqlite3.connect(archivo)) as bd:
            assert compartidas(bd) == compartidas(a.db) == []
            assert registro(bd) == registro(a.db)
            assert [r[1] for r in registro(bd)] == [
                "Deja de enseñar a la clase la web de 1 escritorio",
                "Deja de enseñar a la clase la web de 2 escritorios",
                "Deja de enseñar a la clase la web de 1 escritorio",
            ]


async def fallo(cliente):
    async with portales(preparar_lote) as (a, _, datos, sesiones):
        archivo = datos / "portal.db"
        with closing(sqlite3.connect(archivo)) as bd:
            bd.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}
            async with cliente.post(base + "/api/" + RUTA, headers=h, json={"escritorios": ["e", "l"]}) as r:
                assert r.status == 500, await r.text()
        with closing(sqlite3.connect(archivo)) as bd:
            assert compartidas(bd) == compartidas(a.db)
            assert registro(bd) == []


async def examen(cliente):
    uso = Examen.al_usar

    def cargar_y_comprobar(modulo, *args):
        modulo.cargar()
        return uso(modulo, *args)

    with patch.object(Examen, "al_usar", cargar_y_comprobar):
        async with portales(preparar_examen) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                await igual(cliente, original, base, sesiones, "gestor", "POST", RUTA, {"escritorios": ["e"]}, 200)
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                assert compartidas(bd) == compartidas(a.db)
                assert [r[0] for r in compartidas(bd)] == ["l"]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await comparar(cliente)
        await fallo(cliente)
        await examen(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
