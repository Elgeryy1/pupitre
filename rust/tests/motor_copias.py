"""Copias, recuperación y comprobación con libvirt de verdad y su controlador de pruebas, que no lee, escribe ni copia discos:
aquí se ve que un fallo del motor no estropea nada. Lo que sale bien se prueba en `solo/copias/reales.rs`."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager, closing
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import sys
import time

import aiohttp
from copias_solo import Lado, envejecer, filas, firmar, foto, solo
from motor_solo import UUID
from solo_base import arrancar

os.environ["VDI_PRUEBA_PRISA"] = "1"
GALLETAS = {rol: rol.ljust(43, "x") for rol in ("alumno", "docente", "gestor", "admin")}
ESCRITORIOS = "SELECT id,estado,volumen,generacion FROM escritorios ORDER BY id"
NUESTROS = "SELECT volumen FROM sobrantes WHERE volumen LIKE 'vdi-prueba-%' OR volumen LIKE 'vdi-copia-%' OR volumen LIKE '%-g2.qcow2'"


def cambiar(datos, *ordenes):
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        for o in ordenes:
            db.execute(*o) if isinstance(o, tuple) else db.execute(o)


def con_uuid(datos):
    cambiar(datos, *(("INSERT INTO sesiones SELECT ?,id,? FROM personas WHERE usuario=?", (hashlib.sha256(g.encode()).hexdigest(), time.time() + 9999, rol))
                     for rol, g in GALLETAS.items()))
    cambiar(datos, *((f"UPDATE escritorios SET uuid='{UUID}{n}',so='linux' WHERE id='{i}'") for n, i in enumerate("efg")))


@asynccontextmanager
async def con_copia(cliente):
    """Una copia buena, hecha con el motor simulado. Después el portal vuelve con libvirt."""
    os.environ.pop("PUPITRE_LIBVIRT", None)
    async with solo(cliente, antes=con_uuid) as (abrir, datos):
        async with abrir() as r:
            buena = envejecer(await r.copia(), 1)
        # El controlador de pruebas solo tiene los discos «vdi-…»: la plantilla de fábrica usa uno de esos.
        cambiar(datos, ("INSERT OR REPLACE INTO ajustes VALUES('copias',?)", (json.dumps({"conservar": 1}),)),
                "UPDATE plantillas SET volumen='vdi-fabrica' WHERE id='debian13xfce'")
        os.environ["PUPITRE_LIBVIRT"] = "test:///default"
        yield abrir, datos, buena


async def quieto(r, i, estado, s=15):
    fin = time.monotonic() + s
    while True:
        e = next((e for e in (await r("GET", "estado"))["escritorios"] if e["id"] == i), None)
        if e and e["estado"] == estado:
            return e
        assert time.monotonic() < fin, (i, e)
        await asyncio.sleep(.05)


async def copias(cliente):
    async with con_copia(cliente) as (abrir, datos, buena):
        antes, escritorios = foto(buena), filas(datos / "portal.db", ESCRITORIOS)
        async with abrir() as r:
            # Sin permiso no se hace, ni se recupera, ni se comprueba.
            for galleta, cod in ((GALLETAS["alumno"], 403), (GALLETAS["docente"], 403), (GALLETAS["gestor"], 403), ("x" * 43, 401)):
                otro = Lado(cliente, r.url, galleta, r.c)
                for ruta, d in (("copias", {}), (f"copias/{buena.name}/recuperar", {"escritorio": "e"}), ("cuidado/comprobar", {})):
                    await otro("POST", ruta, d, cod)
            # Libvirt no deja leer ningún disco: no hay copia, y la buena sigue aunque solo se conserve una.
            for _ in range(2):
                assert await r.copia(ok=False) == "No se ha podido copiar ningún disco. No se ha guardado la copia."
                assert [x.name for x in r.c.iterdir()] == [buena.name] and foto(buena) == antes
            # Una que no cabe se rechaza antes de tocar nada.
            enorme = buena.with_name("copia-20200102-000000")
            shutil.copytree(buena, enorme)
            m = json.loads((enorme / "manifiesto.json").read_text())
            for d in m["discos"]:
                d["largo"] = 1 << 50
            firmar(enorme, m)
            x = await r("POST", f"copias/{enorme.name}/recuperar", {"escritorio": "e"}, 409)
            assert "No queda sitio en el servidor." in str(x), x
            # No se puede mirar si la plantilla es la de la copia: se deja antes de tocar el escritorio.
            assert "El detalle está en el registro" in await r.recuperar(buena, "e", ok=False)
            assert not (await quieto(r, "e", "apagado"))["aviso"]
            # Uno en marcha no se cambia.
            await r("POST", "escritorios/f/encender")
            await quieto(r, "f", "listo")
            await r("POST", f"copias/{buena.name}/recuperar", {"escritorio": "f"}, 409)
            await quieto(r, "f", "listo")
        # Solo ha cambiado el estado del que está en marcha.
        assert [(x[0], *x[2:]) for x in filas(datos / "portal.db", ESCRITORIOS)] == [(x[0], *x[2:]) for x in escritorios]
        assert not filas(datos / "portal.db", NUESTROS)
        # Borrado con su plantilla: hay que subir los dos discos y falla el primero. No vuelve a medias.
        cambiar(datos, "DELETE FROM puntos", "DELETE FROM escritorios", "DELETE FROM plantillas WHERE id='base'")
        async with abrir() as r:
            await r.recuperar(buena, "g", ok=False)
        assert not filas(datos / "portal.db", ESCRITORIOS) and not filas(datos / "portal.db", "SELECT 1 FROM plantillas WHERE id='base'")
        assert not filas(datos / "portal.db", "SELECT * FROM sobrantes") and foto(buena) == antes


async def comprobada(r, n):
    for _ in range(600):
        c = await r("GET", "cuidado")
        if c["comprobando"] is None and len(c["historial"]) >= n:
            return c["historial"][0]
        await asyncio.sleep(.05)
    raise AssertionError(c)


async def comprobacion(cliente):
    async with con_copia(cliente) as (abrir, datos, buena):
        async with abrir() as r:
            # La máquina arranca, pero este controlador no tiene a nadie dentro.
            await r("POST", "cuidado/comprobar", {}, 202)
            assert (await r("POST", "cuidado/comprobar", {}, None))[0] in (409, 202)
            x = await comprobada(r, 1)
            assert (x["resultado"], x["que"]) == ("mal", "escritorio") and "no contesta" in x["texto"], x
            await comprobada(r, 1)
            await r("POST", "cuidado/comprobar", {"copia": True}, 202)
            for _ in range(200):
                x = await comprobada(r, 1)
                if x["que"] == "copia":
                    break
                await asyncio.sleep(.05)
            assert x["que"] == "copia" and x["resultado"] != "bien", x
            assert [e["id"] for e in (await r("GET", "estado"))["escritorios"]] and not (await r("GET", "estado"))["escritorios"][0]["id"].startswith("prueba")
        assert not filas(datos / "portal.db", NUESTROS)
        assert not filas(datos / "portal.db", "SELECT 1 FROM ajustes WHERE clave='comprobacion_marcha'")
        assert not filas(datos / "portal.db", "SELECT 1 FROM escritorios WHERE id LIKE 'prueba-%' UNION SELECT 1 FROM plantillas WHERE id LIKE 'prueba-%'")


async def caida(cliente):
    """El portal muere de golpe a mitad de una comprobación, y otra vez con restos de una copia y de una recuperación."""
    async with con_copia(cliente) as (abrir, datos, buena):
        antes = foto(buena)
        # Sin prisa, la comprobación espera tres minutos a que conteste: da tiempo a matarlo.
        del os.environ["VDI_PRUEBA_PRISA"]
        try:
            proceso = await arrancar(datos)
        finally:
            os.environ["VDI_PRUEBA_PRISA"] = "1"
        try:
            linea = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
            r = Lado(cliente, linea.removeprefix("Pupitre en "), GALLETAS["admin"], buena.parent)
            await r("POST", "cuidado/comprobar", {}, 202)
            for _ in range(200):
                if ((await r("GET", "cuidado"))["comprobando"] or {}).get("paso", "").startswith("Esperando"):
                    break
                await asyncio.sleep(.05)
            else:
                raise AssertionError("no llega a esperar")
        finally:
            proceso.send_signal(signal.SIGKILL)
            await proceso.wait()
        marcha, = filas(datos / "portal.db", "SELECT valor FROM ajustes WHERE clave='comprobacion_marcha'")
        assert {(v,) for v in json.loads(marcha[0])["volumenes"]} == set(filas(datos / "portal.db", NUESTROS))
        cambiar(datos, "INSERT INTO sobrantes VALUES('vdi-copia-0123456789.qcow2')", "INSERT INTO sobrantes VALUES('vdi-e-g2.qcow2')",
                "UPDATE escritorios SET estado='copiando' WHERE id='e'")
        (buena.parent / ".copia-20260101-000000.a-medias").mkdir()
        async with abrir() as r:
            assert "interrumpió la copia" in (await quieto(r, "e", "apagado"))["aviso"]
            # Lo que sobra se borra solo. La base no se puede leer hasta que el portal pare.
            await asyncio.sleep(3)
        quedan = filas(datos / "portal.db", NUESTROS) + filas(datos / "portal.db", "SELECT 1 FROM ajustes WHERE clave='comprobacion_marcha'")
        assert not quedan, quedan
        async with abrir() as r:
            # Y se puede volver a comprobar.
            await r("POST", "cuidado/comprobar", {}, 202)
            assert (await comprobada(r, 1))["resultado"] == "mal"
        assert foto(buena) == antes and [x.name for x in buena.parent.iterdir()] == [buena.name]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        await {"copias": copias, "comprobacion": comprobacion, "caida": caida}[sys.argv[2]](c)


if __name__ == "__main__":
    asyncio.run(principal())
