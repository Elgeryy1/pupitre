"""Sucesos en directo con máquinas y libvirt reales: se miden desde dentro el corte, el retraso, el disco que falla y la vuelta a la
normalidad, también matando el portal a mitad. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_sucesos.py

El «conmutador» tiene que estar junto al programa. Arranca su propio portal (el de Rust, de depuración) como la instancia «sucesos»
y al acabar la quita entera. Dos escritorios de 1024 MB."""
import json
import os
import pathlib
import re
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
from vdi.motor import Motor

N, PUERTO = "sucesos", 8098
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "2304", "VDI_PRUEBA_MEMORIA": "8192", "LIBVIRT_DEFAULT_URI": "qemu:///system"}
m, malos, portal, sesion = Motor("vdi" + N), 0, None, None
CLASE = {"tipo": "grupo", "valor": "general/A"}


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, dato, flush=True)


def quitar():
    subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)


def arrancar():
    global portal
    portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=(DATOS.parent / f"{N}.log").open("a"))
    hasta(lambda: api("yo", quien=None) is not None, 60, "el portal no arranca")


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
    raise AssertionError((que, filas("SELECT escritorio,tipo,fase,aviso FROM sucesos") if DATOS.exists() else ""))


def vm(e, orden, espera=40):
    r = m.orden(uuid[e], "/bin/bash", ["-c", orden], espera)
    return r[1].decode(errors="replace").strip() if r else ""


def ping(n=10):
    """Desde la primera máquina a la segunda: (perdidas de cada cien, ida y vuelta media en ms)."""
    s = vm("a", f"ping -n -q -c{n} -i0.3 -W3 {ip['b']} 2>&1")
    perdidas = re.search(r"(\d+(?:\.\d+)?)% packet loss|(\d+(?:\.\d+)?)% de paquetes perdidos", s)
    medio = re.search(r"= [\d.]+/([\d.]+)/", s)
    return (float(next(x for x in perdidas.groups() if x)) if perdidas else 100.0, float(medio[1]) if medio else None)


def lanzar(tipo, quien=("b",), **x):
    r = api("sucesos", {"ambito": CLASE, "tipo": tipo, "escritorios": [ids[q] for q in quien], **x})
    assert r["hechos"] == len(quien), r
    return r["lote"]


def fases(lote):
    return sorted({f for f, in filas("SELECT fase FROM sucesos WHERE lote=?", lote)})


def deshacer(lote):
    api(f"sucesos/{lote}/deshacer", {})


DISCO = "lsblk -d -n -o NAME,SIZE | awk '$2==\"64M\"{print $1}'"


def disco(e):
    return vm(e, DISCO)


def raiz_sana(e):
    return vm(e, "findmnt -n -o OPTIONS /; dd if=/dev/urandom of=/var/tmp/prueba bs=1M count=8 oflag=direct 2>/dev/null && echo escribe").split()


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
vivo = threading.Event()
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    docente = a.crear_persona("marta", "Marta", "", "docente", cifrada="externa$$")[0]
    a.hacer("INSERT INTO docencia VALUES(?,'A')", docente)
    for n in range(2):
        a.crear_persona(f"p{n}", f"Persona {n}", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesion = a.abrir_sesion(docente)
    a.db.close()
    arrancar()

    def presente():
        """Quien da clase tiene Pupitre abierto."""
        while not vivo.wait(5):
            try:
                api("estado")
            except Exception:
                pass
    threading.Thread(target=presente, daemon=True).start()

    api("despliegues", {"nombre": "Sucesos", "para": [{"con": "grupo", "valor": "general/A"}],
                        "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]})
    hasta(lambda: [f[0] for f in filas("SELECT estado FROM escritorios")] == ["apagado"] * 2, 120, "no se crean")
    ids = dict(zip("ab", (f[0] for f in filas("SELECT id FROM escritorios ORDER BY dueno"))))
    uuid = {k: filas("SELECT uuid FROM escritorios WHERE id=?", v)[0][0] for k, v in ids.items()}
    red = api("redes", {"nombre": "Sucesos", "grupo": "A", "rango": "192.168.10.0/24"})["id"]
    api(f"redes/{red}/conectar", {"escritorios": list(ids.values())})
    for i in ids.values():
        api(f"escritorios/{i}/encender", {})
    hasta(lambda: [f[0] for f in filas("SELECT estado FROM escritorios")] == ["listo"] * 2, 600, "no se inician")
    ip = {k: hasta(lambda k=k: vm(k, "ip -4 -o addr | awk '/192.168.10/{print $4}'").split("/")[0], 90, "sin dirección") for k in "ab"}
    hasta(lambda: ping(2)[0] == 0, 60, "no se ven")
    antes = ping()
    ok("antes de nada se ven", antes[0] == 0, f"{antes[0]} % perdido, {antes[1]} ms")

    lote = lanzar("cable")
    hasta(lambda: ping(2)[0] == 100, 15, "no corta")
    r = ping(5)
    ok("cable cortado: no llega nada", r[0] == 100, f"{r[0]} %")
    ok("  la tarjeta sigue con su enlace y el disco del sistema, sano", "UP" in vm("b", "ip -br link | grep -v lo") and "escribe" in raiz_sana("b"))
    deshacer(lote)
    t = time.time()
    hasta(lambda: ping(1)[0] == 0, 15, "no vuelve")
    r = ping()
    ok("al deshacer vuelve", r[0] == 0, f"{time.time() - t:.1f} s; {r[0]} %, {r[1]} ms")

    lote = lanzar("lenta", retardo=300, perdida=0)
    time.sleep(1.5)
    r = ping()
    ok("red lenta: 300 ms en cada sentido son unos 600 ms de ida y vuelta", r[0] == 0 and 590 < r[1] < 750, f"{r[0]} %, {r[1]} ms")
    deshacer(lote)
    time.sleep(1.5)
    r = ping()
    ok("sin el retraso", r[0] == 0 and r[1] < antes[1] + 20, f"{r[1]} ms")

    lote = lanzar("lenta", retardo=0, perdida=30)
    time.sleep(1.5)
    r = ping(100)
    ok("pérdida del 30 % (en los dos sentidos se pierde la mitad de los pings)", 35 < r[0] < 66, f"{r[0]} % en 100 pings")
    deshacer(lote)
    time.sleep(1.5)
    r = ping(20)
    ok("sin pérdida", r[0] == 0, f"{r[0]} %")

    ok("sin disco de 64 MB antes", disco("b") == "")
    lote = lanzar("disco")
    hasta(lambda: fases(lote) == ["puesto"] and disco("b"), 40, "no aparece el disco")
    d = disco("b")
    salida = vm("b", f"dd if=/dev/{d} of=/dev/null bs=4k count=1 iflag=direct 2>&1; dd if=/dev/zero of=/dev/{d} bs=4k count=1 oflag=direct 2>&1; dmesg | grep -c 'I/O error, dev {d}'")
    ok("el disco da errores al leer y al escribir", salida.count("rror") >= 2 and int(salida.split()[-1]) > 0, f"/dev/{d}, {salida.split()[-1]} errores en dmesg")
    ok("  el disco del sistema sigue sano y la red, igual", "escribe" in raiz_sana("b") and ping(3)[0] == 0)
    ok("  al otro no le aparece", disco("a") == "")
    deshacer(lote)
    hasta(lambda: fases(lote) == ["fin"] and not disco("b"), 40, "no se quita el disco")
    ok("al deshacer desaparece el disco", disco("b") == "")

    lote = lanzar("cable", en=1, minutos=1)
    ok("preparado para dentro de un minuto: aún nada", ping(3)[0] == 0 and fases(lote) == ["preparado"])
    hasta(lambda: fases(lote) == ["puesto"], 90, "no empieza")
    hasta(lambda: ping(2)[0] == 100, 10, "no corta")
    t = time.time()
    hasta(lambda: fases(lote) == ["fin"], 90, "no acaba")
    hasta(lambda: ping(1)[0] == 0, 10, "no vuelve")
    ok("empieza a su hora y termina solo", True, f"duró {time.time() - t:.0f} s y vuelve a haber red")

    cable, roto = lanzar("cable"), lanzar("disco")
    lenta = lanzar("lenta", quien=("a",), retardo=500, perdida=0)
    hasta(lambda: fases(roto) == ["puesto"] and disco("b") and ping(2)[0] == 100, 40, "no se ponen")
    matar()
    ok("el portal muere con cable, red lenta y disco puestos", disco("b") != "")
    time.sleep(3)
    t = time.time()
    arrancar()
    hasta(lambda: ping(1)[0] == 0, 60, "sin red tras reiniciar")
    vuelta = time.time() - t
    r = ping()
    ok("al volver el portal nadie se queda sin red ni con retraso", r[0] == 0 and r[1] < antes[1] + 20, f"a los {vuelta:.1f} s; {r[0]} %, {r[1]} ms")
    hasta(lambda: not disco("b") and fases(roto) == ["fin"], 40, "sigue el disco")
    ok("y el disco que falla se quita", disco("b") == "" and fases(cable) == fases(lenta) == ["fin"])

    cable = lanzar("cable")
    api(f"escritorios/{ids['b']}/forzar", {})
    hasta(lambda: fases(cable) == ["fin"], 20, "no acaba al pararse")
    ok("al pararse el escritorio se acaba", True, filas("SELECT aviso FROM sucesos WHERE lote=?", cable)[0][0])
finally:
    vivo.set()
    if portal:
        matar()
    quitar()
print("Sucesos con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
