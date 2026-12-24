"""Borrar un despliegue y recuperarlo entero, con libvirt de verdad y matando el portal a mitad.

Solo en una máquina desechable: importa la plantilla de fábrica en el almacén y monta un portal de Rust, que al acabar quita.

    VDI_PRUEBA_PORTAL=…/pupitre python3 pruebas/real_recuperar_despliegue.py

BASE=disco qcow2 pequeño con agente y «vdi-listo» (por defecto ~/vdi/construir/debian13-xfce.qcow2). DEJAR=1 no quita nada.

Dos alumnas con dos máquinas cada una (una en una red de prácticas), con un archivo dentro de cada disco, codocente y horario.
Elimina el despliegue y mata el portal a mitad; comprueba que la limpieza no toca los discos; lo recupera matando otra vez el
portal; enciende los cuatro y mira sus archivos. Al final lo elimina, deja vencer el plazo y comprueba que no queda nada.
"""
import base64
import json
import os
import pathlib
import random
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
NOMBRE, PUERTO, X = "rdesp", 8148, "vdirdesp-"
DATOS = pathlib.Path.home() / "vdi/instancias" / NOMBRE
URL = f"http://127.0.0.1:{PUERTO}"
VIRSH = ["virsh", "-c", "qemu:///system"]
ENTORNO = {**os.environ, "PUPITRE_MODO": "solo", "PUPITRE_LIBVIRT": "qemu:///system", "PUPITRE_WEB": str(AQUI / "web"), "VDI_PRUEBA_COMPARTIDA": "1",
           "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + NOMBRE, "VDI_FILTRO": X + "alumno", "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": os.environ.get("RAM", "4096")}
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
    with sqlite3.connect(DATOS / "portal.db", timeout=10) as db:
        return db.execute(consulta, args).fetchall()


def cambiar(consulta):
    with sqlite3.connect(DATOS / "portal.db", timeout=10) as db:
        db.execute(consulta)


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


def lo_guardado():
    """Todo lo que tiene que volver igual."""
    return {q: mirar(q) for q in (
        "SELECT id,dueno,despliegue,pieza,plantilla,volumen,uuid,red,ram FROM escritorios ORDER BY id", "SELECT * FROM despliegues",
        "SELECT * FROM despliegue_piezas ORDER BY id", "SELECT * FROM despliegue_para ORDER BY 1,2,3", "SELECT * FROM codocentes",
        "SELECT nombre,ambito,objeto,dias,encender,apagar,activo FROM horarios",
        "SELECT escritorio,red,orden,numero FROM tarjetas ORDER BY 1,2")}


def estados():
    return [x[0] for x in mirar("SELECT estado FROM escritorios ORDER BY id")]


def encender(d, ids):
    """Los enciende de dos en dos para que quepan en una máquina pequeña, hace algo dentro de cada uno y los apaga."""
    def con(guion):
        salida = {}
        for i in ids:
            pide("POST", f"escritorios/{i}/encender")
            espera("el encendido de " + i, lambda: mirar("SELECT estado FROM escritorios WHERE id=?", i)[0][0] == "listo")
            salida[i] = dentro(mirar("SELECT uuid FROM escritorios WHERE id=?", i)[0][0], guion(i))
            pide("POST", f"escritorios/{i}/apagar")
            espera("el apagado de " + i, lambda: mirar("SELECT estado FROM escritorios WHERE id=?", i)[0][0] == "apagado")
        return salida
    return con


def prueba():
    print("== Dos alumnas, una red de prácticas y dos máquinas por cabeza", flush=True)
    profe = pide("POST", "personas", {"usuario": "profe", "nombre": "Docente de prueba", "rol": "docente"})["id"]
    for n in (1, 2):
        pide("POST", "personas", {"usuario": f"alumna{n}", "nombre": f"Alumna de prueba {n}", "rol": "alumno", "grupo": "SMX1"})
    pide("POST", "redes", {"nombre": "Prácticas", "grupo": "SMX1"})
    red = str(mirar("SELECT id FROM redes WHERE nombre='Prácticas'")[0][0])
    pieza = {"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}
    r = pide("POST", "despliegues", {"nombre": "Redes de primero", "detalle": "", "para": [{"con": "grupo", "valor": "general/SMX1"}],
                                     "piezas": [{**pieza, "nombre": "Servidor"}, {**pieza, "nombre": "Cliente"}]})
    assert r["hechos"] == 4 and not r["fallos"], r
    d = r["id"]
    pide("POST", f"despliegues/{d}/codocentes", {"personas": [profe]})
    pide("POST", "horarios", {"nombre": "Mañanas", "ambito": "despliegue", "objeto": d, "dias": [0, 1, 2, 3, 4], "encender": "03:00", "apagar": "03:30"})
    ids = [x[0] for x in mirar("SELECT id FROM escritorios ORDER BY id")]
    servidores = [x[0] for x in mirar("SELECT e.id FROM escritorios e JOIN despliegue_piezas z ON z.id=e.pieza WHERE z.nombre='Servidor'")]
    pide("POST", f"redes/{red}/conectar", {"escritorios": servidores})
    assert len(mirar("SELECT 1 FROM tarjetas")) == 2
    espera("que se preparen", lambda: estados() == ["apagado"] * 4)
    marcas = {i: secrets.token_hex(8) for i in ids}
    encender(d, ids)(lambda i: f"echo {marcas[i]} > /home/marca && sync")
    antes, discos = lo_guardado(), volumenes()
    assert len(discos) >= 4, discos

    print("== Eliminar y matar el portal a mitad", flush=True)
    def borrar():
        try:
            pide("DELETE", f"despliegues/{d}")
        except (OSError, SystemExit, ValueError):
            pass
    hilo = threading.Thread(target=borrar)
    hilo.start()
    fin = time.time() + 30
    while not mirar("SELECT 1 FROM despliegues WHERE borrando=1") and mirar("SELECT 1 FROM despliegues"):
        assert time.time() < fin, "no llega a eliminarse"
    matar()
    hilo.join(30)
    print("    al matarlo:", estados(), "despliegues:", len(mirar("SELECT 1 FROM despliegues")))
    arrancar()
    espera("que termine de eliminarse", lambda: not mirar("SELECT 1 FROM despliegues"))
    assert estados() == ["papelera"] * 4, estados()
    time.sleep(45)  # varias pasadas de la limpieza
    assert volumenes() == discos and estados() == ["papelera"] * 4, (volumenes(), discos)
    (x,) = pide("GET", "despliegues-borrados")
    assert len(x["vuelven"]) == 4 and not x["no_vuelven"] and not x["bloqueo"], x
    ocupa = sum(p["ocupado"] for p in pide("GET", "papelera"))
    assert ocupa > 0, "mientras tanto sigue contando en el disco"
    print(f"    en la papelera ocupa {ocupa} bytes")

    print("== Recuperar y matar el portal a mitad", flush=True)
    for vez in range(1, 6):
        def enviar():
            try:
                pide("POST", f"despliegues-borrados/{d}/recuperar", {"visto": x["huella"]})
            except (OSError, SystemExit, ValueError):
                pass
        hilo = threading.Thread(target=enviar)
        hilo.start()
        time.sleep(random.random() / 20)
        matar()
        hilo.join(30)
        arrancar()
        hecho = not mirar("SELECT 1 FROM despliegues_borrados")
        print(f"    intento {vez}: {'recuperado' if hecho else 'sin tocar'}", flush=True)
        if hecho:
            break
        assert estados() == ["papelera"] * 4 and not mirar("SELECT 1 FROM despliegues"), "o todo o nada"
        (x,) = pide("GET", "despliegues-borrados")
    assert pide("POST", f"despliegues-borrados/{d}/recuperar", {"visto": x["huella"]})["ok"]
    assert lo_guardado() == antes, (lo_guardado(), antes)
    time.sleep(20)
    assert volumenes() == discos and estados() == ["apagado"] * 4, (volumenes(), estados())
    assert not mirar("SELECT 1 FROM papelera") and not mirar("SELECT 1 FROM sobrantes")

    print("== Encender los cuatro y mirar sus archivos", flush=True)
    visto = encender(d, ids)(lambda i: "cat /home/marca; ls /sys/class/net | grep -vc '^lo$'")
    assert visto == {i: f"{marcas[i]}\n{2 if i in servidores else 1}" for i in ids}, (visto, marcas)

    print("== Eliminar, dejar vencer el plazo y comprobar que no queda nada", flush=True)
    pide("DELETE", f"despliegues/{d}")
    espera("que termine de eliminarse", lambda: not mirar("SELECT 1 FROM despliegues"))
    cambiar("UPDATE despliegues_borrados SET caduca=1")
    cambiar("UPDATE papelera SET caduca=1")
    espera("que la limpieza lo borre todo", lambda: not mirar("SELECT 1 FROM escritorios") and not mirar("SELECT 1 FROM despliegues_borrados")
           and not mirar("SELECT 1 FROM sobrantes") and len(volumenes()) == len(discos) - 4, 300)
    assert pide("GET", "despliegues-borrados") == []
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
