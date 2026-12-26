"""Llevar una plantilla de un portal a otro (solo Rust): ida y vuelta con discos de verdad, permisos y archivos hostiles."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import tarfile
import tempfile
import time
import zlib

import aiohttp
from solo_base import portales, rust

QEMU, IO = shutil.which("qemu-img"), shutil.which("qemu-io")
GIB = 1 << 30
APARTE = Path(tempfile.mkdtemp())
LIBRE, LENTO, ORDEN = APARTE / "libre", APARTE / "lento", APARTE / "qemu-img"
LIBRE.write_text(str(10**12))
FALLA = APARTE / "falla"
# `convertir`: falla con el disco ya sin sitio. `indice`: convierte bien y lo siguiente que escribe el portal va a un disco lleno.
ORDEN.write_text(f'#!/bin/sh\nif [ "$1" = convert ] && [ -e "{FALLA}" ]; then\n  if [ "$(cat "{FALLA}")" = convertir ]; then echo 1000 > "{LIBRE}"; exit 1; fi\n  ln -s /dev/full pupitre.json\nfi\nif [ -e "{LENTO}" ]; then n=$(cat "{LENTO}"); if [ -z "$n" ]; then exec sleep 60; fi; sleep $n; fi\nexec "{QEMU}" "$@"\n')
ORDEN.chmod(0o755)
os.environ["VDI_PRUEBA_LIBRE"] = str(LIBRE)
SIN_SITIO = APARTE / "sin-sitio"
os.environ["VDI_PRUEBA_SIN_SITIO"] = str(SIN_SITIO)
AL_LEER = APARTE / "sin-sitio-al-leer"
os.environ["VDI_PRUEBA_SIN_SITIO_AL_LEER"] = str(AL_LEER)
os.environ["VDI_PRUEBA_QEMU_IMG"] = str(ORDEN)


def img(*args, cwd=None):
    return subprocess.run([QEMU, *map(str, args)], check=True, capture_output=True, cwd=cwd).stdout


def png(ancho=32, alto=18):
    def trozo(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    filas = b"".join(b"\0" + b"\x10\x80\xc0" * ancho for _ in range(alto))
    return b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)) + trozo(b"IDAT", zlib.compress(filas)) + trozo(b"IEND", b"")


VARIABLES = bytes(40) + b"_FVH" + os.urandom(2000)
VISORES = {"navegador": True, "programa": False, "rdp": False, "pantallas": 2, "rdp_usuario": ""}
CRITERIO = {"id": "abcdefgh", "texto": "Sale el secreto", "puntos": 5, "oculto": False, "pista": "Mira el archivo", "tiempo": 10,
            "comprobacion": {"tipo": "orden", "orden": "cat /srv/solucion", "espera": "42"}}


class Portal:
    def __init__(self, cliente, url, datos, sesiones):
        self.c, self.url, self.datos, self.sesiones = cliente, url, datos, sesiones
        self.despues = []  # lo que se mira en la base, ya parado: en marcha la tiene cogida

    def cabeceras(self, rol, **mas):
        h = {"Origin": self.url, **mas}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        return h

    async def pide(self, rol, metodo, ruta, datos=None, cuerpo=None, estado=None):
        if metodo == "POST" and datos is None:
            datos = {}
        async with self.c.request(metodo, self.url + "/api/" + ruta, headers=self.cabeceras(rol), json=datos, data=cuerpo) as r:
            d = await r.json()
            if estado:
                assert r.status == estado, (metodo, ruta, rol, r.status, d)
            return r.status, d

    async def bajar(self, i, rol="docente", **mas):
        async with self.c.get(f"{self.url}/api/viajeras/{i}/archivo", headers=self.cabeceras(rol, **mas)) as r:
            return r.status, r.headers, await r.read()

    def sql(self, orden, *v):
        db = sqlite3.connect(self.datos / "portal.db", timeout=10)
        try:
            with db:
                return db.execute(orden, v).fetchall()
        finally:
            db.close()

    def persona(self, usuario):
        return self.sesiones["_" + usuario]

    async def plantillas(self):
        return (await self.pide("admin", "GET", "estado", estado=200))[1]["plantillas"]

    async def ficha(self, i, rol="docente"):
        _, d = await self.pide(rol, "GET", "viajeras", estado=200)
        return next((t for t in d["viajeras"] if t["id"] == i), None)

    async def esperar(self, i, rol="docente", segundos=60):
        fin = time.time() + segundos
        while True:
            t = await self.ficha(i, rol)
            if not t or t["estado"] not in ("preparando", "comprobando", "guardando"):
                return t
            assert time.time() < fin, t
            await asyncio.sleep(.05)

    async def sacar(self, plantilla, rol="docente", estado=202, **datos):
        return (await self.pide(rol, "POST", f"plantillas/{plantilla}/sacar", datos, estado=estado))[1].get("id")

    async def subir(self, dato, rol="docente", nombre="una.pupitre-plantilla", trozo=1 << 19):
        i = (await self.pide(rol, "POST", "viajeras", {"archivo": nombre, "tam": len(dato)}, estado=201))[1]["id"]
        for desde in range(0, len(dato), trozo):
            _, d = await self.pide(rol, "PUT", f"viajeras/{i}/datos?desde={desde}", cuerpo=dato[desde:desde + trozo], estado=200)
        assert d["listo"] and d["recibido"] == len(dato), d
        return i

    async def borrar(self, i, rol="docente"):
        await self.pide(rol, "DELETE", "viajeras/" + i, estado=200)

    def carpeta(self, i):
        return self.datos / "viajeras" / i

    def volumenes(self):
        return sorted(x.name for x in (self.datos / "discos-de-prueba").iterdir())


def personas(sesiones):
    def f(a):
        a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
        for usuario, rol, categoria in (("otro", "docente", "general"), ("ajeno", "gestor", "otra")):
            i = a.crear_persona(usuario, usuario.title(), "A", rol, categoria=categoria, cifrada="externa$$")[0]
            sesiones[usuario] = a.abrir_sesion(i)
        for usuario in ("docente", "otro"):
            sesiones["_" + usuario] = a.uno("SELECT id FROM personas WHERE usuario=?", usuario)["id"]
    return f


def sembrar(datos):
    """Una plantilla de Windows y otra de Linux que cuelga de ella, como al guardar la segunda desde la primera."""
    d = datos / "discos-de-prueba"
    d.mkdir()
    crudo = APARTE / "base.raw"
    with open(crudo, "wb") as f:
        f.write(os.urandom(2 << 20))
        f.truncate(16 << 20)
    img("convert", "-f", "raw", "-O", "qcow2", crudo, d / "vdi-plantilla-base.qcow2")
    img("create", "-f", "qcow2", "-b", "vdi-plantilla-base.qcow2", "-F", "qcow2", "vdi-plantilla-hija.qcow2", cwd=d)
    subprocess.run([IO, "-f", "qcow2", "-c", "write -P 0x5a 1M 128k", "-c", "write -P 0x33 9M 64k", str(d / "vdi-plantilla-hija.qcow2")], check=True, capture_output=True)
    (d / "vdi-plantilla-hija-vars.fd").write_bytes(VARIABLES)
    (datos / "portadas").mkdir()
    (datos / "portadas" / "bbbbbbbbbbbb.jpg").write_bytes(png())
    db = sqlite3.connect(datos / "portal.db")
    with db:
        uno = db.execute("SELECT id FROM personas WHERE usuario='docente'").fetchone()[0]
        otro = db.execute("SELECT id FROM personas WHERE usuario='otro'").fetchone()[0]
        for i, nombre, volumen, equipo, nvram, windows, portada in (
                ("aaaaaaaaaaaa", "Base con Windows", "vdi-plantilla-base.qcow2", {"so": "win10", "firmware": "bios", "disco_bus": "sata", "tarjeta_red": "e1000e", "video": "vga"}, "", json.dumps(VISORES), None),
                ("bbbbbbbbbbbb", "Redes <b>2º</b>", "vdi-plantilla-hija.qcow2", {"so": "linux", "firmware": "uefi", "disco_bus": "virtio", "tarjeta_red": "virtio", "video": "virtio"}, "vdi-plantilla-hija-vars.fd", "", 1)):
            db.execute("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,equipo,nvram,windows,portada) VALUES(?,?,?,?,'lista',1,?,?,?,?,?)",
                       (i, nombre, "Para practicar", volumen, uno, json.dumps(equipo), nvram, windows, portada))
        for i, autor, titulo in (("p1", uno, "La mía"), ("p2", otro, "La de otra persona")):
            db.execute("INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado) VALUES(?,?,?,'bbbbbbbbbbbb',?,?,1,1)",
                       (i, titulo, "Haz esto", json.dumps([CRITERIO]), autor))
    db.close()


@asynccontextmanager
async def portal(cliente, sembrado=False):
    sesiones = {}
    async with portales(personas(sesiones)) as (_, _, datos, de_rol):
        sesiones.update(de_rol)
        if sembrado:
            sembrar(datos)
        else:
            (datos / "discos-de-prueba").mkdir()
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            yield p
        for f in p.despues:
            f()


def abrir(dato):
    with tarfile.open(fileobj=io.BytesIO(dato), mode="r:") as t:
        return [(x.name, t.extractfile(x).read()) for x in t.getmembers()]


def cerrar(partes):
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


def cambiar(dato, indice=None, **partes):
    """El mismo archivo con otras partes, y el índice puesto al día: así se llega a las comprobaciones de dentro."""
    l = dict(abrir(dato))
    x = json.loads(l.pop("pupitre.json"))
    for nombre, nuevo in partes.items():
        l[nombre.replace("_", ".")] = nuevo
    x["partes"] = [{"nombre": n, "bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()} for n, d in l.items()]
    x.update(indice or {})
    return cerrar([("pupitre.json", json.dumps(x).encode()), *l.items()])


async def permisos(a):
    for rol, cod in ((None, 401), ("alumno", 403)):
        await a.pide(rol, "GET", "viajeras", estado=cod)
        await a.pide(rol, "POST", "viajeras", {"archivo": "a", "tam": 5}, estado=cod)
        await a.pide(rol, "POST", "viajeras/ajuste", {"docentes": True}, estado=cod)
        await a.pide(rol, "POST", "viajeras/aaaaaaaaaaaa/guardar", estado=cod)
        await a.pide(rol, "PUT", "viajeras/aaaaaaaaaaaa/datos?desde=0", cuerpo=b"x", estado=cod)
        await a.pide(rol, "DELETE", "viajeras/aaaaaaaaaaaa", estado=cod)
        await a.pide(rol, "POST", "plantillas/bbbbbbbbbbbb/sacar", estado=cod)
        assert (await a.bajar("aaaaaaaaaaaa", rol))[0] == cod
    for rol in ("otro", "ajeno"):
        await a.sacar("bbbbbbbbbbbb", rol, estado=404)
    await a.sacar("nohay", estado=404)
    await a.sacar("bbbbbbbbbbbb", estado=400, ram=999)
    await a.pide("docente", "POST", "viajeras/ajuste", {"docentes": False}, estado=403)
    await a.pide("admin", "POST", "viajeras/ajuste", {"docentes": False}, estado=200)
    assert (await a.pide("docente", "GET", "viajeras"))[1]["puede_sacar"] is False
    await a.sacar("bbbbbbbbbbbb", estado=403)
    await a.sacar("bbbbbbbbbbbb", "gestor", estado=403)
    i = await a.sacar("bbbbbbbbbbbb", "admin")
    await a.esperar(i, "admin")
    await a.borrar(i, "admin")
    await a.pide("admin", "POST", "viajeras/ajuste", {"docentes": True}, estado=200)
    i = await a.sacar("bbbbbbbbbbbb", "gestor")
    await a.esperar(i, "gestor")
    await a.borrar(i, "gestor")


async def sacar(a):
    d = a.datos / "discos-de-prueba"
    antes = {x.name: x.read_bytes() for x in d.iterdir()}
    llano = APARTE / "llano.raw"
    img("convert", "-f", "qcow2", "-O", "raw", d / "vdi-plantilla-hija.qcow2", llano)
    i = await a.sacar("bbbbbbbbbbbb", practicas=True, ram=4096, cpu=4)
    t = await a.esperar(i)
    assert t["estado"] == "listo" and t["info"]["practicas"] == ["La mía"], t
    await a.sacar("bbbbbbbbbbbb", estado=409)
    for rol in ("otro", "gestor", "admin", "ajeno"):
        assert (await a.bajar(i, rol))[0] == 404, rol
    estado, h, dato = await a.bajar(i)
    assert estado == 200 and len(dato) == t["tam"] == int(h["Content-Length"]) and h["Accept-Ranges"] == "bytes", (estado, len(dato), t)
    assert "Redes%20%3Cb%3E2%C2%BA%3C%2Fb%3E.pupitre-plantilla" in h["Content-Disposition"], h
    # Se reanuda por donde iba, aunque el corte caiga en mitad de una cabecera.
    for corte in (1, 700, len(dato) // 2, len(dato) - 1):
        e, c, resto = await a.bajar(i, Range=f"bytes={corte}-", **{"If-Range": h["ETag"]})
        assert e == 206 and resto == dato[corte:] and c["Content-Range"] == f"bytes {corte}-{len(dato) - 1}/{len(dato)}", (e, corte)
    assert (await a.bajar(i, Range=f"bytes={len(dato)}-"))[0] == 416
    assert (await a.bajar(i, Range="bytes=5-", **{"If-Range": '"otro"'}))[2] == dato
    partes = abrir(dato)
    assert [n for n, _ in partes] == ["pupitre.json", "disco.qcow2", "portada.jpg", "variables.fd", "practicas.json"], partes
    l = dict(partes)
    x = json.loads(l["pupitre.json"])
    assert (x["formato"], x["version"], x["nombre"], x["uefi"], x["ram"], x["cpu"], x["tam"]) == ("pupitre-plantilla", 1, "Redes <b>2º</b>", True, 4096, 4, 16 << 20), x
    for p in x["partes"]:
        assert p["bytes"] == len(l[p["nombre"]]) and p["sha256"] == hashlib.sha256(l[p["nombre"]]).hexdigest(), p
    assert l["variables.fd"] == VARIABLES
    (APARTE / "junto.qcow2").write_bytes(l["disco.qcow2"])
    info = json.loads(img("info", "--output=json", APARTE / "junto.qcow2"))
    assert "backing-filename" not in info and info["virtual-size"] == 16 << 20, info
    img("compare", "-f", "raw", "-F", "qcow2", llano, APARTE / "junto.qcow2")
    assert {x.name: x.read_bytes() for x in d.iterdir()} == antes, "se ha tocado el original"
    assert not list(a.carpeta(i).glob("capa*"))
    practicas = json.loads(l["practicas.json"])
    assert [p["titulo"] for p in practicas] == ["La mía"] and "id" not in practicas[0]["criterios"][0], practicas
    for nada in (b"docente", b"otro", b"La de otra persona", b"Docente", b"vdi-plantilla", b"abcdefgh"):
        assert nada not in l["pupitre.json"] + l["practicas.json"], nada
    await a.borrar(i)
    assert not a.carpeta(i).exists()
    # Sin prácticas, y con los visores de un Windows preparado.
    j = await a.sacar("aaaaaaaaaaaa")
    await a.esperar(j)
    windows = (await a.bajar(j))[2]
    await a.borrar(j)
    x = json.loads(dict(abrir(windows))["pupitre.json"])
    assert x["visores"] == VISORES and [p["nombre"] for p in x["partes"]] == ["disco.qcow2"], x
    return dato, windows, llano


async def traer(b, dato, windows, llano):
    i = await b.subir(dato, "otro")
    t = await b.esperar(i, "otro")
    assert t["estado"] == "listo", t
    assert t["info"]["nombre"] == "Redes <b>2º</b>" and t["info"]["practicas"] == ["La mía"] and t["info"]["portada"], t
    assert not (b.carpeta(i) / "origen").exists() and b.volumenes() == []
    await b.pide("docente", "POST", f"viajeras/{i}/guardar", estado=404)
    await b.pide("admin", "POST", f"viajeras/{i}/guardar", estado=409)
    await b.pide("otro", "POST", f"viajeras/{i}/guardar", {"nombre": "x" * 41}, estado=400)
    _, r = await b.pide("otro", "POST", f"viajeras/{i}/guardar", {"nombre": "Redes traída", "detalle": "Del otro centro"}, estado=202)
    t = await b.esperar(i, "otro")
    assert t is None and not b.carpeta(i).exists(), t
    n = r["id"]
    assert n != "bbbbbbbbbbbb"
    _, e = await b.pide("docente", "GET", "estado", estado=200)
    assert n not in [p["id"] for p in e["plantillas"]], "no se comparte con nadie"
    disco = dict(abrir(dato))["disco.qcow2"]

    def base():
        nombre, volumen, estado, dueno, equipo, nvram, portada = b.sql("SELECT nombre,volumen,estado,dueno,equipo,nvram,portada FROM plantillas WHERE id=?", n)[0]
        assert (nombre, estado, dueno) == ("Redes traída", "lista", b.persona("otro")) and portada, (nombre, estado, dueno, portada)
        assert json.loads(equipo) == {"so": "linux", "firmware": "uefi", "tpm": 0, "disco_bus": "virtio", "tarjeta_red": "virtio", "video": "virtio"}
        assert volumen == f"vdi-plantilla-{n}.qcow2" and nvram.startswith(f"vdi-plantilla-{n}-")
        d = b.datos / "discos-de-prueba"
        img("compare", "-f", "raw", "-F", "qcow2", llano, d / volumen)
        assert (d / volumen).read_bytes() == disco and (d / nvram).read_bytes() == VARIABLES
        foto = b.datos / "portadas" / f"{n}.jpg"
        assert foto.read_bytes().startswith(b"\xff\xd8")
        l = b.sql("SELECT titulo,autor,revisar,criterios FROM practicas WHERE plantilla=?", n)
        assert [(x[0], x[1], x[2]) for x in l] == [("La mía", b.persona("otro"), 1)], l
        assert json.loads(l[0][3])[0]["id"] != "abcdefgh" and json.loads(l[0][3])[0]["pista"] == "Mira el archivo"
        assert b.sql("SELECT count(*) FROM compartido WHERE tipo='plantilla' AND objeto=?", n)[0][0] == 0

    b.despues.append(base)
    # El de Windows, sin guardar prácticas: entran los visores.
    j = await b.subir(windows)
    await b.esperar(j)
    _, r = await b.pide("docente", "POST", f"viajeras/{j}/guardar", estado=202)
    await b.esperar(j)
    w = r["id"]

    def visores():
        assert json.loads(b.sql("SELECT windows FROM plantillas WHERE id=?", w)[0][0]) == VISORES

    b.despues.append(visores)


async def hostiles(b, dato):
    base = b.volumenes()
    filas = len(await b.plantillas())
    partes = abrir(dato)
    l = dict(partes)
    indice = json.loads(l["pupitre.json"])

    async def rechazo(malo, *dice):
        i = await b.subir(malo)
        t = await b.esperar(i)
        assert t["estado"] == "error" and all(x in t["aviso"] for x in dice), (t["aviso"], dice)
        assert sorted(x.name for x in b.carpeta(i).iterdir()) == ["ficha.json"], list(b.carpeta(i).iterdir())
        await b.pide("docente", "POST", f"viajeras/{i}/guardar", estado=409)
        await b.borrar(i)

    disco = l["disco.qcow2"]
    await rechazo(dato[:len(dato) // 2], "cortado")
    await rechazo(os.urandom(4096), "plantilla")
    cambiado = bytearray(dato)
    cambiado[dato.index(disco) + len(disco) - 100] ^= 1
    await rechazo(bytes(cambiado), "resumen")
    await rechazo(cerrar([*partes, ("de_mas.bin", b"x")]), "no es como lo que dice")
    await rechazo(cambiar(dato, otra_cosa=b"x"), "no se esperan")
    await rechazo(cerrar([*partes, ("../fuera", b"x")]), "rutas")
    await rechazo(cerrar([*partes, ("/etc/fuera", b"x")]), "rutas")
    await rechazo(cerrar([*partes, ("DISCO.QCOW2", disco)]), "repetidas")
    await rechazo(cerrar([*partes, ("enlace", ("/etc/passwd",))]), "enlaces")
    await rechazo(cerrar(partes[1:] + partes[:1]), "no es una plantilla")
    await rechazo(cambiar(dato, {"version": 2, "novedad": True}), "versión 2", "Actualiza")
    await rechazo(cambiar(dato, {"sobra": 1}), "no es una plantilla")
    await rechazo(cambiar(dato, {"ram": 123456}), "no se admite")
    await rechazo(cambiar(dato, {"equipo": {**indice["equipo"], "disco_bus": "<script>"}}), "no se admite")
    await rechazo(cambiar(dato, {"nombre": "x" * 500}), "nombre")
    await rechazo(cambiar(dato, {"visores": {"rdp_usuario": "a"}}), "no se admite")
    await rechazo(cambiar(dato, {"tam": 1 << 60}), "máximo")
    await rechazo(cambiar(dato, {"tam": 8 << 20}), "no mide")
    for hondo in (b"[" * 60000, b'{"a":' * 12000):
        await rechazo(cerrar([("pupitre.json", hondo), *partes[1:]]), "no es una plantilla")
    await rechazo(cerrar([("pupitre.json", b" " * (70 << 10)), *partes[1:]]), "demasiado grande")
    await rechazo(cambiar(dato, practicas_json=b"[" * 100000), "prácticas")
    await rechazo(cambiar(dato, practicas_json=json.dumps([{"titulo": "a", "criterios": [{"comprobacion": {"tipo": "no"}}]}]).encode()), "prácticas")
    await rechazo(cambiar(dato, portada_jpg=b"<svg onload=alert(1)>"), "imagen")
    await rechazo(cambiar(dato, variables_fd=bytes(5000)), "UEFI")
    # Una suma de control «en binario» no tira la comprobación.
    roto = bytearray(dato)
    roto[148] = 0x80
    await rechazo(bytes(roto), "cortado")
    # Un disco que apunta a un archivo del servidor, o que ni es qcow2.
    secreto = APARTE / "secreto.raw"
    secreto.write_bytes(os.urandom(1 << 20))
    fuera = APARTE / "fuera.qcow2"
    img("create", "-f", "qcow2", "-b", secreto, "-F", "raw", fuera, "16M")
    await rechazo(cambiar(dato, disco_qcow2=fuera.read_bytes()))
    # Tampoco unas variables UEFI que son un qcow2 que apunta fuera, disfrazado de firmware.
    disfraz = bytearray(fuera.read_bytes())
    disfraz[40:44] = b"_FVH"
    await rechazo(cambiar(dato, variables_fd=bytes(disfraz)), "UEFI")
    # Ni otro formato de disco con la marca puesta en su sitio: las variables de verdad empiezan con ceros.
    for marca in (b"KDMV", b"QED\0", b"conectix"):
        otro = marca + bytes(40 - len(marca)) + b"_FVH" + bytes(2000)
        await rechazo(cambiar(dato, variables_fd=otro), "UEFI")
    img("create", "-f", "qcow2", "-o", f"data_file={APARTE / 'datos.raw'}", APARTE / "conaparte.qcow2", "16M")
    await rechazo(cambiar(dato, disco_qcow2=(APARTE / "conaparte.qcow2").read_bytes()))
    await rechazo(cambiar(dato, disco_qcow2=secreto.read_bytes()))
    await rechazo(cambiar(dato, disco_qcow2=disco[:len(disco) - (1 << 20)]))
    assert b.volumenes() == base and len(await b.plantillas()) == filas


async def apuros(a, b, dato):
    # Sin sitio: ni al sacar, ni al empezar a subir, ni al recibir.
    LIBRE.write_text(str(GIB))
    await a.sacar("bbbbbbbbbbbb", estado=507)
    await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 1000}, estado=507)
    LIBRE.write_text(str(10**12))
    i = (await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 100}, estado=201))[1]["id"]
    LIBRE.write_text(str(GIB))
    await b.pide("docente", "PUT", f"viajeras/{i}/datos?desde=0", cuerpo=b"x" * 100, estado=507)
    LIBRE.write_text(str(10**12))
    await b.pide("docente", "PUT", f"viajeras/{i}/datos?desde=0", cuerpo=b"x" * 101, estado=413)
    _, d = await b.pide("docente", "PUT", f"viajeras/{i}/datos?desde=7", cuerpo=b"x", estado=409)
    assert d["recibido"] == 0
    await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 300 * GIB}, estado=413)
    mas = [(await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 100}, estado=201))[1]["id"] for _ in range(2)]
    await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 100}, estado=409)
    for x in (i, *mas):
        await b.borrar(x)
    # Cuota de plantillas
    uno = str(b.persona("docente"))
    await b.pide("admin", "POST", "cuotas", {"ambito": "persona", "clave": uno, "cuota": {"plantillas": 0}}, estado=200)
    _, d = await b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": 100}, estado=409)
    assert "plantilla" in d["error"], d
    await b.pide("admin", "POST", "cuotas", {"ambito": "persona", "clave": uno, "cuota": {}}, estado=200)
    # Cancelar mientras trabaja: no queda nada.
    LENTO.touch()
    i = await a.sacar("bbbbbbbbbbbb")
    await asyncio.sleep(.5)
    assert (await a.ficha(i))["estado"] == "preparando"
    await a.borrar(i)
    j = await b.subir(dato)
    await asyncio.sleep(.5)
    assert (await b.ficha(j))["estado"] == "comprobando"
    await b.borrar(j)
    LENTO.unlink()
    fin = time.time() + 20
    while a.carpeta(i).exists() or b.carpeta(j).exists():
        assert time.time() < fin, "no se ha limpiado"
        await asyncio.sleep(.05)


async def disco_lleno(b, dato):
    """El disco se llena de verdad (`/dev/full`) al recibir y al sacar las partes, y el motor, al guardar."""
    nueva = lambda: b.pide("docente", "POST", "viajeras", {"archivo": "a", "tam": len(dato)}, estado=201)
    i = (await nueva())[1]["id"]
    os.symlink("/dev/full", b.carpeta(i) / "origen")
    _, d = await b.pide("docente", "PUT", f"viajeras/{i}/datos?desde=0", cuerpo=dato[:1 << 19], estado=507)
    assert "No queda sitio" in d["error"], d
    (b.carpeta(i) / "origen").unlink()
    f = await b.ficha(i)
    assert f["estado"] == "subiendo" and f["recibido"] == 0, f
    os.symlink("/dev/full", b.carpeta(i) / "disco.qcow2")
    for desde in range(0, len(dato), 1 << 19):
        await b.pide("docente", "PUT", f"viajeras/{i}/datos?desde={desde}", cuerpo=dato[desde:desde + (1 << 19)], estado=200)
    f = await b.esperar(i)
    assert f["estado"] == "error" and "No queda sitio" in f["aviso"], f
    assert [x.name for x in b.carpeta(i).iterdir()] == ["ficha.json"]
    await b.borrar(i)
    antes, plantillas = b.volumenes(), len(await b.plantillas())
    j = await b.subir(dato)
    await b.esperar(j)
    SIN_SITIO.touch()
    await b.pide("docente", "POST", f"viajeras/{j}/guardar", {"nombre": "No cabe"}, estado=202)
    f = await b.esperar(j)
    assert f["estado"] == "listo" and "No queda sitio" in f["aviso"] and "papelera" in f["aviso"], f
    assert b.volumenes() == antes and len(await b.plantillas()) == plantillas
    SIN_SITIO.unlink()
    await b.pide("docente", "POST", f"viajeras/{j}/guardar", {"nombre": "Ahora sí"}, estado=202)
    assert await b.esperar(j) is None


async def sacar_lleno(a):
    """El disco se llena al copiar las capas, al convertir y al escribir lo que acompaña al disco."""
    for como in ("copiar", "convertir", "indice"):
        if como == "copiar":
            AL_LEER.touch()
        else:
            FALLA.write_text(como)
        i = await a.sacar("bbbbbbbbbbbb")
        f = await a.esperar(i)
        assert f["estado"] == "error" and "No queda sitio" in f["aviso"], (como, f)
        assert [x.name for x in a.carpeta(i).iterdir()] == ["ficha.json"], como
        AL_LEER.unlink(missing_ok=True)
        FALLA.unlink(missing_ok=True)
        LIBRE.write_text(str(10**12))
        await a.borrar(i)


async def arranques(cliente):
    """Si el portal se para a mitad: lo que se preparaba se da por perdido y lo que se guardaba se puede repetir."""
    sesiones = {}
    async with portales(personas(sesiones)) as (_, _, datos, de_rol):
        sesiones.update(de_rol)
        sembrar(datos)
        LENTO.touch()
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            i = await p.sacar("bbbbbbbbbbbb")
            await asyncio.sleep(.5)
        LENTO.unlink()
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            t = await p.ficha(i)
            assert t["estado"] == "error" and "interrumpi" in t["aviso"], t
            assert [x.name for x in p.carpeta(i).iterdir()] == ["ficha.json"]
            await p.borrar(i)
            i = await p.sacar("bbbbbbbbbbbb")
            await p.esperar(i)
            dato = (await p.bajar(i))[2]
            await p.borrar(i)
            j = await p.subir(dato)
            await p.esperar(j)
        f = datos / "viajeras" / j / "ficha.json"
        x = json.loads(f.read_text())
        x.update(estado="guardando", plantilla="cccccccccccc")
        f.write_text(json.dumps(x))
        p.sql("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES('cccccccccccc','A medias','','vdi-plantilla-cccccccccccc.qcow2','guardando',1,?)", p.persona("docente"))
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            t = await p.ficha(j)
            assert t["estado"] == "listo" and "interrumpi" in t["aviso"], t
            assert "cccccccccccc" not in [x["id"] for x in await p.plantillas()]
        # Caduca solo, y se va con la cuenta.
        # Borrada mientras se prepara: el archivo sale entero de lo ya copiado, o se dice que ha cambiado.
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            LENTO.write_text("2")
            k = await p.sacar("bbbbbbbbbbbb")
            await asyncio.sleep(.5)
            await p.pide("docente", "POST", "plantillas/bbbbbbbbbbbb/borrar", {"arrastrar": 0, "despliegues": 0}, estado=200)
            t = await p.esperar(k)
            LENTO.unlink()
            assert t["estado"] == "listo" or "ha cambiado" in t["aviso"], t
            assert not list(p.carpeta(k).glob("capa*"))
            await p.borrar(k)
            assert not p.carpeta(k).exists()
        x = json.loads(f.read_text())
        x["tocado"] -= 49 * 3600
        f.write_text(json.dumps(x))
        async with rust(datos) as url:
            p = Portal(cliente, url, datos, sesiones)
            assert await p.ficha(j) is None and not p.carpeta(j).exists()


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portal(cliente, sembrado=True) as a, portal(cliente) as b:
            await permisos(a)
            dato, windows, llano = await sacar(a)
            await traer(b, dato, windows, llano)
            await hostiles(b, dato)
            await apuros(a, b, dato)
            await disco_lleno(b, dato)
            await sacar_lleno(a)
        await arranques(cliente)
    print("plantillas viajeras: bien")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(APARTE, ignore_errors=True)
