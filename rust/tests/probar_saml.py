"""Compara la comprobación SAML sin contactar con el proveedor de identidad."""
import asyncio
import base64
from contextlib import asynccontextmanager, closing
import json
import sqlite3
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from solo_base import ROLES, igual, portales, rust
from pruebas.servicios import Saml as Idp
from saml_metadatos import BASE, FIRMAS, preparar
from vdi.partes.acceso import Modulo, Secretos
from vdi.tls import escribir


RUTA = "acceso/proveedores/"
SIN_DIRECCION = {"error": "Falta poner la dirección del portal en «Acceso»."}


@asynccontextmanager
async def idp_local():
    visitas = []

    async def responder(r):
        visitas.append(r.path_qs)
        return web.Response(status=500)

    app = web.Application()
    app.router.add_route("*", "/{resto:.*}", responder)
    async with TestServer(app, host="127.0.0.1") as servidor:
        cert = x509.load_pem_x509_certificate(Idp().cert.encode())
        der = base64.b64encode(cert.public_bytes(Encoding.DER)).decode()
        yield {
            "entityId": str(servidor.make_url("/idp")), "url": str(servidor.make_url("/sso?origen=prueba")),
            "certs": [der], "salida": str(servidor.make_url("/slo")),
        }, visitas


@asynccontextmanager
async def con_secretos(pares, idp, direccion):
    inicial = Secretos.__init__
    contenido = json.dumps({"saml:" + proveedor: clave for proveedor, (clave, _) in pares.items()}).encode()

    def cargar(self, ruta):
        if ruta.parent.name == "python":
            escribir(ruta, contenido)
        inicial(self, ruta)

    with patch.object(Secretos, "__init__", cargar):
        async with portales(lambda a: preparar(a, pares, idp, direccion)) as (a, original, datos, sesiones):
            escribir(datos / "secretos.json", contenido)
            yield a, original, datos, sesiones


def efectos(bd):
    return (
        [tuple(f) for f in bd.execute("SELECT id,usuario,rol,correo FROM personas ORDER BY id")],
        [tuple(f) for f in bd.execute("SELECT huella,persona FROM sesiones ORDER BY huella")],
        [tuple(f) for f in bd.execute("SELECT * FROM identidades ORDER BY proveedor,externo")],
        [tuple(f) for f in bd.execute("SELECT * FROM fichas ORDER BY huella")],
        [tuple(f) for f in bd.execute("SELECT * FROM registro ORDER BY rowid")],
    )


async def permisos(cliente, urls, sesiones):
    original, base = urls
    ruta = RUTA + next(iter(FIRMAS)) + "/probar"
    for rol in (*ROLES[1:], None):
        await igual(cliente, original, base, sesiones, rol, "POST", ruta, {}, 403 if rol else 401)
    await igual(cliente, original, base, sesiones, "admin", "POST", RUTA + "ausente/probar", {}, 404)
    for portal in urls:
        cab = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        for origen in ({}, {"Origin": "http://ajeno.example.test"}):
            async with cliente.post(portal + "/api/" + ruta, headers=cab | origen, json={}) as r:
                assert r.status == 403
        cab["Origin"] = portal
        async with cliente.post(portal + "/api/personas/4/ver-como", headers=cab, json={}) as r:
            assert r.status == 200 and r.cookies["vdi_sesion"]
            cab["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
        async with cliente.post(portal + "/api/" + ruta, headers=cab, json={}) as r:
            assert r.status == 403 and await r.json() == {
                "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
            }


async def paridad(cliente, pares, idp, direccion):
    async with con_secretos(pares, idp, direccion) as (a, original, datos, sesiones):
        if direccion:
            async with rust(datos) as base:
                await permisos(cliente, (original, base), sesiones)
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            anterior = (efectos(a.db), efectos(bd))
        async with rust(datos) as base:
            esperado = (200, {"bien": "Configuración correcta. Se entra en 127.0.0.1."}) if direccion else (409, SIN_DIRECCION)
            for portal in (original, base):
                cab = {"Origin": portal, "Cookie": "vdi_sesion=" + sesiones["admin"]}
                for proveedor in FIRMAS:
                    async with cliente.post(portal + "/api/" + RUTA + proveedor + "/probar",
                                            headers=cab, json={}, allow_redirects=False) as r:
                        cuerpo = await r.json()
                        assert (r.status, cuerpo) == esperado, (portal, proveedor, r.status, cuerpo)
                        assert "Set-Cookie" not in r.headers and "Location" not in r.headers
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert anterior == (efectos(a.db), efectos(bd))


async def probar():
    pares = {proveedor: Modulo._par_saml() for proveedor in FIRMAS}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        async with idp_local() as (idp, visitas):
            for direccion in (BASE, ""):
                await paridad(cliente, pares, idp, direccion)
            assert not visitas


if __name__ == "__main__":
    asyncio.run(probar())
