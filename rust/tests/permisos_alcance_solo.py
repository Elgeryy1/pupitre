"""Pedir por su número objetos de otra persona: Rust niega lo mismo que Python. Los objetos existen de verdad."""
import asyncio
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

import aiohttp
from aula_solo import examen, gente
from solo_base import portales, rust
from vdi import web

TAREA = "a" * 12
OTRO = "b" * 16
FUENTE = Path(__file__).resolve().parents[1] / "src/bin/pupitre"


def mete(db, tabla, **valores):
    """Una fila con lo obligatorio relleno: aquí solo importa de quién es."""
    for _, nombre, tipo, obligada, defecto, clave in db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if nombre not in valores and (obligada or clave) and defecto is None and not (clave and tipo == "INTEGER"):
            valores[nombre] = "" if tipo == "TEXT" else 0
    db.execute(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", tuple(valores.values()))


def propios(db, alumno, docente):
    """Lo que solo tiene Rust, sobre las tablas que él mismo crea."""
    ahora = time.time()
    db.execute("INSERT OR REPLACE INTO reto_ajustes VALUES('activo','1')")
    mete(db, "laboratorio", practica="p1", ficha="{}", escritorio="mio", creado=ahora)
    mete(db, "nube_archivos", id=900, persona=alumno, nombre="N", texto="x", creado=ahora, tocado=ahora)
    mete(db, "retos", id=OTRO, titulo="R", enunciado="", tipo="bandera", puntos=1, pistas="[]", preparar="", solucion="x", autor=docente, creado=ahora)
    mete(db, "reto_aperturas", id=OTRO, reto=OTRO, foto="{}", despliegue="d1", autor=docente, abierta=0, creado=ahora)
    mete(db, "guardia_guiones", id=OTRO, autor=docente, ficha="{}", creado=ahora, cambiado=ahora)
    mete(db, "guardia_turnos", id=OTRO, ficha="{}", despliegue="d1", pieza="", autor=docente, creado=ahora, minutos=10, estado="terminado", adelantos="[]")
    mete(db, "timos_sesiones", id=OTRO, titulo="T", escenario="oficina-basico", creada_por=docente, categoria="general", creada=ahora)
    # esta la crea su parte la primera vez que se usa
    db.execute(re.search(r'"(CREATE TABLE IF NOT EXISTS trabajos[^"]*)"', (FUENTE / "solo/trabajos.rs").read_text("utf-8")).group(1))
    mete(db, "trabajos", id=900, escritorio="mio", nombre="M", dueno=alumno, quien=alumno, que="encender", larga=0, estado="espera", creado=ahora)
    mete(db, "tandas", id=900, origen="horario", de=900, hora=ahora, creado=ahora, cerrada=1)
    mete(db, "sucesos", n=900, lote=OTRO, escritorio="mio", tipo="cable", despliegue=0, valor="", clase="general/A", por=docente, creado=ahora, empieza=ahora, acaba=ahora + 999, fase="fin")
    mete(db, "maletas", reparto="r1", caso="x", dia=ahora)


def quienes(a, sesiones):
    """Otra categoría (docente y alumnado), un docente y un alumno de la misma que no tienen nada que ver."""
    a.hacer("INSERT OR IGNORE INTO categorias(id,nombre) VALUES('otra','Otra')")
    for usuario, rol, grupo, categoria in (("fora", "docente", "", "otra"), ("ajena2", "alumno", "B", "otra"), ("colega", "docente", "", "general"), ("vecino", "alumno", "A", "general")):
        i = a.crear_persona(usuario, usuario.title(), grupo, rol, cifrada="externa$$")[0]
        a.hacer("UPDATE personas SET categoria=? WHERE id=?", categoria, i)
        sesiones[usuario] = a.abrir_sesion(i)


def objetos(db, alumno, docente):
    """Lo que está en el esquema común. Devuelve el número de cada familia."""
    ahora = time.time()
    mete(db, "escritorios", id="mio", nombre="Mio", dueno=alumno, creador=alumno, plantilla="base", uuid="mio", volumen="vdi-mio", ram=1024, cpu=1, red="aislada", estado="apagado")
    mete(db, "puntos", id="pu1", escritorio="mio", nombre="P", volumen="vdi-pu1", tipo="manual", creado=ahora)
    mete(db, "plantillas", id="pl1", nombre="Mia", volumen="vdi-pl1", estado="lista", dueno=docente, creado=ahora, equipo="{}")
    mete(db, "practicas", id="p1", titulo="P", autor=docente, plantilla="pl1", criterios="[]", creado=ahora, cambiado=ahora)
    mete(db, "practica_repartos", id="r1", practica="p1", titulo="P", enunciado="", criterios="[]", despliegue="d1", pieza="", autor=docente, creado=ahora)
    mete(db, "practica_alumnos", reparto="r1", persona=alumno, nombre="Alumno", usuario="alumno", grupo="A", escritorio="mio")
    mete(db, "tareas", id=TAREA, titulo="T", carpeta="T", autor=docente, despliegue="d1", creado=ahora, recoge=1, estado="enviada")
    mete(db, "tarea_para", tarea=TAREA, escritorio="mio", persona=alumno, nombre="Alumno", usuario="alumno", grupo="A")
    mete(db, "redes", id=900, nombre="Red", clase="personal", dueno=alumno, categoria="general", rango="10.9.0.0/24", creado=ahora)
    mete(db, "horarios", id=900, nombre="H", persona=docente, ambito="despliegue", objeto="d1", dias="1", encender="08:00", activo=0, creado=ahora)
    mete(db, "medios", id="me1", nombre="M", tipo="iso", volumen="vdi-me1", estado="listo", dueno=docente, creado=ahora, tocado=ahora)
    mete(db, "recados", id=900, persona=alumno, cuando=ahora, texto="x")
    mete(db, "ayudas", id=900, persona=alumno, escritorio="mio", cuando=ahora)
    mete(db, "inscripciones", id=900, clave="c" * 64, categoria="general", grupo="A", rol="alumno", caduca=ahora + 9999, maximo=5, autor=docente, creado=ahora)
    mete(db, "papelera", id=900, tipo="escritorio", objeto="p", nombre="P", dueno=alumno, quien=alumno, cuando=ahora, caduca=ahora + 9999)
    mete(db, "avisos", id=900, donde="portal", titulo="A", autor=docente, creado=ahora)
    mete(db, "reglas", id=900, nombre="R", prioridad=1, antelacion=1, duracion=1, maximo=1)
    mete(db, "reservas", id=900, serie="s", recurso="vm", titulo="R", persona=alumno, categoria="general", ambito="escritorio", objeto="mio", unidades=1, inicio=ahora + 3600, fin=ahora + 7200, prioridad=1, creado=ahora)
    mete(db, "maquinas_pedidas", id=TAREA, titulo="M", autor=docente, tipo="grupo", valor="general/A", para="{}", categoria="general", creado=ahora)
    return {"escritorios": "mio", "plantillas": "pl1", "practicas": "p1", "repartos": "r1", "tareas": TAREA, "entregas": TAREA, "redes": "900", "horarios": "900", "medios": "me1",
            "recados": "900", "ayuda": "900", "acceso/inscripciones": "900", "despliegues": "d1", "examenes": "q", "acceso/personas": str(alumno), "personas": str(alumno), "papelera": "900",
            "discos": "mio", "visores": "mio", "entradas": "mio", "windows": "mio", "equipos": "mio", "recursos/escritorio": "mio", "examenes/escritorio": "x", "red-viva/escritorio": "mio", "reservas": "900", "reglas": "900", "acceso/avisos": "900", "entregas/maquinas": TAREA,
            "cuidado/discos": "mio", "cuidado/plantillas": "pl1", "red-viva": "900", "hora-punta": "mio",
            "retos": OTRO, "retos/partidas": OTRO, "guardia/guiones": OTRO, "guardia/turnos": OTRO, "timos/sesiones": OTRO,
            "trabajos": "900", "tandas": "900", "sucesos": OTRO, "maletas": "r1", "laboratorio": "p1", "nube": "900"}


# Los demás huecos de cada ruta: lo que sí existe.
HUECOS = {"punto": "pu1", "persona": None, "escritorio": "mio", "que": "redes"}
ACCIONES = {"escritorios": ("encender", "apagar", "forzar", "reiniciar", "restaurar"), "despliegues": ("eliminar", "ocultar"), "examenes": ("terminar", "prorrogar"), "tareas": ("enviar", "recoger", "cerrar"), "medios": ("expulsar", "insertar", "publicar")}


def rutas(ruta, ids, alumno):
    """La ruta con los números puestos, o nada si de esa familia no hay objeto."""
    trozos = ruta.removeprefix("/api/").split("/{")[0]
    familia = next((f for f in sorted(ids, key=len, reverse=True) if trozos == f), None)
    if familia is None or ids[familia] is None:
        return []
    antes, hueco, despues = ruta.partition("{" + ruta.split("{", 1)[1].split("}")[0] + "}")
    ruta = antes + ids[familia] + despues
    ruta = ruta.replace("{escritorio}", "x" if familia == "examenes" else "mio").replace("{punto}", "pu1").replace("{persona}", str(alumno)).replace("{que}", "redes")
    if "{accion}" in ruta:
        return [ruta.replace("{accion}", a) for a in ACCIONES.get(familia, ())]
    return [] if "{" in ruta else [ruta]


# Las que miran el cuerpo antes que a la persona: con uno vacío no se llegaría a probar el permiso.
# Contestan 200 a cualquiera porque solo tocan lo suyo: «visto» es su propia marca y el recado ajeno no se borra.
DE_CADA_UNO = {("POST", "/api/acceso/avisos/900/visto"), ("DELETE", "/api/recados/900")}
# Aquí ni quien es dueño recibe el objeto con estos datos (máquina apagada, sin imagen…): negarlo demuestra poco.
SIN_CONTROL = {"/api/entradas/mio/puertos", f"/api/entregas/maquinas/{'a' * 12}", "/api/equipos/mio/portada", "/api/equipos/mio/xml", "/api/escritorios/mio/captura",
               "/api/escritorios/mio/pantalla", "/api/examenes/q/grabacion/x", "/api/examenes/q/grabacion/x/descarga", "/api/plantillas/pl1/portada",
               f"/api/tareas/{'a' * 12}/entregas.zip", "/api/windows/mio"}
CUERPOS = {"/api/hora-punta/mio": {"nivel": "tranquilo", "puerto": 80, "ruta": "/"}}


async def pedir(cliente, url, ficha, metodo, ruta):
    datos = None if metodo == "GET" else CUERPOS.get(ruta, {})
    async with cliente.request(metodo, url + ruta, headers={"Origin": url, "Cookie": "vdi_sesion=" + ficha}, json=datos, allow_redirects=False) as r:
        cuerpo = await r.text()
        try:
            cuerpo = json.loads(cuerpo)
        except ValueError:
            pass
        return r.status, {k: r.headers.getall(k, []) for k in (*web.CABECERAS, "Content-Type", "Cache-Control", "Set-Cookie")}, cuerpo


def foto(datos):
    """Todo lo que hay en la base: quien no alcanza nada no puede cambiar ni una fila."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        tablas = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'") if t not in ("sesiones", "registro", "usos", "muestras", "desuso_usos")]
        return {t: sorted(map(repr, db.execute(f"SELECT * FROM {t}").fetchall())) for t in tablas}


async def main():
    catalogo = [f for f in json.loads((FUENTE / "solo/referencia_api.json").read_text("utf-8")) if f["rol"] and "{" in f["ruta"]]
    sesiones, ids = {}, {}

    def preparar(a):
        gente(a)
        examen(a)
        quienes(a, sesiones)
        ids.update(objetos(a.db, 4, 3))
        a.db.commit()

    fallos, abiertas, ciegas, sin_objeto, cuenta = [], [], [], set(), Counter()
    async with portales(preparar) as (_, original, datos, _base), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with rust(datos):
            pass          # el primer arranque crea sus tablas
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            propios(db, 4, 3)
        antes = foto(datos)
        async with rust(datos) as base:
            for f in catalogo:
                lista = rutas(f["ruta"], ids, 4)
                if not lista:
                    sin_objeto.add((f["metodo"], f["ruta"]))
                for ruta in lista:
                    for quien, ficha in sesiones.items():
                        cuenta[quien] += 1
                        rs = await pedir(cliente, base, ficha, f["metodo"], ruta)
                        if f.get("solo_rust"):
                            if rs[0] not in (403, 404):
                                abiertas.append(("solo_rust", quien, f["metodo"], ruta, rs[0], str(rs[2])[:150]))
                            continue
                        py = await pedir(cliente, original, ficha, f["metodo"], ruta)
                        if py != rs:
                            fallos.append((quien, f["metodo"], ruta, "python", py[0], str(py[2])[:150], "rust", rs[0], str(rs[2])[:150]))
                        elif rs[0] < 400 or rs[0] >= 500:
                            abiertas.append(("las dos", quien, f["metodo"], ruta, rs[0], str(rs[2])[:150]))
        despues = foto(datos)
        # Que el objeto está de verdad: si ni administración lo ve, negarlo a otros no demuestra nada.
        async with rust(datos) as base:
            for f in catalogo:
                if f["metodo"] == "GET":
                    for ruta in rutas(f["ruta"], ids, 4):
                        for quien in ("admin", "docente", "alumno"):
                            rs = await pedir(cliente, base, _base[quien], "GET", ruta)
                            if rs[0] < 400:
                                break
                        else:
                            ciegas.append((ruta, rs[0], str(rs[2])[:150]))
    cambiadas = {t: (sorted(set(antes[t]) - set(despues[t]))[:3], sorted(set(despues[t]) - set(antes.get(t, [])))[:3]) for t in antes if antes[t] != despues.get(t)}
    for quien, metodo, ruta, *resto in fallos:
        print("DISTINTA", quien, metodo, ruta, *resto)
    de_mas = [x for x in abiertas if (x[2], x[3]) not in DE_CADA_UNO]
    for x in de_mas:
        print("ABIERTA", *x)
    nuevas_ciegas = [x for x in ciegas if x[0] not in SIN_CONTROL]
    for x in nuevas_ciegas:
        print("SIN CONTROL", *x)
    if cambiadas:
        print("CAMBIADAS", cambiadas)
    print(f"{sum(cuenta.values())} peticiones sobre objetos ajenos, {len(sin_objeto)} rutas con número sin objeto, {len(ciegas)} sin control, "
          f"{len(de_mas)} abiertas, {len(cambiadas)} tablas cambiadas, {len(fallos)} distintas")
    assert not (fallos or de_mas or nuevas_ciegas or cambiadas)


asyncio.run(main())
