"""HTTPS en bucle local con una autoridad desechable y sin cambiar su confianza global."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager
import datetime
import ipaddress
import os
from pathlib import Path
import ssl
import sys
import tempfile

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from solo_base import portales
from vdi.almacen import cifrar


CLAVE = "Contraseña de prueba HTTPS"
HSTS = "Strict-Transport-Security"


def certificados(carpeta):
    carpeta.mkdir()
    ahora = datetime.datetime.now(datetime.timezone.utc)

    def certificado(nombre, clave, *, emisor=None, firma=None, autoridad=False):
        sujeto = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, nombre)])
        firmante = firma or clave
        raiz = (x509.CertificateBuilder().subject_name(sujeto).issuer_name(emisor or sujeto)
                .public_key(clave.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(ahora - datetime.timedelta(days=1))
                .not_valid_after(ahora + datetime.timedelta(days=2))
                .add_extension(x509.BasicConstraints(ca=autoridad, path_length=None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()),
                               critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(firmante.public_key()),
                               critical=False)
                .add_extension(x509.KeyUsage(not autoridad, False, False, False, False,
                                             autoridad, autoridad, False, False), critical=True))
        if not autoridad:
            raiz = raiz.add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))
            ]), critical=False)
            raiz = raiz.add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),
                                      critical=False)
        return raiz.sign(firmante, hashes.SHA256())

    privada_raiz = ec.generate_private_key(ec.SECP256R1())
    raiz = certificado("Raíz de prueba de Pupitre", privada_raiz, autoridad=True)
    privada_intermedia = ec.generate_private_key(ec.SECP256R1())
    intermedia = certificado("Intermedia de prueba de Pupitre", privada_intermedia,
                             emisor=raiz.subject, firma=privada_raiz, autoridad=True)
    privada = ec.generate_private_key(ec.SECP256R1())
    servidor = certificado("localhost", privada, emisor=intermedia.subject, firma=privada_intermedia)
    ca, cert, clave = (carpeta / nombre for nombre in ("raiz.pem", "cadena.pem", "clave.pem"))
    pem = serialization.Encoding.PEM
    ca.write_bytes(raiz.public_bytes(pem))
    cert.write_bytes(servidor.public_bytes(pem) + intermedia.public_bytes(pem))
    clave.touch(mode=0o600)
    clave.write_bytes(privada.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    confianza = ssl.create_default_context(cafile=str(ca))
    confianza.set_alpn_protocols(["http/1.1"])
    return {"VDI_CERT": str(cert), "VDI_CLAVE_CERT": str(clave)}, confianza


async def arrancar(datos, entorno):
    return await asyncio.create_subprocess_exec(
        sys.argv[1],
        env={**os.environ, "VDI_DATOS": str(datos), "VDI_ESCUCHA": "127.0.0.1",
             "VDI_PUERTO": "0", "PUPITRE_MODO": "solo", **entorno},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )


@asynccontextmanager
async def portal(datos, esquema="http", **entorno):
    proceso = await arrancar(datos, entorno)
    try:
        linea = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
        assert linea.startswith(f"Pupitre en {esquema}://127.0.0.1:"), linea or await proceso.stderr.read()
        yield linea.removeprefix("Pupitre en ")
    finally:
        if proceso.returncode is None:
            proceso.terminate()
        await proceso.wait()


async def falla_al_arrancar(datos, **entorno):
    proceso = await arrancar(datos, entorno)
    try:
        salida, fallo = await asyncio.wait_for(proceso.communicate(), 10)
        assert proceso.returncode and b"Pupitre en " not in salida, salida
        return fallo.decode()
    finally:
        if proceso.returncode is None:
            proceso.terminate()
            await proceso.wait()


async def no_confia(cliente, base, confianza=None):
    try:
        async with cliente.get(base + "/", ssl=confianza or ssl.create_default_context()):
            raise AssertionError("El cliente aceptó la cadena sin la raíz correcta.")
    except aiohttp.ClientConnectorCertificateError:
        pass


async def entrada(cliente, base, confianza, origen, estado, extra=None):
    h = {"Origin": origen, **(extra or {})}
    async with cliente.post(base + "/api/entrar", ssl=confianza, headers=h,
                            json={"usuario": "admin", "clave": CLAVE}) as r:
        assert r.status == estado, (r.status, await r.text())
        await r.read()
        return r.cookies


async def solo(cliente, datos, primera, segunda):
    opciones, confianza = primera
    otras, confianza_nueva = segunda
    await falla_al_arrancar(datos, VDI_CERT=opciones["VDI_CERT"])
    await falla_al_arrancar(datos, VDI_CLAVE_CERT=opciones["VDI_CLAVE_CERT"])
    await falla_al_arrancar(datos, VDI_CERT=opciones["VDI_CERT"],
                           VDI_CLAVE_CERT=otras["VDI_CLAVE_CERT"])
    await falla_al_arrancar(datos, VDI_TLS="si")

    async with portal(datos) as base:
        async with cliente.get(base + "/") as r:
            assert r.status == 200 and HSTS not in r.headers
        # Como en Python: quien dice que delante hay HTTPS recibe las galletas solo para HTTPS.
        cookies = await entrada(cliente, base, None, base.replace("http:", "https:"), 200,
                                {"X-Forwarded-Proto": "https"})
        assert all(c["secure"] for c in cookies.values())
        await entrada(cliente, base, None, base.replace("http:", "https:"), 403)
        cookies = await entrada(cliente, base, None, base, 200)
        assert all(not c["secure"] for c in cookies.values())

    async with portal(datos, "https", **opciones) as base:
        await no_confia(cliente, base)
        async with cliente.get(base + "/", ssl=confianza) as r:
            assert r.status == 200 and r.headers[HSTS] == "max-age=2592000"
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        async with cliente.get(base + "/raiz.crt", ssl=confianza) as r:
            assert r.status == 404
        await entrada(cliente, base, confianza, "https://ajeno.test", 403)
        await entrada(cliente, base, confianza, base.replace("https:", "http:"), 403,
                      {"X-Forwarded-Proto": "http"})
        cookies = await entrada(cliente, base, confianza, base, 200,
                                {"X-Forwarded-Proto": "http"})
        assert cookies["vdi_sesion"]["secure"] and cookies["vdi_sesion"]["httponly"]
        assert cookies["vdi_sesion"]["samesite"] == "Strict"
        assert cookies["vdi_equipo"]["secure"] and cookies["vdi_equipo"]["path"] == "/api/entrar"
        h = {"Origin": base, "Cookie": "vdi_sesion=" + cookies["vdi_sesion"].value}
        async with cliente.post(base + "/api/acceso/sesion/seguir", ssl=confianza, headers=h,
                                json={"clave": CLAVE}) as r:
            assert r.status == 200 and r.cookies["vdi_sesion"]["secure"]
            h["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
        # El aula en directo exige el mismo origen, también con HTTPS.
        aula = base + "/api/escritorios/e/aula"
        async with cliente.ws_connect(aula, ssl=confianza, headers=h) as ws:
            assert not ws.closed
        for ajeno in (base.replace("https:", "http:"), "https://ajeno.test"):
            try:
                async with cliente.ws_connect(aula, ssl=confianza, headers={**h, "Origin": ajeno}):
                    raise AssertionError("El aula ha aceptado otro origen.")
            except aiohttp.WSServerHandshakeError as e:
                assert e.status == 403, e.status

    async with portal(datos, "https", **otras, VDI_HSTS="0") as base:
        await no_confia(cliente, base, confianza)
        async with cliente.get(base + "/", ssl=confianza_nueva) as r:
            assert r.status == 200 and HSTS not in r.headers


async def delante(cliente, datos, opciones, confianza):
    async def protocolo(req):
        return web.json_response({"proto": req.headers.get("X-Forwarded-Proto"),
                                  "forwarded": req.headers.get("Forwarded")})

    async def eco(req):
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        await ws.send_str(req.headers["X-Forwarded-Proto"])
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/protocolo", protocolo)
    app.router.add_get("/eco", eco)
    async with TestServer(app, host="127.0.0.1") as servidor:
        otros = {"PUPITRE_MODO": "delante", "PUPITRE_PUERTO_PYTHON": str(servidor.port)}
        h = {"X-Forwarded-Proto": "http", "Forwarded": "proto=http"}
        async with portal(datos, "https", **opciones, **otros) as base:
            async with cliente.get(base + "/protocolo", ssl=confianza, headers=h) as r:
                assert r.status == 200 and await r.json() == {"proto": "https", "forwarded": None}
            async with cliente.ws_connect(base + "/eco", ssl=confianza, headers=h) as ws:
                assert await ws.receive_str() == "https"


async def probar():
    def preparar(a):
        a.hacer("UPDATE personas SET clave=? WHERE usuario='admin'", cifrar(CLAVE))
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','vdi-base','lista',0)")
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) "
                "VALUES('e','E',4,'base','e','vdi-e',1024,1,'aislada','apagado',0)")

    async with portales(preparar) as (_, _, datos, _):
        with tempfile.TemporaryDirectory() as t:
            primera = certificados(Path(t) / "primera")
            segunda = certificados(Path(t) / "segunda")
            async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                           timeout=aiohttp.ClientTimeout(total=10)) as cliente:
                await solo(cliente, datos, primera, segunda)
                await delante(cliente, datos, *primera)


if __name__ == "__main__":
    asyncio.run(probar())
