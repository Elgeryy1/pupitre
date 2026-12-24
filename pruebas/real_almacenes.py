"""Varios almacenes con libvirt de verdad: crear, iniciar y mover entre discos, desmontar, lleno a mitad y corte a mitad.
Solo en un servidor desechable con la plantilla importada y «sudo» sin contraseña: monta dos discos virtuales (archivos con ext4)
en /mnt/pupitre-almacen-{a,b} y al acabar los desmonta y los borra. Ocupa hasta 30 GB (los discos, de 32 GB, son dispersos).

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_almacenes.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «alma» y al acabar la quita entera."""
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

N, PUERTO = "alma", 8098
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
A, B = pathlib.Path("/mnt/pupitre-almacen-a"), pathlib.Path("/mnt/pupitre-almacen-b")
MANDO = pathlib.Path.home() / "vdi/instancias/alma.mando"
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": "8192", "VDI_PRUEBA_PRISA": "1",
           "VDI_PRUEBA_MOVER": str(MANDO), "VDI_ALMACENES": f"Grande={A};Rapido={B}", "LIBVIRT_DEFAULT_URI": "qemu:///system"}
malos, portal, sesion = 0, None, None


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, dato, flush=True)


def sudo(*a):
    subprocess.run(["sudo", "-n", *map(str, a)], check=True)


def montar(d):
    sudo("mount", "-o", "loop", str(d) + ".img", d)
    sudo("chown", f"{os.getuid()}:{os.getgid()}", d)


def quitar():
    subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)
    for p in virsh("pool-list", "--all", "--name").split():
        if p.startswith("vdi-a"):
            subprocess.run(["virsh", "pool-destroy", p], env=ENTORNO, capture_output=True)
            virsh("pool-undefine", p)
    MANDO.unlink(missing_ok=True)


def virsh(*a):
    return subprocess.run(["virsh", *a], env=ENTORNO, check=True, capture_output=True, text=True).stdout


def arrancar():
    global portal
    portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=(DATOS.parent / f"{N}.log").open("a"))
    hasta(lambda: api("yo", quien=False) is not None, 40, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def api(ruta, datos=None, cod=None, quien=True):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if quien:
        cab["Cookie"] = "vdi_sesion=" + sesion
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab), timeout=60) as r:
            x = json.load(r)
            assert cod is None or r.status == cod, (ruta, r.status, x)
            return x
    except urllib.error.HTTPError as e:
        x = json.loads(e.read() or b"{}")
        if e.code == cod:
            return x
        raise AssertionError((ruta, e.code, x)) from None
    except OSError:
        return None


def hasta(f, s, que):
    fin = time.time() + s
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(.3)
    raise AssertionError((que, api("almacenes"), api("estado")))


def escritorio(i):
    return next(e for e in api("estado")["escritorios"] if e["id"] == i)


def parado(i):
    hasta(lambda: escritorio(i)["estado"] == "apagado", 180, "no se para")


def iniciar(i, que):
    api(f"escritorios/{i}/encender", {})
    hasta(lambda: escritorio(i)["estado"] == "listo", 420, que)
    ok(que, True)
    api(f"escritorios/{i}/forzar", {})
    parado(i)


def ver(i):
    return next(c for c in api("almacenes")["cosas"] if c["id"] == i)


def fin():
    return hasta(lambda: (t := api("almacenes")["traslado"]) and t["fase"] != "moviendo" and t, 600, "no acaba de mover")


def mover(tipo, i, a):
    api("almacenes/mover", {"tipo": tipo, "id": i, "almacen": a}, 202)
    return fin()


def discos(d):
    c = d / "discos"
    return sorted(x.name for x in c.iterdir()) if c.is_dir() else []


def principal():
    return {v.split()[0] for v in virsh("vol-list", "vdi").splitlines() if v.strip().startswith(f"vdi{N}-")}


quitar()
for d in (A, B):
    sudo("sh", "-c", f"mountpoint -q {d} && umount {d} || true")
    sudo("mkdir", "-p", d)
    sudo("truncate", "-s", "0", str(d) + ".img")
    sudo("truncate", "-s", "32G", str(d) + ".img")
    sudo("mkfs.ext4", "-q", "-F", "-m", "0", str(d) + ".img")
    montar(d)
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("marta", "Marta", "", "admin", cifrada="externa$$")[0]
    sesion = a.abrir_sesion(admin)
    a.db.close()
    arrancar()
    v = api("almacenes")
    ok("ve los tres almacenes sin avisos", [x["nombre"] for x in v["almacenes"]] == ["Principal", "Grande", "Rapido"]
       and not any(x["aviso"] for x in v["almacenes"]), str(v["almacenes"]))

    api("almacenes", {"uso": "escritorios", "almacen": "Grande"})
    e = api("escritorios", {"nombre": "Uno", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}, 201)["id"]
    parado(e)
    ok("el escritorio nuevo nace en el almacén elegido", len(discos(A)) == 1 and ver(e)["almacen"] == "Grande" and not principal(), str(discos(A)))
    iniciar(e, "arranca desde otro almacén con la base en el principal")
    api(f"discos/{e}/puntos", {"nombre": "Antes"})
    hasta(lambda: len(discos(A)) == 2 and escritorio(e)["estado"] == "apagado", 120, "no guarda el punto")

    t = mover("escritorio", e, "Rapido")
    hasta(lambda: discos(A) == [], 90, "no quita lo de antes")     # libvirt borra un poco después
    ok("se mueve entre dos almacenes de más, con su punto", t["fase"] == "hecho" and len(discos(B)) == 2 and discos(A) == [], f"{t} {discos(A)} {discos(B)}")
    iniciar(e, "arranca después de moverlo")
    t = mover("escritorio", e, "Principal")
    hasta(lambda: discos(B) == [], 90, "no quita lo de antes")
    ok("vuelve al principal", t["fase"] == "hecho" and len(principal()) == 2 and discos(B) == [], f"{t} {principal()}")
    iniciar(e, "arranca en el principal")

    api("almacenes", {"uso": "plantillas", "almacen": "Rapido"})
    api(f"escritorios/{e}/encender", {})
    hasta(lambda: escritorio(e)["estado"] == "listo", 420, "no se inicia para guardar la plantilla")
    api("plantillas", {"escritorio": e, "nombre": "Mía", "detalle": ""}, 202)
    p = hasta(lambda: next((t for t in api("estado")["plantillas"] if t["nombre"] == "Mía" and t["estado"] == "lista"), None), 600, "no guarda la plantilla")["id"]
    parado(e)
    ok("la plantilla nueva nace en su almacén", ver(p)["almacen"] == "Rapido" and len(discos(B)) == 1, str(discos(B)))
    api("almacenes", {"uso": "escritorios", "almacen": "Grande"})
    f = api("escritorios", {"nombre": "Dos", "plantilla": p, "ram": 1024, "cpu": 1, "red": "aislada"}, 201)["id"]
    parado(f)
    iniciar(f, "un escritorio en un almacén arranca de una plantilla que está en otro")
    r = api("almacenes/mover", {"tipo": "plantilla", "id": p, "almacen": "Principal"}, 409)
    ok("una plantilla con escritorios encima no se mueve", "salen" in r["error"], str(r))

    # Desmontado: no se escribe en el hueco y el escritorio dice por qué no arranca.
    matar()
    sudo("umount", A)
    arrancar()
    v = api("almacenes")
    ok("avisa de que no está montado", "no está montado" in v["almacenes"][1]["aviso"], str(v["almacenes"][1]))
    r = api(f"escritorios/{f}/encender", {}, 409)
    ok("dice por qué no arranca", "no está montado" in r["error"], str(r))
    api("almacenes/mover", {"tipo": "escritorio", "id": e, "almacen": "Grande"}, 409)
    api("escritorios", {"nombre": "Tres", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"})
    time.sleep(5)
    ok("no escribe en el punto de montaje vacío", list(A.iterdir()) == [], str(list(A.iterdir())))
    tres = next(x for x in api("estado")["escritorios"] if x["nombre"] == "Tres")
    ok("y el que iba a nacer ahí dice por qué", "no está montado" in tres["aviso"], tres["aviso"])
    matar()
    montar(A)
    arrancar()
    ok("montado otra vez, sigue ahí", ver(f)["almacen"] == "Grande" and len(discos(A)) >= 1, str(discos(A)))
    iniciar(f, "vuelve a arrancar")

    antes = principal()

    # Lleno a mitad: se llena el destino cuando ya ha empezado.
    MANDO.write_text("lento")
    api("almacenes/mover", {"tipo": "escritorio", "id": e, "almacen": "Rapido"}, 202)
    time.sleep(2)
    s = os.statvfs(B)          # sin bloques reservados (mkfs -m 0): lo libre es lo que hay
    sudo("fallocate", "-l", s.f_bavail * s.f_frsize - (8 << 20), B / "relleno")
    MANDO.unlink()
    t = fin()
    ok("lleno a mitad: falla y lo dice", t["fase"] == "mal", str(t))
    hay = discos(B)
    sudo("rm", B / "relleno")
    hasta(lambda: len(discos(B)) == 1, 120, "quedan restos")
    ok("y todo sigue donde estaba, sin restos", ver(e)["almacen"] == "Principal" and principal() == antes and len(discos(B)) == 1, f"{hay} {discos(B)} {principal()}")
    iniciar(e, "el que no se pudo mover sigue arrancando")

    # Corte a mitad: el portal muere copiando.
    antes = principal()
    MANDO.write_text("lento")
    api("almacenes/mover", {"tipo": "escritorio", "id": e, "almacen": "Grande"}, 202)
    time.sleep(3)
    habia = len(discos(A))
    matar()
    MANDO.unlink()
    arrancar()
    time.sleep(8)
    ok("tras el corte queda el de antes y nada a medias", ver(e)["almacen"] == "Principal" and principal() == antes and not ver(e)["motivo"],
       f"{habia} en el corte; {discos(A)} {principal()} {ver(e)}")
    hasta(lambda: len(discos(A)) == 1, 90, "quedan restos en Grande")
    iniciar(e, "arranca después del corte")
    t = mover("escritorio", e, "Grande")
    ok("y se puede volver a mover", t["fase"] == "hecho" and ver(e)["almacen"] == "Grande", str(t))
    iniciar(e, "arranca movido")
finally:
    if portal:
        matar()
    quitar()
    for d in (A, B):
        sudo("sh", "-c", f"mountpoint -q {d} && umount {d} || true; rm -f {d}.img; rmdir {d}")
print("Almacenes con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
