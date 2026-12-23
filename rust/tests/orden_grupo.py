"""Compara las órdenes de grupo con dos portales desechables."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from solo_base import Falso, igual, portales, registro, rust


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.hacer("UPDATE personas SET nombre='Berta' WHERE id=4")
    ajena, _ = a.crear_persona("ajena", "Ajena", "A", "alumno", categoria="otra", cifrada="externa$$")
    ana, _ = a.crear_persona("ana", "Ana", "A", "alumno", cifrada="externa$$")
    celia, _ = a.crear_persona("celia", "Celia", "A", "alumno", cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE id=?", celia)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,2)")
    for i, dueno, plantilla in (
        ("b", 4, "sin-plantilla"), ("a", ana, "base"), ("c", celia, "base"),
        ("j", ajena, "base"), ("d", 3, "base"),
    ):
        a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
                   VALUES(?,?,?,?,?,?,?,1024,1,'aislada','apagado',0)""",
                i, i, dueno, dueno, plantilla, i, "vdi-" + i)
    a.ajustar("papelera", {"horas": 0})


def motor():
    m = Falso()
    for i in ("base", "a", "b", "c", "d", "j"):
        m.nuevo("vdi-" + i)
    return m


async def esperar(a, ids, estado, generacion=None):
    for _ in range(250):
        equipos = [a.escritorio(i) for i in ids]
        if all(e["estado"] == estado and (generacion is None or e["generacion"] == generacion) for e in equipos):
            return
        await asyncio.sleep(.02)
    raise AssertionError((ids, estado, generacion, equipos))


async def paridad(cliente):
    async with portales(preparar, motor()) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            async def pedir(rol="docente", cod=200, **d):
                return await igual(cliente, original, base, sesiones, rol, "POST", "grupo", d, cod)

            await pedir("alumno", 403, grupo="A", accion="apagar")
            await pedir(None, 401, grupo="A", accion="apagar")
            await pedir(cod=400, grupo="A", accion="forzar")
            await pedir("admin", 409, grupo="A", accion="encender")
            assert await pedir("docente", grupo="A", categoria="otra", accion="encender") == {"hechos": 0, "fallos": []}
            d = {"ambito": "grupo", "clave": "general/A", "cuota": {}, "limite": {"marcha": 1}}
            await igual(cliente, original, base, sesiones, "admin", "POST", "cuotas", d, 200)
            ajuste = "acceso/ajustes/mantenimiento"
            for global_activo in (True, False):
                await igual(cliente, original, base, sesiones, "admin", "POST", ajuste, {"global": global_activo}, 200)
                res = await pedir("admin", grupo="A", categoria="general", accion="encender")
                if global_activo:
                    assert res["hechos"] == 0
                    assert res["fallos"][0].startswith("Ana: Pupitre está en mantenimiento")
                else:
                    assert res["hechos"] == 1
                    assert [f.split(":")[0] for f in res["fallos"]] == ["Berta", "Celia"]
            await esperar(a, "a", "listo")
            assert (await pedir("gestor", grupo="A", accion="encender"))["hechos"] == 0
            assert (await pedir(grupo="A", accion="apagar"))["hechos"] == 1
            await esperar(a, "a", "apagado")
            assert await pedir(grupo="A", accion="apagar") == {"hechos": 0, "fallos": []}
            res = await pedir("admin", grupo="A", categoria="general", accion="restaurar")
            assert res == {"hechos": 2, "fallos": ["Berta: Este escritorio no sale de una plantilla: no hay nada a lo que volver."]}
            await esperar(a, "ac", "apagado", 2)

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert registro(db) == registro(a.db), (registro(db), registro(a.db))
            for sql in (
                "SELECT id,estado,generacion FROM escritorios ORDER BY id",
                "SELECT escritorio,persona,abierto FROM usos ORDER BY n",
            ):
                assert db.execute(sql).fetchall() == [tuple(r) for r in a.db.execute(sql)], sql


async def recuperacion(cliente):
    def reservas(a):
        preparar(a)
        inicio = int(time.time()) - 60
        a.hacer("INSERT INTO recursos(id,nombre,unidades,activo,creado) "
                "VALUES('a','Disponible',1,1,0),('z','Parado',1,0,0)")
        a.hacer("INSERT INTO usa VALUES('b','a',0),('b','z',0)")
        a.hacer("""INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado)
                   VALUES('serie','a','Aula',3,'general','escritorio','b',1,?,?,0,0)""", inicio, inicio + 3600)

    async with portales(reservas, motor()) as (_, _, datos, sesiones):
        async def pedir(base, status):
            h = {"Cookie": "vdi_sesion=" + sesiones["docente"], "Origin": base}
            async with cliente.post(base + "/api/grupo", headers=h, json={"grupo": "A", "accion": "encender"}) as r:
                assert r.status == status
                return await r.json()

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            db.executescript("""CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Grupo %'
                                BEGIN SELECT RAISE(ABORT,'fallo'); END;""")
        async with rust(datos) as base:
            await pedir(base, 500)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT id,estado FROM escritorios ORDER BY id").fetchall() == [(i, "apagado") for i in "abcdj"]
            assert not db.execute("SELECT * FROM usos").fetchall()
            db.execute("DROP TRIGGER rechazo")
            db.commit()
        async with rust(datos) as base:
            res = await pedir(base, 200)
            assert res["hechos"] == 1 and res["fallos"][0].startswith("Berta: «Parado» está desactivado"), res
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT estado FROM escritorios WHERE id='a'").fetchone() == ("listo",)
            assert db.execute("SELECT estado FROM escritorios WHERE id='b'").fetchone() == ("apagado",)
            assert db.execute("SELECT recurso,hasta FROM usa ORDER BY recurso").fetchall() == [("a", 0), ("z", 0)]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await paridad(cliente)
        await recuperacion(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
