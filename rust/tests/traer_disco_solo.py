"""Traer un disco ya hecho (solo Rust): permisos, subida por trozos, conversión, archivos hostiles, topes y limpieza."""
import asyncio
from contextlib import closing
import io
import json
import os
from pathlib import Path
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import time

import aiohttp
from solo_base import portales, rust

QEMU = shutil.which("qemu-img")
GIB = 1 << 30
azar = random.Random(3)


def img(*args, cwd=None):
    subprocess.run([QEMU, *map(str, args)], check=True, capture_output=True, cwd=cwd)


def crudo(ruta, n=3 << 20):
    """Con la marca de una tabla de particiones: es lo único que hace crudo a un crudo."""
    d = bytearray(azar.randbytes(n))
    d[0:4] = b"\xeb\x63\x90\x00"
    d[510:512] = b"\x55\xaa"
    ruta.write_bytes(d)


OVF = """<?xml version="1.0"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="r" xmlns:vbox="v">
<References><File ovf:id="file1" ovf:href="disco.vmdk"/></References>
<DiskSection><Disk ovf:diskId="vmdisk1" ovf:fileRef="file1" ovf:capacity="100"/></DiskSection>
<VirtualSystem ovf:id="m"><VirtualHardwareSection>
<Item><rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>2</rasd:VirtualQuantity></Item>
<Item><rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits><rasd:ResourceType>4</rasd:ResourceType><rasd:VirtualQuantity>3072</rasd:VirtualQuantity></Item>
</VirtualHardwareSection>
<vbox:Machine OSType="Ubuntu_64"><Hardware><Firmware type="EFI"/></Hardware></vbox:Machine>
</VirtualSystem></Envelope>"""


def ova(partes):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for nombre, dato in partes:
            i = tarfile.TarInfo(nombre)
            if isinstance(dato, tuple):  # un enlace
                i.type, i.linkname = tarfile.SYMTYPE, dato[0]
                t.addfile(i)
            else:
                i.size = len(dato)
                t.addfile(i, io.BytesIO(dato))
    return b.getvalue()


class Portal:
    def __init__(self, cliente, url, datos, sesiones):
        self.c, self.url, self.datos, self.sesiones = cliente, url, datos, sesiones

    async def pide(self, rol, metodo, ruta, datos=None, cuerpo=None, estado=None):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.c.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos, data=cuerpo) as r:
            d = await r.json()
            if estado:
                assert r.status == estado, (metodo, ruta, rol, r.status, d)
            return r.status, d

    async def empezar(self, nombre, tam, rol="docente", estado=201):
        return (await self.pide(rol, "POST", "traidos", {"archivo": nombre, "tam": tam}, estado=estado))[1]

    async def subir(self, nombre, dato, rol="docente", trozo=1 << 20):
        i = (await self.empezar(nombre, len(dato), rol))["id"]
        for desde in range(0, len(dato), trozo):
            _, d = await self.pide(rol, "PUT", f"traidos/{i}/datos?desde={desde}", cuerpo=dato[desde:desde + trozo], estado=200)
        assert d["listo"] and d["recibido"] == len(dato), d
        return i

    async def ficha(self, i, rol="docente"):
        _, d = await self.pide(rol, "GET", "traidos", estado=200)
        return next((t for t in d["traidos"] if t["id"] == i), None)

    async def esperar(self, i, rol="docente", segundos=60):
        fin = time.time() + segundos
        while True:
            t = await self.ficha(i, rol)
            if not t or t["estado"] not in ("preparando", "copiando"):
                return t
            assert time.time() < fin, t
            await asyncio.sleep(.05)

    def carpeta(self, i):
        return self.datos / "traidos" / i

    async def escritorio(self, i, rol="docente"):
        _, d = await self.pide(rol, "GET", "estado", estado=200)
        return next((x for x in d["escritorios"] if x["id"] == i), None)

    def disco(self, i):
        """El volumen del escritorio en el almacén simulado, si está."""
        return next((self.datos / "discos-de-prueba").glob(f"*-{i}-g1.qcow2"), None)

    async def borrar(self, i, rol="docente"):
        await self.pide(rol, "DELETE", "traidos/" + i, estado=200)

    async def crear(self, i, rol="docente", estado=201, **k):
        datos = dict(nombre="Traído", so="linux", ram=2048, cpu=2, red="internet", firmware="bios", disco_bus="sata", tarjeta_red="e1000e", video="vga")
        datos.update(k)
        return (await self.pide(rol, "POST", f"traidos/{i}/crear", datos, estado=estado))[1]


def preparar(sesiones):
    def f(a):
        a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
        for usuario, rol, categoria in (("otro", "docente", "general"), ("ajeno", "gestor", "otra")):
            i = a.crear_persona(usuario, usuario.title(), "A", rol, categoria=categoria, cifrada="externa$$")[0]
            sesiones[usuario] = a.abrir_sesion(i)
        sesiones["_docente"] = a.uno("SELECT id FROM personas WHERE usuario='docente'")["id"]
    return f


class Entorno:
    """Una base, sus sesiones y los portales que se van arrancando sobre ella."""

    def __init__(self, datos, sesiones, cliente):
        self.datos, self.sesiones, self.cliente = datos, sesiones, cliente

    def arrancar(self):
        entorno = self

        class Uno:
            async def __aenter__(s):
                s.ctx = rust(entorno.datos)
                url = await s.ctx.__aenter__()
                return Portal(entorno.cliente, url, entorno.datos, entorno.sesiones)

            async def __aexit__(s, *a):
                return await s.ctx.__aexit__(*a)
        return Uno()


async def permisos(e, t):
    async with e.arrancar() as p:
        for rol, cod in ((None, 401), ("alumno", 403)):
            await p.pide(rol, "GET", "traidos", estado=cod)
            await p.pide(rol, "POST", "traidos", {"archivo": "a.vdi", "tam": 5}, estado=cod)
            await p.pide(rol, "POST", "traidos/aaaaaaaaaaaa/crear", {}, estado=cod)
            await p.pide(rol, "PUT", "traidos/aaaaaaaaaaaa/datos?desde=0", cuerpo=b"x", estado=cod)
            await p.pide(rol, "DELETE", "traidos/aaaaaaaaaaaa", estado=cod)
        i = (await p.empezar("C:\\fakepath\\mía.vdi", 2000))["id"]
        assert (await p.ficha(i))["archivo"] == "mía.vdi"
        for rol, ve in (("otro", False), ("ajeno", False), ("gestor", True), ("admin", True)):
            assert bool(await p.ficha(i, rol)) == ve, rol
            # Solo quien lo sube escribe en él y lo convierte en un escritorio suyo.
            await p.pide(rol, "PUT", f"traidos/{i}/datos?desde=0", cuerpo=b"x" * 10, estado=404)
            await p.crear(i, rol, estado=409 if ve else 404)
        await p.pide("otro", "DELETE", "traidos/" + i, estado=404)
        await p.pide("ajeno", "DELETE", "traidos/" + i, estado=404)
        for malo in ("..", "%2e%2e", "a" * 12, "AAAAAAAAAAAA/.."):
            assert (await p.pide("admin", "DELETE", "traidos/" + malo))[0] in (400, 404, 405, 501) and p.carpeta(i).exists(), malo
        await p.borrar(i, "gestor")
        assert not p.carpeta(i).exists()


async def topes(e, t):
    async with e.arrancar() as p:
        await p.empezar("a.vdi", 0, estado=400)
        await p.empezar("", 10, estado=400)
        await p.empezar("a.vdi", 202 * GIB, estado=413)
        await p.empezar("a.vdi", 1 << 62, estado=413)
        await p.empezar("a.vdi", 180 * GIB, estado=507)
        ids = [(await p.empezar(f"{n}.vdi", 100))["id"] for n in range(3)]
        await p.empezar("cuarto.vdi", 100, estado=409)
        # Trozos que no son lo que dicen
        await p.pide("docente", "PUT", f"traidos/{ids[0]}/datos?desde=0", cuerpo=b"x" * 101, estado=413)
        await p.pide("docente", "PUT", f"traidos/{ids[0]}/datos?desde=0", cuerpo=b"", estado=413)
        _, d = await p.pide("docente", "PUT", f"traidos/{ids[0]}/datos?desde=7", cuerpo=b"x", estado=409)
        assert d["recibido"] == 0
        for i in ids:
            await p.borrar(i)
        uno = p.sesiones["_docente"]
        await p.pide("admin", "POST", "cuotas", {"ambito": "persona", "clave": str(uno), "cuota": {"escritorios": 0}}, estado=200)
        _, d = await p.pide("docente", "POST", "traidos", {"archivo": "a.vdi", "tam": 100})
        assert _ == 409 and "escritorio" in d["error"], (_, d)
        await p.pide("admin", "POST", "cuotas", {"ambito": "persona", "clave": str(uno), "cuota": {}}, estado=200)


async def formatos(e, t):
    """Cada formato llega, se reconoce por su contenido, se convierte y el escritorio se queda con los mismos datos."""
    base = t / "base.raw"
    crudo(base)
    casos = {"qcow2": [], "vdi": [], "vmdk": [], "vpc": [], "vhdx": [], "raw": [], "vmdk-ova": ["-o", "subformat=streamOptimized"]}
    archivos = {}
    for nombre, extra in casos.items():
        formato = nombre.split("-")[0]
        sale = t / f"origen.{nombre}"
        img("convert", "-f", "raw", "-O", formato, *extra, base, sale)
        archivos[nombre] = sale.read_bytes()
    maquina = ova([("m.ovf", OVF.encode()), ("disco.vmdk", archivos.pop("vmdk-ova")), ("m.mf", b"SHA1(x)= 0")])
    archivos["ova"] = maquina
    hechos = []
    async with e.arrancar() as p:
        for nombre, dato in archivos.items():
            i = await p.subir(f"máquina.{'disco' if nombre == 'ova' else 'vdi'}", dato)  # la extensión no decide
            f = await p.esperar(i)
            assert f["estado"] == "listo", (nombre, f)
            info = f["info"]
            assert info["formato"].startswith({"qcow2": "QCOW2", "vdi": "VDI", "vmdk": "VMDK", "vpc": "VHD", "vhdx": "VHDX", "raw": "imagen sin formato", "ova": "VMDK"}[nombre]), info
            assert info["virtual_bytes"] >= 3 << 20 and info["ocupa"] > 0, info
            assert sorted(x.name for x in p.carpeta(i).iterdir() if x.name != "ova.json") == ["ficha.json", "salida.qcow2"], nombre
            if nombre == "ova":
                assert (info["ram"], info["cpu"], info["uefi"], info["windows"]) == (3072, 2, True, False), info
            if nombre in ("qcow2", "ova"):
                so = "win10" if nombre == "qcow2" else "linux"
                r = await p.crear(i, so=so, firmware="uefi" if nombre == "ova" else "bios")
                e_id = r["id"]
                assert await p.esperar(i) is None, nombre
                fila = await p.escritorio(e_id)
                assert fila["estado"] == "apagado", fila
                img("compare", "-f", "raw", "-F", "qcow2", base, p.disco(e_id))
                hechos.append((e_id, so, p.disco(e_id).name))
                assert not p.carpeta(i).exists()
            else:
                await p.borrar(i)
    with closing(sqlite3.connect(e.datos / "portal.db")) as db:
        for i, so, volumen in hechos:
            assert db.execute("SELECT so,volumen,disco_gb FROM escritorios WHERE id=?", (i,)).fetchone() == (so, volumen, 1)


async def hostiles(e, t):
    """Nada de esto llega a convertirse, y no queda más que la ficha con el motivo."""
    secreto = t / "secreto.raw"
    crudo(secreto, 1 << 20)
    casos = {}
    img("create", "-f", "qcow2", "-b", secreto, "-F", "raw", t / "padre.qcow2")
    casos["qcow2 con base"] = (t / "padre.qcow2").read_bytes()
    img("create", "-f", "qcow2", "-o", f"data_file={t/'datos.raw'},data_file_raw=on", t / "datos.qcow2", "1M")
    casos["qcow2 con data file"] = (t / "datos.qcow2").read_bytes()
    img("convert", "-f", "raw", "-O", "vmdk", secreto, t / "base.vmdk")
    img("create", "-f", "vmdk", "-b", t / "base.vmdk", "-F", "vmdk", t / "hijo.vmdk")
    casos["vmdk con padre"] = (t / "hijo.vmdk").read_bytes()
    casos["vmdk que es solo un descriptor"] = f'# Disk DescriptorFile\nversion=1\ncreateType="monolithicFlat"\nRW 2048 FLAT "{secreto}" 0\n'.encode().ljust(1024, b"\n")
    img("create", "-f", "qcow2", t / "enorme.qcow2", "500T")
    casos["tamaño virtual enorme"] = (t / "enorme.qcow2").read_bytes()
    img("convert", "-f", "raw", "-O", "qcow2", secreto, t / "entero.qcow2")
    casos["cortado"] = (t / "entero.qcow2").read_bytes()[:200_000]
    casos["cortado por los datos"] = (t / "entero.qcow2").read_bytes()[:900_000]
    casos["vmdk cortado"] = (t / "base.vmdk").read_bytes()[:600_000]
    img("convert", "-f", "raw", "-O", "vdi", secreto, t / "entero.vdi")
    casos["vdi cortado"] = (t / "entero.vdi").read_bytes()[:300_000]
    casos["texto que se llama qcow2"] = b"#!/bin/sh\necho hola\n" * 100
    bueno = (t / "base.vmdk").read_bytes()
    casos["ova con .."] = ova([("m.ovf", OVF.encode()), ("disco.vmdk", bueno), ("../fuera", b"x")])
    casos["ova con ruta absoluta"] = ova([("m.ovf", OVF.encode()), (str(t / "fuera"), b"x"), ("disco.vmdk", bueno)])
    casos["ova con enlace"] = ova([("m.ovf", OVF.encode()), ("disco.vmdk", (str(secreto),))])
    casos["ova con nombres repetidos"] = ova([("m.ovf", OVF.encode()), ("disco.vmdk", bueno), ("disco.vmdk", bueno)])
    entidades = OVF.replace('<?xml version="1.0"?>', '<?xml version="1.0"?><!DOCTYPE Envelope [<!ENTITY a SYSTEM "file:///etc/passwd">]>')
    casos["ovf con entidades"] = ova([("m.ovf", entidades.encode()), ("disco.vmdk", bueno)])
    casos["ova con disco que apunta fuera"] = ova([("m.ovf", OVF.encode()), ("disco.vmdk", (t / "padre.qcow2").read_bytes())])
    async with e.arrancar() as p:
        for nombre, dato in casos.items():
            i = await p.subir("x.qcow2", dato)
            f = await p.esperar(i)
            assert f["estado"] == "error" and f["aviso"], (nombre, f)
            print(f"    {nombre}: {f['aviso']}")
            assert [x.name for x in p.carpeta(i).iterdir()] == ["ficha.json"], (nombre, list(p.carpeta(i).iterdir()))
            await p.crear(i, estado=409)
            await p.borrar(i)
        assert not (t / "fuera").exists() and not (p.datos / "fuera").exists()


def falso(t, cuerpo):
    s = t / "qemu-falso"
    s.write_text(f'#!/bin/sh\n{cuerpo}\nexec {QEMU} "$@"\n')
    s.chmod(0o755)
    return str(s)


async def subida_y_cortes(e, t):
    base = t / "c.raw"
    crudo(base)
    img("convert", "-f", "raw", "-O", "qcow2", base, t / "c.qcow2")
    dato = (t / "c.qcow2").read_bytes()
    marca = t / "convirtiendo"
    lento = falso(t, f'[ "$1" = convert ] && {{ echo $$ > {marca}; exec sleep 30; }}')
    async with e.arrancar() as p:
        i = (await p.empezar("c.qcow2", len(dato)))["id"]
        await p.pide("docente", "PUT", f"traidos/{i}/datos?desde=0", cuerpo=dato[:1000], estado=200)
    # Se reinicia a media subida: sigue por donde iba.
    os.environ["VDI_PRUEBA_QEMU_IMG"] = lento
    async with e.arrancar() as p:
        f = await p.ficha(i)
        assert f["estado"] == "subiendo" and f["recibido"] == 1000, f
        await p.pide("docente", "PUT", f"traidos/{i}/datos?desde=1000", cuerpo=dato[1000:], estado=200)
        while not marca.exists():
            await asyncio.sleep(.05)
        await p.crear(i, estado=409)
        # Cancelar a media conversión mata la orden y lo quita todo.
        pid = int(marca.read_text())
        await p.borrar(i)
        for _ in range(100):
            if not p.carpeta(i).exists() and not Path(f"/proc/{pid}").exists():
                break
            await asyncio.sleep(.05)
        assert not p.carpeta(i).exists() and not Path(f"/proc/{pid}").exists()
        marca.unlink()
        i = await p.subir("c.qcow2", dato)
        while not marca.exists():
            await asyncio.sleep(.05)
        os.kill(int(marca.read_text()), signal.SIGSTOP)  # que no escriba nada más
        huerfano = int(marca.read_text())
    # Se reinicia a media conversión: se vuelve a hacer entera.
    os.kill(huerfano, signal.SIGKILL)
    del os.environ["VDI_PRUEBA_QEMU_IMG"]
    async with e.arrancar() as p:
        f = await p.esperar(i)
        assert f["estado"] == "listo", f
        await p.borrar(i)
    # Límite de tiempo
    os.environ["VDI_PRUEBA_QEMU_IMG"] = lento
    os.environ["VDI_PRUEBA_TRAER_SEGUNDOS"] = "1"
    async with e.arrancar() as p:
        i = await p.subir("c.qcow2", dato)
        f = await p.esperar(i)
        assert f["estado"] == "error" and "demasiado" in f["aviso"], f
        await p.borrar(i)
    del os.environ["VDI_PRUEBA_TRAER_SEGUNDOS"]
    # Lo que escribe la conversión está acotado aunque qemu-img se desmande.
    os.environ["VDI_PRUEBA_QEMU_IMG"] = falso(t, '[ "$1" = convert ] && { for a; do ult=$a; done; exec dd if=/dev/zero of="$ult" bs=1M count=4000; }')
    async with e.arrancar() as p:
        i = await p.subir("c.qcow2", dato)
        f = await p.esperar(i)
        assert f["estado"] == "error", f
        await p.borrar(i)
    del os.environ["VDI_PRUEBA_QEMU_IMG"]
    # No cabe el resultado junto al origen
    libre = t / "libre"
    libre.write_text(str(100 * GIB))
    os.environ["VDI_PRUEBA_LIBRE"] = str(libre)
    os.environ["VDI_PRUEBA_QEMU_IMG"] = falso(t, f'[ "$1" = measure ] && echo 1000 > {libre}')
    async with e.arrancar() as p:
        i = await p.subir("c.qcow2", dato)
        f = await p.esperar(i)
        assert f["estado"] == "error" and "sitio" in f["aviso"], f
        await p.borrar(i)
    del os.environ["VDI_PRUEBA_LIBRE"], os.environ["VDI_PRUEBA_QEMU_IMG"]


async def al_crear(e, t):
    """Falla el almacén, se reinicia a medias y se borra a la persona."""
    base = t / "d.raw"
    crudo(base)
    dato = base.read_bytes()
    discos = e.datos / "discos-de-prueba"
    async with e.arrancar() as p:
        i = await p.subir("d.img", dato)
        assert (await p.esperar(i))["estado"] == "listo"
        await p.crear(i, estado=400, ram=1)
        await p.crear(i, estado=400, firmware="otro")
        assert (await p.ficha(i))["estado"] == "listo"
        # El almacén no deja escribir: el escritorio desaparece y el disco sigue listo para reintentar.
        discos.chmod(0o500)
        r = await p.crear(i)
        f = await p.esperar(i)
        discos.chmod(0o700)
        assert f["estado"] == "listo" and f["aviso"] and not await p.escritorio(r["id"]), (f, await p.escritorio(r["id"]))
        r = await p.crear(i)
        assert await p.esperar(i) is None and (await p.escritorio(r["id"]))["estado"] == "apagado"
        j = await p.subir("d.img", dato)
        assert (await p.esperar(j))["estado"] == "listo"
        ya = r["id"]
    # Como si el portal se hubiera cerrado mientras se copiaba.
    ficha = json.loads((e.datos / "traidos" / j / "ficha.json").read_text())
    ficha.update(estado="copiando", escritorio=ya)
    (e.datos / "traidos" / j / "ficha.json").write_text(json.dumps(ficha))
    with closing(sqlite3.connect(e.datos / "portal.db")) as db, db:
        db.execute("UPDATE escritorios SET estado='copiando',volumen='' WHERE id=?", (ya,))
    async with e.arrancar() as p:
        f = await p.ficha(j)
        assert f["estado"] == "listo" and "interrumpió" in f["aviso"] and not await p.escritorio(ya), (f, await p.escritorio(ya))
    # Lo de quien ya no está, o lo abandonado, se va.
    ficha = json.loads((e.datos / "traidos" / j / "ficha.json").read_text())
    ficha["tocado"] = time.time() - 49 * 3600
    (e.datos / "traidos" / j / "ficha.json").write_text(json.dumps(ficha))
    async with e.arrancar() as p:
        assert await p.ficha(j) is None and not p.carpeta(j).exists()


async def disco_lleno(e, t):
    """El disco se llena al recibir (`/dev/full`), al convertir y, ya en el motor, al crear el escritorio."""
    base = t / "d.raw"
    crudo(base)
    dato = base.read_bytes()
    sin_sitio, libre = t / "sin-sitio", t / "libre"
    libre.write_text(str(100 * GIB))
    os.environ.update(VDI_PRUEBA_SIN_SITIO=str(sin_sitio), VDI_PRUEBA_LIBRE=str(libre))
    async with e.arrancar() as p:
        i = (await p.empezar("d.img", len(dato)))["id"]
        os.symlink("/dev/full", p.carpeta(i) / "origen")
        _, d = await p.pide("docente", "PUT", f"traidos/{i}/datos?desde=0", cuerpo=dato[:1 << 20], estado=507)
        assert "No queda sitio" in d["error"], d
        (p.carpeta(i) / "origen").unlink()
        f = await p.ficha(i)
        assert f["estado"] == "subiendo" and f["recibido"] == 0, f
        await p.borrar(i)
        i = await p.subir("d.img", dato)
        assert (await p.esperar(i))["estado"] == "listo"
        sin_sitio.touch()
        r = await p.crear(i)
        f = await p.esperar(i)
        assert f["estado"] == "listo" and "No queda sitio" in f["aviso"] and "papelera" in f["aviso"], f
        assert not await p.escritorio(r["id"]) and not p.disco(r["id"])
        sin_sitio.unlink()
        r = await p.crear(i)
        assert await p.esperar(i) is None and (await p.escritorio(r["id"]))["estado"] == "apagado"
    # `qemu-img` falla y el disco se ha quedado sin sitio mientras tanto.
    os.environ["VDI_PRUEBA_QEMU_IMG"] = falso(t, f'[ "$1" = convert ] && {{ echo 1000 > {libre}; exit 1; }}')
    async with e.arrancar() as p:
        i = await p.subir("d.img", dato)
        f = await p.esperar(i)
        assert f["estado"] == "error" and "No queda sitio" in f["aviso"], f
        await p.borrar(i)
    del os.environ["VDI_PRUEBA_QEMU_IMG"], os.environ["VDI_PRUEBA_LIBRE"], os.environ["VDI_PRUEBA_SIN_SITIO"]


async def una(prueba):
    sesiones_extra = {}
    async with portales(preparar(sesiones_extra)) as (a, original, datos, sesiones):
        sesiones.update(sesiones_extra)
        (datos / "discos-de-prueba").mkdir()
        with __import__("tempfile").TemporaryDirectory() as t:
            async with aiohttp.ClientSession() as cliente:
                await prueba(Entorno(datos, sesiones, cliente), Path(t))


async def main():
    assert QEMU, "Estas pruebas necesitan qemu-img."
    elegidas = sys.argv[2:] or "permisos topes formatos hostiles subida_y_cortes al_crear disco_lleno".split()
    for nombre in elegidas:
        print(nombre, flush=True)
        await una(globals()[nombre])
    print("traer disco: bien")


asyncio.run(main())
