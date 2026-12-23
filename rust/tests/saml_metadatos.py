"""Compara el descriptor SAML público de dos portales aislados."""
import asyncio
import base64
import datetime as dt
import json
import time
from unittest.mock import patch
from xml.etree import ElementTree as ET

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from solo_base import portales, rust
from pruebas.servicios import Saml as Idp
from vdi.partes.acceso import Modulo, Secretos


MD = "urn:oasis:names:tc:SAML:2.0:metadata"
DS = "http://www.w3.org/2000/09/xmldsig#"
NS = {"md": MD, "ds": DS}
PREFIJO = "/api/acceso/saml/"
BASE = "https://acceso.centro.test:8443"
MIME = "application/samlmetadata+xml"
FIRMAS = {"decaeba001": True, "decaeba002": False}


def preparar(a, pares, idp, direccion):
    a.ajustar("direccion", direccion)
    for proveedor, firmar in FIRMAS.items():
        _, pem = pares[proveedor]
        ajustes = {
            "firmar": firmar, "cert": pem, "idp": idp, "metadatos_url": "",
            "idp_cuando": time.time(),
        }
        a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
                proveedor, "saml", proveedor, int(firmar), json.dumps(ajustes), 1)
    a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
            "decaeba003", "oidc", "Otro tipo", 1, "{}", 1)


def estructura(xml):
    texto = (xml.text or "").strip()
    if xml.tag == f"{{{DS}}}X509Certificate":
        texto = "".join(texto.split())
    return xml.tag, xml.attrib, texto, [estructura(x) for x in xml]


def descriptor(contenido, proveedor, firmar, pem):
    assert b"PRIVATE KEY" not in contenido
    vuelta = BASE + PREFIJO + proveedor
    xml = ET.fromstring(contenido)
    assert xml.tag == f"{{{MD}}}EntityDescriptor"
    assert xml.attrib["entityID"] == vuelta + "/metadatos"
    assert xml.attrib["cacheDuration"] == "PT604800S"
    caduca = dt.datetime.fromisoformat(xml.attrib.pop("validUntil"))
    diferencia = (caduca - dt.datetime.now(dt.UTC)).total_seconds()
    assert abs(diferencia - 172800) < 30, caduca

    sp = xml.find("md:SPSSODescriptor", NS)
    assert sp is not None
    assert sp.attrib == {
        "AuthnRequestsSigned": str(firmar).lower(),
        "WantAssertionsSigned": "true",
        "protocolSupportEnumeration": "urn:oasis:names:tc:SAML:2.0:protocol",
    }
    assert sp.find("md:AssertionConsumerService", NS).attrib == {
        "Binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
        "Location": vuelta, "index": "1",
    }
    assert sp.find("md:SingleLogoutService", NS).attrib == {
        "Binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
        "Location": vuelta + "/salida",
    }
    assert sp.findtext("md:NameIDFormat", namespaces=NS) == (
        "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"
    )
    clave = sp.find("md:KeyDescriptor", NS)
    assert clave.attrib == {"use": "signing"}
    texto = clave.findtext("ds:KeyInfo/ds:X509Data/ds:X509Certificate", namespaces=NS)
    assert base64.b64decode("".join(texto.split()), validate=True) == (
        x509.load_pem_x509_certificate(pem.encode()).public_bytes(Encoding.DER)
    )
    return estructura(xml)


async def pedir(cliente, base, proveedor, estado, error=None):
    ruta = base + PREFIJO + proveedor + "/metadatos"
    cabeceras = {"Host": "ajeno.example.test:8088"}
    async with cliente.get(ruta, headers=cabeceras, allow_redirects=False) as r:
        cuerpo = await r.read()
        assert r.status == estado, (ruta, r.status, cuerpo)
        assert r.headers["Cache-Control"] == "no-store"
        assert r.content_type == (MIME if estado == 200 else "application/json")
        if error:
            assert await r.json() == {"error": error}
    async with cliente.head(ruta, headers=cabeceras, allow_redirects=False) as r:
        assert r.status == estado and not await r.read(), (ruta, r.status)
        assert r.headers["Cache-Control"] == "no-store"
        assert r.content_type == (MIME if estado == 200 else "application/json")
        if estado == 200:
            assert r.content_length == len(cuerpo)
    return cuerpo


async def casos(cliente, original, base, pares, direccion):
    if direccion:
        for proveedor, firmar in FIRMAS.items():
            _, pem = pares[proveedor]
            py = await pedir(cliente, original, proveedor, 200)
            rs = await pedir(cliente, base, proveedor, 200)
            assert descriptor(py, proveedor, firmar, pem) == descriptor(rs, proveedor, firmar, pem)
        for portal in (original, base):
            ruta = portal + PREFIJO + "decaeba001/metadatos"
            async with cliente.get(ruta, headers={"Sec-Fetch-Site": "cross-site",
                                                  "Sec-Fetch-Mode": "cors"}) as r:
                assert r.status == 403 and await r.json() == {"error": "Origen no permitido."}
        errores = (
            ("decaeba003", 404, "Ese proveedor no existe."),
            ("decaeba004", 404, "Ese proveedor no existe."),
        )
    else:
        errores = (("decaeba001", 409, "Falta poner la dirección del portal en «Acceso»."),)
    for proveedor, estado, error in errores:
        for portal in (original, base):
            await pedir(cliente, portal, proveedor, estado, error)


async def probar():
    pares = {proveedor: Modulo._par_saml() for proveedor in FIRMAS}
    idp = {
        "entityId": "https://identidad.centro.test/idp",
        "url": "https://identidad.centro.test/entrada",
        "certs": [Idp().cert],
        "salida": "https://identidad.centro.test/salida",
    }
    secretos = {"saml:" + proveedor: clave for proveedor, (clave, _) in pares.items()}
    with patch.object(Secretos, "leer", side_effect=lambda nombre: secretos.get(nombre, "")):
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                         timeout=aiohttp.ClientTimeout(total=10)) as cliente:
            for direccion in (BASE, ""):
                async with portales(lambda a: preparar(a, pares, idp, direccion)) as (_, original, datos, _):
                    async with rust(datos) as base:
                        await casos(cliente, original, base, pares, direccion)


if __name__ == "__main__":
    asyncio.run(probar())
