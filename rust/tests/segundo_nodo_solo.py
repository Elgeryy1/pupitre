"""Varios servidores, con dos nodos simulados (una carpeta cada uno): el portal les habla con el mismo protocolo que a uno real.
No hay libvirt ni red: que dos máquinas de verdad funcionen lo comprueba pruebas/real_segundo_nodo.py."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

import aiohttp
from solo_base import portales, rust

PLANTILLA = os.urandom(3 << 20)
BASE = dict(plantilla="debian13xfce", ram=1024, cpu=1, red="aislada")


def preparar(a):
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")


class Nodo:
    def __init__(self, raiz, nombre, ram):
        self.c = raiz / nombre
        self.c.mkdir()
        self.nombre, self.direccion = nombre, f"prueba:{self.c}"
        self.identidad(nombre)
        self.maquina(ram_total=ram)

    def identidad(self, quien):
        (self.c / "identidad").write_text("id-" + quien)

    def maquina(self, **x):
        (self.c / "maquina.json").write_text(json.dumps(x))

    def poner(self, que, texto=""):
        (self.c / que).write_text(str(texto))

    def quitar(self, que):
        (self.c / que).unlink(missing_ok=True)

    def estado(self):
        try:
            return json.loads((self.c / "estado.json").read_text())
        except FileNotFoundError:
            return {}

    def vivos(self):
        return self.estado().get("vivos", {})

    def discos(self):
        return self.estado().get("discos", {})

    def ordenes(self, cual):
        try:
            lineas = (self.c / "ordenes.log").read_text().split("\n")
        except FileNotFoundError:
            return []
        return [l for l in lineas if l.split(" ")[0] == cual]


class Portal:
    def __init__(self, cliente, url, datos, sesiones):
        self.cliente, self.url, self.datos, self.sesiones = cliente, url, datos, sesiones

    async def __call__(self, metodo, ruta, datos=None, rol="admin", estado=None):
        h = {"Origin": self.url, "Cookie": "vdi_sesion=" + self.sesiones[rol]}
        async with self.cliente.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos) as r:
            x = await r.json()
            assert r.status < 500 and (estado is None or r.status == estado), (metodo, ruta, rol, r.status, x)
            return r.status, x

    def sql(self, orden, *v):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=20)) as db:
            with db:
                return db.execute(orden, v).fetchall()

    def fila(self, i):
        f = self.sql("SELECT estado,aviso,e.uuid,e.volumen,coalesce(n.nodo,0) FROM escritorios e LEFT JOIN nodo_escritorios n ON n.escritorio=e.id WHERE e.id=?", i)
        return dict(zip(("estado", "aviso", "uuid", "volumen", "nodo"), f[0])) if f else None

    async def crear(self, nombre, cod=201, **x):
        _, r = await self("POST", "escritorios", {**BASE, "nombre": nombre, **x}, estado=cod)
        return r.get("id") or r

    async def nodos(self):
        _, x = await self("GET", "nodos", estado=200)
        return {n["nombre"]: n for n in x["nodos"]}


async def hasta(que, mensaje, segundos=60):
    fin = time.monotonic() + segundos
    while True:
        r = que()
        if asyncio.iscoroutine(r):
            r = await r
        if r:
            return r
        assert time.monotonic() < fin, "No ha pasado: " + mensaje
        await asyncio.sleep(.2)


async def estado_de(p, nombre, cual, segundos=60):
    async def mira():
        return (await p.nodos())[nombre]["estado"] == cual
    await hasta(mira, f"{nombre} en {cual}: {(await p.nodos())[nombre]}", segundos)


async def queda(p, i, estado, segundos=60):
    await hasta(lambda: p.fila(i)["estado"] == estado, f"{i} {estado}: {p.fila(i)}", segundos)


async def alta(p, n):
    _, r = await p("POST", "nodos", {"nombre": n.nombre, "direccion": n.direccion}, estado=200)
    await estado_de(p, n.nombre, "por-confirmar")
    huella = (await p.nodos())[n.nombre]["huella"]
    await p("POST", f"nodos/{r['id']}/confirmar", {"huella": "otra"}, estado=409)
    await p("POST", f"nodos/{r['id']}/confirmar", {"huella": huella}, estado=200)
    await estado_de(p, n.nombre, "conectado")
    return r["id"]


async def probar():
    os.environ["VDI_RAM_MAX"] = "4096"
    os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"      # la prueba mira la base mientras el portal está en marcha
    async with portales(preparar) as (_, _, datos, sesiones):
        raiz = datos.parent
        uno, dos = Nodo(raiz, "uno", 40000), Nodo(raiz, "dos", 30000)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            volumen = db.execute("SELECT volumen FROM plantillas WHERE id='debian13xfce'").fetchone()[0]
        (datos / "discos-de-prueba").mkdir()
        (datos / "discos-de-prueba" / volumen).write_bytes(PLANTILLA)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                # Sin nodos, como siempre.
                solo = await p.crear("Sin nodos", encender=True)
                assert p.fila(solo)["estado"] == "listo" and p.fila(solo)["nodo"] == 0, p.fila(solo)
                await p.crear("Forzado a ninguna parte", cod=409, nodo=7)

                # Permisos: solo administración ve y toca los servidores.
                for rol in ("gestor", "docente", "alumno"):
                    for metodo, ruta in (("GET", "nodos"), ("POST", "nodos"), ("POST", "nodos/1"), ("POST", "nodos/1/confirmar"), ("DELETE", "nodos/1")):
                        await p(metodo, ruta, None if metodo in ("GET", "DELETE") else {"nombre": "x", "direccion": "a@b"}, rol=rol, estado=403)
                for mala in ("servidor", "-oProxyCommand=x@y", "a@b c"):
                    await p("POST", "nodos", {"nombre": "x", "direccion": mala}, estado=400)

                i1, i2 = await alta(p, uno), await alta(p, dos)
                await p("POST", "nodos", {"nombre": "uno", "direccion": "a@b"}, estado=409)

                # Treinta a la vez: se reparten y la plantilla viaja una sola vez a cada nodo.
                treinta = await asyncio.gather(*(p.crear(f"Clase {n}", encender=True) for n in range(30)))
                for i in treinta:
                    await queda(p, i, "listo", 120)
                donde = [p.fila(i)["nodo"] for i in treinta]
                assert donde.count(i1) > donde.count(i2) >= 5, donde
                for n, i in ((uno, i1), (dos, i2)):
                    suyos = [p.fila(x) for x in treinta if p.fila(x)["nodo"] == i]
                    assert len(n.ordenes("recibir")) == 1, n.ordenes("recibir")
                    assert set(n.vivos()) == {f["uuid"] for f in suyos}
                    copia = (n.c / "discos" / volumen).read_bytes()
                    assert hashlib.sha256(copia).digest() == hashlib.sha256(PLANTILLA).digest()
                    assert not list((n.c / "discos").glob("*.parte"))
                en1 = [x for x in treinta if p.fila(x)["nodo"] == i1]
                en2 = [x for x in treinta if p.fila(x)["nodo"] == i2]

                # Forzar un servidor y rechazar lo que en un nodo no vale.
                forzado = await p.crear("Forzado", nodo=i2)
                await queda(p, forzado, "apagado")
                assert p.fila(forzado)["nodo"] == i2
                red = await p.crear("Con red", red_practicas="personal")
                assert p.fila(red)["nodo"] == 0, "una red de prácticas vive en el principal"
                await p.crear("Con red forzada", cod=409, red_practicas="personal", nodo=i1)
                for ruta, datos_ in ((f"escritorios/{en1[0]}/restaurar", {}), (f"discos/{en1[0]}/puntos", {"nombre": "x"})):
                    c, r = await p("POST", ruta, datos_)
                    assert c == 409 and "otro servidor" in r["error"], (ruta, c, r)

                # Parar, iniciar y forzar.
                a, b = en1[0], en1[1]
                await p("POST", f"escritorios/{a}/apagar", {}, estado=200)
                await queda(p, a, "apagado")
                assert p.fila(a)["uuid"] not in uno.vivos()
                await p("POST", f"escritorios/{a}/encender", {}, estado=200)
                await queda(p, a, "listo")
                uno.poner("tozudo")
                await p("POST", f"escritorios/{b}/apagar", {}, estado=200)
                await asyncio.sleep(2)
                assert p.fila(b)["estado"] == "apagando" and p.fila(b)["uuid"] in uno.vivos()
                await p("POST", f"escritorios/{b}/forzar", {}, estado=200)
                await queda(p, b, "apagado")
                uno.quitar("tozudo")

                # Un nodo se cae: sus escritorios no se dan por apagados, no se tocan y lo demás sigue.
                uno.poner("caido")
                await estado_de(p, "uno", "sin-conexion")
                assert p.fila(a)["estado"] == "listo" and "no contesta" in p.fila(a)["aviso"], p.fila(a)
                for orden in ("apagar", "forzar", "encender", "reiniciar"):
                    c, r = await p("POST", f"escritorios/{a}/{orden}", {})
                    assert c == 409 and "no contesta" in r["error"], (orden, c, r)
                c, r = await p("DELETE", f"escritorios/{a}")
                assert c == 409 and p.fila(a)["estado"] == "listo", (c, r)
                c, r = await p("POST", f"escritorios/{b}/encender", {})
                assert c == 409 and p.fila(b)["estado"] == "apagado", (c, r)
                nuevo = await p.crear("Mientras tanto")
                assert p.fila(nuevo)["nodo"] != i1
                await p.crear("Al caído", cod=409, nodo=i1)
                otro = en2[0]
                await p("POST", f"escritorios/{otro}/apagar", {}, estado=200)
                await queda(p, otro, "apagado")
                # Vuelve, y mientras tanto allí han cambiado cosas: el portal se pone al día sin apagar nada.
                e = uno.estado()
                e["vivos"][p.fila(b)["uuid"]] = p.fila(b)["volumen"]
                del e["vivos"][p.fila(en1[2])["uuid"]]
                (uno.c / "estado.json").write_text(json.dumps(e))
                uno.quitar("caido")
                await estado_de(p, "uno", "conectado")
                await queda(p, b, "listo")
                await queda(p, en1[2], "apagado")
                assert p.fila(a)["estado"] == "listo" and p.fila(a)["aviso"] == ""
                assert p.fila(b)["uuid"] in uno.vivos()

                # Se corta a media orden: no se repite a ciegas ni se pierde.
                uno.poner("corte", "encender")
                await p("POST", f"escritorios/{en1[2]}/encender", {}, estado=200)
                await asyncio.sleep(3)
                assert p.fila(en1[2])["estado"] == "arrancando" and p.fila(en1[2])["uuid"] not in uno.vivos()
                uno.quitar("corte")
                await queda(p, en1[2], "listo")

                # Un nodo lento no frena al portal ni al otro.
                uno.poner("lento", 40)
                await asyncio.sleep(1.5)
                antes = time.monotonic()
                await p("GET", "nodos", estado=200)
                await p("POST", f"escritorios/{otro}/encender", {}, estado=200)
                assert time.monotonic() - antes < 3
                await queda(p, otro, "listo", 15)
                await estado_de(p, "uno", "sin-conexion", 60)
                uno.quitar("lento")
                await estado_de(p, "uno", "conectado", 90)

                # Otro servidor en su sitio: no se usa hasta que administración lo confirme.
                dos.identidad("impostor")
                await estado_de(p, "dos", "identidad")
                c, r = await p("POST", f"escritorios/{otro}/apagar", {})
                assert c == 409, (c, r)
                antes = len(dos.ordenes("apagar")) + len(dos.ordenes("encender"))
                await p.crear("Al impostor", cod=409, nodo=i2)
                await asyncio.sleep(2)
                assert len(dos.ordenes("apagar")) + len(dos.ordenes("encender")) == antes
                assert p.fila(otro)["estado"] == "listo"
                await p("POST", f"nodos/{i2}/confirmar", {"huella": (await p.nodos())["dos"]["huella"]}, estado=200)
                await estado_de(p, "dos", "conectado")

                # Mantenimiento: ni uno nuevo, y lo que tiene sigue.
                await p("POST", f"nodos/{i1}", {"mantenimiento": True}, estado=200)
                await estado_de(p, "uno", "mantenimiento")
                m = [await p.crear(f"En mantenimiento {n}") for n in range(3)]
                assert all(p.fila(x)["nodo"] != i1 for x in m)
                await p.crear("A mantenimiento", cod=409, nodo=i1)
                await p("POST", f"escritorios/{a}/apagar", {}, estado=200)
                await queda(p, a, "apagado")
                await p("DELETE", f"nodos/{i1}", estado=409)

                # Reiniciar el portal a mitad no deja nada incoherente.
                tarde = await p.crear("A medias", nodo=i2, encender=True)

            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await queda(p, tarde, "listo")
                await estado_de(p, "uno", "mantenimiento")
                await p("POST", f"nodos/{i1}", {"mantenimiento": False}, estado=200)
                assert p.fila(en1[1])["estado"] == "listo" and p.fila(en1[1])["uuid"] in uno.vivos()

                # Eliminar todo lo de un nodo, y entonces se puede quitar. Cada disco se borra en su servidor.
                suyos = [r[0] for r in p.sql("SELECT escritorio FROM nodo_escritorios WHERE nodo=?", i1)]
                volumenes = [p.fila(x)["volumen"] for x in suyos]
                p.sql("DELETE FROM papelera")
                for x in suyos:
                    await p("DELETE", f"escritorios/{x}", estado=200)
                    f = p.fila(x)
                    if f and f["estado"] == "papelera":
                        await p("DELETE", f"papelera/{p.sql('SELECT id FROM papelera WHERE objeto=?', x)[0][0]}", estado=200)
                await hasta(lambda: not p.sql("SELECT 1 FROM nodo_escritorios WHERE nodo=?", i1), "se eliminan", 90)
                await hasta(lambda: not set(volumenes) & set(uno.discos()), "se borran sus discos", 90)
                assert not uno.vivos() and volumen in uno.discos(), (uno.vivos(), uno.discos())
                await p("DELETE", f"nodos/{i1}", estado=200)
                assert "uno" not in await p.nodos()
                assert p.sql("PRAGMA integrity_check") == [("ok",)] and not p.sql("PRAGMA foreign_key_check")
    print("segundo_nodo_solo: bien")


asyncio.run(probar())
