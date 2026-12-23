"""Vínculos externos y cambios de correo con alcance y reversión."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from solo_base import igual, portales, registro, rust


ALUMNO = "acceso/personas/4"


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.crear_persona("ajena", "Ajena", "A", "alumno", categoria="otra", cifrada="externa$$")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("UPDATE personas SET clave='local-de-prueba' WHERE id=3")
    a.hacer("UPDATE personas SET correo='anterior@centro.test' WHERE id=4")
    for proveedor, activo in (("primero", 1), ("segundo", 0)):
        a.hacer("INSERT INTO proveedores VALUES(?,'ldap',?,?,'{}',1)", proveedor, proveedor, activo)
    for persona, proveedor in ((3, "primero"), (4, "primero"), (4, "segundo"), (5, "primero")):
        a.hacer(
            "INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,1)",
            proveedor, f"externa-{persona}", persona,
        )
    for huella, clase, persona in (
        ("a", "correo", 4), ("b", "clave", 4), ("c", "otra", 4), ("d", "correo", 5),
    ):
        a.hacer("INSERT INTO fichas VALUES(?,?,?,'{}',?)", huella, clase, persona, time.time() + 3600)


def filas(db, sql):
    return [tuple(fila) for fila in db.execute(sql)]


def estado(db):
    return (
        filas(db, "SELECT id,correo FROM personas ORDER BY id"),
        filas(db, "SELECT persona,proveedor FROM identidades ORDER BY persona,proveedor"),
        filas(db, "SELECT huella,tipo,persona FROM fichas ORDER BY huella"),
        registro(db),
    )


async def probar(cliente):
    async with portales(preparar) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            async def comprobar(rol, metodo, ruta, codigo, datos=None):
                return await igual(cliente, original, base, sesiones, rol, metodo, ruta, datos, codigo)

            for rol, metodo, ruta, codigo in (
                (None, "DELETE", "acceso/vincular/primero", 401),
                ("admin", "DELETE", "acceso/vincular/primero", 404),
                ("alumno", "DELETE", "acceso/vincular/segundo", 200),
                ("alumno", "DELETE", "acceso/vincular/primero", 409),
                ("docente", "DELETE", "acceso/vincular/primero", 200),
                ("alumno", "POST", ALUMNO, 403),
                ("admin", "POST", "acceso/personas/1", 409),
                ("docente", "POST", "acceso/personas/2", 404),
                ("gestor", "POST", "acceso/personas/5", 404),
                ("admin", "POST", "acceso/personas/999", 404),
                ("gestor", "DELETE", "acceso/personas/5/primero", 404),
                ("docente", "DELETE", "acceso/personas/3/segundo", 409),
                ("alumno", "DELETE", ALUMNO + "/primero", 403),
            ):
                await comprobar(rol, metodo, ruta, codigo, {"correo": "nueva@centro.test"})
            for invalida in ("a@centro", "á@centro.test", "a@centro..test", "x" * 65 + "@centro.test",
                             "a\n@centro.test", "a@" + "x" * 249 + ".test"):
                await comprobar("docente", "POST", ALUMNO, 400, {"correo": invalida})
            for valida in ("\u001c  Prof+Clase@Centro.Test  ", 2, "Final@centro.test"):
                await comprobar("docente", "POST", ALUMNO, 200, {"correo": valida})
            await comprobar("gestor", "DELETE", ALUMNO + "/primero", 200)
            await comprobar("admin", "DELETE", ALUMNO + "/primero", 200)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert estado(db) == estado(a.db)
            assert filas(db, "SELECT correo FROM personas WHERE id=4") == [("Final@centro.test",)]
            assert filas(db, "SELECT persona,proveedor FROM identidades") == [(5, "primero")]
            assert filas(db, "SELECT huella FROM fichas ORDER BY huella") == [("c",), ("d",)]


async def suplencia(cliente):
    async with portales(preparar) as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for url in (original, base):
                cab = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"]}
                async with cliente.post(url + "/api/personas/3/ver-como", headers=cab, json={}) as r:
                    assert r.status == 200
                    cab["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
                for metodo, ruta in (
                    ("DELETE", "acceso/vincular/primero"),
                    ("POST", ALUMNO),
                    ("DELETE", ALUMNO + "/primero"),
                ):
                    async with cliente.request(metodo, url + "/api/" + ruta, headers=cab, json={}) as r:
                        assert r.status == 403
                        assert (await r.json())["error"] == (
                            "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto."
                        )


async def fallo(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        ruta = datos / "portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript(
                "CREATE TRIGGER rechazo BEFORE INSERT ON registro "
                "BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END"
            )
        async with rust(datos) as base:
            for rol, metodo, punto in (
                ("docente", "DELETE", "acceso/vincular/primero"),
                ("docente", "POST", ALUMNO),
                ("gestor", "DELETE", ALUMNO + "/primero"),
            ):
                cab = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
                async with cliente.request(
                    metodo, base + "/api/" + punto, headers=cab, json={"correo": "nuevo@centro.test"},
                ) as r:
                    assert r.status == 500 and "fallo de prueba" not in await r.text()
        with closing(sqlite3.connect(ruta)) as db:
            assert estado(db) == estado(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)
        await suplencia(cliente)
        await fallo(cliente)


asyncio.run(principal())
