"""Cierre de curso: quién puede, qué anuncia y qué hace, la copia obligatoria, seguir otro día y una caída a mitad."""
import asyncio
from contextlib import closing
import json
import shutil
import sqlite3
import sys
import time

import aiohttp
from solo_base import portales, rust
from vdi.partes.examen import PERMISOS

AHORA = time.time()
PERMITE = json.dumps(dict.fromkeys(PERMISOS, False) | {"red": "todo"})
MUCHOS = 45     # más de dos tandas


def meter(a, tabla, **valores):
    """Una fila con cero en lo obligatorio que no se dice."""
    for f in a.db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if f["notnull"] and f["dflt_value"] is None:
            valores.setdefault(f["name"], 0)
    a.hacer(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", *valores.values())


def escritorio(a, i, dueno, estado="apagado", despliegue=None):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,despliegue,pieza,tocado)"
            " VALUES(?,?,?,?,'debian13xfce',?,?,1024,1,'aislada',?,1,'linux',?,?,1)",
            i, "Puesto " + i, dueno, dueno, i, "vdi-" + i, estado, despliegue, despliegue and "z-" + despliegue)


def inicio(a):
    """Los cuatro de siempre (admin, gestor, docente y alumno) están en general/A."""
    a.hacer("INSERT INTO categorias VALUES('nada','Sin papelera','')")
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":48,\"categorias\":{\"nada\":0}}')")
    ids = {}
    for u, grupo, categoria in (("uno", "A", "general"), ("examen", "A", "general"), ("tarea", "A", "general"), ("pedida", "A", "general"),
                                ("doble", "A", "general"), ("pasa", "B", "general"), ("otro", "C", "general"), ("efimero", "Z", "nada"), ("futuro", "F", "general"),
                                *((f"m{n:02}", "M", "general") for n in range(MUCHOS))):
        ids[u] = a.crear_persona(u, u.title(), grupo, "alumno", categoria=categoria, cifrada="externa$$")[0]
    a.hacer("INSERT INTO secundarios VALUES(?,'C')", ids["doble"])
    escritorio(a, "uno", ids["uno"])
    escritorio(a, "encendido", ids["uno"], "listo")
    escritorio(a, "examen", ids["examen"])
    escritorio(a, "tarea", ids["tarea"])
    escritorio(a, "pasa", ids["pasa"])
    escritorio(a, "otro", ids["otro"])
    escritorio(a, "efimero", ids["efimero"])
    escritorio(a, "docente", 3)
    for n in range(MUCHOS):
        escritorio(a, f"m{n:02}", ids[f"m{n:02}"])
    # Un despliegue solo del grupo B y otro que comparten B y C.
    for d, para in (("solo", ("general/B",)), ("mixto", ("general/B", "general/C"))):
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES(?,?,3,'general',1)", d, d.title())
        for g in para:
            a.hacer("INSERT INTO despliegue_para VALUES(?,'grupo',?)", d, g)
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES(?,?,'P','debian13xfce',1024,1,'aislada',1)", "z-" + d, d)
    escritorio(a, "desplegado", ids["pasa"], despliegue="solo")
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','despliegue','nada','A',?,60,?,'{}','marcha',1)", AHORA, PERMITE)
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado) VALUES('y','Previsto',3,'D','grupo','general/F','F',?,60,?,'{}',1)", AHORA + 9e5, PERMITE)
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','examen',?,'E',?,'dentro')", ids["examen"], AHORA + 9e5)
    meter(a, "tareas", id="t", titulo="Trabajo final", carpeta="t", autor=3, estado="activa", recoge=1)
    meter(a, "tarea_para", tarea="t", escritorio="tarea", persona=ids["tarea"], nombre="T", usuario="tarea", grupo="A")
    meter(a, "maquinas_pedidas", id="p", titulo="Memoria", autor=3, tipo="grupo", valor="general/A", para="A", categoria="general", limite=None)
    for u in ("uno", "examen", "tarea", "doble", "alumno"):
        meter(a, "maquinas_entregadas", id="e" + u, pedida="p", persona=ids.get(u, 4), nombre=u, usuario=u, grupo="A", escritorio="x", escritorio_nombre="x",
              disco="d" + u, equipo='{"tpm":0,"plantilla":"","ram":1024,"cpu":1}', por="alumno", huella="h", huellas="{}")


def cabecera(dentro):
    cab = b"QFI\xfb" + (3).to_bytes(4) + bytes(8) + bytes(4) + (16).to_bytes(4)
    return cab.ljust(65536, b"\0") + dentro


def discos(datos):
    c = datos / "discos-de-prueba"
    c.mkdir()
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        for v, in db.execute("SELECT volumen FROM escritorios UNION SELECT volumen FROM plantillas UNION SELECT disco FROM maquinas_entregadas"):
            (c / v).write_bytes(cabecera(v.encode() * 500))


class Lado:
    def __init__(self, cliente, url, sesiones):
        self.cliente, self.url, self.sesiones = cliente, url, sesiones

    async def __call__(self, ruta, d=None, cod=200, rol="admin"):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.cliente.request("GET" if d is None else "POST", self.url + "/api/" + ruta, headers=h, json=d) as r:
            x = await r.json()
            assert r.status == cod, (rol, ruta, d, r.status, x)
            return x

    async def copiar(self):
        await self("copias", {}, 202)
        u = (await self.quieto())["ultima"]
        assert u["ok"] and not u["saltados"], u
        return u["copia"]

    async def quieto(self):
        for _ in range(600):
            x = await self("copias")
            if not x["trabajo"]:
                return x
            await asyncio.sleep(.05)
        raise AssertionError("La copia no termina.")


def filas(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


def foto(datos):
    """Con el portal parado. Las sesiones apuntan cuándo se han visto y la limpieza, qué hay en marcha."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return [x for x in db.iterdump() if "sesiones" not in x and "accesos" not in x and 'INSERT INTO "desuso_usos"' not in x]


PLAN = dict(despliegues=True, grupos=[
    dict(clave="general/A", que="baja", escritorios=True), dict(clave="general/B", que="pasa", nuevo="B2", escritorios=True),
    dict(clave="general/M", que="baja", escritorios=True), dict(clave="general/F", que="baja", escritorios=True), dict(clave="nada/Z", que="baja", escritorios=True)])


def motivos(l):
    return {x["nombre"]: x["motivo"] for x in l}


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        discos(datos)
        async with rust(datos):
            pass
        antes = foto(datos)
        async with rust(datos) as base:
            p = Lado(cliente, base, sesiones)
            await p("cierre")
        assert foto(datos) == antes, "Mirar ha cambiado la base."
        async with rust(datos) as base:
            p = Lado(cliente, base, sesiones)
            # Solo administración.
            for rol, cod in ((None, 401), ("alumno", 403), ("docente", 403), ("gestor", 403)):
                await p("cierre", cod=cod, rol=rol)
                for r in ("cierre", "cierre/empezar", "cierre/seguir", "cierre/descartar"):
                    await p(r, PLAN, cod, rol)
            await p("cierre/empezar", {}, 409)
            await p("cierre/seguir", {}, 409)
            for mal in ({}, dict(grupos=[]), dict(grupos=[{}]), dict(grupos=[dict(clave="general/nada", que="baja")]), dict(grupos=[dict(clave="general/A", que="borrar")]),
                        dict(grupos=[dict(clave="general/A", que="pasa")]), dict(grupos=[dict(clave="general/B", que="pasa", nuevo="B")]),
                        dict(grupos=[dict(clave="general/A", que="baja")] * 2), dict(grupos=[dict(clave="general/A", que="queda")])):
                await p("cierre", mal, 400)
            x = await p("cierre", PLAN)
            v, s = x["previa"], motivos(x["previa"]["saltados"])
            assert v["bajas"] == MUCHOS + 3 and v["pasan"] == 1, v      # uno, alumno, los de M y el de sin papelera
            assert v["despliegues"] == 1 and v["escritorios"] == 4 + MUCHOS and v["encendidos"] == 1, v
            anunciado = v["bytes"]
            assert v["horas_min"] == v["horas_max"] == 48, v
            assert "Eres tú." == s["Admin"] and "alumnado" in s["Docente"] and "alumnado" in s["Gestor"], s
            assert "examen «Final»" in s["Examen"] and "examen «Previsto»" in s["Futuro"] and "tarea «Trabajo final»" in s["Tarea"], s
            assert "entrega «Memoria»" in s["Pedida"] and "grupo C" in s["Doble"], s
            assert "para siempre" in s["Puesto efimero de Efimero"] and "no se cierra" in s["Mixto"], s
            assert x["copia"]["motivo"] == "No hay ninguna copia de seguridad.", x["copia"]

            # Sin copia buena no sigue, y el navegador no puede decir que la hay.
            await p("cierre/empezar", {}, 409)
            await p("cierre/empezar", dict(_copia="copia-20260101-000000"), 409)
            await p("escritorios/encendido/forzar", {})      # el motor de mentira no copia los que están en marcha
            nombre = await p.copiar()
            assert "sin comprobar" in (await p("cierre"))["copia"]["motivo"]
            await p("cierre/empezar", {}, 409)
            await p(f"copias/{nombre}/comprobar", {}, 202)
            await p.quieto()
            assert (await p("cierre"))["copia"]["buena"]
            carpeta = datos.with_name(datos.name + "-copias")
            (carpeta / nombre).rename(carpeta / "apartada")
            assert "ya no está" in (await p("cierre"))["copia"]["motivo"]
            (carpeta / "apartada").rename(carpeta / nombre)

            x = await p("cierre/empezar", {})
            total = x["marcha"]["total"]
            assert x["marcha"]["quedan"] == total and not x["marcha"]["sin_copia"], x["marcha"]
            await p("cierre/empezar", {}, 409)
            await p("cierre", PLAN, 409)
            x = await p("cierre/seguir", {})
            assert x["marcha"]["quedan"] == total - 20 and x["marcha"]["hecho"]["despliegues"] == 1, x["marcha"]
            # Se corta a mitad de una petición: o se ha hecho entera la tanda o nada.
            tarea = asyncio.ensure_future(cliente.post(base + "/api/cierre/seguir", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}, json={}))
            await asyncio.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else .01)
        try:
            (await tarea).close()
        except aiohttp.ClientError:
            pass
        antes = filas(datos, "SELECT count(*) FROM papelera")[0][0]
        estado = json.loads(filas(datos, "SELECT valor FROM ajustes WHERE clave='cierre'")[0][0])["marcha"]
        assert len(estado["cola"]) in (total - 20, total - 40), len(estado["cola"])

        # Otro día: la copia ya es vieja y alguien ha empezado un examen.
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            u = json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='copias_ultima'").fetchone()[0])
            u["cuando"] -= 2 * 86400
            db.execute("UPDATE ajustes SET valor=? WHERE clave='copias_ultima'", (json.dumps(u),))
            tarde = db.execute("SELECT id FROM personas WHERE usuario=?", (f"m{MUCHOS-1:02}",)).fetchone()[0]
            db.execute("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x',?,?,'M',?,'dentro')", (f"m{MUCHOS-1:02}", tarde, AHORA + 9e5))
        async with rust(datos) as base:
            p = Lado(cliente, base, sesiones)
            x = await p("cierre")
            assert x["marcha"]["quedan"] in (total - 20, total - 40) and "más de un día" in x["copia"]["motivo"], x
            await p("cierre/seguir", {}, 409)
            x = await p("cierre/seguir", dict(sin_copia=True))
            assert x["marcha"]["sin_copia"], x
            while not x["marcha"]["fin"]:
                x = await p("cierre/seguir", {})
            await p("cierre/seguir", {}, 409)
            # Lo que ocupa lo anunciado es lo que ahora enseña la papelera, más lo del que se ha librado.
            ocupa = sum(x["ocupado"] for x in await p("papelera"))
            assert 0 <= anunciado - ocupa <= anunciado // 20 and x["marcha"]["hecho"]["bytes"] == ocupa, (anunciado, ocupa, x["marcha"])
            h, s = x["marcha"]["hecho"], motivos(x["marcha"]["saltados"])
            # El último no se toca: ni su escritorio ni su cuenta.
            assert h == dict(h, despliegues=1, escritorios=3 + MUCHOS, bajas=2 + MUCHOS, pasan=1), h
            assert f"Puesto m{MUCHOS-1:02}" in s and "examen" in s[f"M{MUCHOS-1:02}"], s
            for _ in range(100):
                if not (await p("cierre"))["grupos"] or "solo" not in [d["id"] for d in (await p("estado"))["despliegues"]]:
                    break
                await asyncio.sleep(.1)

        tirados = {x for x, in filas(datos, "SELECT objeto FROM papelera WHERE tipo='escritorio'")}
        assert tirados == {"uno", "encendido", "pasa", "desplegado"} | {f"m{n:02}" for n in range(MUCHOS - 1)}, tirados
        assert len(tirados) == filas(datos, "SELECT count(*) FROM papelera")[0][0], "Algo repetido."
        assert not filas(datos, "SELECT 1 FROM escritorios WHERE id IN(SELECT objeto FROM papelera) AND estado<>'papelera'")
        assert len(filas(datos, "SELECT 1 FROM escritorios")) == len(tirados) + 6, "Algo se ha borrado para siempre."
        assert not filas(datos, "SELECT 1 FROM bajas")
        activas = dict(filas(datos, "SELECT usuario,activa FROM personas"))
        fuera = {u for u, a in activas.items() if not a}
        assert fuera == {"uno", "alumno", "efimero"} | {f"m{n:02}" for n in range(MUCHOS - 1)}, fuera
        assert filas(datos, "SELECT grupo FROM personas WHERE usuario='pasa'") == [("B2",)]
        assert filas(datos, "SELECT id FROM despliegues") == [("mixto",)]
        notas = [q for q, in filas(datos, "SELECT que FROM registro")]
        assert any("sin una copia" not in n and n == "Empieza el cierre de curso" for n in notas), notas

        # Dejarlo a medias y preparar otro, esta vez sin copia y confirmándolo.
        async with rust(datos) as base:
            p = Lado(cliente, base, sesiones)
            assert (await p("cierre/descartar", {}))["marcha"] is None
            await p("cierre", dict(grupos=[dict(clave="general/C", que="baja", escritorios=True)]))
            x = await p("cierre/empezar", dict(sin_copia=True))
            assert x["marcha"]["sin_copia"], x
            await p("cierre/descartar", {})
        assert filas(datos, "SELECT activa FROM personas WHERE usuario='otro'") == [(1,)]
        notas = [q for q, in filas(datos, "SELECT que FROM registro")]
        assert "Deja a medias el cierre de curso" in notas and any("sin una copia" in n for n in notas), notas
    print("Cierre de curso: bien")

if __name__ == "__main__":
    asyncio.run(main())
