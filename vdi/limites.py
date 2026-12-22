"""Topes de velocidad de red y de disco: los generales, los de cada categoría y los de un escritorio. Manda el más concreto; 0 es sin tope."""
import json
from xml.etree import ElementTree
import libvirt
from .almacen import Problema

# Mbit/s para la red, MB/s para el disco. Pensados para una clase de 20 sobre una red de 1 Gbit/s y un disco NVMe.
CAMPOS = {"bajada": 10000, "subida": 10000, "practicas": 10000, "lectura": 20000, "escritura": 20000, "iops": 1000000}
FABRICA = {"bajada": 200, "subida": 50, "practicas": 200, "lectura": 400, "escritura": 200, "iops": 15000}


def leer(d):
    """Solo lo que se quiere cambiar; None o vacío es «lo mismo que arriba»."""
    if not isinstance(d, dict):
        raise Problema("Revisa los límites.")
    res = {}
    for k, tope in CAMPOS.items():
        v = d.get(k)
        if v in (None, ""):
            continue
        if type(v) is not int or not 0 <= v <= tope:
            raise Problema("Escribe números enteros, o 0 para no poner límite.")
        res[k] = v
    return res


def red(mbps):
    """Media y ráfaga en KiB, como las pide libvirt. 0 quita el tope."""
    return {"average": max(1, mbps * 125), "burst": max(64, mbps * 25)} if mbps else {"average": 0, "burst": 0}


def disco(x):
    """Tope sostenido con ráfaga de 20 s al triple: el arranque y abrir programas no se notan."""
    r = {}
    for clave, valor in (("read_bytes_sec", x["lectura"] * 10**6), ("write_bytes_sec", x["escritura"] * 10**6), ("total_iops_sec", x["iops"])):
        r[clave], r[clave + "_max"] = valor, valor * 3
        if valor:
            r[clave + "_max_length"] = 20
    return r


class Limites:
    def __init__(self, almacen, motor):
        self.a, self.m = almacen, motor

    def guardados(self):
        return self.a.ajuste("limites", {"general": {}, "categorias": {}})

    def de(self, e, propios=True):
        g, c = self.guardados(), self.a.uno("SELECT categoria FROM personas WHERE id=?", e["dueno"])
        return {**FABRICA, **g["general"], **g["categorias"].get(c["categoria"] if c else "", {}), **(json.loads(e["limites"]) if propios and e["limites"] else {})}

    def practicas(self, i):
        e = self.a.escritorio(i)
        return self.de(e)["practicas"] or CAMPOS["practicas"] if e else FABRICA["practicas"]

    def poner(self, d):
        g, cat = self.guardados(), d.get("categoria")
        if cat:
            if not isinstance(cat, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat):
                raise Problema("Esa categoría no existe.", 404)
            g["categorias"][cat] = leer(d.get("limites"))
        else:
            g["general"] = leer(d.get("limites"))
        self.a.ajustar("limites", g)

    def poner_escritorio(self, persona, e, d):
        x = leer(d.get("limites"))
        if persona["rol"] != "admin":
            suyo = self.de(e, False)
            if any(suyo[k] and (v == 0 or v > suyo[k]) for k, v in x.items()):
                raise Problema("Puedes bajar los límites, no subirlos. Pídelo a quien administra el portal.", 403)
        self.a.hacer("UPDATE escritorios SET limites=? WHERE id=?", json.dumps(x) if x else "", e["id"])

    def dominio(self, e, raiz):
        x = self.de(e)
        for t in raiz.iterfind("devices/interface[@type='network']"):
            n = ElementTree.Element("bandwidth")
            for lado, campo in (("inbound", "bajada"), ("outbound", "subida")):     # visto desde la máquina
                if x[campo]:
                    ElementTree.SubElement(n, lado, **{k: str(v) for k, v in red(x[campo]).items()})
            if len(n):
                t.append(n)
        for d in raiz.iterfind("devices/disk[@device='disk']"):
            t = ElementTree.Element("iotune")
            for k, v in disco(x).items():
                if v:
                    ElementTree.SubElement(t, k).text = str(v)
            if len(t):
                d.append(t)

    def aplicar(self, e):
        """En caliente, sobre una máquina en marcha."""
        d, x = self.m.dominio(e["uuid"]), self.de(e)
        if d is None:
            return
        raiz = ElementTree.fromstring(d.XMLDesc())
        for t in raiz.iterfind("devices/interface[@type='network']"):
            d.setInterfaceParameters(t.find("mac").get("address"), {f"{l}.{k}": v for l, c in (("inbound", "bajada"), ("outbound", "subida")) for k, v in red(x[c]).items()},
                                     libvirt.VIR_DOMAIN_AFFECT_LIVE)
        for t in raiz.iterfind("devices/disk[@device='disk']"):
            d.setBlockIoTune(t.find("target").get("dev"), disco(x), libvirt.VIR_DOMAIN_AFFECT_LIVE)
