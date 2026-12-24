"""Por qué se paró cada escritorio y lo que ve cada persona. Solo lo dice Rust, con el motor simulado."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from solo_base import ROLES, portales, rust


def preparar(a):
    ids = {rol: a.uno("SELECT id FROM personas WHERE usuario=?", rol)["id"] for rol in ROLES}
    a.hacer("INSERT INTO docencia VALUES(?,'A')", ids["docente"])
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,?)", ids["docente"])
    for i in ("mio", "suyo", "cortado", "quieto"):
        a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)
                   VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,0,'linux')""",
                i, i, ids["alumno"], ids["alumno"], i, "vdi-" + i, "apagado" if i == "quieto" else "listo")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(preparar) as (_, _, datos, sesiones):
            async def pedir(base, rol, metodo, ruta, datos=None):
                h = {"Cookie": "vdi_sesion=" + sesiones[rol], "Origin": base}
                async with cliente.request(metodo, base + "/api/" + ruta, headers=h, json=datos) as r:
                    assert r.status == 200, (rol, ruta, r.status, await r.text())
                    return await r.json()

            async def ve(base, rol):
                x = await pedir(base, rol, "GET", "estado")
                return {e["id"]: e["motivo_parada"]["texto"] for e in x["escritorios"] if "motivo_parada" in e}

            esperado = {
                "alumno": {"mio": "Lo paraste tú.", "suyo": "Lo ha parado un docente.", "cortado": "Lo ha parado administración."},
                "docente": {"mio": "Lo ha parado Alumno.", "suyo": "Lo paraste tú.", "cortado": "Lo ha parado administración."},
                "admin": {"mio": "Lo ha parado Alumno.", "suyo": "Lo ha parado Docente.", "cortado": "Lo paraste tú."},
            }
            async with rust(datos) as base:
                # Nunca se ha parado: no hay nada que contar.
                assert await ve(base, "alumno") == {}
                await pedir(base, "alumno", "POST", "escritorios/mio/apagar", {})
                await pedir(base, "docente", "POST", "escritorios/suyo/apagar", {})
                await pedir(base, "admin", "POST", "escritorios/cortado/forzar", {})
                # Pararlo otra vez, ya parado, no cambia quién fue.
                await pedir(base, "docente", "POST", "escritorios/mio/apagar", {})
                for rol, textos in esperado.items():
                    assert await ve(base, rol) == textos, (rol, await ve(base, rol))
                x = await pedir(base, "alumno", "GET", "estado")
                assert all(e["motivo_parada"]["cuando"] > 1e9 for e in x["escritorios"] if e["id"] != "quieto"), x["escritorios"]
            # Se guarda: sigue ahí al volver a arrancar el portal.
            async with rust(datos) as base:
                assert await ve(base, "alumno") == esperado["alumno"]
                await pedir(base, "alumno", "POST", "escritorios/mio/encender", {})
                assert "mio" not in await ve(base, "alumno")
                await pedir(base, "alumno", "DELETE", "escritorios/suyo")
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                filas = dict(db.execute("SELECT escritorio,motivo FROM paradas"))
                assert "mio" not in filas and filas["cortado"] == "persona", filas
                hay = {i for i, in db.execute("SELECT id FROM escritorios")}
                assert filas.keys() <= hay, (filas, hay)


if __name__ == "__main__":
    asyncio.run(principal())
