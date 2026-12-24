"""Suspender y recuperar en el portal de Rust, con el motor simulado: lo permitido, lo que se niega y lo que aguanta un reinicio."""
import asyncio
from contextlib import closing
import os
import sqlite3

import aiohttp
from solo_base import Falso, portales, rust

os.environ["VDI_PRUEBA_PRISA"] = "1"
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
os.environ.setdefault("VDI_PRUEBA_MEMORIA", "65536")


def preparar(a):
    ana, _ = a.crear_persona("ana", "Ana", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,1)")
    for i, dueno, temporal, tpm in (("a", 4, 0, 0), ("t", 4, 1, 0), ("p", 4, 0, 1), ("g", 4, 0, 0), ("q", ana, 0, 0)):
        a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,temporal,tpm)
                   VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','apagado',0,?,?)""", i, i, dueno, dueno, i, "vdi-" + i, temporal, tpm)
    a.hacer("INSERT INTO recursos(id,nombre,unidades,obligatoria,creado) VALUES('r','Tarjeta gráfica',1,0,0)")
    a.hacer("INSERT INTO usa(recurso,escritorio,hasta) VALUES('r','g',0)")
    a.ajustar("papelera", {"horas": 0})
    a.hacer("INSERT INTO cuotas VALUES('persona','4',?)", '{"escritorios":20,"marcha":20,"ram":99999,"cpu":99}')


def motor():
    m = Falso()
    for i in ("base", "a", "t", "p", "g", "q"):
        m.nuevo("vdi-" + i)
    return m


async def probar():
    async with portales(preparar, motor()) as (_, _, datos, sesiones), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        def sql(orden, *args):
            with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                return db.execute(orden, args).fetchall()

        def arriba(base):
            async def pedir(metodo, ruta, cod=200, rol="alumno", **d):
                h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
                async with cliente.request(metodo, base + "/api/" + ruta, headers=h, json=d if metodo == "POST" else None) as r:
                    res = await r.json()
                    assert r.status == cod, (metodo, ruta, rol, r.status, res)
                    return res

            async def orden(i, que, cod=200, rol="alumno", **d):
                return await pedir("POST", f"escritorios/{i}/{que}", cod, rol, **d)

            async def ficha(i, rol="alumno"):
                return next(e for e in (await pedir("GET", "estado", rol=rol))["escritorios"] if e["id"] == i)

            async def esperar(que):
                for _ in range(200):
                    if que():
                        return
                    await asyncio.sleep(.05)
                raise AssertionError("No llega.")

            return pedir, orden, ficha, esperar

        # Rutas simples: el escritorio 'a' del alumno, parado.
        portal = rust(datos)
        pedir, orden, ficha, esperar = arriba(await portal.__aenter__())
        assert (await orden("a", "suspender", 409))["error"].startswith("Solo se puede suspender")
        assert (await orden("a", "descartar", 409))["error"] == "No está suspendido."
        for i in "atpgq":
            await orden(i, "encender", rol="alumno") if i != "q" else await orden(i, "encender", rol="admin")
        for i, por in (("t", "usar y tirar"), ("p", "TPM"), ("g", "Tarjeta gráfica")):
            assert por in (await pedir("GET", f"escritorios/{i}/suspender"))["motivo"]
            assert por in (await orden(i, "suspender", 409))["error"]
            assert (await ficha(i))["estado"] == "listo"
        # Lo de otra persona no existe.
        await pedir("GET", "escritorios/q/suspender", 404)
        await orden("q", "suspender", 404)
        await orden("q", "descartar", 404)
        antes = (await pedir("GET", "cuota"))["uso"]["disco"]
        assert await pedir("GET", "escritorios/a/suspender") == {"motivo": None, "gb": 2}
        await orden("a", "suspender")
        e = await ficha("a")
        assert e["estado"] == "suspendido" and e["suspendido"]["bytes"] > 1 << 30, e
        assert (await pedir("GET", "cuota"))["uso"]["disco"] == antes + 2
        assert not sql("SELECT 1 FROM usos WHERE escritorio='a' AND abierto=1")
        archivo = sql("SELECT archivo FROM suspendidos")[0][0]
        assert archivo.startswith("vdi-") and archivo.endswith(".save"), archivo

        # Con la memoria guardada no se toca el disco ni el equipo.
        for que in ("reiniciar", "reset", "forzar", "restaurar", "suspender"):
            assert "suspendido" in (await orden("a", que, 409))["error"].lower(), que
        await pedir("POST", "discos/a/ampliar", 409, "admin", gib=60)
        await pedir("POST", "discos/a/puntos", 409, "admin", nombre="x")
        await pedir("POST", "equipos/a", 409, "admin", ram=2048)
        await pedir("POST", "plantillas", 409, "admin", escritorio="a", nombre="Copia")
        await orden("a", "apagar")
        assert (await ficha("a"))["estado"] == "suspendido" and sql("SELECT 1 FROM suspendidos")

        # Aguanta que el portal se cierre, y al iniciar se recupera y se borra lo guardado.
        await portal.__aexit__(None, None, None)
        portal = rust(datos)
        pedir, orden, ficha, esperar = arriba(await portal.__aenter__())
        assert (await ficha("a"))["estado"] == "suspendido"
        await orden("a", "encender")
        assert (await ficha("a"))["estado"] == "listo" and "suspendido" not in await ficha("a")
        assert not sql("SELECT 1 FROM suspendidos")
        await esperar(lambda: not sql("SELECT 1 FROM sobrantes"))

        await orden("a", "suspender")
        await orden("a", "descartar")
        assert (await ficha("a"))["estado"] == "apagado" and not sql("SELECT 1 FROM suspendidos")

        # Sin sitio en su cuota no se suspende.
        await orden("a", "encender")
        await pedir("POST", "cuotas", rol="admin", ambito="persona", clave="4", cuota={"disco": 1, "escritorios": 20, "marcha": 20, "ram": 99999, "cpu": 99})
        assert "disco" in (await orden("a", "suspender", 409))["error"]
        assert (await ficha("a"))["estado"] == "listo" and not sql("SELECT 1 FROM suspendidos")
        await pedir("POST", "cuotas", rol="admin", ambito="persona", clave="4", cuota={"escritorios": 20, "marcha": 20, "ram": 99999, "cpu": 99})

        # Lo que se elige al estar sin usar.
        await pedir("POST", "equipos/a", rol="admin", suspender_inactivo=True)
        assert (await ficha("a"))["suspende_inactivo"] is True
        await pedir("POST", "equipos/a", rol="admin", suspender_inactivo=False)
        assert "suspende_inactivo" not in await ficha("a")

        # Si algo lo saca de «suspendido» por otro camino, se descarta y se dice.
        await orden("a", "suspender")
        await portal.__aexit__(None, None, None)
        sql("UPDATE escritorios SET estado='apagado' WHERE id='a'")
        portal = rust(datos)
        pedir, orden, ficha, esperar = arriba(await portal.__aenter__())
        await esperar(lambda: not sql("SELECT 1 FROM suspendidos"))
        assert "descartado" in (await ficha("a"))["aviso"]

        # Eliminarlo se lleva lo guardado.
        await orden("a", "encender")
        await orden("a", "suspender")
        await pedir("DELETE", "escritorios/a", rol="admin")
        await esperar(lambda: not sql("SELECT 1 FROM suspendidos") and not sql("SELECT 1 FROM sobrantes"))
        await portal.__aexit__(None, None, None)


asyncio.run(probar())
