"""Varios servidores, con dos nodos simulados (una carpeta cada uno): el portal les habla con el mismo protocolo que a uno real.
No hay libvirt ni red: que dos máquinas de verdad funcionen lo comprueba pruebas/real_segundo_nodo.py."""
import asyncio
from contextlib import closing
import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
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


def poner_plantilla(datos):
    """El disco de la plantilla en el principal, antes de arrancarlo: es lo que se copia a los nodos."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        volumen = db.execute("SELECT volumen FROM plantillas WHERE id='debian13xfce'").fetchone()[0]
    (datos / "discos-de-prueba").mkdir()
    (datos / "discos-de-prueba" / volumen).write_bytes(PLANTILLA)
    return volumen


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
        volumen = poner_plantilla(datos)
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
                    definicion = (n.c / f"xml-{suyos[0]['uuid']}").read_text()
                    assert f'file="/var/lib/libvirt/images/vdi/{volumen}"' in definicion, definicion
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
                for ruta, datos_ in ((f"escritorios/{en1[0]}/descartar", {}), (f"discos/{en1[0]}/puntos", {"nombre": "x"})):
                    c, r = await p("POST", ruta, datos_)
                    assert c == 409 and "otro servidor" in r["error"], (ruta, c, r)

                # Miniatura y consola llegan al escritorio de un nodo como a uno del principal.
                m1 = en1[3]
                uuid = p.fila(m1)["uuid"]
                (uno.c / f"foto-{uuid}").write_bytes(b"\xff\xd8foto del nodo")
                h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": url}
                async with cliente.get(f"{url}/api/escritorios/{m1}/miniatura", headers=h) as r:
                    assert r.status == 200 and await r.read() == b"\xff\xd8foto del nodo", r.status

                async def pantalla(lector, escritor):
                    escritor.write(b"RFB 003.008\n")
                    escritor.write(await lector.read(64))
                    await escritor.drain()
                (uno.c / "pantallas").mkdir()
                servidor = await asyncio.start_unix_server(pantalla, uno.c / "pantallas" / uuid)
                async with cliente.ws_connect(f"{url}/api/escritorios/{m1}/pantalla", headers=h) as ws:
                    assert (await ws.receive_bytes(timeout=10)) == b"RFB 003.008\n"
                    await ws.send_bytes(b"RFB 003.008\n")      # el saludo del navegador
                    assert (await ws.receive_bytes(timeout=10)) == b"RFB 003.008\n"
                servidor.close()

                # La memoria se cuenta por servidor, y una red añadida después no parte nada.
                await p("POST", f"escritorios/{m1}/forzar", {}, estado=200)
                await queda(p, m1, "apagado")
                await p("POST", f"nodos/{i1}", {"ram": 1024}, estado=200)
                c, r = await p("POST", f"escritorios/{m1}/encender", {})
                assert c == 409 and "su servidor" in r["error"], (c, r)
                await p("POST", f"nodos/{i1}", {"ram": 0}, estado=200)
                p.sql("INSERT INTO tarjetas(escritorio,red,orden,numero) VALUES(?,999,0,9)", m1)
                c, r = await p("POST", f"escritorios/{m1}/encender", {})
                assert c == 409 and "principal" in r["error"], (c, r)
                p.sql("DELETE FROM tarjetas WHERE escritorio=?", m1)

                # Lo que solo vale en el principal se niega antes de hacer nada, con el escritorio apagado y en marcha.
                NEGADAS = [
                    ("POST", "escritorios/{}/descartar", {}),
                    ("GET", "discos/{}", None), ("POST", "discos/{}/puntos", {"nombre": "x"}),
                    ("POST", "discos/{}/puntos/abcd/volver", {}), ("DELETE", "discos/{}/puntos/abcd", None),
                    ("POST", "discos/{}/ampliar", {"disco": 40}), ("POST", "discos/{}/publicar", {"nombre": "Copia"}),
                    ("POST", "discos/{}/liberar", {}), ("POST", "discos/{}/automaticos", {"activado": True}),
                    ("GET", "windows/{}", None), ("POST", "windows/{}/cd", {}),
                    ("GET", "hora-punta/{}", None), ("POST", "hora-punta/{}/parar", {}),
                    ("POST", "entradas/{}/web", {"puerto": 80}), ("POST", "entradas/{}/rdp", {}),
                    ("POST", "visores/{}/enlace", {}), ("POST", "visores/{}/programa", {}), ("POST", "visores/{}/rdp", {}),
                ]
                marcha = en1[0]
                for x in (m1, marcha):
                    antes = (p.fila(x), uno.vivos(), uno.discos(), p.sql("SELECT * FROM escritorios WHERE id=?", x))
                    ordenes = {o: len(uno.ordenes(o)) for o in ("encender", "apagar", "forzar", "borrar")}
                    for metodo, ruta, cuerpo in NEGADAS:
                        c, r = await p(metodo, ruta.format(x), cuerpo)
                        assert c == 409 and "otro servidor" in r["error"], (ruta, c, r)
                    c, r = await p("POST", f"escritorios/{x}/suspender", {})
                    assert c == 409, (c, r)
                    assert antes == (p.fila(x), uno.vivos(), uno.discos(), p.sql("SELECT * FROM escritorios WHERE id=?", x))
                    assert ordenes == {o: len(uno.ordenes(o)) for o in ordenes}
                    # Quien no lo ve se entera de lo mismo que con cualquier otro.
                    c, r = await p("POST", f"escritorios/{x}/descartar", {}, rol="alumno")
                    assert c in (403, 404) and "servidor" not in r["error"], (c, r)
                # Ninguna petición le pone a uno de un nodo algo que allí no sabe tener: se deshace entera.
                antes = p.sql("SELECT * FROM escritorios WHERE id=?", m1)
                c, r = await p("POST", f"equipos/{m1}", {"disco2": 9})
                assert c == 409 and "otro servidor" in r["error"], (c, r)
                assert p.sql("SELECT * FROM escritorios WHERE id=?", m1) == antes
                # Los de nodos no entran en lo que actúa sobre los archivos del principal.
                c, r = await p("POST", f"cuidado/discos/{m1}/comprobar", {})
                assert c == 409 and "otro servidor" in r["error"], (c, r)
                _, x = await p("GET", "cuidado/discos", estado=200)
                assert not any(i in json.dumps(x) for i in en1 + en2), x

                # Un nodo apaga lo suyo al caer y volver: se dice por qué.
                caida = en1[4]
                uno.poner("caido")
                await estado_de(p, "uno", "sin-conexion")
                e = uno.estado()
                del e["vivos"][p.fila(caida)["uuid"]]
                (uno.c / "estado.json").write_text(json.dumps(e))
                uno.quitar("caido")
                await queda(p, caida, "apagado")
                _, todo = await p("GET", "estado", estado=200)
                suyo = next(x for x in todo["escritorios"] if x["id"] == caida)
                assert "dejó de responder" in json.dumps(suyo, ensure_ascii=False), suyo
                await p("POST", f"escritorios/{caida}/encender", {}, estado=200)
                await queda(p, caida, "listo")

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

                # El portal se cae a mitad de copiar una plantilla: no queda nada a medias, y al volver se copia entera.
                tres = Nodo(raiz, "tres", 90000)
                i3 = await alta(p, tres)
                tres.poner("lento", 3)
                cortado = await p.crear("Copia cortada", nodo=i3, encender=True)
                await hasta(lambda: tres.ordenes("recibir"), "empieza la copia")

            assert volumen not in tres.discos() and not p.sql("SELECT 1 FROM nodo_plantillas WHERE nodo=?", i3)
            tres.quitar("lento")
            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await queda(p, cortado, "listo")
                assert (tres.c / "discos" / volumen).read_bytes() == PLANTILLA
                assert not list((tres.c / "discos").glob("*.parte"))

                # El propio principal dado de alta como nodo: se reconoce por el arranque del equipo y no se usa.
                mismo = Nodo(raiz, "mismo", 90000)
                mismo.poner("arranque", Path("/proc/sys/kernel/random/boot_id").read_text())
                _, r = await p("POST", "nodos", {"nombre": "mismo", "direccion": mismo.direccion}, estado=200)
                await estado_de(p, "mismo", "sin-conexion")
                visto = (await p.nodos())["mismo"]
                assert "principal" in visto["aviso"], visto
                await p("POST", f"nodos/{r['id']}/confirmar", {"huella": "id-mismo"}, estado=409)
                await p.crear("A sí mismo", cod=409, nodo=r["id"])
                await p("DELETE", f"nodos/{r['id']}", estado=200)

                # Cambiar la dirección: el mismo servidor en otro sitio sigue conectado sin volver a confirmarlo.
                otro_sitio = raiz / "tres-en-otro-sitio"
                otro_sitio.symlink_to(tres.c)
                await p("POST", f"nodos/{i3}", {"direccion": "n@mal;a"}, estado=400)
                await p("POST", f"nodos/{i3}", {"direccion": f"prueba:{otro_sitio}"}, estado=200)
                await estado_de(p, "tres", "conectado")
                assert (await p.nodos())["tres"]["direccion"] == f"prueba:{otro_sitio}"

                # Mismo arranque pero otro libvirt (un nodo en contenedores junto al portal): es otro servidor.
                vecino = Nodo(raiz, "vecino", 90000)
                vecino.poner("arranque", Path("/proc/sys/kernel/random/boot_id").read_text())
                vecino.poner("libvirt", "0:0")
                await alta(p, vecino)

                # Otro Pupitre en ese equipo: su disco del mismo nombre no se sustituye ni se borra.
                ajeno = Nodo(raiz, "ajeno", 90000)
                (ajeno.c / "discos").mkdir()
                (ajeno.c / "discos" / volumen).write_bytes(b"de otro Pupitre")
                ajeno.poner("estado.json", json.dumps({"discos": {volumen: {"capacidad": 1 << 30, "base": None}}}))
                i4 = await alta(p, ajeno)
                choca = await p.crear("Disco ajeno", nodo=i4)
                await queda(p, choca, "error")
                assert "no ha puesto este principal" in p.fila(choca)["aviso"], p.fila(choca)
                assert (ajeno.c / "discos" / volumen).read_bytes() == b"de otro Pupitre"
                p.sql("INSERT INTO nodo_borrar VALUES(?,?)", i4, volumen)
                await hasta(lambda: not p.sql("SELECT 1 FROM nodo_borrar WHERE nodo=?", i4), "se olvida el borrado", 30)
                assert (ajeno.c / "discos" / volumen).read_bytes() == b"de otro Pupitre"

                # Medio disco nuestro que dejó un apagón del nodo: no se da por bueno, se copia otra vez.
                medio = Nodo(raiz, "medio", 90000)
                for carpeta in ("discos", "mios"):
                    (medio.c / carpeta).mkdir()
                (medio.c / "discos" / volumen).write_bytes(PLANTILLA[:1000])
                (medio.c / "mios" / volumen).touch()
                medio.poner("estado.json", json.dumps({"discos": {volumen: {"capacidad": 1 << 30, "base": None}}}))
                i5 = await alta(p, medio)
                entero = await p.crear("Tras el apagón", nodo=i5)
                await queda(p, entero, "apagado")
                assert (medio.c / "discos" / volumen).read_bytes() == PLANTILLA
                assert p.sql("PRAGMA integrity_check") == [("ok",)] and not p.sql("PRAGMA foreign_key_check")
    print("segundo_nodo_solo: bien")


async def con_almacenes():
    """Varios almacenes y un nodo: lo del nodo no está en ninguno, ni se mueve, ni depende de que estén montados."""
    os.environ["VDI_RAM_MAX"] = "4096"
    carpeta = Path(tempfile.mkdtemp(dir="/var/tmp"))
    grande = carpeta / "grande"
    grande.mkdir()
    lleno = carpeta / "lleno"
    nombres = ("VDI_ALMACENES", "VDI_PRUEBA_SIN_MONTAR", "VDI_PRUEBA_LLENO")
    os.environ.update(VDI_ALMACENES=f"Grande={grande}", VDI_PRUEBA_SIN_MONTAR="1", VDI_PRUEBA_LLENO=str(lleno))
    try:
        async with portales(preparar) as (_, _, datos, sesiones):
            nodo = Nodo(datos.parent, "uno", 40000)
            poner_plantilla(datos)
            async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
                async with rust(datos) as url:
                    p = Portal(cliente, url, datos, sesiones)
                    i1 = await alta(p, nodo)
                    await p("POST", "almacenes", {"uso": "escritorios", "almacen": "Grande"}, estado=200)
                    alli = await p.crear("En el nodo", nodo=i1)
                    await queda(p, alli, "apagado")
                    aqui = await p.crear("En el principal", nodo=0)
                    _, v = await p("GET", "almacenes", estado=200)
                    cosas = {x["id"]: x for x in v["cosas"]}
                    assert v["otros_servidores"] and aqui in cosas and alli not in cosas, v
                    assert cosas[aqui]["almacen"] == "Grande", cosas[aqui]
                    # La limpieza de lo que nadie usa tampoco lo cuenta ni lo toca.
                    _, limpieza = await p("GET", "desuso", estado=200)
                    mirados = {x["id"] for x in limpieza["lista"]}
                    assert aqui in mirados and alli not in mirados, limpieza
                    c, r = await p("POST", "almacenes/mover", {"tipo": "escritorio", "id": alli, "almacen": "Grande"})
                    assert c == 409 and "otro servidor" in r["error"], (c, r)
                    c, r = await p("GET", f"cuidado/discos/{alli}")
                    assert c == 409 and "otro servidor" in r["error"], (c, r)
                    # Con el sitio del principal agotado, el del nodo se crea y se inicia igual.
                    lleno.touch()
                    await p("POST", "almacenes", {"uso": "escritorios", "almacen": "Principal"}, estado=200)
                    r = await p.crear("No cabe aquí", cod=409, nodo=0)
                    assert "sitio en disco" in r["error"], r
                    otro = await p.crear("Cabe allí", nodo=i1)
                    await queda(p, otro, "apagado")
                    await p("POST", f"escritorios/{otro}/encender", {}, estado=200)
                    await queda(p, otro, "listo")
                    lleno.unlink()
                    await p("POST", "almacenes", {"uso": "escritorios", "almacen": "Grande"}, estado=200)
                # El almacén elegido se desmonta: al nodo no le toca.
                (grande / ".pupitre-almacen").unlink()
                async with rust(datos) as url:
                    p = Portal(cliente, url, datos, sesiones)
                    await estado_de(p, "uno", "conectado")
                    await p("POST", f"escritorios/{alli}/encender", {}, estado=200)
                    await queda(p, alli, "listo")
                    tercero = await p.crear("Sin el almacén", nodo=i1)
                    await queda(p, tercero, "apagado")
    finally:
        for n in nombres:
            os.environ.pop(n, None)
        shutil.rmtree(carpeta, ignore_errors=True)
    print("segundo_nodo_solo con almacenes: bien")


async def por_ssh():
    """El transporte de verdad: un sshd propio, sin privilegios y solo en este equipo, con la orden fija que se documenta."""
    if not shutil.which("ssh") or not Path("/usr/sbin/sshd").exists():
        print("segundo_nodo_solo: sin sshd, el transporte por SSH no se prueba")
        return
    async with portales(preparar) as (_, _, datos, sesiones):
        raiz = datos.parent
        nodo = Nodo(raiz, "ssh", 30000)
        for n in ("host", "otro"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", raiz / n], check=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            puerto = s.getsockname()[1]
        autorizadas = raiz / "autorizadas"
        autorizadas.write_text("")
        volumen = poner_plantilla(datos)

        async def sshd(clave):
            (raiz / "sshd_config").write_text(
                f"Port {puerto}\nListenAddress 127.0.0.1\nHostKey {raiz / clave}\nAuthorizedKeysFile {autorizadas}\n"
                "StrictModes no\nUsePAM no\nPasswordAuthentication no\nPidFile none\n")
            p = await asyncio.create_subprocess_exec("/usr/sbin/sshd", "-D", "-e", "-f", raiz / "sshd_config",
                                                     stderr=asyncio.subprocess.DEVNULL)
            await asyncio.sleep(.5)
            assert p.returncode is None, "sshd no arranca"
            return p

        servidor = await sshd("host")
        try:
            async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
                async with rust(datos) as url:
                    p = Portal(cliente, url, datos, sesiones)
                    _, r = await p("POST", "nodos", {"nombre": "ssh", "direccion": f"{getpass.getuser()}@127.0.0.1:{puerto}"}, estado=200)
                    _, x = await p("GET", "nodos", estado=200)
                    assert x["clave"].startswith("ssh-ed25519 "), x
                    orden = f"env PUPITRE_NODO_PRUEBA={nodo.c} {sys.argv[1]} nodo"
                    autorizadas.write_text(f'restrict,command="{orden}" {x["clave"]}\n')
                    await estado_de(p, "ssh", "por-confirmar")
                    huella = (await p.nodos())["ssh"]["huella"]
                    real = subprocess.run(["ssh-keygen", "-lf", raiz / "host.pub"], capture_output=True, text=True).stdout.split()[1]
                    assert huella == real, (huella, real)
                    await p("POST", f"nodos/{r['id']}/confirmar", {"huella": huella}, estado=200)
                    await estado_de(p, "ssh", "conectado")
                    i = await p.crear("Por SSH", nodo=r["id"], encender=True)
                    await queda(p, i, "listo")
                    assert (nodo.c / "discos" / volumen).read_bytes() == PLANTILLA and p.fila(i)["uuid"] in nodo.vivos()
                    # La clave del principal no sirve para nada más que las órdenes del nodo.
                    ssh = ["ssh", "-i", str(datos / "nodos" / "clave"), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                           "-o", "UserKnownHostsFile=/dev/null", "-p", str(puerto), f"{getpass.getuser()}@127.0.0.1"]
                    for orden in ("cat /etc/passwd", "borrar ../x", "estado; id"):
                        f = await asyncio.create_subprocess_exec(*ssh, orden, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                        salida, _ = await asyncio.wait_for(f.communicate(), 20)
                        assert f.returncode != 0 and not salida, (orden, salida)

                    # Otra clave de servidor en la misma dirección: no se usa hasta que se confirme.
                    servidor.terminate()
                    await servidor.wait()
                    await estado_de(p, "ssh", "sin-conexion")
                    servidor = await sshd("otro")
                    await estado_de(p, "ssh", "identidad")
                    assert p.fila(i)["estado"] == "listo"
                    antes = len(nodo.ordenes("apagar"))
                    await p("POST", f"escritorios/{i}/apagar", {}, estado=409)
                    assert len(nodo.ordenes("apagar")) == antes
                    await p("POST", f"nodos/{r['id']}/confirmar", {"huella": (await p.nodos())["ssh"]["huella"]}, estado=200)
                    await estado_de(p, "ssh", "conectado")
                    await p("POST", f"escritorios/{i}/apagar", {}, estado=200)
                    await queda(p, i, "apagado")
        finally:
            servidor.terminate()
            await servidor.wait()
    print("segundo_nodo_solo por SSH: bien")


async def caida_a_medias():
    """Un nodo deja de contestar (acepta y calla) con el reparto a medias: lo de los demás sigue. Y un principal con 4 GB
    no inicia ninguno de 1 GB (pide 3 libres además del escritorio): no es que se atasque."""
    os.environ["VDI_RAM_MAX"] = "2048"       # dos de 1 GB en cada uno de los tres
    async with portales(preparar) as (_, _, datos, sesiones):
        raiz = datos.parent
        uno, dos = Nodo(raiz, "uno", 40000), Nodo(raiz, "dos", 40000)
        poner_plantilla(datos)
        antes = os.environ["VDI_PRUEBA_MEMORIA"]
        os.environ["VDI_PRUEBA_MEMORIA"] = "3600"
        try:
            async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                i1, i2 = await alta(p, uno), await alta(p, dos)
                for i in (i1, i2):
                    await p("POST", f"nodos/{i}", {"ram": 2048}, estado=200)
                uno.poner("lento", 90)
                t = time.monotonic()
                clase = await asyncio.gather(*(p.crear(f"A medias {n}", encender=True) for n in range(6)))
                assert time.monotonic() - t < 10, "el nodo que calla ha frenado al portal"
                de = {n: [i for i in clase if p.fila(i)["nodo"] == n] for n in (0, i1, i2)}
                assert all(len(x) == 2 for x in de.values()), de
                for i in de[i2]:
                    await queda(p, i, "listo", 30)
                await estado_de(p, "uno", "sin-conexion", 40)
                for i in de[i1]:
                    assert p.fila(i)["estado"] == "creando" and "no contesta" in p.fila(i)["aviso"], p.fila(i)
                for i in de[0]:
                    assert p.fila(i)["estado"] == "apagado" and "justo de memoria" in p.fila(i)["aviso"], p.fila(i)
                # Callan los dos: el portal sigue atendiendo.
                dos.poner("lento", 90)
                await estado_de(p, "dos", "sin-conexion", 40)
                t = time.monotonic()
                await p("POST", f"escritorios/{de[i2][0]}/apagar", {}, estado=409)
                await p("GET", "nodos", estado=200)
                assert time.monotonic() - t < 3
                uno.quitar("lento")
                dos.quitar("lento")
                for i in de[i1] + de[i2]:
                    await queda(p, i, "listo", 150)
                for n, i in ((uno, i1), (dos, i2)):
                    assert set(n.vivos()) == {p.fila(x)["uuid"] for x in de[i]}
        finally:
            os.environ["VDI_PRUEBA_MEMORIA"] = antes
    print("segundo_nodo_solo con un nodo que calla: bien")


async def restaurando():
    """Restaurar uno de un nodo: disco nuevo con otro nombre, y el de antes solo se borra cuando el nuevo consta. Cortado por
    el nodo, por el portal o repetido, acaba igual, sin discos de más y sin perder nada antes de tiempo."""
    os.environ["VDI_RAM_MAX"] = "4096"
    os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
    async with portales(preparar) as (_, _, datos, sesiones):
        uno = Nodo(datos.parent, "uno", 40000)
        base = poner_plantilla(datos)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            def discos_de(i):
                return sorted(d for d in uno.discos() if f"-{i}-" in d)

            def mios():
                return {f.name for f in (uno.c / "mios").iterdir()}

            async def con_punta(i):
                """El disco que usa el escritorio, marcado como si su dueño hubiera escrito en él."""
                volumen = p.fila(i)["volumen"]
                (uno.c / "discos" / volumen).write_bytes(b"trabajo de alguien")
                p.sql("UPDATE escritorios SET tocado=1 WHERE id=?", i)
                return volumen

            async def restaurado(i, antes, estado="apagado"):
                await queda(p, i, estado)
                nuevo = p.fila(i)["volumen"]
                assert nuevo != antes and p.fila(i)["aviso"] == "", p.fila(i)
                await hasta(lambda: discos_de(i) == [nuevo], f"solo queda el nuevo: {discos_de(i)}")
                assert uno.discos()[nuevo]["base"] == base and antes not in mios() and nuevo in mios()
                assert p.sql("SELECT volumen FROM nodo_escritorios WHERE escritorio=?", i) == [(nuevo,)]
                # Sin estrenar hasta que se vuelva a iniciar.
                assert estado == "listo" or p.sql("SELECT tocado FROM escritorios WHERE id=?", i) == [(None,)]
                return nuevo

            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await alta(p, uno)
                i = await p.crear("Para restaurar")
                await queda(p, i, "apagado")
                uuid = p.fila(i)["uuid"]

                antes = await con_punta(i)
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                await restaurado(i, antes)
                assert p.fila(i)["uuid"] == uuid and not uno.vivos()

                # En marcha: se para, se cambia el disco y vuelve a iniciarse.
                await p("POST", f"escritorios/{i}/encender", {}, estado=200)
                await queda(p, i, "listo")
                antes = await con_punta(i)
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                nuevo = await restaurado(i, antes, "listo")
                assert uno.vivos() == {uuid: nuevo}, uno.vivos()
                assert nuevo in (uno.c / f"xml-{uuid}").read_text()
                await p("POST", f"escritorios/{i}/forzar", {}, estado=200)
                await queda(p, i, "apagado")

                # La orden se corta: el escritorio espera con su disco intacto, se repite y no salen discos de más.
                antes = await con_punta(i)
                uno.poner("corte", "rehacer")
                hechas = len(uno.ordenes("rehacer"))
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                await hasta(lambda: len(uno.ordenes("rehacer")) >= hechas + 3, "se repite")
                assert p.fila(i)["estado"] == "restaurando" and p.fila(i)["volumen"] == antes, p.fila(i)
                assert discos_de(i) == [antes] and (uno.c / "discos" / antes).read_bytes() == b"trabajo de alguien"
                for metodo, ruta in (("POST", f"escritorios/{i}/restaurar"), ("POST", f"escritorios/{i}/encender"), ("DELETE", f"escritorios/{i}")):
                    await p(metodo, ruta, None if metodo == "DELETE" else {}, estado=409)
                uno.quitar("corte")
                await restaurado(i, antes)

                # El nodo llegó a hacer medio disco nuevo antes de caerse: se rehace.
                antes = await con_punta(i)
                generacion = p.sql("SELECT generacion FROM escritorios WHERE id=?", i)[0][0]
                medio = antes.rsplit("-g", 1)[0] + f"-g{generacion + 1}.qcow2"
                uno.poner("corte", "rehacer")
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                e = uno.estado()
                e["discos"][medio] = {"capacidad": 1, "base": "otra"}
                uno.poner("estado.json", json.dumps(e))
                (uno.c / "discos" / medio).write_bytes(b"medio")
                (uno.c / "mios" / medio).touch()
                uno.quitar("corte")
                assert await restaurado(i, antes) == medio

                # Con el nombre nuevo ya hay un disco de otro Pupitre: no se toca, y el escritorio queda como estaba.
                antes = await con_punta(i)
                generacion = p.sql("SELECT generacion FROM escritorios WHERE id=?", i)[0][0]
                ajeno = antes.rsplit("-g", 1)[0] + f"-g{generacion + 1}.qcow2"
                e = uno.estado()
                e["discos"][ajeno] = {"capacidad": 1, "base": None}
                uno.poner("estado.json", json.dumps(e))
                (uno.c / "discos" / ajeno).write_bytes(b"de otro")
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                await queda(p, i, "apagado")
                assert "como estaba" in p.fila(i)["aviso"] and p.fila(i)["volumen"] == antes, p.fila(i)
                assert (uno.c / "discos" / ajeno).read_bytes() == b"de otro"
                assert (uno.c / "discos" / antes).read_bytes() == b"trabajo de alguien"
                e = uno.estado()
                del e["discos"][ajeno]
                uno.poner("estado.json", json.dumps(e))
                (uno.c / "discos" / ajeno).unlink()

                # Sin conexión no se admite.
                uno.poner("caido")
                await estado_de(p, "uno", "sin-conexion")
                c, r = await p("POST", f"escritorios/{i}/restaurar", {})
                assert c == 409 and "no contesta" in r["error"] and p.fila(i)["estado"] == "apagado", (c, r)
                uno.quitar("caido")
                await estado_de(p, "uno", "conectado")

                # Un nodo con el programa de antes: se niega antes de tocar nada.
                uno.poner("viejo")
                await p("POST", "nodos/1", {"mantenimiento": True}, estado=200)
                async def releido():
                    n = (await p.nodos())["uno"]["miradas"]
                    async def otra():
                        return (await p.nodos())["uno"]["miradas"] > n + 1
                    await hasta(otra, "se vuelve a mirar")
                await releido()
                fila = p.fila(i)
                c, r = await p("POST", f"escritorios/{i}/restaurar", {})
                assert c == 409 and "actualizar" in r["error"] and p.fila(i) == fila, (c, r)
                uno.quitar("viejo")
                await releido()

                # El portal se reinicia a mitad.
                antes = await con_punta(i)
                uno.poner("corte", "rehacer")
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
            uno.quitar("corte")
            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await restaurado(i, antes)
                assert p.sql("PRAGMA integrity_check") == [("ok",)] and not p.sql("PRAGMA foreign_key_check")
    print("segundo_nodo_solo restaurando: bien")


if __name__ == "__main__":
    asyncio.run(probar())
    asyncio.run(restaurando())
    asyncio.run(caida_a_medias())
    asyncio.run(con_almacenes())
    asyncio.run(por_ssh())
