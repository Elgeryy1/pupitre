"""Redes del centro con libvirt real: aisladas, puente y VLAN. Solo en una máquina virtual desechable: crea puentes con sudo.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_redes_centro.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «centro» y al acabar la quita, con sus puentes."""
import base64
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

N, PUERTO = "centro", 8098
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": "8192", "LIBVIRT_DEFAULT_URI": "qemu:///system"}
SERVIDOR = "10.55.0.1"  # la dirección del «servidor» en el puente de la prueba
malos, portal, sesiones = 0, None, {}


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, dato, flush=True)


def orden(*x, falla=False):
    r = subprocess.run(x, env=ENTORNO, capture_output=True, text=True)
    assert falla or r.returncode == 0, (x, r.stderr)
    return r.stdout


def puentes(quitar=False):
    for p in ("pruebared", "pruebavlan"):
        orden("sudo", "ip", "link", "del", p, falla=True)
    if quitar:
        return
    orden("sudo", "ip", "link", "add", "pruebared", "type", "bridge")
    orden("sudo", "ip", "addr", "add", SERVIDOR + "/24", "dev", "pruebared")
    orden("sudo", "ip", "link", "add", "pruebavlan", "type", "bridge", "vlan_filtering", "1")
    for p in ("pruebared", "pruebavlan"):
        orden("sudo", "ip", "link", "set", p, "up")


def quitar():
    subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)


def arrancar():
    global portal
    portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=(DATOS.parent / f"{N}.log").open("a"))
    hasta(lambda: api("yo", quien=None) is not None, 30, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def api(ruta, datos=None, quien="admin", metodo=None, cod=None):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if quien:
        cab["Cookie"] = "vdi_sesion=" + sesiones[quien]
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab, method=metodo), timeout=60) as r:
            assert cod in (None, r.status), (ruta, r.status)
            return json.load(r)
    except urllib.error.HTTPError as e:
        cuerpo = json.load(e)
        assert e.code == cod, (ruta, e.code, cuerpo)
        return cuerpo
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
        time.sleep(.5)
    raise AssertionError(que)


def uuid(i):
    return filas("SELECT uuid FROM escritorios WHERE id=?", i)[0][0]


def agente(i, que, **arg):
    r = subprocess.run(["virsh", "qemu-agent-command", uuid(i), json.dumps({"execute": que, "arguments": arg} if arg else {"execute": que})],
                       env=ENTORNO, capture_output=True, text=True)
    return json.loads(r.stdout)["return"] if r.returncode == 0 else None


def dentro(i, guion):
    """Sale con su código y lo que escribe."""
    p = agente(i, "guest-exec", path="/bin/sh", arg=["-c", guion], **{"capture-output": True})
    assert p, "el agente no contesta"
    x = hasta(lambda: (e := agente(i, "guest-exec-status", pid=p["pid"])) and e["exited"] and e, 60, "la orden no acaba")
    return x["exitcode"], base64.b64decode(x.get("out-data", "")).decode()


def tarjetas(i):
    """Las del escritorio, en orden, sin la de bucle."""
    return dentro(i, "ls /sys/class/net | grep -v '^lo$'")[1].split()


def poner(i, ip, nic=0):
    t = tarjetas(i)[nic]
    assert dentro(i, f"ip link set {t} up && ip addr replace {ip}/24 dev {t}")[0] == 0
    return t


def llega(i, ip):
    return dentro(i, f"ping -c 2 -W 1 {ip}")[0] == 0


def encender(*ids):
    for i in ids:
        api(f"escritorios/{i}/encender", {})
    for i in ids:
        hasta(lambda: agente(i, "guest-ping") is not None, 300, f"{i} no arranca")


def forzar(*ids):
    for i in ids:
        api(f"escritorios/{i}/forzar", {})
        hasta(lambda: filas("SELECT estado FROM escritorios WHERE id=?", i)[0][0] == "apagado", 60, "no para")


def redes_de(i, *redes):
    api(f"recursos/escritorio/{i}/redes", {"redes": list(redes)})


quitar()
puentes()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    alumno = a.crear_persona("pepe", "Pepe", "A", "alumno", cifrada="externa$$")[0]
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesiones.update(admin=a.abrir_sesion(admin), alumno=a.abrir_sesion(alumno))
    a.db.close()
    arrancar()

    hay = {p["nombre"]: p for p in api("redes-puentes")["hay"]}
    ok("ve los puentes del equipo y no los de Pupitre", {"pruebared", "pruebavlan"} <= set(hay) and not any(n.startswith(("vdi", "virbr", "docker")) for n in hay), str(hay))
    ok("sabe cuál filtra VLAN y cuál lleva la red del servidor", hay["pruebavlan"]["vlan"] and not hay["pruebared"]["vlan"] and hay["pruebared"]["servidor"], str(hay))
    enlaces = lambda: (orden("ip", "-d", "-o", "link", "show", "type", "bridge").count("vlan_filtering 1"), orden("ip", "-o", "addr", "show", "pruebared").split()[3])
    antes = enlaces()
    for x in ({"puente": "pruebared"}, {"puente": "pruebavlan", "vlan": 20}, {"puente": "pruebavlan", "vlan": 30}):
        api("redes-puentes", x)

    def red(nombre, **x):
        return api("redes", {"centro": True, "nombre": nombre, **x})["id"]
    una, otra = red("Una", tipo="aislada"), red("Otra", tipo="aislada")
    llano = red("Llano", tipo="puente", puente="pruebared")
    v20, v30 = red("Veinte", tipo="puente", puente="pruebavlan", vlan=20), red("Treinta", tipo="puente", puente="pruebavlan", vlan=30)
    for r in (una, otra, llano, v20, v30):  # «x» es del alumno
        api(f"redes/{r}/compartir", {"con": [{"con": "persona", "valor": str(alumno)}]})

    def escritorio(n, r, quien="admin"):
        i = api("escritorios", {"nombre": n, "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada", "red_practicas": str(r)}, quien=quien)["id"]
        hasta(lambda: filas("SELECT estado FROM escritorios WHERE id=?", i)[0][0] == "apagado", 120, "no se crea")
        filas("UPDATE escritorios SET ram=640 WHERE id=?", i)  # los tres caben en una máquina de laboratorio de 2 GB
        return i
    x, y, z = escritorio("x", una, "alumno"), escritorio("y", una), escritorio("z", otra)

    # Aisladas
    encender(x, y, z)
    ficha = {i: api(f"recursos/escritorio/{i}")["tarjetas"][0]["ip"] for i in (x, y, z)}
    for i in (x, y, z):
        poner(i, ficha[i])
    ok("dos de la misma red aislada se ven", llega(x, ficha[y]) and llega(y, ficha[x]), str(ficha))
    ok("con los de otra red, no", not llega(x, ficha[z]) and not llega(z, ficha[x]))
    # Ni haciéndose pasar por uno de ella: con una dirección de su rango sigue sin verlos.
    base = ficha[x].rsplit(".", 1)[0]
    poner(z, base + ".55")
    ok("ni con una dirección de su rango", not llega(z, ficha[x]))
    servidor = [w for w in orden("hostname", "-I").split() if ":" not in w]
    t = tarjetas(x)[0]
    dentro(x, f"ip route replace default dev {t}")
    ok("ninguno llega al servidor, por ninguna de sus direcciones", SERVIDOR in servidor and not any(llega(x, ip) for ip in servidor), str(servidor))
    ok("ni al portal", dentro(x, f"timeout 3 bash -c '</dev/tcp/{SERVIDOR}/{PUERTO}'")[0] != 0 and dentro(x, f"timeout 3 bash -c '</dev/tcp/10.77.0.1/{PUERTO}'")[0] != 0)
    xml = orden("virsh", "dumpxml", uuid(x))
    ok("la aislada no toca ningún puente", "interface type='udp'" in xml and "interface type='bridge'" not in xml)

    # Quitar el permiso vale desde el siguiente arranque.
    r = api(f"redes/{una}/compartir", {"con": []})
    ok("avisa de quién la pierde", r["pierden"] == 1, str(r))
    ok("en marcha sigue conectado", llega(x, ficha[y]))
    forzar(x)
    encender(x)
    ok("al volver a iniciar ya no la tiene", "<interface" not in orden("virsh", "dumpxml", uuid(x)))
    forzar(x, y, z)

    # VLAN
    redes_de(x, v20), redes_de(y, v20), redes_de(z, v30)
    encender(x, y, z)
    for i, ip in ((x, "10.66.0.1"), (y, "10.66.0.2"), (z, "10.66.0.3")):
        poner(i, ip)
    xml = orden("virsh", "dumpxml", uuid(x))
    ok("va al puente con su etiqueta y su filtro", all(t in xml for t in ("bridge='pruebavlan'", "<tag id='20'/>", f"vdi{N}-alumno-puente")))
    puertos = orden("sudo", "bridge", "vlan", "show")
    ok("el puente etiqueta cada puerto", " 20 PVID" in puertos and " 30 PVID" in puertos, puertos)
    ok("dos de la misma VLAN se ven", llega(x, "10.66.0.2"))
    ok("los de otra VLAN, no", not llega(x, "10.66.0.3") and not llega(z, "10.66.0.1"))
    ok("sin llegar al servidor", not llega(x, SERVIDOR))
    try:
        api(f"recursos/escritorio/{x}/redes", {"redes": []}, cod=409)
        ok("en marcha no se le quita", True)
    except AssertionError as e:
        ok("en marcha no se le quita", False, str(e))
    r = api(f"redes/{v20}", metodo="DELETE", cod=409)
    ok("en uso no se elimina", "«x»" in r["error"], str(r))
    forzar(x, y, z)

    # Puente sin VLAN: llega a lo que haya en él, que aquí es el «servidor». Es lo que avisa la web.
    redes_de(x, llano), redes_de(y, llano), redes_de(z, otra)
    encender(x, y, z)
    for i, ip in ((x, "10.55.0.11"), (y, "10.55.0.12")):
        t = poner(i, ip)
    poner(z, "10.55.0.13")
    ok("por el puente se ven entre sí y con lo que haya en él", llega(x, "10.55.0.12") and llega(x, SERVIDOR))
    ok("el de la aislada no", not llega(z, "10.55.0.11") and not llega(z, SERVIDOR))
    # Lo que sale del puerto 67 (repartir direcciones) no pasa; el mismo aviso desde otro puerto, sí.
    oido = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    oido.bind((SERVIDOR, 9999))
    oido.settimeout(3)

    def pasa(puerto):
        dentro(x, f"python3 -c 'import socket;s=socket.socket(2,2);s.bind((\"\",{puerto}));s.sendto(b\"{puerto}\",(\"{SERVIDOR}\",9999))'")
        try:
            return oido.recv(9) == str(puerto).encode()
        except TimeoutError:
            return False
    ok("no puede repartir direcciones en esa red", pasa(5000) and not pasa(67))
    oido.close()
    t = tarjetas(x)[0]
    dentro(x, f"ip link set {t} down && ip link set {t} address 52:54:00:de:ad:01 && ip link set {t} up && ip addr replace 10.55.0.11/24 dev {t}")
    ok("cambiando la dirección física se queda sin red", not llega(x, SERVIDOR))
    forzar(x, y, z)
    ok("la red del equipo sigue como estaba", enlaces() == antes, str(enlaces()))

    matar()
    arrancar()
    ok("tras reiniciar el portal las redes siguen", {r["nombre"] for r in api("redes")} == {"Una", "Otra", "Llano", "Veinte", "Treinta"})
    for i in (x, y, z):
        redes_de(i)
    for r in (una, otra, llano, v20, v30):
        api(f"redes/{r}", metodo="DELETE")
    ok("sin nadie que las use se eliminan", api("redes") == [])
finally:
    if portal:
        matar()
    quitar()
    orden("virsh", "nwfilter-undefine", f"vdi{N}-alumno-puente", falla=True)
    puentes(quitar=True)
print("Redes del centro con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
