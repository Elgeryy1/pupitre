"""WebSocket real, extremo de la máquina simulado con un par de sockets."""
import asyncio
import socket
import aiohttp
from pruebas.test_clase import SALUDO, PIDE, tecla, raton, texto


async def pantalla(base, p, c, nativo):
    e = p.a.nuevo_escritorio("Prueba", 1, "debian13xfce", 2048, 2, "internet", "vdi")
    p.a.marcar(e["id"], "listo")
    p.m.vivos.add(e["uuid"])
    ruta = base + "/api/escritorios/" + e["id"] + "/pantalla"
    async with aiohttp.ClientSession() as anonimo:
        try:
            await anonimo.ws_connect(ruta, origin=base)
        except aiohttp.WSServerHandshakeError as err:
            assert err.status == 401
        else:
            raise AssertionError("Falta sesión")
    a, b = socket.socketpair()
    p.m.pantalla = lambda u: a.detach() if u == e["uuid"] else None
    lee, escribe = await asyncio.open_connection(sock=b)

    async def recibe(dato):
        assert await asyncio.wait_for(lee.readexactly(len(dato)), 3) == dato

    try:
        async with c.ws_connect(ruta, origin=base) as ws:
            escribe.write(b"RFB 003.008\n")
            assert await ws.receive_bytes(timeout=3) == b"RFB 003.008\n"
            await ws.send_bytes(SALUDO[:4])
            await ws.send_bytes(SALUDO[4:] + tecla(97) + raton(1, 7, 9))
            await recibe(SALUDO + tecla(97) + raton(1, 7, 9))
            conexion = next(iter(p.abiertas))
            assert isinstance(conexion.filtro, nativo.Filtro)
            assert (conexion.filtro.x, conexion.filtro.y) == (7, 9)
            conexion.mandar(False)
            await recibe(tecla(97, 0) + raton(0, 7, 9))
            await ws.send_bytes(tecla(98) + PIDE)
            await recibe(PIDE)
            conexion.mandar(True)
            conexion.compartir(False)
            await ws.send_bytes(texto(b"no") + PIDE)
            await recibe(PIDE)
            await ws.send_bytes(b"\x07")
            assert (await ws.receive(timeout=3)).type == aiohttp.WSMsgType.CLOSE
    finally:
        escribe.close()
        a.close()
        p.m.vivos.discard(e["uuid"])
        p.a.marcar(e["id"], "apagado")
