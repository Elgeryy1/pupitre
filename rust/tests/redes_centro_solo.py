"""Redes del centro: quién las crea, quién las ve y usa, puentes permitidos, borrado en uso, permiso retirado y un corte a mitad."""
import asyncio
from contextlib import closing
import os
import sqlite3

import aiohttp
from papelera import preparar
from solo_base import arrancar, portales, rust

os.environ["VDI_PRUEBA_PUENTES"] = "br0:servidor,brv:vlan,virbr0,vdi0,docker0"
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"  # para mirar la base con el portal en marcha


def inicio(a):
    preparar(a)  # «base» es de gestor (2); e y f del alumnado de general (4), g de «otra» (5)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO cuotas VALUES('persona','4',?)", '{"escritorios":10,"marcha":10}')


def filas(datos, sql, *x):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql, x).fetchall()


def cliente_de(cliente, base, sesiones):
    async def pedir(rol, ruta, d=None, cod=200, metodo=None):
        h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
        async with cliente.request(metodo or ("POST" if d is not None else "GET"), base + "/api/" + ruta, headers=h, json=d) as r:
            x = await r.json()
            assert r.status == cod, (rol, ruta, d, r.status, x)
            return x
    return pedir


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        async with rust(datos) as base:
            pedir = cliente_de(cliente, base, sesiones)
            # Puentes: solo administración, y solo los ajenos a Pupitre que estén en el servidor.
            for rol in ("alumno", "docente", "gestor"):
                await pedir(rol, "redes-puentes", cod=403)
                await pedir(rol, "redes-puentes", {"puente": "br0"}, cod=403)
            x = await pedir("admin", "redes-puentes")
            assert [(p["nombre"], p["vlan"], p["servidor"]) for p in x["hay"]] == [("br0", False, True), ("brv", True, False)], x
            for d in ({"puente": "virbr0"}, {"puente": "vdi0"}, {"puente": "eth0"}, {"puente": "br0", "vlan": 20}, {"puente": "brv", "vlan": 5000}):
                await pedir("admin", "redes-puentes", d, cod=400)
            puente = {"centro": True, "nombre": "Aula 2", "tipo": "puente", "puente": "brv", "vlan": "20"}
            await pedir("admin", "redes", puente, cod=400)
            await pedir("admin", "redes-puentes", {"puente": "brv", "vlan": "20"})

            # Crear: solo administración.
            for rol, cod in (("alumno", 403), ("docente", 403), ("gestor", 403)):
                await pedir(rol, "redes", {"centro": True, "nombre": "No", "tipo": "aislada"}, cod=cod)
            for d in ({"tipo": "otra"}, {"tipo": "aislada", "rango": "8.8.8.0/24"}, {"tipo": "puente", "puente": "br0"}):
                await pedir("admin", "redes", {"centro": True, "nombre": "No", **d}, cod=400)
            a = (await pedir("admin", "redes", {"centro": True, "nombre": "Servidores", "detalle": "De DAW", "tipo": "aislada"}))["id"]
            b = (await pedir("admin", "redes", puente))["id"]
            await pedir("admin", "redes-puentes", {"puente": "brv", "vlan": 20, "quitar": True}, cod=409)

            # Sin compartir, nadie más la ve: ni en la lista, ni en el estado, ni pidiéndola.
            for rol in ("gestor", "docente"):
                assert await pedir(rol, "redes") == []
            assert (await pedir("alumno", "estado"))["redes_usables"] == []
            await pedir("alumno", "recursos/escritorio/e/redes", {"redes": [a]}, cod=404)
            for rol in ("docente", "gestor"):
                await pedir(rol, f"redes/{a}", {"nombre": "Mía"}, cod=404)
                await pedir(rol, f"redes/{a}/compartir", {"con": []}, cod=404)
                await pedir(rol, f"redes/{a}", cod=404, metodo="DELETE")
            # Ni siquiera administración la pone en el escritorio de quien no la tiene compartida.
            x = await pedir("admin", "recursos/escritorio/e/redes", {"redes": [a]}, cod=400)
            assert "no está compartida" in x["error"], x

            con = {"con": [{"con": "persona", "valor": "4"}]}
            for red in (a, b):
                assert (await pedir("admin", f"redes/{red}/compartir", con))["pierden"] == 0
            x = await pedir("docente", "redes")
            assert [(r["nombre"], r["clase"], r["mia"]) for r in x] == [], x  # es del alumno, no del docente
            await pedir("admin", f"redes/{a}/compartir", {"con": [*con["con"], {"con": "grupo", "valor": "general/A"}]})
            x = await pedir("docente", "redes")
            assert [(r["nombre"], r["clase"], r["mia"], r["detalle"]) for r in x] == [("Servidores", "centro", False, "De DAW")], x
            assert "compartida" not in x[0], x
            await pedir("docente", f"redes/{a}", {"nombre": "Mía"}, cod=403)
            await pedir("docente", f"redes/{a}", cod=403, metodo="DELETE")
            x = await pedir("alumno", "estado")
            assert [(r["nombre"], r["centro"]) for r in x["redes_usables"]] == [("Aula 2", True), ("Servidores", True)], x
            await pedir("admin", "recursos/escritorio/g/redes", {"redes": [a]}, cod=400)

            await pedir("alumno", "recursos/escritorio/e/redes", {"redes": [a, b]})
            x = await pedir("alumno", "recursos/escritorio/e")
            assert [(t["nombre"], t["clase"], bool(t["ip"])) for t in x["tarjetas"]] == [("Servidores", "centro", True), ("Aula 2", "centro", False)], x
            assert x["choque"] is None, x

            # En uso no se elimina, y se dice quién la usa.
            x = await pedir("admin", f"redes/{a}", cod=409, metodo="DELETE")
            assert "«e» de Alumno" in x["error"], x

            # Plantillas: quien la gobierna le pone una red que pueda ver.
            await pedir("gestor", "plantillas/base/editar", {"red": b}, cod=404)
            await pedir("admin", "plantillas/base/editar", {"red": 999}, cod=404)
            await pedir("admin", "plantillas/base/editar", {"red": b})
            assert (await pedir("admin", "estado"))["redes_plantillas"] == {"base": b}
            x = await pedir("admin", f"redes/{b}", cod=409, metodo="DELETE")
            assert "la plantilla «Base»" in x["error"], x
            await pedir("admin", "plantillas/base/compartir", {"lista": [{"con": "persona", "valor": "4"}]})
            nuevo = {"nombre": "Con la suya", "plantilla": "base", "ram": 1024, "cpu": 1, "red": "aislada"}
            i = (await pedir("alumno", "escritorios", {**nuevo, "red_practicas": ""}, cod=201))["id"]
            assert filas(datos, "SELECT red FROM tarjetas WHERE escritorio=?", i) == [(b,)]
            j = (await pedir("alumno", "escritorios", {**nuevo, "nombre": "Sin ella", "red_practicas": "ninguna"}, cod=201))["id"]
            assert filas(datos, "SELECT red FROM tarjetas WHERE escritorio=?", j) == []
            k = (await pedir("alumno", "escritorios", {**nuevo, "nombre": "Elegida", "red_practicas": str(a)}, cod=201))["id"]
            assert filas(datos, "SELECT red FROM tarjetas WHERE escritorio=?", k) == [(a,)]
            await pedir("admin", "plantillas/base/editar", {"red": ""})
            assert "redes_plantillas" not in await pedir("admin", "estado")

            # En marcha, lo que va a un puente no se quita.
            await pedir("alumno", "escritorios/e/encender", {})
            assert filas(datos, "SELECT red FROM enchufes WHERE escritorio='e' ORDER BY red") == [(a,), (b,)]
            x = await pedir("alumno", "recursos/escritorio/e/redes", {"redes": [a]}, cod=409)
            assert "Para «e»" in x["error"], x

            # Quitar el permiso vale desde el siguiente arranque, y se avisa.
            x = await pedir("admin", f"redes/{a}/compartir", {"con": []})
            assert x["pierden"] == 2, x  # e y «Elegida»
            x = [r["texto"] for r in (await pedir("alumno", "estado"))["recados"]]
            assert len(x) == 1 and "«Elegida» y «e» no se conectarán a la red «Servidores»" in x[0], x
            assert filas(datos, "SELECT count(*) FROM tarjetas WHERE red=?", a) == [(2,)]
            x = await pedir("alumno", "recursos/escritorio/e")
            assert [t.get("sin_permiso", False) for t in x["tarjetas"]] == [True, False], x
            await pedir("alumno", "escritorios/e/forzar", {})
            await pedir("alumno", "escritorios/e/encender", {})
            assert filas(datos, "SELECT red FROM tarjetas WHERE escritorio='e'") == [(b,)]
            assert filas(datos, "SELECT red FROM enchufes WHERE escritorio='e'") == [(b,)]
            assert any("ya no está en la red «Servidores»" in r["texto"] for r in (await pedir("alumno", "estado"))["recados"])
            await pedir("alumno", "escritorios/e/forzar", {})

            # Sin nadie que la use, se elimina, y entonces su puente se puede dejar de permitir.
            for e in ("e", i, k):
                await pedir("admin", f"recursos/escritorio/{e}/redes", {"redes": []})
            for red in (a, b):
                await pedir("admin", f"redes/{red}", metodo="DELETE")
            await pedir("admin", "redes-puentes", {"puente": "brv", "vlan": 20, "quitar": True})
            assert filas(datos, "SELECT (SELECT count(*) FROM redes_centro),(SELECT count(*) FROM plantilla_redes),(SELECT count(*) FROM puentes_permitidos)") == [(0, 0, 0)]
            c = (await pedir("admin", "redes", {"centro": True, "nombre": "Queda", "tipo": "aislada", "rango": "192.168.50.0/24"}))["id"]

        # El portal muere mientras se crean redes: ninguna queda a medias.
        proceso = await arrancar(datos)
        base = (await proceso.stdout.readline()).decode().strip().removeprefix("Pupitre en ")
        pedir = cliente_de(cliente, base, sesiones)

        async def crear(n):
            try:
                await pedir("admin", "redes", {"centro": True, "nombre": f"Corte {n}", "tipo": "aislada"})
            except (aiohttp.ClientError, ConnectionError, asyncio.TimeoutError):
                pass

        tareas = [asyncio.create_task(crear(n)) for n in range(60)]
        await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
        await asyncio.sleep(0.02)  # con unas hechas y otras a medias
        proceso.kill()
        await proceso.wait()
        await asyncio.gather(*tareas)
        sueltas = ("SELECT id FROM redes WHERE dueno=0 AND (rango='' OR id NOT IN(SELECT red FROM redes_centro))",
                   "SELECT red FROM redes_centro WHERE red NOT IN(SELECT id FROM redes)")
        async with rust(datos) as base:
            pedir = cliente_de(cliente, base, sesiones)
            await asyncio.sleep(1.5)  # el turno de fondo no se las lleva por no tener dueño
            x = await pedir("admin", "redes")
        for q in sueltas:
            assert filas(datos, q) == [], q
        hay = filas(datos, "SELECT red FROM redes_centro")
        assert c in [r["id"] for r in x] and len(x) == len(hay) and 1 < len(hay) <= 61, (len(x), len(hay))
        print(f"Corte: {len(hay) - 1} de 60 redes creadas, ninguna a medias.")

if __name__ == "__main__":
    asyncio.run(main())
