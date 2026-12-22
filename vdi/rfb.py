"""Protocolo RFB visto desde el servidor: decide mensaje a mensaje qué llega a la máquina.
Los tamaños son los que lee QEMU (ui/vnc.c). Si no coincidieran, se podría esconder una tecla dentro de otro mensaje:
por eso lo que QEMU no entiende corta la conexión, y no se le deja activar extensiones que cambian un tamaño."""
import struct

FIJOS = {0: 20, 3: 10, 4: 8, 5: 6, 250: 4}
BOTONES_EXTRA, PORTAPAPELES = -316, struct.unpack(">i", b"\xc0\xa1\xe5\xce")[0]
TOPE_TEXTO = 1 << 20


class Raro(ValueError):
    """El navegador ha enviado algo que no es RFB válido."""


class Filtro:
    def __init__(self, propia=True):
        self.propia, self.manda, self.texto = propia, propia, True       # texto: el portapapeles se comparte con el equipo de fuera
        self.b, self.fase = bytearray(), 0
        self.teclas, self.botones, self.x, self.y = {}, 0, 0, 0
        self.codificaciones = []

    def _largo(self):
        """Bytes del próximo mensaje, o 0 si aún no se sabe."""
        b = self.b
        if self.fase < 3:
            return (12, 1, 1)[self.fase]
        if not b:
            return 0
        t = b[0]
        if t in FIJOS:
            return FIJOS[t]
        if t == 2:
            return 4 + 4 * struct.unpack_from(">H", b, 2)[0] if len(b) >= 4 else 0
        if t == 6:
            if len(b) < 8:
                return 0
            n = abs(struct.unpack_from(">i", b, 4)[0])
            if n > TOPE_TEXTO:
                raise Raro("texto demasiado largo")
            return 8 + n
        if t == 251:
            return 8 + 16 * b[6] if len(b) >= 8 else 0
        if t == 255:
            if len(b) < 2:
                return 0
            if b[1] == 0:
                return 12
            if b[1] == 1:
                return 0 if len(b) < 4 else 10 if struct.unpack_from(">H", b, 2)[0] == 2 else 4
        raise Raro(f"mensaje {t}")

    def pasar(self, dato):
        self.b += dato
        sale = bytearray()
        while (n := self._largo()) and len(self.b) >= n:
            m = bytes(self.b[:n])
            del self.b[:n]
            sale += self._mensaje(m)
        return bytes(sale)

    def _mensaje(self, m):
        if self.fase == 0:
            if m not in (b"RFB 003.007\n", b"RFB 003.008\n"):
                raise Raro("versión")       # las anteriores no eligen seguridad y descuadrarían la lectura
            self.fase = 1
            return m
        if self.fase == 1:
            if m != b"\x01":
                raise Raro("seguridad")
            self.fase = 2
            return m
        if self.fase == 2:
            self.fase = 3
            return b"\x01"
        t = m[0]
        if t in (0, 3):
            return m
        if t == 2:
            self.codificaciones = list(struct.unpack(f">{(len(m) - 4) // 4}i", m[4:]))
            return self._codificar()
        if t == 251:                    # el tamaño lo pone la ventana de su dueño: a quien entra se le escala
            return m if self.propia else b""
        if t == 255 and m[1] == 1:
            return m if self.propia or self.manda else b""
        if not self.manda or t == 6 and not self.texto:
            return b""
        if t == 4:
            self._tecla(m, m[1], m[:1] + b"\0" + m[2:], m[4:])
        elif t == 255:
            self._tecla(m, m[2] | m[3], m[:2] + b"\0\0" + m[4:], m[8:])
        elif t == 5:
            self.botones, self.x, self.y = struct.unpack(">xBHH", m)
        return m

    def _tecla(self, m, baja, suelta, cual):
        if baja:
            if len(self.teclas) < 64:
                self.teclas[m[0], cual] = suelta
        else:
            self.teclas.pop((m[0], cual), None)

    def _codificar(self):
        """Quien solo mira no recibe el portapapeles de la máquina. Tampoco nadie mientras no se comparta."""
        fuera = {BOTONES_EXTRA} | (set() if self.texto and (self.propia or self.manda) else {PORTAPAPELES})
        l = [c for c in self.codificaciones if c not in fuera]
        return struct.pack(f">BxH{len(l)}i", 2, len(l), *l)

    def compartir(self, si):
        """Une o separa los portapapeles, también con la pantalla ya abierta. Devuelve lo que hay que enviar a la máquina."""
        if si == self.texto:
            return b""
        self.texto = si
        return self._codificar() if self.fase == 3 and self.codificaciones else b""

    def mandar(self, si):
        """Da o quita el mando. Devuelve lo que hay que enviar a la máquina: al quitarlo, se sueltan teclas y botones."""
        if si == self.manda:
            return b""
        self.manda, sale = si, b""
        if not si:
            sale = b"".join(self.teclas.values())
            self.teclas.clear()
            if self.botones:
                self.botones = 0
                sale += struct.pack(">BBHH", 5, 0, self.x, self.y)
        if not self.propia and self.codificaciones:
            sale += self._codificar()
        return sale if self.fase == 3 else b""
