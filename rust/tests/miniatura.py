"""Fuerza la ruta de captura VNC sin usar libvirt ni una pantalla real."""
import asyncio
import io
import socket
import struct
from types import SimpleNamespace
import libvirt
from PIL import Image
from vdi.motor import Motor


async def probar_miniatura(base, p, c):
    e = p.a.uno("SELECT * FROM escritorios WHERE nombre='Prueba'")
    p.a.marcar(e["id"], "listo")
    p.m.vivos.add(e["uuid"])
    ruta = base + "/api/escritorios/" + e["id"] + "/miniatura"
    a, b = socket.socketpair()

    def sin_imagen(*args):
        raise libvirt.libvirtError("No hay captura directa")

    motor = SimpleNamespace(c=SimpleNamespace(newStream=lambda _: None),
                            dominio=lambda _: SimpleNamespace(screenshot=sin_imagen),
                            pantalla=lambda _: a.detach())
    p.m.miniatura = lambda u: Motor.miniatura(motor, u)
    lee, escribe = await asyncio.open_connection(sock=b)
    try:
        escribe.write(b"RFB 003.008\n\x01\x01" + bytes(4) + struct.pack(">HH",16,8) + bytes(20))
        for x, color in [(0, 40),(0, 100),(8, 240)]:
            escribe.write(struct.pack(">BBH4Hi",0,0,1,x,0,8,8,0) + bytes([color,color,color,0])*64)
        res = await c.get(ruta)
        assert res.status == 200 and res.content_type == "image/jpeg"
        assert res.headers["Cache-Control"] == "no-store"
        with Image.open(io.BytesIO(await res.read())) as img:
            assert img.size == (16,8)
            assert abs(img.getpixel((1,1))[0]-100) < 4
            assert abs(img.getpixel((13,1))[0]-240) < 4
        assert (await asyncio.wait_for(lee.read(), 4)).startswith(b"RFB 003.008\n")
    finally:
        escribe.close()
        a.close()
        p.m.vivos.discard(e["uuid"])
        p.a.marcar(e["id"], "apagado")
