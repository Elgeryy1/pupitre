"""Una pantalla para muchos ojos. Un solo cliente RFB por escritorio, que nunca envía teclas, y una sola compresión por
cambio: que la vean dos o cuarenta personas cuesta casi lo mismo. Sale en JPEG por WebSocket, solo de ida."""
import asyncio, contextlib, io, logging, socket, struct
from PIL import Image

log = logging.getLogger("vdi")
PAUSA, CALIDAD, TOPE = 0.12, 72, 5120 * 2880


def jpeg(img):
    b = io.BytesIO()
    img.save(b, "JPEG", quality=CALIDAD)
    return b.getvalue()


class Emision:
    def __init__(self, abrir, cursor=lambda: None):
        self.abrir, self.cursor = abrir, cursor
        self.img, self.version, self.trozo, self.entera = None, 0, None, (0, None)
        self.viva, self.cambio, self.tarea, self.publico = True, asyncio.Event(), None, 0
        self.cerrojo = asyncio.Lock()

    def avisar(self):
        self.cambio.set()
        self.cambio = asyncio.Event()

    async def correr(self):
        escribe = None
        try:
            fd = await asyncio.to_thread(self.abrir)
            if fd is None:
                return
            lee, escribe = await asyncio.open_connection(sock=socket.socket(fileno=fd))
            async with asyncio.timeout(10):
                await self._saludar(lee, escribe)
            while True:
                hay = await self._leer(lee)
                if hay is None:
                    continue
                if hay:
                    await self._publicar(hay)
                await asyncio.sleep(PAUSA)
                self._pedir(escribe, 1)
        except (OSError, asyncio.IncompleteReadError, TimeoutError, ValueError) as err:
            log.info("emisión: %r", err)
        finally:
            self.viva = False
            self.avisar()
            if escribe:
                escribe.close()

    async def _saludar(self, lee, escribe):
        await lee.readexactly(12)
        escribe.write(b"RFB 003.008\n")
        if 1 not in await lee.readexactly((await lee.readexactly(1))[0]):
            raise ValueError("seguridad")
        escribe.write(b"\x01")
        if await lee.readexactly(4) != bytes(4):
            raise ValueError("rechazada")
        escribe.write(b"\x01")
        w, h, _, n = struct.unpack(">HH16sI", await lee.readexactly(24))
        await lee.readexactly(min(n, 4096))
        self._medida(w, h)
        escribe.write(struct.pack(">Bxxx4B3H3Bxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0) + struct.pack(">BxH2i", 2, 2, 0, -223))
        self._pedir(escribe, 0)

    def _medida(self, w, h):
        if not 0 < w * h <= TOPE:
            raise ValueError("medida")
        self.img = Image.new("RGB", (w, h))

    def _pedir(self, escribe, parcial):
        escribe.write(struct.pack(">BB4H", 3, parcial, 0, 0, *self.img.size))

    async def _leer(self, lee):
        """Aplica un mensaje. Devuelve el recuadro que ha cambiado, () si nada, o None si no era de imagen."""
        t = (await lee.readexactly(1))[0]
        if t == 3:
            n = abs(struct.unpack(">xxxi", await lee.readexactly(7))[0])
            while n > 0:                        # portapapeles de la máquina: ni se guarda ni se reenvía
                n -= len(await lee.readexactly(min(n, 65536)))
            return None
        if t == 2:
            return None
        if t != 0:
            raise ValueError(f"mensaje {t}")
        caja = ()
        for _ in range(struct.unpack(">xH", await lee.readexactly(3))[0]):
            x, y, w, h, cod = struct.unpack(">4Hi", await lee.readexactly(12))
            if cod == -223:
                self._medida(w, h)
                caja = (0, 0, w, h)
                continue
            if cod != 0:
                raise ValueError(f"codificación {cod}")
            if w * h > TOPE:
                raise ValueError("recuadro")
            if w and h:
                self.img.paste(Image.frombuffer("RGB", (w, h), await lee.readexactly(w * h * 4), "raw", "BGRX", 0, 1), (x, y))
                caja = (min(caja[0], x), min(caja[1], y), max(caja[2], x + w), max(caja[3], y + h)) if caja else (x, y, x + w, y + h)
        return caja

    def _paquete(self, x, y, w, h, foto):
        return struct.pack(">6H", *self.img.size, x, y, w, h) + foto

    async def _publicar(self, caja):
        x, y, x2, y2 = caja[0], caja[1], min(caja[2], self.img.width), min(caja[3], self.img.height)
        if x2 <= x or y2 <= y:
            return
        async with self.cerrojo:
            foto = await asyncio.to_thread(jpeg, self.img.crop((x, y, x2, y2)))
            self.version, self.trozo = self.version + 1, self._paquete(x, y, x2 - x, y2 - y, foto)
        self.avisar()

    async def completa(self):
        async with self.cerrojo:
            if self.entera[0] != self.version:
                self.entera = (self.version, self._paquete(0, 0, *self.img.size, await asyncio.to_thread(jpeg, self.img)))
            return self.entera

    async def seguir(self, ws, sigue):
        """Envía a un navegador hasta que se vaya, se corte la emisión o sigue() diga que no. Quien va lento se salta imágenes."""
        vista, raton = 0, None
        while self.viva and not ws.closed and sigue():
            espera = self.cambio
            if vista != self.version:
                vista, dato = (self.version, self.trozo) if vista and vista == self.version - 1 else await self.completa()
                await ws.send_bytes(dato)
            c = self.cursor()
            if c != raton:
                raton = c
                await ws.send_json({"x": c[0], "y": c[1]} if c else {})
            with contextlib.suppress(TimeoutError):
                if vista == self.version:
                    await asyncio.wait_for(espera.wait(), 0.15)


class Emisiones:
    """Se abre con la primera persona que mira y se cierra con la última."""
    def __init__(self):
        self.l = {}

    async def ver(self, clave, abrir, cursor, ws, sigue):
        x = self.l.get(clave)
        if not x or not x.viva:
            x = self.l[clave] = Emision(abrir, cursor)
            x.tarea = asyncio.create_task(x.correr())
        x.publico += 1
        try:
            await x.seguir(ws, sigue)
        finally:
            x.publico -= 1
            if not x.publico:
                x.tarea.cancel()
                if self.l.get(clave) is x:
                    del self.l[clave]
