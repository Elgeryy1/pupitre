"""Captura por VNC. Con aceleración 3D la imagen vive en la gráfica y la captura de libvirt falla: se pide un cuadro como un visor más."""
import socket, struct


def fotografiar(fd, espera=5):
    """Consume el descriptor y devuelve (ancho, alto, octetos BGRX)."""
    with socket.socket(fileno=fd) as s:
        s.settimeout(espera)

        def lee(n):
            b = bytearray()
            while len(b) < n:
                t = s.recv(min(1 << 20, n - len(b)))
                if not t:
                    raise OSError("la pantalla se ha cerrado")
                b += t
            return bytes(b)
        lee(12); s.sendall(b"RFB 003.008\n")
        if 1 not in lee(lee(1)[0]):
            raise OSError("la pantalla pide contraseña")
        s.sendall(b"\1")
        if struct.unpack("!I", lee(4))[0]:
            raise OSError("la pantalla no deja entrar")
        s.sendall(b"\1")                        # compartida: no echa a nadie
        an, al = struct.unpack("!HH", lee(4)); lee(16); lee(struct.unpack("!I", lee(4))[0])
        if not 0 < an * al <= 7680 * 4320:
            raise OSError("tamaño de pantalla no válido")
        s.sendall(struct.pack("!B3xBBBBHHHBBB3x", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0) + struct.pack("!BxHi", 2, 1, 0)
                  + struct.pack("!BBHHHH", 3, 0, 0, 0, an, al))
        lienzo, faltan = bytearray(an * al * 4), an * al
        while faltan > 0:
            tipo = lee(1)[0]
            if tipo == 1:                       # colores: no se usan con este formato
                lee(3); lee(6 * struct.unpack("!H", lee(2))[0])
            elif tipo == 3:
                lee(3); lee(struct.unpack("!I", lee(4))[0])
            elif tipo == 0:
                lee(1)
                for _ in range(struct.unpack("!H", lee(2))[0]):
                    x, y, w, h, cod = struct.unpack("!HHHHi", lee(12))
                    if cod or x + w > an or y + h > al:
                        raise OSError("imagen no válida")
                    dato = lee(w * h * 4)
                    for f in range(h):
                        lienzo[((y + f) * an + x) * 4:((y + f) * an + x + w) * 4] = dato[f * w * 4:(f + 1) * w * 4]
                    faltan -= w * h
        return an, al, bytes(lienzo)
