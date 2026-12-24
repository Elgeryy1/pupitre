"""La factura de mentira, solo de Rust: cuentas, casos difíciles, permisos por rol y precios."""
import asyncio
from contextlib import closing
import datetime
import json
import os
import sqlite3
import time

import aiohttp
from solo_base import portales, rust
from vdi.historial import medianoche

os.environ["TZ"] = "Europe/Madrid"
time.tzset()

HOY = datetime.date.today()
# El antepenúltimo mes, entero: lo que sigue encendido no le llega ni a principios de mes.
FIN = (HOY.replace(day=1) - datetime.timedelta(1)).replace(day=1) - datetime.timedelta(1)
MES = FIN.replace(day=1)
ANTES = MES - datetime.timedelta(1)
INICIO = medianoche(MES)
DIAS = round((medianoche(FIN + datetime.timedelta(1)) - INICIO) / 864)         # en centésimas
PERIODO = f"desde={MES}&hasta={FIN}"


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("lejos", "Otro Grupo", "B", "alumno", cifrada="externa$$")          # 5
    a.crear_persona("fuera", "Otra Categoría", "A", "alumno", categoria="otra", cifrada="externa$$")  # 6
    ahora = time.time()
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('p','Base','vdi-p','lista',1)")

    def escritorio(i, dueno, creado, disco, servidor=0, estado="apagado"):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,disco_gb,servidor) "
                "VALUES(?,?,?,'p',?,?,1024,1,'aislada',?,?,?,?)", i, "Mesa " + i, dueno, i, "vdi-" + i, estado, creado, disco, servidor)

    def uso(escritorio, persona, desde, hasta, cpu=1, ram=1024, grupo="A", categoria="general", abierto=0):
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) "
                "VALUES(?,?,?,?,?,'alumno',?,?,?,?,?,?,?)", escritorio, "Mesa " + escritorio, persona, f"u{persona}", f"Persona {persona}",
                grupo, categoria, ram, cpu, desde, hasta, abierto)

    escritorio("e1", 4, INICIO - 40 * 86400, 20)
    uso("e1", 4, INICIO - 6 * 3600, INICIO + 6 * 3600, 2, 2048)                  # cruza de mes
    uso("e1", 4, INICIO + 86400 + 36000, INICIO + 86400 + 39600, 4, 4096)         # con otro tamaño
    uso("ido", 4, INICIO + 2 * 86400, INICIO + 2 * 86400 + 3 * 3600)             # ya eliminado
    uso("viejo", 4, INICIO + 3 * 86400, INICIO + 3 * 86400 + 3600, grupo="B")    # de cuando estaba en otro grupo
    escritorio("e2", 4, ahora - 2 * 86400, 0, estado="listo")                     # sigue encendido, sin tamaño de disco
    uso("e2", 4, ahora - 30 * 3600, ahora - 29 * 3600, abierto=1)
    escritorio("web", 4, ahora - 2 * 86400, 1, servidor=1, estado="listo")
    uso("web", 4, ahora - 20 * 3600, ahora - 19 * 3600, abierto=1)
    uso("baja", 77, INICIO + 36000, INICIO + 39600)                              # cuenta borrada, del grupo del docente
    uso("baja2", 78, INICIO + 36000, INICIO + 39600, grupo="B")


def por_id(r):
    return {e["id"]: e for e in r["escritorios"]}


def importes(e):
    return [(x["que"], x["centimos"]) for x in e["lineas"]]


async def prueba(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        async with rust(datos) as base:
            async def pedir(rol, q="", cod=200, metodo="GET", ruta="factura", cuerpo=None):
                h = {"Origin": base}
                if rol:
                    h["Cookie"] = "vdi_sesion=" + sesiones[rol]
                async with cliente.request(metodo, f"{base}/api/{ruta}?{q}", headers=h, json=cuerpo) as r:
                    res = await r.json()
                    assert r.status == cod, (rol, ruta, q, r.status, res)
                    return res

            # Un mes cerrado: cada línea, su subtotal y el total.
            r = await pedir("alumno", PERIODO)
            e = por_id(r)
            assert set(e) == {"e1", "ido", "viejo"}, r
            disco = (DIAS * 20 * 2 + 500) // 1000
            assert importes(e["e1"]) == [("cpu", 24), ("ram", 6), ("cpu", 8), ("ram", 2), ("disco", disco)], e["e1"]
            assert e["e1"]["lineas"][0]["horas"] == 600 and e["e1"]["lineas"][4]["dias"] == DIAS
            assert importes(e["ido"]) == [("cpu", 6), ("ram", 2)]              # 1,5 céntimos suben a 2
            assert e["ido"]["eliminado"] and e["ido"]["sin_disco"] == "eliminado" and not e["e1"]["eliminado"]
            assert r["total"] == sum(x["centimos"] for x in e.values()) == sum(l["centimos"] for x in e.values() for l in x["lineas"])
            assert r["horas"] == 600 + 100 + 300 + 100 and r["persona"]["propia"] and r["borrado_antes"] is None
            assert (r["desde"], r["hasta"]) == (str(MES), str(FIN))
            assert e["ido"]["wh"] == 16                                        # 3 h x (5 W + 0,4 W)
            assert r["consejo"]["encendidos"] == [] and r["consejo"]["largos"] == 0
            # La otra mitad de la noche queda en el mes anterior.
            r = await pedir("alumno", f"desde={ANTES.replace(day=1)}&hasta={ANTES}")
            assert por_id(r)["e1"]["horas"] == 600, r

            # Sigue encendido: cuenta hasta ahora, aunque el último apunte sea viejo.
            r = await pedir("alumno", f"desde={HOY - datetime.timedelta(3)}&hasta={HOY}")
            e = por_id(r)
            assert e["e2"]["encendido"] and abs(e["e2"]["horas"] - 3000) <= 2, e["e2"]
            assert e["e2"]["sin_disco"] == "no consta"
            c = r["consejo"]
            assert c["encendidos"] == ["Mesa e2"], c                           # el servidor no se aconseja parar
            assert c["milesimas_hora"] == 25 and c["largos"] == 1 and abs(c["ahorro"] - 45) <= 1, c

            # Cada cual lo suyo, y de otras personas lo mismo que en «Horas de uso».
            await pedir(None, PERIODO, 401)
            for persona in ("1", "3", "5", "77", "999"):
                await pedir("alumno", PERIODO + "&persona=" + persona, 404)
            assert (await pedir("alumno", PERIODO + "&persona=4"))["persona"]["propia"]
            for persona in ("1", "2", "5", "6", "78", "999"):
                await pedir("docente", PERIODO + "&persona=" + persona, 404)
            r = await pedir("docente", PERIODO + "&persona=4")
            assert set(por_id(r)) == {"e1", "ido"} and not r["persona"]["propia"], r   # lo de otro grupo, no
            horas_docente = r["horas"]
            r = await pedir("docente", PERIODO + "&persona=77")
            assert r["persona"]["nombre"] == "Persona 77" and por_id(r)["baja"]["eliminado"]
            assert (await pedir("docente", PERIODO))["total"] == 0
            await pedir("gestor", PERIODO + "&persona=5")
            await pedir("gestor", PERIODO + "&persona=6", 404)
            assert (await pedir("admin", PERIODO + "&persona=6"))["persona"]["nombre"] == "Otra Categoría"
            await pedir("admin", PERIODO + "&persona=999", 404)
            for q in ("persona=ana", "persona=-1", "desde=ayer", "desde=2020-01-01&hasta=2022-01-01", f"desde={FIN}&hasta={MES}"):
                await pedir("alumno", q, 400)
            r = await pedir("alumno", f"desde={HOY - datetime.timedelta(369)}&hasta={HOY}")
            assert r["borrado_antes"] and r["conservar"] == 365

            # Precios: solo administración, y la factura cambia con ellos.
            nuevos = {"cpu": 1000, "ram": 0, "disco": 0}
            for rol in ("alumno", "docente", "gestor"):
                await pedir(rol, cod=403, metodo="POST", ruta="factura/precios", cuerpo=nuevos)
            await pedir(None, cod=401, metodo="POST", ruta="factura/precios", cuerpo=nuevos)
            for mal in ({}, {"cpu": 1}, {**nuevos, "cpu": -1}, {**nuevos, "cpu": 100001}, {**nuevos, "ram": 0.5}, {**nuevos, "otra": 1}):
                await pedir("admin", cod=400, metodo="POST", ruta="factura/precios", cuerpo=mal)
            assert (await pedir("alumno", PERIODO))["precios"] == {"cpu": 20, "ram": 5, "disco": 2}
            await pedir("admin", metodo="POST", ruta="factura/precios", cuerpo=nuevos)
            r = await pedir("alumno", PERIODO)
            assert importes(por_id(r)["ido"]) == [("cpu", 300), ("ram", 0)], r
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            # Pedir la factura no toca el registro de horas.
            assert db.execute("SELECT COUNT(*) FROM usos WHERE abierto=1 AND hasta<?", (time.time() - 18 * 3600,)).fetchone()[0] == 2
            assert json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='precios_factura'").fetchone()[0]) == nuevos
            assert db.execute("SELECT COUNT(*) FROM registro WHERE que='Cambia los precios de la factura de mentira'").fetchone()[0] == 1
        # Lo que la docencia ve en la factura son las horas que ya veía.
        async with rust(datos) as base:
            visto = await pedir("docente", PERIODO, ruta="uso")
            assert horas_docente == next(x for x in visto["filas"] if x["clave"] == 4)["segundos"] / 36


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
    print("factura: bien")


if __name__ == "__main__":
    asyncio.run(principal())
