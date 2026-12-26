"""Compara el puerto HTTP de paso a HTTPS con el de Python, en bucle local."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager
from functools import partial
import os
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from yarl import URL
from https_externo import HSTS, arrancar, certificados, portal
from solo_base import portales
from vdi.partes.acceso import Modulo
from vdi.tls import Propia, Tls


@asynccontextmanager
async def paso_rust(datos, **entorno):
    proceso = await arrancar(datos, {**entorno, "VDI_PUERTO_HTTP": "0"})
    try:
        bases = []
        for esquema in ("https", "http"):
            linea = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
            assert linea.startswith(f"Pupitre en {esquema}://127.0.0.1:"), linea or await proceso.stderr.read()
            bases.append(linea.removeprefix("Pupitre en "))
        yield bases
    finally:
        if proceso.returncode is None:
            proceso.terminate()
        await proceso.wait()


@asynccontextmanager
async def paso_python(tls, puerto):
    modulo = SimpleNamespace(p=SimpleNamespace(tls=tls))
    app = web.Application()
    app.router.add_get("/raiz.crt", partial(Modulo.raiz, modulo))
    app.router.add_route("GET", "/{resto:.*}", partial(Modulo._a_https, modulo))
    with patch.dict(os.environ, {"VDI_PUERTO": str(puerto)}):
        async with TestServer(app, host="127.0.0.1") as servidor:
            yield str(servidor.make_url("/")).rstrip("/")


async def pedir(cliente, base, metodo, ruta, host):
    async with cliente.request(metodo, URL(base + ruta, encoded=True),
                               headers={"Host": host}, allow_redirects=False) as r:
        assert HSTS not in r.headers
        cab = {k: r.headers.get(k) for k in (
            "Location", "Content-Type", "Content-Length", "Content-Disposition"
        )}
        return r.status, cab, await r.read()


async def comparar(cliente, rust, python, metodo, ruta, host, estado, destino=None, der=None):
    rs = await pedir(cliente, rust, metodo, ruta, host)
    py = await pedir(cliente, python, metodo, ruta, host)
    for codigo, cab, cuerpo in (rs, py):
        assert (codigo, cab["Location"]) == (estado, destino), (metodo, ruta, host, rs, py)
        if der is not None:
            assert cab["Content-Type"] == "application/x-x509-ca-cert"
            assert cab["Content-Disposition"] == 'attachment; filename="pupitre-raiz.crt"'
            assert int(cab["Content-Length"]) == len(der)
            assert cuerpo == (der if metodo == "GET" else b"")


async def saltos(cliente, datos, tls, opciones, alcanza_ipv6=False):
    async with paso_rust(datos, **opciones) as (seguro, rust):
        puerto = urlsplit(seguro).port
        async with paso_python(tls, puerto) as python:
            ruta = "/carpeta/caf%C3%A9%20con%20espacio/%25/%3F"
            await comparar(cliente, rust, python, "GET", ruta + "?x=1", "127.0.0.1:9", 307,
                           f"https://127.0.0.1:{puerto}{ruta}")
            await comparar(cliente, rust, python, "GET", "/?x=1", "ajeno.example.test", 307,
                           f"https://localhost:{puerto}/")
            if alcanza_ipv6:
                await comparar(cliente, rust, python, "GET", "/", "[::1]:9", 307,
                               f"https://[::1]:{puerto}/")
            for metodo in ("HEAD", "POST", "OPTIONS"):
                await comparar(cliente, rust, python, metodo, "/carpeta", "localhost", 405)
            der = tls.raiz()
            for metodo in ("GET", "HEAD"):
                await comparar(cliente, rust, python, metodo, "/raiz.crt", "localhost",
                               200 if der else 404, der=der)
            await comparar(cliente, rust, python, "POST", "/raiz.crt", "localhost", 405)


def solo_comodin(opciones):
    ruta = Path(opciones["VDI_CERT"])
    original = x509.load_pem_x509_certificate(ruta.read_bytes())
    clave = serialization.load_pem_private_key(Path(opciones["VDI_CLAVE_CERT"]).read_bytes(), None)
    cert = (x509.CertificateBuilder().subject_name(original.subject).issuer_name(original.subject)
            .public_key(clave.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(original.not_valid_before_utc).not_valid_after(original.not_valid_after_utc)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("*.example.test")]), critical=False)
            .sign(clave, hashes.SHA256()))
    ruta.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


async def normal(cliente, datos):
    with socket.socket() as ocupado:
        ocupado.bind(("127.0.0.1", 0))
        ocupado.listen()
        async with portal(datos, VDI_PUERTO_HTTP=str(ocupado.getsockname()[1])) as base:
            async with cliente.get(base + "/", allow_redirects=False) as r:
                assert r.status == 200 and HSTS not in r.headers and "Location" not in r.headers


async def probar():
    async with portales() as (_, _, datos, _):
        propia = Propia(datos / "tls", ["localhost", "127.0.0.1", "::1"])
        pem = propia.ruta("servidor.pem")
        tls = Tls(pem, pem, propia, hsts=True)
        externa, _ = certificados(datos / "externa")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as cliente:
            await normal(cliente, datos)
            await saltos(
                cliente,
                datos,
                tls,
                {"VDI_TLS": "propio", "VDI_NOMBRES": "localhost,127.0.0.1,::1", "VDI_HSTS": "1"},
                alcanza_ipv6=True,
            )
            await saltos(cliente, datos, Tls(externa["VDI_CERT"], externa["VDI_CLAVE_CERT"]), externa)
            solo_comodin(externa)
            tls = Tls(externa["VDI_CERT"], externa["VDI_CLAVE_CERT"])
            async with paso_rust(datos, **externa) as (seguro, rust):
                async with paso_python(tls, urlsplit(seguro).port) as python:
                    await comparar(cliente, rust, python, "GET", "/", "a.example.test", 404)


if __name__ == "__main__":
    asyncio.run(probar())
