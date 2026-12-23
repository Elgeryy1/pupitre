"""Motor de escritorios sobre libvirt de sistema. Direcciona siempre por UUID, nunca por nombre."""
import base64, contextlib, functools, grp, io, itertools, json, logging, os, pwd, queue, re, threading, time, uuid
from xml.etree import ElementTree
from xml.sax.saxutils import escape
import libvirt, libvirt_qemu
from .foto_vnc import fotografiar
from .plazos import Plazo

libvirt.registerErrorHandler(lambda *_: None, None)
log = logging.getLogger("vdi")
# Red y filtro propios en las instancias de prueba, para no tocar los del portal en uso.
POZO, RED, FILTRO = "vdi", os.environ.get("VDI_RED", "vdi"), os.environ.get("VDI_FILTRO", "vdi-alumno")
CARPETA = "/var/lib/libvirt/images/vdi"
URI, SALUDO = "qemu:///system", 5       # cada cuántos segundos se comprueba que libvirt sigue ahí; a los tres sin respuesta se corta y todo lo pendiente falla
PUERTA = "10.77.0.1"
PRIVADAS = [("0.0.0.0", 8), ("10.0.0.0", 8), ("100.64.0.0", 10), ("127.0.0.0", 8), ("169.254.0.0", 16),
            ("172.16.0.0", 12), ("192.168.0.0", 16), ("224.0.0.0", 3)]


class EnUso(Exception):
    """Otro disco es una capa sobre este: tocarlo lo estropearía."""


def permisos_plantilla():
    """Libvirt solo ajusta el dueño del disco propio de cada máquina. El de la plantilla debe poder leerlo QEMU desde el principio."""
    return (f"<permissions><mode>0400</mode><owner>{pwd.getpwnam('libvirt-qemu').pw_uid}</owner>"
            f"<group>{grp.getgrnam('kvm').gr_gid}</group></permissions>")


# Cada tarjeta solo puede usar la dirección que le ha dado nuestro DHCP. VDI_ATAR_IP=0 vuelve al filtro anterior.
ATAR = os.environ.get("VDI_ATAR_IP", "1") != "0"


def xml_filtro():
    reglas = [f"<rule action='accept' direction='out' priority='100'><ip dstipaddr='{d}' protocol='udp' dstportstart='67' dstportend='67'/></rule>"
              for d in ("255.255.255.255", PUERTA)]
    for proto in ("udp", "tcp"):
        reglas.append(f"<rule action='accept' direction='out' priority='110'><ip dstipaddr='{PUERTA}' protocol='{proto}' dstportstart='53' dstportend='53'/></rule>")
    for red, mascara in PRIVADAS:
        reglas.append(f"<rule action='drop' direction='out' priority='200'><ip dstipaddr='{red}' dstipmask='{mascara}'/></rule>")
    reglas.append("<rule action='drop' direction='inout' priority='210'><mac protocolid='ipv6'/></rule>")
    return (f"<filter name='{FILTRO}' chain='root'><filterref filter='no-mac-spoofing'/>"
            "<filterref filter='no-arp-mac-spoofing'/>" + ("<filterref filter='no-ip-spoofing'/><filterref filter='no-arp-ip-spoofing'/>" if ATAR else "")
            + "".join(reglas) + "</filter>")


def nombre_filtro():
    """Lleva la huella de las reglas: si cambian, es otro filtro. Redefinir uno afecta en el acto a las máquinas que lo usan, y estas
    aún no tendrían apuntada su dirección: se quedarían sin red hasta renovarla. Así, cada máquina sigue con el que tenía hasta que se para."""
    return f"{FILTRO}-{uuid.uuid5(uuid.NAMESPACE_URL, xml_filtro()).hex[:8]}"


def xml_atadura():
    """libvirt apunta la dirección mirando las respuestas del DHCP, nunca lo que dice la máquina."""
    datos = f"<parameter name='CTRL_IP_LEARNING' value='dhcp'/><parameter name='DHCPSERVER' value='{PUERTA}'/>" if ATAR else ""
    return f"<filterref filter='{nombre_filtro()}'>{datos}</filterref>"


def xml_red():
    # Sin «no-ping», dnsmasq tarda 3 s por escritorio y de uno en uno: una clase entera se queda sin red al arrancar.
    return (f"<network xmlns:dnsmasq='http://libvirt.org/schemas/network/dnsmasq/1.0'><name>{RED}</name><forward mode='nat'/><bridge name='vdi0' stp='on' delay='0'/>"
            f"<ip address='{PUERTA}' netmask='255.255.255.0'><dhcp><range start='10.77.0.10' end='10.77.0.250'>"
            "<lease expiry='30' unit='minutes'/></range></dhcp></ip><dnsmasq:options><dnsmasq:option value='no-ping'/></dnsmasq:options></network>")


def mac(identidad):
    h = identidad.replace("-", "")
    return "52:54:00:" + ":".join(h[i:i + 2] for i in (0, 2, 4))


def xml_dominio(e, nombre, disco, base):
    cadena = "<backingStore/>" if not base else (
        f"<backingStore type='file'><format type='qcow2'/><source file='{escape(base)}'/><backingStore/></backingStore>")
    # VNC sin «keymap»: con él, QEMU ignora la posición física de la tecla y se pierden las tildes muertas.
    # Rutas y no nombres de volumen: con «volume», el perfil de AppArmor no incluye el disco base.
    red = "" if e["red"] == "aislada" else (
        f"<interface type='network'><source network='{RED}'/><mac address='{mac(e['uuid'])}'/><model type='virtio'/>"
        f"<port isolated='yes'/>{xml_atadura()}</interface>")
    return f"""<domain type='kvm'><name>{escape(nombre)}</name><uuid>{e['uuid']}</uuid><title>{escape(e['nombre'])}</title>
<memory unit='MiB'>{e['ram']}</memory><vcpu>{e['cpu']}</vcpu><cputune><shares>{512 * e['cpu']}</shares></cputune>
<os><type arch='x86_64' machine='q35'>hvm</type><boot dev='hd'/></os><features><acpi/><apic/><vmcoreinfo state='off'/></features>
<cpu mode='host-passthrough'/><clock offset='utc'><timer name='rtc' tickpolicy='catchup'/><timer name='hpet' present='no'/></clock>
<on_poweroff>destroy</on_poweroff><on_reboot>restart</on_reboot><on_crash>destroy</on_crash>
<devices><disk type='file' device='disk'><driver name='qemu' type='qcow2' cache='none' discard='unmap'/>
<source file='{escape(disco)}'/>{cadena}
<target dev='vda' bus='virtio'/></disk>{red}
<graphics type='vnc' sharePolicy='force-shared'><listen type='none'/></graphics><video><model type='virtio' heads='1' primary='yes'/></video>
<input type='tablet' bus='usb'/><channel type='unix'><target type='virtio' name='org.qemu.guest_agent.0'/></channel>
<channel type='qemu-vdagent'><source><clipboard copypaste='yes'/><mouse mode='client'/></source><target type='virtio' name='com.redhat.spice.0'/></channel>
<rng model='virtio'><backend model='random'>/dev/urandom</backend></rng><memballoon model='virtio' freePageReporting='on'/></devices></domain>"""


TROZO = 262120                              # lo máximo que cabe en un mensaje de libvirt


def ficha_disco(v):
    x = ElementTree.fromstring(v.XMLDesc())
    n = lambda k: int(x.findtext(k) or 0)
    return {"capacidad": n("capacity"), "ocupado": n("allocation"), "largo": n("physical") or n("allocation"), "base": None if "-medio-" in v.name() else x.findtext("backingStore/path"),      # un ISO o un disquete no depende de nada, diga lo que diga su cabecera
            "sello": f"{x.findtext('target/timestamps/mtime')}/{x.findtext('target/timestamps/ctime')}"}


def base_escrita(primero):
    """Ruta de la base que lleva escrita la cabecera de un qcow2."""
    sitio, largo = int.from_bytes(primero[8:16]), int.from_bytes(primero[16:20])
    return primero[sitio:sitio + largo].decode() if primero[:4] == b"QFI\xfb" and sitio and largo < 1024 else None


def descongelar(d):
    for _ in range(3):
        try:
            d.fsThaw()
            return
        except libvirt.libvirtError as err:
            fallo = err
            time.sleep(0.5)
    log.warning("descongelar %s: %s", d.name(), fallo)


def mandar(flujo, dato):
    while dato:
        dato = dato[flujo.send(dato):]


@functools.cache
def girar():
    libvirt.virEventRegisterDefaultImpl()       # sin esto no hay saludos: una llamada a un libvirt colgado no volvería nunca
    def sin_fin():
        while True:
            try:
                libvirt.virEventRunDefaultImpl()
            except libvirt.libvirtError:
                log.exception("avisos de libvirt")
                time.sleep(1)
    threading.Thread(target=sin_fin, daemon=True, name="libvirt").start()


def conectar():
    girar()
    c = libvirt.open(URI)
    c.setKeepAlive(SALUDO, 3)
    return c


class Motor:
    def __init__(self, prefijo="vdi"):
        self.prefijo, self._c, self._cerrojo = prefijo, None, threading.Lock()
        self._abrir = Plazo("El programa que mueve los escritorios no contesta. Espera un momento.")
        self.adornos = []                   # cada parte puede retocar aquí el XML del dominio
        self._finales = {}                  # uuid: si su último final fue un apagado (True) o se cayó (False)
        self._capas = threading.Lock()      # crear una capa y borrar un disco no se cruzan

    @property
    def c(self):
        with self._cerrojo:
            try:
                if self._c and self._c.isAlive():
                    self._c.getLibVersion()
                    return self._c
            except libvirt.libvirtError:
                pass
            self._c = self._abrir(self._conectar, 10)
            return self._c

    def _conectar(self):
        c = conectar()
        c.domainEventRegisterAny(None, libvirt.VIR_DOMAIN_EVENT_ID_LIFECYCLE, self._aviso, None)
        return c

    def _aviso(self, c, d, que, detalle, _):
        if que == libvirt.VIR_DOMAIN_EVENT_STARTED:
            self._finales.pop(d.UUIDString(), None)
        elif que == libvirt.VIR_DOMAIN_EVENT_STOPPED and d.name().startswith(self.prefijo + "-"):
            self._finales[d.UUIDString()] = detalle in (libvirt.VIR_DOMAIN_EVENT_STOPPED_SHUTDOWN, libvirt.VIR_DOMAIN_EVENT_STOPPED_DESTROYED)

    def final(self, identidad):
        """Cómo acabó la última vez: True, la apagaron desde dentro o desde aquí; False, se cayó; None, no se sabe.
        Las máquinas son de un solo arranque: al pararse, libvirt ya no guarda el motivo."""
        return self._finales.get(identidad)

    # Preparación: solo crea lo que falta y nunca cambia recursos ajenos
    def preparar(self):
        c, hecho = self.c, []
        if POZO not in [p.name() for p in c.listAllStoragePools()]:
            p = c.storagePoolDefineXML(f"<pool type='dir'><name>{POZO}</name><target><path>{CARPETA}</path></target></pool>")
            p.build(); p.setAutostart(1); hecho.append("almacén")
        p = c.storagePoolLookupByName(POZO)
        if not p.isActive():
            p.create()
        if nombre_filtro() not in c.listNWFilters():
            c.nwfilterDefineXML(xml_filtro().replace(f"'{FILTRO}'", f"'{nombre_filtro()}'", 1)); hecho.append("filtro")
        self.quitar_filtros([nombre_filtro()])
        if RED not in [n.name() for n in c.listAllNetworks()]:
            n = c.networkDefineXML(xml_red()); n.setAutostart(1); hecho.append("red")
        n = c.networkLookupByName(RED)
        if not n.isActive():
            n.create()
        return hecho

    def quitar_filtros(self, menos=()):
        """Los de versiones anteriores que ya no usa nadie. libvirt no deja quitar uno que use una máquina encendida."""
        for n in self.c.listNWFilters():
            if n not in menos and re.fullmatch(re.escape(FILTRO) + "(-[0-9a-f]{8})?", n):
                with contextlib.suppress(libvirt.libvirtError):
                    self.c.nwfilterLookupByName(n).undefine()

    def pozo(self):
        # Sin refrescar: libvirt lo rechaza mientras copia una plantilla, y todos los discos se crean y borran a través de él.
        return self.c.storagePoolLookupByName(POZO)

    # Discos
    def disco_desde(self, base, nuevo, gib=0):
        """Capa nueva sobre la plantilla, tan grande como ella o de «gib» si es más."""
        with self._capas:
            p = self.pozo()
            if nuevo in p.listVolumes():
                return
            b = p.storageVolLookupByName(base)
            p.createXML(f"<volume><name>{escape(nuevo)}</name><capacity unit='bytes'>{max(b.info()[1], gib * 2**30)}</capacity><target><format type='qcow2'/>"
                        f"<permissions><mode>0600</mode></permissions></target><backingStore><path>{escape(b.path())}</path><format type='qcow2'/></backingStore></volume>")

    def disco_vacio(self, nuevo, gib):
        p = self.pozo()
        if nuevo not in p.listVolumes():
            p.createXML(f"<volume><name>{escape(nuevo)}</name><capacity unit='GiB'>{int(gib)}</capacity><allocation>0</allocation>"
                        "<target><format type='qcow2'/><permissions><mode>0600</mode></permissions></target></volume>")

    def copiar_disco(self, origen, nuevo):
        p = self.pozo()
        o = p.storageVolLookupByName(origen)
        p.createXMLFrom(f"<volume><name>{escape(nuevo)}</name><capacity unit='bytes'>{o.info()[1]}</capacity><target><format type='qcow2'/>"
                        f"{permisos_plantilla()}</target></volume>", o)

    def importar_plantilla(self, nombre, gib):
        self.pozo().createXML(f"<volume><name>{escape(nombre)}</name><capacity unit='GiB'>{gib}</capacity><target><format type='qcow2'/>"
                              f"{permisos_plantilla()}</target></volume>")

    def borrar_disco(self, nombre, ajeno=False):
        if not ajeno and not nombre.startswith(self.prefijo + "-"):
            raise ValueError("volumen ajeno")
        with self._capas:
            p = self.pozo()
            if nombre not in p.listVolumes():
                return
            v = p.storageVolLookupByName(nombre)
            encima = [n for n, x in self.volumenes().items() if x["base"] == v.path()]
            if encima:
                raise EnUso(f"{nombre} es la base de {', '.join(sorted(encima)[:5])}")
            v.delete()

    def volumenes(self):
        """Todos los discos del almacén: {nombre: {capacidad, ocupado, largo, base (ruta), sello}}. El sello cambia con cada escritura o encendido."""
        res = {}
        for v in self.pozo().listAllVolumes():
            with contextlib.suppress(libvirt.libvirtError):     # puede desaparecer mientras se lista
                res[v.name()] = ficha_disco(v)
        return res

    def volumen(self, nombre):
        return ficha_disco(self.pozo().storageVolLookupByName(nombre))

    def ruta_disco(self, nombre):
        return f"{CARPETA}/{nombre}"

    def bajar(self, nombre, poner, cortar):
        """Contenido tal cual, trozo a trozo, por una conexión aparte. «cortar» lanza una excepción para dejarlo."""
        with contextlib.closing(libvirt.open("qemu:///system")) as c:
            v, flujo = c.storagePoolLookupByName(POZO).storageVolLookupByName(nombre), c.newStream(0)
            v.download(flujo, 0, 0, 0)
            try:
                while dato := flujo.recv(TROZO):
                    poner(dato)
                    cortar()
            except BaseException:
                with contextlib.suppress(libvirt.libvirtError):
                    flujo.abort()
                raise
            flujo.finish()

    def subir(self, nombre, trozos, capacidad, plantilla):
        """Disco nuevo con ese contenido. No se da por hecho hasta que libvirt lo reconoce y ve su base."""
        with contextlib.closing(libvirt.open("qemu:///system")) as c:
            p, trozos = c.storagePoolLookupByName(POZO), iter(trozos)
            primero = next(trozos)
            tipo, permiso = ("qcow2" if primero[:4] == b"QFI\xfb" else "raw"), permisos_plantilla() if plantilla else "<permissions><mode>0600</mode></permissions>"
            v = p.createXML(f"<volume><name>{escape(nombre)}</name><capacity unit='bytes'>{capacidad}</capacity><target><format type='{tipo}'/>{permiso}</target></volume>")
            flujo, largo = c.newStream(0), 0
            v.upload(flujo, 0, 0, libvirt.VIR_STORAGE_VOL_UPLOAD_SPARSE_STREAM)
            try:
                for dato in itertools.chain([primero], trozos):
                    # El disco recién creado ya tiene escrita su cabecera: ahí los ceros también se mandan.
                    if largo > 2**20 and not dato.strip(b"\0"):
                        flujo.sendHole(len(dato))
                    else:
                        mandar(flujo, dato)
                    largo += len(dato)
            except BaseException:
                with contextlib.suppress(libvirt.libvirtError):
                    flujo.abort()
                raise
            flujo.finish()
            self.reconocer(p, nombre, base_escrita(primero), largo)

    def reconocer(self, p, nombre, base, largo):
        fin = time.monotonic() + 300
        while True:
            with contextlib.suppress(libvirt.libvirtError):     # lo rechaza mientras se copia una plantilla
                p.refresh(0)
            x = ficha_disco(p.storageVolLookupByName(nombre))
            if x["base"] == base and x["largo"] >= largo:
                return
            if time.monotonic() > fin:
                raise RuntimeError(f"{nombre} no ha quedado como se esperaba")
            time.sleep(0.3)

    def copiar_capa(self, origen, nuevo):
        """Copia exacta, byte a byte, de un disco parado: conserva su base. createXMLFrom no sirve: metería también la base entera."""
        antes, cola, fin = self.volumen(origen), queue.Queue(8), threading.Event()

        def cortar():
            if fin.is_set():
                raise RuntimeError("copia interrumpida")

        def poner(dato):
            while True:
                cortar()
                with contextlib.suppress(queue.Full):
                    return cola.put(dato, timeout=1)

        def leer():
            try:
                self.bajar(origen, poner, cortar)
                poner(None)
            except BaseException as err:
                with contextlib.suppress(RuntimeError):
                    poner(err)

        def trozos():
            while (dato := cola.get()) is not None:
                if isinstance(dato, BaseException):
                    raise dato
                yield dato
        hilo = threading.Thread(target=leer, daemon=True)
        hilo.start()
        try:
            self.subir(nuevo, trozos(), antes["capacidad"], False)
        finally:
            fin.set()
            hilo.join(30)
        if self.volumen(origen)["sello"] != antes["sello"]:
            raise RuntimeError("el disco ha cambiado mientras se copiaba")

    def discos_en_marcha(self):
        """{disco: {uuid, destino, lectura}} de todas las máquinas encendidas, sean o no del portal."""
        res = {}
        for d in self.c.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
            with contextlib.suppress(libvirt.libvirtError):
                for x in ElementTree.fromstring(d.XMLDesc()).iterfind("devices/disk"):
                    ruta = x.find("source") is not None and x.find("source").get("file") or ""
                    if os.path.dirname(ruta) == CARPETA:
                        res[os.path.basename(ruta)] = {"uuid": d.UUIDString(), "destino": x.find("target").get("dev"), "lectura": x.find("readonly") is not None}
        return res

    def copia_viva(self, nombre, nuevo, cortar):
        """Foto de un disco en uso, completa y de un solo instante, sin parar la máquina ni tocar su cadena. Devuelve si el invitado congeló
        sus archivos; si no, queda como tras un corte de luz: coherente, pero sin lo que estuviera a medio escribir."""
        uso = self.discos_en_marcha().get(nombre)
        d = uso and self.dominio(uso["uuid"])
        if not d:
            raise RuntimeError("la máquina ya no está en marcha")
        p = self.pozo()
        p.createXML(f"<volume><name>{escape(nuevo)}</name><capacity unit='bytes'>{p.storageVolLookupByName(nombre).info()[1]}</capacity><target><format type='qcow2'/>"
                    f"{permisos_plantilla().replace('0400', '0600')}</target></volume>")
        raiz = ElementTree.Element("domainbackup", mode="push")
        discos = ElementTree.SubElement(raiz, "disks")
        for x in ElementTree.fromstring(d.XMLDesc()).iterfind("devices/disk"):
            dev, si = x.find("target").get("dev"), x.find("target").get("dev") == uso["destino"]
            disco = ElementTree.SubElement(discos, "disk", name=dev, backup="yes" if si else "no", **({"type": "file"} if si else {}))
            if si:
                ElementTree.SubElement(disco, "driver", type="qcow2")
                ElementTree.SubElement(disco, "target", file=self.ruta_disco(nuevo))
        congelado = False
        try:
            d.agentSetResponseTimeout(10, 0)
            congelado = d.fsFreeze() > 0
        except libvirt.libvirtError:
            pass
        try:
            d.backupBegin(ElementTree.tostring(raiz, encoding="unicode"), None, libvirt.VIR_DOMAIN_BACKUP_BEGIN_REUSE_EXTERNAL)
        finally:
            descongelar(d)
        try:
            while d.jobStats().get("type", 0):
                cortar()
                time.sleep(0.3)
            if not d.jobStats(libvirt.VIR_DOMAIN_JOB_STATS_COMPLETED).get("success"):
                raise RuntimeError("libvirt no ha completado la copia")
        except BaseException:
            with contextlib.suppress(libvirt.libvirtError):
                d.abortJob()
            raise
        return congelado

    def soltar_copias(self, identidades):
        """El portal se cayó con una copia en marcha: se cancela y se descongela, por si fue justo en ese momento."""
        for i in identidades:
            d = self.dominio(i)
            if d:
                with contextlib.suppress(libvirt.libvirtError):
                    if d.jobStats().get("type", 0):
                        d.abortJob()
                descongelar(d)

    def ampliar_disco(self, nombre, gib):
        v = self.pozo().storageVolLookupByName(nombre)
        if v.info()[1] < gib * 2**30:
            v.resize(gib * 2**30)

    def vaciar_huecos(self, identidad):
        """El invitado dice qué bloques ya no usa y el servidor recupera ese espacio."""
        r = self.orden(identidad, "/bin/sh", ["-c", "fstrim -a"], 120)
        return bool(r and r[0] == 0)

    def existe_disco(self, nombre):
        return nombre in self.pozo().listVolumes()

    def espacio(self):
        d = os.statvfs(CARPETA)
        return {"total": d.f_frsize * d.f_blocks, "libre": d.f_frsize * d.f_bavail}

    # Ciclo de vida
    def dominio(self, identidad):
        try:
            return self.c.lookupByUUIDString(identidad)
        except libvirt.libvirtError as err:
            if err.get_error_code() == libvirt.VIR_ERR_NO_DOMAIN:
                return None
            raise

    def en_marcha(self):
        return {d.UUIDString() for d in self.c.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE)}

    def congeladas(self):
        """En pausa por un error al escribir en su disco, casi siempre porque el servidor se ha quedado sin sitio. QEMU las para para no perder nada."""
        res = set()
        for d in self.c.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_PAUSED):
            with contextlib.suppress(libvirt.libvirtError):
                if d.state() == [libvirt.VIR_DOMAIN_PAUSED, libvirt.VIR_DOMAIN_PAUSED_IOERROR]:
                    res.add(d.UUIDString())
        return res

    def seguir(self, identidad):
        d = self.dominio(identidad)
        if d:
            d.resume()
            # Su reloj se quedó parado con ella. Sin «hwclock» dentro, como en Debian 13, el agente da error pero la hora ya está puesta.
            with contextlib.suppress(libvirt.libvirtError):
                d.setTime({"seconds": time.time_ns() // 10**9, "nseconds": time.time_ns() % 10**9})
            if ATAR:
                self.reenchufar(d)

    @staticmethod
    def reenchufar(d):
        """Tras una pausa larga su dirección ha caducado aquí y dentro no lo saben. Al quitar y poner el cable de internet la vuelven a pedir."""
        for x in ElementTree.fromstring(d.XMLDesc()).findall("devices/interface[@type='network']"):
            cable = x.find("link")
            if cable is None:
                cable = ElementTree.SubElement(x, "link")
            elif cable.get("state") == "down":
                continue            # alguien lo ha quitado a propósito

            def poner(que):
                cable.set("state", que)
                d.updateDeviceFlags(ElementTree.tostring(x, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)
            try:
                poner("down")
                time.sleep(1)
            finally:
                poner("up")

    def definicion(self, e):
        v = self.pozo().storageVolLookupByName(e["volumen"])
        base = ElementTree.fromstring(v.XMLDesc()).findtext("backingStore/path")
        raiz = ElementTree.fromstring(xml_dominio(e, f"{self.prefijo}-{e['id']}-g{e['generacion']}", v.path(), base))
        for f in self.adornos:
            f(e, raiz)
        return raiz

    def xml(self, e):
        """Lo que usa la máquina en marcha o lo que usaría al encenderse. «solo_ver» pide a las partes que no creen nada."""
        d = self.dominio(e["uuid"])
        if d:
            return d.XMLDesc(0)
        raiz = self.definicion({**e, "solo_ver": True})
        ElementTree.indent(raiz)
        return ElementTree.tostring(raiz, encoding="unicode")

    def encender(self, e):
        for quedan in (2, 1, 0):
            if self.dominio(e["uuid"]) is not None:
                return
            try:
                self.c.createXML(ElementTree.tostring(self.definicion(e), encoding="unicode"), 0)
                return
            except libvirt.libvirtError as err:
                if self.dominio(e["uuid"]) is not None:
                    return
                # Sin efecto observado: el fallo es real. Si otro programa ha cogido el puerto de una red de prácticas entre mirarlo y usarlo,
                # al rehacer la definición se elige otro.
                if not quedan or "Address already in use" not in str(err):
                    raise
                log.warning("puerto ocupado al encender %s; se prueba con otro", e["id"])

    def apagar(self, identidad):
        d = self.dominio(identidad)
        for modo in (0, libvirt.VIR_DOMAIN_SHUTDOWN_ACPI_POWER_BTN) if d else ():
            try:
                return d.shutdownFlags(modo)
            except libvirt.libvirtError:
                pass        # agente que no contesta o sistema que no atiende: pasado un tiempo se fuerza (Servicio.conciliar)

    def reset(self, identidad):
        d = self.dominio(identidad)
        if d:
            d.reset(0)

    def forzar(self, identidad):
        d = self.dominio(identidad)
        if d:
            try:
                d.destroyFlags(libvirt.VIR_DOMAIN_DESTROY_GRACEFUL)
            except libvirt.libvirtError as err:
                if err.get_error_code() not in (libvirt.VIR_ERR_NO_DOMAIN, libvirt.VIR_ERR_OPERATION_INVALID):
                    d.destroy()
        for _ in range(100):
            if self.dominio(identidad) is None:
                return
            time.sleep(0.1)
        raise RuntimeError("la máquina no ha salido")

    def reiniciar(self, identidad):
        d = self.dominio(identidad)
        if d:
            d.reboot(0)

    # Invitado
    def orden(self, identidad, ruta, args=(), espera=5):
        """Ejecuta en el invitado y devuelve (código, salida). La respuesta viene de la VM: no es de fiar."""
        d = self.dominio(identidad)
        if d is None:
            return None
        def ga(cmd, **a):
            return json.loads(libvirt_qemu.qemuAgentCommand(d, json.dumps({"execute": cmd, "arguments": a}), 2, 0))["return"]
        pid = ga("guest-exec", path=ruta, arg=list(args), **{"capture-output": True})["pid"]
        fin = time.monotonic() + espera
        while time.monotonic() < fin:
            r = ga("guest-exec-status", pid=pid)
            if r.get("exited"):
                return int(r.get("exitcode", -1)), base64.b64decode(r.get("out-data", ""))[:4096]
            time.sleep(0.1)
        return None

    def listo(self, identidad):
        try:
            # Con tarjeta de internet (52:54:00), listo es también tener ruta, salvo si está desenchufada (carrier 0). A los 60 s se deja entrar igualmente.
            r = self.orden(identidad, "/bin/sh", ["-c", "/usr/local/bin/vdi-listo | grep -qx listo || exit 1; for n in /sys/class/net/*; do grep -q ^52:54:00 $n/address && [ \"$(cat $n/carrier 2>/dev/null)\" != 0 ] && red=1; done; [ -n \"$red\" ] || exec echo listo; "
                           "ip -4 route show default | grep -q . || [ $(cut -d. -f1 /proc/uptime) -gt 60 ] || exit 1; echo listo"])
        except (libvirt.libvirtError, KeyError, ValueError, TypeError, AttributeError, RecursionError):      # el agente puede contestar cualquier cosa
            return False
        return bool(r and r[0] == 0 and r[1].strip() == b"listo")

    def limpiar_identidad(self, identidad):
        r = self.orden(identidad, "/bin/sh", ["-c", SIN_RASTRO + "rm -f /var/lib/dbus/machine-id /etc/ssh/ssh_host_*; : > /etc/machine-id; sync"], 40)
        if not r or r[0] != 0:
            raise RuntimeError("el escritorio no responde")

    def pantalla(self, identidad):
        d = self.dominio(identidad)
        return d.openGraphicsFD(0, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH) if d else None

    def miniatura(self, identidad, ancho=560):
        from PIL import Image
        d = self.dominio(identidad)
        if d is None:
            return None
        st, buf = self.c.newStream(0), io.BytesIO()

        def recoge(_, dato, b):
            if b.tell() > 7680 * 4320 * 3:      # el tamaño lo pone quien manda dentro de la máquina
                raise ValueError("pantalla demasiado grande")
            b.write(dato)
        try:
            d.screenshot(st, 0, 0)
            st.recvAll(recoge, buf)
            st.finish()
            buf.seek(0)
            img = Image.open(buf).convert("RGB")
        except libvirt.libvirtError:        # con aceleración 3D no hay «screendump»
            an, al, dato = fotografiar(self.pantalla(identidad))
            img = Image.frombytes("RGB", (an, al), dato, "raw", "BGRX")
        img.thumbnail((ancho, ancho))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=78)
        return out.getvalue()


# De una plantilla sale una clase entera: lo que se tecleó o se instaló al prepararla contaría la solución de la práctica.
# Un terminal abierto escribe su historial al cerrarse, así que primero se cierran sin avisar.
SIN_RASTRO = """for x in bash zsh fish ksh; do pkill -KILL -x $x; done
for h in /root /home/*; do for x in .bash_history .zsh_history .histfile .python_history .lesshst .viminfo .mysql_history .local/share/fish/fish_history; do rm -f "$h/$x"; done; done
rm -f /var/log/apt/*.log* /var/log/apt/*.xz /var/log/dpkg.log* /var/log/auth.log* /var/log/syslog*
journalctl --rotate >/dev/null 2>&1; journalctl --vacuum-time=1s >/dev/null 2>&1
"""


def memoria_libre():
    with open("/proc/meminfo") as f:
        return next(int(l.split()[1]) // 1024 for l in f if l.startswith("MemAvailable"))
