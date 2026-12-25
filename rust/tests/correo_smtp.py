"""Correo de prueba con un SMTP ficticio y certificados efímeros."""
import asyncio
import base64
from contextlib import closing, contextmanager
from email import policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import socketserver
import sqlite3
import ssl
import subprocess
import tempfile
import threading
from unittest.mock import patch

import aiohttp
from solo_base import ROLES, igual, portales, rust


RUTA = "acceso/correo/probar"
DESTINO = "destino@example.test"
REMITENTE = "remitente@example.test"
FICTICIA = "clave-SMTP-ficticia"


class SMTP(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        s.settimeout(4)
        cifrado = False
        try:
            if self.server.modo == "tls":
                s = self.server.tls.wrap_socket(s, server_side=True)
                cifrado = True
            with closing(s):
                self.conversar(s, cifrado)
        except (OSError, EOFError):
            pass

    def conversar(self, s, cifrado):
        servidor = self.server
        lector = s.makefile("rb")
        try:
            s.sendall(b"220 relay.example.test ESMTP\r\n")
            while linea := lector.readline():
                orden = linea.split(maxsplit=1)[0].upper()
                servidor.ordenes.append((orden, cifrado))
                if orden in (b"EHLO", b"HELO"):
                    opciones = [b"relay.example.test"]
                    if cifrado:
                        opciones.append(b"AUTH PLAIN")
                    elif servidor.modo == "starttls":
                        opciones.append(b"STARTTLS")
                    for i, opcion in enumerate(opciones):
                        s.sendall((b"250 " if i == len(opciones) - 1 else b"250-") + opcion + b"\r\n")
                elif orden == b"STARTTLS":
                    s.sendall(b"220 Puede negociar TLS\r\n")
                    lector.close()
                    s = servidor.tls.wrap_socket(s, server_side=True)
                    lector = s.makefile("rb")
                    cifrado = True
                elif orden == b"AUTH":
                    assert cifrado
                    campos = linea.split()
                    aceptada = (len(campos) == 3 and campos[1] == b"PLAIN"
                                and base64.b64decode(campos[2]).split(b"\0")[-2:]
                                == [b"cuenta-ficticia", FICTICIA.encode()])
                    s.sendall(b"235 Aceptado\r\n" if aceptada and servidor.rechaza != "auth"
                              else b"535 Credenciales rechazadas\r\n")
                elif orden == b"DATA":
                    s.sendall(b"354 Fin con un punto\r\n")
                    partes = []
                    while parte := lector.readline():
                        if parte == b".\r\n":
                            break
                        partes.append(parte)
                    if not parte:
                        return
                    servidor.mensajes.append((BytesParser(policy=policy.default).parsebytes(b"".join(partes)), cifrado))
                    servidor.destino.set()
                    servidor.responder.wait(4)
                    s.sendall(b"250 Aceptado\r\n")
                elif orden == b"QUIT":
                    s.sendall(b"221 Cierre\r\n")
                    return
                elif orden == b"MAIL" and servidor.rechaza == "mensaje":
                    s.sendall(b"550 Remitente rechazado\r\n")
                else:
                    s.sendall(b"250 Aceptado\r\n")
        finally:
            lector.close()
            s.close()


@contextmanager
def relay(modo="no", tls=None, rechaza="", esperar=False):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), SMTP) as s:
        s.daemon_threads = True
        s.modo, s.tls, s.rechaza = modo, tls, rechaza
        s.mensajes, s.ordenes = [], []
        s.destino, s.responder = threading.Event(), threading.Event()
        if not esperar:
            s.responder.set()
        hilo = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": .025})
        hilo.start()
        try:
            yield s
        finally:
            s.responder.set()
            s.shutdown()
            hilo.join()


def ajuste(s, modo, ca="", servidor="127.0.0.1", usuario=""):
    return {"servidor": servidor, "puerto": s.server_address[1], "cifrado": modo,
            "usuario": usuario, "remitente": REMITENTE, "ca": ca}


async def enviar(cliente, url, sesion, para=DESTINO, origen=True):
    h = {"Cookie": "vdi_sesion=" + sesion}
    if origen:
        h["Origin"] = url
    async with cliente.post(f"{url}/api/{RUTA}", headers=h, json={"para": para}) as r:
        return r.status, await r.json()


def probado(bd):
    fila = bd.execute("SELECT valor FROM ajustes WHERE clave='correo_probado'").fetchone()
    return json.loads(fila[0]) if fila else None


async def validar(cliente):
    async with portales() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for rol in (*ROLES, None):
                estado = 409 if rol == "admin" else 403 if rol else 401
                await igual(cliente, original, base, sesiones, rol, "POST", RUTA, {"para": DESTINO}, estado)
            for direccion in (None, "", 5, "sin-arroba", f"{DESTINO}\r\nBcc: extra@example.test"):
                await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, {"para": direccion}, 400)
            assert (await enviar(cliente, base, sesiones["admin"], origen=False))[0] == 403


async def comprobar(cliente, s, cfg, resultado, cifrado=False, python=True):
    def preparar(a):
        a.ajustar("correo", cfg)

    async with portales(preparar) as (a, original, datos, sesiones):
        secreto = datos / "secretos.json"
        fd = os.open(secreto, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"correo": FICTICIA}, f)
        async with rust(datos) as base:
            if python:
                with patch("vdi.partes.acceso.Secretos.leer", return_value=FICTICIA):
                    assert await enviar(cliente, original, sesiones["admin"]) == resultado
                assert probado(a.db) == (cfg if resultado[0] == 200 else None)
            assert await enviar(cliente, base, sesiones["admin"]) == resultado
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert probado(bd) == (cfg if resultado[0] == 200 else None)
    if resultado[0] == 200:
        assert len(s.mensajes) == (2 if python else 1)
        for m, tls in s.mensajes:
            assert tls == cifrado
            assert str(m["From"]) == f"Pupitre <{REMITENTE}>"
            assert str(m["To"]) == DESTINO and m["Subject"] == "Prueba de Pupitre"
            assert m["Auto-Submitted"] == "auto-generated" and m["Message-ID"] and m["Date"]
            assert m.get_body().get_content().strip() == "Si lees esto, el portal ya puede enviar correos."
    else:
        assert not s.mensajes


async def sin_bloqueo(cliente):
    with relay(esperar=True) as s:
        cfg = ajuste(s, "no")

        def preparar(a):
            a.ajustar("correo", cfg)

        async with portales(preparar) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                pendiente = asyncio.create_task(enviar(cliente, base, sesiones["admin"]))
                try:
                    assert await asyncio.to_thread(s.destino.wait, 3)
                    async with cliente.get(base + "/api/yo", timeout=aiohttp.ClientTimeout(total=2)) as r:
                        assert r.status == 200
                finally:
                    s.responder.set()
                assert await pendiente == (200, {"ok": True})
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                assert probado(bd) == cfg


def certificado(carpeta):
    clave, cert = carpeta / "clave.pem", carpeta / "cert.pem"
    ca, privada = carpeta / "ca.pem", carpeta / "ca.key"
    solicitud, extensiones = carpeta / "req.pem", carpeta / "ext"
    extensiones.write_text("subjectAltName=DNS:localhost\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n")

    def openssl(*args):
        subprocess.run(["openssl", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=CA de ensayo", "-addext", "basicConstraints=critical,CA:TRUE",
            "-keyout", privada, "-out", ca)
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
            "-keyout", clave, "-out", solicitud)
    openssl("x509", "-req", "-in", solicitud, "-CA", ca, "-CAkey", privada,
            "-CAcreateserial", "-days", "1", "-extfile", extensiones, "-out", cert)
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(cert, clave)
    return contexto, ca.read_text()


async def solo_la_autoridad_propia(cliente, tls, ca_del_sistema):
    """Con autoridad propia no valen las del sistema, como en Python."""
    with tempfile.TemporaryDirectory() as t:
        _, ajena = certificado(Path(t))
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(ca_del_sistema)}):
        for modo in ("tls", "starttls"):
            # Control: sin autoridad propia, Rust sí se fía de la del sistema.
            with relay(modo, tls) as s:
                await comprobar(cliente, s, ajuste(s, modo, "", "localhost", "cuenta-ficticia"),
                                (200, {"ok": True}), cifrado=True, python=False)
            with relay(modo, tls) as s:
                await comprobar(cliente, s, ajuste(s, modo, ajena, "localhost", "cuenta-ficticia"),
                                (502, {"error": "El servidor de correo no responde, o su certificado no es válido."}))
                assert all(orden not in (b"AUTH", b"MAIL") for orden, _ in s.ordenes)


async def plazo_total(cliente):
    """Un servidor que no acaba no se lleva más que el plazo del envío entero."""
    with relay(esperar=True) as s:
        def preparar(a):
            a.ajustar("correo", ajuste(s, "no"))

        with patch.dict(os.environ, {"VDI_PRUEBA_CORREO_PLAZO": "1000"}):
            async with portales(preparar) as (_, _, datos, sesiones):
                async with rust(datos) as base:
                    estado, _ = await asyncio.wait_for(enviar(cliente, base, sesiones["admin"]), 3)
                    assert estado == 502, estado
                with closing(sqlite3.connect(datos / "portal.db")) as bd:
                    assert probado(bd) is None


async def principal():
    bien = (200, {"ok": True})
    conexion = (502, {"error": "El servidor de correo no responde, o su certificado no es válido."})
    mensaje = (502, {"error": "El servidor de correo no ha aceptado el mensaje."})
    auth = (502, {"error": "El servidor de correo no acepta el usuario o la contraseña."})
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=6)) as cliente:
        await validar(cliente)
        with relay() as s:
            await comprobar(cliente, s, ajuste(s, "no"), bien)
        with relay(rechaza="mensaje") as s:
            await comprobar(cliente, s, ajuste(s, "no"), mensaje)
        with relay() as s:
            await comprobar(cliente, s, ajuste(s, "starttls"), conexion)
            assert all(orden not in (b"AUTH", b"MAIL") for orden, _ in s.ordenes)
        with relay() as s:
            await comprobar(cliente, s, ajuste(s, "no", usuario="cuenta-ficticia"), conexion, python=False)
            assert not s.ordenes
        with tempfile.TemporaryDirectory() as t:
            tls, ca = certificado(Path(t))
            for modo in ("tls", "starttls"):
                with relay(modo, tls) as s:
                    await comprobar(cliente, s, ajuste(s, modo, ca, "localhost", "cuenta-ficticia"), bien, cifrado=True)
                    assert sum(orden == b"AUTH" and seguro for orden, seguro in s.ordenes) == 2
            with relay("tls", tls, rechaza="auth") as s:
                await comprobar(cliente, s, ajuste(s, "tls", ca, "localhost", "cuenta-ficticia"), auth)
            with relay("tls", tls) as s:
                await comprobar(cliente, s, ajuste(s, "tls", ca), conexion)
                assert not s.ordenes
            with relay("tls", tls) as s:
                await comprobar(cliente, s, ajuste(s, "tls", servidor="localhost"), conexion)
                assert not s.ordenes
            await solo_la_autoridad_propia(cliente, tls, Path(t) / "ca.pem")
        await sin_bloqueo(cliente)
        await plazo_total(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
