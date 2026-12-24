"""El árbol de una plantilla: quién lo ve, qué nombres enseña y que mirarlo no cambia nada."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from papelera import preparar
from solo_base import portales, rust


def inicio(a):
    preparar(a)  # «base» es de gestor (2); e y f del alumnado de general, g de «otra»
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('doc','Doc','vdi-doc','lista',0,3)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('t','t',4,4,'doc','t','vdi-t',1024,1,'aislada','papelera',0)")


def base_de_datos(datos):
    """Con el portal parado: en marcha tiene la base para él solo. Las sesiones anotan cuándo se han visto."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return [x for x in db.iterdump() if "sesiones" not in x and "accesos" not in x]


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        async with rust(datos) as base:
            pass
        antes = base_de_datos(datos)
        async with rust(datos) as base:
            for rol, i in (("admin", "base"), ("gestor", "base"), ("docente", "doc")):
                async with cliente.get(f"{base}/api/plantillas/{i}/arbol", headers={"Cookie": "vdi_sesion=" + sesiones[rol]}) as r:
                    assert r.status == 200, await r.text()
        assert base_de_datos(datos) == antes, "Mirar el árbol ha cambiado la base."
        async with rust(datos) as base:
            async def pedir(rol, ruta, d=None, cod=200):
                h = {"Origin": base}
                if rol:
                    h["Cookie"] = "vdi_sesion=" + sesiones[rol]
                async with cliente.request("POST" if d is not None else "GET", base + "/api/" + ruta, headers=h, json=d) as r:
                    x = await r.json()
                    assert r.status == cod, (rol, ruta, r.status, x)
                    return x

            await pedir(None, "plantillas/base/arbol", cod=401)
            await pedir("alumno", "plantillas/base/arbol", cod=403)
            await pedir("docente", "plantillas/base/arbol", cod=404)
            for i in ("sin-plantilla", "no-existe"):
                await pedir("admin", f"plantillas/{i}/arbol", cod=404)

            x = await pedir("admin", "plantillas/base/arbol")
            assert not x["bloqueada"] and x["otros"] == 0 and len(x["escritorios"]) == 3, x
            assert x["queda"] == [] and x["libera"] == {"bytes": 0, "sin_tamano": 0}, x
            # La gestión no alcanza a la categoría «otra»: solo el número, y no se puede eliminar.
            x = await pedir("gestor", "plantillas/base/arbol")
            assert x["bloqueada"] and x["otros"] == 1, x
            assert sorted(e["nombre"] for e in x["escritorios"]) == ["e", "f"], x
            assert "Ajena" not in str(x), x
            assert x["queda"][0]["escritorios"] == 3, x
            # Lo que ya está en la papelera sigue sujetando el disco.
            x = await pedir("docente", "plantillas/doc/arbol")
            assert x["papelera"] == 1 and x["escritorios"] == [], x
            assert x["queda"] == [dict(bytes=0, anterior=False, escritorios=1, papelera=1, plantillas=[], otras_plantillas=0)], x

            # La copia nace de ella y comparte su disco.
            await pedir("docente", "plantillas/doc/duplicar", {"nombre": "Copia"}, 201)
            x = await pedir("docente", "plantillas/doc/arbol")
            assert [(h["nombre"], h["comparte"], h["escritorios"]) for h in x["hijas"]] == [("Copia", True, 0)], x
            assert x["queda"][0]["plantillas"] == ["Copia"], x
            # De otra persona y sin compartir: solo se cuenta.
            await pedir("admin", "plantillas/doc/duplicar", {"nombre": "Secreta"}, 201)
            x = await pedir("docente", "plantillas/doc/arbol")
            assert x["hijas_otras"] == 1 and "Secreta" not in str(x) and x["queda"][0]["otras_plantillas"] == 1, x

asyncio.run(main())
