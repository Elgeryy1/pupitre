"""Carrera en directo, que Python no tiene: quién la ve, que no lleve nada de nadie, los grupos pequeños y los criterios ocultos."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from practicas_solo import ROLES, base as base_de_clase, hechos
from aula_solo import sesiones_de
from solo_base import portales, rust

NOMBRES = ("Zoe", "Yago", "Xenia", "Walter", "Vera", "Uxue", "Tadeo", "Sira", "Roque", "Quima")
CLAVES = {"titulo", "minimo", "personas", "desde", "hasta", "criterios"}
CRITERIO = {"texto", "hechos", "menos_de", "al_menos"}


async def principal(cliente):
    extra = {}

    def antes(a):
        base_de_clase(a)
        a.crear_persona("vecino", "Vecino", "", "docente", categoria="otra", cifrada="externa$$")
        hechos(a)
        sesiones_de(a, extra)
        extra["vecino"] = a.abrir_sesion(11)

    async with portales(antes) as (a, _, datos, sesiones):
        sesiones.update(extra)
        proceso, base = None, None

        async def arranca():
            nonlocal proceso, base
            proceso = rust(datos)
            base = await proceso.__aenter__()

        async def cambia(*ordenes):
            """El portal se queda con la base: para tocarla por debajo se para y se vuelve a arrancar."""
            await proceso.__aexit__(None, None, None)
            with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                res = [db.execute(sql, args).fetchall() for sql, *args in ordenes]
            await arranca()
            return res[-1]

        await arranca()
        try:
            async def pide(rol, ruta, llave=None):
                h = {"Authorization": "Bearer " + llave} if llave else {"Cookie": "vdi_sesion=" + sesiones[rol]} if rol else {}
                async with cliente.get(base + "/api/" + ruta, headers=h) as r:
                    return r.status, await r.json()

            async def carrera(reparto="rdoc"):
                estado, x = await pide("docente", f"repartos/{reparto}/carrera")
                assert estado == 200 and set(x) == CLAVES, (estado, x)
                assert all(set(c) <= CRITERIO for c in x["criterios"]), x
                return x

            # La ve exactamente quien ya ve el reparto, con cualquier tipo de cuenta
            vistos = {}
            for rol in (*ROLES, None):
                for r in ("rdoc", "rcodo", "radm", "rvec", "rnada", "rciego", "nada"):
                    antes_ = (await pide(rol, "repartos/" + r))[0]
                    estado = (await pide(rol, f"repartos/{r}/carrera"))[0]
                    assert estado == antes_, (rol, r, antes_, estado)
                    vistos[rol, r] = estado
            assert vistos["docente", "rdoc"] == vistos["codo", "rdoc"] == vistos["admin", "rdoc"] == 200
            assert vistos["alumno", "rdoc"] == 403 and vistos[None, "rdoc"] == 401 and vistos["vecino", "rdoc"] == 404
            assert (await pide(None, "repartos/rdoc/carrera", "pup_prueba_docente_todo"))[0] == 200
            assert (await pide(None, "repartos/rdoc/carrera", "pup_prueba_docente_lectura"))[0] == 403

            # Grupo pequeño: ni cifras, ni cuántos son, ni de cuándo
            await cambia(("DELETE FROM practica_alumnos WHERE reparto='rnada'",))
            x = await carrera("rnada")
            total = len((await pide("docente", "repartos/rnada"))[1]["personas"])
            assert total < 6 and x["personas"] is x["desde"] is x["hasta"] is None, (total, x)
            assert x["criterios"] == [{"texto": "Criterio 1"}, {"texto": "Criterio 2"}, {}], x

            # Una clase de doce
            await cambia(("DELETE FROM practica_alumnos WHERE reparto='rdoc'",))
            quedan = 12 - len((await pide("docente", "repartos/rdoc"))[1]["personas"])
            assert 0 < quedan <= len(NOMBRES), quedan
            altas = []
            for n in NOMBRES[:quedan]:
                i = 100 + NOMBRES.index(n)
                altas.append(("INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado) VALUES(?,?,?,'A','alumno','externa$$',1)", i, n.lower() + "-u", n))
                altas.append(("INSERT INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) VALUES('rdoc',?,?,?,'A')", i, n, n.lower() + "-u"))
            await cambia(*altas)
            gente = (await pide("docente", "repartos/rdoc"))[1]["personas"]
            assert len(gente) == 12, gente
            await cambia(*(("INSERT OR IGNORE INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) VALUES('rdoc',?,?,?,?)", q["persona"], q["nombre"], q["usuario"], q["grupo"]) for q in gente))
            ids = [q["persona"] for q in gente]

            x = await carrera()
            assert x["personas"] == 12 and x["desde"] is x["hasta"] is None and [set(c) - {"texto"} for c in x["criterios"]] == [set()] * 3, x

            async def corregidos(*cuantos):
                """Que cada criterio lo lleven las primeras «n» personas."""
                ordenes = []
                for k, i in enumerate(ids):
                    res = [{"id": f"crit{c + 1:04}", "pasa": k < n, "salida": "SALIDA"} for c, n in enumerate(cuantos)]
                    ordenes.append(("UPDATE practica_alumnos SET cuando=?, resultados=?, propia=NULL WHERE reparto='rdoc' AND persona=?", 6000.5 + k * 60, json.dumps(res), i))
                await cambia(*ordenes)

            async def cifras():
                return [{k: v for k, v in c.items() if k != "texto"} for c in (await carrera())["criterios"]]

            # Ni «falta 1» ni «solo 1»: a menos de tres de ninguno o de todos no se dice cuántos
            for n, dice in ((0, {"menos_de": 3}), (1, {"menos_de": 3}), (2, {"menos_de": 3}), (3, {"hechos": 3}), (9, {"hechos": 9}), (10, {"al_menos": 10}), (11, {"al_menos": 10}), (12, {"al_menos": 10})):
                await corregidos(n, n, n)
                assert await cifras() == [dice] * 3, (n, await cifras())
            await corregidos(5, 12, 1)
            x = await carrera()
            assert (x["desde"], x["hasta"]) == (6000, 6660), x          # al minuto

            # Ni una persona: ni nombres, ni usuarios, ni sus números, ni nada de lo que contestó su escritorio
            entero = json.dumps(x, ensure_ascii=False)
            for q in gente:
                assert q["nombre"] not in entero and q["usuario"] not in entero, (q, entero)
            for prohibido in ('"persona"', '"usuario"', '"nombre"', '"grupo"', '"id"', "crit0", "SALIDA", "SECRETO", "comprobacion", "pista", "addgroup"):
                assert prohibido not in entero, (prohibido, entero)

            # El oculto no enseña su texto; si el alumnado no ve los criterios, no lo enseña ninguno
            assert [c.get("texto") for c in x["criterios"]] == ["Criterio 1", "Criterio 2", None], x
            assert all("texto" not in c for c in (await carrera("rciego"))["criterios"])

            # Lo último que se sabe: lo que comprueba cada cual, si es posterior, y sin que un «no se sabe» borre nada
            await corregidos(3, 3, 3)
            def propia(i, cuando, pasa):
                return ("UPDATE practica_alumnos SET propia=? WHERE reparto='rdoc' AND persona=?", json.dumps({"cuando": cuando, "pasa": pasa}), i)
            await cambia(*(propia(i, 99999.0, {"crit0001": True}) for i in ids[3:6]),
                         # La de antes de la corrección no cuenta, y la de quien no se sabe no borra nada
                         *(propia(i, 1.0, {"crit0002": False}) for i in ids[1:3]),
                         propia(ids[1], 99999.0, {"crit0001": None}),
                         propia(ids[0], 99999.0, {"crit0002": False, "crit0001": None}))
            assert await cifras() == [{"hechos": 6}, {"menos_de": 3}, {"hechos": 3}], await cifras()

            # Abrirla no cambia nada
            foto = await cambia(("SELECT * FROM practica_alumnos ORDER BY reparto,persona",))
            await carrera()
            assert await cambia(("SELECT * FROM practica_alumnos ORDER BY reparto,persona",)) == foto
        finally:
            await proceso.__aexit__(None, None, None)


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)
    print("Carrera en directo: todo bien.")


if __name__ == "__main__":
    asyncio.run(main())
