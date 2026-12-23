"""Compara las páginas públicas de entradas y su política de seguridad."""
import asyncio

import aiohttp

from solo_base import portales, rust, web


async def probar():
    async with portales() as (_, original, datos, _):
        async with rust(datos) as base, aiohttp.ClientSession() as cliente:
            cabeceras = (*web.CABECERAS, "Content-Type", "Content-Length",
                         "Cache-Control", "Content-Range", "Accept-Ranges", "Allow")
            for ruta in ("/ver", "/rdp"):
                for metodo, estado, extra in (
                    ("GET", 200, {}),
                    ("HEAD", 200, {}),
                    ("GET", 206, {"Range": "bytes=0-31"}),
                    ("GET", 304, {"If-None-Match": "*"}),
                    ("POST", 405, {}),
                ):
                    respuestas = []
                    for url in (original, base):
                        async with cliente.request(metodo, url + ruta, headers=extra) as r:
                            assert r.status == estado, (metodo, ruta, r.status, estado)
                            cuerpo = await r.read()
                            respuestas.append((cuerpo, {k: r.headers.get(k) for k in cabeceras}))
                    assert respuestas[0] == respuestas[1], (metodo, ruta, estado, respuestas)
            for ruta in ("/", "/consola", "/web/rdp.js"):
                async with cliente.get(base + ruta) as r:
                    assert r.headers["Content-Security-Policy"] == web.CABECERAS["Content-Security-Policy"]


asyncio.run(probar())
