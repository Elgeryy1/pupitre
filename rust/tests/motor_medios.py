"""Ampliar, liberar y medios con el controlador de pruebas de libvirt, que ni amplía ni escribe discos: aquí se ve que lo denegado es igual
que en Python y que un fallo o una caída no dejan nada a medias. Lo que sale bien está en src/bin/pupitre/solo/obras/pruebas.rs."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import sys

import aiohttp
from motor_solo import Lento, Los, inicio
from solo_base import arrancar, portales, rust

ISO = bytes(32769) + b"CD001" + bytes(60000)
EXE = b"MZ controladores de prueba" * 200


def cabeceras(url, sesion):
    return {"Origin": url, "Cookie": "vdi_sesion=" + sesion}


async def subir(c, url, sesion, i, dato=ISO, desde=0):
    async with c.put(f"{url}/api/medios/{i}/datos?desde={desde}", data=dato, headers=cabeceras(url, sesion)) as r:
        return r.status


async def alta(c, url, sesion, estado=201, **d):
    async with c.post(url + "/api/medios", json={"nombre": "M", "tipo": "iso", "tam": len(ISO), **d}, headers=cabeceras(url, sesion)) as r:
        assert r.status == estado, await r.text()
        return (await r.json()).get("id")


def leer(datos, sql):
    """Con el portal parado: mientras, la base es solo suya."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


async def discos(cliente):
    async with portales(inicio, Lento()) as (a, original, datos, sesiones):
        antes = leer(datos, "SELECT estado,disco,disco_gb,volumen,aviso FROM escritorios WHERE id='e'")
        async with rust(datos) as base:
            p = Los(cliente, a, original, base, sesiones)
            for que, d in (("ampliar", {"gib": 30}), ("liberar", {})):
                await p.pedir("POST", "discos/e/" + que, 403 if que == "ampliar" else 409, d)
                await p.pedir("POST", "discos/g/" + que, 404, d, "gestor")
            for gib in (0, -1, "3", None, 9999, 2**70):
                await p.pedir("POST", "discos/e/ampliar", 400, {"gib": gib}, "gestor")
            await p.pedir("POST", "discos/e/liberar", 409, {}, "gestor")
            async def en_rust(que, d, i="e"):
                async with cliente.post(f"{base}/api/discos/{i}/{que}", json=d, headers=cabeceras(base, sesiones["gestor"])) as r:
                    return r.status, (await r.json()).get("error")
            # No sabe ampliar: no se apunta nada, y no se queda apartado.
            for s, _ in await asyncio.gather(*(en_rust("ampliar", {"gib": 30}) for _ in range(6))):
                assert s in (409, 500), s
            assert (await en_rust("ampliar", {"gib": 30}))[0] == 500
            await p.pedir("POST", "escritorios/e/encender")
            await p.esperar("e", "listo")
            await p.pedir("POST", "discos/e/ampliar", 409, {"gib": 30}, "gestor")
            # Dentro no hay nadie que conteste.
            s, aviso = await en_rust("liberar", {})
            assert (s, aviso) == (409, "El escritorio no ha respondido. Inténtalo de nuevo en un momento."), (s, aviso)
            await p.suelto("e", "POST", "escritorios/e/forzar")
            await p.esperar("e", "apagado")
        assert leer(datos, "SELECT estado,disco,disco_gb,volumen,aviso FROM escritorios WHERE id='e'") == antes


async def medios(cliente):
    os.environ["VDI_PRUEBA_PRISA"] = "1"
    async with portales(inicio, Lento()) as (a, _, datos, sesiones):
        async with rust(datos) as base:
            async def uno(i):
                async with cliente.get(f"{base}/api/medios/{i}", headers=cabeceras(base, sesiones["docente"])) as r:
                    return r.status, await r.json()
            await alta(cliente, base, sesiones["alumno"], 403)
            await alta(cliente, base, sesiones["docente"], 413, tam=13 << 30)
            i = await alta(cliente, base, sesiones["docente"])
            for _ in range(3):
                # Sin poder escribir no se da nada por recibido, y se puede repetir.
                assert await subir(cliente, base, sesiones["alumno"], i) == 403
                assert await subir(cliente, base, sesiones["docente"], i, desde=5) == 409
                assert await subir(cliente, base, sesiones["docente"], i) == 500
                s, m = await uno(i)
                assert (s, m["estado"], m["recibido"]) == (200, "subiendo", 0), m
            async with cliente.delete(f"{base}/api/medios/{i}", headers=cabeceras(base, sesiones["docente"])) as r:
                assert r.status == 200, await r.text()
            assert (await uno(i))[0] == 404
            await asyncio.sleep(5)
        assert not (sobran := leer(datos, "SELECT volumen FROM sobrantes")), sobran


async def caida(cliente):
    """El portal muere a mitad de una subida, con una descarga a medias y con los controladores de Windows por poner."""
    os.environ["VDI_PRUEBA_PRISA"] = "1"
    os.environ["VDI_PRUEBA_WINDOWS"] = json.dumps({"tam": len(EXE), "huella": hashlib.sha256(EXE).hexdigest(), "url": "https://127.0.0.1:9/x.exe", "archivo": "x.exe"})
    async with portales(inicio, Lento()) as (a, _, datos, sesiones):
        proceso = await arrancar(datos)
        base = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip().removeprefix("Pupitre en ")
        i = await alta(cliente, base, sesiones["docente"])
        async def lento():
            yield ISO[:50000]
            await asyncio.sleep(30)
            yield ISO[50000:]
        h = {**cabeceras(base, sesiones["docente"]), "Content-Length": str(len(ISO))}
        sube = asyncio.create_task(cliente.put(f"{base}/api/medios/{i}/datos?desde=0", data=lento(), headers=h).__aenter__())
        await asyncio.sleep(1)
        proceso.kill()
        await proceso.wait()
        await asyncio.gather(sube, return_exceptions=True)
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("INSERT INTO medios(id,nombre,tipo,volumen,tam,recibido,estado,origen,dueno,creado,tocado) VALUES('red','R','iso','vdi-medio-red.iso',90000,70000,'bajando','https://ejemplo.invalid/x.iso',3,0,0)")
            assert db.execute("SELECT estado,recibido FROM medios WHERE id=?", (i,)).fetchone() == ("subiendo", 0)
        (datos / "windows").mkdir(exist_ok=True)
        (datos / "windows" / "x.exe").write_bytes(EXE)
        # Arranca aunque el CD no se pueda escribir, y no lo da por puesto.
        async with rust(datos) as base:
            for m, estado, recibido in ((i, "subiendo", 0), ("red", "error", 70000)):
                async with cliente.get(f"{base}/api/medios/{m}", headers=cabeceras(base, sesiones["admin"])) as r:
                    x = await r.json()
                    assert (r.status, x["estado"], x["recibido"]) == (200, estado, recibido), x
            await asyncio.sleep(1.5)
            async with cliente.put(base + "/api/windows/controladores", data=EXE, headers=cabeceras(base, sesiones["admin"])) as r:
                assert r.status == 500, await r.text()
            async with cliente.delete(f"{base}/api/medios/{i}", headers=cabeceras(base, sesiones["admin"])) as r:
                assert r.status == 200, await r.text()
            await asyncio.sleep(5)
        assert not (sobran := leer(datos, "SELECT volumen FROM sobrantes")), sobran
        assert not leer(datos, "SELECT 1 FROM ajustes WHERE clave='windows_cd'")
        assert leer(datos, "SELECT id FROM medios") == [("red",)]


async def principal():
    async def una(parte):
        async with aiohttp.ClientSession() as c:
            await asyncio.wait_for({"discos": discos, "medios": medios, "caida": caida}[parte](c), 60)
    for parte in sys.argv[2:]:
        await una(parte)


if __name__ == "__main__":
    asyncio.run(principal())
