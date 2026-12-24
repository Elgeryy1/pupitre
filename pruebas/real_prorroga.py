"""Prórroga del apagado con libvirt real: se alarga una vez, dos pulsaciones no suman dos, sobrevive a matar el portal y después se para.
Tarda unos quince minutos. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_prorroga.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «pror» y al acabar la quita entera.
El tiempo que llevan encendidos se finge cambiando la base; el aviso y la prórroga se esperan de verdad."""
import asyncio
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

N, PUERTO = "pror", 8098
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
    hasta(lambda: api("yo", cookie=False) is not None, 30, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def api(ruta, datos=None, cookie=True, como=None, codigo=False):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if cookie:
        cab["Cookie"] = "vdi_sesion=" + (como or sesion)
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab), timeout=30) as r:
            return (r.status, json.load(r)) if codigo else json.load(r)
    except urllib.error.HTTPError as e:
        if codigo:
            return e.code, json.load(e)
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
        time.sleep(1)
    raise AssertionError(que)


def estado(i):
    return filas("SELECT estado FROM escritorios WHERE id=?", i)[0][0]


def maquina(i):
    """Lo que dice libvirt, no el portal. Las máquinas son temporales: apagada, ya no está."""
    uuid = filas("SELECT uuid FROM escritorios WHERE id=?", i)[0][0]
    r = subprocess.run(["virsh", "domstate", uuid], env={**ENTORNO, "LC_ALL": "C"}, capture_output=True, text=True)
    return "no está" if "failed to get domain" in r.stderr else r.stdout.strip()


def aviso(i):
    return (api(f"equipos/{i}/aviso") or {}).get("apaga")


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    quien = a.crear_persona("p0", "Persona 0", "A", "alumno", cifrada="externa$$")[0]
    otra = a.crear_persona("p1", "Persona 1", "B", "alumno", cifrada="externa$$")[0]
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesion, suya, ajena = a.abrir_sesion(admin), a.abrir_sesion(quien), a.abrir_sesion(otra)
    a.db.close()
    arrancar()
    d = api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})["id"]
    i = filas("SELECT id FROM escritorios")[0][0]
    hasta(lambda: estado(i) == "apagado", 180, "no se crea")
    api(f"despliegues/{d}/encender", {})
    hasta(lambda: estado(i) == "listo", 400, "no se inicia")
    api("apagado/regla", {"categoria": "general", "ambito": "rol", "clave": "alumno", "tras": 10, "inactivo": None, "prorroga": 10, "veces": 1})
    filas("UPDATE escritorios SET encendido=?", time.time() - 3600)
    filas("UPDATE apagado_cambio SET cuando=0")
    antes = hasta(lambda: aviso(i), 40, "no avisa")
    x = api(f"equipos/{i}/aviso", como=suya)
    ok("su dueño tiene el botón", x["boton"] == "Seguir 10 minutos más" and x["motivo"] is None, str(x))
    ok("otra persona no puede", api(f"equipos/{i}/seguir", {}, como=ajena, codigo=True)[0] == 404)
    filas("INSERT INTO horarios(nombre,ambito,objeto,persona,dias,apagar,creado) VALUES('Cierre','escritorio',?,?,'0123456',?,0)",
          i, admin, time.strftime("%H:%M", time.localtime(antes + 240)))
    c, r = api(f"equipos/{i}/seguir", {"apaga": antes}, como=suya, codigo=True)
    ok("por encima de un horario no, y dice cuál", c == 409 and "«Cierre»" in r["error"], str((c, r)))
    filas("DELETE FROM horarios")
    for _ in range(2):
        api(f"equipos/{i}/seguir", {"apaga": antes}, como=suya)
    ok("dos pulsaciones suman diez minutos, no veinte", filas("SELECT prorroga FROM escritorios") == [(int(antes + 600),)]
       and filas("SELECT veces FROM apagado_prorrogadas") == [(1,)])
    matar()
    time.sleep(3)
    ok("con el portal muerto sigue en marcha", maquina(i) == "running")
    arrancar()
    ok("la prórroga sigue al volver", filas("SELECT prorroga FROM escritorios") == [(int(antes + 600),)])
    time.sleep(max(0, antes + 45 - time.time()))
    ok("pasada la hora de antes no se ha parado", estado(i) == "listo" and maquina(i) == "running")
    despues = hasta(lambda: aviso(i), 400, "no vuelve a avisar")
    x = api(f"equipos/{i}/aviso", como=suya)
    ok("avisa otra vez y ya no quedan", abs(despues - (antes + 600)) < 30 and x["boton"] is None and "1 vez" in x["motivo"], str(x))
    ok("pedirla otra vez se niega", api(f"equipos/{i}/seguir", {"apaga": despues}, como=suya, codigo=True)[0] == 409)
    hasta(lambda: estado(i) == "apagado", 420, "no se para")
    ok("se para a la hora nueva", time.time() >= despues - 2 and maquina(i) in ("no está", "shut off"), maquina(i))
finally:
    if portal:
        matar()
    quitar()
print("Prórroga del apagado con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
