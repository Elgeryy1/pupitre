"""Compara el alta y la edición SAML con metadatos de un IdP local."""
import asyncio
import base64
from contextlib import asynccontextmanager
import datetime as dt
import json
import ssl
import stat
import time
from xml.etree import ElementTree as ET

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from guardar_proveedor import OTROS, RUTA, alta, con_secretos, editar
from obligar_correo import pedir
from pruebas.servicios import Saml as Idp
from saml_metadatos import BASE, NS, descriptor, pedir as metadatos_sp
from solo_base import igual, rust


@asynccontextmanager
async def idp_local():
    idp = Idp()
    visitas = []

    async def metadatos(r):
        visitas.append(r.path)
        if r.path == "/redireccion":
            raise web.HTTPFound("/destino")
        return await idp.metadatos(r)

    app = web.Application()
    for ruta in ("/metadatos", "/redireccion", "/destino"):
        app.router.add_get(ruta, metadatos)
    async with TestServer(app, host="127.0.0.1") as servidor:
        idp.url = str(servidor.make_url("/")).rstrip("/")
        yield idp, visitas


def comprobar_par(pem, secreto):
    cert = x509.load_pem_x509_certificate(pem.encode())
    llave = serialization.load_pem_private_key(secreto.encode(), password=None)
    assert isinstance(llave, rsa.RSAPrivateKey) and llave.key_size >= 2048
    pub = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert cert.public_key().public_bytes(*pub) == llave.public_key().public_bytes(*pub)
    cert.verify_directly_issued_by(cert)
    assert cert.not_valid_before_utc <= dt.datetime.now(dt.UTC) < cert.not_valid_after_utc


async def fichas(cliente, urls, sesiones, datos, ids, direccion, inicio):
    vistas, pares = [], []
    for i, (portal, carpeta) in enumerate(zip(urls, (datos.parent / "python", datos), strict=True)):
        estado, ficha, _ = await pedir(cliente, portal, "acceso/ajustes", sesiones["admin"])
        assert estado == 200 and len(ficha["proveedores"]) == len(ids)
        assert "PRIVATE KEY" not in json.dumps(ficha) and "BEGIN CERTIFICATE" not in json.dumps(ficha)
        privado = carpeta / "secretos.json"
        assert stat.S_IMODE(privado.stat().st_mode) == 0o600
        secretos = json.loads(privado.read_text())
        pares_portal = []
        for n, proveedor in enumerate(ficha["proveedores"]):
            id_proveedor = ids[n][i]
            assert proveedor["id"] == id_proveedor and proveedor["tipo"] == "saml"
            assert "cert" not in proveedor["ajustes"] and "secreto" not in proveedor["ajustes"]
            assert proveedor["hay_secreto"] is False
            vuelta = f"{direccion}/api/acceso/saml/{id_proveedor}" if direccion else ""
            assert proveedor["vuelta"] == vuelta and proveedor["entidad"] == (vuelta + "/metadatos" if vuelta else "")
            llave = secretos.pop("saml:" + id_proveedor)
            assert llave not in json.dumps(ficha)
            pem = None
            if direccion:
                xml = await metadatos_sp(cliente, portal, id_proveedor, 200)
                certificado = ET.fromstring(xml).findtext(".//ds:X509Certificate", namespaces=NS)
                pem = ssl.DER_cert_to_PEM_cert(base64.b64decode(certificado))
                comprobar_par(pem, llave)
                descriptor(xml, id_proveedor, proveedor["ajustes"]["firmar"], pem)
            pares_portal.append((pem, llave))
            proveedor["id"] = n
            proveedor["vuelta"] = proveedor["vuelta"].replace(id_proveedor, str(n))
            proveedor["entidad"] = proveedor["entidad"].replace(id_proveedor, str(n))
            tiempo = proveedor["ajustes"].pop("idp_cuando")
            assert inicio <= tiempo <= time.time()
        assert secretos == OTROS
        vistas.append(ficha)
        pares.append(pares_portal)
    assert vistas[0] == vistas[1], vistas
    return vistas[1]["proveedores"], pares


async def validar(cliente, urls, sesiones, solicitud, idp):
    xml = idp.xml()
    original, base = urls

    def alterar_certificado(texto):
        raiz = ET.fromstring(xml)
        raiz.find(".//ds:X509Certificate", NS).text = texto
        return ET.tostring(raiz, encoding="unicode")

    for ajustes in (
        {"metadatos_xml": ""}, {"metadatos_xml": "<sin-cerrar" + " " * 60},
        {"metadatos_xml": "<!DOCTYPE md:EntityDescriptor>" + xml},
        {"metadatos_xml": alterar_certificado("AAAA")},
        {"metadatos_xml": xml.replace(idp.url + "/sso", "ftp://127.0.0.1:1/entrada")},
        {"metadatos_url": "ftp://127.0.0.1:1/metadatos"},
        {"metadatos_url": "https://usuario:prueba@127.0.0.1:1/metadatos"},
        {"metadatos_url": "http://127.0.0.1:65536/metadatos"},
    ):
        cuerpo = solicitud | {"ajustes": ajustes}
        await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, cuerpo, 400)
    redireccion = solicitud | {"ajustes": {"metadatos_url": idp.url + "/redireccion"}}
    for portal in urls:
        estado, respuesta, _ = await pedir(cliente, portal, RUTA, sesiones["admin"], redireccion)
        assert (estado, respuesta) == (502, {"error": "El proveedor de acceso no ha respondido como se esperaba."})


async def paridad(cliente, idp, visitas):
    inicio = time.time()
    pegado = {
        "tipo": "saml", "nombre": "Identidad del centro", "activo": False,
        "ajustes": {"metadatos_xml": idp.xml(), "firmar": True, "atributo_id": "persona"},
    }
    remoto = {
        "tipo": "saml", "nombre": "Identidad por URL", "activo": True,
        "ajustes": {"metadatos_url": idp.url + "/metadatos", "metadatos_xml": "no se usa",
                    "salir": False, "atributo_grupos": "grupos",
                    "reglas": [{"valor": "docentes", "rol": "docente"}]},
    }
    async with con_secretos() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            urls, admin = (original, base), sesiones["admin"]
            await validar(cliente, urls, sesiones, pegado, idp)
            await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, pegado | {"activo": True}, 409)
            assert visitas == ["/redireccion"] * 2
            ids = [await alta(cliente, urls, admin, pegado)]
            vista, primeras = await fichas(cliente, urls, sesiones, datos, ids, "", inicio)
            assert vista[0]["activo"] == 0 and vista[0]["ajustes"]["idp"]["entityId"] == idp.url + "/idp"
            await igual(cliente, original, base, sesiones, "admin", "POST", "acceso/ajustes/direccion",
                        {"direccion": BASE}, 200)
            await editar(cliente, urls, ids[0], admin,
                         pegado | {"tipo": "oidc", "activo": True, "ajustes": {"firmar": True}})
            ids.append(await alta(cliente, urls, admin, remoto))
            assert visitas == ["/redireccion"] * 2 + ["/metadatos"] * 2
            vista, generadas = await fichas(cliente, urls, sesiones, datos, ids, BASE, inicio)
            assert all(pares[0][1] == previos[0][1] for pares, previos in zip(generadas, primeras, strict=True))
            assert vista[0]["activo"] == 1 and vista[0]["ajustes"]["idp"] == vista[1]["ajustes"]["idp"]
            assert vista[1]["ajustes"]["metadatos_url"] == idp.url + "/metadatos"
            assert vista[1]["ajustes"]["salir"] is False and vista[1]["ajustes"]["idp"]["salida"] == idp.url + "/slo"
            idp.sin_salida = True
            await editar(cliente, urls, ids[1], admin,
                         remoto | {"ajustes": {"metadatos_xml": idp.xml(), "firmar": True}})
            vista, finales = await fichas(cliente, urls, sesiones, datos, ids, BASE, inicio)
            assert finales == generadas and vista[1]["ajustes"]["idp"]["salida"] == ""
            assert visitas == ["/redireccion"] * 2 + ["/metadatos"] * 2


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=12)) as cliente:
        async with idp_local() as (idp, visitas):
            await paridad(cliente, idp, visitas)


if __name__ == "__main__":
    asyncio.run(probar())
