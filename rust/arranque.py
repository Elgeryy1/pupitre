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
    from vdi import rfb, vnc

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

    vnc.Rfb = Rfb
    rfb.Filtro = Filtro
    return nativo


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    conectar(sys.argv.pop(1))
    runpy.run_module("vdi", run_name="__main__", alter_sys=True)
