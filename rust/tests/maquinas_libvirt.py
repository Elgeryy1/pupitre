"""Las máquinas de `motor/maquinas.rs` y `motor/agente.rs` frente a las de `vdi/motor.py`, con las mismas órdenes.

`libvirt BINARIO` usa solo `test:///default`, en la memoria de cada proceso. `mentira PRUEBAS` pone a los dos sobre el mismo libvirt de
mentira y compara cada llamada, con su XML y sus esperas: aquel controlador no tiene agente, TPM ni copias."""
import base64
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types
import xml.etree.ElementTree as ET

import almacen_libvirt as discos      # deja `libvirt.open` atado al controlador de pruebas
from almacen_libvirt import libvirt, motor
from solo_base import ps_de_la_entrada, sh_de_la_entrada
from vdi import windows

A, B, OTRA, NADIE = (f"0a0b0c0d-1111-4222-8333-00000000000{i}" for i in range(4))
DE_FABRICA = "6695eb01-f6a4-8304-79aa-97f2502e193f"
AJENA = "Esa máquina no es de este portal."


class Python(motor.Motor):
    """El motor de verdad con otra conexión. El XML lo pone cada orden."""
    def __init__(self, abrir):
        super().__init__("vdi")
        self.abrir, self.xmls = abrir, []

    def _conectar(self):
        c = self.abrir()
        c.domainEventRegisterAny(None, libvirt.VIR_DOMAIN_EVENT_ID_LIFECYCLE, self._aviso, None)
        return c

    def definicion(self, e):
        return ET.fromstring(self.xmls.pop(0) if len(self.xmls) > 1 else self.xmls[0])

    def una(self, o):
        op, a = o[0], o[1:]
        if op == "encender":
            self.xmls = list(a[2:])
            return super().encender({"uuid": a[0], "id": "x"})
        if op == "aviso":
            return self._aviso(None, types.SimpleNamespace(UUIDString=lambda: a[0], name=lambda: a[1]), a[2], a[3], None)
        if op == "apagar":
            self.apagar(*a)     # devuelve el 0 de libvirt, que nadie mira
            return None
        if op in ("en_marcha", "congeladas"):
            return sorted(getattr(self, op)())
        if op == "xml":
            d = self.dominio(a[0])
            return d and d.XMLDesc(0)
        if op == "esperar_final":
            fin = time.monotonic() + 5
            while self.final(a[0]) is None and time.monotonic() < fin:
                time.sleep(0.005)
            return self.final(a[0])
        if op == "orden":
            r = self.orden(a[0], a[2], a[3:], a[1])
            return r and [r[0], r[1].decode(errors="replace")]
        if op == "desenchufar":
            from vdi.partes.examen import enchufar
            return enchufar(self, a[0], a[1:])
        if op == "pantalla":
            fd = self.pantalla(a[0])
            if fd is not None:
                os.close(fd)
            return fd is not None
        if op == "copia_viva":
            quedan = [a[2] if len(a) > 2 else -1]

            def cortar():
                quedan[0] -= 1
                if quedan[0] == 0:
                    raise RuntimeError("se ha cortado")
            return self.copia_viva(a[0], a[1], cortar)
        if op == "soltar_copias":
            return self.soltar_copias(a)
        if op == "vaciar_windows":
            from vdi import windows
            return windows.vaciar_huecos(self, *a)
        if op in ("tecla", "marca", "generalizar"):
            from vdi import windows
            return getattr(windows, op)(self, *a)
        if op == "sin_identidad":
            return self.limpiar_identidad(*a)
        if op == "olvidar_tpm":
            from vdi.hardware import Taller
            return Taller(self).olvidar_tpm(*a)
        return getattr(self, op)(*a)

    def responder(self, o):
        try:
            return {"bien": self.una(o)}
        except libvirt.libvirtError as err:
            return {"codigo": err.get_error_code(), "mal": str(err)}
        except Exception as err:
            return {"mal": str(err)}


def llano(x):
    """El XML y el JSON se comparan por lo que dicen, no por cómo están escritos."""
    if isinstance(x, dict):
        return {k: llano(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [llano(v) for v in x]
    if isinstance(x, str) and x.startswith("<"):
        return ET.canonicalize(x, strip_text=True)
    if isinstance(x, str) and x.startswith("{"):
        with contextlib.suppress(ValueError):
            return json.loads(x)
    return x


def igual(o, p, r):
    p, r = (discos.igualar(llano(x)) for x in (p, r))
    if o[0] == "orden" and "mal" in p and not p.get("codigo"):       # lo que haya dicho el agente no vale: el texto es de cada lenguaje
        return "mal" in r and not r.get("codigo")
    return p == r


def como_python(x):
    """Rust manda los guiones por la entrada: se comprueba y se ponen como los pide Python, en los argumentos."""
    if x[0] != "agente":
        return x
    o = llano(x[1][0])
    if not isinstance(o, dict) or o.get("execute") != "guest-exec" or o["arguments"]["path"] not in ("/bin/sh", windows.CONSOLA):
        return x
    a = o["arguments"]
    if a["path"] == "/bin/sh":
        guion, datos = sh_de_la_entrada(a["arg"], a["input-data"])
        arg = ["-c", guion]
    else:
        guion, datos = ps_de_la_entrada(a["arg"], a["input-data"])
        arg = ["-NoProfile", "-NonInteractive", "-Command", guion]
    assert not datos, datos
    return [x[0], [{**o, "arguments": {"path": a["path"], "arg": arg, "capture-output": True}}, *x[1][1:]]]


# Con el controlador de pruebas de libvirt

def definicion(uuid, nombre="vdi-a-g1", disco="/default-pool/vdi-a", mas=""):
    return (f"<domain type='test'><name>{nombre}</name><uuid>{uuid}</uuid><memory unit='MiB'>8</memory><os><type>hvm</type></os><devices>"
            f"<disk type='file' device='disk'><source file='{disco}'/><target dev='vda' bus='virtio'/></disk>"
            f"<disk type='file' device='cdrom'><source file='/default-pool/vdi-medio-{uuid}'/><target dev='sda' bus='sata'/><readonly/></disk>"
            f"<disk type='file' device='disk'><source file='/otro/sitio/vdi-a'/><target dev='vdb' bus='virtio'/></disk>{mas}</devices></domain>")


RED = "<interface type='network'><mac address='52:54:00:0a:0b:0c'/><source network='default'/><model type='virtio'/></interface>"
SOBRE = ("apagar", "forzar", "reiniciar", "reset", "seguir", "xml", "listo", "vaciar_huecos", "pantalla", "soltar_copias", "final")


def ordenes_libvirt():
    una, dos = definicion(A, mas=RED), definicion(B, "vdi-b-g3", "/default-pool/vdi-b", "<graphics type='vnc' port='5999'/>")
    o = [["en_marcha"], ["congeladas"], ["discos_en_marcha"], ["encender", A, "vdi-a", una], ["encender", A, "vdi-a", una], ["encender", B, "vdi-b", dos], ["en_marcha"], ["discos_en_marcha"],
         ["congeladas"], ["final", A], ["xml", A], ["listo", A], ["orden", A, 5, "/bin/true"], ["vaciar_huecos", A], ["sin_identidad", A], ["pantalla", A], ["seguir", A], ["reset", A], ["en_marcha"],
         ["apagar", A], ["esperar_final", A], ["en_marcha"], ["final", B], ["encender", A, "vdi-a", una], ["en_marcha"], ["forzar", A], ["esperar_final", A], ["forzar", A],
         ["encender", A, "vdi-a", una], ["reiniciar", A], ["en_marcha"], ["soltar_copias", A, NADIE, B], ["forzar", B], ["esperar_final", B], ["discos_en_marcha"],
         ["encender", B, "vdi-b", dos.replace("vdi-b-g3", "vdi-a-g1")], ["encender", B, "vdi-b", dos.replace("'test'", "'kvm'")], ["en_marcha"], ["final", B]]
    for u in (NADIE, "", "no-es-un-uuid", A + "0", A.upper(), A.replace("-", "")):
        o += [[op, u] for op in SOBRE]
    return o + [["olvidar_tpm", NADIE], ["en_marcha"], ["preparar"], ["quitar_filtros"], ["en_marcha"]]


def con_libvirt(binario):
    motor.POZO, motor.CARPETA = "default-pool", "/default-pool"
    motor.girar()
    m, ordenes = Python(discos.abrir_prueba), ordenes_libvirt()
    una, foto = definicion(OTRA, "vdi-c-g1"), str(Path(tempfile.mkdtemp(prefix="pupitre-foto-"), "foto"))
    # Python no mira de quién es la máquina. Aquí no se le pide nada a la de fábrica, que se llama «test».
    ajenas = [[op, DE_FABRICA] for op in ("apagar", "forzar", "reiniciar", "reset", "seguir", "xml", "pantalla", "vaciar_huecos")] + [["encender", DE_FABRICA, "vdi-a", definicion(DE_FABRICA)]]
    solo = [["listo", DE_FABRICA], ["soltar_copias", DE_FABRICA], ["olvidar_tpm", DE_FABRICA], ["olvidar_tpm", "'/><x>"], ["encender", OTRA, "vdi-a", definicion(OTRA, "vdi2-c-g1")],
            ["encender", OTRA, "vdi-a", definicion(A)], ["encender", OTRA, "vdi-otro", una], ["encender", OTRA, "vdi-a", "<domain>"], ["sin_identidad", A], ["en_marcha"], ["miniatura", DE_FABRICA], ["miniatura", OTRA], ["encender", A, "vdi-a", definicion(A)], ["miniatura", A, foto]]
    todas = ordenes + ajenas + solo
    sale = subprocess.run([binario, "motor", "maquinas"], input="".join(json.dumps(o) + "\n" for o in todas), stdout=subprocess.PIPE, text=True, timeout=50, check=True)
    lineas = [json.loads(x) for x in sale.stdout.splitlines()]
    assert len(lineas) == len(todas)
    for o, r in zip(ordenes, lineas):
        p, fin = m.responder(o), time.monotonic() + 5
        while o[0] == "final" and not igual(o, p, r) and time.monotonic() < fin:      # a Python le llega el aviso de arranque por otro hilo
            time.sleep(0.005)
            p = m.responder(o)
        if o[0] in ("preparar", "quitar_filtros"):       # no tiene filtros, y cada biblioteca los pide con otra función
            assert p.pop("mal").replace("NumOf", "List") == r.pop("mal")
        assert igual(o, p, r), (o, p, r)
    r = lineas[len(ordenes):]
    for o, x in zip(ajenas, r):
        assert x == {"en_uso": False, "mal": AJENA}, (o, x)
    r = r[len(ajenas):]
    assert r[0] == {"bien": False} and r[1] == {"bien": None} and r[2]["mal"] == "La máquina sigue en marcha." and "mal" in r[3], r
    assert r[4]["mal"] == r[5]["mal"] == "La definición no es de este escritorio." and "no lleva el disco" in r[6]["mal"], r
    assert "mal" in r[7] and r[8]["mal"] == "el escritorio no responde" and DE_FABRICA in r[9]["bien"] and OTRA not in r[9]["bien"], r
    # Este controlador manda siempre el mismo PNG.
    m.responder(["encender", A, "vdi-a", definicion(A)])
    assert r[10] == {"en_uso": False, "mal": AJENA} and r[11] == {"bien": None} and r[13] == {"bien": True}, r
    from PIL import Image
    import io
    with open(foto, "rb") as f:
        assert Image.open(f).size == Image.open(io.BytesIO(m.miniatura(A))).size
    shutil.rmtree(Path(foto).parent)


# Con el libvirt de mentira. El de Rust está en `motor/pruebas.rs` y tiene que apuntar lo mismo.

def error(codigo, texto):
    e = libvirt.libvirtError(texto)
    e.err = (codigo, 0, texto, 2, None, None, None, 0, 0)
    return e


class Mundo:
    """Hace de conexión."""
    def __init__(self, estado, pozo):
        self.estado, self.fallos, self.diario, self.ms, self.pozo = estado, {}, [], 0, pozo

    def hacer(self, que, con=None, normal=None, efecto=lambda: None):
        if que not in ("viva", "estado"):
            self.diario.append([que, con])
        toca = (self.fallos.get(que) or [None]).pop(0) or {}
        if "nada" not in toca and ("mal" not in toca or toca.get("hace")):
            efecto()
        if "mal" in toca:
            raise error(*toca["mal"])
        return toca.get("bien", normal)

    def abrir(self):
        self.hacer("abrir")
        return self

    def domainEventRegisterAny(self, *_):
        pass

    def isAlive(self):
        return self.hacer("viva", normal=True)

    def getLibVersion(self):
        return 1

    def lookupByUUIDString(self, u):
        self.hacer("buscar", u)
        if u not in self.estado["maquinas"]:
            raise error(libvirt.VIR_ERR_NO_DOMAIN, "no está")
        return Una(self, u)

    def listAllDomains(self, cuales):
        en_pausa = cuales == libvirt.VIR_CONNECT_LIST_DOMAINS_PAUSED
        assert en_pausa or cuales == libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE
        self.hacer("lista", en_pausa)
        return [Una(self, u) for u, x in sorted(self.estado["maquinas"].items()) if not en_pausa or x["estado"][0] == 3]

    def _nueva(self, que, xml, estado):
        x = ET.fromstring(xml)
        u = x.findtext("uuid")
        self.hacer(que, xml, efecto=lambda: self.estado["maquinas"].__setitem__(u, {"nombre": x.findtext("name"), "xml": xml, "estado": estado}))
        return Una(self, u)

    def createXML(self, xml, _):
        return self._nueva("crear", xml, [1, 1])

    def defineXML(self, xml):
        return self._nueva("definir", xml, [5, 0])

    def _recursos(self, de):
        return [Pieza(self, de, n) for n in sorted(self.estado[de])]

    def _definir(self, de, que, xml):
        n = ET.fromstring(xml).findtext("name")
        self.hacer(que, xml, efecto=lambda: self.estado[de].__setitem__(n, False))
        return Pieza(self, de, n)

    def listAllStoragePools(self):
        return self._recursos("almacenes")

    def storagePoolDefineXML(self, xml):
        return self._definir("almacenes", "definir almacén", xml)

    def storagePoolLookupByName(self, n):
        return self.pozo or Pieza(self, "almacenes", n)

    def listAllNetworks(self):
        return self._recursos("redes")

    def networkDefineXML(self, xml):
        return self._definir("redes", "definir red", xml)

    def networkLookupByName(self, n):
        return Pieza(self, "redes", n)

    def listNWFilters(self):
        return sorted(self.estado["filtros"])

    def nwfilterDefineXML(self, xml):
        self.hacer("definir filtro", xml, efecto=lambda: self.estado["filtros"].__setitem__(ET.fromstring(xml).get("name"), True))

    def nwfilterLookupByName(self, n):
        return types.SimpleNamespace(undefine=lambda: self.hacer("quitar filtro", n))

    def dormir(self, s):
        ms = round(s * 1000)
        self.ms += ms
        self.diario.append(["dormir", ms])


class Pieza:
    def __init__(self, m, de, n):
        self.m, self.de, self.n = m, de, n
        self.name, self.isActive = lambda: n, lambda: m.estado[de][n]
        self.build, self.create = lambda: m.hacer("construir", n), lambda: m.hacer("iniciar", n)

    def setAutostart(self, si):
        assert si == 1
        self.m.hacer("siempre", self.n)


class Una:
    def __init__(self, m, u):
        self.m, self.u, self.x = m, u, m.estado["maquinas"].get(u, {})
        simple = lambda que: lambda: m.hacer(que, u)
        quitar = lambda que: m.hacer(que, u, efecto=lambda: m.estado["maquinas"].pop(u, None))
        self.UUIDString, self.name = lambda: u, lambda: self.x["nombre"]
        self.XMLDesc = lambda *_: m.hacer("xml", u, self.x["xml"])
        self.state = lambda: m.hacer("estado", normal=self.x["estado"])
        self.resume, self.fsThaw, self.abortJob = simple("reanudar"), simple("descongelar"), simple("abortar")
        self.setTime = lambda t: m.hacer("hora", [t["seconds"], t["nseconds"]])
        self.shutdownFlags = lambda modo: m.hacer("apagar", modo)
        self.reboot, self.reset = lambda _: m.hacer("reiniciar", u), lambda _: m.hacer("reset", u)
        self.sendKey = lambda juego, ms, teclas, n, _: m.hacer("tecla", [teclas[0], ms])
        self.destroy = lambda: quitar("destruir")
        self.destroyFlags = lambda modo: quitar({libvirt.VIR_DOMAIN_DESTROY_GRACEFUL: "destruir con cuidado"}[modo])
        self.undefineFlags = lambda modo: quitar({libvirt.VIR_DOMAIN_UNDEFINE_TPM: "olvidar"}[modo])
        self.agentSetResponseTimeout = lambda s, _: m.hacer("tope", s)
        self.fsFreeze = lambda: m.hacer("congelar", u, 2)

    def updateDeviceFlags(self, xml, modo):
        assert modo == libvirt.VIR_DOMAIN_AFFECT_LIVE
        self.m.hacer("cambiar", xml)

    def backupBegin(self, xml, punto, modo):
        assert punto is None and modo == libvirt.VIR_DOMAIN_BACKUP_BEGIN_REUSE_EXTERNAL
        self.m.hacer("copiar", xml)

    def jobStats(self, modo=0):
        if modo == libvirt.VIR_DOMAIN_JOB_STATS_COMPLETED:
            return {"success": self.m.hacer("copia bien", self.u, True)}
        return {"type": self.m.hacer("ocupada", self.u, 0)}

    def openGraphicsFD(self, indice, modo):
        assert (indice, modo) == (0, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)
        self.m.hacer("pantalla", self.u)
        return os.open("/dev/null", os.O_RDONLY)


def agente(d, orden, segundos, modo):
    assert modo == 0
    r = d.m.hacer("agente", [orden, segundos], "{}")
    return r if isinstance(r, str) else json.dumps(r)


mal = lambda codigo, texto="mentira", **k: {"mal": [codigo, texto], **k}
bien = lambda x: {"bien": x}
dice = lambda **x: bien({"return": {k.replace("_", "-"): v for k, v in x.items()}})
PID, B64 = dice(pid=7), {"listo": "bGlzdG8K", "no": "bm8K"}
acaba = lambda cod=0, sale="": dice(exited=True, exitcode=cod, out_data=sale)
OPERACION, INTERNO, CORTADA = libvirt.VIR_ERR_OPERATION_INVALID, libvirt.VIR_ERR_INTERNAL_ERROR, libvirt.VIR_ERR_RPC
OCUPADO = "bind(AF_INET): Address already in use"


def maquinas(carpeta):
    red = RED.replace("</interface>", "{}</interface>").format
    practica = "<interface type='udp'><mac address='52:54:01:0a:0b:0c'/><source address='127.0.0.1' port='1'/></interface>"
    una = lambda u, n, mas="", estado=(1, 1): {"nombre": n, "xml": definicion(u, n, f"{carpeta}/vdi-&lt;{n}&gt;", mas), "estado": list(estado)}
    return {A: una(A, "vdi-a-g1", red("") + practica + red("<link state='down'/>") + red("<link state='up'/>")), B: una(B, "vdi-b-g3", practica, (3, 5)),
            OTRA: una(OTRA, "otra", "", (3, 1))}


ABRE, CIERRA = bien({"return": 4}), bien({"return": {}})
leido = lambda texto: dice(buf_b64=base64.b64encode(texto.encode()).decode())
MARCA = '{"version":1,"disco":true,"remoto":true,"usuario":"Profe Ñ"}'
SIN_AGENTE = "Este Windows no contesta. Comprueba que está preparado y que ha terminado de arrancar."


def casos(carpeta):
    """{caso: [(fallos, orden)]} para los dos y {caso: [(fallos, orden, resultado, llamadas)]} para lo que en Rust es distinto a propósito."""
    todas = lambda u: [({}, [op, u]) for op in SOBRE if op != "listo"]
    nueva, otra = definicion(NADIE, "vdi-n-g1"), definicion(NADIE, "vdi-n-g2")
    enciende = ["encender", NADIE, "vdi-a", nueva, otra, nueva]
    listo = ["listo", A]
    copia = ["copia_viva", "vdi-<vdi-a-g1>", "vdi-copia&"]
    dos = {
        "estado": [({}, ["en_marcha"]), ({}, ["congeladas"]), ({"estado": [mal(42)]}, ["congeladas"]), ({}, ["discos_en_marcha"]), ({"xml": [mal(42)]}, ["discos_en_marcha"]),
                   ({"lista": [mal(CORTADA)]}, ["en_marcha"]), ({"lista": [mal(CORTADA)]}, ["congeladas"]), ({"lista": [mal(CORTADA)]}, ["discos_en_marcha"])],
        "una": todas(B) + [({}, ["en_marcha"])], "ninguna": todas(NADIE),
        "roto": [({"buscar": [mal(8, "uuid")]}, [op, "no-uuid"]) for op in SOBRE if op != "soltar_copias"],
        "cortada": [({"viva": [bien(False)]}, ["en_marcha"]), ({"viva": [mal(CORTADA)]}, ["en_marcha"]), ({"viva": [bien(False)], "abrir": [mal(CORTADA, "no abre")]}, ["en_marcha"]), ({"viva": [bien(False)]}, ["en_marcha"]),
                    ({"buscar": [mal(CORTADA)]}, ["forzar", A]), ({"buscar": [None, mal(CORTADA)]}, ["forzar", A])],
        "encender": [({}, ["encender", A, "vdi-a", nueva]), ({}, enciende), ({}, enciende), ({}, ["forzar", NADIE]), ({"crear": [mal(INTERNO)]}, enciende), ({"crear": [mal(INTERNO, hace=1)]}, enciende),
                     ({}, ["forzar", NADIE]), ({"crear": [mal(INTERNO, OCUPADO)]}, enciende), ({}, ["forzar", NADIE]), ({"crear": [mal(INTERNO, OCUPADO)] * 2}, enciende), ({}, ["forzar", NADIE]),
                     ({"crear": [mal(INTERNO, OCUPADO)] * 3}, enciende), ({"crear": [mal(INTERNO, OCUPADO), mal(INTERNO, "otra cosa")]}, enciende), ({"crear": [mal(INTERNO)], "buscar": [None, mal(CORTADA)]}, enciende)],
        "apagar": [({}, ["apagar", A]), ({"apagar": [mal(86)]}, ["apagar", A]), ({"apagar": [mal(86), mal(86)]}, ["apagar", A]), ({"reiniciar": [mal(OPERACION)]}, ["reiniciar", A]), ({"reset": [mal(OPERACION)]}, ["reset", A])],
        "forzar": [({"destruir con cuidado": [{"nada": 1}]}, ["forzar", A]), ({"destruir con cuidado": [mal(42)]}, ["forzar", A]), ({"destruir con cuidado": [mal(OPERACION, hace=1)]}, ["forzar", A]),
                   ({"destruir con cuidado": [mal(38)], "destruir": [mal(38)]}, ["forzar", B]), ({"destruir con cuidado": [mal(38)]}, ["forzar", B])],
        "seguir": [({}, ["seguir", A]), ({"hora": [mal(86)]}, ["seguir", A]), ({"reanudar": [mal(OPERACION)]}, ["seguir", A]), ({"cambiar": [mal(38)]}, ["seguir", A]), ({"xml": [mal(38)]}, ["seguir", A])],
        # Lo de `vdi/partes/examen.py`.
        "examen": [({}, ["desenchufar", u, *fuera]) for u in (A, B, NADIE) for fuera in ((), ("network",), ("network", "udp"))]
        + [({"xml": [mal(38)]}, ["desenchufar", A, "network"]), ({"buscar": [mal(CORTADA)]}, ["desenchufar", A, "network"])],
        "avisos": [x for que, detalle in ((5, 0), (5, 1), (5, 2), (5, 5), (3, 0), (2, 0), (5, 1)) for x in ((({}, ["aviso", A, "vdi-a-g1", que, detalle])), ({}, ["final", A]))]
        + [x for n in ("vdi2-a", "otra", "vdi") for x in (({}, ["aviso", OTRA, n, 5, 0]), ({}, ["final", OTRA]))],
        "agente": [({"agente": [PID, dice(exited=False), dice(), acaba(3, "aG9sYQ==")]}, ["orden", A, 5, "/bin/ls", "-l", "ñ \"'"]), ({"agente": [PID, acaba(0, "QUFB" * 3000)]}, ["orden", A, 5, "/bin/ls"]),
                   ({"agente": [PID] + [dice(exited=False)] * 60}, ["orden", A, 5, "/bin/ls"]), ({"agente": [PID]}, ["orden", A, 0, "/bin/ls"]), ({}, ["orden", NADIE, 5, "/bin/ls"]),
                   ({"agente": [mal(86, "agente parado")]}, ["orden", A, 5, "/bin/ls"]), ({"agente": [PID, dice(exited=False), mal(86)]}, ["orden", A, 5, "/bin/ls"]), ({"agente": [PID, dice(exited=True)]}, ["orden", A, 5, "/bin/ls"])]
        + [({"agente": x}, ["orden", A, 5, "/bin/ls"]) for x in ([bien("no es json")], [bien("[]")], [bien("{}")], [dice()], [PID, bien("5")], [PID, bien("[" * 9000)])]
        + [({"agente": x}, listo) for x in ([PID, acaba(0, B64["listo"])], [PID, acaba(0, B64["no"])], [PID, acaba(1, B64["listo"])], [PID] + [dice(exited=False)] * 60, [mal(86)], [bien("[]")], [bien("7")], [PID, acaba(sale=5)],
                                            [PID, bien("[" * 9000)], [PID, bien('{"return":null}')])]
        + [({"agente": [PID, acaba(c)]}, ["vaciar_huecos", A]) for c in (0, 1)] + [({"agente": [PID, acaba(c)]}, ["vaciar_windows", A]) for c in (0, 1)] + [({"agente": [PID] + [dice(exited=False)] * 1300}, ["vaciar_huecos", A]), ({"agente": [mal(86)]}, ["vaciar_huecos", A])]
        + [({"agente": x}, ["sin_identidad", A]) for x in ([PID, acaba(0)], [PID, acaba(1)], [PID] + [dice(exited=False)] * 500, [mal(86)], [PID, mal(86)])] + [({}, ["sin_identidad", NADIE])],
        "tecla": [({}, ["tecla", A]), ({}, ["tecla", NADIE]), ({"tecla": [mal(OPERACION)]}, ["tecla", A])],
        "marca": [({"agente": x}, ["marca", A]) for x in ([ABRE, leido(MARCA), CIERRA], [ABRE, leido('\ufeff{"version":1,"cifrado":"quitando","usuario":"a;b"}'), CIERRA], [ABRE, leido('{"version":2}'), CIERRA],
                                                        [ABRE, leido("[]"), CIERRA], [ABRE, leido("no"), CIERRA], [ABRE, mal(86), CIERRA], [ABRE, leido(MARCA), mal(86)], [mal(86)], [bien("{}")])]
        + [({}, ["marca", NADIE])],
        "tpm": [({}, ["olvidar_tpm", NADIE]), ({}, ["olvidar_tpm", A]), ({"definir": [mal(1)]}, ["olvidar_tpm", NADIE]), ({"buscar": [mal(CORTADA)]}, ["olvidar_tpm", NADIE])],
        "pantalla": [({"pantalla": [mal(86)]}, ["pantalla", A])],
        "copia": [({"ocupada": [bien(5), bien(5)]}, copia), ({"congelar": [bien(0)]}, [*copia[:2], "vdi-2"]), ({"congelar": [mal(86)], "descongelar": [mal(86)] * 3}, [*copia[:2], "vdi-3"]),
                  ({"tope": [mal(86)], "descongelar": [mal(86)]}, [*copia[:2], "vdi-4"]), ({}, copia), ({}, ["copia_viva", "vdi-parado", "vdi-9"])],
        "copia rota": [(f, [*copia[:2], f"vdi-{i}", *mas]) for i, (f, *mas) in enumerate([({"copiar": [mal(38)]},), ({"ocupada": [bien(5)] * 9}, 3), ({"ocupada": [bien(5), mal(42)]},), ({"copia bien": [bien(False)]},),
                       ({"copia bien": [mal(38)], "abortar": [mal(38)]},), ({"xml": [None, None, None, mal(38)]},)])],
        "soltar": [({"ocupada": [bien(5), bien(0)]}, ["soltar_copias", A, NADIE, B]), ({"ocupada": [bien(5)], "abortar": [mal(38)], "descongelar": [mal(86)] * 2}, ["soltar_copias", A]), ({"ocupada": [mal(38)]}, ["soltar_copias", A])],
        "preparar": [({}, ["preparar"]), ({}, ["preparar"]), ({"quitar filtro": [mal(38)]}, ["quitar_filtros"])],
    }
    solo = {
        # El último final no puede venir del arranque anterior: con él se borran los temporales.
        "final viejo": [({}, ["aviso", NADIE, "vdi-n-g1", 5, 1], None, []), ({}, ["final", NADIE], {"bien": True}, []), ({}, enciende, {"bien": None}, ["buscar", "crear"]), ({}, ["final", NADIE], {"bien": None}, [])],
        "sin permiso": [({}, [op, OTRA], {"en_uso": False, "mal": AJENA}, ["buscar"]) for op in ("apagar", "forzar", "reiniciar", "reset", "seguir", "xml", "vaciar_huecos", "sin_identidad", "pantalla")]
        + [({}, ["listo", OTRA], {"bien": False}, ["buscar"]), ({}, ["soltar_copias", OTRA, B], {"bien": None}, ["buscar", "buscar", "ocupada", "tope", "descongelar"]),
           ({}, ["orden", OTRA, 5, "/bin/ls"], {"en_uso": False, "mal": AJENA}, ["buscar"]), ({}, ["copia_viva", "vdi-<otra>", "vdi-z"], {"en_uso": False, "mal": AJENA}, ["lista", "xml", "xml", "xml", "buscar"]),
           ({}, ["copia_viva", "vdi-<vdi-a-g1>", "otro-z"], {"en_uso": False, "mal": "Volumen ajeno."}, []), ({}, ["encender", OTRA, "vdi-a", definicion(OTRA)], {"en_uso": False, "mal": AJENA}, ["buscar"]),
           ({}, ["encender", NADIE, "vdi-a", definicion(NADIE, "otra")], {"en_uso": False, "mal": "La definición no es de este escritorio."}, ["buscar"]),
           # Tras un fallo aparece una con ese UUID, pero no es nuestra.
           ({}, ["olvidar_tpm", OTRA], {"en_uso": False, "mal": "La máquina sigue en marcha."}, ["buscar"])],
        # Python se salta en silencio lo que no es Base64.
        "salida rota": [({"agente": [PID, acaba(sale="?")]}, ["orden", A, 5, "/bin/ls"], {"en_uso": False, "mal": "El agente del escritorio ha contestado algo que no vale."}, ["buscar", "agente", "agente"])],
        # Python lo esconde y contesta que no.
        "windows mudo": [({"agente": [mal(86, "no")]}, ["vaciar_windows", A], {"codigo": 86, "mal": "no"}, ["buscar", "agente"])],
        "discos sin saber": [({"xml": [mal(38, "rota")]}, ["discos_en_marcha"], {"codigo": 38, "mal": "rota"}, ["lista", "xml"])],
        "tpm a medias": [({"olvidar": [mal(38, "no")]}, ["olvidar_tpm", NADIE], {"codigo": 38, "mal": "no"}, ["buscar", "definir", "olvidar"]), ({}, ["olvidar_tpm", NADIE.upper()], {"bien": None}, ["buscar", "olvidar"]),
                         ({}, ["en_marcha"], {"bien": [A, B, OTRA]}, ["lista"])],
        # Python lo deja en la primera que falla: las demás tarjetas seguirían con red.
        "examen a medias": [({"cambiar": [mal(38, "no")]}, ["desenchufar", A, "network", "udp"], {"codigo": 38, "mal": "no"}, ["buscar", "xml"] + ["cambiar"] * 3),
                            ({}, ["desenchufar", OTRA, "network"], {"en_uso": False, "mal": AJENA}, ["buscar"])],
        "cable": [({"cambiar": [None, mal(38, "no")]}, ["seguir", A], {"bien": None}, ["buscar", "reanudar", "tope", "hora", "xml", "cambiar", "dormir", "cambiar", "dormir", "cambiar", "cambiar", "dormir", "cambiar"]),
                  ({"cambiar": [None] + [mal(38, "no")] * 3}, ["seguir", A], {"codigo": 38, "mal": "no"}, ["buscar", "reanudar", "tope", "hora", "xml", "cambiar", "dormir"] + ["cambiar", "dormir"] * 2 + ["cambiar"])],
        # Aquí la máquina se busca antes de cada orden; Python la busca una vez.
        "generalizar": [({"agente": [PID, acaba(c)]}, ["generalizar", A], {"bien": None} if c == 0 else {"en_uso": False, "mal": str(windows.FALLOS.get(c, windows.FALLOS[12]))}, ["buscar", "agente"] * 2) for c in (0, 10, 11, 12, 77)]
        + [({"agente": [mal(86)]}, ["generalizar", A], {"en_uso": False, "mal": SIN_AGENTE}, ["buscar", "agente"]), ({}, ["generalizar", NADIE], {"en_uso": False, "mal": SIN_AGENTE}, ["buscar"])],
        "marca ajena": [({}, ["marca", OTRA], {"bien": None}, ["buscar"]), ({}, ["tecla", OTRA], {"en_uso": False, "mal": AJENA}, ["buscar"])],
        "canal": [({"agente": [dice(pid=1)]}, ["canal", A, "{}"], {"bien": '{"return":{"pid":1}}'}, ["buscar", "agente"]), ({}, ["canal", A, "{}", 0], {"bien": {"mudo": "El escritorio no responde."}}, []),
                  ({}, ["canal", A, "{}", 15, 0], {"bien": "cancelado"}, []), ({}, ["canal", NADIE, "{}"], {"bien": {"mudo": "El escritorio está parado."}}, ["buscar"]),
                  ({"buscar": [mal(38)]}, ["canal", A, "{}"], {"bien": {"mudo": "El escritorio no responde."}}, ["buscar"]), ({}, ["canal", OTRA, "{}"], {"en_uso": False, "mal": AJENA}, ["buscar"]),
                  ({"agente": [mal(1, "guest-file-write: No space left on device")]}, ["canal", A, "{}"], {"bien": '{"error":{"desc":"guest-file-write: No space left on device"}}'}, ["buscar", "agente"])],
    }
    return dos, solo


def correr(pruebas, guion, atar):
    with tempfile.TemporaryDirectory(prefix="pupitre-maquinas-") as t:
        g, s = Path(t, "guion"), Path(t, "salida")
        g.write_text(json.dumps(guion))
        subprocess.run([pruebas, "--exact", "motor::pruebas::piloto", "--ignored", "--quiet"], check=True, timeout=40, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=os.environ | {"PUPITRE_GUION": str(g), "PUPITRE_SALIDA": str(s), "VDI_ATAR_IP": str(int(atar)), "VDI_RED": motor.RED, "VDI_FILTRO": motor.FILTRO, "VDI_PREFIJO": "vdi"})
        return iter(json.loads(s.read_text()))


def con_mentira(pruebas):
    motor.log.disabled = True
    motor.libvirt_qemu.qemuAgentCommand = agente
    motor.POZO, motor.RED, motor.FILTRO = "vdi", "vdi-r", "vdi-alumno"
    for atar in (True, False):
        motor.ATAR = atar
        with tempfile.TemporaryDirectory(prefix="pupitre-maquinas-") as t:
            comparar(pruebas, Path(t), atar)


def comparar(pruebas, raiz, atar):
    motor.CARPETA = str(raiz / "p")
    dos, solo = casos(motor.CARPETA)
    if not atar:
        dos, solo = {k: dos[k] for k in ("seguir", "preparar")}, {}

    def nuevo(caso):
        estado = {"maquinas": maquinas(motor.CARPETA), "almacenes": {}, "redes": {}, "filtros": {n: True for n in ("vdi-alumno", "vdi-alumno-0123abcd", "vdi-alumno-0123ABCD", "vdi-alumno-0123abcd9", "vdi-alumnos", "no-mac-spoofing", "vdi-otro")}}
        c = raiz / "p"
        c.mkdir(exist_ok=True)
        for x in c.iterdir():
            x.unlink()
        discos.qemu_img("create", "-q", "-f", "qcow2", c / "vdi-<vdi-a-g1>", "3M")
        return estado
    # Cada caso de Rust necesita su carpeta tal como empezó: se lanzan por separado los que usan discos.
    guion = [{"carpeta": motor.CARPETA, "estado": nuevo(k), "pasos": [{"fallos": x[0], "orden": x[1]} for x in l]} for k, l in (dos | solo).items() if not k.startswith("copia")]
    rust = {k: r for k, r in zip((k for k in dos | solo if not k.startswith("copia")), trocear(correr(pruebas, guion, atar), guion))}
    for k in dos:
        if k.startswith("copia"):
            guion = [{"carpeta": motor.CARPETA, "estado": nuevo(k), "pasos": [{"fallos": x[0], "orden": x[1]} for x in dos[k]]}]
            rust[k] = list(correr(pruebas, guion, atar))

    for k, l in dos.items():
        w = Mundo(json.loads(json.dumps(nuevo(k))), discos.Mentira(raiz / "p") if k.startswith("copia") else None)
        motor.time = types.SimpleNamespace(monotonic=lambda: w.ms / 1000, sleep=w.dormir, time_ns=lambda: 1_800_000_000 * 10**9 + 123, time=time.time)
        m = Python(w.abrir)
        m.c
        assert len(rust[k]) == len(l)
        for (fallos, o), r in zip(l, rust[k]):
            w.ms, w.fallos = 0, json.loads(json.dumps(fallos))
            w.diario.clear()
            habia = set(w.pozo.listVolumes()) if w.pozo else set()
            p = m.responder(o)
            donde = (atar, k, o, fallos)
            assert o[0] == "aviso" or igual(o, p, r["r"]), (*donde, p, r["r"])
            # Python no le pone plazo al agente antes de dar la hora ni al soltar las copias.
            de_rust = [como_python(x) for x in r["diario"] if o[0] not in ("seguir", "soltar_copias") or x[0] != "tope"]
            assert llano(w.diario) == llano(de_rust), (*donde, llano(w.diario), llano(de_rust))
            assert sorted(w.estado["maquinas"]) == r["vivas"], donde
            if w.pozo:
                if "mal" in p and o[2] not in habia and o[2] in w.pozo.listVolumes():
                    assert r["discos"].pop() == f"borrar {o[2]}", donde       # Python deja la copia a medias y Rust la quita
                assert w.pozo.diario == r["discos"], (*donde, w.pozo.diario, r["discos"])
                w.pozo.diario.clear()
    for k, l in solo.items():
        for (fallos, o, sale, llamadas), r in zip(l, rust[k], strict=True):
            assert (r["r"], [x[0] for x in r["diario"]]) == (sale, llamadas), (k, o, r)
    if "cable" in rust:
        ultima = [llano(x[1]) for x in rust["cable"][0]["diario"] if x[0] == "cambiar"]
        assert 'state="up"' in ultima[1] == ultima[2] and 'state="down"' in ultima[0] and 'state="up"' in ultima[-1], ultima
        assert rust["canal"][0]["diario"][1][1][1] == 15, "el plazo del agente son segundos"


def trocear(salida, guion):
    return [[next(salida) for _ in c["pasos"]] for c in guion]


if __name__ == "__main__":
    {"libvirt": con_libvirt, "mentira": con_mentira}[sys.argv[1]](sys.argv[2])
