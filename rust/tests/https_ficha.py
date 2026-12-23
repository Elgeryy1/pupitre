"""Compara la ficha de acceso servida por Python y Rust en bucle local."""
import asyncio
from contextlib import asynccontextmanager, closing
import sqlite3
import ssl
import tempfile
import time

import aiohttp
from aiohttp.test_utils import TestServer
from https_externo import HSTS, certificados, portal
from solo_base import Falso, portales, web
from vdi.acceso_cuentas import huella
from vdi.tls import Propia, Tls


RUTA = "/api/acceso/ajustes"
CLAVES = {"admin": "pup_prueba_ficha_admin", "docente": "pup_prueba_ficha_docente"}


def preparar(a):
    ahora = time.time()
    for rol, clave in CLAVES.items():
        a.hacer(
            """INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,permiso)
               SELECT ?,?,?,id,?,?,'todo' FROM personas WHERE rol=?""",
            huella("api", clave), rol, clave[-4:], ahora, ahora + 3600, rol,
        )


@asynccontextmanager
async def python(datos, tls):
    with tempfile.TemporaryDirectory(dir=datos) as carpeta:
        app = web.montar(carpeta, Falso(), tls=tls)
        with closing(sqlite3.connect(datos / "portal.db")) as original:
            original.backup(app[web.PORTAL].a.db)
        servidor = TestServer(app, host="127.0.0.1")
        try:
            await servidor.start_server(ssl=tls.ctx if tls else None)
            yield str(servidor.make_url(RUTA))
        finally:
            await servidor.close()
            app[web.PORTAL].a.db.close()


async def comparar(cliente, datos, sesiones, tls=None, confianza=None, **opciones):
    esperado = tls.ficha() if tls else None
    hsts = "max-age=2592000" if tls and tls.hsts else None
    async with python(datos, tls) as referencia, portal(
        datos, "https" if tls else "http", **opciones
    ) as base:
        for cabeceras, estado in (
            ({"Cookie": "vdi_sesion=" + sesiones["admin"]}, 200),
            ({"Authorization": "Bearer " + CLAVES["admin"]}, 200),
            ({"Cookie": "vdi_sesion=" + sesiones["alumno"]}, 403),
            ({"Authorization": "Bearer " + CLAVES["docente"]}, 403),
            ({}, 401),
        ):
            cuerpos = []
            for url in (referencia, base + RUTA):
                for metodo in ("GET", "HEAD"):
                    async with cliente.request(metodo, url, ssl=confianza, headers=cabeceras) as r:
                        assert r.status == estado, (metodo, url, estado, r.status, await r.text())
                        assert r.headers.get(HSTS) == hsts
                        assert r.headers["Cache-Control"] == "no-store"
                        if metodo == "HEAD":
                            assert not await r.read()
                        else:
                            cuerpos.append(await r.json())
            assert cuerpos[0] == cuerpos[1], cuerpos
            if estado == 200:
                ficha = cuerpos[1]
                assert ficha["https"] == esperado and ficha["cifrada"] is bool(tls), ficha


async def probar():
    async with portales(preparar) as (_, _, datos, sesiones):
        propia = Propia(datos / "tls", ["localhost", "127.0.0.1", "::1"])
        pem = propia.ruta("servidor.pem")
        externa, confianza_externa = certificados(datos / "externa")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                         timeout=aiohttp.ClientTimeout(total=10)) as cliente:
            await comparar(cliente, datos, sesiones)
            for hsts in (False, True):
                tls = Tls(pem, pem, propia, hsts=hsts)
                confianza = ssl.create_default_context(cafile=str(propia.ruta("raiz.pem")))
                await comparar(cliente, datos, sesiones, tls, confianza,
                               VDI_TLS="propio", VDI_NOMBRES="localhost,127.0.0.1,::1",
                               VDI_HSTS=str(int(hsts)))
                tls = Tls(externa["VDI_CERT"], externa["VDI_CLAVE_CERT"], hsts=hsts)
                await comparar(cliente, datos, sesiones, tls, confianza_externa,
                               **externa, VDI_HSTS=str(int(hsts)))


if __name__ == "__main__":
    asyncio.run(probar())
