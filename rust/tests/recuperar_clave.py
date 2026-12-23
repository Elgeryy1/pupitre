"""Paridad, concurrencia y reversión al usar fichas ficticias de recuperación."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.acceso_cuentas import huella
from vdi.almacen import cifrar, coincide


RUTA = "acceso/recuperar/poner"
ACTUAL = "Anterior 12 de prueba"
USADA = "Vieja 01 de prueba"
NUEVA = "Contraseña 34 de prueba"


def preparar(a):
    a.hacer("UPDATE personas SET clave=? WHERE id IN (2,4)", cifrar(ACTUAL))
    a.hacer("UPDATE personas SET activa=0 WHERE id=2")
    a.ajustar("politica:general", {"largo": 10, "numero": 2, "ultimas": 2, "sin_usuario": True})
    a.hacer("INSERT INTO claves_antes(persona,clave) VALUES(4,?)", cifrar(USADA))
    ahora = time.time()
    a.hacer(
        "INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca) VALUES('ficticia','Prueba','1234',4,?,?)",
        ahora, ahora + 3600,
    )
    for codigo, tipo, persona, caduca in (
        ("valida", "clave", 4, ahora + 3600),
        ("otra-de-la-cuenta", "correo", 4, ahora + 3600),
        ("caducada", "clave", 4, ahora - 3600),
        ("tipo-ajeno", "correo", 3, ahora + 3600),
        ("externa", "clave", 3, ahora + 3600),
        ("desactivada", "clave", 2, ahora + 3600),
    ):
        a.hacer("INSERT INTO fichas VALUES(?,?,?,'{}',?)", huella("clave", codigo), tipo, persona, caduca)


async def pedir(cliente, base, ficha, nueva, origen=True):
    h = {"Origin": base} if origen else {}
    async with cliente.post(base + "/api/" + RUTA, json={"ficha": ficha, "nueva": nueva}, headers=h) as r:
        assert not r.headers.getall("Set-Cookie", [])
        return r.status, await r.json()


def comprobar(db):
    clave, cambiar = db.execute("SELECT clave,cambiar FROM personas WHERE id=4").fetchone()
    assert coincide(NUEVA, clave) and cambiar == 0
    for tabla in ("sesiones", "claves_api", "fichas"):
        assert not db.execute(f"SELECT 1 FROM {tabla} WHERE persona=4").fetchone()
    for codigo in ("desactivada", "externa"):
        assert not db.execute("SELECT 1 FROM fichas WHERE huella=?", (huella("clave", codigo),)).fetchone()
    assert db.execute("SELECT 1 FROM fichas WHERE huella=?", (huella("clave", "tipo-ajeno"),)).fetchone()


async def paridad(cliente):
    async with portales(preparar) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            for f in ("caducada", "tipo-ajeno", None, [], "x" * 200):
                await igual(cliente, original, base, sesiones, None, "POST", RUTA, {"ficha": f, "nueva": NUEVA}, 410)
            for clave in ("poca", None, "Sin cifras", "alumno 12 de prueba", USADA, ACTUAL):
                await igual(cliente, original, base, sesiones, None, "POST", RUTA, {"ficha": "valida", "nueva": clave}, 400)
            for f in ("externa", "desactivada"):
                await igual(cliente, original, base, sesiones, None, "POST", RUTA, {"ficha": f, "nueva": NUEVA}, 410)
            for url in (original, base):
                assert (await pedir(cliente, url, "valida", NUEVA, origen=False))[0] == 403
                respuestas = await asyncio.gather(*(pedir(cliente, url, "valida", NUEVA) for _ in range(2)))
                assert sorted(respuestas) == [
                    (200, {"usuario": "alumno"}), (410, {"error": "El enlace ya no vale. Pide otro."}),
                ]
        comprobar(a.db)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            comprobar(db)
            assert registro(db) == registro(a.db)


async def recuperacion(cliente):
    async with portales(preparar) as (_, _, datos, _):
        archivo = datos / "portal.db"
        with closing(sqlite3.connect(archivo)) as db:
            db.executescript("""
                CREATE TRIGGER fallo_recuperar BEFORE INSERT ON registro
                WHEN NEW.que='Recupera su contraseña por correo'
                BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END;
            """)
        async with rust(datos) as base:
            assert (await pedir(cliente, base, "valida", NUEVA))[0] == 500
        with closing(sqlite3.connect(archivo)) as db:
            assert coincide(ACTUAL, db.execute("SELECT clave FROM personas WHERE id=4").fetchone()[0])
            assert db.execute("SELECT 1 FROM sesiones WHERE persona=4").fetchone()
            assert db.execute("SELECT 1 FROM claves_api WHERE persona=4").fetchone()
            assert db.execute("SELECT 1 FROM fichas WHERE huella=?", (huella("clave", "valida"),)).fetchone()
            db.execute("DROP TRIGGER fallo_recuperar")
        async with rust(datos) as base:
            assert await pedir(cliente, base, "valida", NUEVA) == (200, {"usuario": "alumno"})


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await paridad(cliente)
        await recuperacion(cliente)


asyncio.run(principal())
