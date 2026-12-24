"""El cierre de curso con discos y libvirt reales: copia de seguridad, un escritorio encendido y el portal muerto a mitad.
Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_cierre.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «cierre» y al acabar la quita entera."""
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO = "cierre", 8099
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
COPIAS = DATOS.with_name(N + "-copias")
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "2048", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
malos, portal, sesiones = 0, None, {}


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, dato, flush=True)


def quitar():
    subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)
    shutil.rmtree(COPIAS, ignore_errors=True)


def arrancar():
    global portal
    portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=(DATOS.parent / f"{N}.log").open("a"))
    hasta(lambda: api("yo", quien=None)[0] == 200, 30, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def api(ruta, datos=None, quien="admin"):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if quien:
        cab["Cookie"] = "vdi_sesion=" + sesiones[quien]
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab), timeout=120) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError:
        return None, None


def bien(ruta, datos=None):
    cod, x = api(ruta, datos)
    assert cod in (200, 201, 202), (ruta, cod, x)
    return x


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
    raise AssertionError(que() if callable(que) else que)


def virsh(*a):
    return subprocess.run(["virsh", *a], env=ENTORNO, check=True, capture_output=True, text=True).stdout


def volumenes():
    return {l.split()[0] for l in virsh("vol-list", "vdi").splitlines() if l.strip().startswith(f"vdi{N}-")}


def estados():
    return dict(filas("SELECT id,estado FROM escritorios"))


def copiar():
    bien("copias", {})
    c = hasta(lambda: (x := bien("copias")) and not x["trabajo"] and x, 600, "la copia no termina")
    return c["ultima"]


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    sesiones["admin"] = ""
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    for u, grupo in (("p0", "A"), ("p1", "A"), ("p2", "A"), ("otra", "B")):
        a.crear_persona(u, u.title(), grupo, "alumno", cifrada="externa$$")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesiones["admin"] = a.abrir_sesion(admin)
    a.db.close()
    arrancar()
    for nombre, grupo in (("Cierra", "general/A"), ("Sigue", "general/B")):
        bien("despliegues", {"nombre": nombre, "para": [{"con": "grupo", "valor": grupo}],
                             "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})
    hasta(lambda: sorted(estados().values()) == ["apagado"] * 4, 180, estados)
    de = {u: (e, uuid, v) for u, e, uuid, v in filas("SELECT p.usuario,e.id,e.uuid,e.volumen FROM escritorios e JOIN personas p ON p.id=e.dueno")}
    despliegue = filas("SELECT id FROM despliegues WHERE nombre='Cierra'")[0][0]
    persona = filas("SELECT id FROM personas WHERE usuario='p0'")[0][0]
    r = bien(f"despliegues/{despliegue}/encender", {"persona": persona})
    assert r == {"hechos": 1, "fallos": []}, r
    hasta(lambda: estados()[de["p0"][0]] == "listo", 360, "no se inicia")

    plan = {"despliegues": True, "grupos": [{"clave": "general/A", "que": "baja", "escritorios": True}]}
    v = bien("cierre", plan)["previa"]
    ok("anuncia tres bajas, tres escritorios, uno encendido y un despliegue", (v["bajas"], v["escritorios"], v["encendidos"], v["despliegues"]) == (3, 3, 1, 1), str(v))
    ok("el espacio anunciado sale de los discos reales", v["bytes"] > 0, str(v["bytes"]))
    cod, x = api("cierre/empezar", {})
    ok("sin copia no empieza", cod == 409, str(x))
    u = copiar()
    print("     copia con uno encendido:", u)
    if u["saltados"]:
        bien(f"escritorios/{de['p0'][0]}/forzar", {})
        u = copiar()
        bien(f"escritorios/{de['p0'][0]}/encender", {})
        hasta(lambda: estados()[de["p0"][0]] == "listo", 360, "no vuelve a iniciarse")
    assert u["ok"] and not u["saltados"], u
    bien(f"copias/{u['copia']}/comprobar", {})
    hasta(lambda: not bien("copias")["trabajo"], 600, "la comprobación no termina")
    x = bien("cierre")["copia"]
    ok("la copia real comprobada vale", x["buena"], str(x))
    ok("el de la copia sigue encendido antes de empezar", virsh("domstate", de["p0"][1]).strip() == "running")

    bien("cierre/empezar", {})
    hilo = threading.Thread(target=api, args=("cierre/seguir", {}))
    hilo.start()
    time.sleep(float(os.environ.get("CORTE", ".05")))
    matar()
    hilo.join()
    hay = volumenes()
    ok("al cortar no falta ningún disco", {v for _, _, v in de.values()} <= hay)
    m = json.loads(filas("SELECT valor FROM ajustes WHERE clave='cierre'")[0][0])["marcha"]
    print("     quedaban por hacer al cortar:", len(m["cola"]), "de", m["total"])

    arrancar()
    for _ in range(20):
        x = bien("cierre")["marcha"]
        if x["fin"]:
            break
        bien("cierre/seguir", {})
    ok("al volver se termina", bool(x["fin"]), str(x))
    tres = {de[u][0] for u in ("p0", "p1", "p2")}
    hasta(lambda: not filas("SELECT 1 FROM despliegues WHERE nombre='Cierra'"), 180, "el despliegue no se va")
    tirados = [o for o, in filas("SELECT objeto FROM papelera WHERE tipo='escritorio'")]
    ok("los tres van a la papelera una sola vez", sorted(tirados) == sorted(tres), str(tirados))
    marcha = virsh("list", "--uuid").split()      # los que nunca se iniciaron no tienen dominio
    ok("ninguno queda en marcha en libvirt", not {de[u][1] for u in ("p0", "p1", "p2")} & set(marcha), str(marcha))
    ok("los discos siguen para recuperarlos", {v for _, _, v in de.values()} <= volumenes())
    activas = dict(filas("SELECT usuario,activa FROM personas"))
    ok("de baja solo el grupo A", activas == dict(activas, p0=0, p1=0, p2=0, otra=1, jefa=1), str(activas))
    ok("el otro grupo no se toca", estados()[de["otra"][0]] == "apagado" and filas("SELECT nombre FROM despliegues") == [("Sigue",)])
    bien(f"papelera/{filas('SELECT id FROM papelera WHERE objeto=?', de['p1'][0])[0][0]}/restaurar", {})
    hasta(lambda: estados()[de["p1"][0]] == "apagado", 120, estados)
    ok("y se puede recuperar de la papelera", True)
finally:
    if portal:
        matar()
    quitar()
print("Cierre de curso con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
