"""El segundo disco en los puntos de recuperación, con libvirt de verdad y matando el portal a mitad.

Solo en una máquina desechable: importa la plantilla de fábrica en el almacén y monta un portal de Rust, que al acabar quita.

    VDI_PRUEBA_PORTAL=…/pupitre python3 pruebas/real_discos_puntos.py

BASE=disco qcow2 pequeño con agente y «vdi-listo» (por defecto ~/vdi/construir/debian13-xfce.qcow2). DEJAR=1 no quita nada.

Un escritorio con segundo disco y un archivo distinto en cada disco antes y después de cada punto. Guarda y vuelve matando el
portal entre la copia de un disco y la del otro; quita y amplía el segundo disco; borra puntos y mira que no queden discos sueltos.
"""
import base64
import contextlib
import json
import os
import pathlib
import secrets
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
BIN = os.environ["VDI_PRUEBA_PORTAL"]
BASE = os.environ.get("BASE", str(pathlib.Path.home() / "vdi/construir/debian13-xfce.qcow2"))
NOMBRE, PUERTO, X = "dpuntos", 8149, "vdidpuntos-"
DATOS = pathlib.Path.home() / "vdi/instancias" / NOMBRE
URL = f"http://127.0.0.1:{PUERTO}"
VIRSH = ["virsh", "-c", "qemu:///system"]
ENTORNO = {**os.environ, "PUPITRE_MODO": "solo", "PUPITRE_LIBVIRT": "qemu:///system", "PUPITRE_WEB": str(AQUI / "web"), "VDI_PRUEBA_COMPARTIDA": "1",
           "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + NOMBRE, "VDI_FILTRO": X + "alumno", "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": os.environ.get("RAM", "4096"), "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192")}
CABECERAS, EN_MARCHA = {}, []


def arrancar():
    DATOS.mkdir(parents=True, exist_ok=True)
    registro = DATOS.parent / f"{NOMBRE}.log"
    p = subprocess.Popen([BIN], env=ENTORNO, stdout=registro.open("ab"), stderr=subprocess.STDOUT, cwd=AQUI)
    EN_MARCHA.append(p)

    def contesta():
        assert p.poll() is None, f"el portal ha terminado; mira {registro}"
        try:
            urllib.request.urlopen(URL + "/api/yo", timeout=5)
            return True
        except OSError:
            return False

    espera("que arranque el portal", contesta, 60)


def matar(senal=signal.SIGKILL):
    while EN_MARCHA:
        p = EN_MARCHA.pop()
        p.send_signal(senal)
        p.wait(60)


def pide(metodo, ruta, datos=None, estado=(200, 201, 202), galletas=False):
    cuerpo = json.dumps(datos or {}).encode() if datos is not None or metodo == "POST" else None
    r = urllib.request.Request(f"{URL}/api/{ruta}", data=cuerpo, method=metodo, headers={"Origin": URL, "Content-Type": "application/json", **CABECERAS})
    try:
        with urllib.request.urlopen(r, timeout=600) as x:
            assert x.status in estado, (metodo, ruta, x.status)
            return x.headers["Set-Cookie"].split(";")[0] if galletas else json.load(x)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def espera(que, f, segundos=900):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(.5)
    raise SystemExit("Se ha pasado el tiempo: " + que)


def mirar(consulta, *args):
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=10)) as db, db:
        return db.execute(consulta, args).fetchall()


def volumenes():
    subprocess.run([*VIRSH, "pool-refresh", "vdi"], capture_output=True)
    r = subprocess.run([*VIRSH, "vol-list", "vdi"], capture_output=True, text=True, check=True)
    return sorted(x.split()[0] for x in r.stdout.splitlines() if x.split() and x.split()[0].startswith(X))


def dentro(uuid, guion):
    def ga(orden, **a):
        r = subprocess.run([*VIRSH, "qemu-agent-command", uuid, json.dumps({"execute": orden, "arguments": a})], capture_output=True, text=True)
        return json.loads(r.stdout)["return"] if r.returncode == 0 else None

    p = espera("el agente", lambda: ga("guest-exec", path="/bin/sh", arg=["-c", guion], **{"capture-output": True}), 300)
    r = espera("la orden", lambda: (x := ga("guest-exec-status", pid=p["pid"])) and x["exited"] and x, 120)
    assert r["exitcode"] == 0, (guion, r)
    return base64.b64decode(r.get("out-data", "")).decode().strip()


def volver_a(punto):
    return lambda: pide("POST", f"discos/{E}/puntos/{punto}/volver")


def estado():
    return mirar("SELECT estado FROM escritorios WHERE id=?", E)[0][0]


def encender():
    pide("POST", f"escritorios/{E}/encender")
    espera("el encendido", lambda: estado() == "listo")


def apagar():
    pide("POST", f"escritorios/{E}/apagar")
    espera("el apagado", lambda: estado() == "apagado")


def uuid():
    return mirar("SELECT uuid FROM escritorios WHERE id=?", E)[0][0]


def montar():
    """El segundo disco es el que no tiene la raíz. Si está sin estrenar, se le da formato."""
    return ('d=$(lsblk -dnbo NAME,TYPE,RO | awk \'$2=="disk" && $3==0{print $1}\' | grep -vx "$(lsblk -no PKNAME $(findmnt -no SOURCE /))" | head -1); '
            'mkdir -p /mnt/dos; if [ -n "$d" ]; then blkid /dev/$d >/dev/null || mkfs.ext4 -qF /dev/$d; mountpoint -q /mnt/dos || mount /dev/$d /mnt/dos; fi')


def escribir(uno, dos=None, relleno=0):
    encender()
    guion = f"echo {uno} > /home/uno"
    if dos:
        guion += f"; {montar()}; mountpoint -q /mnt/dos; echo {dos} > /mnt/dos/dos"
    if relleno:
        guion += f"; dd if=/dev/urandom of=/mnt/dos/relleno bs=1M count={relleno} status=none"
    dentro(uuid(), "set -e; " + guion + "; sync")
    apagar()


def leer():
    """Lo que hay en cada disco: (sistema, segundo) y los GB del segundo."""
    encender()
    r = dentro(uuid(), f"cat /home/uno; {montar()}; if mountpoint -q /mnt/dos; then cat /mnt/dos/dos; lsblk -bno SIZE $(findmnt -no SOURCE /mnt/dos); else echo -; echo 0; fi")
    apagar()
    uno, dos, tam = r.split("\n")
    return uno, dos, int(tam) // 2**30


def usados():
    return sorted(x[0] for x in mirar("SELECT volumen FROM escritorios UNION ALL SELECT disco2 FROM escritorios WHERE disco2<>'' "
                                      "UNION ALL SELECT volumen FROM puntos UNION ALL SELECT volumen FROM puntos_disco2 WHERE volumen<>''"))


def sin_sueltos(que):
    """Ni huérfanos ni perdidos: en el almacén está justo lo que alguien usa (más las plantillas)."""
    espera("que la limpieza acabe: " + que, lambda: not mirar("SELECT 1 FROM sobrantes"), 200)
    hay = [v for v in volumenes() if "plantilla" not in v and "-base" not in v and not v.endswith(".fd")]
    assert hay == usados(), (que, "sobran", set(hay) - set(usados()), "faltan", set(usados()) - set(hay))
    print("    bien:", que, len(hay), "discos, ninguno suelto", flush=True)


def guardar(nombre):
    pide("POST", f"discos/{E}/puntos", {"nombre": nombre})
    espera("que se guarde " + nombre, lambda: estado() == "apagado" and mirar("SELECT 1 FROM puntos WHERE nombre=?", nombre))
    return mirar("SELECT id FROM puntos WHERE nombre=?", nombre)[0][0]


def volver(punto):
    volver_a(punto)()
    espera("que vuelva", lambda: estado() == "apagado")


def cortar(orden, marca):
    """Da la orden y mata el portal en cuanto aparece en el almacén el disco `marca`: a medio copiar el segundo."""
    antes = set(volumenes())

    def pedir():
        try:
            orden()
        except (OSError, SystemExit, ValueError):
            pass

    hilo = threading.Thread(target=pedir)
    hilo.start()
    fin = time.time() + 120
    while True:
        r = subprocess.run([*VIRSH, "vol-list", "vdi"], capture_output=True, text=True).stdout
        if nuevos := [v for v in r.split() if v.startswith(X) and v.endswith(marca) and v not in antes]:
            break
        assert time.time() < fin, "no aparece el disco " + marca
    matar()
    hilo.join(30)
    print("    matado con", nuevos[0].split("-", 2)[-1], "a medias; estado", estado(), flush=True)
    assert estado() == "copiando", estado()
    arrancar()
    espera("que se retome", lambda: estado() == "apagado")


def prueba():
    global E
    print("== Un escritorio con segundo disco", flush=True)
    pide("POST", "personas", {"usuario": "alumna", "nombre": "Alumna de prueba", "rol": "alumno", "grupo": "SMX1"})
    persona = mirar("SELECT id FROM personas WHERE usuario='alumna'")[0][0]
    pide("POST", "escritorios", {"nombre": "Puesto", "plantilla": "debian13xfce", "ram": 1536, "cpu": 2, "red": "aislada", "dueno": persona})
    E = espera("que se cree", lambda: (x := mirar("SELECT id FROM escritorios WHERE estado='apagado'")) and x[0][0])
    pide("POST", f"equipos/{E}", {"disco2": 4})
    escribir("antes-1", "antes-2", relleno=700)
    assert leer() == ("antes-1", "antes-2", 4)

    print("== Guardar, matando el portal entre un disco y el otro", flush=True)
    discos = volumenes()
    cortar(lambda: pide("POST", f"discos/{E}/puntos", {"nombre": "Cortado"}), "-d2.qcow2")
    assert not mirar("SELECT 1 FROM puntos") and not mirar("SELECT 1 FROM puntos_disco2")
    sin_sueltos("guardado cortado")
    assert volumenes() == discos, (volumenes(), discos)

    print("== Guardar y volver: los dos a la vez", flush=True)
    uno = guardar("Uno")
    assert mirar("SELECT gb,volumen<>'' FROM puntos_disco2 WHERE punto=?", uno) == [(4, 1)]
    escribir("despues-1", "despues-2")
    nombres = mirar("SELECT volumen,disco2 FROM escritorios")
    cortar(volver_a(uno), "-d2.qcow2")
    assert mirar("SELECT volumen,disco2 FROM escritorios") == nombres, "o los dos o ninguno"
    sin_sueltos("vuelta cortada")
    assert leer() == ("despues-1", "despues-2", 4), "no se ha mezclado nada"
    volver(uno)
    assert leer() == ("antes-1", "antes-2", 4)
    red = mirar("SELECT id FROM puntos WHERE tipo='red' ORDER BY creado DESC")[0][0]
    volver(red)
    assert leer() == ("despues-1", "despues-2", 4), "y se deshace"

    print("== Quitado y puesto de otro tamaño después del punto", flush=True)
    pide("POST", f"equipos/{E}", {"disco2": 0})
    volver(uno)
    assert leer() == ("antes-1", "antes-2", 4)
    pide("POST", f"equipos/{E}", {"disco2": 0})
    pide("POST", f"equipos/{E}", {"disco2": 6})
    escribir("despues-1", "otro-2")
    assert leer() == ("despues-1", "otro-2", 6)
    volver(uno)
    assert leer() == ("antes-1", "antes-2", 4)

    print("== Guardado sin segundo disco: al volver se quita, y se puede recuperar", flush=True)
    pide("POST", f"equipos/{E}", {"disco2": 0})
    sin = guardar("Sin segundo")
    pide("POST", f"equipos/{E}", {"disco2": 3})
    escribir("nuevo-1", "nuevo-2")
    volver(sin)
    assert leer() == ("antes-1", "-", 0)
    volver(mirar("SELECT id FROM puntos WHERE tipo='red' ORDER BY creado DESC")[0][0])
    assert leer() == ("nuevo-1", "nuevo-2", 3)

    print("== Un punto antiguo (sin fila): el segundo disco no vuelve", flush=True)
    viejo = guardar("Viejo")
    suyo = mirar("SELECT volumen FROM puntos_disco2 WHERE punto=?", viejo)[0][0]
    mirar("DELETE FROM puntos_disco2 WHERE punto=?", viejo)  # como los de antes: sin fila y sin disco
    mirar("INSERT INTO sobrantes VALUES(?)", suyo)
    escribir("ultimo-1", "ultimo-2")
    volver(viejo)
    assert leer() == ("nuevo-1", "ultimo-2", 3)

    print("== Restaurar a la plantilla: el segundo se queda, y el punto de antes lleva los dos", flush=True)
    pide("POST", f"escritorios/{E}/restaurar")
    espera("que se restaure", lambda: estado() == "apagado")
    encender()
    assert dentro(uuid(), f"test -e /home/uno && echo mal; {montar()}; cat /mnt/dos/dos") == "ultimo-2"
    apagar()
    antes = mirar("SELECT id FROM puntos WHERE tipo='red' ORDER BY creado DESC")[0][0]
    assert mirar("SELECT gb,volumen<>'' FROM puntos_disco2 WHERE punto=?", antes) == [(3, 1)]
    volver(antes)
    assert leer() == ("nuevo-1", "ultimo-2", 3)

    print("== Borrar puntos de en medio y después todos", flush=True)
    sin_sueltos("antes de borrar")
    pide("DELETE", f"discos/{E}/puntos/{sin}")
    sin_sueltos("borrado uno de en medio")
    volver(uno)
    assert leer() == ("antes-1", "antes-2", 4), "los demás siguen enteros"
    for (p,) in mirar("SELECT id FROM puntos"):
        pide("DELETE", f"discos/{E}/puntos/{p}")
    sin_sueltos("borrados todos")
    assert not mirar("SELECT 1 FROM puntos_disco2")
    assert leer() == ("antes-1", "antes-2", 4), "el escritorio no ha perdido nada"
    print("BIEN")


def quitar():
    matar(signal.SIGTERM)
    for d in subprocess.run([*VIRSH, "list", "--all", "--name"], capture_output=True, text=True).stdout.split():
        if d.startswith(X):
            subprocess.run([*VIRSH, "destroy", d], capture_output=True)
            subprocess.run([*VIRSH, "undefine", d, "--nvram", "--tpm"], capture_output=True)
    for v in volumenes():
        subprocess.run([*VIRSH, "vol-delete", "--pool", "vdi", v], capture_output=True)
    for f in subprocess.run([*VIRSH, "nwfilter-list"], capture_output=True, text=True).stdout.split():
        if f.startswith(X):
            subprocess.run([*VIRSH, "nwfilter-undefine", f], capture_output=True)
    for n in subprocess.run([*VIRSH, "net-list", "--all", "--name"], capture_output=True, text=True).stdout.split():
        if n.startswith(X):
            subprocess.run([*VIRSH, "net-destroy", n], capture_output=True)
            subprocess.run([*VIRSH, "net-undefine", n], capture_output=True)
    shutil.rmtree(DATOS, ignore_errors=True)


def main():
    env = {**os.environ, "PUPITRE_LIBVIRT": "qemu:///system"}
    subprocess.run([BIN, "instalar", "preparar"], env=env, check=True)
    subprocess.run([BIN, "instalar", "plantilla", BASE], env=env, check=True)
    quitar()
    try:
        arrancar()
        codigo = (DATOS / "codigo-instalacion").read_text().strip()
        clave = secrets.token_urlsafe(18)
        CABECERAS["Cookie"] = pide("POST", "configurar", {"codigo": codigo, "usuario": "admin", "nombre": "Administración", "clave": clave}, galletas=True)
        prueba()
    finally:
        if not os.environ.get("DEJAR"):
            quitar()


main()
