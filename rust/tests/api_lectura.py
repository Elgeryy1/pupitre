"""Claves ficticias de API por GET y HEAD sobre dos bases desechables."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from referencia_api import sin_nuevas
from solo_base import portales, rust, web
from vdi.acceso_cuentas import huella


def clave(nombre):
    return "pup_prueba_" + nombre


def preparar(a, ahora):
    a.crear_persona("inactiva", "Cuenta inactiva", "A", "docente", cifrada="externa$$")
    a.crear_persona("alumna", "Cuenta alumna", "A", "alumno", cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE id=5")
    claves = (
        ("lectura", 3, "lectura", None, ahora + 3600),
        ("asistente", 3, "asistente", ahora - 10, ahora + 3600),
        ("todo", 3, "todo", ahora - 70, ahora + 3600),
        ("limitada", 3, "lectura", None, ahora + 3600),
        ("admin", 1, "todo", None, ahora + 3600),
        ("caducada", 3, "todo", None, ahora - 1),
        ("inactiva", 5, "todo", None, ahora + 3600),
        ("alumna", 6, "todo", None, ahora + 3600),
    )
    for nombre, pid, permiso, usada, caduca in claves:
        f = clave(nombre)
        a.hacer(
            """INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,usada,permiso)
               VALUES(?,?,?,?,?,?,?,?)""",
            huella("api", f), nombre, f[-4:], pid, 1, caduca, usada, permiso,
        )
    a.hacer(
        """INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca)
           VALUES(?,?,?,?,?,?)""",
        huella("api", clave("anterior")), "anterior", "rior", 3, 1, ahora + 3600,
    )
    # De ahora: un borrador de más de un día lo descartan los dos portales en su repaso, y la prueba leía un 404.
    for id, autor in (("propia", 3), ("ajena", 2)):
        a.hacer(
            "INSERT INTO tareas(id,titulo,carpeta,autor,creado,recoge) VALUES(?,?,?,?,?,0)",
            id, "Tarea " + id, "Pruebas", autor, ahora,
        )


async def pedir(cliente, base, ruta, ficha, metodo="GET", **headers):
    h = {"Authorization": "Bearer " + ficha} if ficha is not None else {}
    h.update(headers)
    async with cliente.request(metodo, base + "/api/" + ruta, headers=h) as r:
        cab = {k: r.headers.get(k) for k in (*web.CABECERAS, "Content-Type", "Cache-Control", "Set-Cookie")}
        return r.status, cab, None if metodo == "HEAD" else await r.json()


async def comparar(cliente, original, base, ruta, nombre, estado=200, metodo="GET", sin=None, **headers):
    f = clave(nombre) if nombre else None
    py = await pedir(cliente, original, ruta, f, metodo, **headers)
    rs = await pedir(cliente, base, ruta, f, metodo, **headers)
    if sin:
        rs = (*rs[:2], sin(rs[2]))
    assert py == rs and rs[0] == estado, (ruta, nombre, metodo, py, rs)
    if nombre or "Authorization" in headers:
        assert rs[1]["Set-Cookie"] is None
    return rs[2]


def usadas(bd):
    return dict(bd.execute("SELECT nombre,usada FROM claves_api"))


async def permisos(cliente):
    ahora = time.time()
    async with portales(lambda a: preparar(a, ahora)) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            async def comprobar(ruta, nombre, estado=200, metodo="GET", **h):
                return await comparar(cliente, original, base, ruta, nombre, estado, metodo, **h)

            catalogos = {}
            for permiso in ("lectura", "asistente", "todo"):
                persona = (await comprobar("yo", permiso))["persona"]
                assert persona["usuario"] == "docente" and persona["suplente"] is None
                assert "marca" not in await comprobar("yo", permiso)
                lista = await comprobar("acceso/rutas", permiso, sin=sin_nuevas)
                catalogos[permiso] = {(x["metodo"], x["ruta"]) for x in lista}
                openapi = await comprobar("acceso/openapi.json", permiso, sin=sin_nuevas)
                assert set(openapi["paths"]) == {r for _, r in catalogos[permiso]}
                for metodo in ("GET", "HEAD"):
                    await comprobar("tareas/propia", permiso, metodo=metodo)
                    await comprobar("tareas/ajena", permiso, 404, metodo)
                    await comprobar("docentes", permiso, 200 if permiso == "todo" else 403, metodo)
                await comprobar("entradas/clase?tipo=grupo&valor=general/A", permiso)
            assert catalogos["lectura"] < catalogos["asistente"] < catalogos["todo"]
            assert ("POST", "/api/acceso/claves") not in catalogos["todo"]
            await comprobar("docentes", "anterior")
            await comprobar("docentes", "limitada", 403)
            await comprobar("acceso/ajustes", "todo", 403)
            await comprobar("acceso/ajustes", "admin")
            await comprobar("acceso/sesion", "todo", 409)
            await comprobar("acceso/sesion", "lectura", 403)
            await comprobar("docentes", None, Authorization="bEaReR  " + clave("todo"))
            h = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"}
            await comprobar("tareas/propia", "lectura", **h)
            await comprobar("tareas/propia", None, 403, Cookie="vdi_sesion=" + sesiones["docente"], **h)
            await comprobar("docentes", "ausente", 401, Cookie="vdi_sesion=" + sesiones["admin"])
            for nombre in ("caducada", "inactiva", "alumna"):
                await comprobar("docentes", nombre, 401)
                yo = await comprobar("yo", nombre)
                assert yo == {"configurado": True, "persona": None, "pendiente": None}
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            for valores in (usadas(a.db), usadas(bd)):
                for nombre in ("lectura", "todo", "admin", "anterior", "limitada"):
                    assert ahora <= valores[nombre] <= time.time(), valores
                assert valores["asistente"] == ahora - 10
                for nombre in ("caducada", "inactiva", "alumna"):
                    assert valores[nombre] is None


async def espera(cliente, ajuste):
    ahora = time.time()

    def configurar(a):
        preparar(a, ahora)
        if ajuste == "condiciones":
            a.ajustar("condiciones", {"activas": True, "texto": "Condiciones de prueba", "version": 1})
        elif ajuste == "clave":
            a.hacer("UPDATE personas SET cambiar=1,motivo_clave='pedida' WHERE id=3")
        else:
            a.ajustar("mantenimiento", {"global": True, "texto": "Volvemos pronto.", "categorias": []})
        a.hacer("UPDATE personas SET mudar=? WHERE id=3", ahora - 100)

    async with portales(configurar) as (a, original, datos, _):
        async with rust(datos) as base:
            async def comprobar(ruta, nombre, estado=200):
                return await comparar(cliente, original, base, ruta, nombre, estado)

            motivo = await comprobar("tareas/propia", "lectura", 503 if ajuste == "mantenimiento" else 403)
            yo = await comprobar("yo", "asistente")
            if ajuste == "mantenimiento":
                assert yo["persona"] is None and motivo == {"error": "Volvemos pronto."}
                await comprobar("docentes", "admin")
            elif ajuste == "condiciones":
                assert yo["pendiente"] == motivo["pendiente"] == "condiciones"
                assert (await comprobar("acceso/condiciones", "todo"))["pendiente"]
            else:
                assert yo["persona"]["cambiar"] == 1
                assert yo["persona"]["motivo"] == "Te han pedido que elijas una contraseña nueva."
                assert yo["pendiente"] is None and motivo == {"error": "Cambia antes tu contraseña."}
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            for valores in (usadas(a.db), usadas(bd)):
                assert ahora <= valores["lectura"] <= time.time()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await permisos(cliente)
        for ajuste in ("condiciones", "clave", "mantenimiento"):
            await espera(cliente, ajuste)


if __name__ == "__main__":
    asyncio.run(principal())
