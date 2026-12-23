"""Conecta las consolas nativas antes de que el portal importe sus clases."""
import importlib.util
from pathlib import Path
import runpy
import socket
import sys


def enviar(canal, fd):
    if fd is None:
        return False
    with socket.socket(fileno=fd) as pantalla, socket.fromfd(canal, socket.AF_UNIX, socket.SOCK_DGRAM) as destino:
        socket.send_fds(destino, [b"x"], [pantalla.fileno()])
    return True


def conectar(ruta):
    from vdi import emision, rfb, vnc

    spec = importlib.util.spec_from_file_location("consolas", ruta)
    nativo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nativo)

    class Filtro(nativo.Filtro):
        def pasar(self, dato):
            try:
                return super().pasar(dato)
            except ValueError as err:
                raise rfb.Raro(str(err)) from err

    class Rfb:
        @classmethod
        async def abrir(cls, fd, *extras):
            x = cls()
            x.cliente = await nativo.Rfb.abrir(lambda canal: enviar(canal, fd), extras)
            return x

        def __getattr__(self, nombre):
            return getattr(self.cliente, nombre)

        async def sucesos(self):
            while True:
                yield await self.cliente.suceso()

    class Emisiones:
        def __init__(self):
            self.canales = nativo.Emisiones()

        async def ver(self, clave, abrir, cursor, ws, sigue):
            espectador = self.canales.ver(clave, lambda canal: enviar(canal, abrir()), cursor)
            while not ws.closed and sigue():
                dato = await espectador.paso()
                if dato is False:
                    break
                if isinstance(dato, bytes):
                    await ws.send_bytes(dato)
                elif isinstance(dato, str):
                    await ws.send_str(dato)

    emision.Emisiones = Emisiones
    vnc.Rfb = Rfb
    rfb.Filtro = Filtro
    return nativo


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    conectar(sys.argv.pop(1))
    runpy.run_module("vdi", run_name="__main__", alter_sys=True)
