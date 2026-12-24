"""Reglas de apagado con libvirt real: se para lo que toca y no lo que está en uso o reservado, también tras matar el portal.
Tarda unos doce minutos. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_apagado_reglas.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «apag» y al acabar la quita entera.
El tiempo que llevan encendidos se finge cambiando la base; los cinco minutos del aviso se esperan de verdad."""
import asyncio
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import aiohttp

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO = "apag", 8097
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
malos, portal, sesion, abierta = 0, None, None, threading.Event()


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


def api(ruta, datos=None, cookie=True):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if cookie:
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
        time.sleep(1)
    raise AssertionError(que)


def estado(i):
    return filas("SELECT estado FROM escritorios WHERE id=?", i)[0][0]


def maquina(i):
    """Lo que dice libvirt, no el portal. Las máquinas son temporales: apagada, ya no está."""
    uuid = filas("SELECT uuid FROM escritorios WHERE id=?", i)[0][0]
    r = subprocess.run(["virsh", "domstate", uuid], env={**ENTORNO, "LC_ALL": "C"}, capture_output=True, text=True)
    return "no está" if "failed to get domain" in r.stderr else r.stdout.strip()


def pantalla(i, cerrar):
    """Una consola abierta de verdad hasta que se diga."""
    async def una():
        async with aiohttp.ClientSession() as s, s.ws_connect(f"{URL}/api/escritorios/{i}/pantalla", protocols=("binary",),
                                                             headers={"Origin": URL, "Cookie": "vdi_sesion=" + sesion}) as ws:
            abierta.set()
            while not cerrar.is_set() and not ws.closed:
                try:
                    await ws.receive(timeout=1)
                except asyncio.TimeoutError:
                    pass
    try:
        asyncio.run(una())
    except Exception as e:
        print("     pantalla:", type(e).__name__, flush=True)


def aviso(i):
    return (api(f"equipos/{i}/aviso") or {}).get("apaga")


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
cerrar = threading.Event()
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    for n in range(3):
        a.crear_persona(f"p{n}", f"Persona {n}", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesion = a.abrir_sesion(admin)
    a.db.close()
    arrancar()
    d = api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})["id"]
    ids = [i for i, in filas("SELECT id FROM escritorios ORDER BY dueno")]
    hasta(lambda: [estado(i) for i in ids] == ["apagado"] * 3, 120, "no se crean")
    api(f"despliegues/{d}/encender", {})
    hasta(lambda: [estado(i) for i in ids] == ["listo"] * 3, 400, "no se inician")
    suelto, usado, reservado = ids
    ahora = time.time()
    filas("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','memoria','R',?,'general','escritorio',?,1024,?,?,1,?)",
          admin, reservado, ahora - 60, ahora + 3600, ahora)
    hilo = threading.Thread(target=pantalla, args=(usado, cerrar), daemon=True)
    hilo.start()
    ok("la consola de uno queda abierta", abierta.wait(20))

    filas("UPDATE escritorios SET encendido=?", time.time() - 3600)
    api("apagado/regla", {"categoria": "general", "ambito": "grupo", "clave": "A", "tras": 10, "inactivo": None})
    x = api(f"equipos/{suelto}/apagado")
    ok("dice la regla y de dónde viene", x["tras"] == {"minutos": 10, "de": "regla del grupo A"} and x["exento"] is None, str(x))
    ok("dice que el reservado no se para", api(f"equipos/{reservado}/apagado")["exento"] == "Tiene una reserva ahora.")
    time.sleep(25)
    ok("recién puesta la regla no hay ni aviso", not any(aviso(i) for i in ids) and all(maquina(i) == "running" for i in ids))

    filas("UPDATE apagado_cambio SET cuando=0")
    hasta(lambda: aviso(suelto), 30, "no avisa")
    ok("pasado el margen avisa solo al que no se usa ni está reservado",
       240 < aviso(suelto) - time.time() <= 300 and not aviso(usado) and not aviso(reservado))

    matar()
    time.sleep(3)
    ok("con el portal muerto siguen los tres", all(maquina(i) == "running" for i in ids))
    cerrar.set()
    hilo.join(10)
    cerrar, abierta = threading.Event(), threading.Event()
    arrancar()
    vuelta = time.time()
    hilo = threading.Thread(target=pantalla, args=(usado, cerrar), daemon=True)
    hilo.start()
    ok("la consola vuelve a abrirse", abierta.wait(20))
    fin = hasta(lambda: aviso(suelto), 30, "tras volver no avisa")
    ok("al volver avisa otra vez antes de parar", fin - vuelta >= 295 and maquina(suelto) == "running", f"{fin - vuelta:.0f} s")
    hasta(lambda: estado(suelto) == "apagado", 380, "no se para")
    antes, dice = time.time() - fin, maquina(suelto)
    nota = filas("SELECT que FROM registro WHERE quien='portal' AND que LIKE 'Para %tiempo máximo'")
    ok("se para pasado el aviso", antes >= -2 and dice in ("no está", "shut off") and len(nota) == 1, f"{antes:.1f} s, libvirt «{dice}», {nota}")
    time.sleep(15)
    ok("el que está en uso sigue", estado(usado) == "listo" and maquina(usado) == "running" and not aviso(usado))
    ok("el reservado sigue", estado(reservado) == "listo" and maquina(reservado) == "running" and not aviso(reservado))
    cerrar.set()
    hilo.join(10)
    hasta(lambda: aviso(usado), 100, "al dejar de usarlo no avisa")
    ok("al cerrar la consola, avisa y aún no para", aviso(usado) - time.time() > 240 and maquina(usado) == "running")
finally:
    cerrar.set()
    if portal:
        matar()
    quitar()
print("Reglas de apagado con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
