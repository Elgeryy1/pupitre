"""Reglas de apagado por tipo de cuenta, grupo y persona: permisos, lo que se aplica y que sobreviven a un corte."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import arrancar, portales

# 1 admin, 2 gestor, 3 docente, 4 alumno (grupo A), 5 ajena (categoría «otra»), 6 libre. «e» y «f» son de 4; «g», de 5.


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET estado='listo',encendido=? WHERE id='e'", time.time() - 7200)


def filas(datos, sql):
    """Con el portal parado: en marcha tiene la base para él solo."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


async def portal(datos):
    p = await arrancar(datos)
    linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
    assert linea.startswith("Pupitre en "), linea
    return p, linea.removeprefix("Pupitre en ")


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        proceso, base = await portal(datos)

        async def pedir(rol, ruta, d=None, cod=200):
            h = {"Origin": base}
            if rol:
                h["Cookie"] = "vdi_sesion=" + sesiones[rol]
            async with cliente.request("POST" if d is not None else "GET", base + "/api/" + ruta, headers=h, json=d) as r:
                x = await r.json()
                assert r.status == cod, (rol, ruta, d, r.status, x)
                return x

        def regla(ambito, clave, inactivo=None, tras=None, categoria="general"):
            return dict(categoria=categoria, ambito=ambito, clave=clave, inactivo=inactivo, tras=tras)

        try:
            await pedir(None, "apagado/reglas", cod=401)
            for rol in ("alumno", "docente"):
                await pedir(rol, "apagado/reglas", cod=403)
                await pedir(rol, "apagado/regla", regla("rol", "alumno", 30), cod=403)
            # La gestión no toca otra categoría ni las cuentas de administración.
            await pedir("gestor", "apagado/regla", regla("rol", "alumno", 30, categoria="otra"), cod=404)
            await pedir("gestor", "apagado/regla", regla("persona", "5", 30, categoria="otra"), cod=404)
            await pedir("gestor", "apagado/regla", regla("persona", "5", 30), cod=404)
            await pedir("gestor", "apagado/regla", regla("rol", "admin", 30), cod=404)
            await pedir("gestor", "apagado/regla", regla("persona", "1", 30), cod=404)
            await pedir("admin", "apagado/regla", regla("grupo", "No está", 30), cod=404)
            for mala in ("04", "4 OR 1", "99", ""):
                await pedir("admin", "apagado/regla", regla("persona", mala, 30), cod=404)
            await pedir("admin", "apagado/regla", regla("todos", "x", 30), cod=400)
            for n in (1, 9, 10081, -1, "30", 30.5, True):
                await pedir("admin", "apagado/regla", regla("rol", "alumno", n), cod=400)
            assert (await pedir("admin", "apagado/reglas"))["reglas"] == []
            x = await pedir("alumno", "equipos/e/apagado")
            assert x == dict(tras=dict(minutos=0, de=""), inactivo=dict(minutos=0, de=""), prorroga=None, exento=None), x

            await pedir("gestor", "apagado/regla", regla("rol", "alumno", 240, 480))
            await pedir("gestor", "apagado/regla", regla("grupo", "A", inactivo=60))
            await pedir("admin", "apagado/regla", regla("rol", "alumno", 30, categoria="otra"))
            x = await pedir("alumno", "equipos/e/apagado")
            assert x["inactivo"] == dict(minutos=60, de="regla del grupo A") and x["tras"] == dict(minutos=480, de="regla de alumnado"), x
            await pedir("gestor", "apagado/regla", regla("persona", "4", inactivo=720))
            x = await pedir("alumno", "equipos/e/apagado")
            assert x["inactivo"] == dict(minutos=720, de="regla de su cuenta"), x
            # El límite de la categoría no se supera.
            await pedir("gestor", "apagado", dict(categoria="general", tras=0, inactivo=30))
            x = await pedir("alumno", "equipos/e/apagado")
            assert x["inactivo"] == dict(minutos=30, de="límite de la categoría"), x
            await pedir("gestor", "apagado", dict(categoria="general", tras=0, inactivo=0))
            # Solo lo que se puede ver.
            for i in ("g", "no-existe"):
                await pedir("alumno", f"equipos/{i}/apagado", cod=404)
            await pedir("gestor", "equipos/g/apagado", cod=404)
            suyas = (await pedir("gestor", "apagado/reglas"))["reglas"]
            assert {r["categoria"] for r in suyas} == {"general"} and len(suyas) == 3, suyas
            assert [r["persona"] for r in suyas if r["ambito"] == "persona"] == ["Alumno"], suyas
            assert len((await pedir("admin", "apagado/reglas"))["reglas"]) == 4

            # Cambiar el nombre del grupo no pierde su regla.
            await pedir("gestor", "grupos/editar", dict(categoria="general", nombre="A", nuevo="Primero"))
            x = await pedir("gestor", "apagado/reglas")
            assert [r["clave"] for r in x["reglas"] if r["ambito"] == "grupo"] == ["Primero"], x
            # Sin ningún plazo, la regla se quita.
            await pedir("gestor", "apagado/regla", regla("persona", "4"))
            x = await pedir("alumno", "equipos/e/apagado")
            assert x["inactivo"]["de"] == "regla del grupo Primero", x
            await pedir("gestor", "apagado/regla", regla("persona", "4", tras=60))

            # Lo que ya estaba en marcha no se para al cambiar la regla: ni aviso hasta pasado el margen.
            await asyncio.sleep(2.5)
            assert (await pedir("alumno", "equipos/e/aviso"))["apaga"] is None

            # Cortado de golpe: las reglas siguen y lo encendido tampoco cae al volver.
            proceso.kill()
            await proceso.wait()
            assert len(filas(datos, "SELECT * FROM apagado_reglas")) == 4
            with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                db.execute("UPDATE apagado_cambio SET cuando=0")
            proceso, base = await portal(datos)
            await asyncio.sleep(2.5)
            aviso = await pedir("alumno", "equipos/e/aviso")
            assert aviso["por"] == "tiempo" and 240 < aviso["apaga"] - time.time() <= 300, aviso
            x = await pedir("alumno", "equipos/e/apagado")
            assert x["tras"] == dict(minutos=60, de="regla de su cuenta"), x

            # Al eliminar una cuenta se va su regla.
            await pedir("admin", "apagado/regla", regla("persona", "6", 30))
            async with cliente.delete(base + "/api/personas/6", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                assert r.status == 200, await r.text()
            x = await pedir("admin", "apagado/reglas")
            assert not [r for r in x["reglas"] if r["clave"] == "6"], x
        finally:
            if proceso.returncode is None:
                proceso.terminate()
            await proceso.wait()
        assert filas(datos, "SELECT estado FROM escritorios WHERE id='e'") == [("listo",)]
        assert any("regla de apagado de grupo A" in q for q, in filas(datos, "SELECT que FROM registro"))


asyncio.run(main())
