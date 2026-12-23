"""Aplazamiento, caducidad y confirmación de correo sobre fichas ficticias."""
import asyncio
from contextlib import closing
import json
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.acceso_cuentas import huella


LUEGO = "acceso/cuenta/correo/luego"
CONFIRMAR = "acceso/correo/confirmar"
DIA = 86400


def preparar(a):
    a.ajustar("correo", {"servidor": "correo.test"})
    a.ajustar("direccion", "https://portal.test")
    a.ajustar("correo_obligatorio", ["alumno", "docente"])
    ahora = time.time()
    a.hacer("UPDATE personas SET correo_pedido=? WHERE id=4", ahora - DIA)
    a.hacer("UPDATE personas SET correo_pedido=? WHERE id=3", ahora - 8 * DIA)
    a.hacer("UPDATE personas SET cambiar=1 WHERE id=2")
    borrada = a.crear_persona("borrada", "Borrada", "A", "alumno", cifrada="externa$$")[0]
    contenido = json.dumps({"correo": "nueva@centro.test"})
    for ficha, tipo, datos, persona, caduca in (
        ("concurrente", "correo", contenido, 4, ahora + DIA),
        ("despues-del-freno", "correo", contenido, 3, ahora + DIA),
        ("caducada", "correo", contenido, 4, ahora - DIA),
        ("tipo-distinto", "clave", "{}", 4, ahora + DIA),
        ("sin-persona", "correo", contenido, None, ahora + DIA),
        ("cuenta-borrada", "correo", contenido, borrada, ahora + DIA),
    ):
        a.hacer("INSERT INTO fichas VALUES(?,?,?,?,?)", huella("correo", ficha), tipo, persona, datos, caduca)
    a.hacer("DELETE FROM personas WHERE id=?", borrada)
    assert a.uno("SELECT 1 FROM fichas WHERE huella=?", huella("correo", "cuenta-borrada")) is None


async def post(cliente, base, ruta, ficha=None, sesion=None):
    h = {"Origin": base}
    if sesion:
        h["Cookie"] = "vdi_sesion=" + sesion
    async with cliente.post(base + "/api/" + ruta, headers=h, json={"ficha": ficha}) as r:
        return r.status, await r.json()


async def probar(cliente):
    async with portales(preparar) as (a, original, datos, sesiones):
        anterior = time.time()
        async with rust(datos) as base:
            for rol, codigo in (("alumno", 200), ("docente", 409), ("gestor", 403), ("admin", 200), (None, 401)):
                await igual(cliente, original, base, sesiones, rol, "POST", LUEGO, {}, codigo)
            posterior = time.time()
            invalidas = ("caducada", "tipo-distinto", "cuenta-borrada", "x" * 200, [], None)
            for ficha in invalidas:
                await igual(cliente, original, base, sesiones, None, "POST", CONFIRMAR, {"ficha": ficha}, 410)
            for url in (original, base):
                perdidas = [
                    await cliente.post(url + "/api/" + CONFIRMAR, json={"ficha": "concurrente"}),
                    await cliente.post(url + "/api/" + CONFIRMAR, headers={"Origin": url}, data="{}"),
                ]
                for r, codigo in zip(perdidas, (403, 415)):
                    async with r:
                        assert r.status == codigo
                respuestas = await asyncio.gather(*(
                    post(cliente, url, CONFIRMAR, "concurrente", sesiones["admin"]) for _ in range(3)
                ))
                assert sorted(codigo for codigo, _ in respuestas) == [200, 410, 410]
            for _ in range(30 - len(invalidas) - 2):
                await igual(cliente, original, base, sesiones, None, "POST", CONFIRMAR, {"ficha": "ajena"}, 410)
            for url in (original, base):
                codigo, error = await post(cliente, url, CONFIRMAR, "otra")
                assert codigo == 429 and error["error"].startswith("Demasiados intentos. Espera ")
            await igual(
                cliente, original, base, sesiones, None, "POST", CONFIRMAR,
                {"ficha": "despues-del-freno"}, 200,
            )
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT id,correo FROM personas ORDER BY id").fetchall() == [
                (1, ""), (2, ""), (3, "nueva@centro.test"), (4, "nueva@centro.test"),
            ]
            for id, hasta in db.execute("SELECT id,correo_luego FROM personas"):
                if id in (1, 4):
                    assert anterior + DIA / 2 <= hasta <= posterior + DIA / 2, hasta
                else:
                    assert not hasta
            assert registro(db) == registro(a.db)
            assert [r[:2] for r in registro(db)] == [
                ("alumno", "Confirma su correo"), ("docente", "Confirma su correo"),
            ]
            assert db.execute("SELECT tipo FROM fichas ORDER BY tipo").fetchall() == [
                ("clave",), ("correo",), ("correo",),
            ]


async def suplencia(cliente):
    async with portales(preparar) as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for url in (original, base):
                cab = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"]}
                async with cliente.post(url + "/api/personas/4/ver-como", headers=cab, json={}) as r:
                    assert r.status == 200
                    suplente = r.cookies["vdi_sesion"].value
                codigo, error = await post(cliente, url, LUEGO, sesion=suplente)
                assert codigo == 403 and error["error"] == (
                    "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto."
                )


async def fallo(cliente):
    async with portales(preparar) as (_, _, datos, _):
        ruta = datos / "portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript(
                "CREATE TRIGGER rechazo BEFORE INSERT ON registro "
                "BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END"
            )
        async with rust(datos) as base:
            assert (await post(cliente, base, CONFIRMAR, "sin-persona"))[0] == 410
            codigo, error = await post(cliente, base, CONFIRMAR, "concurrente")
            assert codigo == 500 and "fallo de prueba" not in error["error"]
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT correo FROM personas WHERE id=4").fetchone() == ("",)
            assert db.execute(
                "SELECT 1 FROM fichas WHERE huella=?", (huella("correo", "concurrente"),)
            ).fetchone() == (1,)
            assert db.execute(
                "SELECT 1 FROM fichas WHERE huella=?", (huella("correo", "sin-persona"),)
            ).fetchone() == (1,)
            assert not registro(db)
            db.execute("DROP TRIGGER rechazo")
            db.commit()
        async with rust(datos) as base:
            assert await post(cliente, base, CONFIRMAR, "concurrente") == (200, {"ok": True})


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)
        await suplencia(cliente)
        await fallo(cliente)


asyncio.run(principal())
