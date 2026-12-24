"""El almacén de paquetes con varios escritorios reales instalando lo mismo a la vez. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_paquetes.py [paquete]

Arranca su propio portal (el de Rust, de depuración) como la instancia «paque» y al acabar la quita entera.
Mide lo que entra por la tarjeta que sale a internet y el tiempo, sin almacén, con él vacío y con él lleno."""
import base64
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

N, PUERTO, PUESTOS = "paque", 8097, 3
PAQUETE = sys.argv[1] if len(sys.argv) > 1 else "inkscape"
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
FUERA = os.environ.get("TARJETA") or subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout.split("dev ")[1].split()[0]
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


def api(ruta, datos=None, quien="jefa"):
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
        time.sleep(1)
    raise AssertionError(que)


def agente(dominio, orden):
    r = subprocess.run(["virsh", "qemu-agent-command", dominio, json.dumps(orden)], env=ENTORNO, capture_output=True, text=True)
    return json.loads(r.stdout)["return"] if not r.returncode else None


def lanzar(dominio, guion):
    return agente(dominio, {"execute": "guest-exec", "arguments": {"path": "/bin/sh", "input-data": base64.b64encode(guion.encode()).decode(), "capture-output": True}})["pid"]


def recoger(dominio, pid, s=900):
    r = hasta(lambda: (x := agente(dominio, {"execute": "guest-exec-status", "arguments": {"pid": pid}})) and x["exited"] and x, s, "la orden no acaba")
    return r.get("exitcode"), (base64.b64decode(r.get("out-data", "")) + base64.b64decode(r.get("err-data", ""))).decode(errors="replace")


def en(dominio, guion, s=900):
    return recoger(dominio, lanzar(dominio, guion), s)


def entrado():
    return int(pathlib.Path(f"/sys/class/net/{FUERA}/statistics/rx_bytes").read_text())


INSTALA = f"""set -e
export DEBIAN_FRONTEND=noninteractive
rm -rf /var/lib/apt/lists/*; apt-get clean
apt-get -q update
apt-get -q -y --no-install-recommends --download-only install {PAQUETE}
"""


def vuelta(dominios, nombre):
    """Todos a la vez: actualizar las listas y bajar el paquete con lo que necesita."""
    antes, t = entrado(), time.time()
    pids = [(d, lanzar(d, INSTALA)) for d in dominios]
    res = [recoger(d, p) for d, p in pids]
    t, mb = time.time() - t, (entrado() - antes) / 1e6
    ok(f"{nombre}: acaban los {len(dominios)}", all(c == 0 for c, _ in res), "" if all(c == 0 for c, _ in res) else str([x[1][-600:] for x in res if x[0]]))
    print(f"CIFRAS {nombre}: {mb:.1f} MB de internet, {t:.1f} s", flush=True)
    return mb, t


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    sesiones["jefa"] = ""
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    jefa = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    docente = a.crear_persona("marta", "Marta", "", "docente", cifrada="externa$$")[0]
    a.hacer("INSERT INTO docencia VALUES(?,'A')", docente)
    for n in range(PUESTOS):
        a.crear_persona(f"p{n}", f"Persona {n}", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesiones = {"jefa": a.abrir_sesion(jefa), "marta": a.abrir_sesion(docente)}
    a.db.close()
    arrancar()
    d = api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}]}, quien="marta")["id"]
    hasta(lambda: [e["estado"] for e in api("estado", quien="marta")["escritorios"]].count("apagado") == PUESTOS, 240, "no se crean")
    r = api(f"despliegues/{d}/encender", {}, quien="marta")
    ok("se inician los puestos", r["hechos"] == PUESTOS, str(r))
    dominios = hasta(lambda: (x := [n for n in subprocess.run(["virsh", "list", "--name"], env=ENTORNO, capture_output=True, text=True).stdout.split() if n.startswith(f"vdi{N}-")]) and len(x) == PUESTOS and x, 240, "no están")
    for x in dominios:
        hasta(lambda: agente(x, {"execute": "guest-ping"}) is not None, 300, "el agente no contesta")
    for x in dominios:
        hasta(lambda: en(x, "getent hosts deb.debian.org", 60)[0] == 0, 240, "sin red")
    print(en(dominios[0], "cat /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null")[1][:600])

    sin = vuelta(dominios, "sin almacén")
    api("almacen-paquetes", {"activo": True, "tope_gb": 5, "sitios": ["deb.debian.org", "security.debian.org"]})
    hasta(lambda: api("almacen-paquetes")["abierta"], 60, "no abre la puerta")
    for x in dominios:
        hasta(lambda: en(x, "test -x /usr/local/lib/pupitre-almacen", 60)[0] == 0, 90, "no se le pone")
    for x in dominios:
        hasta(lambda: "https://" not in en(x, "cat /etc/apt/mirrors/*.list", 60)[1], 60, "siguen por https")
    c, s = en(dominios[0], "/usr/local/lib/pupitre-almacen http://deb.debian.org/debian/ ; /usr/local/lib/pupitre-almacen http://ejemplo.org/")
    ok("apt usa el almacén solo para la lista", s.split() == ["http://10.77.0.1:3142", "DIRECT"], repr(s))
    c, s = en(dominios[0], "timeout 8 bash -c 'exec 3<>/dev/tcp/10.77.0.1/8097' && echo ABIERTO; true")
    ok("el hueco del filtro no abre el portal", "ABIERTO" not in s, repr(s))
    c, s = en(dominios[0], "timeout 20 bash -c 'exec 3<>/dev/tcp/10.77.0.1/3142; printf \"GET http://10.77.0.1:8097/api/yo HTTP/1.1\\r\\nHost: x\\r\\nConnection: close\\r\\n\\r\\n\" >&3; head -1 <&3'")
    ok("ni se llega a él a través del almacén", " 403 " in s, repr(s))

    frio = vuelta(dominios, "almacén vacío")
    r = api("almacen-paquetes")
    print(f"ALMACÉN tras la primera: {r['archivos']} archivos, {r['ocupado'] / 1e6:.1f} MB guardados, {r['de_fuera'] / 1e6:.1f} MB de internet, {r['servidos'] / 1e6:.1f} MB entregados")
    ok("guarda los paquetes", r["archivos"] > 0 and r["servidos"] > 2 * r["de_fuera"], str(r["archivos"]))
    lleno = vuelta(dominios, "almacén lleno")
    ok("con almacén entra de internet menos de la mitad", frio[0] < sin[0] / 2 and lleno[0] < sin[0] / 4, f"{sin[0]:.0f} / {frio[0]:.0f} / {lleno[0]:.0f} MB")

    c, s = en(dominios[0], f"DEBIAN_FRONTEND=noninteractive apt-get -q -y --no-install-recommends install {PAQUETE} 2>&1 | tail -5; dpkg -s {PAQUETE} | grep Status")
    ok("y se instala, con las firmas de siempre", "install ok installed" in s, s[-300:])

    # El portal cae: la siguiente instalación va directa.
    matar()
    c, s = en(dominios[1], INSTALA)
    ok("con el almacén caído baja de internet", c == 0, s[-300:])
    arrancar()
    api("almacen-paquetes", {"activo": False, "tope_gb": 5, "sitios": ["deb.debian.org"]})
    hasta(lambda: not api("almacen-paquetes")["abierta"], 60, "no cierra")
    for x in dominios:
        c, s = en(x, "timeout 8 bash -c 'exec 3<>/dev/tcp/10.77.0.1/3142' && echo ABIERTO; true")
        ok("al apagarlo se cierra el hueco", "ABIERTO" not in s)
        hasta(lambda: en(x, "grep -l https://deb.debian.org/ /etc/apt/mirrors/*.list | wc -l; ls /usr/local/lib/pupitre-almacen 2>/dev/null", 60)[1].split() == ["2"], 60, "no vuelve como estaba")
    ok("los escritorios quedan como estaban", True)
    reglas = subprocess.run(f"virsh nwfilter-list | awk '$2 ~ /^vdi{N}-/{{print $2}}' | xargs -rn1 virsh nwfilter-dumpxml", shell=True, env=ENTORNO, capture_output=True, text=True).stdout
    ok("y sale del filtro", "3142" not in reglas and "priority='200'" in reglas)
finally:
    if portal:
        matar()
    quitar()
print("Almacén de paquetes con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
