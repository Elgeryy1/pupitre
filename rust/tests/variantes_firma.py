"""Firmas correctas pero menos corrientes: las que acepta Python también se aceptan aquí. Se firman con xmlsec y con PyJWT."""
import asyncio
import base64
import json
import re

import jwt
import xmlsec
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from lxml import etree

import entrar_oidc
import entrar_saml
from externos_base import pareja
from pruebas.servicios import Oidc, Saml

NS = {"saml": "urn:oasis:names:tc:SAML:2.0:assertion", "samlp": "urn:oasis:names:tc:SAML:2.0:protocol"}
T = xmlsec.constants
FIRMAS = {
    "RSA-SHA256": (T.TransformRsaSha256, T.TransformSha256), "RSA-SHA384": (T.TransformRsaSha384, T.TransformSha384), "RSA-SHA512": (T.TransformRsaSha512, T.TransformSha512),
}


def firmar(nodo, s, alg, prefijos):
    firma = xmlsec.template.create(nodo, T.TransformExclC14N, alg[0], ns="ds")
    nodo.insert(1, firma)
    ref = xmlsec.template.add_reference(firma, alg[1], uri="#" + nodo.get("ID"))
    xmlsec.template.add_transform(ref, T.TransformEnveloped)
    exc = xmlsec.template.add_transform(ref, T.TransformExclC14N)
    if prefijos:
        xmlsec.template.transform_add_c14n_inclusive_namespaces(exc, prefijos)
    ctx = xmlsec.SignatureContext()
    ctx.key = xmlsec.Key.from_memory(s.k, T.KeyDataFormatPem)
    ctx.register_id(nodo, "ID")
    ctx.sign(firma)


def variante(s, alg, prefijos=None, respuesta=False, retoque=None):
    """Los espacios de nombres solo en la raíz, texto con de todo y la firma hecha dentro del documento."""
    def f(acs, c):
        x = base64.b64decode(c["SAMLResponse"]).decode()
        x = re.sub(r"(?s)<ds:Signature .*?</ds:Signature>", "", x)
        cab, resto = x.split("<saml:Assertion ", 1)
        cab = cab.replace("<samlp:Response ", '<samlp:Response xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:sobra="urn:sobra" ')
        resto = re.sub(r' xmlns:(saml|xs|xsi)="[^"]+"', "", resto)
        x = cab + "<saml:Assertion " + resto
        if retoque:
            x = x.replace(*retoque)
        raiz = etree.fromstring(x.encode())
        firmar(raiz.find("saml:Assertion", NS), s, alg, prefijos)
        if respuesta:
            firmar(raiz, s, alg, prefijos)
        return acs, {**c, "SAMLResponse": base64.b64encode(etree.tostring(raiz)).decode()}
    return f


async def saml():
    s = await Saml().abrir()
    s.quien |= {"displayName": 'Núria "Q" <&> Òscar\'s', "otro": ["a\tb", "  c  "]}
    try:
        async with pareja() as p:
            await p.proveedor("saml", dict(tipo="saml", nombre="Portal", activo=True, ajustes=entrar_saml.ajustes(s)))
            for nombre, alg in FIRMAS.items():
                await entrar_saml.casa(p, "/", nombre, variante(s, alg))
            rs = FIRMAS["RSA-SHA256"]
            await entrar_saml.casa(p, "/", "con prefijos", variante(s, rs, ["xs", "xsi"]))
            await entrar_saml.casa(p, "/", "firmadas las dos", variante(s, rs, respuesta=True))
            nombre = "<saml:AttributeValue xsi:type=\"xs:string\">gil@centro.test</saml:AttributeValue>"
            for que, valor in (("CDATA", "<![CDATA[gil@centro.test]]>"), ("referencias", "gil&#64;centro.test&#xD;"), ("espacios", "\r\n  gil@centro.test\n "), ("comentario", "<!-- x -->gil@centro.test")):
                await entrar_saml.casa(p, "/", que, variante(s, rs, retoque=(nombre, nombre.replace("gil@centro.test", valor))))
            await entrar_saml.casa(p, "/", "atributo con otras formas", variante(s, rs, retoque=('<saml:AttributeStatement>', '<saml:AttributeStatement   ><saml:Attribute NameFormat="a&#9;b&amp;&quot;&lt;\'" xmlns:q="urn:q" q:z="1" q:a="2" Name="mas" xml:lang="ca"/>')))
            await entrar_saml.casa(p, "/", "espacio por defecto", variante(s, rs, retoque=('<saml:AttributeStatement>', '<saml:AttributeStatement><saml:Attribute Name="xml"><saml:AttributeValue><a xmlns="urn:a"><b xmlns=""><c xmlns="urn:a"/></b></a></saml:AttributeValue></saml:Attribute>')))
    finally:
        await s.cerrar()


class Varias(Oidc):
    """Publica una clave de cada clase y firma con la que se le pida."""
    def __init__(self):
        super().__init__()
        p256, p384, ed, rs = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP384R1()), ed25519.Ed25519PrivateKey.generate(), rsa.generate_private_key(65537, 3072)
        self.claves = {"ES256": p256, "ES384": p384, "EdDSA": ed, **dict.fromkeys(("RS384", "RS512", "PS256", "PS384", "PS512"), rs)}
        self.con, self.cabecera = "ES256", {}

    async def jwks(self, r):
        l = []
        for alg, k in self.claves.items():
            d = jwt.get_algorithm_by_name(alg).to_jwk(k.public_key())
            l.append({**json.loads(d), "kid": alg, "use": "sig", "alg": alg})
        return web.json_response({"keys": l})

    async def token(self, r):
        res = json.loads((await super().token(r)).body)
        datos = jwt.decode(res["id_token"], options={"verify_signature": False})
        datos.pop("at_hash")
        res["id_token"] = jwt.encode(datos, self.claves[self.con], algorithm=self.con, headers={"kid": self.con, **self.cabecera})
        return web.json_response(res)


async def oidc():
    o = await Varias().abrir()
    try:
        async with pareja() as p:
            await p.proveedor("oidc", dict(tipo="oidc", nombre="Centro", activo=True, secreto=o.secreto, ajustes=entrar_oidc.ajustes(o)))
            for alg in o.claves:
                o.con = alg
                await entrar_oidc.casa(p, "/", alg)
            # La clave de un algoritmo no sirve para otro
            o.con, o.cabecera = "PS256", {"kid": "RS512"}
            await entrar_oidc.casa(p, "/#entrada/permiso", "algoritmo cambiado")
    finally:
        await o.cerrar()


async def probar():
    await asyncio.gather(saml(), oidc())


if __name__ == "__main__":
    asyncio.run(probar())
