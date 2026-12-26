"""Lo que nadie usa: apagado de fábrica, permisos, avisos, «Lo sigo necesitando», papelera y corte a mitad."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import arrancar, os, portales

# 1 admin, 2 gestor, 3 docente, 4 alumno, 5 ajena, 6 libre. «e» y «f» son de 4; «g», de 5.
os.environ["VDI_PRUEBA_PRISA"] = "1"
DIA = 86400


def filas(datos, sql, *p):
    """Con el portal parado: en marcha tiene la base para él solo."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        return db.execute(sql, p).fetchall()


async def portal(datos):
    p = await arrancar(datos)
    linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
    assert linea.startswith("Pupitre en "), linea
    return p, linea.removeprefix("Pupitre en ")


async def main():
    async with aiohttp.ClientSession() as cliente, portales(preparar) as (_, _, datos, sesiones):
        proceso, base = await portal(datos)

        async def pedir(rol, ruta, d=None, cod=200):
            h = {"Origin": base}
            if rol:
                h["Cookie"] = "vdi_sesion=" + sesiones[rol]
            async with cliente.request("POST" if d is not None else "GET", base + "/api/" + ruta, headers=h, json=d) as r:
                x = await r.json()
                assert r.status == cod, (rol, ruta, d, r.status, x)
                return x

        async def parar():
            proceso.kill()
            await proceso.wait()

        async def suyo(i="e"):
            return next(e for e in (await pedir("alumno", "estado"))["escritorios"] if e["id"] == i)

        ajustes = dict(activo=True, dias=30, aviso=7, tope=1)
        try:
            await pedir(None, "desuso", cod=401)
            for rol in ("alumno", "docente", "gestor"):
                await pedir(rol, "desuso", cod=403)
                await pedir(rol, "desuso", ajustes, cod=403)
                await pedir(rol, "desuso/proteger", dict(id="e", si=True), cod=403)
            x = await pedir("admin", "desuso")
            assert x["ajustes"] == dict(activo=False, dias=180, aviso=14, tope=5) and not x["atrasado"], x
            # Creados antes de apuntar el uso y sin ningún uso: no se sabe nada.
            assert x["lista"] == [] and x["sin_datos"] == 3, x
            for mal in (dict(dias=29), dict(dias=1096), dict(aviso=6), dict(tope=0), dict(tope=51), dict(activo=1), dict(dias="30")):
                await pedir("admin", "desuso", {**ajustes, **mal}, cod=400)
            await pedir("admin", "desuso/proteger", dict(id="no", si=True), cod=404)

            # Con un uso de hace 40 días ya se sabe, y sale en la lista.
            await parar()
            filas(datos, "UPDATE escritorios SET visto=?", time.time() - 40 * DIA)
            proceso, base = await portal(datos)
            x = await pedir("admin", "desuso")
            assert [e["id"] for e in x["lista"]] == ["g", "e", "f"] or sorted(e["id"] for e in x["lista"]) == ["e", "f", "g"], x
            await pedir("admin", "desuso/proteger", dict(id="f", si=True))
            await asyncio.sleep(2)
            assert "desuso" not in await suyo(), "apagado de fábrica: no avisa"

            await pedir("admin", "desuso", ajustes)
            await asyncio.sleep(2.5)
            x = await pedir("admin", "desuso")
            avisados = [e for e in x["lista"] if e["fecha"]]
            assert len(avisados) == 1, ("tope de uno por pasada", x)
            assert next(e for e in x["lista"] if e["id"] == "f")["protegido"] and avisados[0]["id"] != "f", x
            uno = avisados[0]["id"]
            assert abs(avisados[0]["fecha"] - time.time() - 7 * DIA) < 60, avisados

            # «Lo sigo necesitando»: otra persona no puede; su dueño sí.
            otro = "g" if uno == "e" else "e"
            await pedir("alumno", "equipos/g/necesito", {}, cod=404)
            await pedir("docente", f"equipos/{otro}/necesito", {}, cod=404)
            await pedir("gestor", f"equipos/{uno}/necesito", {}, cod=404)
            await pedir(None, f"equipos/{uno}/necesito", {}, cod=401)

            # Se deja avisado «e», que es del alumno.
            await parar()
            filas(datos, "DELETE FROM desuso_avisos")
            ahora = time.time()
            filas(datos, "INSERT INTO desuso_avisos VALUES('e',?,?,0)", ahora - DIA, ahora + 3 * DIA)
            filas(datos, "UPDATE desuso SET pasada=?,reloj=?", ahora, ahora)
            proceso, base = await portal(datos)
            assert abs((await suyo())["desuso"] - ahora - 3 * DIA) < 1
            assert "desuso" not in await suyo("f")
            await pedir("alumno", "equipos/e/necesito", {})
            assert "desuso" not in await suyo()
            assert "e" not in [e["id"] for e in (await pedir("admin", "desuso"))["lista"] if e["ultimo"] < time.time() - DIA]

            # Pasada la fecha, a la papelera. El corte es de golpe, antes de la pasada.
            await parar()
            ahora = time.time()
            filas(datos, "DELETE FROM desuso_usos WHERE escritorio='e'")
            filas(datos, "INSERT INTO desuso_avisos VALUES('e',?,?,0)", ahora - 8 * DIA, ahora - DIA)
            filas(datos, "UPDATE desuso SET pasada=0,reloj=?", ahora)
            proceso, base = await portal(datos)
            await asyncio.sleep(2.5)
            assert "e" not in [e["id"] for e in (await pedir("alumno", "estado"))["escritorios"]]
            p = await pedir("alumno", "papelera")
            assert [(x["objeto"] if "objeto" in x else x["nombre"], x["quien_nombre"]) for x in p] == [("e", "no usarse")], p
            assert p[0]["caduca"] >= 4e9 and not p[0]["borrando"], p
            # Se recupera, y recuperarlo cuenta como uso.
            await pedir("alumno", f"papelera/{p[0]['id']}/restaurar", {})
            await parar()
            filas(datos, "UPDATE desuso SET pasada=0")
            proceso, base = await portal(datos)
            await asyncio.sleep(2.5)
            assert "desuso" not in await suyo()

            await pedir("admin", "desuso", {**ajustes, "activo": False})
            assert not [e for e in (await pedir("admin", "desuso"))["lista"] if e["fecha"]]
        finally:
            if proceso.returncode is None:
                proceso.terminate()
            await proceso.wait()
        assert any("nadie lo usaba" in q for q, in filas(datos, "SELECT que FROM registro"))


asyncio.run(main())
