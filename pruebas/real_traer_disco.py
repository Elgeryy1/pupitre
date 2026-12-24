"""Traer un disco de verdad y arrancarlo, contra una instancia con su libvirt. No se ha ejecutado al escribirlo.

Crea antes la instancia (bash pruebas/instancia.sh nueva traer 8098). Recién creada, con INSTANCIA=traer se da de alta sola;
si ya está en uso, entra como administrador y saca una clave de la API en «Cuenta → API». Hace falta un disco pequeño que arranque (por ejemplo, una imagen de nube de Linux) y qemu-img.

    CLAVE=vdi_… DISCO=/ruta/al/disco.qcow2 URL=http://127.0.0.1:8098 python3 pruebas/real_traer_disco.py

Convierte ese disco a VDI, VMDK, VHD, VHDX, QCOW2 y RAW, y monta un OVA; sube cada uno, crea el escritorio, lo enciende,
guarda una captura de la pantalla (hay que mirarla: debe verse el sistema arrancado) y lo elimina. Con FIRMWARE=uefi si
el disco arranca con UEFI, y SO=win10 con un Windows.
"""
import http.cookiejar
import io
import json
import os
import pathlib
import secrets
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

URL, CLAVE, DISCO = os.environ.get("URL", "http://127.0.0.1:8098"), os.environ.get("CLAVE"), pathlib.Path(os.environ["DISCO"])
FIRMWARE, SO = os.environ.get("FIRMWARE", "bios"), os.environ.get("SO", "linux")
FOTOS = pathlib.Path(os.environ.get("FOTOS", tempfile.mkdtemp(prefix="traer-fotos-")))
FOTOS.mkdir(parents=True, exist_ok=True)
WEB = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def pide(metodo, ruta, datos=None, cuerpo=None, crudo=False):
    cabeceras = {**({"Authorization": "Bearer " + CLAVE} if CLAVE else {"Origin": URL}), "Content-Type": "application/json" if cuerpo is None else "application/octet-stream"}
    if datos is not None:
        cuerpo = json.dumps(datos).encode()
    r = urllib.request.Request(URL + "/api/" + ruta, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        with WEB.open(r, timeout=300) as x:
            return x.read() if crudo else json.load(x)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def espera(que, f, segundos=1800):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(2)
    raise SystemExit("Se ha pasado el tiempo: " + que)


def traido(i):
    t = next((t for t in pide("GET", "traidos")["traidos"] if t["id"] == i), None)
    if t and t["estado"] == "error":
        raise SystemExit("Error: " + t["aviso"])
    return t


def escritorio(i):
    return next((e for e in pide("GET", "estado")["escritorios"] if e["id"] == i), None)


def subir(archivo):
    r = pide("POST", "traidos", {"archivo": archivo.name, "tam": archivo.stat().st_size})
    with archivo.open("rb") as f:
        desde = 0
        while trozo := f.read(r["trozo"]):
            desde = pide("PUT", f"traidos/{r['id']}/datos?desde={desde}", cuerpo=trozo)["recibido"]
    return r["id"]


OVF = """<?xml version="1.0"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="r" xmlns:vbox="v">
<References><File ovf:id="file1" ovf:href="disco.vmdk"/></References>
<DiskSection><Disk ovf:diskId="vmdisk1" ovf:fileRef="file1" ovf:capacity="100"/></DiskSection>
<VirtualSystem ovf:id="m"><VirtualHardwareSection>
<Item><rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>2</rasd:VirtualQuantity></Item>
<Item><rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits><rasd:ResourceType>4</rasd:ResourceType><rasd:VirtualQuantity>2048</rasd:VirtualQuantity></Item>
</VirtualHardwareSection></VirtualSystem></Envelope>"""


def alta():
    codigo = pathlib.Path.home() / "vdi/instancias" / os.environ["INSTANCIA"] / "codigo-instalacion"
    pide("POST", "configurar", dict(codigo=codigo.read_text().strip(), usuario="admin", nombre="Administración", clave=secrets.token_urlsafe(14)))


def main():
    if not CLAVE:
        alta()
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        entrada = json.loads(subprocess.check_output(["qemu-img", "info", "--output=json", str(DISCO)]))["format"]
        archivos = []
        for formato, extension in (("vdi", "vdi"), ("vmdk", "vmdk"), ("vpc", "vhd"), ("vhdx", "vhdx"), ("qcow2", "qcow2"), ("raw", "raw")):
            sale = t / f"disco.{extension}"
            subprocess.run(["qemu-img", "convert", "-f", entrada, "-O", formato, str(DISCO), str(sale)], check=True)
            archivos.append(sale)
        vmdk = t / "disco-ova.vmdk"
        subprocess.run(["qemu-img", "convert", "-f", entrada, "-O", "vmdk", "-o", "subformat=streamOptimized", str(DISCO), str(vmdk)], check=True)
        ova = t / "maquina.ova"
        with tarfile.open(ova, "w", format=tarfile.USTAR_FORMAT) as a:
            i = tarfile.TarInfo("m.ovf")
            i.size = len(OVF.encode())
            a.addfile(i, io.BytesIO(OVF.encode()))
            a.add(vmdk, "disco.vmdk")
        archivos.append(ova)
        for archivo in archivos:
            print("==", archivo.name, flush=True)
            i = subir(archivo)
            listo = espera("la conversión", lambda: (x := traido(i)) and x["estado"] == "listo" and x)
            print("   reconocido:", listo["info"])
            e = pide("POST", f"traidos/{i}/crear", dict(nombre=("Traído " + archivo.suffix[1:])[:40], so=SO, ram=2048, cpu=2, red="internet",
                                                       firmware=FIRMWARE, disco_bus="sata", tarjeta_red="e1000e", video="vga"))["id"]
            espera("la copia", lambda: traido(i) is None)
            estado = escritorio(e)
            assert estado and estado["estado"] == "apagado", estado
            pide("POST", f"escritorios/{e}/encender", {})
            espera("el encendido", lambda: escritorio(e)["estado"] == "listo")
            time.sleep(int(os.environ.get("ARRANQUE", "90")))
            foto = FOTOS / f"{archivo.suffix[1:]}.jpg"
            foto.write_bytes(pide("GET", f"escritorios/{e}/captura", crudo=True))
            print("   mira la captura:", foto)
            pide("POST", f"escritorios/{e}/forzar", {})
            espera("el apagado", lambda: escritorio(e)["estado"] == "apagado")
            pide("DELETE", f"escritorios/{e}", {})
    print("Terminado. Revisa las capturas en", FOTOS)


main()
