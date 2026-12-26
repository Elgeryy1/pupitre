"""Varios servidores, con dos nodos simulados (una carpeta cada uno): el portal les habla con el mismo protocolo que a uno real.
No hay libvirt ni red: que dos máquinas de verdad funcionen lo comprueba pruebas/real_segundo_nodo.py."""
import asyncio
from contextlib import closing
import fcntl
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
import asyncssh
from copias_solo import BIEN, Lado, dentro, disco
from entradas_base import Maquinas
from solo_base import portales, rust
from vdi import copias

FRASE = "la frase de las copias de la prueba"

PLANTILLA = os.urandom(3 << 20)
BASE = dict(plantilla="debian13xfce", ram=1024, cpu=1, red="aislada")


COMPA = {}        # otro alumno de la misma clase


def preparar(a):
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    i = a.crear_persona("compa", "Compa", "A", "alumno", cifrada="externa$$")[0]
    COMPA.update(id=i, sesion=a.abrir_sesion(i))


async def entradas(p, i, nodo, raiz):
    """SSH y web de un escritorio de otro servidor, por el enlace de su nodo y nunca por el principal."""
    SIN_CAMINO = "Con este escritorio no se puede entrar así. Ábrelo aquí, en el navegador."
    CAIDO = "El servidor de este escritorio no contesta. Sigue como estaba."
    p.sesiones["compa"] = COMPA["sesion"]
    alumno = p.sql("SELECT id FROM personas WHERE usuario='alumno'")[0][0]
    antes = p.sql("SELECT dueno FROM escritorios WHERE id=?", i)[0][0]
    p.sql("UPDATE escritorios SET dueno=? WHERE id=?", alumno, i)
    uuid = p.fila(i)["uuid"]
    llave = asyncssh.generate_private_key("ssh-ed25519")
    await p("POST", "claves-ssh", {"clave": llave.export_public_key().decode(), "nombre": "mía"}, rol="alumno", estado=201)
    quien = [{"con": "persona", "valor": str(x)} for x in (alumno, COMPA["id"])]
    await p("POST", "ajustes/entradas", {"ssh": True, "web": True, "quien": {"ssh": quien, "web": quien}}, estado=200)

    def ssh(**x):
        return asyncssh.connect("127.0.0.1", int(os.environ["VDI_PUERTO_SSH"]), username=i, client_keys=[llave],
                                known_hosts=None, config=None, agent_path=None, **x)

    async def rechazo(por):
        cierres = []

        class Cierre(asyncssh.SSHClient):
            def connection_lost(self, motivo):
                cierres.append(motivo)

        async with ssh(client_factory=Cierre) as s:
            r = await asyncio.wait_for(s.run("eco hola", encoding=None), 30)
            assert r.exit_status == 1 and r.stderr.decode().strip() == "Pupitre: " + por, (por, r.exit_status, r.stdout, r.stderr, cierres)
        for ruta, cuerpo in ((f"entradas/{i}/web", {"puerto": 8000}), (f"entradas/{i}/puertos", None)):
            _, r = await p("POST" if cuerpo else "GET", ruta, cuerpo, rol="alumno", estado=409)
            assert r["error"] == por, (ruta, r)

    async def marca():
        """Lo que la web mira para no ofrecer SSH ni web, ni en el menú ni entre las formas de abrir."""
        _, r = await p("GET", "estado", rol="alumno", estado=200)
        e = next(e for e in r["escritorios"] if e["id"] == i)
        assert not e.get("sin_entrada") or not {"ssh", "web"} & set(e.get("abre", {})), e
        return e.get("sin_entrada") is True

    # La máquina de mentira vive en el nodo. En el principal, un cebo con el mismo uuid: nada debe llegarle.
    (raiz / "maquina").mkdir()
    m, cebo = Maquinas(raiz / "maquina"), []
    await m.abrir()
    for c in (p.datos, nodo.c):
        (c / "agentes").mkdir()
        (c / "pasos").mkdir()

    async def trampa(_, e):
        cebo.append(1)
        e.close()

    async def agente(l, e):
        await m.hablar(uuid, l, e)

    falso = await asyncio.start_server(trampa, "127.0.0.1", 0)
    (p.datos / "pasos" / uuid).write_text(json.dumps({"10022": falso.sockets[0].getsockname()[1]}))
    (nodo.c / "pasos" / uuid).write_text(json.dumps({"10022": m.ssh}))
    servidores = [falso, await asyncio.start_unix_server(trampa, p.datos / "agentes" / uuid),
                  await asyncio.start_unix_server(agente, nodo.c / "agentes" / uuid)]
    try:
        # El nodo solo enlaza con lo que es de este principal: sin su disco apuntado, se niega y no hay otro camino.
        mio = nodo.c / "mios" / p.fila(i)["volumen"]
        mio.rename(mio.with_name("apartado"))
        async with ssh() as s:
            r = await asyncio.wait_for(s.run("eco hola"), 60)
            assert r.exit_status == 1 and r.stderr.startswith("Pupitre: ") and not r.stdout, (r.exit_status, r.stderr)
        assert nodo.ordenes("entrada") == [f"entrada {uuid}"] and not cebo, (nodo.ordenes("entrada"), cebo)
        mio.with_name("apartado").rename(mio)
        (nodo.c / "ordenes.log").write_text("")

        assert not await marca()
        _, ficha = await p("GET", f"entradas/{i}", rol="alumno", estado=200)
        assert "ssh" in ficha and ficha["web"] is True, ficha
        _, r = await p("GET", f"entradas/{i}/puertos", rol="alumno", estado=200)
        assert "8000" in json.dumps(r), r

        async with ssh() as s:
            r = await asyncio.wait_for(s.run("eco hola", encoding=None), 60)
            assert (r.exit_status, r.stdout) == (0, b"hola\xff\0\n"), r

        _, r = await p("POST", f"entradas/{i}/web", {"puerto": 8000}, rol="alumno", estado=200)
        async with p.cliente.get(r["url"], allow_redirects=False) as x:
            assert x.status == 200, (x.status, await x.text())
            galletas = "; ".join(f"{n}={v.value}" for n, v in x.cookies.items())
        async with p.cliente.get(r["url"].split("/.pupitre")[0] + "/estilo.css", headers={"Cookie": galletas}) as x:
            assert x.status == 200 and x.content_type == "text/css", (x.status, await x.text())
        assert nodo.ordenes("entrada") == [f"entrada {uuid}"], nodo.ordenes("entrada")

        # Quien no es su dueño no entra ni ve la web; el escritorio remoto sigue sin poderse.
        await p("POST", f"entradas/{i}/web", {"puerto": 8000}, rol="compa", estado=404)
        await p("GET", f"entradas/{i}/puertos", rol="compa", estado=404)
        # Ni por SSH, con su propia clave.
        otra = asyncssh.generate_private_key("ssh-ed25519")
        await p("POST", "claves-ssh", {"clave": otra.export_public_key().decode(), "nombre": "suya"}, rol="compa", estado=201)
        async with asyncssh.connect("127.0.0.1", int(os.environ["VDI_PUERTO_SSH"]), username=i, client_keys=[otra],
                                    known_hosts=None, config=None, agent_path=None) as s:
            r = await asyncio.wait_for(s.run("eco hola"), 30)
            assert r.exit_status == 1 and not r.stdout, (r.exit_status, r.stderr)
        c, r = await p("POST", f"entradas/{i}/rdp", {}, rol="alumno")
        assert c == 409 and "otro servidor" in r["error"], (c, r)
        # La web enseñada a la clase también va por su nodo.
        await p("POST", "entradas/compartir", {"escritorios": [i], "puerto": 8000}, estado=200)
        await p("POST", f"entradas/{i}/web", {"puerto": 8000}, rol="compa", estado=200)
        await p("POST", "entradas/compartir", {"escritorios": [i], "puerto": None}, estado=200)
        await p("POST", f"entradas/{i}/web", {"puerto": 8000}, rol="compa", estado=404)

        # Al retirar el permiso se corta la sesión abierta, y ya no se vuelve a entrar.
        async with ssh() as s:
            r = await asyncio.wait_for(s.run("eco hola", encoding=None), 60)
            assert r.exit_status == 0, r
            permisos = {"ssh": [{"con": "persona", "valor": str(COMPA["id"])}], "web": quien}
            await p("POST", "ajustes/entradas", {"quien": permisos}, estado=200)
            await asyncio.wait_for(s.wait_closed(), 30)
        try:
            async with ssh():
                raise AssertionError("ha entrado sin permiso")
        except asyncssh.PermissionDenied:
            pass
        await p("POST", "ajustes/entradas", {"quien": {"ssh": quien, "web": quien}}, estado=200)

        # Con un programa anterior en el nodo se niega antes de tocar el escritorio.
        nodo.poner("viejo")

        async def negado(por):
            c, r = await p("GET", f"entradas/{i}/puertos", rol="alumno")
            return c == 409 and r["error"] == por

        await hasta(lambda: negado(SIN_CAMINO), "se nota que el nodo es antiguo")
        llaves = len(m.claves)
        await rechazo(SIN_CAMINO)
        assert await marca(), "con un nodo antiguo el menú sigue ofreciendo SSH y web"
        nodo.quitar("viejo")

        nodo.poner("caido")
        await estado_de(p, nodo.nombre, "sin-conexion")
        await rechazo(CAIDO)
        assert await marca(), "con el nodo caído el menú sigue ofreciendo SSH y web"
        nodo.quitar("caido")
        await estado_de(p, nodo.nombre, "conectado")

        async def vuelta():
            return not await marca()
        await hasta(vuelta, "se vuelve a ofrecer")
        assert len(m.claves) == llaves and not cebo, (llaves, len(m.claves), cebo)
    finally:
        for s in servidores:
            s.close()
        await m.cerrar()
        p.sql("UPDATE escritorios SET dueno=? WHERE id=?", antes, i)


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
        # Con los dos puertos de los programas abiertos, solo en el portal que se prueba.
        with socket.socket() as s1, socket.socket() as s2:
            for s in (s1, s2):
                s.bind(("127.0.0.1", 0))
            os.environ.update(VDI_PUERTO_SPICE=str(s1.getsockname()[1]), VDI_PUERTO_RDP=str(s2.getsockname()[1]))
        raiz = datos.parent
        with socket.socket() as s1, socket.socket() as s2:
            for s in (s1, s2):
                s.bind(("127.0.0.1", 0))
            os.environ.update(VDI_PUERTO_SSH=str(s1.getsockname()[1]), VDI_PUERTOS_WEB="{0}-{0}".format(s2.getsockname()[1]))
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
                for ruta, datos_ in ((f"discos/{en1[0]}/liberar", {}), (f"discos/{en1[0]}/ampliar", {"gib": 40})):
                    c, r = await p("POST", ruta, datos_)
                    assert c == 409 and "otro servidor" in r["error"], (ruta, c, r)

                # Tampoco se anuncian: en un nodo solo vale el navegador, en el principal siguen los programas.
                _, todo = await p("GET", "estado", estado=200)
                formas = {x["id"]: x["visores"] for x in todo["escritorios"]}
                assert "programa" in formas[solo], formas[solo]
                assert formas[en1[0]] == ["navegador"] and formas[en2[0]] == ["navegador"], (formas[en1[0]], formas[en2[0]])

                await entradas(p, en1[5], uno, raiz)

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

                    ("POST", "discos/{}/ampliar", {"disco": 40}), ("POST", "discos/{}/publicar", {"nombre": "Copia"}),
                    ("POST", "discos/{}/liberar", {}),
                    ("GET", "windows/{}", None), ("POST", "windows/{}/cd", {}),
                    ("GET", "hora-punta/{}", None), ("POST", "hora-punta/{}/parar", {}),
                    ("POST", "entradas/{}/rdp", {}),
                    ("POST", "visores/{}/enlace", {}), ("POST", "visores/{}/programa", {}), ("POST", "visores/{}/rdp", {}),
                ]
                marcha = en1[0]
                for x in (m1, marcha):
                    antes = (p.fila(x), uno.vivos(), uno.discos(), p.sql("SELECT * FROM escritorios WHERE id=?", x))
                    ordenes = {o: len(uno.ordenes(o)) for o in ("encender", "apagar", "forzar", "borrar")}
                    for metodo, ruta, cuerpo in NEGADAS:
                        c, r = await p(metodo, ruta.format(x), cuerpo)
                        assert c == 409 and "otro servidor" in r["error"], (ruta, c, r)
                    assert antes == (p.fila(x), uno.vivos(), uno.discos(), p.sql("SELECT * FROM escritorios WHERE id=?", x))
                    assert ordenes == {o: len(uno.ordenes(o)) for o in ordenes}
                    # Quien no lo ve se entera de lo mismo que con cualquier otro.
                    c, r = await p("POST", f"discos/{x}/ampliar", {"gib": 40}, rol="alumno")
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
        def con_la_mia(a):
            preparar(a)
            a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('mia','Mia','vdi-mia','lista',0,1)")
            a.hacer("INSERT INTO compartido VALUES('plantilla','mia','todos','')")

        async with portales(con_la_mia) as (_, _, datos, sesiones):
            nodo = Nodo(datos.parent, "uno", 40000)
            poner_plantilla(datos)
            (datos / "discos-de-prueba" / "vdi-mia").write_bytes(disco(b"mi plantilla", ""))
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
                    # Una plantilla de la que sale uno de otro servidor no se mueve: cambiaría de nombre y su copia de
                    # seguridad siguiente seguiría buscando el de antes.
                    _, v = await p("GET", "almacenes", estado=200)
                    assert not {x["id"]: x for x in v["cosas"]}["mia"]["motivo"], v
                    de_mia = await p.crear("De la mía, allí", nodo=i1, plantilla="mia")
                    await queda(p, de_mia, "apagado")
                    c, r = await p("POST", "almacenes/mover", {"tipo": "plantilla", "id": "mia", "almacen": "Grande"})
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
                guardados = [v for (v,) in p.sql("SELECT volumen FROM puntos WHERE escritorio=?", i)]
                await hasta(lambda: discos_de(i) == sorted([nuevo, *guardados]), f"sin discos de más: {discos_de(i)}")
                assert uno.discos()[nuevo]["base"] == base and nuevo in mios()
                # Había trabajo de alguien: queda como punto, no se pierde.
                assert antes in guardados and (uno.c / "discos" / antes).read_bytes() == b"trabajo de alguien"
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

                # Lo que manda «Editar» en la web, a uno y a varios marcados.
                campos = ("nombre", "ram", "cpu", "red", "video", "disco_bus", "tarjeta_red")
                (ficha,) = p.sql(f"SELECT {','.join(campos)} FROM escritorios WHERE id=?", i)
                _, x = await p("POST", f"equipos/{i}", {**dict(zip(campos, ficha)),
                                                        "detalle": "", "apagar_tras": 0, "apagar_inactivo": 0, "temporal": False}, estado=200)
                _, x = await p("POST", "grupo", {"accion": "marcados", "orden": "editar", "ids": [i], "cpu": 2}, estado=200)
                assert x["hechos"] == 1 and not x["fallos"], x

                # Con un tamaño propio (hoy ampliar allí se niega; puede traerlo la base): el disco nuevo no encoge.
                c, x = await p("POST", f"discos/{i}/ampliar", {"gib": 40})
                assert c == 409, (c, x)
                p.sql("UPDATE escritorios SET disco=40 WHERE id=?", i)
                antes = await con_punta(i)
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                nuevo = await restaurado(i, antes)
                assert uno.discos()[nuevo]["capacidad"] == 40 << 30, uno.discos()[nuevo]
                p.sql("UPDATE escritorios SET disco=0 WHERE id=?", i)

                # Lo mismo en bloque, desde despliegues.
                p.sql("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) SELECT 'd','Clase',dueno,'general',0 FROM escritorios WHERE id=?", i)
                p.sql("UPDATE escritorios SET despliegue='d' WHERE id=?", i)
                antes = await con_punta(i)
                _, x = await p("POST", "despliegues/d/restaurar", {}, estado=200)
                assert x["hechos"] == 1 and not x["fallos"], x
                await restaurado(i, antes)
                p.sql("UPDATE escritorios SET despliegue='' WHERE id=?", i)
                p.sql("DELETE FROM despliegues")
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
                assert discos_de(i)[-1] == antes and (uno.c / "discos" / antes).read_bytes() == b"trabajo de alguien"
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


async def puntos():
    """Puntos de recuperación en un nodo: los discos se quedan allí, nada cuenta hasta que la copia está entera, y lo que se
    borra en el portal se borra allí."""
    os.environ["VDI_RAM_MAX"] = "4096"
    os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
    async with portales(preparar) as (_, _, datos, sesiones):
        uno = Nodo(datos.parent, "uno", 40000)
        base = poner_plantilla(datos)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            def discos_de(i):
                return sorted(d for d in uno.discos() if f"-{i}-" in d)

            def contenido(volumen):
                return (uno.c / "discos" / volumen).read_bytes()

            def escribir(i, texto):
                (uno.c / "discos" / p.fila(i)["volumen"]).write_bytes(texto)
                p.sql("UPDATE escritorios SET tocado=1 WHERE id=?", i)

            def puntos_de(i):
                return p.sql("SELECT nombre,volumen,tipo,id FROM puntos WHERE escritorio=? ORDER BY creado,rowid", i)

            def usados(i):
                return sorted([p.fila(i)["volumen"]] + [f[1] for f in puntos_de(i)])

            async def limpio(i):
                await hasta(lambda: discos_de(i) == usados(i), f"sin discos de más: {discos_de(i)} {usados(i)}")
                assert not p.sql("SELECT 1 FROM nodo_trabajos") and not p.sql("SELECT 1 FROM sobrantes WHERE volumen LIKE '%.qcow2' AND volumen LIKE ?", f"%-{i}-%")

            async def releido():
                n = (await p.nodos())["uno"]["miradas"]

                async def otra():
                    return (await p.nodos())["uno"]["miradas"] > n + 1
                await hasta(otra, "se vuelve a mirar")

            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                i1 = await alta(p, uno)
                i = await p.crear("Con puntos")
                await queda(p, i, "apagado")

                escribir(i, b"primero")
                await p("POST", f"discos/{i}/puntos", {"nombre": "A"}, estado=202)
                await queda(p, i, "apagado")
                (a,) = puntos_de(i)
                assert a[0] == "A" and a[2] == "mano" and contenido(a[1]) == b"primero", a
                assert uno.discos()[a[1]]["base"] == base and (uno.c / "mios" / a[1]).exists()
                await limpio(i)
                _, x = await p("GET", f"discos/{i}", estado=200)
                assert x["capacidad"] > 0 and x["ocupado"] == 7 and x["puntos"][0]["ocupado"] == 7, x

                # En marcha: hay que decir que se pare; después sigue en marcha.
                escribir(i, b"segundo")
                await p("POST", f"escritorios/{i}/encender", {}, estado=200)
                await queda(p, i, "listo")
                await p("POST", f"discos/{i}/puntos", {"nombre": "B"}, estado=409)
                await p("POST", f"discos/{i}/puntos", {"nombre": "B", "parar": True}, estado=202)
                await hasta(lambda: len(puntos_de(i)) == 2 and p.fila(i)["estado"] == "listo", f"B y en marcha: {p.fila(i)}")
                assert contenido(puntos_de(i)[1][1]) == b"segundo" and p.fila(i)["uuid"] in uno.vivos()
                await p("POST", f"escritorios/{i}/forzar", {}, estado=200)
                await queda(p, i, "apagado")

                # Volver: disco nuevo con lo del punto, y lo que había queda como punto de seguridad.
                escribir(i, b"tercero")
                antes = p.fila(i)["volumen"]
                await p("POST", f"discos/{i}/puntos/{a[3]}/volver", {}, estado=202)
                await queda(p, i, "apagado")
                ahora = p.fila(i)["volumen"]
                assert ahora != antes and contenido(ahora) == b"primero" and contenido(a[1]) == b"primero"
                red = puntos_de(i)[-1]
                assert red[2] == "red" and red[1] == antes and contenido(antes) == b"tercero" and "«A»" in red[0], red
                await limpio(i)

                # Cortado: el punto no existe, el escritorio no admite órdenes, y al volver se hace una sola vez.
                uno.poner("corte", "copiar")
                hechas = len(uno.ordenes("copiar"))
                await p("POST", f"discos/{i}/puntos", {"nombre": "C"}, estado=202)
                await hasta(lambda: len(uno.ordenes("copiar")) >= hechas + 2, "se repite")
                assert p.fila(i)["estado"] == "copiando" and len(puntos_de(i)) == 3, p.fila(i)
                for metodo, ruta, cuerpo in (("POST", f"escritorios/{i}/encender", {}), ("POST", f"discos/{i}/puntos", {"nombre": "D"}),
                                             ("POST", f"discos/{i}/puntos/{a[3]}/volver", {}), ("DELETE", f"escritorios/{i}", None)):
                    await p(metodo, ruta, cuerpo, estado=409)
                # Y quedó medio disco.
                punto = p.sql("SELECT punto FROM nodo_trabajos WHERE escritorio=?", i)[0][0]
                medio = f"{ahora.rsplit('-g', 1)[0]}-p{punto}.qcow2"
                e = uno.estado()
                e["discos"][medio] = {"capacidad": 1, "base": base}
                uno.poner("estado.json", json.dumps(e))
                (uno.c / "discos" / medio).write_bytes(b"me")
                (uno.c / "mios" / medio).touch()
                uno.quitar("corte")
                await queda(p, i, "apagado")
                assert [f[0] for f in puntos_de(i)].count("C") == 1 and contenido(medio) == b"primero"
                await limpio(i)

                # El nodo sigue con la copia de antes: se espera, no se da por fallida.
                with open(uno.c / "cerrojo-copia", "w") as cerrojo:
                    fcntl.flock(cerrojo, fcntl.LOCK_EX)
                    await p("POST", f"discos/{i}/puntos", {"nombre": "E"}, estado=202)
                    await asyncio.sleep(3)
                    assert p.fila(i)["estado"] == "copiando", p.fila(i)
                await queda(p, i, "apagado")
                assert puntos_de(i)[-1][0] == "E"

                # Borrar un punto quita su disco del nodo.
                for f in puntos_de(i):
                    if f[0] in ("B", "C", "E"):
                        await p("DELETE", f"discos/{i}/puntos/{f[3]}", estado=200)
                await limpio(i)

                # Restaurar guarda lo que había, como en el principal.
                escribir(i, b"antes de restaurar")
                antes = p.fila(i)["volumen"]
                await p("POST", f"escritorios/{i}/restaurar", {}, estado=200)
                await queda(p, i, "apagado")
                assert puntos_de(i)[-1][1:3] == (antes, "red") and contenido(antes) == b"antes de restaurar"
                await limpio(i)

                # Los automáticos también llegan.
                p.sql("DELETE FROM puntos WHERE escritorio=? AND tipo<>'red'", i)
                await limpio(i)
                escribir(i, b"para el automatico")
                p.sql("UPDATE escritorios SET tocado=? WHERE id=?", time.time(), i)
                await p("POST", f"discos/{i}/automaticos", {"cada": "dia"}, estado=200)
                await hasta(lambda: [f for f in puntos_de(i) if f[2] == "auto"], "punto automático")
                await queda(p, i, "apagado")
                await limpio(i)
                await p("POST", f"discos/{i}/automaticos", {"cada": ""}, estado=200)

                # Sin conexión no se admite, y con un programa antiguo tampoco.
                a = puntos_de(i)[0]
                peticiones = (("POST", f"discos/{i}/puntos", {"nombre": "F"}), ("POST", f"discos/{i}/puntos/{a[3]}/volver", {}))
                uno.poner("caido")
                await estado_de(p, "uno", "sin-conexion")
                antes = (p.fila(i), puntos_de(i))
                for metodo, ruta, cuerpo in peticiones + (("DELETE", f"discos/{i}/puntos/{a[3]}", None),):
                    c, r = await p(metodo, ruta, cuerpo)
                    assert c == 409 and "no contesta" in r["error"], (ruta, c, r)
                uno.quitar("caido")
                await estado_de(p, "uno", "conectado")
                uno.poner("viejo")
                await releido()
                antes = (p.fila(i), puntos_de(i))
                for metodo, ruta, cuerpo in peticiones:
                    c, r = await p(metodo, ruta, cuerpo)
                    assert c == 409 and "actualizar" in r["error"], (ruta, c, r)
                assert (p.fila(i), puntos_de(i)) == antes
                uno.quitar("viejo")
                await releido()

                # El portal se reinicia a media copia: no se da por interrumpida, se termina.
                uno.poner("corte", "copiar")
                await p("POST", f"discos/{i}/puntos", {"nombre": "G"}, estado=202)
                await asyncio.sleep(1)
            uno.quitar("corte")
            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await queda(p, i, "apagado")
                assert puntos_de(i)[-1][0] == "G" and p.fila(i)["aviso"] == "", p.fila(i)
                await limpio(i)

                # Al eliminar el escritorio no queda ningún disco suyo en el nodo.
                p.sql("DELETE FROM papelera")
                await p("DELETE", f"escritorios/{i}", estado=200)
                f = p.fila(i)
                if f and f["estado"] == "papelera":
                    await p("DELETE", f"papelera/{p.sql('SELECT id FROM papelera WHERE objeto=?', i)[0][0]}", estado=200)
                await hasta(lambda: p.fila(i) is None, "se elimina")
                await hasta(lambda: not discos_de(i), f"sin discos: {discos_de(i)}")
                assert not p.sql("SELECT 1 FROM puntos WHERE escritorio=?", i)
                assert p.sql("PRAGMA integrity_check") == [("ok",)] and not p.sql("PRAGMA foreign_key_check")
    print("segundo_nodo_solo puntos: bien")


async def suspender():
    """Suspender y seguir en un nodo: la memoria se queda allí, no cuenta hasta que está entera y se borra cuando ya no vale."""
    os.environ["VDI_RAM_MAX"] = "4096"
    os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
    async with portales(preparar) as (_, _, datos, sesiones):
        uno = Nodo(datos.parent, "uno", 40000)
        poner_plantilla(datos)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            def memorias():
                return sorted(d for d in uno.discos() if d.endswith(".save"))

            async def sin_memorias():
                await hasta(lambda: not memorias() and not p.sql("SELECT 1 FROM suspendidos"), f"sin memorias: {memorias()}")
                assert not p.sql("SELECT 1 FROM sobrantes WHERE volumen LIKE '%.save'")

            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await alta(p, uno)
                i = await p.crear("Para suspender", encender=True)
                await queda(p, i, "listo")
                uuid = p.fila(i)["uuid"]

                await p("POST", f"escritorios/{i}/suspender", {}, estado=200)
                await queda(p, i, "suspendido")
                assert not uno.vivos() and len(memorias()) == 1, (uno.vivos(), memorias())
                assert (uno.c / "mios" / memorias()[0]).exists()
                c, r = await p("POST", f"escritorios/{i}/restaurar", {})
                assert c == 409 and "suspendido" in r["error"], (c, r)
                await p("POST", f"escritorios/{i}/encender", {}, estado=200)
                await queda(p, i, "listo")
                assert set(uno.vivos()) == {uuid} and uno.ordenes("reanudar")
                await sin_memorias()

                # Cortado antes de guardar: sigue suspendiéndose, y al volver se guarda una sola vez.
                uno.poner("corte", "suspender")
                await p("POST", f"escritorios/{i}/suspender", {}, estado=200)
                await asyncio.sleep(2)
                assert p.fila(i)["estado"] == "suspendiendo" and set(uno.vivos()) == {uuid}, p.fila(i)
                await p("POST", f"escritorios/{i}/apagar", {}, estado=409)
                uno.quitar("corte")
                await queda(p, i, "suspendido")
                assert len(memorias()) == 1

                # Sin poder recuperarlo, sigue suspendido y con su memoria.
                disco = uno.c / "discos" / p.fila(i)["volumen"]
                bueno = disco.read_bytes()
                disco.write_bytes(b"cambiado")
                await p("POST", f"escritorios/{i}/encender", {}, estado=200)
                await hasta(lambda: "No se ha podido recuperar" in p.fila(i)["aviso"], f"aviso: {p.fila(i)}")
                assert p.fila(i)["estado"] == "suspendido" and len(memorias()) == 1 and not uno.vivos()
                disco.write_bytes(bueno)

                # Descartar borra la memoria del nodo.
                await p("POST", f"escritorios/{i}/descartar", {}, estado=200)
                await queda(p, i, "apagado")
                await sin_memorias()

                # La memoria se guardó pero la respuesta se perdió con el portal parado: al volver consta.
                await p("POST", f"escritorios/{i}/encender", {}, estado=200)
                await queda(p, i, "listo")
                uno.poner("corte", "suspender")
                await p("POST", f"escritorios/{i}/suspender", {}, estado=200)
                await asyncio.sleep(1)
            archivo = None
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                archivo = db.execute("SELECT archivo FROM suspendidos").fetchone()[0]
            e = uno.estado()
            del e["vivos"][uuid]
            e["discos"][archivo] = {"capacidad": 0, "base": None}
            uno.poner("estado.json", json.dumps(e))
            (uno.c / "discos" / archivo).write_text(f"memoria de {uuid}")
            (uno.c / "mios" / archivo).touch()
            uno.quitar("corte")
            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await queda(p, i, "suspendido")
                assert memorias() == [archivo]

                # Sin conexión no se admite nada; con programa antiguo no se suspende.
                uno.poner("caido")
                await estado_de(p, "uno", "sin-conexion")
                for orden in ("encender", "descartar"):
                    c, r = await p("POST", f"escritorios/{i}/{orden}", {})
                    assert c == 409 and "no contesta" in r["error"], (orden, c, r)
                uno.quitar("caido")
                await estado_de(p, "uno", "conectado")

                # Eliminarlo suspendido no deja la memoria allí.
                p.sql("DELETE FROM papelera")
                await p("DELETE", f"escritorios/{i}", estado=200)
                f = p.fila(i)
                if f and f["estado"] == "papelera":
                    await p("DELETE", f"papelera/{p.sql('SELECT id FROM papelera WHERE objeto=?', i)[0][0]}", estado=200)
                await hasta(lambda: p.fila(i) is None, "se elimina")
                await sin_memorias()

                j = await p.crear("Antiguo", encender=True)
                await queda(p, j, "listo")
                uno.poner("viejo")
                n = (await p.nodos())["uno"]["miradas"]

                async def otra():
                    return (await p.nodos())["uno"]["miradas"] > n + 1
                await hasta(otra, "se vuelve a mirar")
                fila = p.fila(j)
                c, r = await p("POST", f"escritorios/{j}/suspender", {})
                assert c == 409 and "actualizar" in r["error"] and p.fila(j) == fila, (c, r)
                _, x = await p("GET", f"escritorios/{j}/suspender", estado=200)
                assert "actualizar" in x["motivo"], x
                assert p.sql("PRAGMA integrity_check") == [("ok",)] and not p.sql("PRAGMA foreign_key_check")
    print("segundo_nodo_solo suspender: bien")


async def copias_de_seguridad():
    """La copia del centro trae los discos de los nodos. Si uno no se puede traer, se dice y esa copia no pasa por completa."""
    os.environ["VDI_RAM_MAX"] = "4096"
    os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
    async with portales(preparar) as (_, _, datos, sesiones):
        uno = Nodo(datos.parent, "uno", 40000)
        base = poner_plantilla(datos)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            def contenido(volumen):
                return (uno.c / "discos" / volumen).read_bytes()

            async with rust(datos) as url:
                p = Portal(cliente, url, datos, sesiones)
                await alta(p, uno)
                i = await p.crear("Parado")
                await queda(p, i, "apagado")
                (uno.c / "discos" / p.fila(i)["volumen"]).write_bytes(b"lo del parado")
                await p("POST", f"discos/{i}/puntos", {"nombre": "A"}, estado=202)
                await queda(p, i, "apagado")
                (punto,) = [v for (v,) in p.sql("SELECT volumen FROM puntos WHERE escritorio=?", i)]
                j = await p.crear("En marcha", encender=True)
                await queda(p, j, "listo")
                (uno.c / "discos" / p.fila(j)["volumen"]).write_bytes(b"lo del que esta en marcha")
                suyos = [p.fila(i)["volumen"], punto, p.fila(j)["volumen"]]

                r = Lado(cliente, url, sesiones["admin"], datos.parent / "copias-nodo")
                await r("POST", "copias/ajustes", {**BIEN, "carpeta": ""})
                carpeta = r.c = Path((await r.ver())["ruta"])

                async def copia():
                    d = await r.copia()
                    m = copias.manifiesto(d)
                    return d, m, {x["volumen"]: x for x in m["discos"]}, {x["volumen"]: x["motivo"] for x in m["saltados"]}

                async def sin_de_paso():
                    await hasta(lambda: not [d for d in uno.discos() if "-copia-" in d] and not p.sql("SELECT 1 FROM nodo_borrar"), "sin discos de paso")

                primera, m, van, faltan = await copia()
                assert not set(suyos) & set(faltan), faltan
                for v in suyos:
                    assert dentro(primera, van[v]) == contenido(v), v
                assert van[suyos[0]]["base"] == base and base in van and van[suyos[2]]["como"] == "en marcha"
                assert van[suyos[2]]["base"] is None and {i, j} <= {x["id"] for x in m["escritorios"]}
                await sin_de_paso()
                _, x = await p("GET", "copias/escritorios", estado=200)
                por = {e["id"]: e["copia"] for e in x["escritorios"]}
                assert por[i] == por[j] == primera.name, x

                # Lo que no ha cambiado no se vuelve a traer.
                traidos = len(uno.ordenes("leer"))
                _, _, van, faltan = await copia()
                assert van[suyos[0]]["como"] == van[punto]["como"] == "igual" and not set(suyos) & set(faltan)
                assert len(uno.ordenes("leer")) == traidos + 1, uno.ordenes("leer")[traidos:]
                await sin_de_paso()

                for fallo, motivo in (("caido", "no contesta"), ("viejo", "actualizar"), ("leer", "No se ha podido leer")):
                    if fallo == "leer":
                        uno.poner("corte", "leer")
                        # Cambiado, para que no le valga el de la copia anterior.
                        for v in suyos[:2]:
                            (uno.c / "discos" / v).write_bytes(contenido(v) + b"+")
                    else:
                        uno.poner(fallo)
                    if fallo == "caido":
                        await estado_de(p, "uno", "sin-conexion")
                    else:
                        n = (await p.nodos())["uno"]["miradas"]

                        async def otra():
                            return (await p.nodos())["uno"]["miradas"] > n + 1
                        await hasta(otra, "se vuelve a mirar")
                    d, _, van, faltan = await copia()
                    assert set(suyos) <= set(faltan) and all(motivo in faltan[v] for v in suyos), (fallo, faltan)
                    assert not set(suyos) & set(van) and not [f for f in d.iterdir() if any(v in f.name for v in suyos)]
                    ultima = (await r.ver())["ultima"]
                    assert ultima["saltados"] >= 3 and "sin copiar" in ultima["texto"], ultima
                    _, x = await p("GET", "copias/escritorios", estado=200)
                    assert d.name not in [e["copia"] for e in x["escritorios"] if e["id"] in (i, j)], x
                    uno.quitar("corte" if fallo == "leer" else fallo)
                    await estado_de(p, "uno", "conectado")
                    n = (await p.nodos())["uno"]["miradas"]

                    async def de_nuevo():
                        return (await p.nodos())["uno"]["miradas"] > n + 1
                    await hasta(de_nuevo, "se vuelve a mirar")
                await sin_de_paso()

                # La base de un disco la dice el nodo: si no es una plantilla que se le mandó, no entra en la copia, o al
                # recuperarlo quedaría encima del disco de otro. El punto se copia después del disco que nombra.
                bien = uno.estado()["discos"][punto]["base"]
                for dicha in (p.fila(j)["volumen"], bien):
                    e = uno.estado()
                    e["discos"][punto]["base"] = dicha
                    uno.poner("estado.json", json.dumps(e))
                    (uno.c / "discos" / punto).write_bytes(contenido(punto) + b"+")
                    d, _, van, faltan = await copia()
                    if dicha == bien:
                        assert punto in van, faltan
                    else:
                        assert punto not in van and "no se le ha mandado" in faltan[punto], (van.get(punto), faltan)
                await sin_de_paso()

                # Una copia suelta no se puede poner en un nodo, y se dice.
                c, x = await p("POST", f"copias/{primera.name}/recuperar", {"escritorio": i})
                assert c == 409 and "otro servidor" in x["error"], (c, x)
                assert p.fila(i)["nodo"] and p.sql("PRAGMA integrity_check") == [("ok",)]

                # Con cabecera como la de un disco de verdad: al restaurar se le escribe la base de su sitio nuevo.
                for v, dentro_de, con in ((suyos[0], b"lo del parado, ahora", base), (suyos[1], b"el punto", base),
                                          (suyos[2], b"lo del que esta en marcha", "")):
                    (uno.c / "discos" / v).write_bytes(disco(dentro_de, con))
                clara, *_ = await copia()
                await r("POST", "copias/ajustes", {**BIEN, "carpeta": "", "cifrado": FRASE})
                cifrada = await r.copia()
                # Cifrada, la de Python ya no la entiende: se mira el manifiesto a pelo.
                assert json.loads((cifrada / "manifiesto.json").read_text())["cifrado"]
                await sin_de_paso()
                originales = {v: contenido(v) for v in suyos}
                entradas = p.sql("SELECT * FROM sesiones")

            for d, entorno in ((clara, {}), (cifrada, {"VDI_CLAVE_COPIAS": FRASE})):
                nuevo = datos.parent / f"limpio-{len(entorno)}"
                hecho = subprocess.run([sys.argv[1], "copias", "restaurar", str(d)], capture_output=True, text=True, timeout=300,
                                       env={**os.environ, **entorno, "VDI_DATOS": str(nuevo), "VDI_PRUEBA_RESTAURAR": str(nuevo / "discos-de-prueba")})
                assert hecho.returncode == 0, (hecho.stdout, hecho.stderr)
                for v, con in zip(suyos, (base, base, "")):
                    ruta = str(nuevo / "discos-de-prueba" / con).encode() if con else b""
                    esperado = originales[v]
                    if con:
                        # La cabecera: dónde está escrita la base (400), lo que mide la ruta y la ruta. Lo demás, byte a byte.
                        viejo = f"/almacen/{con}".encode()
                        esperado = (esperado[:16] + len(ruta).to_bytes(4) + esperado[20:400] + ruta.ljust(len(viejo), b"\0")
                                    + esperado[400 + max(len(ruta), len(viejo)):])
                    hay = (nuevo / "discos-de-prueba" / v).read_bytes()
                    assert hay == esperado, (v, len(hay), len(esperado), hay[:460], esperado[:460])
                with closing(sqlite3.connect(nuevo / "portal.db")) as db:
                    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and not db.execute("PRAGMA foreign_key_check").fetchall()
                    assert not db.execute("SELECT 1 FROM nodo_escritorios").fetchall() and not db.execute("SELECT 1 FROM nodo_trabajos").fetchall()
                    for e, v in ((i, suyos[0]), (j, suyos[2])):
                        assert db.execute("SELECT volumen FROM escritorios WHERE id=?", [e]).fetchall() == [(v,)]
                    assert db.execute("SELECT volumen FROM puntos WHERE escritorio=?", [i]).fetchall() == [(punto,)]
                # La copia no trae las sesiones abiertas: se le pone la de antes para entrar.
                with closing(sqlite3.connect(nuevo / "portal.db")) as db, db:
                    for fila in entradas:
                        db.execute(f"INSERT OR IGNORE INTO sesiones VALUES({','.join('?' * len(fila))})", fila)
                async with rust(nuevo) as url:
                    q = Portal(cliente, url, nuevo, sesiones)
                    _, x = await q("GET", "estado", estado=200)
                    estados = {e["id"]: e for e in x["escritorios"]}
                    assert {i, j} <= set(estados) and not any(estados[e].get("limitado") for e in (i, j)), estados
                    await q("POST", f"escritorios/{i}/encender", {}, estado=200)
                    await queda(q, i, "listo")
    print("segundo_nodo_solo copias: bien")


if __name__ == "__main__":
    asyncio.run(probar())
    asyncio.run(restaurando())
    asyncio.run(puntos())
    asyncio.run(suspender())
    asyncio.run(copias_de_seguridad())
    asyncio.run(caida_a_medias())
    asyncio.run(con_almacenes())
    asyncio.run(por_ssh())
