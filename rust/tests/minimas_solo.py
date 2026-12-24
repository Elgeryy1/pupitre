"""La máquina mínima. Solo la tiene Rust: se comprueba que menos de 1 GB vale en una plantilla marcada y en ninguna otra,
que la marca pasa a lo que sale de ella y que la memoria se cuenta con lo que gasta QEMU."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import portales, rust


def preparar(a):
    for i in ("normal", "debian13minima"):
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES(?,?,?,'lista',0,3)", i, i, "vdi-" + i)
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('minimas','[\"debian13minima\"]')")


async def principal(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        async with rust(datos) as base:
            async def pedir(rol, metodo, ruta, s=200, json_=None):
                h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
                async with cliente.request(metodo, f"{base}/api/{ruta}", headers=h, json=json_) as r:
                    cuerpo = await r.json()
                    assert r.status == s, (rol, metodo, ruta, json_, r.status, cuerpo)
                    return cuerpo

            def nuevo(plantilla, ram, nombre="E"):
                return {"nombre": nombre, "plantilla": plantilla, "ram": ram, "cpu": 1, "red": "aislada"}

            estado = await pedir("docente", "GET", "estado")
            marcas = {p["id"]: p.get("minima", False) for p in estado["plantillas"]}
            assert marcas["debian13minima"] and not marcas["normal"], marcas

            # Permitido solo en la mínima, y solo los tamaños de la lista.
            for ram in (256, 384, 512, 768):
                await pedir("docente", "POST", "escritorios", 400, nuevo("normal", ram))
            for ram in (128, 300, 1000):
                await pedir("docente", "POST", "escritorios", 400, nuevo("debian13minima", ram))
            await pedir("docente", "POST", "escritorios", 201, nuevo("normal", 1024, "N"))
            pequena = (await pedir("docente", "POST", "escritorios", 201, nuevo("debian13minima", 256, "P")))["id"]
            grande = (await pedir("docente", "GET", "estado"))
            normal = next(e["id"] for e in grande["escritorios"] if e["nombre"] == "N")

            # Al editar manda la plantilla del escritorio.
            await pedir("docente", "POST", f"equipos/{pequena}", 200, {"ram": 384})
            await pedir("docente", "POST", f"equipos/{normal}", 400, {"ram": 384})

            # La cuota de memoria cuenta lo asignado más lo de QEMU.
            await pedir("docente", "POST", f"escritorios/{pequena}/encender", 200, {})
            uso = (await pedir("docente", "GET", "cuota"))["uso"]
            assert uso["ram"] == 384 + 64, uso
            await pedir("docente", "POST", f"escritorios/{normal}/encender", 200, {})
            uso = (await pedir("docente", "GET", "cuota"))["uso"]
            assert uso["ram"] == 384 + 64 + 1024, uso

            # Duplicar una mínima da otra mínima; duplicar una normal, no.
            copia = (await pedir("docente", "POST", "plantillas/debian13minima/duplicar", 201, {"nombre": "Copia"}))["id"]
            otra = (await pedir("docente", "POST", "plantillas/normal/duplicar", 201, {"nombre": "Otra"}))["id"]
            await pedir("docente", "POST", "escritorios", 201, nuevo(copia, 256, "C"))
            await pedir("docente", "POST", "escritorios", 400, nuevo(otra, 256, "O"))

            # Despliegues y clases: las mismas reglas, pieza a pieza.
            persona = {"con": "persona", "valor": 4}
            def reparto(plantilla, ram):
                return {"nombre": f"{plantilla} {ram}", "para": [persona], "piezas": [{"nombre": "x", "plantilla": plantilla, "ram": ram, "cpu": 1, "red": "aislada"}]}
            await pedir("admin", "POST", "despliegues", 400, reparto("normal", 256))
            await pedir("admin", "POST", "despliegues", 201, reparto("debian13minima", 256))
            await pedir("admin", "POST", "clase", 400, {"grupo": "Redes", "nombres": ["Ana Uno"], "plantilla": "normal", "ram": 256, "cpu": 1, "red": "aislada"})

            # Guardar un escritorio mínimo como plantilla la marca; y al abrirla para cambiarla sigue admitiendo poco.
            guardada = (await pedir("docente", "POST", "plantillas", 202, {"escritorio": pequena, "nombre": "Guardada"}))
            estado = await pedir("docente", "GET", "estado")
            suya = next(p for p in estado["plantillas"] if p["nombre"] == "Guardada")
            assert suya.get("minima"), (guardada, suya)

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            marcas = json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='minimas'").fetchone()[0])
            assert "debian13minima" in marcas and copia in marcas and otra not in marcas, marcas


async def entero():
    async with aiohttp.ClientSession() as cliente:
        await principal(cliente)


asyncio.run(entero())
print("mínimas: bien")
