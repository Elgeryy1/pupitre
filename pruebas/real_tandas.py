"""Arranque por tandas con libvirt y máquinas reales, matando el portal a mitad. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_tandas.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «tandas» y al acabar la quita entera."""
import datetime
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO, GENTE = "tandas", 8099, int(os.environ.get("TANDAS_GENTE", 6))
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "7168", "VDI_TANDA": "2", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "12288"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
malos, portal, sesion = 0, None, None


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, dato, flush=True)


def quitar():
    subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)


def arrancar():
    global portal
    portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=(DATOS.parent / f"{N}.log").open("a"))
    hasta(lambda: api("yo", quien=None) is not None, 30, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def api(ruta, datos=None, quien="docente"):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if quien:
        cab["Cookie"] = "vdi_sesion=" + sesion
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise AssertionError((ruta, e.code, e.read())) from None
    except OSError:
        return None


def hasta(f, s, que):
    fin = time.time() + s
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(.3)
    raise AssertionError(que)


def encendidas():
    """Las máquinas en marcha según libvirt, con su número de arranque."""
    sale = subprocess.run(["virsh", "list"], env=ENTORNO, check=True, capture_output=True, text=True).stdout
    return {c[1]: c[0] for c in (linea.split() for linea in sale.splitlines()) if len(c) > 2 and c[1].startswith(f"vdi{N}-")}


def estados():
    return {e["id"]: e["estado"] for e in api("estado")["escritorios"]}


def tanda():
    return next(iter(api("estado").get("tandas", [])), None)


a_la_vez, dominios, repetidas = 0, {}, []


def mirar():
    """Apunta cuántas se están iniciando a la vez y si alguna máquina se ha iniciado dos veces."""
    global a_la_vez
    a_la_vez = max(a_la_vez, sum(x == "arrancando" for x in estados().values()))
    for nombre, numero in encendidas().items():
        if dominios.setdefault(nombre, numero) != numero:
            repetidas.append(nombre)
    return tanda()


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    docente = a.crear_persona("marta", "Marta", "", "docente", cifrada="externa$$")[0]
    a.hacer("INSERT INTO docencia VALUES(?,'A')", docente)
    for n in range(GENTE):
        a.crear_persona(f"p{n}", f"Persona {n}", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesion = a.abrir_sesion(docente)
    a.db.close()
    arrancar()
    api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                        "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})
    hasta(lambda: list(estados().values()) == ["apagado"] * GENTE, 120, "no se crean")
    orden = [e["id"] for e in sorted(api("estado")["escritorios"], key=lambda e: e["dueno_nombre"])]

    hora = datetime.datetime.now() + datetime.timedelta(minutes=8)
    api("horarios", {"nombre": "Primera", "ambito": "grupo", "objeto": "general/A", "dias": list(range(7)),
                     "encender": hora.strftime("%H:%M"), "apagar": "", "antes": 10, "activo": True})
    t = hasta(mirar, 20, "no empieza")
    ok("empieza antes de la hora y de dos en dos", t["total"] == GENTE and t["hechos"] <= 2, str(t))
    # El último de la cola: uno lo para el docente mientras espera.
    api(f"escritorios/{orden[-1]}/apagar", {})
    hasta(lambda: mirar() and encendidas(), 120, "no se inicia ninguna")
    matar()
    antes = encendidas()
    ok("el portal muere a mitad y las máquinas siguen", 0 < len(antes) <= 2, str(antes))
    arrancar()
    t = hasta(lambda: (x := mirar()) and not x["esperan"] and x, 600, lambda: None)
    hasta(lambda: mirar() and sum(x == "listo" for x in estados().values()) == GENTE - 1, 600, "no llegan a listo")
    ok("sigue donde iba y termina", t["hechos"] == GENTE - 1 and t["total"] == GENTE, str(t))
    ok("como mucho dos iniciándose a la vez", 0 < a_la_vez <= 2, str(a_la_vez))
    ok("ninguna se inicia dos veces", not repetidas and len(dominios) == GENTE - 1, f"{repetidas} {len(dominios)}")
    ok("el parado a propósito sigue parado", estados()[orden[-1]] == "apagado" and len(encendidas()) == GENTE - 1)
    h = api("horarios")["horarios"][0]
    ok("el horario dice lo que ha hecho", f"{GENTE - 1} de {GENTE} iniciados por tandas" in h["resultado"], h["resultado"])
finally:
    if portal:
        matar()
    quitar()
print("Tandas con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
