"""Compara la prueba administrativa OIDC y Google sin salir del bucle local."""
import asyncio
from contextlib import asynccontextmanager
import json
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from obligar_correo import pedir
from solo_base import ROLES, igual, portales, rust
from vdi.partes.acceso import Secretos
from vdi.tls import escribir


RUTA = "acceso/proveedores/"
DESCUBRIR = "/.well-known/openid-configuration"
BIEN = {"bien": "El proveedor responde y su configuración es correcta."}
RESPUESTA = {"error": "El proveedor de acceso no ha respondido como se esperaba."}
URL_MAL = {"error": "Una dirección que publica el proveedor no es válida."}
SECRETO = "oidc-clave-ficticia-de-la-prueba"
CASOS = {
    "oidc": (200, BIEN),
    "google": (200, BIEN),
    "emisor": (502, {"error": "El proveedor se presenta con otro nombre de emisor. Copia el que publica en su configuración."}),
    "sin-autorizacion": (400, URL_MAL),
    "token": (400, {"error": "Una dirección que publica el proveedor debe empezar por https://"}),
    "jwks": (400, URL_MAL),
    "usuario": (400, URL_MAL),
    "estado": (502, RESPUESTA),
    "json": (502, RESPUESTA),
    "lista": (502, RESPUESTA),
    "redireccion": (502, RESPUESTA),
}


def emisor(url, caso):
    return url + "/" + caso + ("/" if caso == "oidc" else "")


@asynccontextmanager
async def proveedor():
    peticiones = []

    async def responder(r):
        peticiones.append((r.method, r.path, r.query_string, dict(r.headers), await r.read()))
        if not r.path.endswith(DESCUBRIR):
            return web.Response(status=500)
        caso = r.path.strip("/").split("/")[0]
        if caso == "estado":
            return web.Response(status=503)
        if caso == "json":
            return web.Response(text="{")
        if caso == "lista":
            return web.json_response([])
        if caso == "redireccion":
            raise web.HTTPFound("/destino")
        publico = {
            "issuer": emisor(url, caso),
            "authorization_endpoint": url + "/autorizar",
            "token_endpoint": url + "/token",
            "jwks_uri": url + "/jwks",
            "userinfo_endpoint": url + "/usuario",
        }
        if caso == "emisor":
            publico["issuer"] = url + "/otra"
        elif caso == "sin-autorizacion":
            publico.pop("authorization_endpoint")
        elif caso == "token":
            publico["token_endpoint"] = "ftp://127.0.0.1:1/token"
        elif caso == "jwks":
            publico["jwks_uri"] = "https://cuenta:clave@127.0.0.1:1/jwks"
        elif caso == "usuario":
            publico["userinfo_endpoint"] = "http://127.0.0.1:65536/usuario"
        return web.json_response(publico)

    app = web.Application()
    app.router.add_route("*", "/{resto:.*}", responder)
    async with TestServer(app, host="127.0.0.1") as servidor:
        url = str(servidor.make_url("/")).rstrip("/")
        yield url, peticiones


@asynccontextmanager
async def portales_oidc(url):
    def preparar(a):
        for caso in CASOS:
            tipo = "google" if caso == "google" else "oidc"
            ajustes = {"emisor": emisor(url, caso), "cliente": "oidc-cliente-ficticio", "ca": ""}
            a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
                    caso, tipo, caso, int(tipo != "google"), json.dumps(ajustes), 1)

    inicial = Secretos.__init__
    contenido = json.dumps(dict.fromkeys(CASOS, SECRETO)).encode()

    def cargar(self, ruta):
        if ruta.parent.name == "python":
            escribir(ruta, contenido)
        inicial(self, ruta)

    with patch.object(Secretos, "__init__", cargar):
        async with portales(preparar) as (_, original, datos, sesiones):
            escribir(datos / "secretos.json", contenido)
            yield original, datos, sesiones


async def permisos(cliente, original, base, sesiones):
    ruta = RUTA + "oidc/probar"
    for rol in (*ROLES[1:], None):
        await igual(cliente, original, base, sesiones, rol, "POST", ruta, {}, 403 if rol else 401)
    await igual(cliente, original, base, sesiones, "admin", "POST", RUTA + "ausente/probar", {}, 404)
    for url in (original, base):
        cab = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        for origen in ({}, {"Origin": "http://ajeno.example.test"}):
            async with cliente.post(url + "/api/" + ruta, headers=cab | origen, json={}) as r:
                assert r.status == 403
        cab["Origin"] = url
        async with cliente.post(url + "/api/personas/4/ver-como", headers=cab, json={}) as r:
            assert r.status == 200 and r.cookies["vdi_sesion"]
            cab["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
        async with cliente.post(url + "/api/" + ruta, headers=cab, json={}) as r:
            assert r.status == 403 and await r.json() == {
                "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
            }


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=12)) as cliente:
        async with proveedor() as (url, peticiones), portales_oidc(url) as (original, datos, sesiones):
            async with rust(datos) as base:
                await permisos(cliente, original, base, sesiones)
                assert not peticiones
                for caso, esperado in CASOS.items():
                    for portal in (original, base):
                        estado, cuerpo, _ = await pedir(cliente, portal, RUTA + caso + "/probar", sesiones["admin"], {})
                        assert (estado, cuerpo) == esperado, (caso, portal, estado, cuerpo)
                for portal in (original, base):
                    estado, cuerpo, _ = await pedir(cliente, portal, RUTA + "oidc/probar", sesiones["admin"], {})
                    assert (estado, cuerpo) == CASOS["oidc"]
            assert [ruta for _, ruta, _, _, _ in peticiones] == [
                "/" + caso + DESCUBRIR for caso in CASOS for _ in range(2)
            ]
            for metodo, _, consulta, cab, cuerpo in peticiones:
                assert metodo == "GET" and not consulta and not cuerpo
                assert not {"authorization", "cookie", "proxy-authorization"} & {k.lower() for k in cab}
                assert SECRETO not in json.dumps(cab)


if __name__ == "__main__":
    asyncio.run(probar())
