"""Archivos entre el portal y los escritorios, por el agente de QEMU. Todo lo que contesta el escritorio es hostil:
su dueño es administrador ahí dentro y puede cambiar el agente. Nada de lo que diga decide una ruta en el servidor."""
import base64, binascii, io, json, os, re, stat, time, unicodedata, zipfile, zlib
from .almacen import Problema

ESCRIBE, LEE = 48 * 1024, 128 * 1024     # con órdenes de más de 64 KB el agente se llega a quedar mudo
MAX_ARCHIVO = 500 * 2**20                # lo que reparte el docente, por archivo y por tarea
MAX_REPARTIR = 1000                      # archivos
MAX_ENTREGA, MAX_RECOGER = 200 * 2**20, 500
RESERVADOS = {"con", "prn", "aux", "nul", *(f"{x}{n}" for x in ("com", "lpt") for n in range(1, 10))}


class Mudo(Problema):
    """El escritorio no contesta: se reintenta. Un Problema normal, no."""
    def __init__(self, texto="El escritorio no responde."):
        super().__init__(texto, 409)


def plural(n):
    return f"{n} escritorio{'' if n == 1 else 's'}"


def mb(n):
    return f"{n / 2**20:.0f} MB" if n >= 2**20 else f"{max(1, round(n / 1024))} KB"


def limpio(ruta, hondo=8):
    """Ruta relativa segura en Linux, Windows y dentro de un zip. None si no queda nada."""
    trozos = []
    for t in str(ruta).replace("\\", "/").split("/"):
        t = "".join("_" if c in '<>:"|?*' or unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else c for c in unicodedata.normalize("NFC", t))
        t = t.strip().rstrip(". ")
        if not t:
            continue                            # «..», «.» y vacíos desaparecen
        if t.split(".")[0].lower() in RESERVADOS:
            t = "_" + t
        while len(t.encode()) > 120:
            raiz, punto, ext = t.rpartition(".")
            t = raiz[:-1] + punto + ext if punto and len(ext) < 12 and len(raiz) > 1 else t[:-1]
        trozos.append(t)
    return "/".join(trozos[-hondo:]) or None


def sin_repetir(ruta, usados):
    """Windows no distingue mayúsculas: «A.txt» y «a.txt» no pueden convivir en el mismo zip."""
    base, n = ruta, 1
    while ruta.lower() in usados:
        n += 1
        carpeta, barra, nombre = base.rpartition("/")
        raiz, punto, ext = nombre.rpartition(".")
        ruta = carpeta + barra + (f"{raiz} ({n}).{ext}" if raiz else f"{nombre} ({n})")
    usados.add(ruta.lower())
    return ruta


def descomprimir(origen, destino, usados, hueco, cuantos):
    """Abre el zip de un docente en archivos sueltos y numerados. Devuelve [(ruta, archivo, tamaño)]."""
    res, fijos = [], []
    try:
        with zipfile.ZipFile(origen) as z:
            fijos = [i for i in z.infolist() if not i.is_dir() and stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG)
                     and not i.filename.startswith("__MACOSX/")]
            if len(fijos) > cuantos:
                raise Problema(f"El zip tiene {len(fijos)} archivos y el máximo es {MAX_REPARTIR}.", 413)
            for i in fijos:
                if i.flag_bits & 1:
                    raise Problema("El zip tiene contraseña. Súbelo sin ella.")
                ruta = limpio(i.filename)
                if not ruta:
                    continue
                n, sitio = 0, destino / os.urandom(8).hex()
                with z.open(i) as e, open(sitio, "xb") as s:
                    res.append((sin_repetir(ruta, usados), sitio, 0))
                    while dato := e.read(1 << 20):      # el tamaño que declara el zip puede mentir
                        n += len(dato)
                        hueco -= len(dato)
                        if hueco < 0:
                            raise Problema(f"Descomprimido pasa de {mb(MAX_ARCHIVO)}.", 413)
                        s.write(dato)
                res[-1] = (res[-1][0], sitio, n)
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError, ValueError) as err:
        for _, sitio, _ in res:
            sitio.unlink(missing_ok=True)
        raise Problema("No se ha podido abrir el zip. Comprueba que no está dañado.") from err
    except Problema:
        for _, sitio, _ in res:
            sitio.unlink(missing_ok=True)
        raise
    return res


def empaquetar(salida, entradas):
    """Zip sobre la marcha: entradas = [(ruta ya limpia, archivo o bytes, fecha)]."""
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for ruta, sitio, cuando in entradas:
            i = zipfile.ZipInfo(ruta, time.localtime(max(cuando, 315619200))[:6])
            i.external_attr, i.compress_type = 0o644 << 16, zipfile.ZIP_DEFLATED
            with (io.BytesIO(sitio) if isinstance(sitio, bytes) else open(sitio, "rb")) as e, z.open(i, "w", force_zip64=True) as s:
                while dato := e.read(1 << 20):
                    s.write(dato)


# En el escritorio. La cuenta es la primera persona del sistema; su escritorio, el que diga xdg-user-dir.
CASA = """u=$(getent passwd 1000) || exit 4; n=${u%%:*}; h=$(echo "$u" | cut -d: -f6); g=$(echo "$u" | cut -d: -f4)
d=$(runuser -u "$n" -- env HOME="$h" xdg-user-dir DESKTOP 2>/dev/null); [ -d "$d" ] || d=$h
"""
PREPARA = CASA + """t=$(mktemp -d "$h/.pupitre-XXXXXXXX") || exit 5
[ $(($(df -Pk "$t" | awk 'NR==2{print $4}') / 1024)) -gt "$1" ] || { rmdir "$t"; exit 6; }
printf '%s' "$t" """
CARPETAS = """cd "$1" && shift && for x; do mkdir -p -- "$x" || exit 5; done"""
# Enlaces duros: aparece todo de golpe, no ocupa el doble y nunca pisa lo que ya haya hecho el alumnado.
COLOCA = CASA + """d="$d/$2"; runuser -u "$n" -- mkdir -p -- "$d" || exit 5
[ -z "$3" ] || runuser -u "$n" -- mkdir -p -- "$d/$3"
chmod -R u=rwX,go=rX "$1"; chown -hR "$n:$g" "$1" && cp -aln -- "$1/." "$d/" 2>/dev/null; rm -rf -- "$1"; chown -h "$n:$g" "$d"; exit 0"""
QUITA = 'rm -rf -- "$1"'
LISTA = CASA + """cd "$d/$1/$2" 2>/dev/null || exit 3; pwd | tr -d '\\n'; printf '\\0'
find . -mindepth 1 -type f -printf '%s %P\\0' 2>/dev/null | head -c 400000"""


class Invitado:
    def __init__(self, motor, uuid, sigue=lambda: True):
        self.d, self.sigue, self.fin = motor.dominio(uuid), sigue, float("inf")
        if self.d is None:
            raise Mudo("El escritorio está parado.")

    def ga(self, orden, espera=15, **a):
        import libvirt, libvirt_qemu
        if not self.sigue():
            raise Mudo("El portal se está cerrando.")
        if time.monotonic() > self.fin:
            raise Problema("El escritorio responde demasiado despacio.")
        try:
            return json.loads(libvirt_qemu.qemuAgentCommand(self.d, json.dumps({"execute": orden, "arguments": a}), espera, 0))["return"]
        except libvirt.libvirtError as err:
            if "No space left" in str(err):
                raise Problema("No cabe en el disco del escritorio.") from err
            raise Mudo() from err
        except (ValueError, KeyError, TypeError) as err:
            raise Mudo() from err

    def guion(self, texto, *args, espera=60):
        return self.ejecutar({"path": "/bin/sh", "arg": ["-c", texto, "sh", *args], "capture-output": True}, espera)

    def ejecutar(self, orden, espera):
        try:
            pid = self.ga("guest-exec", **orden)["pid"]
            fin, pausa = time.monotonic() + espera, 0.02
            while time.monotonic() < fin:
                r = self.ga("guest-exec-status", pid=pid)
                if r.get("exited"):
                    return int(r.get("exitcode", -1)), base64.b64decode(r.get("out-data", ""))[:500000]
                time.sleep(pausa)
                pausa = min(0.3, pausa * 1.5)
        except (KeyError, TypeError, ValueError, binascii.Error, AttributeError) as err:
            raise Mudo() from err
        raise Mudo()

    def plazo(self, octetos):
        """Se copian pocas a la vez: una máquina que contesta con cuentagotas no puede quedarse el turno de las demás."""
        self.fin = time.monotonic() + 120 + octetos / 2**19

    def repartir(self, carpeta, archivos, dentro=""):
        """archivos = [(ruta relativa ya limpia, archivo del servidor, tamaño)]. dentro: subcarpeta vacía para la entrega."""
        self.plazo(sum(a[2] for a in archivos))
        cod, sale = self.guion(PREPARA, str(sum(a[2] for a in archivos) // 2**20 + 20))
        if cod == 6:
            raise Problema("No cabe en el disco del escritorio.")
        paso = sale.decode(errors="replace")
        if cod or not re.fullmatch(r"/[^\0\n]{1,300}", paso):
            raise Problema("Este sistema no admite el reparto de archivos.")
        try:
            carpetas = sorted({a[0].rpartition("/")[0] for a in archivos} - {""})
            for i in range(0, len(carpetas), 100):
                if self.guion(CARPETAS, paso, *carpetas[i:i + 100])[0]:
                    raise Problema("No se han podido crear las carpetas en el escritorio.")
            for ruta, sitio, _ in archivos:
                self.escribir(f"{paso}/{ruta}", sitio)
        except Exception:
            try:
                self.guion(QUITA, paso)
            except Problema:
                pass
            raise
        if self.guion(COLOCA, paso, carpeta, dentro)[0]:
            raise Problema("No se ha podido crear la carpeta en el escritorio.")

    def escribir(self, ruta, sitio):
        h = self.ga("guest-file-open", path=ruta, mode="wb")
        try:
            with open(sitio, "rb") as f:
                while dato := f.read(ESCRIBE):
                    r = self.ga("guest-file-write", handle=h, **{"buf-b64": base64.b64encode(dato).decode()})
                    if not isinstance(r, dict) or r.get("count") != len(dato):
                        raise Problema("No cabe en el disco del escritorio.")
        finally:
            self.ga("guest-file-close", handle=h)

    def recoger(self, carpeta, dentro, destino):
        """Copia a «destino» los archivos normales, numerados. Devuelve ([(ruta limpia, archivo, tamaño)], cuántos se saltan)."""
        self.plazo(0)
        cod, sale = self.guion(LISTA, carpeta, dentro)
        if cod == 3:
            raise Problema(f"No está la carpeta «{dentro}».")
        aqui, _, resto = sale.partition(b"\0")
        if cod or not aqui.startswith(b"/"):
            raise Problema("Este sistema no admite la recogida de archivos.")
        lista, fuera = [], 0
        for x in resto.split(b"\0")[:-1]:
            tam, _, ruta = x.partition(b" ")
            try:
                lista.append((int(tam[:20]), ruta.decode()))
            except ValueError:
                fuera += 1                      # nombre que no es UTF-8: no se le puede pedir al agente
        if len(lista) > MAX_RECOGER:
            raise Problema(f"Hay más de {MAX_RECOGER} archivos. Pide que los entregue en un zip.")
        if sum(t for t, _ in lista) > MAX_ENTREGA:
            raise Problema(f"Pesa más de {mb(MAX_ENTREGA)}.")
        self.plazo(sum(t for t, _ in lista))
        try:
            aqui = aqui.decode()
        except ValueError:
            raise Problema(f"No está la carpeta «{dentro}».")
        res, usados, hueco = [], set(), MAX_ENTREGA
        for _, ruta in lista:
            limpia = limpio(ruta)
            if not limpia:
                fuera += 1
                continue
            sitio = destino / str(len(res))
            n = self.leer(f"{aqui}/{ruta}", sitio, hueco)
            hueco -= n
            res.append((sin_repetir(limpia, usados), sitio, n))
        return res, fuera

    def leer(self, ruta, sitio, hueco):
        h, n = self.ga("guest-file-open", path=ruta, mode="rb"), 0
        try:
            with open(sitio, "xb") as f:
                while True:
                    r = self.ga("guest-file-read", handle=h, count=LEE)
                    try:
                        dato = base64.b64decode(r.get("buf-b64") or "", validate=True)
                        fin = r.get("eof") is True
                    except (AttributeError, TypeError, ValueError) as err:
                        raise Mudo() from err
                    n += len(dato)
                    if n > hueco or len(dato) > LEE:        # puede crecer mientras se lee
                        raise Problema(f"Pesa más de {mb(MAX_ENTREGA)}.")
                    f.write(dato)
                    if fin or not dato:
                        return n
        finally:
            self.ga("guest-file-close", handle=h)
