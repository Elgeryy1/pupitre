"""Compara el alta repetible de una clase y sus fallos parciales."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import Falso, igual, portales, registro, rust
from vdi.almacen import coincide


BASE = {
    "grupo": "1A", "nombres": ["Ana Gil", "José Núñez", "ANA GIL", "李"],
    "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet",
}


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.hacer("INSERT INTO grupos(categoria,nombre) VALUES('general','Sin alumnado')")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/Cupo',?)",
            json.dumps({"personas": 1, "escritorios": 0}))


def resumen(r):
    return {
        **r, "personas": [{**p, "clave": bool(p["clave"])} for p in r["personas"]],
    }


async def repetir(cliente):
    py_claves, rs_claves = {}, {}
    async with portales(preparar, Falso()) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            for rol, d, estado in (
                ("alumno", {}, 403), (None, {}, 401),
                ("docente", {"grupo": "A"}, 403),
                ("docente", {"grupo": "sin alumnado"}, 403),
                ("admin", {"categoria": "inexistente"}, 400),
                ("docente", {"plantilla": "no existe"}, 400),
                ("docente", {"grupo": 1}, 400),
                ("docente", {"nombres": ["A"] * 41}, 400),
                ("docente", {"nombres": ["A", 1]}, 400),
                ("docente", {"ram": 409}, 400),
            ):
                await igual(cliente, original, base, sesiones, rol, "POST", "clase",
                            {**BASE, **d}, estado)

            async def prueba(rol, d):
                res = []
                for url, nuevas in ((original, py_claves), (base, rs_claves)):
                    h = {"Cookie": "vdi_sesion=" + sesiones[rol], "Origin": url}
                    async with cliente.post(url + "/api/clase", headers=h, json=d) as r:
                        x = await r.json()
                        assert r.status == 200, (r.status, x)
                    for p in x["personas"]:
                        if p["clave"]:
                            assert p["usuario"] not in nuevas
                            nuevas[p["usuario"]] = p["clave"]
                    res.append(resumen(x))
                assert res[0] == res[1], res
                return res[0]

            x = await prueba("docente", BASE)
            assert [p["usuario"] for p in x["personas"]] == ["ana.gil", "jose.nunez", "alumno2"]
            assert all(p["clave"] for p in x["personas"]) and len(x["fallos"]) == 1
            x = await prueba("docente", {**BASE, "grupo": "1a", "nombres": BASE["nombres"] + ["Eva Paz"]})
            assert [p["clave"] for p in x["personas"]] == [False, False, False, True]
            x = await prueba("admin", {**BASE, "categoria": "otra", "nombres": ["Ana Gil"]})
            assert x["personas"][0]["usuario"] == "ana.gil2"
            x = await prueba("docente", {**BASE, "grupo": "Cupo", "nombres": ["Ada Luz", "Leo Sol"]})
            assert [p["usuario"] for p in x["personas"]] == ["ada.luz"]
            assert any("máximo de 0" in f for f in x["fallos"])
            assert any("máximo de 1" in f for f in x["fallos"])
            await igual(cliente, original, base, sesiones, "docente", "POST", "clase",
                        {**BASE, "grupo": "Cupo", "nombres": ["Ada Luz"]}, 409)

        for _ in range(250):
            if not a.uno("SELECT 1 FROM escritorios WHERE estado='creando'"):
                break
            await asyncio.sleep(.02)
        else:
            raise AssertionError("Los escritorios del simulador Python no terminaron de crearse.")
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            for sql in (
                "SELECT usuario,nombre,grupo,rol,categoria,cambiar FROM personas ORDER BY id",
                "SELECT persona,grupo FROM docencia ORDER BY persona,grupo",
                """SELECT p.usuario,e.nombre,e.plantilla,e.ram,e.cpu,e.red,e.estado,d.clase
                   FROM escritorios e JOIN personas p ON p.id=e.dueno
                   JOIN despliegues d ON d.id=e.despliegue ORDER BY p.usuario""",
                "SELECT nombre,categoria,clase FROM despliegues ORDER BY clase",
                """SELECT d.clase,f.con,f.valor FROM despliegue_para f
                   JOIN despliegues d ON d.id=f.despliegue ORDER BY d.clase,f.con,f.valor""",
            ):
                py, rs = ([tuple(f) for f in b.execute(sql)] for b in (a.db, db))
                assert py == rs, (sql, py, rs)
            for bd, claves in ((a.db, py_claves), (db, rs_claves)):
                for usuario, clave in claves.items():
                    guardada, = bd.execute("SELECT clave FROM personas WHERE usuario=?", [usuario]).fetchone()
                    assert coincide(clave, guardada)
            assert registro(db) == registro(a.db), (registro(db), registro(a.db))


async def fallo(cliente):
    async with portales(preparar, Falso()) as (_, _, datos, sesiones):
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            db.executescript("""CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Prepara la clase%'
                               BEGIN SELECT RAISE(ABORT,'fallo'); END;""")
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["docente"], "Origin": base}
            d = {**BASE, "grupo": "Imprevisto", "nombres": ["Ana Gil"]}
            async with cliente.post(base + "/api/clase", headers=h, json=d) as r:
                assert r.status == 500
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not db.execute("SELECT 1 FROM personas WHERE usuario='ana.gil'").fetchone()
            assert not db.execute("SELECT 1 FROM docencia WHERE grupo='Imprevisto'").fetchone()
            assert not db.execute("SELECT 1 FROM escritorios").fetchone()
            assert not db.execute("SELECT 1 FROM despliegues").fetchone()
            assert not db.execute("SELECT 1 FROM registro WHERE que LIKE 'Prepara la clase%'").fetchone()


async def concurrentes(cliente):
    def cupo(a):
        a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/Cupo',?)",
                json.dumps({"personas": 1}))

    async with portales(cupo, Falso()) as (_, _, datos, sesiones):
        async with rust(datos) as base:
            async def pedir(nombre):
                h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
                d = {**BASE, "grupo": "Cupo", "nombres": [nombre]}
                async with cliente.post(base + "/api/clase", headers=h, json=d) as r:
                    return r.status, await r.json()

            res = await asyncio.gather(pedir("Ana Gil"), pedir("Leo Sol"))
            assert sorted(s for s, _ in res) == [200, 409]
            assert all(
                bool(x["personas"][0]["clave"]) if s == 200 else "máximo de 1" in x["error"]
                for s, x in res
            )
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT count(*) FROM personas WHERE grupo='Cupo'").fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM escritorios").fetchone() == (1,)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await repetir(cliente)
        await fallo(cliente)
        await concurrentes(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
