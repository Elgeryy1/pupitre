"""Informe mensual: quién lo ve, que las cuentas salgan bien y que no señale a nadie."""
import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import sqlite3
import time

import aiohttp
from solo_base import portales, rust

HOY = date.today()
ANTERIOR = (HOY.replace(day=1) - timedelta(days=1)).replace(day=1)
ANTES = (ANTERIOR - timedelta(days=1)).replace(day=1)          # el anterior al anterior
VACIO = (ANTES - timedelta(days=1)).replace(day=1)
VIEJO = HOY.replace(year=HOY.year - 2, day=1)
mes = lambda d: f"{d:%Y-%m}"
hora = lambda d, dia, h: datetime(d.year, d.month, dia, h).timestamp()


def uso(a, persona, grupo, desde, hasta, categoria="general", ram=1024, abierto=0):
    a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,?,?,?,'alumno',?,?,?,1,?,?,?)",
            f"e{persona}", f"Puesto de Zulema{persona}", persona, f"zz{persona}", f"Zulema{persona}", grupo, categoria, ram, desde, hasta, abierto)


def inicio(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    n = 100

    def grupo(d, nombre, cuantos, dia, h, horas, categoria="general", ram=1024):
        nonlocal n
        for i in range(cuantos):
            n += 1
            uso(a, n, nombre, hora(d, dia, h), hora(d, dia, h) + horas * 3600, categoria, ram)

    # Mes anterior: dos grupos pequeños que entre los dos no llegan a cinco.
    grupo(ANTERIOR, "Alfa", 7, 3, 9, 2)
    grupo(ANTERIOR, "Gamma", 6, 4, 11, 1)
    grupo(ANTERIOR, "Beta", 2, 5, 16, 1)
    grupo(ANTERIOR, "Delta", 1, 5, 16, 1, ram=13000)
    grupo(ANTERIOR, "Ajeno", 5, 6, 8, 1, categoria="otra")
    # El de antes: los pequeños sí llegan juntos a cinco.
    grupo(ANTES, "Alfa", 7, 3, 9, 1)
    grupo(ANTES, "Beta", 3, 4, 9, 1)
    grupo(ANTES, "Delta", 2, 5, 9, 1)
    # Uno de hace dos años, con tres personas.
    grupo(VIEJO, "Alfa", 3, 2, 9, 1)
    a.hacer("INSERT INTO comprobaciones VALUES(?,'mal','No arranca el escritorio de Zulema101',3,'El portal','escritorio')", hora(ANTERIOR, 7, 6))
    a.hacer("INSERT INTO comprobaciones VALUES(?,'bien','',3,'El portal','escritorio')", hora(ANTERIOR, 8, 6))
    for q in ("Vuelve a iniciar «Puesto de Zulema101», que se había parado solo", "Otra cosa"):
        a.hacer("INSERT INTO registro(cuando,quien,que) VALUES(?,'El portal',?)", hora(ANTERIOR, 9, 9), q)
    a.hacer("INSERT INTO problemas VALUES('disco_lleno','mal','Lleno por Zulema101','Libera.',0,0,?,NULL,NULL)", time.time() - 60)


def foto(datos):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return [x for x in db.iterdump() if "sesiones" not in x and "accesos" not in x and "usos" not in x and "muestras" not in x and "ajustes" not in x]


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        async with rust(datos):
            pass
        antes = foto(datos)
        async with rust(datos) as base:
            async def pedir(m="", cod=200, rol="admin", metodo="GET"):
                h = {"Origin": base}
                if rol:
                    h["Cookie"] = "vdi_sesion=" + sesiones[rol]
                async with cliente.request(metodo, base + "/api/informe" + (f"?mes={m}" if m else ""), headers=h) as r:
                    texto = await r.text()
                    assert r.status == cod, (rol, m, r.status, texto)
                    assert "Zulema" not in texto and "zz1" not in texto, texto
                    return json.loads(texto) if cod == 200 else None

            for rol, cod in ((None, 401), ("alumno", 403), ("docente", 403), ("gestor", 200), ("admin", 200)):
                await pedir(cod=cod, rol=rol)
            await pedir(cod=501, metodo="DELETE")        # no hay forma de escribir
            for mal in ("2026-13", "2026-1", "abcd-ef", "2026-01-01", "1999-12", f"{HOY.year + 1}-01", "-", "%27"):
                await pedir(mal, 400)

            x = await pedir()
            assert x["mes"] == mes(ANTERIOR) and x["este"] == mes(HOY) and not x["faltan"], x
            u = x["uso"]
            assert u["personas"] == 21 and u["arranques"] == 21 and u["segundos"] == (14 + 6 + 2 + 1 + 5) * 3600 and u["dias_con_uso"] == 4 and u["pico"] == 7, u
            # Beta y Delta son tres: se les une el grupo más pequeño que se veía, y no se puede restar.
            grupos = {g["nombre"]: (g["personas"], g["segundos"] // 3600) for g in x["grupos"]}
            assert grupos == {"Alfa (general)": (7, 14), "Gamma (general)": (6, 6), "Los demás grupos, juntos": (8, 8)}, grupos
            assert not any(n in json.dumps(x["grupos"]) for n in ("Beta", "Delta")), grupos
            assert x["horas"][9] == dict(segundos=7 * 3600, max=7) and x["horas"][10] == dict(segundos=7 * 3600, max=7) and x["horas"][3]["max"] == 0, x["horas"]
            assert x["sitio"]["pico"] == 7 and x["sitio"]["pico_ram"] == 13000 + 2 * 1024 and x["sitio"]["limite"] == 16384 and x["sitio"]["segundos_justo"] == 3600, x["sitio"]
            i = x["incidencias"]
            assert i["comprobaciones"] == 2 and i["falladas"] == 1 and i["reinicios"] == 1 and i["abiertos"] == ["Falta sitio en el disco"], i
            assert x["copias"]["cuando"] is None and len(x["conviene"]) == 3, x["conviene"]

            # Quien gestiona solo ve lo de su categoría; la memoria es la de todo el servidor.
            g = await pedir(rol="gestor")
            assert g["ambito"] == "general" and g["uso"]["personas"] == 16 and "Ajeno" not in json.dumps(g["grupos"]) and g["sitio"] == x["sitio"], g

            x = await pedir(mes(ANTES))
            grupos = {g["nombre"]: g["personas"] for g in x["grupos"]}
            assert grupos == {"Alfa": 7, "Los demás grupos, juntos": 5}, grupos
            v = await pedir(mes(VACIO))
            assert not v["faltan"], v["faltan"]
            assert v["uso"] is None and not v["poco"] and v["sitio"] is None and not v["grupos"] and v["horas"] is None, v
            v = await pedir(mes(VIEJO))
            assert v["uso"] is None and v["poco"] and v["sitio"] is None and not v["grupos"], v
            assert any("se guardan 365 días" in f for f in v["faltan"]), v["faltan"]
            v = await pedir(mes(VIEJO.replace(year=VIEJO.year - 1)))
            assert any("empiezan el 02/" in f for f in v["faltan"]), v["faltan"]
            v = await pedir(mes(HOY))
            assert any("no ha terminado" in f for f in v["faltan"]), v["faltan"]
        assert foto(datos) == antes, "Mirar ha cambiado la base."
    print("Informe mensual: bien")

if __name__ == "__main__":
    asyncio.run(main())
