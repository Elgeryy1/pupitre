"""Cliente VNC mínimo hacia QEMU: sonido, portapapeles y tamaño de pantalla. Nunca pide imagen, así que apenas gasta.
Se usa como segunda conexión a una máquina, a la vez que la pantalla del navegador o el programa de escritorio."""
import asyncio, socket, struct, zlib

SONIDO, TAMANO, PORTAPAPELES = -259, -308, struct.unpack(">i", bytes.fromhex("c0a1e5ce"))[0]
TEXTO, CAPS, PIDE, HAY, DA = 1, 1 << 24, 1 << 25, 1 << 27, 1 << 28      # portapapeles extendido
MAX_TEXTO, FREC, CANALES = 2**20, 48000, 2


class Rfb:
    def __init__(self, lee, escribe):
        self.lee, self.escribe, self.pantallas = lee, escribe, b""

    @classmethod
    async def abrir(cls, fd, *extras):
        """fd: de openGraphicsFD. extras: SONIDO, TAMANO, PORTAPAPELES."""
        x = cls(*await asyncio.open_connection(sock=socket.socket(fileno=fd), limit=2**22))
        try:
            await asyncio.wait_for(x._saludar(extras), 10)
        except BaseException:
            x.cerrar()
            raise
        return x

    async def _saludar(self, extras):
        await self.lee.readexactly(12)
        self.escribe.write(b"RFB 003.008\n")
        tipos = await self.lee.readexactly((await self.lee.readexactly(1))[0])
        if 1 not in tipos:
            raise ConnectionError("la pantalla pide una contraseña inesperada")
        self.escribe.write(b"\x01")
        if await self.lee.readexactly(4) != b"\0\0\0\0":
            raise ConnectionError("la pantalla rechaza la conexión")
        self.escribe.write(b"\x01")                                     # compartida
        await self.lee.readexactly(20)
        await self.lee.readexactly(struct.unpack(">I", await self.lee.readexactly(4))[0])
        lista = (0, *extras)
        self.escribe.write(struct.pack(f">BxH{len(lista)}i", 2, len(lista), *lista))
        await self.escribe.drain()

    def cerrar(self):
        self.escribe.close()

    def oir(self):
        self.escribe.write(struct.pack(">BBHBBI", 255, 1, 2, 3, CANALES, FREC) + struct.pack(">BBH", 255, 1, 0))    # 16 bits con signo; empezar

    def _cortar(self, banderas, datos=b""):
        self.escribe.write(struct.pack(">BxxxiI", 6, -(4 + len(datos)), banderas) + datos)

    def ofrecer_texto(self):
        self._cortar(HAY | TEXTO)

    def pedir_texto(self):
        self._cortar(PIDE | TEXTO)

    def dar_texto(self, texto):
        b = texto.encode()[:MAX_TEXTO].decode("utf-8", "ignore").encode() + b"\0"
        self._cortar(DA | TEXTO, zlib.compress(struct.pack(">I", len(b)) + b))

    def medir(self, ancho, alto):
        """Pide al escritorio ese tamaño de pantalla, como hace el navegador."""
        if self.pantallas:
            self.escribe.write(struct.pack(">BxHHBx", 251, ancho, alto, 1) + self.pantallas[:4] + struct.pack(">HHHH", 0, 0, ancho, alto) + self.pantallas[12:16])

    async def sucesos(self):
        """Genera (nombre, dato): ("empieza"|"para", None), ("sonido", bytes), ("hay", bool), ("piden", None), ("texto", str)."""
        n = self.lee.readexactly
        while True:
            tipo = (await n(1))[0]
            if tipo == 0:
                for _ in range(struct.unpack(">xH", await n(3))[0]):
                    _, _, _, _, cod = struct.unpack(">HHHHi", await n(12))
                    if cod == TAMANO:
                        cuantas = (await n(4))[0]
                        self.pantallas = await n(16 * cuantas)
                    elif cod != SONIDO:
                        raise ConnectionError(f"respuesta inesperada de la pantalla ({cod})")
            elif tipo == 1:
                await n(6 * struct.unpack(">xHH", await n(5))[1])
            elif tipo == 2:
                yield "timbre", None
            elif tipo == 3:
                largo = struct.unpack(">xxxi", await n(7))[0]
                if abs(largo) > 2 * MAX_TEXTO:
                    raise ConnectionError("portapapeles demasiado grande")
                dato = await n(abs(largo))
                if largo < 0 and len(dato) >= 4:
                    for x in self._portapapeles(struct.unpack(">I", dato[:4])[0], dato[4:]):
                        yield x
            elif tipo == 255:
                sub, op = struct.unpack(">BH", await n(3))
                if sub != 1:
                    raise ConnectionError("respuesta inesperada de la pantalla")
                if op == 2:
                    yield "sonido", await n(min(struct.unpack(">I", await n(4))[0], 2**22))
                else:
                    yield ("empieza" if op == 1 else "para"), None
            else:
                raise ConnectionError(f"respuesta inesperada de la pantalla ({tipo})")

    def _portapapeles(self, banderas, dato):
        if banderas & CAPS:
            self._cortar(CAPS | PIDE | HAY | DA | TEXTO, struct.pack(">I", 0))
        elif banderas & HAY:
            yield "hay", bool(banderas & TEXTO)
        elif banderas & PIDE and banderas & TEXTO:
            yield "piden", None
        elif banderas & DA and banderas & TEXTO:
            try:
                d = zlib.decompressobj().decompress(dato, MAX_TEXTO + 8)        # el invitado puede mandar una bomba: con tope
            except zlib.error:
                return
            largo = min(struct.unpack(">I", d[:4])[0], MAX_TEXTO) if len(d) >= 4 else 0
            yield "texto", d[4:4 + largo].decode("utf-8", "replace").rstrip("\0")
