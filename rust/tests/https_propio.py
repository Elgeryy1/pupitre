"""Reutiliza la autoridad de Python en una copia temporal sin tocar sus PEM."""
import asyncio
from pathlib import Path
import ssl
import tempfile

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from https_externo import HSTS, falla_al_arrancar, no_confia, portal
from solo_base import portales
from vdi.tls import Propia


async def descarga(cliente, base, confianza, der, hsts):
    async with cliente.get(base + "/raiz.crt", ssl=confianza) as r:
        assert r.status == 200 and await r.read() == der
        assert r.content_type == "application/x-x509-ca-cert"
        assert r.headers["Content-Disposition"] == 'attachment; filename="pupitre-raiz.crt"'
        assert r.headers["Cache-Control"] == "no-cache"
        assert r.headers.get(HSTS) == ("max-age=2592000" if hsts else None)
    async with cliente.head(base + "/raiz.crt", ssl=confianza) as r:
        assert r.status == 200 and not await r.read()
        assert r.content_length == len(der)
    async with cliente.get(base + "/api/acceso/entrada", ssl=confianza) as r:
        assert r.status == 200 and (await r.json())["raiz"] is True


async def probar():
    async with portales() as (_, _, datos, _):
        async with aiohttp.ClientSession() as cliente:
            await falla_al_arrancar(datos, VDI_TLS="propio")
            assert not (datos / "tls").exists()
            propia = Propia(datos / "tls", ["localhost", "127.0.0.1"])
            assert propia.poner_al_dia()
            raiz = propia.ruta("raiz.pem")
            servidor = propia.ruta("servidor.pem")
            ficheros = (raiz.read_bytes(), servidor.read_bytes())
            cert = x509.load_pem_x509_certificate(ficheros[0])
            der = cert.public_bytes(serialization.Encoding.DER)
            confianza = ssl.create_default_context(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())

            async with portal(datos) as base:
                async with cliente.get(base + "/raiz.crt") as r:
                    assert r.status == 404
            async with portal(datos, "https", VDI_TLS="propio") as base:
                await no_confia(cliente, base)
                await descarga(cliente, base, confianza, der, False)
            async with portal(datos, "https", VDI_TLS="propio",
                              VDI_NOMBRES=" LOCALHOST. ,127.0.0.1", VDI_HSTS="1") as base:
                await descarga(cliente, base, confianza, der, True)
            await falla_al_arrancar(datos, VDI_TLS="propio", VDI_NOMBRES="ajeno.example.test")
            assert (raiz.read_bytes(), servidor.read_bytes()) == ficheros

            with tempfile.TemporaryDirectory() as t:
                ajena = Propia(Path(t) / "otra", ["localhost", "127.0.0.1"])
                assert ajena.poner_al_dia()
                raiz.write_bytes(ajena.ruta("raiz.pem").read_bytes())
                await falla_al_arrancar(datos, VDI_TLS="propio")
                raiz.write_bytes(ficheros[0])
                servidor.write_bytes(ajena.ruta("servidor.pem").read_bytes())
                await falla_al_arrancar(datos, VDI_TLS="propio")


if __name__ == "__main__":
    asyncio.run(probar())
