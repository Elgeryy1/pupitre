"""Emisión privada de fichas de recuperación sobre SMTP ficticio."""
import asyncio
from contextlib import closing
import re
import sqlite3
import time

import aiohttp
from correo_smtp import DESTINO, ajuste, relay
from solo_base import igual, portales, rust
from vdi.acceso_cuentas import huella
from vdi.almacen import cifrar


RUTA = "acceso/recuperar"
DIRECCION = "https://portal.example.test"
BIEN = 200, {"ok": True}


def preparar(a, servidor):
    a.ajustar("correo", ajuste(servidor, "no"))
    a.ajustar("direccion", DIRECCION)
    a.hacer("UPDATE personas SET correo=? WHERE id IN (3,4)", DESTINO)
    a.hacer("UPDATE personas SET clave=? WHERE id=4", cifrar("Anterior 12 de prueba"))


async def pedir(cliente, base, cuenta, origen=True):
    h = {"Origin": base} if origen else {}
    async with cliente.post(base + "/api/" + RUTA, json={"cuenta": cuenta}, headers=h) as r:
        assert not r.headers.getall("Set-Cookie", [])
        return r.status, await r.json()


async def mensajes(servidor, n):
    async with asyncio.timeout(6):
        while len(servidor.mensajes) < n:
            await asyncio.sleep(.02)
    assert len(servidor.mensajes) == n


def ficha(correo):
    mensaje, cifrado = correo
    assert not cifrado
    assert mensaje["Subject"] == "Contraseña nueva en Pupitre"
    cuerpo = mensaje.get_body(preferencelist=("plain",)).get_content()
    codigo = re.search(re.escape(DIRECCION) + r"/#recuperar/([a-zA-Z0-9_-]{43})", cuerpo)
    assert codigo
    return codigo[1]


def comprobar(db, codigo, anterior, persona=4):
    filas = db.execute("SELECT persona,huella,caduca FROM fichas WHERE tipo='clave' AND persona=?", (persona,)).fetchall()
    assert len(filas) == 1
    pid, h, caduca = filas[0]
    assert (pid, h) == (persona, huella("clave", codigo))
    assert 1790 < caduca - time.time() <= 1800
    if anterior:
        assert not db.execute("SELECT 1 FROM fichas WHERE huella=?", (huella("clave", anterior),)).fetchone()


async def paridad(cliente):
    async with portales() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            await igual(cliente, original, base, sesiones, None, "POST", RUTA, {"cuenta": "nadie"}, 409)
    with relay(esperar=True) as servidor:
        async with portales(lambda a: preparar(a, servidor)) as (a, original, datos, _):
            ultimas = []
            async with rust(datos) as base:
                for n, url in enumerate((original, base), 1):
                    servidor.responder.clear()
                    assert (await pedir(cliente, url, "alumno", origen=False))[0] == 403
                    for cuenta in ("desconocido", "docente", "", DESTINO.upper()):
                        assert await pedir(cliente, url, cuenta) == BIEN
                    await mensajes(servidor, n * 2 - 1)
                    primera = ficha(servidor.mensajes[-1])
                    # El servidor de correo todavía no ha aceptado DATA.
                    async with asyncio.timeout(2):
                        async with cliente.get(url + "/api/yo") as r:
                            assert r.status == 200
                    servidor.responder.set()
                    assert await pedir(cliente, url, "alumno") == BIEN
                    await mensajes(servidor, n * 2)
                    ultima = ficha(servidor.mensajes[-1])
                    assert primera != ultima and str(servidor.mensajes[-1][0]["To"]) == DESTINO
                    ultimas.append((ultima, primera))
            comprobar(a.db, *ultimas[0])
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                comprobar(db, *ultimas[1])
                assert not db.execute("SELECT 1 FROM fichas WHERE persona=3").fetchone()


async def limites(cliente):
    with relay() as servidor:
        clave = cifrar("Anterior 12 de prueba")

        def muchas(a):
            preparar(a, servidor)
            for n in range(6):
                persona = a.crear_persona(f"cuenta{n}", f"Cuenta {n}", "A", "alumno", cifrada=clave)[0]
                a.hacer("UPDATE personas SET correo='grupo@example.test' WHERE id=?", persona)

        async with portales(muchas) as (_, _, datos, _):
            async with rust(datos) as base:
                assert await pedir(cliente, base, "grupo@example.test") == BIEN
                await mensajes(servidor, 5)
                for n in range(29):
                    assert await pedir(cliente, base, f"desconocida{n}") == BIEN
                assert (await pedir(cliente, base, "grupo@example.test"))[0] == 429
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                assert db.execute("SELECT count(*) FROM fichas WHERE tipo='clave'").fetchone() == (5,)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await paridad(cliente)
        await limites(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
