"""Datos distintos para cada persona: huecos en el enunciado y en los criterios, corrección de treinta escritorios de mentira con lo de
cada cual, reinicio a mitad, lo que ve cada rol y las prácticas sin huecos, que siguen igual. Solo en Rust."""
import asyncio
import csv
import io
import json
import re
import sqlite3
from contextlib import closing

import aiohttp
from practicas_solo import Casa, base
from reparto_solo import Motor
from solo_base import portales, rust

N = 30
INOCUO = re.compile(r"[A-Za-z0-9.-]+")


class Alumno(Casa):
    """Contesta según lo que esa persona haya hecho en su máquina: el puerto que escucha y sus archivos."""
    def __init__(self, casa, **k):
        super().__init__(casa, **k)
        self.puerto, self.archivos, self.visto = None, {}, []

    def guest_exec(self, path, arg, capture_output, input_data=None):
        assert path == "/bin/sh" and arg[2] == "sh", arg
        guion, args = arg[6], arg[8:]
        self.visto.append(args)
        if "ss -Hln" in guion:
            r = (0, b"LISTEN 0 5 *:x\n" if args[0] == self.puerto else b"")
        else:
            assert "head -c" in guion, guion
            r = (0, self.archivos[args[0]].encode()) if args[0] in self.archivos else (3, b"")
        n = len(self.procesos) + 100
        self.procesos[n] = r
        return {"pid": n}


def crit(i, tipo, puntos=1, oculto=False, **x):
    return {"id": f"crit{i:04}", "texto": x.pop("texto", f"Criterio {i}"), "puntos": puntos, "oculto": oculto, "pista": x.pop("pista", ""),
            "comprobacion": {"tipo": tipo, **x}}


HUECOS = [{"nombre": "puerto", "tipo": "puerto"}, {"nombre": "carpeta", "tipo": "palabra", "lista": "arboles"}, {"nombre": "codigo", "tipo": "codigo"}]
CRITERIOS = [crit(1, "puerto", 2, puerto="{{puerto}}", texto="Escucha en {{puerto}}", pista="Mira el {{puerto}}"),
             crit(2, "archivo", 2, ruta="/srv/{{carpeta}}/clave.txt", contiene="{{codigo}}", texto="La clave está en /srv/{{carpeta}}"),
             crit(3, "archivo", 1, oculto=True, ruta="/srv/OCULTO-{{codigo}}", texto="ESCONDIDO")]
PRACTICA = dict(titulo="La tuya", plantilla="base", enunciado="Sirve en el puerto {{puerto}}.\nGuarda {{codigo}} en /srv/{{carpeta}}/clave.txt",
                huecos=HUECOS, criterios=CRITERIOS)


def sembrar(a):
    base(a)
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible,borrando) VALUES('d9','Clase',3,'general',1,1,0)")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z9','d9','P','base',1024,1,'aislada',9)")
    a.hacer("INSERT INTO despliegue_para VALUES('d9','grupo','general/C')")
    for n in range(N):
        i = a.crear_persona(f"c{n:02}", f"Persona {n:02}", "C", "alumno", cifrada="externa$$")[0]
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,windows,encendido,despliegue,pieza) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada','listo',0,'','',5,'d9','z9')",
                f"e{n:02}", f"E{n:02}", i, f"e{n:02}", f"vdi-e{n:02}")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,windows,encendido) VALUES('suyo','S',3,3,'base','suyo','vdi-suyo',1024,1,'aislada','listo',0,'','',5)")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(sembrar) as (a, _, datos, sesiones):
        alumnos = {f"c{n:02}": Alumno(datos.parent / "casas" / f"e{n:02}") for n in range(N)}
        mia = Alumno(datos.parent / "casas" / "suyo")
        (datos / "agentes").mkdir()
        for n, x in enumerate(alumnos.values()):
            x.atender(datos / "agentes" / f"e{n:02}")
        mia.atender(datos / "agentes" / "suyo")
        fichas = {f"c{n:02}": a.abrir_sesion(a.uno("SELECT id FROM personas WHERE usuario=?", f"c{n:02}")["id"]) for n in range(N)}
        fichas.update(sesiones)
        ids = {f"c{n:02}": a.uno("SELECT id FROM personas WHERE usuario=?", f"c{n:02}")["id"] for n in range(N)}
        url = None

        async def pide(rol, ruta, d=None, estado=None, metodo=None, crudo=False):
            metodo = metodo or ("GET" if d is None else "POST")
            async with cliente.request(metodo, f"{url}/api/{ruta}", json=d, headers={"Origin": url, "Cookie": "vdi_sesion=" + fichas[rol]}) as r:
                x = await r.text()
                assert r.status == (estado or r.status) and r.status < 500, (rol, ruta, d, r.status, x)
                return x if crudo else json.loads(x)

        async def corregida(reparto):
            for _ in range(600):
                x = await pide("docente", f"repartos/{reparto}", estado=200)
                if not {p["estado"] for p in x["personas"]} & {"encender", "encendiendo", "espera", "corrigiendo"}:
                    return x
                await asyncio.sleep(.1)
            raise AssertionError("no acaba de corregirse")

        async with rust(datos) as url:
            # Permisos
            assert [k for k, _, _ in (await pide("docente", "practicas/huecos", estado=200))["listas"]] == ["arboles", "animales", "rios"]
            await pide("alumno", "practicas/huecos", estado=403)
            # Huecos mal escritos, sin definir y con sitio; una lista que intenta romper una orden
            for mal, dice in ((dict(enunciado="a\nb {{ puerto }}"), "el enunciado, línea 2"), (dict(enunciado="{{puertos}}"), "no está definido"),
                              (dict(criterios=[crit(1, "puerto", puerto="{{puerto}}", pista="{{puerto}")]), "la pista del criterio 1"),
                              (dict(criterios=[crit(1, "puerto", puerto="{{carpeta}}")]), "número o de puerto"),
                              (dict(criterios=[crit(1, "orden", orden="ls {{nada}}")]), "«Orden» del criterio 1"),
                              (dict(huecos=[{"nombre": "x", "tipo": "palabra", "palabras": ["bien", "a;reboot"]}]), "no vale"),
                              (dict(huecos=[{"nombre": "x", "tipo": "palabra", "palabras": ["bien", "$(id)"]}]), "no vale"),
                              (dict(huecos=HUECOS * 4), "máximo es 10"), (dict(titulo="{{puerto}}"), "título")):
                x = await pide("docente", "practicas", {**PRACTICA, **mal}, 400)
                assert dice in x["error"], (dice, x)
            i = (await pide("docente", "practicas", PRACTICA, 201))["id"]
            x = await pide("docente", f"practicas/{i}", estado=200)
            assert x["criterios"][0]["comprobacion"]["puerto"] == "{{puerto}}" and x["ejemplo"]["puerto"] == "8100", x
            # Sin hablar de huecos (una clave de API, un programa de antes) se conservan
            await pide("docente", f"practicas/{i}", {k: v for k, v in PRACTICA.items() if k != "huecos"}, 200)
            assert (await pide("docente", f"practicas/{i}", estado=200))["huecos"][0]["nombre"] == "puerto"
            # Las propuestas también admiten huecos, y los comprueban
            await pide("docente", f"practicas/{i}/propuestas", dict(de="Agente", criterios=[crit(7, "puerto", puerto="{{nada}}")]), 400)
            s = (await pide("docente", f"practicas/{i}/propuestas", dict(de="Agente", criterios=[crit(7, "puerto", puerto="{{puerto}}")]), 201))["id"]
            await pide("docente", f"propuestas/{s}/descartar", {}, 200)
            # Probar con los datos de ejemplo
            mia.puerto = "8100"
            await pide("docente", f"practicas/{i}/probar", dict(escritorio="suyo"), 202)
            for _ in range(200):
                p = await pide("docente", f"practicas/{i}/prueba", estado=200)
                if p["estado"] != "probando":
                    break
                await asyncio.sleep(.1)
            assert p["estado"] == "hecha" and p["criterios"]["crit0001"] is True and p["datos"]["puerto"] == "8100", p
            assert p["pasadas"]["resuelta"]["criterios"]["crit0001"] is True and ["/srv/pino/clave.txt"] == [v[0] for v in mia.visto if v[0].endswith("clave.txt")], (p, mia.visto)

            # Lista corta: se avisa y no queda nada hasta que se insiste
            corta = dict(PRACTICA, titulo="Corta", huecos=[HUECOS[0], HUECOS[2], {"nombre": "carpeta", "tipo": "palabra", "palabras": ["uno", "dos", "tres"]}])
            j = (await pide("docente", "practicas", corta, 201))["id"]
            x = await pide("docente", f"practicas/{j}/repartir", dict(despliegue="d9", pieza="z9"), 409)
            assert "se repetirán" in x["error"] and "«carpeta»" in x["error"], x
            assert not (await pide("docente", "practicas", estado=200))["repartos"]
            k = (await pide("docente", f"practicas/{j}/repartir", dict(despliegue="d9", pieza="z9", repetidos=True), 201))["id"]
            x = await pide("docente", f"repartos/{k}", estado=200)
            assert {p["datos"]["carpeta"] for p in x["personas"]} == {"uno", "dos", "tres"}, x
            await pide("docente", f"repartos/{k}", metodo="DELETE", estado=200)

            # Treinta, sin repetidos
            r = (await pide("docente", f"practicas/{i}/repartir", dict(despliegue="d9", pieza="z9", comprobar=True, por_minuto=10), 201))["id"]
            x = await pide("docente", f"repartos/{r}", estado=200)
            de = {p["usuario"]: p["datos"] for p in x["personas"]}
            assert len(de) == N and not x["atrasada"], x
            for h in ("puerto", "carpeta", "codigo"):
                assert len({v[h] for v in de.values()}) == N and all(INOCUO.fullmatch(v[h]) for v in de.values()), h
            # Cada cual ve lo suyo, sin ocultos, sin semilla y sin lo de otros
            for u, v in de.items():
                t = await pide(u, "repartos/mios", estado=200, crudo=True)
                m = next(y for y in json.loads(t) if y["id"] == r)
                assert m["enunciado"] == f"Sirve en el puerto {v['puerto']}.\nGuarda {v['codigo']} en /srv/{v['carpeta']}/clave.txt", m
                assert [c["texto"] for c in m["criterios"]] == [f"Escucha en {v['puerto']}", f"La clave está en /srv/{v['carpeta']}"], m
                assert "{{" not in t and "ESCONDIDO" not in t and "OCULTO" not in t and "semilla" not in t, t
                assert not any(o["codigo"] in t for k, o in de.items() if k != u), u
            # Un alumno que busca los de otro
            for ruta in (f"repartos/{r}", f"repartos/{r}/personas/{ids['c01']}", f"repartos/{r}/notas.csv", f"practicas/{i}", f"practicas/{i}/exportar", f"practicas/{i}/prueba"):
                await pide("c00", ruta, estado=403, crudo=True)

            # Cada uno hace lo suyo. c28 copia el código de c29 en su archivo, y c29 no hace nada
            for n, (u, m) in enumerate(alumnos.items()):
                v = de[u]
                if n == 29:
                    continue
                m.puerto = v["puerto"]
                m.archivos = {f"/srv/{v['carpeta']}/clave.txt": de["c29"]["codigo"] if n == 28 else v["codigo"], f"/srv/OCULTO-{v['codigo']}": "x"}
            await pide("docente", f"repartos/{r}/corregir", {}, 202)

        # Reinicio a mitad de la corrección
        async with rust(datos) as url:
            x = await corregida(r)
            assert {p["usuario"]: p["datos"] for p in x["personas"]} == de, x
            nota = {p["usuario"]: p["propuesta"] for p in x["personas"]}
            assert all(nota[f"c{n:02}"] == 10 for n in range(28)) and nota["c28"] == 6 and nota["c29"] == 0, nota
            y = await pide("docente", f"repartos/{r}/personas/{ids['c28']}", estado=200)
            assert y["coincidencias"] == [{"criterio": 2, "de": "Persona 29"}], y["coincidencias"]
            assert y["como"]["criterios"][2]["comprobacion"]["ruta"] == f"/srv/OCULTO-{de['c28']['codigo']}", y["como"]
            y = await pide("docente", f"repartos/{r}/personas/{ids['c00']}", estado=200)
            assert y["coincidencias"] == [] and y["datos"] == de["c00"], y
            await pide("docente", f"repartos/{r}/corregir", {}, 202)
            assert {p["usuario"]: p["propuesta"] for p in (await corregida(r))["personas"]} == nota
            # El alumnado comprueba lo visible con lo suyo
            await pide("c00", f"repartos/{r}/comprobar", {}, 202)
            for _ in range(200):
                m = next(y for y in await pide("c00", "repartos/mios", estado=200) if y["id"] == r)
                if not m["comprobando"]:
                    break
                await asyncio.sleep(.1)
            assert [c["pasa"] for c in m["criterios"]] == [True, True], m
            # La nota publicada lleva sus textos, y el CSV sus datos
            await pide("docente", f"repartos/{r}/aprobar", dict(persona=ids["c00"], nota=10), 200)
            await pide("docente", f"repartos/{r}/publicar", dict(personas=[ids["c00"]]), 200)
            m = next(y for y in await pide("c00", "repartos/mios", estado=200) if y["id"] == r)
            assert m["publicado"]["criterios"][0]["texto"] == f"Escucha en {de['c00']['puerto']}", m
            x = await pide("docente", f"repartos/{r}", estado=200)
            assert not next(p for p in x["personas"] if p["usuario"] == "c00")["sin_publicar"]
            t = list(csv.reader(io.StringIO((await pide("docente", f"repartos/{r}/notas.csv", estado=200, crudo=True)).lstrip("\ufeff")), delimiter=";"))
            fila = dict(zip(t[0], next(f for f in t if "c00" in f)))
            assert [fila[f"Dato: {h}"] for h in ("puerto", "carpeta", "codigo")] == [de["c00"][h] for h in ("puerto", "carpeta", "codigo")], fila

            # Cambiar los huecos después no cambia lo repartido hasta actualizar, y entonces solo lo cambiado
            nuevos = [HUECOS[0], {"nombre": "carpeta", "tipo": "palabra", "lista": "rios"}, HUECOS[2]]
            await pide("docente", f"practicas/{i}", {**PRACTICA, "huecos": nuevos}, 200)
            x = await pide("docente", f"repartos/{r}", estado=200)
            assert x["atrasada"] and {p["usuario"]: p["datos"] for p in x["personas"]} == de
            await pide("docente", f"repartos/{r}/actualizar", {}, 200)
            x = await pide("docente", f"repartos/{r}", estado=200)
            y = {p["usuario"]: p["datos"] for p in x["personas"]}
            assert not x["atrasada"] and all(y[u]["puerto"] == de[u]["puerto"] and y[u]["codigo"] == de[u]["codigo"] and y[u]["carpeta"] != de[u]["carpeta"] for u in de), y

            # Exportar, importar y duplicar se llevan los huecos; con ellos el archivo es de otra versión
            d = await pide("docente", f"practicas/{i}/exportar", estado=200)
            assert d["version"] == 2 and d["huecos"][1]["lista"] == "rios", d
            for ruta, envio in (("practicas/importar", d), (f"practicas/{i}/duplicar", {})):
                n = (await pide("docente", ruta, envio, 201))["id"]
                assert len((await pide("docente", f"practicas/{n}", estado=200))["huecos"]) == 3
            await pide("docente", "practicas/importar", {**d, "version": 3}, 400)

            # Sin huecos todo sigue igual, también las llaves de otros programas
            vieja = dict(titulo="Vieja", plantilla="base", enunciado="Usa {{cosa}} y {{ .State }}", criterios=[crit(1, "orden", orden="docker ps --format '{{.ID}}'", texto="Con {{end}}")])
            n = (await pide("docente", "practicas", vieja, 201))["id"]
            x = await pide("docente", f"practicas/{n}", estado=200)
            assert "huecos" not in x and "ejemplo" not in x and x["criterios"][0]["comprobacion"]["orden"] == "docker ps --format '{{.ID}}'", x
            d = await pide("docente", f"practicas/{n}/exportar", estado=200)
            assert d["version"] == 1 and "huecos" not in d, d
            v = (await pide("docente", f"practicas/{n}/repartir", dict(despliegue="d9", pieza="z9"), 201))["id"]
            x = await pide("docente", f"repartos/{v}", estado=200)
            assert not any("datos" in p for p in x["personas"]), x
            m = next(y for y in await pide("c00", "repartos/mios", estado=200) if y["id"] == v)
            assert m["enunciado"] == vieja["enunciado"] and m["criterios"][0]["texto"] == "Con {{end}}", m

            # Borrar lo repartido se lleva sus datos
            await pide("docente", f"repartos/{r}", metodo="DELETE", estado=200)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert not db.execute("SELECT 1 FROM practica_valores WHERE reparto=?", (r,)).fetchall()


if __name__ == "__main__":
    asyncio.run(principal())
    print("Bien")
