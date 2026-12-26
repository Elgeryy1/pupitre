"""Llevar una plantilla de un portal de Rust a otro, con libvirt de verdad y de principio a fin.

Solo en una máquina desechable: importa la plantilla de fábrica en el almacén, crea dos instancias (`instancia.sh`) y las quita.

    VDI_PRUEBA_PORTAL=…/pupitre python3 pruebas/real_plantilla_viajera.py

BASE=disco qcow2 pequeño con agente y «vdi-listo» (por defecto ~/vdi/construir/debian13-xfce.qcow2). DEJAR=1 no quita nada.

En el primer portal enciende un escritorio de fábrica, deja algo dentro y lo guarda como plantilla. La saca, corta la descarga por
la mitad, la reanuda, comprueba que el disco va sin capas y con sus resúmenes, la sube al segundo, la guarda, enciende dos
escritorios y mira dentro que está lo dejado y que cada uno tiene su identidad.
"""
import hashlib
import json
import os
import pathlib
import secrets
import sqlite3
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
BIN = os.environ["VDI_PRUEBA_PORTAL"]
BASE = os.environ.get("BASE", str(pathlib.Path.home() / "vdi/construir/debian13-xfce.qcow2"))
FOTOS = pathlib.Path(os.environ.get("FOTOS", tempfile.mkdtemp(prefix="viajera-fotos-")))
FOTOS.mkdir(parents=True, exist_ok=True)
PORTALES = {"A": ("viajeraa", 8146), "B": ("viajerab", 8147)}
VIRSH = ["virsh", "-c", "qemu:///system"]
CLAVES = {}


def url(portal):
    return f"http://127.0.0.1:{PORTALES[portal][1]}"


def datos_de(portal):
    return pathlib.Path.home() / "vdi/instancias" / PORTALES[portal][0]


def abre(portal, metodo, ruta, datos=None, cuerpo=None, **mas):
    cabeceras = {"Origin": url(portal), "Content-Type": "application/json" if cuerpo is None else "application/octet-stream", **CLAVES.get(portal, {}), **mas}
    if cuerpo is None and (datos is not None or metodo == "POST"):
        cuerpo = json.dumps(datos or {}).encode()
    r = urllib.request.Request(url(portal) + "/api/" + ruta, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        return urllib.request.urlopen(r, timeout=600)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{portal} {metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def pide(portal, metodo, ruta, datos=None, **k):
    with abre(portal, metodo, ruta, datos, **k) as r:
        return json.load(r)


def entrar(portal):
    """Pone la administración con el código de instalación y saca una clave de la API, como en «Cuenta → API»."""
    clave = secrets.token_urlsafe(18)
    codigo = (datos_de(portal) / "codigo-instalacion").read_text().strip()
    with abre(portal, "POST", "configurar", {"codigo": codigo, "usuario": "admin", "nombre": "Administración", "clave": clave}) as r:
        CLAVES[portal] = {"Cookie": r.headers["Set-Cookie"].split(";")[0]}
    k = pide(portal, "POST", "acceso/claves", {"nombre": "Prueba real", "permiso": "todo", "dias": 7, "clave": clave})["clave"]
    CLAVES[portal] = {"Authorization": "Bearer " + k}


def espera(que, f, segundos=1800):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(2)
    raise SystemExit("Se ha pasado el tiempo: " + que)


def viaje(portal, i):
    t = next((t for t in pide(portal, "GET", "viajeras")["viajeras"] if t["id"] == i), None)
    if t and t["estado"] == "error":
        raise SystemExit("Error: " + t["aviso"])
    return t


def estado(portal, que, i):
    return next((e for e in pide(portal, "GET", "estado")[que] if e["id"] == i), None)


def uuid_de(portal, i):
    with sqlite3.connect(datos_de(portal) / "portal.db", timeout=10) as db:
        return db.execute("SELECT uuid FROM escritorios WHERE id=?", (i,)).fetchone()[0]


def dentro(portal, i, guion):
    """Ejecuta dentro del escritorio por su agente."""
    dominio = uuid_de(portal, i)

    def ga(orden, **a):
        r = subprocess.run([*VIRSH, "qemu-agent-command", dominio, json.dumps({"execute": orden, "arguments": a})], capture_output=True, text=True)
        return json.loads(r.stdout)["return"] if r.returncode == 0 else None

    import base64
    p = espera("el agente", lambda: ga("guest-exec", path="/bin/sh", arg=["-c", guion], **{"capture-output": True}), 120)
    r = espera("la orden", lambda: (x := ga("guest-exec-status", pid=p["pid"])) and x["exited"] and x, 120)
    assert r["exitcode"] == 0, (guion, r)
    return base64.b64decode(r.get("out-data", "")).decode().strip()


IDENTIDAD = "cat /etc/machine-id; hostname; cat /etc/ssh/ssh_host_*.pub 2>/dev/null | awk '{print $2}' || true"


def identidad(portal, i):
    maquina, nombre, *ssh = dentro(portal, i, IDENTIDAD).split("\n")
    assert len(maquina) == 32, maquina
    return maquina, nombre, set(ssh)


def encendido(portal, plantilla, nombre, ram=1536):
    e = pide(portal, "POST", "escritorios", {"nombre": nombre, "plantilla": plantilla, "ram": ram, "cpu": 2, "red": "internet", "encender": True})["id"]
    try:
        espera("que arranque " + nombre, lambda: (x := estado(portal, "escritorios", e)) and x["estado"] == "listo" and x, 900)
    except SystemExit:
        x = estado(portal, "escritorios", e) or {}
        print("    se quedó en:", {k: x.get(k) for k in ("estado", "aviso", "paso")}, flush=True)
        subprocess.run([*VIRSH, "list", "--all"])
        subprocess.run([*VIRSH, "screenshot", uuid_de(portal, e), str(FOTOS / "atascado.png")])
        subprocess.run(["free", "-m"])
        subprocess.run(["journalctl", "--user", "-u", "vdi-" + PORTALES[portal][0], "--no-pager", "-o", "cat", "-n", "15"])
        raise
    return e


def preparar():
    env = {**os.environ, "PUPITRE_LIBVIRT": "qemu:///system"}
    subprocess.run([BIN, "instalar", "preparar"], env=env, check=True)
    subprocess.run([BIN, "instalar", "plantilla", BASE], env=env, check=True)
    for portal, (nombre, puerto) in PORTALES.items():
        instancia("nueva", nombre, puerto)
        entrar(portal)


def instancia(que, nombre, puerto):
    env = {**os.environ, "PAPELERA": "no", "RAM": os.environ.get("RAM", "4096")}
    subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), que, nombre, str(puerto)], env=env, check=True, cwd=AQUI)


def prueba(t):
    print("== Preparar la plantilla en el primer portal", flush=True)
    origen = encendido("A", "debian13xfce", "Modelo")
    dentro("A", origen, "echo dejado-en-el-modelo > /home/marca.txt; ssh-keygen -A >/dev/null; sync")
    suyo = identidad("A", origen)
    assert suyo[2], "el modelo tiene que tener claves SSH para poder comparar"
    nombre = "Viajera de prueba"
    pide("A", "POST", "plantillas", {"nombre": nombre, "detalle": "Con algo dentro", "escritorio": origen})

    def guardada():
        x = next(x for x in pide("A", "GET", "estado")["plantillas"] if x["nombre"] == nombre)
        assert x["estado"] != "error", x
        return x["estado"] == "lista" and x["id"]

    plantilla = espera("el guardado", guardada)

    print("== Sacar", flush=True)
    i = pide("A", "POST", f"plantillas/{plantilla}/sacar", {"practicas": True})["id"]
    listo = espera("la preparación", lambda: (x := viaje("A", i)) and x["estado"] == "listo" and x)
    print("   ", listo["tam"], "bytes")
    archivo = t / "plantilla.pupitre-plantilla"
    mitad = listo["tam"] // 2
    with abre("A", "GET", f"viajeras/{i}/archivo") as r, archivo.open("wb") as f:
        while f.tell() < mitad and (x := r.read(min(1 << 20, mitad - f.tell()))):
            f.write(x)
    print("    cortada en", archivo.stat().st_size)
    with abre("A", "GET", f"viajeras/{i}/archivo", Range=f"bytes={mitad}-") as r, archivo.open("ab") as f:
        assert r.status == 206, r.status
        while x := r.read(1 << 20):
            f.write(x)
    assert archivo.stat().st_size == listo["tam"]
    with tarfile.open(archivo) as a:
        assert a.getnames()[0] == "pupitre.json", a.getnames()
        indice = json.load(a.extractfile("pupitre.json"))
        for p in indice["partes"]:
            h = hashlib.sha256()
            with a.extractfile(p["nombre"]) as f:
                while x := f.read(1 << 20):
                    h.update(x)
            assert h.hexdigest() == p["sha256"], p["nombre"]
        a.extract("disco.qcow2", t, filter="data")
    info = json.loads(subprocess.check_output(["qemu-img", "info", "--output=json", str(t / "disco.qcow2")]))
    assert "backing-filename" not in info and info["virtual-size"] == indice["tam"], info
    subprocess.run(["qemu-img", "check", str(t / "disco.qcow2")], check=True)
    (t / "disco.qcow2").unlink()
    print("    partes:", [p["nombre"] for p in indice["partes"]])
    pide("A", "DELETE", f"viajeras/{i}")

    print("== Traer", flush=True)
    r = pide("B", "POST", "viajeras", {"archivo": archivo.name, "tam": archivo.stat().st_size})
    with archivo.open("rb") as f:
        desde = 0
        while trozo := f.read(r["trozo"]):
            desde = pide("B", "PUT", f"viajeras/{r['id']}/datos?desde={desde}", cuerpo=trozo)["recibido"]
    j = r["id"]
    listo = espera("la comprobación", lambda: (x := viaje("B", j)) and x["estado"] == "listo" and x)
    print("    trae:", listo["info"])
    nueva = pide("B", "POST", f"viajeras/{j}/guardar", {"nombre": "Traída de fuera"})["id"]
    espera("el guardado", lambda: viaje("B", j) is None)
    p = estado("B", "plantillas", nueva)
    assert p and p["estado"] == "lista", p

    print("== Dos escritorios en el segundo portal", flush=True)
    vistos = []
    for n in (1, 2):
        e = encendido("B", nueva, f"Viajera {n}", indice["ram"])
        assert dentro("B", e, "cat /home/marca.txt") == "dejado-en-el-modelo"
        vistos.append(identidad("B", e))
        time.sleep(5)
        foto = FOTOS / f"escritorio-{n}.jpg"
        with abre("B", "GET", f"escritorios/{e}/captura") as r:
            foto.write_bytes(r.read())
        print("    captura:", foto)
        # Uno detrás de otro: el portal se guarda 3 GB libres y en una máquina de pruebas de 6 GB no caben los dos a la vez.
        pide("B", "POST", f"escritorios/{e}/forzar")
        espera("que se apague Viajera " + str(n), lambda: estado("B", "escritorios", e)["estado"] == "apagado", 120)
    maquinas = {suyo[0], vistos[0][0], vistos[1][0]}
    assert len(maquinas) == 3, ("machine-id repetido", maquinas)
    for v in vistos:
        assert not v[2] & suyo[2], "lleva las claves SSH del modelo"
    assert not (vistos[0][2] & vistos[1][2]), "comparten claves SSH"
    print("    machine-id distintos; claves SSH de cada uno:", [len(v[2]) for v in vistos])
    print("    nombre de la máquina:", suyo[1], vistos[0][1], vistos[1][1])
    print("BIEN")


def main():
    preparar()
    try:
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMPORAL", pathlib.Path.home() / "vdi")) as t:  # no en /tmp: no caben los discos
            prueba(pathlib.Path(t))
    finally:
        if not os.environ.get("DEJAR"):
            for nombre, puerto in PORTALES.values():
                instancia("quitar", nombre, puerto)


main()
