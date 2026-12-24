"""Iniciar, parar, editar y eliminar varios escritorios marcados. Solo existe en Rust: no hay con qué compararlo."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from orden_grupo import motor, preparar
from solo_base import portales, rust


def gente(a):
    preparar(a)
    a.ajustar("papelera", {"horas": 24, "categorias": {"otra": 0}})


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(gente, motor()) as (_, _, datos, sesiones):
            # Con el portal en marcha la base es solo suya: el fallo de dentro se deja puesto antes.
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                db.execute("CREATE TRIGGER roto BEFORE UPDATE ON escritorios WHEN NEW.id='a' AND NEW.cpu=4 "
                           "BEGIN SELECT RAISE(ABORT,'fallo'); END")
                db.commit()
            async with rust(datos) as base:
                async def mandar(rol, ruta, cuerpo, cod=200):
                    h = {"Origin": base} | ({"Cookie": "vdi_sesion=" + sesiones[rol]} if rol else {})
                    async with cliente.post(base + "/api/" + ruta, headers=h, json=cuerpo) as r:
                        res = await r.json()
                        assert r.status == cod, (r.status, cuerpo, res)
                        return res

                async def pedir(orden, ids, rol="docente", cod=200, **mas):
                    return await mandar(rol, "grupo", {"accion": "marcados", "orden": orden, "ids": ids, **mas}, cod)

                async def uno(i, campo="estado"):
                    h = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
                    async with cliente.get(base + "/api/estado", headers=h) as r:
                        return next((e[campo] for e in (await r.json())["escritorios"] if e["id"] == i), None)

                async def varios(ids, campo):
                    return [await uno(i, campo) for i in ids]

                async def esperar(i, estado):
                    for _ in range(250):
                        if await uno(i) == estado:
                            return
                        await asyncio.sleep(.02)
                    raise AssertionError((i, estado, await uno(i)))

                oculto = "Uno de los marcados ya no existe o no lo alcanzas."

                await pedir("apagar", ["a"], None, 401)
                await pedir("apagar", ["a"], "alumno", 403)
                await pedir("restaurar", ["a"], cod=400)
                await pedir("apagar", [], cod=400)
                await pedir("apagar", [1], cod=400)
                await pedir("apagar", "a", cod=400)
                await pedir("editar", ["a"], cod=400)
                assert (await pedir("borrar", [str(n) for n in range(101)], cod=400))["error"].startswith("Marca 100")
                assert await varios("abcdj", "id") == list("abcdj")

                # El alcance se mira uno a uno y lo demás sigue.
                res = await pedir("editar", ["a", "j", "nada", "b", "a"], ram=3072, cpu=2, red="internet")
                assert res == {"hechos": 2, "fallos": [oculto, oculto]}, res
                assert await varios("abjc", "ram") == [3072, 3072, 1024, 1024]
                assert (await uno("a", "cpu"), await uno("a", "red"), await uno("j", "red")) == (2, "internet", "aislada")
                res = await pedir("editar", ["a", "b"], ram=999)
                assert res["hechos"] == 0 and all("Revisa la memoria" in f for f in res["fallos"]), res

                # Uno que falla por dentro no arrastra a los demás.
                res = await pedir("editar", ["a", "b"], cpu=4)
                assert res == {"hechos": 1, "fallos": ["«a» de ana: No se ha podido completar."]}, res
                assert await varios("ab", "cpu") == [2, 4]

                assert await pedir("encender", ["a"]) == {"hechos": 1, "fallos": []}
                await esperar("a", "listo")
                res = await pedir("editar", ["a", "b"], ram=2048)
                assert res == {"hechos": 1, "fallos": ["«a» de ana: Para el escritorio antes de cambiar su hardware."]}, res
                assert await varios("ab", "ram") == [3072, 2048]

                # La cuota y el mantenimiento, como al iniciarlo solo.
                await mandar("admin", "cuotas", {"ambito": "grupo", "clave": "general/A", "cuota": {}, "limite": {"marcha": 1}})
                res = await pedir("encender", ["a", "b"])
                assert res["hechos"] == 0 and len(res["fallos"]) == 1 and res["fallos"][0].startswith("«b» de alumno: "), res
                assert await uno("b") == "apagado"
                assert await pedir("apagar", ["a", "b", "j"]) == {"hechos": 1, "fallos": [oculto]}
                await esperar("a", "apagado")
                await mandar("admin", "acceso/ajustes/mantenimiento", {"global": True})
                res = await pedir("encender", ["a", "b"], "gestor")
                assert res["hechos"] == 0 and len(res["fallos"]) == 2 and all("mantenimiento" in f for f in res["fallos"]), res
                await mandar("admin", "acceso/ajustes/mantenimiento", {"global": False})

                # Eliminar: a la papelera donde se conserva y para siempre donde no.
                assert await pedir("borrar", ["j"]) == {"hechos": 0, "fallos": [oculto]}
                assert await uno("j") == "apagado"
                assert await pedir("borrar", ["a", "j"], "admin") == {"hechos": 2, "fallos": []}
                assert await varios("aj", "id") == [None, None]
                res = await pedir("borrar", ["a", "b"])
                assert res == {"hechos": 1, "fallos": [oculto]}, res

            with closing(sqlite3.connect(datos / "portal.db")) as db:
                assert db.execute("SELECT id,estado FROM escritorios WHERE id IN('a','j')").fetchall() == [("a", "papelera")]
                assert db.execute("SELECT objeto FROM papelera ORDER BY objeto").fetchall() == [("a",), ("b",)]
                que = [q for q, in db.execute("SELECT que FROM registro")]
            for linea in ("Edita «a» de ana", "Inicia «a» de ana", "Para «a» de ana", "Elimina «j» de ajena", "Elimina «b» de alumno"):
                assert linea in que, (linea, que)
            assert que.count("Elimina «a» de ana") == 1, que


if __name__ == "__main__":
    asyncio.run(principal())
