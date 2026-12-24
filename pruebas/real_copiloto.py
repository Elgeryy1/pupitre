"""Conductor y copiloto con un escritorio real y dos navegadores a la vez. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv-pruebas/bin/python pruebas/real_copiloto.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «copi» y al acabar la quita entera.
Lo que se teclea se comprueba dentro del escritorio, leyendo sus teclados con el agente."""
import base64
import json
import os
import pathlib
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import expect, sync_playwright

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO = "copi", 8099
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
TECLAS = {"KeyQ": 16, "KeyW": 17, "KeyE": 18, "KeyR": 19}
malos, portal, sesiones = 0, None, {}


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
        cab["Cookie"] = "vdi_sesion=" + sesiones[quien]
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
        time.sleep(.5)
    raise AssertionError(que)


def agente(dominio, orden):
    r = subprocess.run(["virsh", "qemu-agent-command", dominio, json.dumps(orden)], env=ENTORNO, capture_output=True, text=True)
    return json.loads(r.stdout)["return"] if not r.returncode else None


def dentro(dominio, guion):
    """El guion va por la entrada estándar; devuelve el PID para recoger la salida después."""
    return agente(dominio, {"execute": "guest-exec", "arguments": {"path": "/bin/sh", "input-data": base64.b64encode(guion.encode()).decode(), "capture-output": True}})["pid"]


def salida(dominio, pid):
    r = hasta(lambda: (x := agente(dominio, {"execute": "guest-exec-status", "arguments": {"pid": pid}})) and x["exited"] and x, 40, "la orden no acaba")
    return base64.b64decode(r.get("out-data", ""))


def pulsadas(dominio, hacer):
    """Las teclas que llegan al escritorio mientras se hace algo en los navegadores."""
    pid = dentro(dominio, "d=$(mktemp -d); for f in /dev/input/event*; do timeout 6 cat $f >$d/${f##*/} & done; wait; cat $d/* | base64; rm -r $d\n")
    time.sleep(1.5)
    hacer()
    b = base64.b64decode(salida(dominio, pid))
    return {c for _, _, t, c, v in (struct.unpack_from("qqHHi", b, i) for i in range(0, len(b) - 23, 24)) if t == 1 and v == 1}


def teclear(pagina, *teclas):
    pagina.locator("#pantalla canvas").focus()
    for t in teclas:
        pagina.keyboard.press(t)
        time.sleep(.3)


def llegan(dominio, pares):
    """pares: (página, tecla). Devuelve las que han llegado."""
    v = pulsadas(dominio, lambda: [teclear(p, t) for p, t in pares])
    return {t for t, c in TECLAS.items() if c in v}


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    sesiones["docente"] = ""
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")      # sin administración, «/» es el primer acceso
    docente = a.crear_persona("marta", "Marta", "", "docente", cifrada="externa$$")[0]
    a.hacer("INSERT INTO docencia VALUES(?,'A')", docente)
    gente = {n: a.crear_persona(n, n.title(), "A", "alumno", cifrada="externa$$")[0] for n in ("ana", "beto")}
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesiones = {n: a.abrir_sesion(i) for n, i in [("docente", docente), *gente.items()]}
    a.db.close()
    arrancar()
    d = api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{"plantilla": "debian13xfce", "ram": 1536, "cpu": 2, "red": "aislada"}]})["id"]
    mio = hasta(lambda: next((e for e in api("estado", quien="ana")["escritorios"] if e["estado"] == "apagado"), None), 180, "no se crea")["id"]
    api(f"despliegues/{d}/copiloto", {"permitir": True})
    api(f"escritorios/{mio}/encender", {}, quien="ana")
    hasta(lambda: next(e for e in api("estado", quien="ana")["escritorios"] if e["id"] == mio)["estado"] == "listo", 420, "no se inicia")
    dominio = next(x for x in subprocess.run(["virsh", "list", "--name"], env=ENTORNO, capture_output=True, text=True).stdout.split() if x.startswith(f"vdi{N}-"))
    hasta(lambda: agente(dominio, {"execute": "guest-ping"}) is not None, 240, "el agente no contesta")

    with sync_playwright() as pw:
        nav = pw.chromium.launch()
        paginas = {}
        for quien in ("ana", "beto"):
            c = nav.new_context(viewport={"width": 1280, "height": 800})
            c.add_cookies([{"name": "vdi_sesion", "value": sesiones[quien], "url": URL}])
            paginas[quien] = c.new_page()
        ana, beto = paginas["ana"], paginas["beto"]
        ana.goto(f"{URL}/consola?id={mio}")
        expect(ana.locator("#estado")).to_have_text("Conectado", timeout=30000)
        ok("sin invitación, la otra persona no lo ve", not any(e["id"] == mio for e in api("estado", quien="beto")["escritorios"]))
        ana.get_by_role("button", name="Copiloto").click()
        ana.get_by_role("dialog", name="Invitar a un copiloto").get_by_role("button", name="Invitar").click()
        beto.goto(URL + "/")
        beto.get_by_role("button", name="Aceptar").click()
        expect(beto.get_by_text("Teclea Ana")).to_be_visible(timeout=30000)
        expect(beto.locator("#pantalla canvas")).to_be_visible(timeout=30000)
        time.sleep(3)

        v = llegan(dominio, [(beto, "KeyQ"), (ana, "KeyW")])
        ok("antes de ceder solo teclea la dueña", v == {"KeyW"}, str(v))
        beto.get_by_role("button", name="Pedir teclado").click()
        ana.get_by_role("button", name="Ceder teclado").click()
        expect(beto.get_by_text("Tienes el teclado")).to_be_visible()
        time.sleep(1)
        v = llegan(dominio, [(beto, "KeyE"), (ana, "KeyR")])
        ok("al ceder solo teclea el copiloto", v == {"KeyE"}, str(v))
        ana.get_by_role("button", name="Recuperar teclado").click()
        expect(ana.get_by_text("Tienes el teclado")).to_be_visible()
        time.sleep(1)
        v = llegan(dominio, [(beto, "KeyQ"), (ana, "KeyR")])
        ok("la dueña lo recupera en un clic", v == {"KeyR"}, str(v))
        ana.get_by_role("button", name="Cortar").click()
        expect(beto.get_by_text("Ya no estás de copiloto")).to_be_visible(timeout=20000)
        ok("al cortar, la pantalla se cierra", beto.locator("#pantalla canvas").count() == 0)
        v = llegan(dominio, [(ana, "KeyW")])
        ok("la dueña sigue dentro", v == {"KeyW"}, str(v))
        nav.close()
finally:
    if portal:
        matar()
    quitar()
print("Copiloto con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
