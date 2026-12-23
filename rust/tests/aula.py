"""Dos espectadores de una misma pantalla sin abrir más de una conexión VNC."""
import asyncio
import socket
import struct
import aiohttp


async def probar_emision(base, p, c, nativo):
    clase = p.por_nombre["clase"]
    assert isinstance(clase.emisiones.canales, nativo.Emisiones)
    e = p.a.uno("SELECT * FROM escritorios WHERE nombre='Prueba'")
    p.a.marcar(e["id"], "listo")
    p.m.vivos.add(e["uuid"])
    ruta = base + "/api/escritorios/" + e["id"] + "/emision/pantalla"
    a, b = socket.socketpair()
    aperturas = []

    def abrir(u):
        aperturas.append(u)
        return a.detach()

    p.m.pantalla = abrir
    raton = None
    clase.cursor = lambda i: raton
    lee, escribe = await asyncio.open_connection(sock=b)
    try:
        alumno = p.a.uno("SELECT id FROM personas WHERE usuario='ana'")
        ficha = p.a.abrir_sesion(alumno["id"])
        p.a.hacer("UPDATE personas SET cambiar=0 WHERE id=?", alumno["id"])
        async with aiohttp.ClientSession(cookies={"vdi_sesion": ficha}) as otra:
            try:
                await otra.ws_connect(ruta, origin=base)
            except aiohttp.WSServerHandshakeError as err:
                assert err.status == 404
            else:
                raise AssertionError("El escritorio no es suyo")
        escribe.write(b"RFB 003.008\n\x01\x01" + bytes(4) + struct.pack(">HH",4,2) + bytes(20))
        async with c.ws_connect(ruta, origin=base) as uno, c.ws_connect(ruta, origin=base) as dos:
            saludo = await asyncio.wait_for(lee.readexactly(56), 5)
            assert saludo[:14] == b"RFB 003.008\n\x01\x01"
            assert aperturas == [e["uuid"]]
            escribe.write(struct.pack(">BBH4Hi",0,0,1,0,0,4,2,0) + bytes([40,90,160,0])*8)
            foto = await uno.receive_bytes(timeout=4)
            assert struct.unpack(">6H",foto[:12]) == (4,2,0,0,4,2)
            assert foto[12:15] == b"\xff\xd8\xff" and foto == await dos.receive_bytes(timeout=4)
            await uno.send_str("tecla")
            pedido = await asyncio.wait_for(lee.readexactly(10), 3)
            assert pedido[:2] == b"\x03\x01"
            raton = (1, 1)
            for ws in (uno,dos):
                assert await ws.receive_json(timeout=4) == {"x":1,"y":1}
            await uno.close()
            raton = None
            assert await dos.receive_json(timeout=4) == {}
            p.a.hacer("UPDATE personas SET activa=0 WHERE id=1")
            assert (await dos.receive(timeout=6)).type == aiohttp.WSMsgType.CLOSE
        assert await asyncio.wait_for(lee.read(), 4) == b""
    finally:
        p.a.hacer("UPDATE personas SET activa=1 WHERE id=1")
        escribe.close()
        a.close()
        p.m.vivos.discard(e["uuid"])
        p.a.marcar(e["id"], "apagado")
