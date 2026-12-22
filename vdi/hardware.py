"""Hardware de cada escritorio: perfiles de sistema, retoque del XML y lo que hace falta en el almacén (discos, NVRAM, TPM, medios)."""
import hashlib, libvirt, logging, os, sqlite3, sys, threading
from xml.etree import ElementTree as ET
from . import firmware
from .almacen import Problema
from .motor import permisos_plantilla

log = logging.getLogger("vdi")
SIN = "sin-plantilla"       # fila fija de «plantillas» para lo creado desde un medio: así nadie tiene que tratar un hueco
OVMF = "/usr/share/OVMF/"
FIRMWARE = {"bios": None, "uefi": ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"), "segura": ("OVMF_CODE_4M.ms.fd", "OVMF_VARS_4M.ms.fd")}
LOGO = os.path.join(os.path.dirname(__file__), "arranque.bmp")          # lo dibuja plantilla/logo_arranque.py
# Con «base-» lo quita desinstalar.sh y no sale como disco suelto. El nombre lleva la huella del OVMF de Ubuntu y del logotipo.
CON_LOGO = "base-uefi-"
BUSES, TARJETAS, VIDEOS, ARRANQUES = ("virtio", "sata"), ("virtio", "e1000e"), ("virtio", "vga", "qxl"), ("disco", "cd")
MAX_MEDIOS = 4
# Windows no trae controladores virtio: disco SATA, tarjeta Intel y vídeo estándar funcionan desde el instalador.
_WIN = dict(tpm=0, disco_bus="sata", tarjeta_red="e1000e", video="vga")
SISTEMAS = {
    "linux": dict(nombre="Linux", firmware="bios", tpm=0, disco_bus="virtio", tarjeta_red="virtio", video="virtio", ram=2048, cpu=2, disco=20),
    "win10": dict(_WIN, nombre="Windows 10", firmware="uefi", ram=4096, cpu=2, disco=64),
    "win11": dict(_WIN, nombre="Windows 11", firmware="segura", tpm=1, ram=4096, cpu=2, disco=64),
    "winserver": dict(_WIN, nombre="Windows Server", firmware="uefi", ram=4096, cpu=2, disco=64),
}
DE_SERIE = dict(so="", firmware="bios", tpm=0, disco_bus="virtio", tarjeta_red="virtio", video="virtio", arranque="disco")
HEREDA = ("so", "firmware", "tpm", "disco_bus", "tarjeta_red", "video")     # lo que pasa de un escritorio a su plantilla y de ella a sus copias


def elegir(datos, clave, validos, texto):
    if datos[clave] not in validos or type(datos[clave]) is not type(next(iter(validos))):
        raise Problema(f"Revisa {texto}.")
    return datos[clave]


def revisar(datos, base):
    """Mezcla lo pedido con lo que hay y devuelve solo valores válidos."""
    res = dict(base)
    for clave, validos, texto in (("disco_bus", BUSES, "la conexión del disco"), ("tarjeta_red", TARJETAS, "la tarjeta de red"),
                                  ("video", VIDEOS, "la tarjeta gráfica"), ("arranque", ARRANQUES, "el orden de arranque")):
        if clave in datos:
            res[clave] = elegir(datos, clave, validos, texto)
    return res


def entero(valor, menor, mayor, texto):
    if type(valor) is not int or not menor <= valor <= mayor:
        raise Problema(f"Revisa {texto}: entre {menor} y {mayor}.")
    return valor


def _sub(padre, etiqueta, texto=None, **atributos):
    x = ET.SubElement(padre, etiqueta, {k: str(v) for k, v in atributos.items()})
    x.text = texto
    return x


def vestir(e, raiz, disco2=None, medios=(), nvram=None, codigo=None):
    """Adapta el XML de serie (Linux con virtio) al equipo elegido. «medios»: (tipo, ruta) en orden de conexión."""
    disp, osx, rasgos = raiz.find("devices"), raiz.find("os"), raiz.find("features")
    disco, windows = disp.find("disk[@device='disk']"), e["so"].startswith("win")
    sata, letra = e["disco_bus"] == "sata", iter("abcdef")
    donde = {"dev": "sd" + next(letra), "bus": "sata"} if sata else {"dev": "vda", "bus": "virtio"}
    disco.find("target").attrib.update(donde)
    puesto = list(disp).index(disco) + 1
    if disco2:
        d = ET.Element("disk", type="file", device="disk")
        _sub(d, "driver", name="qemu", type="qcow2", cache="none", discard="unmap")
        _sub(d, "source", file=disco2); _sub(d, "backingStore")
        _sub(d, "target", **({"dev": "sd" + next(letra), "bus": "sata"} if sata else {"dev": "vdb", "bus": "virtio"}))
        disp.insert(puesto, d); puesto += 1
    flexible, primero, siguiente = iter("ab"), e["arranque"] == "cd", 1 if e["arranque"] == "cd" else 2
    for tipo, ruta in medios:
        cd = tipo == "iso"
        d = ET.Element("disk", type="file", device="cdrom" if cd else "floppy")
        # El formato va siempre escrito: si se adivinara, un archivo subido podría hacerse pasar por qcow2 y leer otros.
        _sub(d, "driver", name="qemu", type="raw"); _sub(d, "source", file=ruta)
        _sub(d, "target", **({"dev": "sd" + next(letra), "bus": "sata"} if cd else {"dev": "fd" + next(flexible), "bus": "fdc"}))
        _sub(d, "readonly")
        _sub(d, "boot", order=siguiente); siguiente += 1
        disp.insert(puesto, d); puesto += 1
    if medios:
        # Con el disco primero, uno vacío no arranca y se pasa al CD: al terminar de instalar no hay que cambiar nada.
        for b in osx.findall("boot"):
            osx.remove(b)
        _sub(disco, "boot", order=siguiente if primero else 1)
    for m in disp.findall("interface/model"):
        m.set("type", e["tarjeta_red"])
    if e["video"] != "virtio":
        m = disp.find("video/model"); m.attrib.clear()
        m.attrib.update(type=e["video"], heads="1", primary="yes", **({"vram": "65536"} if e["video"] == "vga" else {"ram": "65536", "vram": "65536", "vgamem": "32768"}))
    if FIRMWARE[e["firmware"]]:
        original, variables = FIRMWARE[e["firmware"]]
        segura = e["firmware"] == "segura"
        _sub(osx, "loader", codigo or OVMF + original, readonly="yes", secure="yes" if segura else "no", type="pflash")
        _sub(osx, "nvram", nvram, template=OVMF + variables)
        if segura:
            _sub(rasgos, "smm", state="on")
    if e["tpm"]:
        # Los dominios son transitorios: sin «persistent_state» libvirt borraría el TPM en cada apagado.
        _sub(_sub(disp, "tpm", model="tpm-crb"), "backend", type="emulator", version="2.0", persistent_state="yes")
    if windows:
        hv = _sub(rasgos, "hyperv", mode="custom")
        for n in ("relaxed", "vapic", "vpindex", "runtime", "synic", "stimer", "frequencies", "tlbflush", "ipi"):
            _sub(hv, n, state="on")
        _sub(hv, "spinlocks", state="on", retries="8191")
        # Sin suspensión ni hibernación: el «inicio rápido» recupera al encender el núcleo de antes, y si entretanto ha cambiado
        # algo (un CD, el disco) ni lo ve ni sabe reiniciar. QEMU no le avisa de esos cambios. Así, apagar es siempre apagar.
        pm = _sub(raiz, "pm"); _sub(pm, "suspend-to-mem", enabled="no"); _sub(pm, "suspend-to-disk", enabled="no")
        # Windows de escritorio solo usa uno o dos zócalos: todos los procesadores van en uno.
        _sub(raiz.find("cpu"), "topology", sockets="1", dies="1", cores=e["cpu"], threads="1")
        r = raiz.find("clock"); r.set("offset", "localtime")
        _sub(r, "timer", name="pit", tickpolicy="delay"); _sub(r, "timer", name="hypervclock", present="yes")


class Volcado:
    """Escritura por trozos en un volumen, a partir de una posición. Nada cuenta como guardado hasta «cerrar»."""
    def __init__(self, m, nombre, desde, largo):
        self.st = m.c.newStream(0)
        m.pozo().storageVolLookupByName(nombre).upload(self.st, desde, largo)

    def escribir(self, dato):
        v = memoryview(dato)
        while v:
            n = self.st.send(bytes(v[:262144]))
            if n < 0:
                raise OSError("el almacén no admite más datos")
            v = v[n:]

    def cerrar(self):
        self.st.finish()

    def abortar(self):
        try:
            self.st.abort()
        except libvirt.libvirtError:
            pass


class Taller:
    """Lo que esta parte necesita del almacén y de libvirt, siempre dentro del prefijo del motor."""
    def __init__(self, motor):
        self.m, self._probados, self._uno = motor, set(), threading.Lock()

    def crudo(self, nombre, tam, lectura=False):
        """Con «lectura» lo podrán abrir varias máquinas a la vez: QEMU debe poder leerlo sin que libvirt le cambie el dueño."""
        permisos = permisos_plantilla() if lectura else "<permissions><mode>0600</mode></permissions>"
        self.m.pozo().createXML(f"<volume><name>{nombre}</name><capacity unit='bytes'>{int(tam)}</capacity><allocation>0</allocation>"
                                f"<target><format type='raw'/>{permisos}</target></volume>")

    def volcar(self, nombre, desde, largo):
        return Volcado(self.m, nombre, desde, largo)

    def leer(self, nombre, desde, largo):
        st, res = self.m.c.newStream(0), bytearray()
        self.m.pozo().storageVolLookupByName(nombre).download(st, desde, largo)
        st.recvAll(lambda _s, dato, r: r.extend(dato), res)
        st.finish()
        return bytes(res)

    def firmware(self, clase, ver=False):
        """Ruta del OVMF de Ubuntu con nuestro logotipo. Se rehace solo cuando Ubuntu lo actualiza. Si algo falla se arranca con el original."""
        original = OVMF + FIRMWARE[clase][0]
        try:
            with open(original, "rb") as f, open(LOGO, "rb") as g, open(firmware.__file__, "rb") as h:
                fd, bmp, guion = f.read(), g.read(), h.read()
            nombre = f"{CON_LOGO}{clase}-{hashlib.sha256(hashlib.sha256(fd).digest() + hashlib.sha256(bmp).digest() + guion).hexdigest()[:16]}.fd"
            if ver:
                return self.m.ruta_disco(nombre)
            with self._uno:
                p = self.m.pozo(); esta = nombre in p.listVolumes()
                if esta and nombre in self._probados:
                    return self.m.ruta_disco(nombre)
                if esta:
                    try:
                        firmware.comprobar(fd, self.leer(nombre, 0, len(fd)), bmp)
                    except Exception:
                        p.storageVolLookupByName(nombre).delete(); esta = False     # se quedó a medio escribir
                if not esta:
                    dato = firmware.con_logo(fd, bmp)
                    self.crudo(nombre, len(dato), lectura=True)
                    v = self.volcar(nombre, 0, len(dato)); v.escribir(dato); v.cerrar()
                    if self.leer(nombre, 0, len(dato)) != dato:
                        raise OSError("la copia no coincide")
                self._probados.add(nombre)
                return self.m.ruta_disco(nombre)
        except Exception:
            log.exception("firmware con logotipo (%s): se usa el de Ubuntu", clase)
            return original

    def renovar_firmware(self):
        """Deja hechos los dos y borra los de versiones anteriores que ya no usa ninguna máquina en marcha."""
        rutas = [self.firmware(c) for c, x in FIRMWARE.items() if x]
        en_uso = {ET.fromstring(d.XMLDesc(0)).findtext("os/loader") for d in self.m.c.listAllDomains()}
        for v in self.m.pozo().listAllVolumes():
            if v.name().startswith(CON_LOGO) and v.path() not in rutas and v.path() not in en_uso:
                v.delete()
        return rutas

    def preparar_nvram(self, e, nombre, de_plantilla=None):
        """Variables UEFI de esta generación del disco. Si no están, el equipo es nuevo o se ha restaurado: el TPM también empieza de cero."""
        p = self.m.pozo()
        if nombre in p.listVolumes() and not any(self.leer(nombre, 0, 64)):
            self.m.borrar_disco(nombre)             # se quedó a medio escribir
        if nombre not in p.listVolumes():
            if e["tpm"]:
                self.olvidar_tpm(e["uuid"])
            if de_plantilla and de_plantilla in p.listVolumes():
                self.copiar(de_plantilla, nombre)
            else:
                with open(OVMF + FIRMWARE[e["firmware"]][1], "rb") as f:
                    dato = f.read()
                self.crudo(nombre, len(dato))
                try:
                    v = self.volcar(nombre, 0, len(dato)); v.escribir(dato); v.cerrar()
                except BaseException:
                    self.m.borrar_disco(nombre)     # a medias no sirve: la próxima vez se rehace
                    raise

    def copiar(self, origen, nuevo):
        p = self.m.pozo(); o = p.storageVolLookupByName(origen)
        if nuevo not in p.listVolumes():
            p.createXMLFrom(f"<volume><name>{nuevo}</name><capacity unit='bytes'>{o.info()[1]}</capacity><target><format type='raw'/>"
                            "<permissions><mode>0600</mode></permissions></target></volume>", o)

    def olvidar_tpm(self, identidad):
        """El estado del TPM es de libvirt y solo lo borra al olvidar una máquina definida: se define una vacía y se quita."""
        if self.m.dominio(identidad):
            raise RuntimeError("la máquina sigue en marcha")
        d = self.m.c.defineXML(f"<domain type='kvm'><name>{self.m.prefijo}-olvidar-{identidad}</name><uuid>{identidad}</uuid><memory unit='MiB'>64</memory>"
                               "<os><type arch='x86_64' machine='q35'>hvm</type></os><devices><tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm></devices></domain>")
        d.undefineFlags(libvirt.VIR_DOMAIN_UNDEFINE_TPM)


def olvidar_todos(prefijo, base):
    """Para los guiones que quitan una instancia: olvida los TPM que apuntó su base de datos, y solo esos."""
    from .motor import Motor
    if not os.path.exists(base):
        return
    db = sqlite3.connect(base)
    if db.execute("SELECT 1 FROM pragma_table_info('escritorios') WHERE name='tpm'").fetchone():
        t = Taller(Motor(prefijo))
        for (u,) in db.execute("SELECT uuid FROM escritorios WHERE tpm=1 UNION SELECT uuid FROM tpm_sobrantes").fetchall():
            t.olvidar_tpm(u)


if __name__ == "__main__":
    olvidar_todos(sys.argv[1], sys.argv[2])
