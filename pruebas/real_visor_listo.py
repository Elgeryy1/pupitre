"""Saber si cada forma de abrir ya responde, con libvirt y un escritorio de verdad. Solo en un servidor desechable.

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_visor_listo.py

Arranca su propio portal (el de Rust, de depuración) como la instancia «listo» y al acabar la quita entera.
Tarda unos diez minutos: los plazos son los de verdad."""
import base64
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

N, PUERTO = "listo", 8099
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": "4096", "VDI_PRUEBA_MEMORIA": "8192", "LIBVIRT_DEFAULT_URI": "qemu:///system",
           "VDI_PUERTO_SPICE": "8195", "VDI_PUERTO_RDP": "8196", "VDI_PUERTO_SSH": "8197", "VDI_PUERTOS_WEB": "8200-8209"}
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


def api(ruta, datos=None, quien="alumno", codigo=False):
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if quien:
        cab["Cookie"] = "vdi_sesion=" + sesiones[quien]
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", None if datos is None else json.dumps(datos).encode(), cab), timeout=60) as r:
            return r.status if codigo else json.load(r)
    except urllib.error.HTTPError as e:
        if codigo:
            return e.code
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


def escritorio(quien="alumno"):
    return next((e for e in api("estado", quien=quien)["escritorios"] if e["id"] == IDE), None)


def espera(formas, s):
    """Mira la página, como quien la tiene delante, hasta que esté así. Devuelve el escritorio y lo que ha tardado."""
    inicio, visto = time.time(), None
    while time.time() - inicio < s:
        e = escritorio()
        if e.get("abre") != visto:
            visto = e.get("abre")
            print("     ", round(time.time() - inicio), "s", visto, flush=True)
        if all((visto or {}).get(k) == v for k, v in formas.items()):
            return e, round(time.time() - inicio)
        time.sleep(1)
    raise AssertionError((formas, visto, e.get("abre_mal")))


def dentro(orden, s=60):
    """Ejecuta algo en el escritorio por su agente."""
    def agente(pide):
        r = subprocess.run(["virsh", "qemu-agent-command", UUID, json.dumps(pide)], env=ENTORNO, capture_output=True, text=True)
        return json.loads(r.stdout)["return"] if r.returncode == 0 else None
    pid = hasta(lambda: agente({"execute": "guest-exec", "arguments": {"path": "/bin/sh", "arg": ["-c", orden], "capture-output": True}}), s, "sin agente")["pid"]
    r = hasta(lambda: (x := agente({"execute": "guest-exec-status", "arguments": {"pid": pid}})) and x["exited"] and x, s, orden)
    return r["exitcode"], base64.b64decode(r.get("out-data", "")).decode(errors="replace")


quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    admin = a.crear_persona("jefa", "Jefa", "", "admin", cifrada="externa$$")[0]
    alumno = a.crear_persona("ana", "Ana", "A", "alumno", cifrada="externa$$")[0]
    otro = a.crear_persona("leo", "Leo", "B", "alumno", cifrada="externa$$")[0]
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    sesiones.update(admin=a.abrir_sesion(admin), alumno=a.abrir_sesion(alumno), otro=a.abrir_sesion(otro))
    a.db.close()
    arrancar()
    api("ajustes/entradas", {"ssh": True, "web": True, "quien": {q: [{"con": "rol", "valor": "alumno"}] for q in ("ssh", "web")}}, "admin")
    IDE = api("escritorios", {"nombre": "Prueba", "plantilla": "debian13xfce", "ram": 1536, "cpu": 2, "red": "internet"})["id"]
    hasta(lambda: escritorio()["estado"] == "apagado", 120, "no se crea")
    api("visores/" + IDE, {"navegador": True, "programa": True, "rdp": True, "pantallas": 1, "rdp_usuario": ""}, "admin")
    api(f"escritorios/{IDE}/encender", {})
    hasta(lambda: escritorio()["estado"] == "listo", 360, "no se inicia")
    UUID = filas("SELECT uuid FROM escritorios WHERE id=?", IDE)[0][0]
    inicio = time.time()
    r = api("estado")
    ok("la página no espera a la máquina", time.time() - inicio < 1.5, f"{time.time() - inicio:.2f} s")

    _, t = espera({"navegador": "si", "programa": "si"}, 60)
    ok("la pantalla del navegador y la del programa responden", True, f"{t} s")
    ok("quien no puede verlo no lo ve", escritorio("otro") is None and api(f"escritorios/{IDE}/miniatura", quien="otro", codigo=True) == 404)

    # Sin escritorio remoto instalado: con el plazo de verdad, falla con una frase.
    e, t = espera({"rdp": "no"}, 420)
    ok("sin nada en el 3389 lo dice pasado el plazo", "Reinicia" in e["abre_mal"]["rdp"] or "responde" in e["abre_mal"]["rdp"], f"{t} s: {e['abre_mal']['rdp']}")
    codigo, _ = dentro("test -x /usr/sbin/sshd")
    e, t = espera({"ssh": "si" if codigo == 0 else "no"}, 200)
    ok("SSH según tenga servidor o no", True, f"sshd {'sí' if codigo == 0 else 'no'}: {e.get('abre_mal', {}).get('ssh', 'bien')}")

    # Algo que contesta como un escritorio remoto, puesto dentro por el agente.
    falso = ("import socket\ns=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(('0.0.0.0',3389));s.listen()\n"
             "while True:\n c,_=s.accept();c.settimeout(5)\n try:\n  c.recv(64);c.sendall(bytes([3,0,0,19,14,0xd0,0,0,18,52,0,2,0,8,0,1,0,0,0]))\n except OSError: pass\n c.close()\n")
    b64 = base64.b64encode(falso.encode()).decode()
    codigo, sale = dentro(f"echo {b64} | base64 -d >/tmp/rdp.py && systemd-run --unit=rdpfalso --collect python3 /tmp/rdp.py")
    ok("se pone algo en el 3389", codigo == 0, sale)
    e, t = espera({"rdp": "si"}, 60)
    ok("el escritorio remoto pasa solo a disponible", "rdp" not in e.get("abre_mal", {}), f"{t} s")

    # Una web que su clase puede ver: primero sin nada, luego con algo.
    filas("INSERT INTO web_compartida(escritorio,puerto,cuando) VALUES(?,8000,1)", IDE)
    e, t = espera({"web": "espera"}, 120)
    ok("una web publicada sin nada escuchando deja de darse por buena", True, f"{t} s")
    codigo, sale = dentro("systemd-run --unit=webfalsa --collect python3 -m http.server 8000")
    ok("se pone la web", codigo == 0, sale)
    e, t = espera({"web": "si"}, 60)
    ok("la web publicada responde", True, f"{t} s")

    dentro("systemctl stop rdpfalso")
    e, t = espera({"rdp": "espera"}, 240)
    ok("al dejar de responder vuelve a «Preparando…»", True, f"{t} s")

    api(f"escritorios/{IDE}/forzar", {})
    hasta(lambda: escritorio()["estado"] == "apagado", 120, "no se para")
    e = escritorio()
    ok("parado no anuncia nada", "abre" not in e and "abre_mal" not in e, str(e.get("abre")))
    api(f"escritorios/{IDE}/encender", {})
    hasta(lambda: escritorio()["estado"] == "listo", 360, "no se vuelve a iniciar")
    ok("al volver a iniciar no vale lo sabido", escritorio().get("abre", {}).get("rdp") != "si", str(escritorio().get("abre")))
    # Se para mientras aún se está preguntando.
    api(f"escritorios/{IDE}/forzar", {})
    hasta(lambda: escritorio()["estado"] == "apagado", 120, "no se para a mitad")
    time.sleep(10)
    ok("parado a mitad, el portal sigue bien", "abre" not in escritorio() and portal.poll() is None)
    print((DATOS.parent / f"{N}.log").read_text()[-1500:])
finally:
    if portal:
        matar()
    quitar()
print("Formas de abrir con máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
