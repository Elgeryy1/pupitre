"""Cambio de correo propio con un relay SMTP ficticio y fichas de confirmación."""
import asyncio
from contextlib import closing
import hashlib
import re
import sqlite3
import time

import aiohttp
from correo_smtp import ajuste, relay
from solo_base import igual, portales, registro, rust
from vdi.almacen import cifrar

RUTA = "acceso/cuenta/correo"
CONFIRMAR = "acceso/correo/confirmar"
ANTERIOR = "anterior@example.test"
NUEVO = "nuevo@example.test"
OTRO = "otro@example.test"
BASE = "https://pupitre.example.test"
CLAVE = "contraseña ficticia de la prueba"


def cuentas(a):
    a.hacer("UPDATE personas SET clave=?,correo=? WHERE usuario='alumno'", cifrar(CLAVE), ANTERIOR)
    a.hacer("UPDATE personas SET correo=? WHERE usuario IN ('gestor','docente')", ANTERIOR)
    a.hacer("""INSERT INTO plazos(huella,fin,abierta,proveedor)
               SELECT s.huella,s.caduca,?, 'proveedor-de-prueba' FROM sesiones s
               JOIN personas p ON p.id=s.persona WHERE p.usuario='docente'""", time.time() - 3)
    a.hacer("""INSERT INTO plazos(huella,fin,abierta,proveedor)
               SELECT s.huella,s.caduca,?, 'proveedor-de-prueba' FROM sesiones s
               JOIN personas p ON p.id=s.persona WHERE p.usuario='gestor'""", time.time() - 620)


def ajustar(a, cfg):
    cuentas(a)
    a.ajustar("direccion", BASE)
    a.ajustar("correo", cfg)


async def pedir(cliente, base, cuerpo, sesion=None, ruta=RUTA):
    h = {"Origin": base}
    if sesion:
        h["Cookie"] = "vdi_sesion=" + sesion
    async with cliente.post(base + "/api/" + ruta, headers=h, json=cuerpo) as r:
        return r.status, await r.json()


def codigo(m, destino, usuario):
    texto = m.get_body().get_content()
    assert str(m["To"]) == destino and m["Subject"] == "Confirma tu correo en Pupitre"
    assert f"«{usuario}»" in texto and "Vale 24 horas." in texto
    return re.search(rf"{re.escape(BASE)}/#correo/([A-Za-z0-9_-]{{43}})\b", texto)[1]


def correo(bd, usuario="alumno"):
    return bd.execute("SELECT correo FROM personas WHERE usuario=?", (usuario,)).fetchone()[0]


async def validar(cliente):
    async with portales(cuentas) as (a, original, datos, sesiones):
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            # Una sesión de administración viendo el portal como la persona afectada.
            sesiones["suplente"] = a.abrir_sesion(a.uno("SELECT id FROM personas WHERE usuario='alumno'")["id"])
            h = hashlib.sha256(sesiones["suplente"].encode()).hexdigest()
            bd.execute("INSERT INTO sesiones VALUES(?,?,?)", tuple(a.uno("SELECT * FROM sesiones WHERE huella=?", h).values()))
            for b in (a.db, bd):
                b.execute("""INSERT INTO suplencias(huella,admin,volver)
                             SELECT ?,p.id,s.huella FROM personas p JOIN sesiones s ON s.persona=p.id
                             WHERE p.usuario='admin'""", (h,))
                b.commit()
        async with rust(datos) as base:
            async def comprobar(rol, d, estado):
                return await igual(cliente, original, base, sesiones, rol, "POST", RUTA, d, estado)

            await comprobar(None, {"correo": NUEVO}, 401)
            await comprobar("suplente", {"correo": "", "clave": CLAVE}, 403)
            for valor in ("x", "a@b", "a@b.c\r\nBcc: extra@example.test", "a b@c.de", "<a@b.cd>"):
                await comprobar("alumno", {"correo": valor, "clave": CLAVE}, 400)
            await comprobar("alumno", {"correo": NUEVO, "clave": "mal"}, 403)
            await comprobar("alumno", {"correo": NUEVO}, 403)
            await comprobar("gestor", {"correo": ""}, 403)
            await comprobar("admin", {"correo": ""}, 403)
            await comprobar("alumno", {"correo": NUEVO, "clave": CLAVE}, 409)
            assert await comprobar("docente", {"correo": ""}, 200) == {"ok": True, "enviado": False}
            assert await comprobar("alumno", {"correo": " ", "clave": CLAVE}, 200) == {"ok": True, "enviado": False}
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert correo(bd) == correo(a.db) == ""
            assert correo(bd, "docente") == correo(a.db, "docente") == ""
            assert correo(bd, "gestor") == correo(a.db, "gestor") == ANTERIOR
            assert registro(a.db) == registro(bd)


async def aceptar(cliente):
    with relay() as s:
        cfg = ajuste(s, "no")

        def preparar(a):
            ajustar(a, cfg)
            a.ajustar("condiciones", {"activas": True, "version": 2})

        async with portales(preparar) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                ficheros = []
                for url in (original, base):
                    sesion = sesiones["alumno"]
                    for destino in (NUEVO, OTRO):
                        assert await pedir(cliente, url, {"correo": f" {destino} ", "clave": CLAVE}, sesion) == (
                            200, {"ok": True, "enviado": True})
                    primera, segunda = (codigo(m, destino, "alumno") for (m, _), destino in zip(s.mensajes[-2:], (NUEVO, OTRO)))
                    ficheros.extend((primera, segunda))
                    assert primera != segunda
                    async with cliente.get(url + "/api/acceso/cuenta", headers={"Cookie": "vdi_sesion=" + sesion}) as r:
                        d = await r.json()
                        assert r.status == 200 and d["esperando"] == OTRO and d["correo"] == ANTERIOR
                    assert (await pedir(cliente, url, {"ficha": primera}, ruta=CONFIRMAR))[0] == 410
                    assert await pedir(cliente, url, {"ficha": segunda}, ruta=CONFIRMAR) == (200, {"ok": True})
                    assert (await pedir(cliente, url, {"ficha": segunda}, ruta=CONFIRMAR))[0] == 410
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                assert correo(bd) == correo(a.db) == OTRO
                assert registro(bd) == registro(a.db)
            assert all(ficha.encode() not in (datos / "portal.db").read_bytes() for ficha in ficheros)
        assert len(s.mensajes) == 4


async def rechazar(cliente, obligatorio):
    with relay(rechaza="mensaje") as s:
        def preparar(a):
            ajustar(a, ajuste(s, "no"))
            if obligatorio:
                a.ajustar("correo_obligatorio", ["alumno"])
                a.hacer("UPDATE personas SET correo='',correo_pedido=? WHERE usuario='alumno'", time.time() - 5)

        esperado = (200, {"ok": True, "enviado": False, "fallo": True}) if obligatorio else (
            502, {"error": "El servidor de correo no ha aceptado el mensaje."})
        async with portales(preparar) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                for url in (original, base):
                    assert await pedir(cliente, url, {"correo": NUEVO, "clave": CLAVE}, sesiones["alumno"]) == esperado
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                for b in (bd, a.db):
                    assert correo(b) == ("" if obligatorio else ANTERIOR)
                    assert b.execute("SELECT COUNT(*) FROM fichas WHERE tipo='correo'").fetchone()[0] == 0
        assert not s.mensajes


async def limites(cliente):
    with relay(esperar=True) as s:
        async with portales(lambda a: ajustar(a, ajuste(s, "no"))) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                # El SMTP aguarda tras recibir DATA; otras conexiones siguen atendidas.
                d = {"correo": NUEVO, "clave": CLAVE}
                p = asyncio.create_task(pedir(cliente, base, d, sesiones["alumno"]))
                try:
                    assert await asyncio.to_thread(s.destino.wait, 3)
                    h = {"Cookie": "vdi_sesion=" + sesiones["alumno"]}
                    async with cliente.get(base + "/api/acceso/cuenta", headers=h, timeout=aiohttp.ClientTimeout(total=2)) as r:
                        assert r.status == 200 and (await r.json())["esperando"] == NUEVO
                finally:
                    s.responder.set()
                assert await p == (200, {"ok": True, "enviado": True})
                for _ in range(4):
                    assert (await pedir(cliente, base, d, sesiones["alumno"]))[0] == 200
                assert (await pedir(cliente, base, d, sesiones["alumno"]))[0] == 429
            assert len(s.mensajes) == 5
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                assert bd.execute("SELECT COUNT(*) FROM fichas WHERE tipo='correo'").fetchone()[0] == 1


async def reversion(cliente):
    with relay() as s:
        def preparar(a):
            ajustar(a, ajuste(s, "no"))
            a.hacer("""INSERT INTO fichas(huella,tipo,persona,caduca,datos)
                       SELECT 'ficha-preparada','correo',id,?,?
                       FROM personas WHERE usuario='alumno'""",
                    time.time() + 300, '{"correo":"anterior@example.test"}')

        async with portales(preparar) as (_, _, datos, sesiones):
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                bd.executescript("""CREATE TRIGGER rechazo_correo BEFORE INSERT ON fichas
                                     WHEN NEW.tipo='correo' BEGIN
                                         SELECT RAISE(ABORT,'fallo de prueba');
                                     END;""")
            async with rust(datos) as base:
                assert (await pedir(cliente, base, {"correo": NUEVO, "clave": CLAVE},
                                    sesiones["alumno"]))[0] == 500
                assert not s.ordenes
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                assert correo(bd) == ANTERIOR
                assert bd.execute("SELECT huella FROM fichas WHERE tipo='correo'").fetchall() == [
                    ("ficha-preparada",)]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        await validar(cliente)
        await aceptar(cliente)
        for obligatorio in (False, True):
            await rechazar(cliente, obligatorio)
        await limites(cliente)
        await reversion(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
