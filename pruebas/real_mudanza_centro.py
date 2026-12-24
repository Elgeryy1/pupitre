"""Traer un centro de un Pupitre a otro, con libvirt de verdad y de principio a fin.

Solo en una máquina desechable: importa la plantilla de fábrica en el almacén y monta dos portales de Rust, que al acabar quita.

    VDI_PRUEBA_PORTAL=…/pupitre python3 pruebas/real_mudanza_centro.py

BASE=disco qcow2 pequeño con agente y «vdi-listo» (por defecto ~/vdi/construir/debian13-xfce.qcow2). DEJAR=1 no quita nada.

En el primer portal monta un centro de mentira (personas, grupos, red, plantilla y despliegues), lo saca con «pupitre centro sacar»
y en el segundo lo ensaya sin tocar nada, lo trae, mata el portal a media copia, sigue y comprueba que no queda nada repetido ni a
medias. Al final enciende un escritorio de la plantilla traída y deshace.
"""
import base64
import hashlib
import json
import os
import pathlib
import secrets
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
BIN = os.environ["VDI_PRUEBA_PORTAL"]
BASE = os.environ.get("BASE", str(pathlib.Path.home() / "vdi/construir/debian13-xfce.qcow2"))
FOTOS = pathlib.Path(os.environ.get("FOTOS", tempfile.mkdtemp(prefix="mudanza-fotos-")))
FOTOS.mkdir(parents=True, exist_ok=True)
PORTALES = {"A": ("mudanzaa", 8148), "B": ("mudanzab", 8149)}
VIRSH = ["virsh", "-c", "qemu:///system"]
CLAVES, EN_MARCHA = {}, {}


def url(portal):
    return f"http://127.0.0.1:{PORTALES[portal][1]}"


def datos_de(portal):
    return pathlib.Path.home() / "vdi/instancias" / PORTALES[portal][0]


def entorno(portal):
    nombre, puerto = PORTALES[portal]
    return {**os.environ, "PUPITRE_MODO": "solo", "PUPITRE_LIBVIRT": "qemu:///system", "PUPITRE_WEB": str(AQUI / "web"), "VDI_PRUEBA_COMPARTIDA": "1",
            "VDI_DATOS": str(datos_de(portal)), "VDI_PREFIJO": "vdi" + nombre, "VDI_FILTRO": f"vdi{nombre}-alumno", "VDI_PUERTO": str(puerto),
            "VDI_RAM_MAX": os.environ.get("RAM", "4096")}


def arrancar(portal):
    datos_de(portal).mkdir(parents=True, exist_ok=True)
    registro = (datos_de(portal).parent / f"{PORTALES[portal][0]}.log").open("ab")
    EN_MARCHA[portal] = p = subprocess.Popen([BIN], env=entorno(portal), stdout=registro, stderr=registro, cwd=AQUI)

    def contesta():
        assert p.poll() is None, f"el portal {portal} ha terminado; mira {registro.name}"
        try:
            urllib.request.urlopen(url(portal) + "/api/yo", timeout=5)
            return True
        except OSError:
            return False

    espera("que arranque el portal " + portal, contesta, 60)


def parar(portal, senal=signal.SIGTERM):
    if p := EN_MARCHA.pop(portal, None):
        p.send_signal(senal)
        p.wait(60)


def pide(portal, metodo, ruta, datos=None, crudo=False, galletas=False):
    cabeceras = {"Origin": url(portal), "Content-Type": "application/json", **CLAVES.get(portal, {})}
    cuerpo = json.dumps(datos or {}).encode() if datos is not None or metodo == "POST" else None
    r = urllib.request.Request(url(portal) + "/api/" + ruta, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        with urllib.request.urlopen(r, timeout=600) as x:
            if galletas:
                return x.headers["Set-Cookie"].split(";")[0]
            return x.read() if crudo else json.load(x)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{portal} {metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def entrar(portal):
    """Pone la administración con el código de instalación y saca una clave de la API, como en «Cuenta → API»."""
    clave = secrets.token_urlsafe(18)
    codigo = (datos_de(portal) / "codigo-instalacion").read_text().strip()
    CLAVES[portal] = {"Cookie": pide(portal, "POST", "configurar", {"codigo": codigo, "usuario": "admin", "nombre": "Administración", "clave": clave}, galletas=True)}
    k = pide(portal, "POST", "acceso/claves", {"nombre": "Prueba real", "permiso": "todo", "dias": 7, "clave": clave})["clave"]
    CLAVES[portal] = {"Authorization": "Bearer " + k}


def espera(que, f, segundos=1800):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(1)
    raise SystemExit("Se ha pasado el tiempo: " + que)


def acabada(portal):
    v = pide(portal, "GET", "mudanza-centro")
    if v["obra"]["estado"] not in ("trayendo", "acabada"):
        raise SystemExit(f"La mudanza se ha parado: {v['obra']}")
    return v["obra"]["estado"] == "acabada" and v


def mirar(portal, consulta):
    with sqlite3.connect(datos_de(portal) / "portal.db", timeout=10) as db:
        return db.execute(consulta).fetchall()


def cuentas(portal):
    tablas = ("personas", "categorias", "grupos", "plantillas", "redes", "despliegues", "despliegue_piezas", "docencia", "compartido", "mudanza_origen")
    return {t: mirar(portal, f"SELECT COUNT(*) FROM {t}")[0][0] for t in tablas}


def discos(portal):
    """Los volúmenes del almacén que son de ese portal."""
    subprocess.run([*VIRSH, "pool-refresh", "vdi"], capture_output=True)
    r = subprocess.run([*VIRSH, "vol-list", "vdi"], capture_output=True, text=True, check=True)
    prefijo = "vdi" + PORTALES[portal][0] + "-"
    return sorted(x.split()[0] for x in r.stdout.splitlines() if x.split() and x.split()[0].startswith(prefijo))


def dentro(portal, i, guion):
    """Ejecuta dentro del escritorio por su agente."""
    dominio = mirar(portal, f"SELECT uuid FROM escritorios WHERE id='{i}'")[0][0]

    def ga(orden, **a):
        r = subprocess.run([*VIRSH, "qemu-agent-command", dominio, json.dumps({"execute": orden, "arguments": a})], capture_output=True, text=True)
        return json.loads(r.stdout)["return"] if r.returncode == 0 else None

    p = espera("el agente", lambda: ga("guest-exec", path="/bin/sh", arg=["-c", guion], **{"capture-output": True}), 120)
    r = espera("la orden", lambda: (x := ga("guest-exec-status", pid=p["pid"])) and x["exited"] and x, 120)
    assert r["exitcode"] == 0, (guion, r)
    return base64.b64decode(r.get("out-data", "")).decode().strip()


def centro(carpeta):
    """El de mentira con el que se llena el primer portal."""
    carpeta.mkdir(parents=True)
    shutil.copyfile(BASE, carpeta / "real.qcow2")
    with (carpeta / "real.qcow2").open("rb") as f:
        suma = hashlib.file_digest(f, "sha256").hexdigest()
    personas = [{"id": "d", "usuario": "profe", "nombre": "Docente de prueba", "correo": "profe@centro.test", "rol": "docente", "categoria": "c"}]
    personas += [{"id": f"a{i}", "usuario": f"alumna{i}", "nombre": f"Alumna de prueba {i}", "rol": "alumno", "grupo": "g"} for i in range(30)]
    (carpeta / "mudanza.json").write_text(json.dumps({
        "version": 1, "origen": "semilla",
        "categorias": [{"id": "c", "nombre": "Informática"}],
        "grupos": [{"id": "g", "nombre": "SMX1", "categoria": "c", "docentes": ["d"]}],
        "personas": personas,
        "plantillas": [{"id": "t", "nombre": "Redes SMX1", "dueno": "d", "so": "", "uefi": "no",
                        "compartida": [{"con": "grupo", "valor": "g"}],
                        "disco": {"archivo": "real.qcow2", "bytes": (carpeta / "real.qcow2").stat().st_size, "sha256": suma}}],
        "redes": [{"id": "r", "nombre": "Prácticas", "grupo": "g", "dueno": "d", "rango": "192.168.50.0/24"}],
        "despliegues": [{"id": "x", "nombre": "Clase de redes", "dueno": "d", "para": [{"con": "grupo", "valor": "g"}],
                         "escritorios": [{"nombre": "Equipo", "plantilla": "t", "ram": 2048, "cpu": 2, "red": "internet"}]}],
    }), "utf-8")


def ensayar(portal, **pedido):
    e = pide(portal, "POST", "mudanza-centro/ensayo", pedido)
    print("    ensayo:", e["resumen"], e["bytes"], "bytes de discos")
    for x in e["lineas"]:
        if x["que"] not in ("nuevo", "ya") or x["avisos"]:
            print("     ", x["tipo"], x["nombre"], x["que"], x["motivo"], x["avisos"])
    return e


def traer(portal, **pedido):
    e = ensayar(portal, **pedido)
    pide(portal, "POST", "mudanza-centro/traer", {**pedido, "huella": e["huella"]})
    v = espera("la mudanza", lambda: acabada(portal))
    print("    mudanza:", v["resumen"])
    return v


def prueba(t):
    print("== Un centro de mentira en el primer portal", flush=True)
    centro(datos_de("A") / "mudanza")
    assert traer("A", tope=0)["resumen"]["no"] == 0
    # Otro despliegue con la de fábrica: también tiene que viajar, con su disco.
    grupo = mirar("A", "SELECT categoria||'/'||nombre FROM grupos WHERE nombre='SMX1'")[0][0]
    pide("A", "POST", "despliegues", {"nombre": "Clase de fábrica", "para": [{"con": "grupo", "valor": grupo}], "detalle": "",
                                      "piezas": [{"nombre": "Base", "plantilla": "debian13xfce", "ram": 2048, "cpu": 2, "red": "internet"}]})
    parar("A")

    print("== Sacarlo", flush=True)
    sacado = t / "sacado"
    subprocess.run([BIN, "centro", "sacar", str(sacado), "centro de prueba"], env=entorno("A"), check=True)
    m = json.loads((sacado / "mudanza.json").read_text("utf-8"))
    assert len(m["personas"]) == 32 and len(m["plantillas"]) == 2 and len(m["despliegues"]) == 2 and len(m["redes"]) == 1, {k: len(v) for k, v in m.items() if isinstance(v, list)}
    for x in m["plantillas"]:
        info = json.loads(subprocess.check_output(["qemu-img", "info", "--output=json", str(sacado / x["disco"]["archivo"])]))
        assert "backing-filename" not in info and (sacado / x["disco"]["archivo"]).stat().st_size == x["disco"]["bytes"], info
        subprocess.run(["qemu-img", "check", str(sacado / x["disco"]["archivo"])], check=True)

    print("== Ensayo en el segundo portal", flush=True)
    shutil.copytree(sacado, datos_de("B") / "mudanza")
    admin = {x["id"]: {"que": "emparejar"} for x in m["personas"] if x["usuario"] == "admin"}
    antes, habia = cuentas("B"), discos("B")
    e = ensayar("B", personas=admin, tope=40)
    assert e["resumen"]["no"] == 0 and e["resumen"]["conflicto"] == 0, e["resumen"]
    assert cuentas("B") == antes and discos("B") == habia, "el ensayo no toca nada"

    print("== Traer y matar el portal a media copia", flush=True)
    pide("B", "POST", "mudanza-centro/traer", {"personas": admin, "tope": 40, "huella": e["huella"]})
    v = espera("la copia a medias", lambda: (x := pide("B", "GET", "mudanza-centro")["obra"])["disco"] >= 30 and x, 600)
    parar("B", signal.SIGKILL)
    a_medias = discos("B")
    print("    matado al", v["disco"], "% de un disco; en el almacén:", a_medias, "en la cola:", mirar("B", "SELECT volumen FROM sobrantes"))
    arrancar("B")
    assert pide("B", "GET", "mudanza-centro")["obra"]["estado"] == "interrumpida"
    pide("B", "POST", "mudanza-centro/seguir", {})
    v = espera("la mudanza", lambda: acabada("B"))
    assert v["resumen"]["no"] == 0 and v["obra"]["hecho"] == v["obra"]["total"], (v["obra"], v["lineas"][:5])
    traido = cuentas("B")
    assert traido["personas"] == antes["personas"] + 31 and traido["plantillas"] == antes["plantillas"] + 2, (antes, traido)
    assert traido["despliegues"] == 2 and traido["redes"] == antes["redes"] + 1 and traido["grupos"] == antes["grupos"] + 1, traido

    def limpio():
        suyos = {x[0] for x in mirar("B", "SELECT volumen FROM plantillas WHERE volumen LIKE 'vdimudanzab-%'")}
        return not mirar("B", "SELECT volumen FROM sobrantes") and set(discos("B")) == suyos and len(suyos) == 2

    inicio = time.time()
    espera("que la limpieza quite el disco a medias", limpio, 300)
    print(f"    el disco a medias se ha quitado en {time.time() - inicio:.0f} s; quedan", discos("B"))

    print("== Repetir", flush=True)
    tras = discos("B")
    assert traer("B", personas=admin)["resumen"]["nuevo"] == 0
    assert cuentas("B") == traido and discos("B") == tras, "repetir no duplica"

    print("== Arrancar la plantilla traída", flush=True)
    plantilla = next(x for x in pide("B", "GET", "estado")["plantillas"] if x["nombre"] == "Redes SMX1")
    e = pide("B", "POST", "escritorios", {"nombre": "Traído", "plantilla": plantilla["id"], "ram": 2048, "cpu": 2, "red": "internet", "encender": True})["id"]

    def escritorio():
        return next((x for x in pide("B", "GET", "estado")["escritorios"] if x["id"] == e), None)

    espera("el encendido", lambda: (x := escritorio()) and x["estado"] == "listo", 900)
    assert dentro("B", e, "/usr/local/bin/vdi-listo") == "listo", "«listo» tiene que ser porque la sesión está pintada"
    time.sleep(10)
    foto = FOTOS / "traido.jpg"
    foto.write_bytes(pide("B", "GET", f"escritorios/{e}/captura", crudo=True))
    print("    captura:", foto)

    print("== Deshacer", flush=True)
    d = pide("B", "POST", "mudanza-centro/deshacer", {"confirma": True})
    print("   ", d)
    assert any("escritorios" in q["motivo"] for q in d["quedan"]), "lo que se usa se queda"
    print("BIEN")


def quitar():
    for portal in list(EN_MARCHA):
        parar(portal)
    for nombre, _ in PORTALES.values():
        x = "vdi" + nombre + "-"
        for d in subprocess.run([*VIRSH, "list", "--all", "--name"], capture_output=True, text=True).stdout.split():
            if d.startswith(x):
                subprocess.run([*VIRSH, "destroy", d], capture_output=True)
                subprocess.run([*VIRSH, "undefine", d, "--nvram", "--tpm"], capture_output=True)
        for linea in subprocess.run([*VIRSH, "vol-list", "vdi"], capture_output=True, text=True).stdout.splitlines():
            if linea.split() and linea.split()[0].startswith(x):
                subprocess.run([*VIRSH, "vol-delete", "--pool", "vdi", linea.split()[0]], capture_output=True)
        for f in subprocess.run([*VIRSH, "nwfilter-list"], capture_output=True, text=True).stdout.split():
            if f.startswith(x):
                subprocess.run([*VIRSH, "nwfilter-undefine", f], capture_output=True)
        shutil.rmtree(pathlib.Path.home() / "vdi/instancias" / nombre, ignore_errors=True)


def main():
    env = {**os.environ, "PUPITRE_LIBVIRT": "qemu:///system"}
    subprocess.run([BIN, "instalar", "preparar"], env=env, check=True)
    subprocess.run([BIN, "instalar", "plantilla", BASE], env=env, check=True)
    quitar()
    try:
        for portal in PORTALES:
            arrancar(portal)
            entrar(portal)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMPORAL", pathlib.Path.home() / "vdi")) as t:  # no en /tmp: no caben los discos
            prueba(pathlib.Path(t))
    finally:
        if not os.environ.get("DEJAR"):
            quitar()


main()
