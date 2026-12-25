"""Los discos de `motor/almacen.rs` frente a los de `vdi/motor.py`, con las mismas órdenes.

`libvirt BINARIO` usa solo `test:///default`, en la memoria de cada proceso. `mentira PRUEBAS` pone a los dos sobre una carpeta temporal
con el mismo libvirt de mentira, porque el controlador de pruebas no sube, baja ni amplía discos."""
from concurrent.futures import ProcessPoolExecutor, as_completed
import contextlib
import grp
import json
import multiprocessing
import os
from pathlib import Path
import pwd
import random
import subprocess
import sys
import tempfile
import threading
import time
import types
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import libvirt
from vdi import motor

MIB, GIB, TROZO = 2**20, 2**30, motor.TROZO
CUENTAS = (7, 8)
RAROS = ["vdi-a&b", "vdi-<c>", "vdi-d'e\"f", "vdi-ñ ú", "vdi-&amp;"]


def abrir_prueba(_uri=None):
    c = abrir_real("test:///default")
    assert c.getURI() == "test:///default"
    return c


abrir_real = libvirt.open
# Nada de este proceso puede abrir otra cosa: `subir` y `bajar` llevan escrita la conexión del sistema.
libvirt.open = abrir_prueba
pwd.getpwnam = lambda n: types.SimpleNamespace(pw_uid={"libvirt-qemu": CUENTAS[0]}[n])
grp.getgrnam = lambda n: types.SimpleNamespace(gr_gid={"kvm": CUENTAS[1]}[n])


class Python(motor.Motor):
    def __init__(self, conexion):
        super().__init__("vdi")
        self.conexion = conexion

    @property
    def c(self):
        return self.conexion

    def orden(self, o):
        op, a = o[0], o[1:]
        nombre = lambda ruta: ruta and ruta.rsplit("/", 1)[-1]
        if op == "ver":
            return self.pozo().storageVolLookupByName(a[0]).XMLDesc()
        if op == "inventario":
            return {n: {"medida": {k: x[k] for k in ("capacidad", "ocupado")}, "base": nombre(x["base"]), "en_uso": n in a} for n, x in self.volumenes().items()}
        if op in ("medida", "contenido"):
            x = self.volumen(a[0])
            return {k: x[k] for k in ("capacidad", "ocupado")} if op == "medida" else x | {"base": nombre(x["base"])}
        if op == "existe":
            return self.existe_disco(a[0])
        if op == "espacio":
            return list(self.espacio().values())
        if op == "bajar":
            with open(a[1], "xb") as f:
                self.bajar(a[0], f.write, lambda: None)
                return f.tell()
        if op in ("crudo", "leer_tramo", "escribir"):
            from vdi.hardware import Taller
            t = Taller(self)
            if op == "crudo":
                return t.crudo(*a)
            if op == "leer_tramo":
                return list(t.leer(*a))
            v = t.volcar(a[0], a[1], a[2])
            v.escribir(bytes([a[3]]) * a[2])
            return v.cerrar()
        if op == "subir":
            with open(a[1], "rb") as f:
                return self.subir(a[0], iter(lambda: f.read(TROZO), b""), a[3], a[4])
        f = {"disco_desde": self.disco_desde, "disco_vacio": self.disco_vacio, "copiar_disco": self.copiar_disco, "importar": self.importar_plantilla,
             "ampliar": self.ampliar_disco, "borrar": self.borrar_disco, "copiar_capa": self.copiar_capa}[op]
        return f(*a)

    def responder(self, o):
        try:
            return {"bien": self.orden(o)}
        except libvirt.libvirtError as err:
            return {"codigo": err.get_error_code(), "mal": str(err)}
        except Exception as err:
            return {"en_uso": isinstance(err, motor.EnUso), "mal": str(err)}


def igualar(r):
    """Los textos propios solo cambian en la mayúscula y el punto."""
    if "mal" in r and not r.get("codigo"):
        r = {"en_uso": r.get("en_uso", False), "mal": r["mal"].lower().rstrip(".")}
    return r


# Con el controlador de pruebas de libvirt

def ordenes_libvirt():
    o = [["importar", "vdi-plantilla-a", 20], ["importar", "vdi-plantilla-a", 20], ["ver", "vdi-plantilla-a"], ["ver", "no-está"], ["medida", "no-está"]]
    for gib in (0, 19, 20, 21, 40):
        o += [["disco_desde", "vdi-plantilla-a", f"vdi-g{gib}", gib], ["ver", f"vdi-g{gib}"]]
    o += [["disco_desde", "vdi-plantilla-a", "vdi-g0", 90], ["ver", "vdi-g0"],            # repetida: se queda como estaba
          ["disco_desde", "no-está", "vdi-g0", 0], ["disco_desde", "no-está", "vdi-huerfano", 0], ["existe", "vdi-huerfano"]]
    for n, x in enumerate(RAROS):
        o += [["disco_vacio", x, 3], ["disco_vacio", x, 9], ["ver", x], ["disco_desde", x, f"vdi-sobre-{n}", 0], ["ver", f"vdi-sobre-{n}"], ["disco_desde", f"vdi-sobre-{n}", x + "2", 5],
              ["ver", x + "2"], ["copiar_disco", x + "2", x + "3"], ["ver", x + "3"], ["borrar", x], ["borrar", f"vdi-sobre-{n}"], ["existe", x]]
    o += [["copiar_disco", "vdi-g40", "vdi-copia"], ["ver", "vdi-copia"], ["copiar_disco", "vdi-g40", "vdi-copia"], ["copiar_disco", "no-está", "vdi-copia-2"],
          ["disco_vacio", "base-debian.qcow2", 1], ["disco_vacio", "vdi2-ajeno", 1], ["disco_vacio", "vdi", 1], ["disco_vacio", "vdi-1-medio-2.iso", 1]]
    for x in ("base-debian.qcow2", "vdi2-ajeno", "vdi", "", "vd", "no-está", "vdi-no-está", "vdi-"):
        o += [["borrar", x], ["existe", x]]
    o += [["borrar", "base-debian.qcow2", True], ["existe", "base-debian.qcow2"], ["borrar", "vdi-plantilla-a"], ["borrar", "vdi-plantilla-a", True],
          ["disco_desde", "vdi-plantilla-a", "vdi-1-medio-3", 0], ["ampliar", "vdi-g0", 20], ["ampliar", "vdi-g0", 10], ["ampliar", "vdi-g0", 21], ["ampliar", "no-está", 21]]
    o += [["inventario"], ["inventario", "vdi-g0", "vdi-copia"]]
    o += [["borrar", f"vdi-g{g}"] for g in (0, 19, 20, 21, 40)] + [["inventario"], ["borrar", "vdi-plantilla-a"]]
    azar = random.Random(7)
    nombres = [f"vdi-r{i}" for i in range(9)] + RAROS
    for _ in range(400):
        a, b = azar.choice(nombres), azar.choice(nombres)
        o.append(azar.choice([["disco_vacio", a, azar.randint(1, 4)], ["disco_desde", a, b, azar.randint(0, 6)], ["copiar_disco", a, b], ["borrar", a], ["borrar", a], ["existe", a],
                              ["medida", a]]))
    return o + [["inventario"]]


def con_libvirt(binario):
    motor.POZO = "default-pool"
    c = abrir_prueba()
    m, ordenes = Python(c), ordenes_libvirt()
    solo = [["subir", "vdi-subido", __file__, None, MIB, False], ["existe", "vdi-subido"], ["contenido", "vdi-copia"], ["copiar_capa", "vdi-copia", "vdi-capa"], ["existe", "vdi-capa"],
            ["recibir", "vdi-subido", __file__, None], ["incorporar", "vdi-copia", 1, None], ["descartar", "vdi-copia"], ["existe", "vdi-copia"], ["bajar", "vdi-copia", "/dev/null/no"],
            ["leer", "vdi-copia"], ["espacio"]]
    sale = subprocess.run([binario, "motor", "discos", *map(str, CUENTAS)], input="".join(json.dumps(o) + "\n" for o in ordenes + solo), stdout=subprocess.PIPE, text=True, timeout=50, check=True)
    lineas = [json.loads(x) for x in sale.stdout.splitlines()]
    assert len(lineas) == len(ordenes) + len(solo)
    for o, r in zip(ordenes, lineas):
        p = m.responder(o)
        assert igualar(p) == igualar(r), (o, p, r)
    finales = lineas[len(ordenes):]
    assert finales[0]["codigo"] == libvirt.VIR_ERR_NO_SUPPORT and finales[1] == {"bien": False}, finales   # y no deja nada, al contrario que Python
    assert "mal" in finales[2] and "mal" in finales[3] and finales[4] == {"bien": False}, finales
    assert finales[5]["codigo"] == libvirt.VIR_ERR_NO_SUPPORT and "mal" in finales[6] and finales[7] == {"bien": None}, finales
    assert finales[8] == {"bien": "vdi-copia" in m.volumenes()} and all("mal" in x for x in finales[9:]), finales
    assert m.responder(["subir", "vdi-subido", __file__, None, MIB, False])["codigo"] == libvirt.VIR_ERR_NO_SUPPORT and m.existe_disco("vdi-subido")
    falla = subprocess.run([binario, "motor", "discos", "x"], input="", capture_output=True, text=True, timeout=10)
    assert falla.returncode and "Uso:" in falla.stderr
    c.close()


# Con el libvirt de mentira. El de Rust está en `motor/almacen.rs` y tiene que apuntar lo mismo.

class Mentira:
    """Hace a la vez de conexión y de pozo."""
    def __init__(self, carpeta):
        self.carpeta, self.bases, self.diario, self.lecturas, self.fallos = Path(carpeta), {}, [], [], {}

    def storagePoolLookupByName(self, _):
        return self

    def close(self):
        pass

    def newStream(self, _):
        return Corriente(self)

    def listVolumes(self):
        return os.listdir(self.carpeta)

    def listAllVolumes(self):
        return [Volumen(self, n) for n in self.listVolumes()]

    def storageVolLookupByName(self, n):
        if not (self.carpeta / n).exists():
            raise libvirt.libvirtError("mentira: no está")
        return Volumen(self, n)

    def createXML(self, xml, de=None):
        self.diario.append(f"crear {xml} {de.n if de else '-'}")
        x = ET.fromstring(xml)
        n, tipo, base = x.findtext("name"), x.find("target/format").get("type"), x.findtext("backingStore/path")
        ruta = self.carpeta / n
        if ruta.exists():
            raise libvirt.libvirtError("mentira: ya existe")
        if de:
            qemu_img("convert", "-O", tipo, self.carpeta / de.n, ruta)
        elif tipo == "raw":      # como libvirt, a su medida justa: qemu-img redondea a sectores
            ruta.touch()
            os.truncate(ruta, int(x.findtext("capacity")))
        else:
            if base:
                self.bases[n] = base
            qemu_img("create", "-q", "-f", tipo, *(("-F", "qcow2", "-b", base) if base else ()), ruta, x.findtext("capacity") + ("G" if x.find("capacity").get("unit") == "GiB" else ""))
        return Volumen(self, n)

    createXMLFrom = createXML

    def refresh(self, _):
        self.diario.append("refrescar")
        if self.fallos.get("rechaza", 0) > 0:
            self.fallos["rechaza"] -= 1
            raise libvirt.libvirtError("mentira: ocupado")
        bases = {n: json.loads(qemu_img("info", "-U", "--output=json", self.carpeta / n)).get("full-backing-filename") for n in self.listVolumes()}
        if not self.fallos.get("sin_base"):
            self.bases = {n: b for n, b in bases.items() if b}


class Volumen:
    def __init__(self, m, n):
        self.m, self.n, self.ruta = m, n, m.carpeta / n

    def name(self):
        return self.n

    def path(self):
        return str(self.ruta)

    def info(self):
        return [0, int(ET.fromstring(self.XMLDesc()).findtext("capacity")), 0]

    def XMLDesc(self):
        if self.m.fallos.get("ilegible") == self.n or not self.ruta.exists():
            raise libvirt.libvirtError("mentira: ilegible" if self.ruta.exists() else "mentira: no está")
        with open(self.ruta, "rb") as f:
            cabeza, e = f.read(32), os.fstat(f.fileno())
        tam = int.from_bytes(cabeza[24:]) if cabeza[:4] == b"QFI\xfb" else e.st_size
        base = self.m.bases.get(self.n)
        fecha = lambda k, t: f"<{k}>{t // 10**9}.{t % 10**9:09}</{k}>"
        return (f"<volume><name>{escape(self.n)}</name><capacity>{tam}</capacity><allocation>{e.st_blocks * 512}</allocation><physical>{e.st_size - self.m.fallos.get('encoge', 0)}</physical>"
                f"<target><path>{escape(self.path())}</path><timestamps>{fecha('mtime', e.st_mtime_ns)}{fecha('ctime', e.st_ctime_ns)}</timestamps></target>"
                + (f"<backingStore><path>{escape(base)}</path></backingStore>" if base else "") + "</volume>")

    def delete(self):
        self.m.diario.append(f"borrar {self.n}")
        self.m.bases.pop(self.n, None)
        self.ruta.unlink()

    def resize(self, n):
        self.m.diario.append(f"ampliar {self.n} {n}")
        qemu_img("resize", "-q", "-f", "qcow2", self.ruta, n)

    def download(self, s, desde, largo, modo=0):
        assert modo == 0
        if largo:
            self.m.lecturas.append(f"bajar {self.n} {desde} {largo}")
        s.empezar(self, self.m.lecturas, "bajada", desde, largo)

    def upload(self, s, desde, largo, modo=0):
        assert modo == (0 if largo else libvirt.VIR_STORAGE_VOL_UPLOAD_SPARSE_STREAM)
        self.m.diario.append(f"subir {self.n} {desde} {largo}" if largo else f"subir {self.n}")
        s.empezar(self, self.m.diario, "subida", desde, largo)


class Corriente:
    def __init__(self, m):
        self.m = m

    def empezar(self, v, diario, clase, desde=0, largo=0):
        self.f, self.por, self.diario, self.clase = open(v.ruta, "r+b", buffering=0), desde, diario, clase
        self.fin = desde + largo if largo else 2**62

    def recvAll(self, f, con):
        while dato := self.recv(TROZO):
            f(self, dato, con)

    def corte(self):
        if self.por >= self.m.fallos.get(f"corte_{self.clase}", 2**60):
            raise libvirt.libvirtError(f"mentira: corte al {'bajar' if self.clase == 'bajada' else 'subir'}")

    def recv(self, n):
        self.corte()
        if self.por and self.m.fallos.get("cambia"):
            os.pwrite(self.f.fileno(), b"\x99", os.fstat(self.f.fileno()).st_size - 1)
        dato = os.pread(self.f.fileno(), min(n, self.fin - self.por), self.por)
        self.por += len(dato)
        return dato

    def send(self, dato):
        dato = dato[:TROZO]     # como libvirt: no cabe más en un mensaje
        self.diario.append(f"manda {len(dato)}")
        self.corte()
        n = min(len(dato), self.m.fallos.get("parte", 2**60))
        if self.por >= self.m.fallos.get("lleno", 2**60):
            raise libvirt.libvirtError("mentira: No space left on device")
        assert self.por + n <= self.fin
        assert os.pwrite(self.f.fileno(), dato[:n], self.por) == n
        self.por += n
        return n

    def sendHole(self, n):
        self.diario.append(f"hueco {n}")
        self.por += n
        if os.fstat(self.f.fileno()).st_size < self.por:
            self.f.truncate(self.por)

    def finish(self):
        self.diario.append("acabar")
        self.f.close()
        if self.m.fallos.get(f"no_acaba_{self.clase}"):
            raise libvirt.libvirtError("mentira: no acaba")

    def abort(self):
        self.diario.append("abortar")
        self.f.close()


def qemu_img(*a, programa="qemu-img"):
    return subprocess.run([programa, *map(str, a)], check=True, capture_output=True, timeout=30).stdout


def preparar(raiz):
    """Las dos carpetas miden lo mismo y salen iguales, byte a byte, salvo por la ruta de la base."""
    pozo, fuera = raiz / "pozo", raiz / "fuera"
    pozo.mkdir(parents=True), fuera.mkdir()
    base = pozo / "vdi-plantilla-a"
    qemu_img("create", "-q", "-f", "qcow2", base, "64M")
    qemu_img("-f", "qcow2", "-c", "write -P 0x11 0 3M", base, programa="qemu-io")
    # Datos, un hueco largo de ceros escritos y datos otra vez.
    capa = pozo / "vdi-capa&1"
    qemu_img("create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base, capa, "80M")
    qemu_img("-f", "qcow2", "-c", "write -P 0x5a 0 1M", "-c", "write -P 0 1M 5M", "-c", "write -P 0x77 7M 300k", "-c", "write -P 0 8M 2M", capa, programa="qemu-io")
    qemu_img("create", "-q", "-f", "qcow2", pozo / "vdi-suelto", "1G")
    azar = random.Random(3)
    crudo = azar.randbytes(700) + bytes(2 * MIB) + azar.randbytes(TROZO) + bytes(3 * TROZO)
    for n, x in (("crudo", crudo), ("justo", azar.randbytes(TROZO)), ("un-byte", b"x"), ("ceros", bytes(MIB + TROZO * 2)), ("vacio", b"")):
        (fuera / n).write_bytes(x)
    (fuera / "capa").write_bytes(capa.read_bytes())
    (fuera / "suelto").write_bytes((pozo / "vdi-suelto").read_bytes())
    # Se corta el origen a mitad: la copia guardada está incompleta, pero su cabecera no.
    (fuera / "larga").write_bytes(capa.read_bytes() + azar.randbytes(TROZO * 9 + 5))
    return base.name, capa.name


BASE, CAPA = "vdi-plantilla-a", "vdi-capa&1"
MEDIO = "vdi-1-medio-2.iso"
CASOS = {
    "medios": [["crudo", MEDIO, 700_001, True], ["crudo", MEDIO, 5, True], ["crudo", "vdi-vars", 4096, False], ["escribir", MEDIO, 0, TROZO, 65], ["escribir", MEDIO, TROZO, 99_999, 66], ["escribir", MEDIO, 700_000, 1, 67],
               ["leer_tramo", MEDIO, TROZO - 2, 5], ["leer_tramo", MEDIO, 699_998, 3], ["leer_tramo", MEDIO, 0, 700_001], ["leer_tramo", "no-está", 0, 1], ["escribir", "no-está", 0, 1, 1], ["contenido", MEDIO],
               ["fallos", {"parte": 40_000}], ["escribir", MEDIO, 7, 300_000, 68], ["fallos", {}], ["leer_tramo", MEDIO, 0, 400_000]]
    + [x for f in ({"lleno": 0}, {"lleno": 100_000, "parte": 50_000}, {"corte_subida": 90_000, "parte": 60_000}, {"no_acaba_subida": 1}) for x in (["fallos", f], ["escribir", MEDIO, 9, 200_000, 69])]
    + [x for f in ({"corte_bajada": 0}, {"corte_bajada": TROZO}, {"no_acaba_bajada": 1}) for x in (["fallos", f], ["leer_tramo", MEDIO, 0, 700_001])] + [["fallos", {}], ["leer_tramo", MEDIO, 0, 700_001], ["inventario"]],
    "copiar": [["copiar_capa", CAPA, "vdi-<nueva>"], ["contenido", "vdi-<nueva>"], ["copiar_capa", CAPA, "vdi-<nueva>"], ["copiar_capa", "vdi-suelto", "vdi-otro"], ["copiar_capa", "vdi-<nueva>", "vdi-tercera"],
               ["copiar_capa", "no-está", "vdi-x"], ["borrar", BASE], ["inventario"]],
    "por partes": [["fallos", {"parte": 99_999}], ["copiar_capa", CAPA, "vdi-n"], ["subir", "vdi-m", "crudo", None, 700 + 2 * MIB + 4 * TROZO, False]],
    "subir": [["subir", "vdi-s1", "capa", BASE, 80 * MIB, False], ["subir", "vdi-s2", "suelto", None, GIB, True], ["subir", "vdi-s3", "crudo", None, 700 + 2 * MIB + 4 * TROZO, False], ["subir", "vdi-s4", "justo", None, TROZO, False],
              ["subir", "vdi-s5", "un-byte", None, 1, False], ["subir", "vdi-s6", "ceros", None, MIB + TROZO * 2, True], ["subir", "vdi-s7", "larga", BASE, 80 * MIB, False],
              ["subir", "vdi-s1", "suelto", None, GIB, False], ["contenido", "vdi-s1"], ["inventario"], ["borrar", BASE]],
    "bajar": [["bajar", CAPA, "sale-1"], ["bajar", "vdi-suelto", "sale-2"], ["bajar", "no-está", "sale-3"], ["fallos", {"corte_bajada": TROZO * 2}], ["bajar", CAPA, "sale-4"],
              ["fallos", {"no_acaba_bajada": 1}], ["bajar", CAPA, "sale-5"]],
    "cortes al subir": [x for n, f in enumerate([{"corte_subida": 0}, {"corte_subida": TROZO}, {"corte_subida": 3 * MIB}, {"corte_subida": 300_000, "parte": 70_000}, {"no_acaba_subida": 1}])
                        for x in (["fallos", f], ["copiar_capa", CAPA, f"vdi-c{n}"], ["subir", f"vdi-d{n}", "larga", BASE, 80 * MIB, False])],
    "cortes al bajar": [x for n, f in enumerate([{"corte_bajada": TROZO}, {"corte_bajada": 3 * MIB}, {"no_acaba_bajada": 1}, {"cambia": 1}]) for x in (["fallos", f], ["copiar_capa", CAPA, f"vdi-c{n}"])]
    + [["fallos", {}], ["copiar_capa", CAPA, "vdi-c0"]],
    "no queda bien": [x for n, f in enumerate([{"sin_base": 1}, {"encoge": 1}, {"rechaza": 99}]) for x in (["fallos", f], ["subir", f"vdi-q{n}", "capa", BASE, 80 * MIB, False], ["copiar_capa", CAPA, f"vdi-r{n}"])]
    + [["fallos", {"rechaza": 2, "plazo": 9000}], ["subir", "vdi-tarde", "capa", BASE, 80 * MIB, False], ["inventario"]],
    "resto": [["disco_desde", BASE, "vdi-<b>&", 0], ["disco_desde", BASE, "vdi-<b>&", 3], ["disco_desde", CAPA, "vdi-encima", 1], ["disco_vacio", "vdi-v", 2], ["disco_vacio", "vdi-v", 5], ["importar", "vdi-plantilla-i", 2],
              ["copiar_disco", CAPA, "vdi-entero"], ["copiar_disco", CAPA, "vdi-entero"], ["borrar", BASE], ["borrar", CAPA], ["borrar", "base-x"], ["ampliar", "vdi-v", 2], ["ampliar", "vdi-v", 1], ["ampliar", "vdi-v", 3],
              ["medida", "vdi-v"], ["ampliar", CAPA, 1], ["medida", CAPA], ["borrar", "vdi-encima"], ["borrar", CAPA], ["borrar", "vdi-<b>&"], ["borrar", BASE], ["borrar", BASE], ["existe", BASE], ["inventario"], ["espacio"]],
}


def comparar(caso, pruebas):
    ordenes = CASOS[caso]
    with tempfile.TemporaryDirectory(prefix="pupitre-almacen-") as t:
        a, b = Path(t, "a"), Path(t, "b")
        for x in (a, b):
            preparar(x)

        def en(raiz):
            return [[o[0], *o[1:2], str(raiz / "fuera" / o[2]), *o[3:]] if o[0] in ("subir", "bajar") else o for o in ordenes]
        guion, salida = Path(t, "guion"), Path(t, "salida")
        guion.write_text(json.dumps({"carpeta": str(b / "pozo"), "ordenes": en(b)}))
        subprocess.run([pruebas, "--exact", "motor::almacen::pruebas::piloto", "--ignored", "--quiet"], check=True, timeout=50, stdout=subprocess.DEVNULL,
                       env=os.environ | {"PUPITRE_GUION": str(guion), "PUPITRE_SALIDA": str(salida)})
        rust = iter(json.loads(salida.read_text().replace(str(b), str(a))))

        mentira = Mentira(a / "pozo")
        mentira.refresh(0), mentira.diario.clear()
        motor.libvirt.open = lambda _uri: mentira
        motor.CARPETA = str(a / "pozo")
        # Los 300 segundos de espera pasan en un momento.
        reloj = [0]
        motor.time = types.SimpleNamespace(monotonic=lambda: reloj[0], sleep=lambda n: reloj.__setitem__(0, reloj[0] + n * 100), time=time.time)
        m = Python(mentira)
        sin_repetir = lambda d: [x for n, x in enumerate(d) if x != "refrescar" or d[n - 1] != x]
        for o in en(a):
            if o[0] == "fallos":
                mentira.fallos = dict(o[1])
                continue
            habia = set(mentira.listVolumes())
            p, r = m.responder(o), next(rust)
            r["r"], p = igualar(r["r"]), igualar(p)
            de_python, de_rust = sin_repetir(mentira.diario), sin_repetir(r["diario"])
            if "mal" in p and o[0] in ("subir", "copiar_capa"):
                # Diferencia buscada: Python deja el disco a medias y Rust lo quita. Un disco que ya estaba no lo toca ninguno.
                nuevo = o[2] if o[0] == "copiar_capa" else o[1]
                assert nuevo in habia or nuevo not in r["nombres"], (caso, o, r)
                if nuevo not in habia and nuevo in mentira.listVolumes():
                    assert de_rust.pop() == f"borrar {nuevo}", (caso, o, de_rust)
                    m.borrar_disco(nuevo)
            if o[0] == "escribir":      # cada uno parte lo suyo a su manera, y Rust siempre cierra el flujo
                de_python, de_rust = ([x for x in d if x[:5] not in ("manda", "abort")] for d in (de_python, de_rust))
            if o[0] == "copiar_capa" and mentira.fallos.get("no_acaba_bajada"):
                de_python.pop(-2)       # si la lectura acaba mal, Rust ya no manda el último trozo, que está incompleto
            if o[0] == "espacio":
                (total, libre), (total_r, libre_r) = p.pop("bien"), r["r"].pop("bien")
                assert total == total_r and abs(libre - libre_r) < total / 10
            if o[0] in ("contenido",):
                assert p["bien"].pop("sello") and "/" in r["r"]["bien"].pop("sello")
            for x in (p, r["r"]):       # lo que ocupa cada archivo lo decide el sistema de archivos del momento
                for y in [x.get("bien")] + list((x.get("bien") or {}).values() if o[0] == "inventario" else ()):
                    if isinstance(y, dict):
                        y = y.get("medida", y)
                        y.pop("ocupado", None)
            assert p == r["r"], (caso, o, p, r["r"])
            assert de_python == de_rust, (caso, o, de_python, de_rust)
            if o[0] in ("bajar", "leer_tramo"):
                if "mal" in p and r["lecturas"][-1:] == ["abortar"] != mentira.lecturas[-1:]:
                    r["lecturas"].pop()
                # Rust baja el disco a tramos, con un flujo cada uno: basta con que el último acabe igual.
                de_un = slice(-1, None) if o[0] == "bajar" else slice(None)
                # Si ni siquiera se abre, Python no lo apunta.
                assert o[0] == "bajar" and not mentira.lecturas or mentira.lecturas[de_un] == r["lecturas"][de_un], (caso, o, mentira.lecturas, r["lecturas"])
            mentira.diario.clear(), mentira.lecturas.clear()
            assert sorted(mentira.listVolumes()) == sorted(r["nombres"]), (caso, o)
        assert next(rust, None) is None
        for sitio in ("pozo", "fuera"):
            for x in (a / sitio).iterdir():
                assert x.read_bytes().replace(bytes(a), bytes(b)) == (b / sitio / x.name).read_bytes(), (caso, x.name)
                if sitio == "pozo":
                    qemu_img("info", x)
        hechos = {o[1:3][1] if o[0] == "copiar_capa" else o[1]: o for o in en(b) if o[0] in ("subir", "copiar_capa")}
        for n, o in hechos.items():         # contenido y huecos de lo que ha salido bien
            x = b / "pozo" / n
            if x.exists() and caso in ("copiar", "por partes", "subir"):
                de = Path(o[2]) if o[0] == "subir" and n != "vdi-s1" else b / "pozo" / CAPA if n not in ("vdi-otro",) else b / "pozo" / "vdi-suelto"
                assert x.read_bytes() == de.read_bytes(), (caso, n)
                if n in ("vdi-s3", "vdi-<nueva>"):
                    assert x.stat().st_blocks * 512 < x.stat().st_size - MIB, (caso, n, "no ha dejado huecos")
    return caso


def con_mentira(pruebas):
    contexto = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(4, mp_context=contexto) as p:
        for f in as_completed([p.submit(comparar, c, pruebas) for c in CASOS]):
            f.result()


if __name__ == "__main__":
    {"libvirt": con_libvirt, "mentira": con_mentira}[sys.argv[1]](sys.argv[2])
