"""Gestión solo lleva las sesiones del laboratorio de timos que son enteras de su centro."""
import asyncio

import aiohttp
from solo_base import portales, rust

SESIONES = {}


def preparar(a):
    a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
    i = a.crear_persona("fuera", "De Otro Centro", "A", "alumno", cifrada="externa$$")[0]
    a.hacer("UPDATE personas SET categoria='otra' WHERE id=?", i)
    SESIONES["fuera"] = i


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with rust(datos) as base:
            async def pedir(quien, metodo, ruta, datos=None):
                cabeceras = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[quien]}
                async with cliente.request(metodo, base + "/api/timos/sesiones" + ruta, headers=cabeceras, json=datos) as r:
                    return r.status, await r.json()

            async def crear(quien, **quienes):
                estado, dicho = await pedir(quien, "POST", "", {"titulo": "Práctica", "escenario": "oficina-basico", **quienes})
                assert estado == 201, (estado, dicho)
                return dicho["id"]

            alumno = 4
            mezclada = await crear("admin", personas=[alumno, SESIONES["fuera"]])
            del_centro = await crear("admin", personas=[alumno])
            de_docencia = await crear("gestor", personas=[alumno])

            for metodo, resto, cuerpo in (("GET", "", None), ("GET", "/resultados", None),
                                          ("POST", "/solucion", {"mostrar": True}), ("DELETE", "", None)):
                estado, dicho = await pedir("gestor", metodo, f"/{mezclada}{resto}", cuerpo)
                assert estado == 404, (metodo, resto, estado, dicho)
            estado, lista = await pedir("gestor", "GET", "")
            assert estado == 200 and {s["id"] for s in lista} == {del_centro, de_docencia}, lista
            for s in (del_centro, de_docencia):
                estado, dicho = await pedir("gestor", "GET", f"/{s}/resultados")
                assert estado == 200 and [p["id"] for p in dicho["personas"]] == [alumno], (estado, dicho)
            # Quien la creó y quien está apuntado siguen igual.
            estado, dicho = await pedir("admin", "GET", f"/{mezclada}/resultados")
            assert estado == 200 and len(dicho["personas"]) == 2, (estado, dicho)
            estado, _ = await pedir("alumno", "GET", f"/{mezclada}")
            assert estado == 200
    print("permisos_timos_solo: OK")


asyncio.run(main())
