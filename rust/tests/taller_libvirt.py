"""La definición que hace `motor/taller.rs`, el firmware con logotipo y las miniaturas, frente a las del portal de Python.

Los dos encienden los mismos escritorios de una base de datos de verdad, sobre el mismo libvirt de mentira. Se compara cada llamada, el XML,
los puertos apuntados y lo que queda en el almacén."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import importlib.util
import io
import json
import lzma
import os
from pathlib import Path
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import xml.etree.ElementTree as ET

GRAFICAS = sorted(Path("/dev/dri").glob("renderD*"))
for k in list(os.environ):
    if k.startswith("VDI_"):
        del os.environ[k]
os.environ |= {"VDI_PUERTO_SPICE": "8195", "VDI_PUERTO_RDP": "8196"} | ({"VDI_GRAFICA": str(GRAFICAS[0])} if GRAFICAS else {})

import almacen_libvirt as discos
import maquinas_libvirt as maq
from almacen_libvirt import libvirt, motor
from maquinas_libvirt import AJENA, OCUPADO, bien, llano, mal
from PIL import Image, ImageChops, ImageStat
from pruebas.test_portal import Falso
from vdi import firmware, hardware, redes, web
from vdi.partes import equipos

A, B, C, OTRA = (f"0a0b0c0d-2222-4222-8333-00000000000{i}" for i in range(4))
motor.POZO = "vdi"


class Flujo:
    def __init__(self, mundo):
        self.m = mundo

    def recvAll(self, f, con):
        while True:
            try:
                self.m.hacer("recibir")
                if not (dato := self.dato.read(motor.TROZO)):
                    return
                f(self, dato, con)
            except BaseException:
                self.m.hacer("dejar")
                raise

    def finish(self):
        self.m.hacer("acabar")


class Una(maq.Una):
    def screenshot(self, st, *_):
        self.m.hacer("captura", self.u)
        st.dato = open(self.m.estado["foto"], "rb")

    def openGraphicsFD(self, *_):
        self.m.hacer("pantalla", self.u)
        a, b = socket.socketpair()
        a.sendall(Path(self.m.estado["vnc"]).read_bytes())
        a.shutdown(socket.SHUT_WR)
        self.m.abiertas.append(a)
        return b.detach()


class Mundo(maq.Mundo):
    abiertas = []

    def newStream(self, _):
        return Flujo(self) if "foto" in self.estado else self.pozo.newStream(0)

    def lookupByUUIDString(self, u):
        super().lookupByUUIDString(u)
        return Una(self, u)

    def listAllDomains(self, cuales=0):
        if cuales:
            return super().listAllDomains(cuales)
        self.hacer("todas")
        return [Una(self, u) for u in sorted(self.estado["maquinas"])]


class Real(motor.Motor):
    def __init__(self, abrir):
        super().__init__("vdi")
        self._conectar = abrir


# Lo que hay antes de cada caso

def fila(a, tabla, **x):
    a.hacer(f"INSERT INTO {tabla}({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())


def escritorio(a, i, uuid, **x):
    fila(a, "escritorios", **dict(id=i, nombre=f"Equipo <{i}> & Ñ", dueno=1, plantilla="p", uuid=uuid, volumen=f"vdi-{i}", ram=2048, cpu=2, red="internet", estado="arrancando", creado=0) | x)


def comun(a):
    a.crear_persona("ana", "Ana", "A", "docente", cifrada="externa$$")
    fila(a, "plantillas", id="p", nombre="P", volumen="vdi-plantilla-a", estado="lista", creado=0, nvram="vdi-plantilla-vars")
    fila(a, "plantillas", id="q", nombre="Q", volumen="vdi-plantilla-b", estado="lista", creado=0)
    for i, tipo, estado in (("i", "iso", "listo"), ("f", "disquete", "listo"), ("s", "iso", "subiendo"), ("w", "iso", "listo")):
        fila(a, "medios", id=i, nombre=i, tipo=tipo, volumen=f"vdi-1-medio-{i}", estado=estado, creado=0, tocado=0)
    for i in (1, 2, 3):
        fila(a, "redes", id=i, nombre=f"r{i}", clase="grupo", dueno=1, categoria="c", rango=f"10.9.{i}.0/24", dhcp=1, creado=0)
    a.ajustar("conmutador", 24001)


def conectar(a, i, *medios, tarjetas=()):
    for n, m in enumerate(medios):
        fila(a, "escritorio_medios", escritorio=i, medio=m, orden=n)
    for n, (r, mac) in enumerate(tarjetas):
        fila(a, "tarjetas", escritorio=i, red=r, orden=n + 1, numero=n + 10, mac=mac)


def variados(a):
    """Muchos escritorios al azar, con todo lo que cambia la definición."""
    azar, u = random.Random(11), lambda n: f"{n:08x}-3333-4222-8333-000000000000"
    a.ajustar("windows_cd", {"medio": "w"})
    fila(a, "examenes", id="x", titulo="X", autor_nombre="Ana", tipo="grupo", valor="g", nombre="g", empieza=0, minutos=9, permite='{"red":"practicas"}', al_acabar="nada", creado=0)
    fila(a, "examenes", id="y", titulo="Y", autor_nombre="Ana", tipo="grupo", valor="g", nombre="g", empieza=0, minutos=9, permite='{"red":"nada"}', al_acabar="nada", creado=0)
    if GRAFICAS:
        fila(a, "recursos", id="grafica", nombre="G", unidades=9, creado=0) if not a.uno("SELECT 1 FROM recursos WHERE id='grafica'") else None
    for n in range(CUANTOS):
        i, f = f"v{n}", azar.choice(["bios", "uefi", "segura"])
        escritorio(a, i, u(n), volumen=f"vdi-v{n % 3}", generacion=n + 1, ram=azar.choice([1024, 4096]), cpu=azar.randint(1, 8), red=azar.choice(["internet", "aislada"]), red_sitio=azar.randint(0, 2),
                   so=azar.choice(["", *hardware.SISTEMAS]), firmware=f, tpm=int(azar.random() < 0.3), nvram="" if f == "bios" else f"vdi-v{n}-vars", disco_bus=azar.choice(hardware.BUSES),
                   tarjeta_red=azar.choice(hardware.TARJETAS), video=azar.choice(hardware.VIDEOS), arranque=azar.choice(hardware.ARRANQUES), plantilla=azar.choice(["p", "q", "sin-plantilla"]),
                   disco2=azar.choice(["", f"vdi-v{n}-2"]), disco2_gb=azar.randint(1, 9), windows=azar.choice(["", "preparado"]),
                   visores=azar.choice(["", '{"programa":false,"navegador":true}', '{"rdp":true,"pantallas":3}']), limites=azar.choice(["", '{"bajada":10,"iops":0}']))
        conectar(a, i, *azar.sample(["i", "f", "s", "w"], azar.randint(0, 4)), tarjetas=[(r, azar.choice(["", "52:54:01:aa:bb:cc"])) for r in azar.sample([1, 2, 3], azar.randint(0, 3))])
        if azar.random() < 0.3:
            fila(a, "examen_puestos", examen=azar.choice("xy"), escritorio=i, persona=1, nombre="Ana", fin=9e9, fase=azar.choice(["dentro", "hecho"]))
        if GRAFICAS and azar.random() < 0.3 and a.uno("SELECT video FROM escritorios WHERE id=?", i)["video"] == "virtio":
            fila(a, "usa", escritorio=i, recurso="grafica")
    return [({}, ["encender", u(n), f"vdi-v{n % 3}"]) for n in range(CUANTOS)]


CUANTOS = 90


def huellas(varios):
    """El nombre que da Python a cada firmware y uno hecho por él. Y otro con el logotipo bien puesto y un octeto de más allá cambiado."""
    bmp, res = Path(hardware.LOGO).read_bytes(), {}
    for clase in ("uefi", "segura"):
        fd = Path(hardware.OVMF + hardware.FIRMWARE[clase][0]).read_bytes()
        nombre = hardware.Taller(types.SimpleNamespace(ruta_disco=lambda n: n)).firmware(clase, True)
        res[clase] = (nombre, varios.submit(firmware.con_logo, fd, bmp), fd, bmp)
    fd = res["uefi"][2]
    malo = importlib.util.module_from_spec(spec := importlib.util.spec_from_file_location("malo", firmware.__file__))
    spec.loader.exec_module(malo)
    _, p, t, libre, _ = firmware._buscar(firmware._abrir(fd)[0])

    def comprimir(y, *a, **k):
        y = bytearray(y)
        assert p + t + 5000 < libre
        y[p + t + 5000] ^= 1
        return lzma.compress(bytes(y), *a, **k)
    malo.lzma = types.SimpleNamespace(**vars(lzma) | {"compress": comprimir})
    malo.comprobar = lambda *_: None
    cambiado = varios.submit(malo.con_logo, fd, bmp)
    return {c: (n, x.result(), *resto) for c, (n, x, *resto) in res.items()}, cambiado.result()


def casos(fw, cambiado):
    """{caso: (preparar la base, archivos, máquinas que ya hay, [(fallos, orden)])}"""
    hechos = {fw[c][0]: fw[c][1] for c in fw}
    vars_ = Path(hardware.OVMF + "OVMF_VARS_4M.fd").read_bytes()
    enciende = lambda u, i: ["encender", u, f"vdi-{i}"]
    maquina = lambda n, loader: {"nombre": n, "xml": f"<domain><name>{n}</name><os><loader>{loader}</loader></os><devices/></domain>", "estado": [5, 0]}
    una = lambda **x: lambda a: escritorio(a, "a", A, **x)
    win = dict(so="win11", firmware="segura", tpm=1, nvram="vdi-a-vars", disco_bus="sata", tarjeta_red="e1000e", video="vga")
    viejo, usado = "base-uefi-uefi-0123456789abcdef.fd", "base-uefi-segura-0123456789abcdef.fd"

    def con_redes(a):
        escritorio(a, "a", A, red_sitio=1)
        escritorio(a, "b", B, red="aislada")
        conectar(a, "a", tarjetas=[(2, ""), (1, "52:54:01:01:02:03")])
        conectar(a, "b", tarjetas=[(1, "")])
        fila(a, "enchufes", puerto=20001, escritorio="otro", red=3, mac="x")
        fila(a, "enchufes", puerto=20007, escritorio="a", red=3, mac="x")
    dos = {
        "sencillo": (una(disco2="vdi-a-2", disco2_gb=3), {}, {}, [({}, enciende(A, "a")), ({}, ["forzar", A]), ({}, enciende(A, "a")), ({}, ["definir", OTRA])]),
        "nuevo": (una(firmware="uefi", nvram="vdi-a-vars", plantilla="q"), hechos, {}, [({}, enciende(A, "a")), ({}, ["forzar", A]), ({}, enciende(A, "a"))]),
        "de plantilla": (una(**win), hechos | {"vdi-plantilla-vars": vars_[:-4096] + b"\7" * 4096}, {},
                         [({"definir": [mal(1)]}, enciende(A, "a")), ({}, enciende(A, "a")), ({}, ["forzar", A]), ({}, enciende(A, "a"))]),
        "a medias": (una(**win), hechos | {"vdi-a-vars": bytes(len(vars_))}, {}, [({}, enciende(A, "a"))]),
        "ya estaba": (una(**win), hechos | {"vdi-a-vars": b"mio" + bytes(5000)}, {}, [({}, enciende(A, "a"))]),
        "redes": (con_redes, {}, {}, [({}, enciende(A, "a")), ({}, enciende(B, "b")), ({}, ["forzar", A]), ({"crear": [mal(1, OCUPADO)] * 2}, enciende(A, "a")), ({}, ["forzar", A]),
                                      ({"crear": [mal(1, OCUPADO)] * 3}, enciende(A, "a"))]),
        "renovar": (lambda a: None, hechos | {viejo: b"viejo", usado: b"usado", "base-debian": b"x", "vdi-uefi": b"x"}, {OTRA: maquina("otra", f"@/{usado}")}, [({}, ["renovar_firmware"])]),
        "variados": (variados, hechos, {}, None),
    }
    mal_hecho = bytearray(hechos[fw["uefi"][0]])
    mal_hecho[len(mal_hecho) // 2] ^= 1
    en_uso = {OTRA: maquina("otra", f"@/{fw['uefi'][0]}")}
    original = hardware.OVMF + hardware.FIRMWARE["uefi"][0]
    uefi = dict(firmware="uefi", nvram="vdi-a-vars")
    # Donde Rust se separa a propósito: (…, [(fallos, fallos del almacén, orden, respuesta)], archivos que tienen que seguir igual)
    solo = {
        # Python lo borraría, y con él la máquina que lo está usando.
        "roto y en uso": (una(**uefi), hechos | {fw["uefi"][0]: bytes(mal_hecho)}, en_uso, [({}, {}, ["firmware", "uefi"], original)], [fw["uefi"][0]]),
        "cambiado": (una(**uefi), hechos | {fw["uefi"][0]: cambiado}, en_uso, [({}, {}, ["firmware", "uefi"], original)], [fw["uefi"][0]]),
        "ilegible": (una(**uefi), hechos | {viejo: b"viejo"}, en_uso, [({}, {"corte_bajada": 0}, ["firmware", "uefi"], original), ({}, {"corte_bajada": 0}, ["renovar_firmware"], "corte al bajar"),
                                                                  ({}, {"no_acaba_bajada": 1}, ["firmware", "uefi"], original), ({"xml": [mal(38, "no se lee")]}, {}, ["renovar_firmware"], "no se lee")], [*hechos, viejo]),
        "nadie lo sabe": (una(**uefi), hechos | {fw["uefi"][0]: b"x" * 90}, en_uso, [({"todas": [mal(38)]}, {}, ["firmware", "uefi"], original)], [fw["uefi"][0]]),
        "sin sitio": (una(**uefi), {}, {}, [({}, {"lleno": 300_000}, ["firmware", "uefi"], original)], []),
        "sin sitio para variables": (una(**uefi), hechos, {}, [({}, {"lleno": 300_000}, enciende(A, "a"), "No space left"), ({}, {"corte_subida": 99}, enciende(A, "a"), "corte al subir"),
                                            ({}, {}, ["en_marcha"], [])], []),
        "ajenos": (lambda a: [escritorio(a, "a", A, disco2="otro-disco", disco2_gb=1), escritorio(a, "b", B, volumen="otro-b"), escritorio(a, "c", C, firmware="uefi", nvram="base-debian")], hechos, {},
                   [({}, {}, ["definir", x], "Volumen ajeno.") for x in (A, B, C)], []),
        "sin disco": (una(volumen="vdi-falta"), {}, {}, [({}, {}, ["encender", A, "vdi-falta"], "no está")], []),
        "sin conmutador": (lambda a: [con_redes(a), a.hacer("DELETE FROM ajustes WHERE clave='conmutador'")], {}, {}, [({}, {}, ["definir", A], "Las redes de prácticas no están preparadas.")], []),
        "sin puertos": (lambda a: [con_redes(a), a.hacer("DELETE FROM enchufes")] + [fila(a, "enchufes", puerto=p, escritorio="otro", red=3, mac="x") for p in range(20000, 27999)], {}, {},
                        [({}, {}, ["definir", A], "No quedan puertos para las redes de prácticas.")], []),
    }
    return dos, solo


def poner(raiz, preparar, archivos):
    """Base de datos y almacén de un caso. Devuelve el portal de Python y las órdenes si las decide la base."""
    p = raiz / "p"
    p.mkdir(parents=True)
    for n in ("vdi-plantilla-a", "vdi-plantilla-b"):
        shutil.copy(PLANTILLA, p / n)
    for n in ("a", "b", "c", "v0", "v1"):
        discos.qemu_img("create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", p / "vdi-plantilla-a", p / f"vdi-{n}")
    shutil.copy(PLANTILLA, p / "vdi-v2")        # sin nada debajo, diga lo que diga la plantilla
    for n, x in archivos.items():
        (p / n).write_bytes(x)
    portal = web.montar(raiz / "datos", Falso())[web.PORTAL]
    comun(portal.a)
    return portal, preparar(portal.a)


def en(vivas, raiz):
    return {"maquinas": json.loads(json.dumps(vivas).replace("@", str(raiz / "p")))}


def correr(pruebas, guion, raiz):
    g, s = raiz / "guion", raiz / "salida"
    g.write_text(json.dumps(guion))
    subprocess.run([pruebas, "--exact", "motor::pruebas::piloto", "--ignored", "--quiet"], check=True, timeout=50, stdout=subprocess.DEVNULL,
                   env=os.environ | {"PUPITRE_GUION": str(g), "PUPITRE_SALIDA": str(s), "VDI_PREFIJO": "vdi"})
    return maq.trocear(iter(json.loads(s.read_text())), guion)


def enchufes(base):
    with sqlite3.connect(base) as bd:
        return bd.execute("SELECT * FROM enchufes ORDER BY puerto").fetchall()


def archivos(p):
    return {x.name: x.read_bytes() for x in p.iterdir() if x.stat().st_size < 9 << 20 and x.read_bytes()[:4] != b"QFI\xfb"}


def con_mentira(pruebas):
    global PLANTILLA, OCUPADO_YA
    motor.log.disabled = hardware.log.disabled = True
    with tempfile.TemporaryDirectory(prefix="pupitre-taller-") as t, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ocupado:
        t = Path(t)
        for p in sorted(set(redes.PUERTOS) - {20001, 20007}):       # esos dos los apunta un caso
            with contextlib.suppress(OSError):
                ocupado.bind(("127.0.0.1", p))
                break
        PLANTILLA, OCUPADO_YA = t / "plantilla", ocupado.getsockname()[1]
        discos.qemu_img("create", "-q", "-f", "qcow2", PLANTILLA, "1M")
        varios = ThreadPoolExecutor(3)
        fw, cambiado = huellas(varios)
        dos, solo = casos(fw, cambiado)
        guion, python = [], {}
        for k, (preparar, dentro, vivas, ordenes) in dos.items():
            python[k] = poner(t / "y" / k, preparar, dentro)
            ordenes = ordenes or python[k][1]
            dos[k] = (*dos[k][:3], ordenes)
            poner(t / "r" / k, preparar, dentro)[0].a.db.close()
            guion.append({"carpeta": str(t / "r" / k / "p"), "base": str(t / "r" / k / "datos/portal.db"), "estado": en(vivas, t / "r" / k), "pasos": [{"fallos": f, "orden": o} for f, o in ordenes]})
        for k, (preparar, dentro, vivas, pasos, _) in solo.items():
            poner(t / "r" / k, preparar, dentro)[0].a.db.close()
            guion.append({"carpeta": str(t / "r" / k / "p"), "base": str(t / "r" / k / "datos/portal.db"), "estado": en(vivas, t / "r" / k), "pasos": [{"fallos": f, "discos": d, "orden": o} for f, d, o, _ in pasos]})
        # Hacer cada firmware cuesta segundos sin optimizar: van a la vez.
        aparte = {}
        for clase in fw:                    # los que hace Rust, para revisarlos con Python
            p = t / "r" / clase
            (p / "p").mkdir(parents=True)
            aparte[clase] = varios.submit(correr, pruebas, [{"carpeta": str(p / "p"), "estado": {"maquinas": {}}, "pasos": [{"fallos": {}, "orden": ["firmware", clase]}]}], p)
        nombres = [*dos, *solo]
        sitio = nombres.index("sin sitio")
        aparte["sin sitio"] = varios.submit(correr, pruebas, [guion.pop(sitio)], t / "r" / "sin sitio")
        rust = correr(pruebas, guion, t)
        rust.insert(sitio, aparte.pop("sin sitio").result()[0])
        rust = dict(zip(nombres, rust, strict=True))

        for k, (_, dentro, vivas, ordenes) in dos.items():
            comparar(k, python[k][0], t, vivas, ordenes, rust[k])
        for k, (_, dentro, _, pasos, siguen) in solo.items():
            for (*_, o, sale), r in zip(pasos, rust[k], strict=True):
                assert r["r"].get("bien") == sale or isinstance(sale, str) and sale in r["r"].get("mal", ""), (k, o, sale, r)
            hay = archivos(t / "r" / k / "p")
            for n in siguen:
                assert hay[n] == dentro[n], (k, n)
            if k.startswith("sin sitio"):
                assert not [n for n in hay if n not in dentro], (k, list(hay))
            if "puertos" in k or "conmutador" in k:
                assert ("otro" if "puertos" in k else "a") in {x[1] for x in enchufes(t / "r" / k / "datos/portal.db")}
        for clase, (nombre, _, fd, bmp) in fw.items():
            p = t / "r" / clase / "p" / nombre
            assert aparte[clase].result()[0][0]["r"] == {"bien": str(p)}, aparte[clase].result()
            firmware.comprobar(fd, p.read_bytes(), bmp)


def comparar(k, portal, t, vivas, ordenes, rust):
    y, r_ = t / "y" / k, t / "r" / k
    motor.CARPETA = equipos.CARPETA = str(y / "p")
    w = Mundo(en(vivas, y), discos.Mentira(y / "p"))
    w.pozo.refresh(0), w.pozo.diario.clear()
    motor.time = types.SimpleNamespace(monotonic=lambda: w.ms / 1000, sleep=w.dormir, time_ns=lambda: 0, time=time.time)
    m = Real(w.abrir)
    # El portal se ha montado con otro motor: cada parte guarda el suyo.
    for x in portal.partes:
        x.m = m
        if x.__class__.__module__.endswith(("equipos", "examen", "recursos")):
            if hasattr(x, "t"):
                x.t = hardware.Taller(m)
            if hasattr(x, "cargar"):
                x.cargar()
    m.adornos = [x.dominio for x in portal.partes]
    taller = next(x.t for x in portal.partes if isinstance(x, equipos.Modulo))
    m.c
    ultimos, sin_arrancar = {}, set()
    for (fallos, o), r in zip(ordenes, rust, strict=True):
        w.ms, w.fallos = 0, json.loads(json.dumps(fallos))
        w.diario.clear(), w.pozo.diario.clear()
        try:
            e = portal.a.uno("SELECT * FROM escritorios WHERE uuid=?", o[1]) if len(o) > 1 else None
            if o[0] == "encender":
                m.encender(e)
            elif o[0] == "renovar_firmware":
                taller.renovar_firmware()
            elif o[0] == "definir":
                m.definicion(e)
            else:
                getattr(m, o[0])(o[1])
            p = {"bien": None}
        except libvirt.libvirtError as err:
            p = {"codigo": err.get_error_code(), "mal": str(err)}
        except Exception as err:
            p = {"mal": str(err)}
        a_python = lambda x: json.loads(json.dumps(x, ensure_ascii=False).replace(str(r_), str(y)))
        r = a_python(r)
        if r["r"].get("en_uso") is False:
            del r["r"]["en_uso"]          # Rust dice además si el fallo era un disco cogido; Python no
        if o[0] == "encender":
            (sin_arrancar.add if "mal" in p else sin_arrancar.discard)(e["id"])
        donde = (k, o, fallos)
        assert o[0] == "definir" and "mal" in p and "mal" in r["r"] or p == r["r"], (*donde, p, r["r"])
        if o[0] != "definir":
            quieto = lambda d: [[y, sin_puertos(x) if y == "crear" else x] for y, x in llano(d) if y not in ("todas", "xml")]
            if "definir" in fallos:
                assert w.diario.pop() == ["buscar", o[1]], donde     # Python vuelve a mirar aunque aún no haya pedido nada
            assert len(w.diario) and quieto(w.diario) == quieto(r["diario"]), (*donde, distinto(quieto(w.diario), quieto(r["diario"])))
        for x in r["diario"]:
            if x[0] == "crear":
                ultimos[e["id"]] = set(zip([y.find("mac").get("address") for y in ET.fromstring(x[1]).iter("interface") if y.get("type") == "udp"], map(int, puertos(x[1]))))
        if "crear" in fallos:       # Rust no repite los puertos que acaban de fallar, aunque ahora parezcan libres
            intentos = [set(puertos(x[1])) for x in r["diario"] if x[0] == "crear"]
            assert len(intentos) == 3 and all(len(x) == 2 for x in intentos) and not intentos[0] & intentos[1] and not intentos[1] & intentos[2], intentos
        # Cada uno escribe los archivos a su manera; lo que crean y borran es lo mismo.
        crea = lambda d: [x for x in d if x.startswith(("crear", "borrar"))]
        assert crea(w.pozo.diario) == crea(r["discos"]), (*donde, crea(w.pozo.diario), crea(r["discos"]))
        assert sorted(w.estado["maquinas"]) == r["vivas"], donde
    # Los puertos dependen de qué tenga abierto el servidor en ese momento. Tienen que ser los que lleva la última definición.
    suyos, nuestros = (enchufes(x / "datos/portal.db") for x in (y, r_))
    # Si el encendido falla, Python deja apuntados los puertos que había cogido; Rust deshace el intento entero.
    sobran = sin_arrancar - {x[1] for x in nuestros}
    assert sorted(x[1:] for x in suyos if x[1] not in sobran) == sorted(x[1:] for x in nuestros), k
    assert OCUPADO_YA not in {x[0] for x in nuestros} and all(20000 <= x[0] < 28000 for x in nuestros), nuestros
    for i, l in ultimos.items():
        assert l == {(mac, p) for p, e, _, mac in nuestros if e == i}, (k, i, l, nuestros)
    assert k not in ("redes", "variados") or len(nuestros) > 3
    a, b = archivos(y / "p"), archivos(r_ / "p")
    assert a.keys() == b.keys() and all(a[n] == b[n] for n in a), (k, sorted(a), sorted(b), [n for n in a if a[n] != b.get(n)])
    portal.a.db.close()


def puertos(xml):
    return [x.get("port") for x in ET.fromstring(xml).iter("local")]


def sin_puertos(xml):
    for p in puertos(xml):
        xml = xml.replace(f'port="{p}"', "")
    return xml


def distinto(a, b):
    """Solo el sitio en que se separan."""
    a, b = next(((str(x), str(y)) for x, y in zip(a, b) if x != y), (str(a), str(b)))
    n = max(len(os.path.commonprefix([a, b])) - 60, 0)
    return a[n:n + 300], b[n:n + 300]


# Miniaturas

def vnc(an, al, dato):
    """Lo que manda el servidor, seguido: el orden no depende de lo que conteste quien mira."""
    n = lambda k, v: v.to_bytes(k)
    return (b"RFB 003.008\n\1\1" + bytes(4) + n(2, an) + n(2, al) + bytes(16) + n(4, 3) + b"uno" + b"\0\0" + n(2, 1) + bytes(4) + n(2, an) + n(2, al) + bytes(4) + dato)


def dibujo(an, al):
    img = Image.linear_gradient("L").resize((an, al))
    return Image.merge("RGB", (img, img.transpose(Image.Transpose.ROTATE_180), Image.new("L", (an, al), 90)))


def con_miniaturas(pruebas):
    with tempfile.TemporaryDirectory(prefix="pupitre-fotos-") as t:
        t = Path(t)
        medidas = [(640, 480), (1920, 1080), (1080, 1920), (300, 200), (560, 560), (561, 560), (5000, 3), (3, 2000), (1366, 768), (1, 1), (1279, 1023), (7680, 4320)]
        ppm = lambda img: b"P6\n%d %d\n255\n" % img.size + img.tobytes()
        entera = ppm(dibujo(640, 480))
        png = io.BytesIO()
        dibujo(800, 600).save(png, "PNG")
        chica = dibujo(200, 100)
        crudo = vnc(200, 100, chica.convert("RGBA").tobytes("raw", "BGRA"))
        estado = {"maquinas": {A: {"nombre": "vdi-a-g1", "xml": "<domain/>", "estado": [1, 1]}, OTRA: {"nombre": "otra", "xml": "<domain/>", "estado": [1, 1]}}}
        buenas = {f"{an}x{al}": (ppm(dibujo(an, al)), {}, b"") for an, al in medidas} | {"png": (png.getvalue(), {}, b"")}
        buenas |= {f"3d {n}": (entera, f, crudo) for n, f in enumerate([{"captura": [mal(1)]}, {"recibir": [None, mal(1)]}, {"acabar": [mal(1)]}])}
        rotas = {"vacía": (b"", {}, b""), "texto": (b"hola", {}, b""), "corta": (entera[:-9], {}, b""), "sin fin": (entera[:9], {}, b""), "enorme": (b"P6\n65000 65000\n255\nabc", {}, b""),
                 "jpeg": (Path(__file__).read_bytes(), {}, b""), "vnc roto": (entera, {"captura": [mal(1)]}, crudo[:-2000] + b"x"), "sin pantalla": (entera, {"captura": [mal(1)], "pantalla": [mal(9, "no hay")]}, crudo)}
        demasiado = t / "demasiado"
        demasiado.write_bytes(b"P6\n7680 4320\n255\n")
        os.truncate(demasiado, 7680 * 4320 * 3 + 9 * motor.TROZO)
        guion = []
        for n, (k, (foto, fallos, pantalla)) in enumerate((buenas | rotas).items()):
            (t / f"foto{n}").write_bytes(foto), (t / f"vnc{n}").write_bytes(pantalla)
            guion.append({"carpeta": str(t), "estado": estado | {"foto": str(t / f"foto{n}"), "vnc": str(t / f"vnc{n}")}, "pasos": [{"fallos": fallos, "orden": ["miniatura", A, str(t / f"sale{n}")]}]})
        guion.append({"carpeta": str(t), "estado": estado | {"foto": str(demasiado)}, "pasos": [{"fallos": {}, "orden": ["miniatura", A]}, {"fallos": {}, "orden": ["miniatura", B]}, {"fallos": {}, "orden": ["miniatura", OTRA]},
                                                                                             {"fallos": {"buscar": [mal(38, "cortada")]}, "orden": ["miniatura", A]}]})
        # La de 8K cuesta segundos sin optimizar: va aparte.
        grande = len(medidas) - 1
        (t / "aparte").mkdir()
        otro = ThreadPoolExecutor(1).submit(correr, pruebas, [guion[grande]], t / "aparte")
        rust = correr(pruebas, guion[:grande] + guion[grande + 1:], t)
        rust.insert(grande, otro.result()[0])
        for n, k in enumerate(buenas | rotas):
            w = Mundo(guion[n]["estado"], None)
            w.fallos = json.loads(json.dumps(guion[n]["pasos"][0]["fallos"]))
            m, r = Real(w.abrir), rust[n][0]
            m.c, w.diario.clear()
            try:
                suya = m.miniatura(A)
            except Exception:
                suya = None
            assert (suya is None) == (k in rotas) and (r["r"] == {"bien": True}) == (k in buenas), (k, r)
            if k in rotas:
                assert "mal" in r["r"] and not (t / f"sale{n}").exists(), (k, r)
                continue
            assert w.diario == [x for x in r["diario"] if x[0] != "dejar"] or k.startswith("3d"), (k, w.diario, r["diario"])
            a, b = Image.open(io.BytesIO(suya)), Image.open(t / f"sale{n}")
            assert b.format == "JPEG" and a.size == b.size and max(b.size) <= 560, (k, a.size, b.size)
            lejos = max(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean)
            assert lejos < 3, (k, lejos)
        ultimas = [x["r"] for x in rust[-1]]
        assert "demasiado grande" in ultimas[0]["mal"] and ultimas[1] == {"bien": None} and ultimas[2] == {"en_uso": False, "mal": AJENA} and ultimas[3] == {"codigo": 38, "mal": "cortada"}, ultimas


if __name__ == "__main__":
    {"definir": con_mentira, "miniaturas": con_miniaturas}[sys.argv[1]](sys.argv[2])
