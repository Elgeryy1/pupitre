"""Varios almacenes y mover discos entre ellos: permitido, denegado, sin montar, lleno a mitad y corte a mitad.
Los discos son archivos pequeños con cabecera qcow2 y las carpetas, temporales. No se abre libvirt."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import aiohttp
from copias_solo import disco
from papelera import preparar
from solo_base import arrancar, portales, rust

DISCOS = {"vdi-base": ("", b"base"), "vdi-e": ("vdi-base", b"de e"), "vdi-f": ("vdi-base", b"de f"),
          "vdi-g": ("vdi-base", b"de g"), "vdi-e-p1": ("vdi-base", b"punto"), "vdi-suelta": ("", b"suelta"),
          "vdi-e-g1-d2.qcow2": ("", b"segundo"), "vdi-e-p1-d2.qcow2": ("", b"segundo del punto")}
# Todo lo de «e»: su disco, el segundo, su punto y el segundo disco del punto.
DE_E = ("vdi-e", "vdi-e-g1-d2.qcow2", "vdi-e-p1", "vdi-e-p1-d2.qcow2")


def semilla(a):
    preparar(a)
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('p1','e','Antes','vdi-e-p1',9,'mano')")
    a.hacer("UPDATE escritorios SET disco2='vdi-e-g1-d2.qcow2' WHERE id='e'")
    # La crea el portal de Rust al arrancar; para sembrarla antes, con la misma forma.
    a.hacer("CREATE TABLE IF NOT EXISTS puntos_disco2(punto TEXT PRIMARY KEY, volumen TEXT NOT NULL, gb INTEGER NOT NULL)")
    a.hacer("INSERT INTO puntos_disco2 VALUES('p1','vdi-e-p1-d2.qcow2',1)")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('suelta','Suelta','vdi-suelta','lista',0,1)")


class Portal:
    def __init__(self, cliente, url, sesiones):
        self.cliente, self.url, self.sesiones = cliente, url, sesiones

    async def __call__(self, metodo, ruta, datos=None, cod=200, rol="admin"):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.cliente.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos) as r:
            x = await r.json()
            assert r.status == cod, (metodo, ruta, rol, r.status, x)
            return x

    async def mover(self, tipo, i, a, cod=202, rol="admin"):
        return await self("POST", "almacenes/mover", dict(tipo=tipo, id=i, almacen=a), cod, rol)

    async def fin(self):
        for _ in range(500):
            v = await self("GET", "almacenes")
            if v["traslado"]["fase"] != "moviendo":
                return v
            await asyncio.sleep(.02)
        raise AssertionError("No acaba de mover")


def cosa(v, i):
    return next(x for x in v["cosas"] if x["id"] == i)


def apuntar(datos, sql):
    with contextlib.closing(sqlite3.connect(datos / "portal.db")) as bd, bd:
        bd.execute(sql)


def hay(carpeta):
    d = carpeta / "discos"
    return sorted(x.name for x in d.iterdir()) if d.is_dir() else []


async def principal(cliente):
    # En disco: la carpeta temporal de siempre está en memoria y ahí no se admiten copias.
    with tempfile.TemporaryDirectory(dir="/var/tmp") as t:
        t = Path(t)
        grande, otro, mando = t / "grande", t / "otro", t / "mando"
        grande.mkdir()
        otro.mkdir()
        os.environ.update(VDI_ALMACENES=f"Grande={grande};Otro={otro}", VDI_PRUEBA_SIN_MONTAR="1",
                          VDI_PRUEBA_MOVER=str(mando), VDI_PRUEBA_LLENO=str(t / "principal-lleno"))
        async with portales(semilla) as (_, _, datos, sesiones):
            antes = datos / "discos-de-prueba"
            antes.mkdir()
            for n, (base, dentro) in DISCOS.items():
                (antes / n).write_bytes(disco(dentro, base))
            bytes_de = {n: (antes / n).read_bytes() for n in DISCOS}

            async with rust(datos) as url:
                p = Portal(cliente, url, sesiones)
                # Denegado: solo administración, y solo por nombre.
                for rol, cod in (("gestor", 403), ("docente", 403), ("alumno", 403), (None, 401)):
                    await p("GET", "almacenes", cod=cod, rol=rol)
                    await p("POST", "almacenes", dict(uso="escritorios", almacen="Grande"), cod, rol)
                    await p.mover("escritorio", "f", "Grande", cod, rol)
                for n in ("Nada", str(grande), "../grande", ""):
                    await p.mover("escritorio", "f", n, 404)
                    await p("POST", "almacenes", dict(uso="escritorios", almacen=n), 404)
                await p("POST", "almacenes", dict(uso="otra", almacen="Grande"), 400)
                await p.mover("escritorio", "nada", "Grande", 404)
                await p.mover("plantilla", "f", "Grande", 404)
                await p.mover("plantilla", "base", "Grande", 409)    # salen discos de ella
                await p.mover("escritorio", "f", "Principal", 409)   # ya está
                # Suspendido: su memoria va con ese disco.
                apuntar(datos, "UPDATE escritorios SET estado='suspendido' WHERE id='e'")
                r = await p.mover("escritorio", "e", "Grande", 409)
                assert "suspendido" in r["error"] and hay(grande) == [], r
                apuntar(datos, "UPDATE escritorios SET estado='apagado' WHERE id='e'")

                v = await p("GET", "almacenes")
                assert [x["nombre"] for x in v["almacenes"]] == ["Principal", "Grande", "Otro"], v
                assert not any(x["aviso"] for x in v["almacenes"]), v
                assert v["elegidos"] == dict(escritorios="Principal", plantillas="Principal", copias="Principal"), v
                assert cosa(v, "base")["motivo"] and not cosa(v, "suelta")["motivo"], v

                # Lleno según se mira antes de empezar.
                (grande / "lleno").touch()
                r = await p.mover("escritorio", "f", "Grande", 507)
                assert "No cabe" in r["error"], r
                (grande / "lleno").unlink()

                # Lleno a mitad: todo sigue donde estaba.
                mando.write_text("lleno")
                await p.mover("escritorio", "e", "Grande")
                v = await p.fin()
                assert v["traslado"]["fase"] == "mal" and "No queda sitio" in v["traslado"]["texto"], v
                assert cosa(v, "e")["almacen"] == "Principal" and hay(grande) == [], (v, hay(grande))
                assert all((antes / n).read_bytes() == b for n, b in bytes_de.items())
                mando.unlink()

                # Permitido: el escritorio va entero, con sus puntos, y lo de antes se quita.
                await p.mover("escritorio", "e", "Grande")
                v = await p.fin()
                assert v["traslado"]["fase"] == "hecho" and v["traslado"]["hecho"] == v["traslado"]["total"], v
                assert cosa(v, "e")["almacen"] == "Grande", v
                nuevos = hay(grande)
                assert len(nuevos) == len(DE_E) and all(n.startswith("vdi-e-m") for n in nuevos), nuevos
                assert {(grande / "discos" / n).read_bytes() for n in nuevos} == {bytes_de[n] for n in DE_E}
                assert not any((antes / n).exists() for n in DE_E)

                await p.mover("plantilla", "suelta", "Otro")
                v = await p.fin()
                assert v["traslado"]["fase"] == "hecho" and cosa(v, "suelta")["almacen"] == "Otro", v
                assert len(hay(otro)) == 1 and not (antes / "vdi-suelta").exists()

                # Elegir dónde va lo nuevo y las copias.
                for uso in ("escritorios", "plantillas", "copias"):
                    await p("POST", "almacenes", dict(uso=uso, almacen="Otro"))
                v = await p("GET", "almacenes")
                assert v["elegidos"] == dict(escritorios="Otro", plantillas="Otro", copias="Otro"), v
                assert (await p("GET", "copias"))["ajustes"]["carpeta"] == str((otro / "copias").resolve())
                for uso in ("escritorios", "plantillas", "copias"):
                    await p("POST", "almacenes", dict(uso=uso, almacen="Principal"))

            # Sin montar: no se escribe en el hueco y se dice por qué.
            senal = grande / ".pupitre-almacen"
            marca = senal.read_bytes()
            senal.unlink()
            quedaban = hay(grande)
            async with rust(datos) as url:
                p = Portal(cliente, url, sesiones)
                v = await p("GET", "almacenes")
                assert "no está montado" in next(x for x in v["almacenes"] if x["nombre"] == "Grande")["aviso"], v
                assert cosa(v, "e")["almacen"] == "Grande", v
                await p.mover("escritorio", "f", "Grande", 409)
                await p.mover("escritorio", "e", "Principal", 409)
                await p("POST", "almacenes", dict(uso="escritorios", almacen="Grande"), 409)
                r = await p("POST", "escritorios/e/encender", {}, 409)
                assert "no está montado" in r["error"], r
                assert hay(grande) == quedaban and not senal.exists()
            senal.write_bytes(marca)

            # Cortado a mitad: queda el de antes, sin restos.
            mando.write_text("lento")
            proceso = await arrancar(datos)
            url = (await asyncio.wait_for(proceso.stdout.readline(), 10)).decode().strip().removeprefix("Pupitre en ")
            p = Portal(cliente, url, sesiones)
            await p.mover("escritorio", "f", "Grande")
            await p.mover("escritorio", "g", "Grande", 409)          # de una cosa en una
            await p("POST", "escritorios/f/encender", {}, 409)        # ni se toca mientras tanto
            for _ in range(200):
                if len(hay(grande)) > len(quedaban):
                    break
                await asyncio.sleep(.02)
            assert len(hay(grande)) == len(quedaban) + 1, hay(grande)
            proceso.kill()
            await proceso.wait()
            mando.unlink()
            os.environ["VDI_PRUEBA_PRISA"] = "1"    # sin esperar el minuto de la primera limpieza
            async with rust(datos) as url:
                p = Portal(cliente, url, sesiones)
                for _ in range(500):
                    if hay(grande) == quedaban:
                        break
                    await asyncio.sleep(.02)
                assert hay(grande) == quedaban, hay(grande)
                assert (antes / "vdi-f").read_bytes() == bytes_de["vdi-f"]
                v = await p("GET", "almacenes")
                assert cosa(v, "f")["almacen"] == "Principal" and not cosa(v, "f")["motivo"], v
                await p.mover("escritorio", "f", "Grande")
                assert (await p.fin())["traslado"]["fase"] == "hecho"
                # Con el principal lleno, lo que está en otro almacén se inicia igual.
                (t / "principal-lleno").touch()
                r = await p("POST", "escritorios/g/encender", {}, 507)
                await p("POST", "escritorios/e/encender", {})


async def todo():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)
    print("Almacenes: bien")


if __name__ == "__main__":
    asyncio.run(todo())
