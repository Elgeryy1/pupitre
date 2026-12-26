"""Subir un CD con el disco lleno: se dice, no queda nada a medias y se continúa cuando hay sitio."""
import asyncio
import os
from pathlib import Path
import tempfile

from solo_base import portales, rust     # pone la raíz del proyecto en la ruta
import aiohttp

LLENO = Path(tempfile.gettempdir()) / f"medios-sin-sitio-{os.getpid()}"
os.environ["VDI_PRUEBA_SIN_SITIO"] = str(LLENO)
# Varios megas: el fallo llega con el archivo todavía entrando.
ISO = bytearray(8 << 20)
ISO[32769:32774] = b"CD001"


async def principal():
    async with portales() as (_, _, datos, sesiones):
        async with rust(datos) as base, aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            cabeceras = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["docente"]}

            async def pide(metodo, ruta, d=None, cuerpo=None):
                async with cliente.request(metodo, f"{base}/api/{ruta}", headers=cabeceras, json=d, data=cuerpo) as r:
                    return r.status, await r.json()

            estado, d = await pide("POST", "medios", {"nombre": "Disco", "detalle": "", "tipo": "iso", "tam": len(ISO), "archivo": "a.iso"})
            assert estado == 201, d
            i = d["id"]
            LLENO.touch()
            try:
                estado, d = await pide("PUT", f"medios/{i}/datos?desde=0", cuerpo=bytes(ISO))
                assert estado == 507 and d["error"].startswith("No queda sitio") and "Continuar" in d["error"], (estado, d)
            finally:
                LLENO.unlink()
            estado, d = await pide("GET", f"medios/{i}")
            assert estado == 200 and d["estado"] == "subiendo" and d["recibido"] == 0, d
            estado, d = await pide("PUT", f"medios/{i}/datos?desde=0", cuerpo=bytes(ISO))
            assert estado == 200 and d["listo"], d
    print("medios sin sitio: bien")


asyncio.run(principal())
