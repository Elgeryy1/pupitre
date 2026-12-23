"""Extremo VNC simulado y ruta WebSocket de sonido del portal."""
import asyncio
import socket
import struct
import aiohttp
from vdi import vnc
from pruebas.test_clase import codif


async def probar_sonido(base, p, c, nativo):
    e = p.a.uno("SELECT * FROM escritorios WHERE nombre='Prueba'")
    p.a.marcar(e["id"], "listo")
    p.m.vivos.add(e["uuid"])
    ruta = base + "/api/escritorios/" + e["id"] + "/sonido"
    a, b = socket.socketpair()

    class Dominio:
        def XMLDesc(self):
            return "<domain><devices><graphics type='vnc'/></devices></domain>"

        def openGraphicsFD(self, numero, flags):
            assert numero == 0
            return a.detach()

    p.m.dominio = lambda u: Dominio() if u == e["uuid"] else None
    lee, escribe = await asyncio.open_connection(sock=b)
    saludo = b"RFB 003.008\n\x02\x02\x01" + bytes(28)
    try:
        try:
            await c.ws_connect(ruta, origin="http://otro.test")
        except aiohttp.WSServerHandshakeError as err:
            assert err.status == 403
        else:
            raise AssertionError("Se necesita el origen correcto")
        escribe.write(saludo)
        async with c.ws_connect(ruta, origin=base) as ws:
            esperado = b"RFB 003.008\n\x01\x01" + codif(0, vnc.SONIDO)
            esperado += struct.pack(">BBHBBI",255,1,2,3,2,48000) + struct.pack(">BBH",255,1,0)
            assert await asyncio.wait_for(lee.readexactly(len(esperado)), 4) == esperado
            muestra = b"\x01\xff\x00\x02" * 480
            escribe.write(struct.pack(">BBHI",255,1,2,len(muestra)) + muestra)
            assert await ws.receive_bytes(timeout=4) == muestra
            # Revocar la sesión también corta una conexión en curso.
            p.a.hacer("UPDATE personas SET activa=0 WHERE id=1")
            assert (await ws.receive(timeout=8)).type == aiohttp.WSMsgType.CLOSE
        assert await asyncio.wait_for(lee.read(), 4) == b""
    finally:
        p.a.hacer("UPDATE personas SET activa=1 WHERE id=1")
        escribe.close()
        a.close()
        p.m.vivos.discard(e["uuid"])
        p.a.marcar(e["id"], "apagado")

    a, b = socket.socketpair()
    lee, escribe = await asyncio.open_connection(sock=b)
    escribe.write(saludo)
    x = await vnc.Rfb.abrir(a.detach(), vnc.PORTAPAPELES, vnc.TAMANO)
    try:
        assert isinstance(x.cliente, nativo.Rfb)
        x.medir(1280,720)
        x.ofrecer_texto()
        x.pedir_texto()
        x.dar_texto("á")
        cab = b"RFB 003.008\n\x01\x01" + codif(0, vnc.PORTAPAPELES, vnc.TAMANO)
        assert await asyncio.wait_for(lee.readexactly(len(cab)), 4) == cab
        assert (await asyncio.wait_for(lee.readexactly(24), 4))[0] == 251
        for bandera in (vnc.HAY, vnc.PIDE, vnc.DA):
            orden = await asyncio.wait_for(lee.readexactly(12), 4)
            assert int.from_bytes(orden[-4:]) == bandera | vnc.TEXTO
        escribe.write(b"\x02")
        assert await asyncio.wait_for(anext(x.sucesos()), 4) == ("timbre", None)
        # El otro extremo deja de leer pero no cierra su escritura.
        escribe.get_extra_info("socket").shutdown(socket.SHUT_RD)
        x.pedir_texto()
        try:
            await asyncio.wait_for(anext(x.sucesos()), 4)
        except ConnectionError:
            pass
        else:
            raise AssertionError("El lector no detectó la caída del escritor")
    finally:
        x.cerrar()
        escribe.close()
