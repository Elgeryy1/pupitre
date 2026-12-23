"""Fallos de la auditoría de HTTPS, correo y manual. Todo contra 127.0.0.1."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
import os
from pathlib import Path
import socketserver
import stat
import tempfile
import threading
import time
from unittest.mock import patch

import aiohttp
from correo_smtp import ajuste, certificado, comprobar, enviar, relay
from https_externo import portal
from solo_base import arrancar, portales, rust

BIEN = (200, {"ok": True})
CONEXION = (502, {"error": "El servidor de correo no responde, o su certificado no es válido."})
RECHAZO = (502, {"error": "El servidor de correo no ha aceptado el mensaje."})
INTERNO = "detalle-interno-del-servidor"


class Buzon(socketserver.StreamRequestHandler):
    """SMTP sin cifrar que apunta cada orden entera y sabe portarse mal."""
    def handle(self):
        s = self.server
        s.conexiones += 1
        try:
            while s.gotas.is_set():
                self.wfile.write(b"220-un momento\r\n")
                if not s.gotas.wait(0) or s.fin.wait(.02):
                    return
            self.wfile.write(b"220 buzon.test\r\n")
            datos = False
            while linea := self.rfile.readline():
                if datos:
                    datos = linea != b".\r\n"
                    if datos:
                        continue
                else:
                    s.lineas.append(linea.decode().strip())
                    datos = linea.startswith(b"DATA")
                    if linea.startswith(b"QUIT"):
                        return
                    if linea.startswith(b"STARTTLS"):
                        # Lo que sigue al 220 llega sin cifrar: no puede pasar por respuesta de dentro del TLS.
                        self.wfile.write(b"220 Adelante\r\n250-buzon.test\r\n250 AUTH PLAIN\r\n")
                        continue
                    if s.rechaza and linea.startswith(b"MAIL"):
                        self.wfile.write(f"550 {INTERNO}\r\n".encode())
                        continue
                if linea.startswith(b"EHLO"):
                    self.wfile.write(b"250-buzon.test\r\n250 STARTTLS\r\n")
                else:
                    self.wfile.write(b"354 Sigue\r\n" if datos else b"250 Bien\r\n")
        except OSError:
            pass


@contextmanager
def buzon(gotas=False, rechaza=False):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Buzon) as s:
        s.daemon_threads, s.block_on_close = True, False
        s.lineas, s.conexiones, s.rechaza = [], 0, rechaza
        s.gotas, s.fin = threading.Event(), threading.Event()
        if gotas:
            s.gotas.set()
        hilo = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": .025})
        hilo.start()
        try:
            yield s
        finally:
            s.fin.set()
            s.shutdown()
            hilo.join()


@asynccontextmanager
async def con_registro(datos, salida):
    """Como `rust`, y al cerrar deja en `salida` lo que ha escrito en el registro."""
    proceso = await arrancar(datos)
    try:
        yield (await asyncio.wait_for(proceso.stdout.readline(), 10)).decode().strip().removeprefix("Pupitre en ")
    finally:
        if proceso.returncode is None:
            proceso.terminate()
        salida.append((await proceso.communicate())[1].decode())


async def solo_su_autoridad(cliente):
    """Con autoridad propia no vale ninguna otra, tampoco las que el equipo ya reconoce."""
    with tempfile.TemporaryDirectory() as t:
        for n in ("centro", "publica"):
            (Path(t) / n).mkdir()
        _, del_centro = certificado(Path(t) / "centro")
        tls, _ = certificado(Path(t) / "publica")
        with patch.dict(os.environ, SSL_CERT_FILE=str(Path(t) / "publica" / "ca.pem")):
            for modo in ("tls", "starttls"):
                # Sin autoridad propia la pública sí vale: así se sabe que el equipo la reconoce.
                with relay(modo, tls) as s:
                    await comprobar(cliente, s, ajuste(s, modo, "", "localhost", "cuenta-ficticia"), BIEN, cifrado=True)
                with relay(modo, tls) as s:
                    await comprobar(cliente, s, ajuste(s, modo, del_centro, "localhost", "cuenta-ficticia"), CONEXION)
                    assert all(orden not in (b"AUTH", b"MAIL") for orden, _ in s.ordenes), s.ordenes


async def sin_colar_respuestas(cliente):
    with buzon() as s:
        async with portales(lambda a: a.ajustar("correo", ajuste(s, "starttls", usuario="cuenta-ficticia"))) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                assert await enviar(cliente, base, sesiones["admin"]) == CONEXION
        assert not [x for x in s.lineas if x.startswith(("AUTH", "MAIL"))], s.lineas


async def a_gotas(cliente):
    """Quien contesta a gotas no retiene la petición, ni la siguiente, ni gasta hilos sin fin."""
    with buzon(gotas=True) as s, patch.dict(os.environ, VDI_PRUEBA_CORREO_PLAZO="250"):
        async with portales(lambda a: a.ajustar("correo", ajuste(s, "no"))) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                for _ in range(20):
                    antes = time.monotonic()
                    assert await enviar(cliente, base, sesiones["admin"]) == CONEXION
                    assert time.monotonic() - antes < 3
                assert s.conexiones == 16, s.conexiones
                # En cuanto el servidor los suelta, se vuelve a enviar.
                s.gotas.clear()
                for _ in range(40):
                    if (res := await enviar(cliente, base, sesiones["admin"])) == BIEN:
                        break
                    await asyncio.sleep(.05)
                assert res == BIEN, res


async def direcciones(cliente):
    """Lo que el portal da por bueno se envía, igual que en Python y sin colar otro destino."""
    for raro in ("ana..gil@centro.example.test", ".ana@centro.example.test", "ana.@centro.example.test", "ana@centro-.example.test"):
        with buzon() as s:
            cfg = {**ajuste(s, "no"), "remitente": raro}
            async with portales(lambda a: a.ajustar("correo", cfg)) as (_, original, datos, sesiones):
                async with rust(datos) as base:
                    sobres = []
                    for url in (original, base):
                        s.lineas.clear()
                        assert await enviar(cliente, url, sesiones["admin"], raro) == BIEN, (raro, url)
                        sobres.append([x.split(" ")[:2] for x in s.lineas if x.startswith(("MAIL", "RCPT"))])
                    limpio = [[a.upper() for a in x[:1]] + [x[1].split(":", 1)[1]] for x in sobres[1]]
                    assert limpio == [["MAIL", f"<{raro}>"], ["RCPT", f"<{raro}>"]], sobres
                    assert [x[1].lower() for x in sobres[0]] == [x[1].lower() for x in sobres[1]], sobres
                    for malo in (f"{raro}>\r\nRCPT TO:<otro@example.test", f"{raro},otro@example.test", f"<{raro}>"):
                        s.lineas.clear()
                        assert (await enviar(cliente, base, sesiones["admin"], malo))[0] == 400
                        assert not s.lineas


async def registro_del_correo(cliente):
    """El fallo se apunta, como en Python, sin el destino ni lo que haya dicho el servidor."""
    with buzon(rechaza=True) as s:
        async with portales(lambda a: a.ajustar("correo", ajuste(s, "no"))) as (_, _, datos, sesiones):
            salida = []
            async with con_registro(datos, salida) as base:
                assert await enviar(cliente, base, sesiones["admin"]) == RECHAZO
            assert "correo por 127.0.0.1: no ha aceptado el mensaje" in salida[0], salida
            assert INTERNO not in salida[0] and "destino@" not in salida[0], salida


async def clave_de_la_autoridad():
    async with portales() as (_, _, datos, _):
        propio = dict(VDI_TLS="propio", VDI_NOMBRES="localhost,127.0.0.1")
        async with portal(datos, "https", **propio):
            pass
        raiz = datos / "tls" / "raiz.pem"
        antes = raiz.read_bytes()
        raiz.chmod(0o644)
        async with portal(datos, "https", **propio):
            assert stat.S_IMODE(raiz.stat().st_mode) == 0o600
            assert raiz.read_bytes() == antes


async def senal_de_copias(cliente):
    """La señal está en un disco de fuera: ni se lee sin tope ni una tubería deja presa la comprobación."""
    with tempfile.TemporaryDirectory() as t:
        carpeta = Path(t)
        (carpeta / "copia-1").mkdir()
        senal = carpeta / ".copias-de-pupitre"
        async with portales(lambda a: a.ajustar("copias", {"activa": False, "carpeta": t, "senal": "abc"})) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                async def hecha():
                    async with cliente.get(base + "/api/manual/pendiente", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                        assert r.status == 200
                        return (await r.json())["copias"]["hecha"]

                senal.write_text("Señal: abc")
                assert await hecha()
                senal.write_text("x" * 5000 + "Señal: abc")
                assert not await hecha()
                senal.unlink()
                os.mkfifo(senal)
                assert not await hecha()
                senal.unlink()
                senal.write_text("Señal: abc")
                assert await hecha()


CASOS = (solo_su_autoridad, sin_colar_respuestas, a_gotas, direcciones, registro_del_correo, senal_de_copias)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=8)) as cliente:
        fallos = []
        for f in (*(lambda f=f: f(cliente) for f in CASOS), clave_de_la_autoridad):
            try:
                await f()
            except Exception as e:      # se ven todos de una vez
                fallos.append(e)
        if fallos:
            raise ExceptionGroup("Regresiones", fallos)


if __name__ == "__main__":
    asyncio.run(principal())
