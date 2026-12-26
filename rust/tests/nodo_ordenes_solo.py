"""Lo que un nodo acepta de su principal, pidiéndoselo a la orden `pupitre nodo` sobre el nodo simulado (una carpeta)."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PROGRAMA = sys.argv[1]
ALMACEN = "/var/lib/libvirt/images/vdi"
UUID, OTRO = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
MEMORIA = "vdi-0123456789ab-memoria.save"


def definicion(disco, base="", mas="", fuera=""):
    debajo = "<backingStore/>"
    if base:
        debajo = (f"<backingStore type='file'><format type='qcow2'/><source file='{ALMACEN}/{base}'/>"
                  "<backingStore/></backingStore>")
    return (f"<domain type='kvm'><name>vdi-a-g1</name><uuid>{UUID}</uuid><memory unit='MiB'>1024</memory>"
            f"<devices><disk type='file' device='disk'><source file='{ALMACEN}/{disco}'/>{debajo}"
            f"<target dev='vda' bus='virtio'/></disk>{mas}</devices>{fuera}</domain>")


with tempfile.TemporaryDirectory() as raiz:
    nodo = Path(raiz)
    (nodo / "identidad").write_text("id")
    (nodo / "discos").mkdir()

    def pedir(*args, entrada=b""):
        r = subprocess.run([PROGRAMA, "nodo", *args], input=entrada, capture_output=True, timeout=60,
                           env={**os.environ, "PUPITRE_NODO_PRUEBA": raiz})
        return r.returncode == 0

    def estado():
        return json.loads((nodo / "estado.json").read_text())

    def mandar(nombre, datos, base="-"):
        return pedir("recibir", nombre, str(len(datos)), str(1 << 30), base,
                     entrada=datos + hashlib.sha256(datos).hexdigest().encode())

    def archivo(nombre):
        return nodo / "discos" / nombre

    # Otro portal en la misma máquina: tiene un disco, una plantilla y una memoria guardada.
    archivo("vdi-ajeno.qcow2").write_bytes(b"de otro")
    archivo("vdi-plantilla-ajena").write_bytes(b"plantilla de otro")
    (nodo / "estado.json").write_text(json.dumps({"discos": {
        "vdi-ajeno.qcow2": {"capacidad": 1 << 30, "base": None},
        "vdi-plantilla-ajena": {"capacidad": 1 << 30, "base": None},
    }, "vivos": {}}))

    fallos = []

    def bien(hecho, que):
        assert hecho, f"No ha podido: {que}. Antes ya había admitido: {fallos}"

    def niega(que, *args, **mas):
        antes = estado()
        if pedir(*args, **mas) or estado() != antes:
            fallos.append(que)
            (nodo / "estado.json").write_text(json.dumps(antes))

    bien(mandar("vdi-plantilla-a", b"plantilla"), "mandar la plantilla")
    bien(pedir("rehacer", "vdi-plantilla-a", "vdi-a-g1.qcow2"), "crear el disco")

    niega("copiar el disco de otro", "copiar", "vdi-ajeno.qcow2", "vdi-b-g1.qcow2")
    niega("foto del disco de otro", "foto", "vdi-ajeno.qcow2", "vdi-c-g1.qcow2")
    niega("un disco encima del de otro", "rehacer", "vdi-ajeno.qcow2", "vdi-d-g1.qcow2")
    niega("crear encima del de otro", "crear", "vdi-ajeno.qcow2", "vdi-d-g1.qcow2")
    niega("recibir un disco encima del de otro", "recibir", "vdi-e.qcow2", "1", str(1 << 30), "vdi-ajeno.qcow2",
          entrada=b"x" + hashlib.sha256(b"x").hexdigest().encode())
    if mandar(MEMORIA, b"memoria inventada"):
        fallos.append("recibir una memoria guardada hecha fuera")
        archivo(MEMORIA).unlink()
    niega("copiar a una memoria", "copiar", "vdi-a-g1.qcow2", MEMORIA)

    encender = ("encender", UUID, "vdi-a-g1.qcow2")
    for que, xml in {
        "encender con el disco de otro": definicion("vdi-a-g1.qcow2",
            mas=f"<disk type='file' device='disk'><source file='{ALMACEN}/vdi-ajeno.qcow2'/><backingStore/></disk>"),
        "encender con un archivo de fuera": definicion("vdi-a-g1.qcow2").replace(
            f"{ALMACEN}/vdi-a-g1.qcow2", "/etc/shadow") + "<!-- vdi-a-g1.qcow2 -->",
        "encender sobre la base de otro": definicion("vdi-a-g1.qcow2", "vdi-ajeno.qcow2"),
        "encender con órdenes para QEMU": definicion("vdi-a-g1.qcow2",
            fuera="<q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-s'/></q:commandline>"),
        "encender con otro emulador": definicion("vdi-a-g1.qcow2", mas="<emulator>/tmp/x</emulator>"),
        "encender con una carpeta compartida": definicion("vdi-a-g1.qcow2",
            mas="<filesystem><source dir='/'/><target dir='x'/></filesystem>"),
        "encender con un aparato del nodo": definicion("vdi-a-g1.qcow2", mas="<hostdev mode='subsystem' type='usb'/>"),
        "encender con un puerto abierto": definicion("vdi-a-g1.qcow2",
            mas="<graphics type='vnc' port='5900'><listen type='address' address='0.0.0.0'/></graphics>"),
    }.items():
        niega(que, *encender, entrada=xml.encode())

    bueno = definicion("vdi-a-g1.qcow2", "vdi-plantilla-a").encode()
    bien(pedir(*encender, entrada=bueno), "una definición buena")

    for que, args in {
        "guardar la memoria sobre un disco": (UUID, "vdi-ajeno.qcow2", "vdi-a-g1.qcow2"),
        "una memoria con otro nombre": (UUID, "vdi-z.qcow2", "vdi-a-g1.qcow2"),
        "guardar con el sello del disco de otro": (UUID, MEMORIA, "vdi-ajeno.qcow2"),
    }.items():
        niega(que, "suspender", *args)
    otra = "vdi-ffffffffffff-memoria.save"
    archivo(otra).write_text("memoria de " + UUID)
    niega("pisar una memoria que ya estaba", "suspender", UUID, otra, "vdi-a-g1.qcow2")
    assert archivo(otra).read_text() == "memoria de " + UUID

    bien(pedir("suspender", UUID, MEMORIA, "vdi-a-g1.qcow2"), "una memoria buena")
    bien(pedir("suspender", UUID, MEMORIA, "vdi-a-g1.qcow2"), "repetirla")
    niega("dar por suya la memoria de otro escritorio", "suspender", OTRO, MEMORIA, "vdi-a-g1.qcow2")
    # Como lo manda el principal: la barra del sello no cabe en una orden.
    sello = hashlib.sha256(archivo("vdi-a-g1.qcow2").read_bytes()).hexdigest() + "_1"
    niega("recuperar una memoria que no ha guardado", "reanudar", UUID, "vdi-a-g1.qcow2", otra, sello, entrada=bueno)
    bien(pedir("reanudar", UUID, "vdi-a-g1.qcow2", MEMORIA, sello, entrada=bueno), "recuperar la buena")

    # Lo idéntico a lo que ya había vale de base, pero sigue sin ser suyo.
    bien(mandar("vdi-plantilla-ajena", b"plantilla de otro"), "mandar una idéntica")
    bien(pedir("rehacer", "vdi-plantilla-ajena", "vdi-f-g1.qcow2"), "usarla de base")
    niega("copiar la plantilla que no puso", "copiar", "vdi-plantilla-ajena", "vdi-g-g1.qcow2")
    assert pedir("borrar", "vdi-plantilla-ajena") and archivo("vdi-plantilla-ajena").exists()

    assert not fallos, "El nodo lo ha admitido:\n" + "\n".join(fallos)
