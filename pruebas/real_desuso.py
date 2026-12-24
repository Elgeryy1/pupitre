"""Lo que nadie usa, con libvirt real: se avisa, «Lo sigo necesitando» salva, lo demás va a la papelera sin perder su disco,
un corte no deja nada a medias y lo recuperado vuelve a arrancar. Unos cinco minutos. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_desuso.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «pdes» y al acabar la quita entera.
Los días sin uso y el plazo del aviso se fingen cambiando la base."""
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

N, PUERTO = "pdes", 8099
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_PRISA": "1", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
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


def disco(i):
    v = filas("SELECT volumen FROM escritorios WHERE id=?", i)[0][0]
    return subprocess.run(["virsh", "vol-info", "--pool", "vdi", v], env=ENTORNO, capture_output=True).returncode == 0


def avisados():
    return {x for x, in filas("SELECT escritorio FROM desuso_avisos")}


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    quien = a.crear_persona("p0", "Persona 0", "A", "alumno", cifrada="externa$$")[0]
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesion, suya = a.abrir_sesion(admin), a.abrir_sesion(quien)
    a.db.close()
    arrancar()
    ids = []
    for n in ("Viejo", "Lo quiero", "En marcha"):
        i = api("escritorios", {"nombre": n, "dueno": quien, "plantilla": "debian13xfce", "ram": 1024, "cpu": 1,
                                "red": "aislada", "encender": False})["id"]
        hasta(lambda: estado(i) == "apagado", 180, "no se crea")
        ids.append(i)
    viejo, quiero, marcha = ids
    api(f"escritorios/{marcha}/encender", {})
    hasta(lambda: estado(marcha) == "listo", 400, "no se inicia")
    hace = time.time() - 40 * 86400
    filas("UPDATE escritorios SET creado=?,visto=? WHERE id<>?", hace, hace, marcha)
    filas("DELETE FROM desuso_usos WHERE escritorio<>?", marcha)
    time.sleep(3)
    ok("apagada de fábrica no avisa", avisados() == set())
    x = api("desuso")
    ok("administración ve los parados y lo que ocupan", {e["id"] for e in x["lista"]} == {viejo, quiero}
       and all(e["ocupa"] > 0 for e in x["lista"]), str([(e["nombre"], e["ocupa"]) for e in x["lista"]]))
    api("desuso", {"activo": True, "dias": 30, "aviso": 7, "tope": 5})
    hasta(lambda: avisados() == {viejo, quiero}, 30, "no avisa")
    ok("avisa a los dos parados y no al que está en marcha", avisados() == {viejo, quiero})
    api(f"equipos/{quiero}/necesito", {}, como=suya)
    ok("«Lo sigo necesitando» retira el aviso", avisados() == {viejo})
    matar()
    filas("UPDATE desuso_avisos SET fecha=?", time.time() - 60)
    filas("UPDATE desuso SET pasada=0")
    arrancar()
    hasta(lambda: estado(viejo) == "papelera", 30, "no va a la papelera")
    matar()
    arrancar()
    ok("pasada la fecha, a la papelera con su disco entero", estado(viejo) == "papelera" and disco(viejo) and maquina(viejo) == "no está")
    ok("los demás siguen", estado(quiero) == "apagado" and estado(marcha) == "listo" and maquina(marcha) == "running")
    p = api("papelera", como=suya)
    ok("su dueño lo ve y no caduca", len(p) == 1 and p[0]["caduca"] >= 4e9 and not p[0]["borrando"], str(p))
    api(f"papelera/{p[0]["id"]}/restaurar", {}, como=suya)
    api(f"escritorios/{marcha}/forzar", {})
    hasta(lambda: estado(marcha) == "apagado", 60, "no se para")
    api(f"escritorios/{viejo}/encender", {}, como=suya)
    hasta(lambda: estado(viejo) == "listo", 400, "lo recuperado no arranca")
    ok("lo recuperado arranca", maquina(viejo) == "running")
finally:
    if portal:
        matar()
    quitar()
print("Lo que nadie usa con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
