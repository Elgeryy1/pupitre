"""«Pasar a la versión nueva» con discos y libvirt reales, matando el portal a mitad. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_atrasados.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «atras» y al acabar la quita entera.
La versión nueva se finge subiendo el número de la plantilla: el disco del que se parte es el mismo."""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO, GENTE = "atras", 8098, 8
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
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


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=20)
    try:
        with db:
            return db.execute(sql, a).fetchall()
    finally:
        db.close()


def hasta(f, s, que):
    fin = time.time() + s
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(.3)
    raise AssertionError(que)


def volumenes():
    sale = subprocess.run(["virsh", "vol-list", "vdi"], env=ENTORNO, check=True, capture_output=True, text=True).stdout
    return {linea.split()[0] for linea in sale.splitlines() if linea.strip().startswith(f"vdi{N}-")}


def escritorios():
    return {f[0]: f[1:] for f in filas("SELECT id,volumen,version,estado,coalesce(tocado,0) FROM escritorios")}


def usados():
    return {v for v, in filas("SELECT volumen FROM escritorios UNION SELECT volumen FROM puntos")}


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
    d = api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})["id"]
    hasta(lambda: [f[2] for f in escritorios().values()] == ["apagado"] * GENTE, 120, escritorios)
    antes = escritorios()
    ok("el despliegue deja ocho escritorios con su disco", {f[0] for f in antes.values()} <= volumenes(), str(len(antes)))

    # Uno encendido de verdad; tres «usados» y los demás sin tocar.
    encendido, persona = filas("SELECT id,dueno FROM escritorios ORDER BY dueno LIMIT 1")[0]
    r = api(f"despliegues/{d}/encender", {"persona": persona})
    assert r == {"hechos": 1, "fallos": []}, r
    hasta(lambda: escritorios()[encendido][2] == "listo", 360, "no se inicia")
    usado = [i for i in sorted(antes) if i != encendido][:3]
    for i in usado:
        filas("UPDATE escritorios SET tocado=1 WHERE id=?", i)
    filas("UPDATE plantillas SET version=version+1 WHERE id='debian13xfce'")

    visto = api(f"despliegues/{d}/atrasados", {"ver": True})["atrasados"]
    salta = {x["id"]: x["salta"] for x in visto if x["salta"]}
    ok("ve los ocho y deja el encendido", len(visto) == GENTE and set(salta) == {encendido}, str(salta))
    antes = escritorios()
    lista = [{"id": x["id"], "tocado": x["tocado"]} for x in visto]
    r = api(f"despliegues/{d}/atrasados", {"escritorios": lista})
    ok("pone en marcha los siete que puede", r["hechos"] == GENTE - 1 and len(r["fallos"]) == 1, str(r))
    # Se corta en cuanto el primero tiene disco nuevo.
    fin = time.time() + 60
    while time.time() < fin and not any(f[0] != antes[i][0] for i, f in escritorios().items()):
        time.sleep(.005)
    matar()
    corte, hay = escritorios(), volumenes()
    hechos = sum(f[0] != antes[i][0] for i, f in corte.items())
    pendientes = sum(f[2] == "restaurando" for f in corte.values())
    ok("el portal muere a mitad", 0 < hechos and pendientes > 0, f"{hechos} hechos, {pendientes} por hacer")
    ok("al cortar, cada escritorio tiene un disco que existe", all(f[0] in hay for f in corte.values()))
    ok("los pendientes siguen con el de antes", all(f[0] == antes[i][0] for i, f in corte.items() if f[2] == "restaurando"))

    arrancar()
    hasta(lambda: not any(f[2] == "restaurando" for f in escritorios().values()), 120, escritorios)
    fin_ = escritorios()
    ok("al volver se terminan solos", all(f[0] != antes[i][0] and f[1] == antes[i][1] + 1 and f[2] == "apagado" for i, f in fin_.items() if i != encendido),
       str(sorted((f[1], f[2]) for f in fin_.values())))
    ok("el encendido no se toca", fin_[encendido][:3] == antes[encendido][:3])
    puntos = dict(filas("SELECT escritorio,volumen FROM puntos WHERE tipo='red'"))
    ok("lo usado queda como punto de recuperación", set(puntos) == set(usado) and all(puntos[i] == antes[i][0] for i in usado), str(puntos))
    hasta(lambda: not filas("SELECT 1 FROM sobrantes"), 120, "quedan sobrantes")
    hay = volumenes()
    ok("ni discos huérfanos ni perdidos", hay == usados(), f"sobran {hay - usados()}, faltan {usados() - hay}")

    # Segunda pasada: nada cambia.
    r = api(f"despliegues/{d}/atrasados", {"escritorios": lista})
    ok("la segunda pasada no hace nada", r["hechos"] == 0 and len(r["fallos"]) == 1 and escritorios() == fin_ and volumenes() == hay, str(r))
finally:
    if portal:
        matar()
    quitar()
print("Atrasados con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
