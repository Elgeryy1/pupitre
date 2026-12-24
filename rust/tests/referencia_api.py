"""Compara el catálogo de API y documenta cómo regenerar su instantánea."""
import asyncio
import json
from pathlib import Path
import sys

import aiohttp
from solo_base import ROLES, igual, portales, rust
from vdi import openapi

RUTAS = "acceso/rutas"
OPENAPI = "acceso/openapi.json"
CATALOGO = Path(__file__).resolve().parents[1] / "src/bin/pupitre/solo/referencia_api.json"


def solo_rust():
    """Las que Python no tiene: van en el catálogo con «solo_rust»."""
    return [x for x in json.loads(CATALOGO.read_text(encoding="utf-8")) if x.get("solo_rust")]


def sin_nuevas(x):
    """Quita de la lista, o del OpenAPI, las que solo tiene Rust."""
    nuevas = {(f["metodo"], f["ruta"]) for f in solo_rust()}
    if isinstance(x, list):
        return [f for f in x if (f["metodo"], f["ruta"]) not in nuevas]
    if "paths" in x:
        for metodo, ruta in nuevas:
            camino = x["paths"].get(ruta, {})
            camino.pop(metodo.lower(), None)
            if not set(camino) - {"parameters"}:
                x["paths"].pop(ruta, None)
    return x


async def generar(cliente):
    nuevas = solo_rust()
    async with portales() as (_, original, _, sesiones):
        cabeceras = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        async with cliente.get(original + "/api/" + RUTAS, headers=cabeceras) as r:
            r.raise_for_status()
            fichas = await r.json()
    lineas = []
    for f in fichas:
        campos = openapi.campos(f["que"]) if f["metodo"] in ("POST", "PUT", "PATCH") else {}
        if campos:
            f["campos"] = campos
        lineas.append("  " + json.dumps(f, ensure_ascii=False))
    lineas += ["  " + json.dumps(f, ensure_ascii=False) for f in nuevas]
    CATALOGO.write_text("[\n" + ",\n".join(lineas) + "\n]\n", encoding="utf-8")


async def comparar(cliente, direccion):
    def preparar(a):
        a.ajustar("direccion", direccion)

    async with portales(preparar) as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for rol in (*ROLES, None):
                cod = 200 if rol in ("admin", "gestor", "docente") else 403 if rol else 401
                rutas = await igual(cliente, original, base, sesiones, rol, "GET", RUTAS, estado=cod, sin=sin_nuevas)
                api = await igual(cliente, original, base, sesiones, rol, "GET", OPENAPI, estado=cod, sin=sin_nuevas)
                if cod == 200:
                    assert api["servers"] == [{"url": direccion or "/"}]
                    assert len(rutas) == sum(
                        len(set(camino) - {"parameters"}) for camino in api["paths"].values()
                    )
                    assert ("/api/acceso/ajustes" in api["paths"]) == (rol == "admin")
            for ruta in (RUTAS, OPENAPI):
                for url in (original, base):
                    h = {"Cookie": "vdi_sesion=" + sesiones["docente"]}
                    async with cliente.head(url + "/api/" + ruta, headers=h) as r:
                        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
                        assert not await r.read()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        if "--generar" in sys.argv:
            await generar(cliente)
        else:
            await comparar(cliente, "")
            await comparar(cliente, "https://pupitre.example")


if __name__ == "__main__":
    asyncio.run(principal())
