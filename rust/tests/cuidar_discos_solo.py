"""Comprobar, reparar y compactar discos: permisos, qcow2 de verdad pequeños, cortes a medias y alguien que llega."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import tempfile
import time

import aiohttp
from papelera import preparar
from solo_base import portales, rust

MB = 1 << 20


def qemu(*args, donde):
    return subprocess.run(args, cwd=donde, check=True, capture_output=True).stdout


def crear(c, nombre, base=True):
    """Una capa con datos escritos, puestos a cero y descartados: compactada ocupa bastante menos."""
    qemu("qemu-img", "create", "-q", "-f", "qcow2", *(("-F", "qcow2", "-b", "vdi-base") if base else ()), nombre, "64M", donde=c)
    ordenes = ("write -P 9 1M 8M", "write -P 0 2M 1M", "write -P 5 20M 8M", "discard 20M 8M")
    qemu("qemu-io", "-f", "qcow2", *(x for o in ordenes for x in ("-c", o)), nombre, donde=c)


def referencias(b):
    tabla = struct.unpack_from(">Q", b, 48)[0]
    return struct.unpack_from(">Q", b, tabla)[0], struct.unpack_from(">I", b, 20)[0]


def romper(ruta):
    b = bytearray(ruta.read_bytes())
    bloque, bits = referencias(b)
    l2 = struct.unpack_from(">Q", b, struct.unpack_from(">Q", b, 40)[0])[0] & 0x00fffffffffffe00
    dato = next(e for i in range(1 << (bits - 3)) if (e := struct.unpack_from(">Q", b, l2 + i * 8)[0] & 0x00fffffffffffe00))
    struct.pack_into(">H", b, bloque + (dato >> bits) * 2, 0)
    ruta.write_bytes(b)


def perder(ruta):
    b = bytearray(ruta.read_bytes())
    bloque, bits = referencias(b)
    n = len(b) >> bits
    b.extend(bytes(((n + 2) << bits) - len(b)))
    struct.pack_into(">HH", b, bloque + n * 2, 1, 1)
    ruta.write_bytes(b)


def llenar(datos):
    c = datos / "discos-de-prueba"
    c.mkdir()
    qemu("qemu-img", "create", "-q", "-f", "qcow2", "vdi-base", "64M", donde=c)
    qemu("qemu-io", "-f", "qcow2", "-c", "write -P 7 0 4M", "vdi-base", donde=c)
    for n in ("vdi-e", "vdi-f", "vdi-g"):
        crear(c, n)
    perder(c / "vdi-f")
    romper(c / "vdi-g")
    return c


def huella(ruta):
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def contenido(c, nombre, donde):
    """Lo que vería la máquina, con su base debajo."""
    destino = donde / "plano"
    qemu("qemu-img", "convert", "-O", "raw", nombre, str(destino), donde=c)
    return huella(destino)


class Portal:
    def __init__(self, cliente, base, sesiones, datos):
        self.cliente, self.base, self.sesiones, self.datos = cliente, base, sesiones, datos

    async def __call__(self, ruta, d=None, rol="admin", cod=200, metodo=None):
        h = {"Origin": self.base}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        metodo = metodo or ("GET" if d is None else "POST")
        async with self.cliente.request(metodo, self.base + "/api/" + ruta, headers=h, json=d) as r:
            res = await r.json()
            assert r.status == cod, (ruta, rol, cod, r.status, res)
            return res

    async def disco(self, i, cual=1):
        x = await self("cuidado/discos")
        return next(d for d in x["discos"] if d["id"] == i and d["cual"] == cual)

    async def acabado(self, i):
        for _ in range(600):
            x = await self.disco(i)
            if not x["pedido"] and not x["haciendo"]:
                return x
            await asyncio.sleep(.05)
        raise AssertionError(("no termina", x))

    async def hacer(self, i, accion, **d):
        await self(f"cuidado/discos/{i}/{accion}", d, cod=202)
        return await self.acabado(i)

    def fila(self, sql, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=10)) as db:
            return db.execute(sql, args).fetchone()

    def cambiar(self, sql, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=10)) as db, db:
            db.execute(sql, args)

    def escritorio(self, i="e"):
        return self.fila("SELECT volumen,generacion,estado FROM escritorios WHERE id=?", i)


def parar(pasos, nombre):
    (pasos / f"{nombre}.llega").unlink(missing_ok=True)
    (pasos / f"{nombre}.para").touch()


async def llega(pasos, nombre):
    for _ in range(600):
        if (pasos / f"{nombre}.llega").exists():
            return
        await asyncio.sleep(.02)
    raise AssertionError("no llega a " + nombre)


async def permisos_y_estados(cliente, pasos, t):
    async with portales(preparar) as (a, _, datos, sesiones):
        c = llenar(datos)
        antes = {n: huella(c / n) for n in ("vdi-base", "vdi-e", "vdi-f", "vdi-g")}
        vistos = contenido(c, "vdi-e", t)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            noche = dict(comprobar=False, compactar=False, hora="01:00", horas=4)
            for rol, cod in (("gestor", 403), ("docente", 403), ("alumno", 403), (None, 401)):
                await p("cuidado/discos", rol=rol, cod=cod)
                await p("cuidado/discos", noche, rol=rol, cod=cod)
                # El de otra categoría no existe para quien no lo alcanza, tampoco para saber que hay un disco
                fuera = cod if rol is None else 404
                await p("cuidado/discos/g", rol=rol, cod=fuera)
                for accion in ("comprobar", "compactar", "reparar", "soltar"):
                    await p(f"cuidado/discos/g/{accion}", {"confirmar": True}, rol=rol, cod=fuera)
            # Quien lo ve sin ser de gestión ni administración, tampoco puede
            await p("cuidado/discos/e", rol="alumno", cod=403)
            for accion in ("comprobar", "compactar", "reparar", "soltar"):
                await p(f"cuidado/discos/e/{accion}", {"confirmar": True}, rol="alumno", cod=403)
            x = await p("cuidado/discos/e", rol="gestor")
            assert x["base"] and x["estado"] == "apagado" and x["previsto"] == -1 and x["comprobado"] == 0 and x["libre"] > 0, x
            await p("cuidado/discos/no-existe", cod=404)
            x = await p("cuidado/discos")
            assert x["ajustes"] == dict(comprobar=True, compactar=False, hora="01:00", horas=4) and x["disponible"], x
            for malo in (dict(noche, hora="25:00"), dict(noche, horas=0), dict(noche, horas=13), dict(noche, compactar="si"), {}):
                await p("cuidado/discos", malo, cod=400)
            await p("cuidado/discos", noche)
            await p("cuidado/discos/no-existe/comprobar", {}, cod=404)
            await p("cuidado/discos/e/comprobar", {"cual": 2}, cod=404)
            # Comprobar no escribe nada
            assert (await p.hacer("e", "comprobar"))["resultado"] == "bien"
            assert (await p.hacer("f", "comprobar"))["resultado"] == "sitio"
            assert (await p.hacer("g", "comprobar"))["resultado"] == "danado"
            assert {n: huella(c / n) for n in antes} == antes
            assert not (datos / "cuidado-discos").exists()
            x = await p("cuidado/discos/e", rol="gestor")
            assert x["resultado"] == "bien" and x["previsto"] >= MB, x
            for _ in range(100):
                claves = [x["clave"] for x in (await p("cuidado"))["problemas"]]
                if "disco_danado" in claves:
                    break
                await asyncio.sleep(.05)
            assert claves.count("disco_danado") == 1, claves
            assert p.fila("SELECT count(*) FROM registro WHERE que LIKE 'Encuentra dañado%'") == (1,)
            await p.hacer("g", "comprobar")
            assert p.fila("SELECT count(*) FROM registro WHERE que LIKE 'Encuentra dañado%'") == (1,)
            # Reparar: solo lo dañado, confirmándolo
            await p("cuidado/discos/e/reparar", {"confirmar": True}, cod=409)
            await p("cuidado/discos/g/reparar", {}, cod=409)
            x = await p.hacer("g", "reparar", confirmar=True)
            assert x["resultado"] == "bien" and "Reparado" in x["nota"], x
            assert p.escritorio("g") == ("vdi-g-g2.qcow2", 2, "apagado")
            assert huella(c / "vdi-g") == antes["vdi-g"]
            assert p.fila("SELECT nombre,volumen,tipo FROM puntos WHERE escritorio='g'") == ("Antes de reparar", "vdi-g", "red")
            qemu("qemu-img", "check", "vdi-g-g2.qcow2", donde=c)
            # Compactar: otro archivo, la misma base debajo y el mismo contenido
            x = await p.hacer("e", "compactar")
            assert "Compactado" in x["nota"] and x["ganado"] >= MB and x["compactado"], x
            assert p.escritorio() == ("vdi-e-g2.qcow2", 2, "apagado")
            info = json.loads(qemu("qemu-img", "info", "--output=json", "vdi-e-g2.qcow2", donde=c))
            assert info["backing-filename"] == "vdi-base"
            assert contenido(c, "vdi-e-g2.qcow2", t) == vistos
            assert huella(c / "vdi-base") == antes["vdi-base"]
            assert p.fila("SELECT count(*) FROM registro WHERE que LIKE 'Compacta (gana%'") == (1,)
            # Otra vez: ya no hay nada que ganar
            x = await p.hacer("e", "compactar")
            assert "No merece la pena" in x["nota"] and p.escritorio()[0] == "vdi-e-g2.qcow2", x
            assert x["previsto"] < MB, x
            # Recuperar el sitio perdido
            x = await p.hacer("f", "compactar")
            assert x["resultado"] == "bien" and p.escritorio("f")[0] == "vdi-f-g2.qcow2", x
            # Un disco del que cuelgan otros no se toca
            p.cambiar("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('dos','Dos','vdi-e-g2.qcow2','lista',0,2)")
            x = await p.hacer("e", "compactar")
            assert "cuelgan" in x["nota"] and p.escritorio()[0] == "vdi-e-g2.qcow2", x
            p.cambiar("DELETE FROM plantillas WHERE id='dos'")
            # Suspendido: su disco no se toca, o la memoria guardada ya no le valdría
            p.cambiar("INSERT INTO suspendidos(escritorio,archivo,sello,bytes,desde) VALUES('f','vdi-f-memoria.save','',1,1)")
            p.cambiar("UPDATE escritorios SET estado='suspendido' WHERE id='f'")
            quieto = p.escritorio("f")
            for accion in ("comprobar", "compactar", "reparar", "soltar"):
                r = await p(f"cuidado/discos/f/{accion}", {"confirmar": True}, rol="gestor", cod=409)
                assert "suspendido" in r["error"], (accion, r)
            assert p.escritorio("f") == quieto and p.fila("SELECT count(*) FROM suspendidos") == (1,)
            assert p.fila("SELECT count(*) FROM cuidado_discos WHERE pedido<>'' OR haciendo<>''") == (0,)
            # Con la máquina encendida, nada
            await p("escritorios/e/encender", {}, rol="alumno")
            for accion in ("comprobar", "compactar"):
                await p(f"cuidado/discos/e/{accion}", {}, cod=409)


async def alguien_llega(cliente, pasos, t):
    async with portales(preparar) as (_, _, datos, sesiones):
        c = llenar(datos)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            # Mientras se compacta por encargo, no se puede iniciar, guardar, restaurar ni eliminar
            parar(pasos, "bajado")
            await p("cuidado/discos/e/compactar", {}, cod=202)
            await llega(pasos, "bajado")
            assert p.escritorio()[2] == "copiando"
            await p("escritorios/e/encender", {}, rol="alumno", cod=409)
            await p("escritorios/e/restaurar", {}, rol="alumno", cod=409)
            await p("discos/e/puntos", {"nombre": "Ahora"}, rol="alumno", cod=409)
            await p("escritorios/e", rol="alumno", cod=409, metodo="DELETE")
            await p("cuidado/discos/e/comprobar", {}, cod=409)
            (pasos / "bajado.para").unlink()
            x = await p.acabado("e")
            assert "Compactado" in x["nota"] and p.escritorio() == ("vdi-e-g2.qcow2", 2, "apagado"), x
            # Comprobar a mano también lo cierra, y se ve por qué paso va
            parar(pasos, "bajado")
            await p("cuidado/discos/f/comprobar", {}, cod=202)
            await llega(pasos, "bajado")
            await p("escritorios/f/encender", {}, rol="alumno", cod=409)
            x = await p("cuidado/discos/f", rol="gestor")
            assert x["estado"] == "copiando" and "(paso 1 de 2)" in x["haciendo"], x
            (pasos / "bajado.para").unlink()
            x = await p.acabado("f")
            assert x["resultado"] == "sitio" and p.escritorio("f")[2] == "apagado", x
            # Cambia el original mientras se guarda el nuevo
            crear(c, "vdi-g")
            parar(pasos, "subido")
            await p("cuidado/discos/g/compactar", {}, cod=202)
            await llega(pasos, "subido")
            with open(c / "vdi-g", "r+b") as f:
                f.seek(0, 2)
                f.write(b"\0" * 512)
            (pasos / "subido.para").unlink()
            x = await p.acabado("g")
            assert "Se ha dejado" in x["nota"], x
            assert p.escritorio("g") == ("vdi-g", 1, "apagado")
            assert not (c / "vdi-g-g2.qcow2").exists()


def base_escrita(c, nombre):
    return json.loads(qemu("qemu-img", "info", "--output=json", nombre, donde=c)).get("backing-filename")


async def soltar(cliente, pasos, t):
    async with portales(preparar) as (_, _, datos, sesiones):
        c = llenar(datos)
        vistos, base_antes = contenido(c, "vdi-e", t), huella(c / "vdi-base")
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            parar(pasos, "compactado")
            await p("cuidado/discos/e/soltar", {}, rol="gestor", cod=202)
            await llega(pasos, "compactado")
            x = await p("cuidado/discos/e", rol="gestor")
            assert x["estado"] == "copiando" and "(paso 3 de 4)" in x["haciendo"], x
            await p("escritorios/e/encender", {}, rol="alumno", cod=409)
            await p("escritorios/e", rol="alumno", cod=409, metodo="DELETE")
            await p("cuidado/discos/e/compactar", {}, cod=409)
            (pasos / "compactado.para").unlink()
            x = await p.acabado("e")
            assert "Suelto" in x["nota"] and p.escritorio() == ("vdi-e-g2.qcow2", 2, "apagado"), x
            assert base_escrita(c, "vdi-e-g2.qcow2") is None and base_escrita(c, "vdi-f") == "vdi-base"
            assert contenido(c, "vdi-e-g2.qcow2", t) == vistos and huella(c / "vdi-base") == base_antes
            qemu("qemu-img", "check", "vdi-e-g2.qcow2", donde=c)
            assert p.fila("SELECT count(*) FROM registro WHERE que LIKE 'Suelta de su plantilla%'") == (1,)
            x = await p("cuidado/discos/e", rol="gestor")
            assert not x["base"], x
            await p("cuidado/discos/e/soltar", {}, rol="gestor", cod=409)
        # Al volver a arrancar sigue suelto
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            assert not (await p("cuidado/discos/e"))["base"]
            # Uno dañado no se suelta: se apunta que está dañado y sigue como estaba
            x = await p.hacer("g", "soltar")
            assert x["resultado"] == "danado" and p.escritorio("g") == ("vdi-g", 1, "apagado"), x
            # Del que cuelgan otros, tampoco
            p.cambiar("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('dos','Dos','vdi-f','lista',0,2)")
            x = await p.hacer("f", "soltar")
            assert "cuelgan" in x["nota"] and p.escritorio("f") == ("vdi-f", 1, "apagado"), x


def libre(a):
    """Además, plantillas de las que no depende nadie: una sana, una dañada, una de fábrica y una de otra categoría."""
    preparar(a)
    for i, volumen, dueno in (("libre", "vdi-libre", 2), ("rota", "vdi-rota", 2), ("fabrica", "base-x", None), ("fuera", "vdi-fuera", 5)):
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES(?,?,?,'lista',0,?)", i, i.title(), volumen, dueno)


def llenar_libres(datos):
    c = llenar(datos)
    for n in ("vdi-libre", "vdi-rota", "vdi-fuera", "base-x"):
        crear(c, n, base=False)
    romper(c / "vdi-rota")
    return c


async def plantilla_acabada(p, i):
    for _ in range(600):
        x = await p(f"cuidado/plantillas/{i}")
        if not x["pedido"] and not x["haciendo"]:
            return x
        await asyncio.sleep(.05)
    raise AssertionError(("no termina", x))


def volumen_de(p, i):
    return p.fila("SELECT volumen,version,estado FROM plantillas WHERE id=?", i)


async def plantillas(cliente, pasos, t):
    async with portales(libre) as (_, _, datos, sesiones):
        c = llenar_libres(datos)
        antes = {n: huella(c / n) for n in ("vdi-base", "vdi-libre", "vdi-rota", "base-x")}
        vistos = contenido(c, "vdi-libre", t)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            for rol, cod in (("alumno", 404), ("docente", 404), (None, 401)):
                await p("cuidado/plantillas/libre", rol=rol, cod=cod)
                await p("cuidado/plantillas/libre/compactar", {}, rol=rol, cod=cod)
            await p("cuidado/plantillas/fuera", rol="gestor", cod=404)
            await p("cuidado/plantillas/fuera/comprobar", {}, rol="gestor", cod=404)
            await p("cuidado/plantillas/no-existe", cod=404)
            # Con escritorios que dependen: se dice cuántos y solo se comprueba
            x = await p("cuidado/plantillas/base", rol="gestor")
            assert x["dependen"] == 3 and x["resultado"] == "", x
            for accion in ("compactar", "reparar"):
                r = await p(f"cuidado/plantillas/base/{accion}", {"confirmar": True}, rol="gestor", cod=409)
                assert "Dependen de ella 3" in r["error"], r
            await p("cuidado/plantillas/base/comprobar", {}, rol="gestor", cod=202)
            assert (await plantilla_acabada(p, "base"))["resultado"] == "bien"
            # La de fábrica, solo comprobar
            r = await p("cuidado/plantillas/fabrica/compactar", {}, cod=409)
            assert "fábrica" in r["error"], r
            assert {n: huella(c / n) for n in antes} == antes and volumen_de(p, "base")[0] == "vdi-base"
            # Libre: mientras se compacta no se copia, convierte ni elimina
            parar(pasos, "bajado")
            await p("cuidado/plantillas/libre/compactar", {}, rol="gestor", cod=202)
            await llega(pasos, "bajado")
            await p("plantillas/libre/duplicar", {"nombre": "Otra"}, cod=409)
            await p("plantillas/libre/convertir", {}, cod=409)
            await p("plantillas/libre/borrar", {}, cod=409)
            await p("cuidado/plantillas/libre/comprobar", {}, cod=409)
            (pasos / "bajado.para").unlink()
            x = await plantilla_acabada(p, "libre")
            nuevo, version, estado = volumen_de(p, "libre")
            assert "Compactado" in x["nota"] and nuevo.startswith("vdi-plantilla-libre-") and (version, estado) == (1, "lista"), (x, nuevo)
            assert contenido(c, nuevo, t) == vistos and huella(c / "vdi-libre") == antes["vdi-libre"]
            # Reparar deja el de antes en una plantilla oculta
            await p("cuidado/plantillas/rota/comprobar", {}, cod=202)
            assert (await plantilla_acabada(p, "rota"))["resultado"] == "danado"
            await p("cuidado/plantillas/rota/reparar", {}, cod=409)
            await p("cuidado/plantillas/rota/reparar", {"confirmar": True}, cod=202)
            x = await plantilla_acabada(p, "rota")
            assert x["resultado"] == "bien" and volumen_de(p, "rota")[0] != "vdi-rota", x
            assert p.fila("SELECT nombre,activa FROM plantillas WHERE volumen='vdi-rota'") == ("Antes de reparar: Rota", 0)
            assert huella(c / "vdi-rota") == antes["vdi-rota"]
    # Cortes, y un escritorio que sale de la plantilla mientras se prepara su disco
    for paso in ("compactado", "subido", "cambiado"):
        async with portales(libre) as (_, _, datos, sesiones):
            c = llenar_libres(datos)
            vistos = contenido(c, "vdi-libre", t)
            (pasos / f"{paso}.caida").touch()
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                await p("cuidado/plantillas/libre/compactar", {}, cod=202)
                for _ in range(600):
                    try:
                        await p("cuidado/discos")
                    except aiohttp.ClientError:
                        break
                    await asyncio.sleep(.02)
                else:
                    raise AssertionError("no ha caído en " + paso)
            (pasos / f"{paso}.caida").unlink()
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                volumen, _, estado = volumen_de(p, "libre")
                assert estado == "lista" and (volumen != "vdi-libre") == (paso == "cambiado"), (paso, volumen)
                assert contenido(c, volumen, t) == vistos and not (datos / "cuidado-discos").exists(), paso
                sobran = {f.name for f in c.glob("vdi-plantilla-*")} - {volumen}
                assert all(p.fila("SELECT 1 FROM sobrantes WHERE volumen=?", n) for n in sobran), (paso, sobran)
                x = await p("cuidado/plantillas/libre")
                assert not x["pedido"] and not x["haciendo"], x
    async with portales(libre) as (_, _, datos, sesiones):
        llenar_libres(datos)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            parar(pasos, "subido")
            await p("cuidado/plantillas/libre/compactar", {}, cod=202)
            await llega(pasos, "subido")
            await p("escritorios", {"nombre": "Nuevo", "dueno": 4, "plantilla": "libre", "ram": 1024, "cpu": 1, "red": "aislada", "encender": False}, cod=201)
            (pasos / "subido.para").unlink()
            x = await plantilla_acabada(p, "libre")
            assert "Se ha dejado" in x["nota"] and x["dependen"] == 1 and volumen_de(p, "libre")[0] == "vdi-libre", x


async def sueltos(cliente, t):
    async def soltar(p, c, i):
        await p.hacer(i, "comprobar")
        x = await p(f"cuidado/discos/{i}")
        previsto = x["sitio_suelto"]
        x = await p.hacer(i, "soltar")
        nuevo = p.escritorio(i)[0]
        real = (c / nuevo).stat().st_blocks * 512
        # No se queda corto, y el margen no lo dispara
        assert real <= previsto <= real + 160 * MB, (real, previsto, x)
        return nuevo

    def estado_de(e, i):
        return next(x for x in e["escritorios"] if x["id"] == i), next(x for x in e["plantillas"] if x["id"] == "base")

    def con_punto(a):
        preparar(a)
        a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('p','e','Antes','vdi-punto',1,'mano')")

    for camino in ("convertir", "borrar"):
        async with portales(con_punto if camino == "borrar" else preparar) as (_, _, datos, sesiones):
            c = llenar(datos)
            crear(c, "vdi-g")
            guardado = None
            if camino == "borrar":
                # Un punto de recuperación que cuelga del disco de la plantilla: ni soltar ni eliminarla lo pueden estropear
                crear(c, "vdi-punto")
                guardado = contenido(c, "vdi-punto", t)
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                x = await p("cuidado/discos/e")
                assert x["sitio_suelto"] == -1, x
                e, plantilla = estado_de(await p("estado"), "e")
                assert "suelto" not in e and plantilla["usos"] == 3, (e, plantilla)
                # El motor simulado no escribe los discos que restaura
                crear(c, p.escritorio("e")[0])
                nuevo = await soltar(p, c, "e")
                e, plantilla = estado_de(await p("estado"), "e")
                assert e["suelto"] is True and plantilla["usos"] == 2, (e, plantilla)
                # El que tiene un punto sobre ella sigue contando, aunque su disco esté suelto
                assert (await p("cuidado/plantillas/base"))["dependen"] == (3 if guardado else 2)
                await p("plantillas/base/convertir", {}, cod=409)
                # Restaurar lo devuelve a la plantilla
                await p("escritorios/e/restaurar", {}, rol="alumno")
                e, plantilla = estado_de(await p("estado"), "e")
                assert "suelto" not in e and plantilla["usos"] == 3, (e, plantilla)
                # El motor simulado no escribe los discos que restaura
                crear(c, p.escritorio("e")[0])
                nuevo = await soltar(p, c, "e")
                vistos = contenido(c, nuevo, t)
                if camino == "convertir":
                    for i in ("f", "g"):
                        await soltar(p, c, i)
                    assert estado_de(await p("estado"), "e")[1]["usos"] == 0
                    assert (await p("cuidado/plantillas/base"))["dependen"] == 0
                    await p("plantillas/base/convertir", {}, cod=201)
                    assert volumen_de(p, "base")[2] == "convertida" and p.escritorio("e")[0] == nuevo
                    continue
                x = await p("plantillas/base/detalle")
                assert x["sueltos"] == 1 and {d["id"] for d in x["escritorios"]} == {"f", "g"}, x
                # El árbol y la lista de lo que se borra tampoco cuentan el suelto
                x = await p("plantillas/base/arbol")
                assert x["sueltos"] == 1 and len(x["escritorios"]) == 2, x
                x = await p("efecto", {"orden": "plantillas/base/borrar", "datos": {"arrastrar": 2, "despliegues": 0}})
                assert sum(l["n"] for l in x["lineas"] if l["que"] == "escritorio") == 2, x
                await p("plantillas/base/borrar", {"arrastrar": 2, "despliegues": 0})
                assert p.escritorio("e")[2] == "apagado" and p.escritorio("f")[2] == "papelera"
                lista = await p("papelera")
                assert next(x for x in lista if x["tipo"] == "plantilla")["arrastra"] == 2, lista
                r = await p("escritorios/e/restaurar", {}, rol="alumno", cod=409)
                assert "papelera" in r["error"], r
                await p("papelera/vaciar", {"ids": [x["id"] for x in lista]})
                for _ in range(600):
                    if not volumen_de(p, "base"):
                        break
                    await asyncio.sleep(.05)
                assert not volumen_de(p, "base") and p.fila("SELECT plantilla,estado FROM escritorios WHERE id='e'") == ("sin-plantilla", "apagado")
                assert contenido(c, p.escritorio("e")[0], t) == vistos and not p.escritorio("f")
                # El disco de la plantilla espera: el punto sigue entero
                assert p.fila("SELECT 1 FROM sobrantes WHERE volumen='vdi-base'") and contenido(c, "vdi-punto", t) == guardado
                await p("escritorios/e/restaurar", {}, rol="alumno", cod=409)
                await p("escritorios/e/encender", {}, rol="alumno")


async def cortes(cliente, pasos, t):
    for accion, paso in [("compactar", x) for x in ("bajado", "comprobado", "compactado", "subido", "cambiado")] + [("soltar", x) for x in ("compactado", "subido", "cambiado")]:
        async with portales(preparar) as (_, _, datos, sesiones):
            c = llenar(datos)
            vistos = contenido(c, "vdi-e", t)
            (pasos / f"{paso}.caida").touch()
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                await p(f"cuidado/discos/e/{accion}", {}, cod=202)
                for _ in range(600):
                    try:
                        await p("cuidado/discos")
                    except aiohttp.ClientError:
                        break
                    await asyncio.sleep(.02)
                else:
                    raise AssertionError("no ha caído en " + paso)
            (pasos / f"{paso}.caida").unlink()
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                volumen, _, estado = p.escritorio()
                assert estado == "apagado", (paso, estado)
                assert volumen == ("vdi-e-g2.qcow2" if paso == "cambiado" else "vdi-e"), (paso, volumen)
                assert contenido(c, volumen, t) == vistos, paso
                assert base_escrita(c, volumen) == (None if (accion, paso) == ("soltar", "cambiado") else "vdi-base"), (accion, paso)
                assert not (datos / "cuidado-discos").exists(), paso
                x = await p.disco("e")
                assert not x["pedido"] and not x["haciendo"], x
                # Y se puede volver a pedir
                x = await p.hacer("e", "compactar")
                assert contenido(c, p.escritorio()[0], t) == vistos, (paso, x)
                sobran = {f.name for f in c.iterdir()} - {"vdi-base", "vdi-e", "vdi-f", "vdi-g", p.escritorio()[0]}
                assert all(p.fila("SELECT 1 FROM sobrantes WHERE volumen=?", n) for n in sobran), (accion, paso, sobran)


async def sin_sitio(cliente, t):
    for variable, valor, texto in (("VDI_PRUEBA_DISCOS_LIBRE", "1000", "para hacer la copia"), ("VDI_PRUEBA_LLENO", str(t / "lleno"), "para preparar")):
        (t / "lleno").touch()
        os.environ[variable] = valor
        async with portales(preparar) as (_, _, datos, sesiones):
            llenar(datos)
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones, datos)
                if variable == "VDI_PRUEBA_LLENO":
                    # Sin sitio en el almacén no llega ni a la cola, y el escritorio no se cierra
                    for accion in ("compactar", "soltar"):
                        x = await p(f"cuidado/discos/e/{accion}", {}, cod=409)
                        assert texto in x["error"], x
                else:
                    for accion in ("compactar", "soltar"):
                        x = await p.hacer("e", accion)
                        assert texto in x["nota"], x
                assert p.escritorio() == ("vdi-e", 1, "apagado"), x
        del os.environ[variable]
    # Se llena al guardar el disco nuevo: se dice, y el de antes sigue puesto.
    lleno = t / "sin-sitio"
    lleno.touch()
    os.environ["VDI_PRUEBA_SIN_SITIO"] = str(lleno)
    async with portales(preparar) as (_, _, datos, sesiones):
        llenar(datos)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            x = await p.hacer("e", "compactar")
            assert "No queda sitio" in x["nota"] and "papelera" in x["nota"], x
            assert p.escritorio() == ("vdi-e", 1, "apagado"), x
    del os.environ["VDI_PRUEBA_SIN_SITIO"]


async def repaso(cliente, pasos, t):
    os.environ["VDI_PRUEBA_DISCOS_MS"] = "100"
    ahora = time.strftime("%H:%M", time.localtime(time.time() - 60))
    async with portales(preparar) as (_, _, datos, sesiones):
        c = llenar(datos)

        def noche(compactar):
            with closing(sqlite3.connect(datos / "portal.db", timeout=10)) as db, db:
                db.execute("INSERT OR REPLACE INTO ajustes VALUES('cuidado_discos',?)",
                           (json.dumps(dict(comprobar=True, compactar=compactar, hora=ahora, horas=2)),))

        noche(False)
        # Uno está a medias de un examen y otro encendido: no se tocan
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','X',3,'D','grupo','general/ZZ','A',?,600,'{}','{}','marcha',1)", (time.time(),))
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            await asyncio.sleep(1)
            assert not any(d["comprobado"] for d in (await p("cuidado/discos"))["discos"])
            parar(pasos, "bajado")
            p.cambiar("DELETE FROM examenes")
            await llega(pasos, "bajado")
            primero = p.fila("SELECT escritorio FROM cuidado_discos WHERE haciendo<>''")[0]
            assert p.escritorio(primero)[2] == "apagado"
            await p(f"escritorios/{primero}/encender", {}, rol="admin")
            for _ in range(200):
                if "alguien necesita" in (await p.disco(primero))["nota"]:
                    break
                await asyncio.sleep(.02)
            assert "alguien necesita" in (await p.disco(primero))["nota"]
            (pasos / "bajado.para").unlink()
            for _ in range(600):
                l = {d["id"]: d for d in (await p("cuidado/discos"))["discos"]}
                if all(d["comprobado"] for i, d in l.items() if i != primero):
                    break
                await asyncio.sleep(.05)
            assert l["g" if primero != "g" else "e"]["resultado"] == ("danado" if primero != "g" else "bien"), l
            assert not l[primero]["comprobado"]
            assert not list(c.glob("*-g2.qcow2")), "de fábrica no compacta"
    async with portales(preparar) as (_, _, datos, sesiones):
        c = llenar(datos)
        noche(True)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            for _ in range(600):
                if p.escritorio("e")[1] == 2 and p.escritorio("f")[1] == 2:
                    break
                await asyncio.sleep(.05)
            assert p.escritorio("e")[0] == "vdi-e-g2.qcow2" and p.escritorio("f")[0] == "vdi-f-g2.qcow2"
            assert p.escritorio("g") == ("vdi-g", 1, "apagado"), "lo dañado no se repara solo"
            assert p.fila("SELECT count(*) FROM registro WHERE quien='El portal' AND que LIKE 'Compacta%'") == (2,)
    os.environ["VDI_PRUEBA_DISCOS_MS"] = "3600000"


async def mover(p, tipo, i, a, cod=202):
    r = await p("almacenes/mover", dict(tipo=tipo, id=i, almacen=a), cod=cod)
    if cod != 202:
        return r
    return await movido(p)


async def movido(p):
    for _ in range(600):
        v = await p("almacenes")
        if v["traslado"]["fase"] != "moviendo":
            assert v["traslado"]["fase"] == "hecho", v["traslado"]
            return v
        await asyncio.sleep(.02)
    raise AssertionError("no acaba de mover")


async def otro_almacen(cliente, pasos, t):
    """El taller con los discos en otro almacén, y sin cruzarse con quien los mueve."""
    # En disco: la carpeta temporal de siempre está en memoria y puede no admitirse.
    with tempfile.TemporaryDirectory(dir="/var/tmp") as fuera:
        grande, mando, mirar, apurado = Path(fuera) / "grande", t / "mando", t / "mirar", t / "principal-lleno"
        grande.mkdir()
        mirar.mkdir(exist_ok=True)
        puesto = dict(VDI_ALMACENES=f"Grande={grande}", VDI_PRUEBA_SIN_MONTAR="1", VDI_PRUEBA_MOVER=str(mando),
                      VDI_PRUEBA_LLENO=str(apurado))
        os.environ.update(puesto)
        try:
            await en_otro_almacen(cliente, pasos, grande, mando, mirar, apurado)
        finally:
            for x in puesto:
                os.environ.pop(x, None)


async def en_otro_almacen(cliente, pasos, grande, mando, mirar, apurado):
    async with portales(libre) as (_, _, datos, sesiones):
        c = llenar_libres(datos)
        g = grande / "discos"

        def visto(ruta):
            # La base de estos discos de prueba va por su nombre: se mira con una copia al lado.
            (mirar / "vdi-base").write_bytes((c / "vdi-base").read_bytes())
            (mirar / "mirado").write_bytes(ruta.read_bytes())
            return contenido(mirar, "mirado", mirar)

        vistos_e, vistos_libre = visto(c / "vdi-e"), visto(c / "vdi-libre")
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)

            async def suelto():
                x = await p("estado")
                e = next(e for e in x["escritorios"] if e["id"] == "e")
                return e.get("suelto", False), next(t for t in x["plantillas"] if t["id"] == "base")["usos"]

            # Mientras se cuida no se mueve
            for ruta, tipo, i in (("cuidado/discos/e", "escritorio", "e"), ("cuidado/plantillas/libre", "plantilla", "libre")):
                parar(pasos, "bajado")
                await p(ruta + "/comprobar", {}, cod=202)
                await llega(pasos, "bajado")
                r = await mover(p, tipo, i, "Grande", 409)
                assert "cuidando" in r["error"], r
                cosas = (await p("almacenes"))["cosas"]
                assert "cuidando" in next(x for x in cosas if x["id"] == i)["motivo"], cosas
                (pasos / "bajado.para").unlink()
                await (p.acabado(i) if tipo == "escritorio" else plantilla_acabada(p, i))
            assert not list(g.iterdir())
            await mover(p, "escritorio", "e", "Grande")
            await mover(p, "plantilla", "libre", "Grande")
            assert (g / p.escritorio()[0]).is_file() and (g / volumen_de(p, "libre")[0]).is_file()
            assert await suelto() == (False, 3)
            # Mientras se mueve no se cuida
            for tipo, i, ruta in (("escritorio", "f", "cuidado/discos/f"), ("plantilla", "libre", "cuidado/plantillas/libre")):
                mando.write_text("lento")
                await p("almacenes/mover", dict(tipo=tipo, id=i, almacen="Grande" if i == "f" else "Principal"), cod=202)
                r = await p(ruta + "/comprobar", {}, cod=409)
                assert "ocup" in r["error"].lower() or "moviendo" in r["error"] or "Espera" in r["error"], r
                mando.unlink()
                await movido(p)
            await mover(p, "plantilla", "libre", "Grande")
            # Comprobar, compactar y soltar donde está, aunque el de siempre esté lleno
            apurado.touch()
            x = await p.hacer("e", "comprobar")
            assert x["resultado"] == "bien", x
            assert (await p("cuidado/discos/e"))["libre"] > 5 << 30
            x = await p.hacer("e", "compactar")
            nuevo = p.escritorio()[0]
            assert "Compactado" in x["nota"] and (g / nuevo).is_file() and not (c / nuevo).exists(), (x, nuevo)
            assert base_escrita_cruda(g / nuevo) == "vdi-base" and visto(g / nuevo) == vistos_e
            await p.hacer("e", "soltar")
            nuevo = p.escritorio()[0]
            assert (g / nuevo).is_file() and not (c / nuevo).exists() and base_escrita_cruda(g / nuevo) is None
            assert visto(g / nuevo) == vistos_e
            assert await suelto() == (True, 2)
            apurado.unlink()
            # Moverlo no lo cambia: ni deja de estar suelto ni pasa por suelto el que no lo está
            for a in ("Principal", "Grande"):
                await mover(p, "escritorio", "e", a)
                assert await suelto() == (True, 2), a
            x = await p("estado")
            assert not next(e for e in x["escritorios"] if e["id"] == "f").get("suelto"), x
            # La plantilla se compacta y se repara sin salir de su almacén
            apurado.touch()
            await p("cuidado/plantillas/libre/compactar", {}, cod=202)
            x = await plantilla_acabada(p, "libre")
            nuevo = volumen_de(p, "libre")[0]
            assert "Compactado" in x["nota"] and (g / nuevo).is_file() and not (c / nuevo).exists(), (x, nuevo)
            assert visto(g / nuevo) == vistos_libre
            apurado.unlink()
            await mover(p, "plantilla", "rota", "Grande")
            await p("cuidado/plantillas/rota/comprobar", {}, cod=202)
            assert (await plantilla_acabada(p, "rota"))["resultado"] == "danado"
            apurado.touch()
            await p("cuidado/plantillas/rota/reparar", {"confirmar": True}, cod=202)
            x = await plantilla_acabada(p, "rota")
            nuevo = volumen_de(p, "rota")[0]
            assert x["resultado"] == "bien" and (g / nuevo).is_file() and not (c / nuevo).exists(), (x, nuevo)
            apurado.unlink()
            # Lleno el suyo, aunque en el de siempre sobre
            (grande / "lleno").touch()
            assert (await p("cuidado/discos/f"))["libre"] <= 4 << 30
            for accion in ("compactar", "soltar"):
                r = await p(f"cuidado/discos/f/{accion}", {}, cod=409)
                assert "No queda sitio" in r["error"], r
            r = await p("cuidado/plantillas/libre/compactar", {}, cod=409)
            assert "No queda sitio" in r["error"], r
            (grande / "lleno").unlink()
        # Sin montar no se toca, y el suelto sigue siéndolo
        (grande / ".pupitre-almacen").unlink()
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            for ruta in ("cuidado/discos/e", "cuidado/discos/f", "cuidado/plantillas/libre"):
                r = await p(ruta + "/comprobar", {}, cod=409)
                assert "no está montado" in r["error"], r
            x = await p("estado")
            assert next(e for e in x["escritorios"] if e["id"] == "e").get("suelto") is True, x


def base_escrita_cruda(ruta):
    """La base que dice la cabecera, sin abrirla: en otro almacén el nombre suelto no la encuentra."""
    b = ruta.read_bytes()
    donde, largo = struct.unpack_from(">QI", b, 8)
    return b[donde:donde + largo].decode() if donde else None


async def principal():
    with tempfile.TemporaryDirectory() as temporal:
        t = Path(temporal)
        pasos = t / "pasos"
        pasos.mkdir()
        os.environ.update(VDI_PRUEBA_COMPARTIDA="1", VDI_PRUEBA_DISCOS_MS="3600000", VDI_PRUEBA_DISCOS_PASO=str(pasos),
                          VDI_PRUEBA_DISCOS_GANANCIA=str(MB), VDI_PRUEBA_CUIDADO_MS="100")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            await permisos_y_estados(cliente, pasos, t)
            await alguien_llega(cliente, pasos, t)
            await soltar(cliente, pasos, t)
            await plantillas(cliente, pasos, t)
            await sueltos(cliente, t)
            await otro_almacen(cliente, pasos, t)
            await cortes(cliente, pasos, t)
            await sin_sitio(cliente, t)
            await repaso(cliente, pasos, t)
    print("Cuidado de discos: bien")


if __name__ == "__main__":
    asyncio.run(principal())
