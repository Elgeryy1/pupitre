"""Ajustes de SSH y webs en los portales sin puertos de entradas."""
import asyncio
from contextlib import closing, contextmanager
import json
import socket
import sqlite3

import aiohttp
from entradas_base import LARGO, pareja, preparar as entradas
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


async def oye(puerto):
    try:
        (await asyncio.open_connection("127.0.0.1", puerto))[1].close()
        return True
    except OSError:
        return False


@contextmanager
def ocupados(*puertos):
    l = []
    try:
        for p in puertos:
            s = socket.create_server(("127.0.0.1", p))
            l.append(s)
        yield
    finally:
        for s in l:
            s.close()


async def activar(cliente):
    """Activar abre el puerto de verdad. Si lo tiene otro programa, se dice y todo queda como estaba."""
    async with pareja(cliente, activar=None) as x:
        ssh = [x.b + LARGO * k for k in (0, 1)]
        for si in ({"ssh": False, "web": False}, {"web": True}):
            await x.pide("admin", "POST", RUTA, si, 200)
        g = await x.pide("admin", "GET", RUTA, estado=200)
        assert g[1]["web"]["activa"] and g[1]["ssh"]["puede"] and not g[1]["ssh"]["activa"]
        with ocupados(*ssh):
            r = await x.pide("admin", "POST", RUTA, {"ssh": True}, 409)
            assert "lo ocupa otro programa" in r[1]["error"]
            assert (await x.uno(1, "admin", "POST", RUTA, {"ssh": True, "web": False, "quien": {"ssh": lista_rol()}}))[0] == 409
            final = (await x.uno(1, "admin", "GET", RUTA))[1]
            assert final == g[1], (final, g[1])
            await x.pide("docente", "POST", "entradas/e/web", {"puerto": 8000}, 200)
        await x.pide("admin", "POST", RUTA, {"ssh": True}, 200)
        assert [await oye(p) for p in ssh] == [True, True]
        for _ in range(3):      # repetirlo no lo vuelve a abrir
            await x.pide("admin", "POST", RUTA, {"ssh": True, "web": True}, 200)
        r = [(await x.uno(k, "admin", "GET", "registro"))[1]["filas"] for k in (0, 1)]
        r = [[f["que"] for f in l if "ctiva" in f["que"]] for l in r]
        assert r[0] == r[1] and len(r[1]) == 2, r
        # Muchas órdenes a la vez: al acabar, lo que se escucha es lo que dicen los ajustes
        await asyncio.gather(*(x.uno(1, "admin", "POST", RUTA, {"ssh": bool(n % 2)}) for n in range(12)))
        si = (await x.uno(1, "admin", "GET", RUTA))[1]["ssh"]["activa"]
        assert await oye(ssh[1]) == si


def lista_rol():
    return [{"con": "rol", "valor": "alumno"}]


def activas(a):
    entradas(a)
    a.ajustar("entradas", {"ssh": True, "web": True})


async def arrancar(cliente):
    """Al arrancar se abre lo activado. Con el puerto de SSH ocupado, el portal y las webs siguen."""
    guarda = []

    def ocupa(m, _):
        s = ocupados(m.b + LARGO)
        s.__enter__()
        guarda.append(s)

    try:
        async with pareja(cliente, activas, activar=None, antes=ocupa) as x:
            assert (await x.uno(1, "docente", "POST", "entradas/e/web", {"puerto": 8000}))[0] == 200
            guarda.pop().__exit__(None, None, None)
            assert (await x.uno(1, "admin", "POST", RUTA, {"ssh": True}))[0] == 200
            assert await oye(x.b + LARGO)
            clave = (x.datos / "clave-ssh")
            assert clave.stat().st_mode & 0o777 == 0o600
    finally:
        for s in guarda:
            s.__exit__(None, None, None)
    async with pareja(cliente, activas, activar=None) as x:
        assert await oye(x.b + LARGO)
        assert (await x.uno(1, "docente", "POST", "entradas/e/web", {"puerto": 8000}))[0] == 200


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)
        await activar(cliente)
        await arrancar(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
