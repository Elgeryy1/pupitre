"""Paso de SPICE por el portal. QEMU no abre ningún puerto: el programa de escritorio llega como a un proxy HTTP, y cada
canal se une a la máquina con openGraphicsFD.

El canal del agente dentro de la máquina es de «qemu-vdagent», del que depende el portapapeles del navegador. SPICE querría
quedárselo, así que no se le da: el portal hace de agente ante el programa y traduce portapapeles y tamaño de pantalla a una
conexión VNC propia (vnc.py). Los dos visores funcionan a la vez."""
import asyncio, contextlib, logging, struct
from . import vnc

log = logging.getLogger("vdi")
MAGIA, CAP_MINI, TOPE = b"REDQ", 1 << 3, 2**24
PRINCIPAL, ENTRADAS, SONIDO, MICRO, USB = 1, 3, 5, 6, 9
# Mensajes del canal principal
INIT, AGENTE_DATOS, AGENTE_FICHAS = 103, 109, 110
C_AGENTE = (106, 107, 108)                              # empezar, datos, fichas
# Agente
MONITORES, RESPUESTA, PORTAPAPELES, CAPACIDADES, TENGO, DAME, SUELTO = 2, 3, 4, 6, 7, 8, 9
SABE = 1 << 1 | 1 << 2 | 1 << 5 | 1 << 6 | 1 << 7 | 1 << 8 | 1 << 13     # monitores, respuesta, portapapeles por petición y con selección, LF, sin archivos
UTF8 = 1


async def enlace(lee, limite=4096):
    """Saludo SPICE de un lado: devuelve sus bytes tal cual y su contenido."""
    cab = await lee.readexactly(16)
    largo = struct.unpack("<I", cab[12:])[0]
    if cab[:4] != MAGIA or not 18 <= largo <= limite:
        raise ConnectionError("no habla SPICE")
    return cab, await lee.readexactly(largo)


def capacidades(cuerpo, donde):
    comunes, _, desde = struct.unpack_from("<III", cuerpo, donde)
    if not 0 < comunes <= 8 or desde + 4 > len(cuerpo):
        return 0
    return struct.unpack_from("<I", cuerpo, desde)[0]


def canal(cuerpo):
    return cuerpo[4]


async def copiar(lee, escribe, espera=None):
    """Con «espera», corta si el otro lado deja de leer: QEMU se para entero mientras un programa SPICE no recoge su imagen."""
    while dato := await lee.read(65536):
        escribe.write(dato)
        await asyncio.wait_for(escribe.drain(), espera)


async def unir(cliente, maquina, saludo, agente=None, entradas=None):
    """Une un canal ya identificado. Con «agente», es el principal y el portal hace de agente del escritorio. Con «entradas», el de teclado y ratón."""
    (cl, ce), (ml, me), (cab, cuerpo) = cliente, maquina, saludo
    me.write(cab + cuerpo)
    cab2, cuerpo2 = await asyncio.wait_for(enlace(ml), 10)
    ce.write(cab2 + cuerpo2)
    mini = capacidades(cuerpo, 6) & CAP_MINI and capacidades(cuerpo2, 166) & CAP_MINI
    if agente and mini:
        ida, vuelta = agente.del_cliente(cl, me), agente.de_la_maquina(ml, ce)
    elif entradas:
        if not mini:
            raise ConnectionError("programa SPICE demasiado antiguo")       # sin cabeceras cortas no se sabría dónde empieza cada tecla
        ida, vuelta = entradas.del_cliente(cl, me), copiar(ml, ce, 8)
    else:
        ida, vuelta = copiar(cl, me), copiar(ml, ce, 8)
    tareas = [asyncio.create_task(x) for x in (ida, vuelta)]
    if agente and mini:
        tareas.append(asyncio.create_task(agente.del_escritorio()))
    try:
        await asyncio.wait(tareas[:2], return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tareas:
            t.cancel()
        for r in await asyncio.gather(*tareas, return_exceptions=True):
            if isinstance(r, Exception) and not isinstance(r, (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError)):
                log.warning("canal SPICE: %r", r)


class Entradas:
    """Teclado y ratón de un programa SPICE. Hace lo que rfb.Filtro con el navegador: quien no manda, no teclea."""
    def __init__(self, manda=True):
        self.manda, self.x, self.y, self.me = manda, 0, 0, None
        self.teclas, self.botones, self.usb = set(), set(), set()      # usb: canales abiertos de aparatos redirigidos

    async def del_cliente(self, cl, me):
        me.write(await cl.readexactly(4 + 128))
        self.me = me
        try:
            while True:
                tipo, largo = struct.unpack("<HI", await cl.readexactly(6))
                if largo > 65536:
                    raise ConnectionError("mensaje SPICE desmedido")
                dato = self.pasar(tipo, await cl.readexactly(largo))
                if dato is not None:
                    me.write(struct.pack("<HI", tipo, len(dato)) + dato)
                    await me.drain()
        finally:
            self.me = None

    def pasar(self, tipo, d):
        """Lo que se manda a la máquina, o None. Los movimientos pasan siempre, sin botones: QEMU tiene que ir confirmándolos."""
        if tipo in (101, 102, 104, 111, 112, 113, 114) and len(d) < {101: 4, 102: 4, 104: 1, 111: 10, 112: 11, 113: 3, 114: 3}[tipo]:
            raise ConnectionError("mensaje SPICE incompleto")
        if tipo == 112:
            self.x, self.y = struct.unpack_from("<II", d)
        if not self.manda:
            return d[:8] + b"\0\0" + d[10:] if tipo in (111, 112) else None if 101 <= tipo <= 114 else d
        if tipo == 101 and len(self.teclas) < 64:
            self.teclas.add(struct.unpack_from("<I", d)[0])
        elif tipo == 102:
            self.teclas = {t for t in self.teclas if suelta(t) != struct.unpack_from("<I", d)[0]}
        elif tipo == 113:
            self.botones.add(d[0])
        elif tipo == 114:
            self.botones.discard(d[0])
        return d

    def mandar(self, si):
        """Da o quita el mando. Al quitarlo se sueltan aquí mismo teclas y botones, así que no queda nada que enviar."""
        if self.manda and not si and self.me:
            for t in self.teclas:
                self.me.write(struct.pack("<HII", 102, 4, suelta(t)))
            for b in self.botones:
                self.me.write(struct.pack("<HIBH", 114, 3, b, 0))
        if not si:
            self.teclas, self.botones = set(), set()
            for x in self.usb:
                x.close()
        self.manda = si
        return b""


def suelta(t):
    """Código de soltar la tecla de ese código: el mismo con el bit alto de su último byte."""
    return t | (0x8000 if t & 0xFF == 0xE0 else 0x80)


class Agente:
    def __init__(self, abrir_rfb, al_medir=None, comparte=lambda: True):
        self.abrir_rfb, self.al_medir, self.comparte = abrir_rfb, al_medir, comparte       # comparte(): ¿se une ahora el portapapeles?
        self.x = self.ce = None
        self.resto, self.saltar, self.tiene, self.vivo = bytearray(), 0, False, False

    # Hacia el programa. Cada mensaje sale en una sola escritura: no se puede mezclar con los de la máquina.
    def _mandar(self, tipo, dato=b""):
        msj = struct.pack("<IIQI", 1, tipo, 0, len(dato)) + dato
        for i in range(0, len(msj), 2048):
            t = msj[i:i + 2048]
            self.ce.write(struct.pack("<HI", AGENTE_DATOS, len(t)) + t)

    async def de_la_maquina(self, ml, ce):
        self.ce = ce
        ce.write(await ml.readexactly(4))               # resultado de la autenticación
        while True:
            cab = await ml.readexactly(6)
            tipo, largo = struct.unpack("<HI", cab)
            if largo > TOPE:
                raise ConnectionError("mensaje SPICE desmedido")
            dato = await ml.readexactly(largo)
            if tipo == INIT and largo >= 32:
                dato = dato[:16] + struct.pack("<II", 1, 10) + dato[24:]      # «hay agente»: somos nosotros
            ce.write(cab + dato)
            await asyncio.wait_for(ce.drain(), 8)

    async def del_cliente(self, cl, me):
        me.write(await cl.readexactly(4 + 128))         # mecanismo y contraseña cifrada: QEMU no la mira
        while True:
            cab = await cl.readexactly(6)
            tipo, largo = struct.unpack("<HI", cab)
            if largo > TOPE:
                raise ConnectionError("mensaje SPICE desmedido")
            if tipo in C_AGENTE and largo > 65536:          # el protocolo los parte en trozos de 2 KB
                raise ConnectionError("mensaje SPICE desmedido")
            dato = await cl.readexactly(largo)
            if tipo not in C_AGENTE:
                me.write(cab + dato)
                await me.drain()
            elif tipo == 106:
                self.vivo = True
                self._mandar(CAPACIDADES, struct.pack("<II", 1, SABE))
                if self.tiene and self.comparte():
                    self._mandar(TENGO, struct.pack("<II", 0, UTF8))
            elif tipo == 107 and self.vivo:
                self.ce.write(struct.pack("<HII", AGENTE_FICHAS, 4, 1))
                self._recibir(dato)
                await self.ce.drain()

    def _recibir(self, dato):
        if self.saltar:
            n = min(self.saltar, len(dato))
            self.saltar -= n
            dato = dato[n:]
        self.resto += dato
        while len(self.resto) >= 20:
            _, tipo, _, largo = struct.unpack_from("<IIQI", self.resto)
            if largo > vnc.MAX_TEXTO + 64:              # demasiado para el portapapeles: se descarta sin guardarlo
                tengo = len(self.resto) - 20
                self.saltar = max(0, largo - tengo)
                del self.resto[:20 + min(largo, tengo)]
                continue
            if len(self.resto) < 20 + largo:
                return
            cuerpo = bytes(self.resto[20:20 + largo])
            del self.resto[:20 + largo]
            with contextlib.suppress(struct.error):
                self._atender(tipo, cuerpo)

    def _atender(self, tipo, d):
        if tipo == CAPACIDADES:
            if struct.unpack_from("<I", d)[0]:
                self._mandar(CAPACIDADES, struct.pack("<II", 0, SABE))
        elif tipo == MONITORES:
            n = min(struct.unpack_from("<I", d)[0], 4)
            pide = [struct.unpack_from("<IIIii", d, 8 + 20 * i) for i in range(n)]
            pide = [(max(320, min(w, 7680)) & ~1, max(200, min(h, 4320)) & ~1, px, py) if w and h else None for h, w, _, px, py in pide]
            if pide and pide[0] and self.x:
                self.x.medir(*pide[0][:2])
            if pide and self.al_medir:
                self.al_medir(pide)
            self._mandar(RESPUESTA, struct.pack("<II", MONITORES, 1))
        elif not self.x or tipo not in (TENGO, DAME, PORTAPAPELES) or d[:1] != b"\0" or not self.comparte():      # solo el portapapeles normal
            return
        elif tipo == TENGO:
            if UTF8 in struct.unpack_from(f"<{(len(d) - 4) // 4}I", d, 4):
                self.x.ofrecer_texto()
        elif tipo == DAME:
            self.x.pedir_texto()
        elif struct.unpack_from("<I", d, 4)[0] == UTF8:
            self.x.dar_texto(d[8:].decode("utf-8", "replace"))

    async def del_escritorio(self):
        """Lo que se copia dentro del escritorio, hacia el programa."""
        try:
            self.x = await self.abrir_rfb()
            async for que, dato in self.x.sucesos():
                if que == "hay":
                    self.tiene = dato
                if not self.comparte():
                    continue
                if que == "hay":
                    if self.vivo:
                        self._mandar(TENGO if dato else SUELTO, struct.pack("<II", 0, UTF8) if dato else bytes(4))
                elif que == "piden" and self.vivo:
                    self._mandar(DAME, struct.pack("<II", 0, UTF8))
                elif que == "texto" and self.vivo:
                    self._mandar(PORTAPAPELES, struct.pack("<II", 0, UTF8) + dato.encode())
                if self.ce:                     # quien no recoge lo suyo no lo acumula aquí
                    await asyncio.wait_for(self.ce.drain(), 8)
        finally:
            if self.x:
                self.x.cerrar()
                self.x = None
