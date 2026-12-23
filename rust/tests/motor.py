"""Los dos procesos usan exclusivamente el controlador de prueba de libvirt."""
import json
from pathlib import Path
import subprocess
import sys
import libvirt
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vdi.motor import Motor

c = libvirt.openReadOnly("test:///default")
class Consulta(Motor):
    @property
    def c(self):
        return c

m = Consulta()
esperado = {}
for d in c.listAllDomains():
    estado, motivo = d.state()
    tipos = [x.get("type") for x in ET.fromstring(d.XMLDesc()).findall("devices/graphics")]
    esperado[d.UUIDString()] = dict(estado=estado, motivo=motivo, pantallas=tipos)
datos = c.getAllDomainStats(libvirt.VIR_DOMAIN_STATS_CPU_TOTAL | libvirt.VIR_DOMAIN_STATS_BALLOON,
                            libvirt.VIR_CONNECT_GET_ALL_DOMAINS_STATS_ACTIVE)
salida = subprocess.check_output([sys.argv[1], "motor", "1"], timeout=12)
antes, despues = map(json.loads, salida.splitlines())
for x in (antes, despues):
    assert x["dominios"] == esperado
    assert x["en_marcha"] == sorted(m.en_marcha())
    assert x["congeladas"] == sorted(m.congeladas())
    assert x["finales"] == {}
    assert x["uso"]["ajenas"] == {"cuantas": 0, "ram": 0}
    assert {v["uuid"]: v["real"] for v in x["uso"]["maquinas"]} == {
        d.UUIDString(): valores.get("balloon.rss", 0) // 1024 for d, valores in datos}
assert all(v["cpu"] is None for v in antes["uso"]["maquinas"])
c.close()
