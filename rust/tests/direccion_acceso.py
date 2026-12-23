"""Dirección pública de acceso con paridad HTTP y reversión del registro."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import ROLES, igual, portales, registro, rust


RUTA = "acceso/ajustes/direccion"


async def probar(cliente):
    async with portales() as (a, original, datos, sesiones):
        archivo = datos / "portal.db"
        async with rust(datos) as base:
            for rol in (*ROLES[1:], None):
                await igual(
                    cliente, original, base, sesiones, rol, "POST", RUTA,
                    {"direccion": "https://centro.test"}, 403 if rol else 401,
                )
            for v, esperado in (
                ("  HTTPS://pupitre.test:443///  ", "HTTPS://pupitre.test:443"),
                ("http://127.0.0.1:8088", "http://127.0.0.1:8088"),
                ("https://[::1]:65535/", "https://[::1]:65535"),
                ("http://[fe80::1%25eth0]", "http://[fe80::1%25eth0]"),
                ("https://enseñanza.test", "https://enseñanza.test"),
                ("", ""),
                (None, ""),
                (7, ""),
                ("https://centro.test", "https://centro.test"),
            ):
                await igual(
                    cliente, original, base, sesiones, "admin", "POST", RUTA,
                    {"direccion": v}, 200,
                )
                ficha = await igual(
                    cliente, original, base, sesiones, "admin", "GET", "acceso/ajustes",
                    estado=200,
                )
                assert ficha["direccion"] == esperado
            for v in (
                "ftp://centro.test", "https://", "https://:443",
                "https://u:p@centro.test", "https://centro.test/otra",
                "https://centro.test/?a=b", "https://centro.test#entrada",
                "https://centro.test:65536", "https://centro.test:-1",
                "https://centro.test:no", "https://[127.0.0.1]",
                "https://[::1", "https://pupitre.test\notro",
                "https://" + "a" * 293,
            ):
                await igual(
                    cliente, original, base, sesiones, "admin", "POST", RUTA,
                    {"direccion": v}, 400,
                )
            # Python admite varios de estos delimitadores; aquí se exige un origen inequívoco.
            h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            for v in (
                "https://@centro.test", "https://centro.test?",
                "https://centro.test#", "https://centro.test:",
                "https://centro.test\\", "https://centro%2ftest",
                "https://centro.test：443",
            ):
                async with cliente.post(base + "/api/" + RUTA, headers=h, json={"direccion": v}) as r:
                    assert r.status == 400, (v, await r.text())
        with closing(sqlite3.connect(archivo)) as db:
            assert registro(db) == registro(a.db)
            assert json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='direccion'").fetchone()[0]) == "https://centro.test"
            db.execute("""
                CREATE TRIGGER fallo_direccion BEFORE INSERT ON registro
                WHEN NEW.que='Cambia la dirección del portal'
                BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END
            """)
            db.commit()
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            async with cliente.post(base + "/api/" + RUTA, headers=h, json={"direccion": "https://otra.test"}) as r:
                assert r.status == 500, await r.text()
            ficha = await igual(cliente, original, base, sesiones, "admin", "GET", "acceso/ajustes", estado=200)
            assert ficha["direccion"] == "https://centro.test"
        with closing(sqlite3.connect(archivo)) as db:
            assert registro(db) == registro(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)


asyncio.run(principal())
