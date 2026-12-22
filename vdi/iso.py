"""Escribe una imagen ISO 9660 con nombres largos (Joliet) y todos los archivos en la raíz. Lo justo para el CD de preparación de Windows.
Referencias: ECMA-119 y Joliet Specification (1995). No depende de ningún programa del sistema."""
import re, struct, time

SECTOR = 2048


def _dos(n): return struct.pack("<H", n) + struct.pack(">H", n)
def _cuatro(n): return struct.pack("<I", n) + struct.pack(">I", n)


def _registro(nombre, sector, largo, cuando, carpeta=False, oculto=False):
    t = time.gmtime(cuando)
    n = 33 + len(nombre) + (len(nombre) + 1) % 2
    return (struct.pack("<BB", n, 0) + _cuatro(sector) + _cuatro(largo) + bytes((t.tm_year - 1900, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0))
            + struct.pack("<BBB", 2 if carpeta else 1 if oculto else 0, 0, 0) + _dos(1) + bytes([len(nombre)]) + nombre).ljust(n, b"\0")


def _carpeta(fichas, sector, largo, cuando):
    """La raíz: ella misma, su «madre» (también ella) y los archivos. Un registro no puede cruzar de sector."""
    res = _registro(b"\0", sector, largo, cuando, True) + _registro(b"\1", sector, largo, cuando, True)
    for nombre, donde, tam, oculto in fichas:
        r = _registro(nombre, donde, tam, cuando, oculto=oculto)
        if len(res) % SECTOR + len(r) > SECTOR:
            res += bytes(-len(res) % SECTOR)
        res += r
    return res + bytes(-len(res) % SECTOR)


def _cortos(nombres):
    """Nombres 8.3 para quien no lea Joliet. Ningún Windows los usa, pero la norma los exige y no se pueden repetir."""
    res = []
    for n in nombres:
        base, _, ext = n.upper().rpartition(".") if "." in n else (n.upper(), "", "")
        base, ext = re.sub(r"[^A-Z0-9_]", "_", base)[:8] or "_", re.sub(r"[^A-Z0-9_]", "_", ext)[:3]
        k, c = 0, f"{base}.{ext};1"
        while c in res:
            k += 1
            c = f"{base[:8 - len(str(k))]}{k}.{ext};1"
        res.append(c)
    return [x.encode() for x in res]


def crear(etiqueta, archivos, cuando=None, ocultos=()):
    """archivos: {nombre: bytes}. Devuelve la imagen entera. Los «ocultos» están, pero el Explorador no los enseña. Con la misma fecha y los mismos archivos sale siempre idéntica."""
    cuando = int(time.time() if cuando is None else cuando)
    nombres = list(archivos)
    assert nombres and all(0 < len(n) <= 64 and not re.search(r'[*/:;?\\\0]', n) for n in nombres), "nombre no válido"
    largos, cortos = [n.encode("utf-16-be") for n in nombres], _cortos(nombres)
    def orden(clave): return sorted(range(len(nombres)), key=lambda i: clave[i])
    def ocupa(clave): return len(_carpeta([(clave[i], 0, 0, False) for i in orden(clave)], 0, 0, cuando))
    # 16 y 17: descriptores; 18: fin; 19 a 22: tablas de rutas; después, las dos raíces y los datos.
    t1, t2 = ocupa(cortos), ocupa(largos)
    r1 = 23
    r2 = r1 + t1 // SECTOR
    libre, donde = r2 + t2 // SECTOR, []
    for n in nombres:
        donde.append(libre)
        libre += -(-len(archivos[n]) // SECTOR)
    def raiz(clave, sector, tam): return _carpeta([(clave[i], donde[i], len(archivos[nombres[i]]), nombres[i] in ocultos) for i in orden(clave)], sector, tam, cuando)
    fecha = time.strftime("%Y%m%d%H%M%S00", time.gmtime(cuando)).encode() + b"\0"

    def descriptor(joliet, sector, tam, tabla):
        def t(x, n): return x.encode("utf-16-be")[:n // 2 * 2].ljust(n, b"\0") if joliet else x.encode("ascii", "replace")[:n].ljust(n)
        d = (bytes([2 if joliet else 1]) + b"CD001\1\0" + t("", 32) + t(etiqueta[:16] if joliet else re.sub(r"[^A-Z0-9_]", "_", etiqueta.upper()), 32) + bytes(8) + _cuatro(libre)
             + (b"%/E".ljust(32, b"\0") if joliet else bytes(32)) + _dos(1) + _dos(1) + _dos(SECTOR) + _cuatro(10) + struct.pack("<II", tabla, 0) + struct.pack(">II", tabla + 1, 0)
             + _registro(b"\0", sector, tam, cuando, True) + t("", 128) + t("Pupitre", 128) + t("", 128) + t("PUPITRE", 128) + t("", 37) * 3 + fecha * 2 + (b"0" * 16 + b"\0") * 2 + b"\1\0")
        return d.ljust(SECTOR, b"\0")

    def ruta(sector, orden_): return struct.pack(orden_ + "BBIHBB", 1, 0, sector, 1, 0, 0).ljust(SECTOR, b"\0")
    trozos = [bytes(16 * SECTOR), descriptor(False, r1, t1, 19), descriptor(True, r2, t2, 21), (b"\xffCD001\1").ljust(SECTOR, b"\0"),
              ruta(r1, "<"), ruta(r1, ">"), ruta(r2, "<"), ruta(r2, ">"), raiz(cortos, r1, t1), raiz(largos, r2, t2)]
    for n in nombres:
        trozos += [archivos[n], bytes(-len(archivos[n]) % SECTOR)]
    return b"".join(trozos)
