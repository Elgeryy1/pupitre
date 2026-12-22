"""Cambia el logotipo de arranque de un OVMF_CODE ya compilado, sin tocar nada más del firmware.

El de Ubuntu guarda todo el código UEFI en un bloque LZMA. Dentro va LogoDxe, un controlador cuyo único cometido es entregar la
imagen (recurso HII del ejecutable). Se sustituye solo ese archivo; los demás quedan byte a byte como los compiló Ubuntu.
Si la estructura no es la esperada (otra versión, otro empaquetado) se lanza NoVale y hay que seguir con el firmware original.
Referencias: UEFI PI vol. 3 (FV, FFS y secciones), UEFI 2.10 §33.3.7 (imágenes HII), MdeModulePkg/Logo de edk2."""
import lzma, struct, sys, uuid

LOGO = uuid.UUID("f74d20ee-37e7-48fc-97f7-9b1047749c69").bytes_le       # MdeModulePkg/Logo/LogoDxe.inf
LZMA = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le       # gLzmaCustomDecompressGuid
RELLENO, VOLUMEN, CONTROLADOR = 0xF0, 0x0B, 0x07                         # tipos de archivo FFS


class NoVale(Exception):
    pass


def _exige(cond, que):
    if not cond:
        raise NoVale(que)


def _u24(b, o=0):
    return int.from_bytes(b[o:o + 3], "little")


def _volumen(d, o):
    """Límites de un volumen de firmware: (primer archivo, final)."""
    _exige(d[o + 40:o + 44] == b"_FVH" and len(d) >= o + 56, "no hay volumen de firmware donde debía")
    tam, = struct.unpack_from("<Q", d, o + 32); cab, _suma, ext = struct.unpack_from("<HHH", d, o + 48)
    _exige(sum(struct.unpack_from(f"<{cab // 2}H", d, o)) & 0xFFFF == 0 and o + tam <= len(d), "volumen dañado")
    p = o + cab
    if ext:
        p = o + (ext + struct.unpack_from("<I", d, o + ext + 16)[0] + 7 & ~7)
    return p, o + tam


def _archivos(d, o):
    """Archivos de un volumen: [(posición, tamaño, tipo, guid)] y dónde empieza el hueco libre del final."""
    p, fin = _volumen(d, o); base, res = o, []
    while p + 24 <= fin and d[p:p + 24] != b"\xff" * 24:
        tam = _u24(d, p + 20)
        _exige(not d[p + 19] & 1 and 24 <= tam <= fin - p, "archivo de firmware con un tamaño raro")
        res.append((p, tam, d[p + 18], bytes(d[p:p + 16])))
        p = base + (p + tam - base + 7 & ~7)
    _exige(d.count(b"\xff", p, fin) == fin - p, "el hueco del final no está vacío")
    return res, p, fin


def _secciones(d, o, fin):
    res = []
    while o + 4 <= fin:
        tam, cab = _u24(d, o), 4
        if tam == 0xFFFFFF:
            tam, cab = struct.unpack_from("<I", d, o + 4)[0], 8
        _exige(cab <= tam <= fin - o, "sección con un tamaño raro")
        res.append((o, tam, d[o + 3], cab)); o = o + tam + 3 & ~3
    return res


def _cabecera(cab, tam):
    """Cabecera FFS para un archivo de otro tamaño. Sin FFS_ATTRIB_CHECKSUM el contenido lleva la suma fija 0xAA."""
    c = bytearray(cab); _exige(not c[19] & 0x40 and c[17] == 0xAA, "archivo con suma de contenido")
    _exige(tam < 0xFFFFFF, "archivo demasiado grande")
    c[20:23] = tam.to_bytes(3, "little"); c[16] = 0
    c[16] = -(sum(c[:23]) - c[17]) & 0xFF           # la suma no cuenta ni el estado (23) ni la del contenido (17)
    return bytes(c)


def _imagen_bmp(bmp):
    """Píxeles BGR de arriba abajo. Solo BMP de 24 bits sin comprimir: ni paletas ni lectores de imágenes que mantener."""
    _exige(bmp[:2] == b"BM" and len(bmp) > 54, "el logotipo no es un BMP")
    datos, = struct.unpack_from("<I", bmp, 10); ancho, alto, _p, bits, comp = struct.unpack_from("<iiHHI", bmp, 18)
    _exige(bits == 24 and not comp and 0 < ancho <= 640 and 0 < abs(alto) <= 480, "el logotipo debe ser un BMP de 24 bits de 640×480 como mucho")
    paso = ancho * 3 + 3 & ~3
    _exige(len(bmp) >= datos + paso * abs(alto), "el BMP está incompleto")
    filas = [bmp[datos + i * paso:datos + i * paso + ancho * 3] for i in range(abs(alto))]
    return ancho, abs(alto), b"".join(filas if alto < 0 else reversed(filas))


def _paquetes(pe):
    """El .rsrc de LogoDxe es un único recurso «HII»: (sección, posición de la lista de paquetes, su largo)."""
    c = struct.unpack_from("<I", pe, 0x3C)[0]
    _exige(pe[:2] == b"MZ" and pe[c:c + 4] == b"PE\0\0" and struct.unpack_from("<H", pe, c + 24)[0] == 0x20B, "LogoDxe no es un PE32+")
    n, = struct.unpack_from("<H", pe, c + 6); t = c + 24 + struct.unpack_from("<H", pe, c + 20)[0]
    s = {pe[t + 40 * i:t + 40 * i + 8].rstrip(b"\0"): t + 40 * i for i in range(n)}
    _exige(list(s)[-2:] == [b".rsrc", b".reloc"], "LogoDxe tiene otras secciones")
    r, rva = struct.unpack_from("<I", pe, s[b".rsrc"] + 20)[0], struct.unpack_from("<I", pe, s[b".rsrc"] + 12)[0]
    # Directorio (16) → entrada (8) por cada uno de los tres niveles, y una hoja con la dirección y el largo.
    o = 0
    for _ in range(3):
        _exige(sum(struct.unpack_from("<HH", pe, r + o + 12)) == 1, "LogoDxe lleva más de un recurso")
        o = struct.unpack_from("<I", pe, r + o + 20)[0] & 0x7FFFFFFF
    dato, largo = struct.unpack_from("<II", pe, r + o)
    return c, s, r, r + o, r + dato - rva, largo


def _ejecutable(pe, ancho, alto, puntos):
    """LogoDxe con otra imagen: crece .rsrc y se corre .reloc, que solo habla de .text y .data."""
    c, s, r, hoja, lista, largo = _paquetes(pe)
    _exige(struct.unpack_from("<I", pe, lista + 16)[0] == largo and pe[lista + 23] == 0x06, "LogoDxe no lleva un paquete de imágenes")
    bloque = struct.pack("<BHH", 0x16, ancho, alto) + puntos + b"\0"                    # IIBT_IMAGE_24BIT … IIBT_END
    paquete = struct.pack("<I", 12 + len(bloque) | 0x06 << 24) + struct.pack("<II", 12, 0) + bloque
    nuevo = pe[lista:lista + 16] + struct.pack("<I", 20 + len(paquete) + 4) + paquete + struct.pack("<I", 4 | 0xDF << 24)   # y el paquete final
    al, = struct.unpack_from("<I", pe, c + 24 + 32)
    al = max(al, struct.unpack_from("<I", pe, c + 24 + 36)[0])
    rsrc = bytearray(pe[r:lista] + nuevo); rsrc += bytes(-len(rsrc) % al)
    struct.pack_into("<I", rsrc, hoja - r + 4, len(nuevo))
    tr, tl = s[b".rsrc"], s[b".reloc"]
    antes, dl, rl = struct.unpack_from("<I", pe, tr + 16)[0], *struct.unpack_from("<II", pe, tl + 16)
    _exige(rl == r + antes and rl + dl == len(pe), "LogoDxe no acaba en .reloc")
    mas = len(rsrc) - antes
    sal = bytearray(pe[:r] + rsrc + pe[rl:rl + dl])
    suma = lambda o: struct.pack_into("<I", sal, o, struct.unpack_from("<I", sal, o)[0] + mas)
    for o in (tr + 8, tr + 16, tl + 12, tl + 20, c + 24 + 8, c + 24 + 56, c + 24 + 112 + 8 * 2 + 4, c + 24 + 112 + 8 * 5):
        suma(o)     # tamaños de .rsrc; posiciones de .reloc; SizeOfInitializedData, SizeOfImage y los directorios 2 y 5
    return bytes(sal)


def _abrir(fd):
    """El archivo comprimido del primer volumen y su contenido."""
    arch, libre, fin = _archivos(fd, 0)
    _exige(len(arch) == 1 and arch[0][2] == VOLUMEN, "el firmware no empieza por un único volumen comprimido")
    p, tam, *_ = arch[0]; sec = _secciones(fd, p + 24, p + tam)
    _exige(len(sec) == 1 and sec[0][2] == 0x02, "falta la sección comprimida")
    o, st, _t, cab = sec[0]; dato, = struct.unpack_from("<H", fd, o + cab + 16)
    _exige(cab == 4 and fd[o + 4:o + 20] == LZMA, "el firmware no está comprimido con LZMA")
    d = lzma.LZMADecompressor(lzma.FORMAT_ALONE)
    x = d.decompress(fd[o + dato:o + st]); _exige(d.eof, "el bloque LZMA está incompleto")
    return x, p, o, dato, fd[o + dato:o + dato + 13], fin


def _buscar(x):
    """LogoDxe dentro de lo descomprimido: (volumen, archivo, tamaño, hueco libre, final)."""
    for o, tam, tipo, cab in _secciones(x, 0, len(x)):
        if tipo == 0x17:
            arch, libre, fin = _archivos(x, o + cab)
            for p, t, clase, guid in arch:
                if guid == LOGO and clase == CONTROLADOR:
                    return o + cab, p, t, libre, fin
    raise NoVale("el firmware no lleva LogoDxe")


def leer_logo(fd):
    """(ancho, alto, píxeles BGR) del logotipo que lleva puesto, o (ancho, alto, None) si no es de 24 bits."""
    x = _abrir(fd)[0]; _v, p, t, *_ = _buscar(x)
    o, st, _t, cab = next(s for s in _secciones(x, p + 24, p + t) if s[2] == 0x10)
    pe = x[o + cab:o + st]; _c, _s, _r, _h, lista, _l = _paquetes(pe)
    b = lista + 20 + struct.unpack_from("<I", pe, lista + 24)[0]; ocho = pe[b] in (0x14, 0x15)
    ancho, alto = struct.unpack_from("<HH", pe, b + 1 + ocho)
    return ancho, alto, None if pe[b] != 0x16 else bytes(pe[b + 5:b + 5 + ancho * alto * 3])


def con_logo(fd, bmp):
    """El mismo firmware con el logotipo del BMP. Comprueba el resultado antes de darlo por bueno."""
    ancho, alto, puntos = _imagen_bmp(bmp)
    x, pc, oc, dato, props, finc = _abrir(fd)
    v, p, t, libre, fin = _buscar(x)
    cuerpo = bytearray()
    for o, st, tipo, cab in _secciones(x, p + 24, p + t):
        cuerpo += bytes(-len(cuerpo) % 4)
        if tipo == 0x10:
            pe = _ejecutable(x[o + cab:o + st], ancho, alto, puntos)
            cuerpo += (4 + len(pe)).to_bytes(3, "little") + b"\x10" + pe
        else:
            cuerpo += x[o:o + st]
    archivo = _cabecera(x[p:p + 24], 24 + len(cuerpo)) + cuerpo
    _exige(len(archivo) + 8 <= fin - libre, "el logotipo no cabe en el firmware")
    # El antiguo pasa a ser relleno y el nuevo va al hueco del final: ningún otro archivo se mueve de sitio.
    y = bytearray(x)
    vacio = bytearray(b"\xff" * 16 + x[p + 16:p + 24]); vacio[18] = RELLENO
    y[p:p + t] = _cabecera(vacio, t) + b"\xff" * (t - 24)
    y[libre:libre + len(archivo)] = archivo
    # Mismas propiedades LZMA. La cabecera lleva el tamaño real, que es lo que lee el descompresor de edk2.
    lc = props[0]; f = {"id": lzma.FILTER_LZMA1, "dict_size": struct.unpack_from("<I", props, 1)[0], "lc": lc % 9, "lp": lc // 9 % 5, "pb": lc // 45,
                        "preset": 9 | lzma.PRESET_EXTREME}
    z = lzma.compress(bytes(y), lzma.FORMAT_ALONE, filters=[f])
    _exige(z[:5] == props[:5], "propiedades LZMA distintas")
    z = z[:5] + struct.pack("<Q", len(y)) + z[13:]
    sec = (dato + len(z)).to_bytes(3, "little") + b"\x02" + fd[oc + 4:oc + dato] + z
    ent = _cabecera(fd[pc:pc + 24], 24 + len(sec)) + sec
    _exige(pc + len(ent) <= finc, "el firmware no cabe comprimido")
    res = fd[:pc] + ent + b"\xff" * (finc - pc - len(ent)) + fd[finc:]
    comprobar(fd, res, bmp)
    return res


def comprobar(fd, res, bmp):
    """«res» es «fd» con ese logotipo y nada más: fuera de él, los mismos archivos en el mismo sitio."""
    x, pc, *_, finc = _abrir(fd); w = _abrir(res)[0]; _v, p, t, libre, _f = _buscar(x)
    _exige(len(res) == len(fd) and res[:pc] == fd[:pc] and res[finc:] == fd[finc:] and len(w) == len(x) and w[:p] == x[:p] and w[p + t:libre] == x[p + t:libre]
           and w[p + 18] == RELLENO and leer_logo(res) == _imagen_bmp(bmp), "no es el firmware esperado")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Uso: firmware.py OVMF_CODE.fd logo.bmp salida.fd")
    with open(sys.argv[1], "rb") as a, open(sys.argv[2], "rb") as b:
        res = con_logo(a.read(), b.read())
    with open(sys.argv[3], "wb") as s:
        s.write(res)
