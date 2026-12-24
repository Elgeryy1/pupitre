"""Traer un centro pequeño de verdad y arrancar su plantilla, contra una instancia con su libvirt.
No se ha ejecutado al escribirlo.

Crea antes la instancia (bash pruebas/instancia.sh nueva mudanza 8099), entra como administrador y saca una clave de la
API en «Cuenta → API». Hace falta un qcow2 pequeño que arranque, completo (sin disco base), y la carpeta «mudanza» de
los datos de esa instancia (o la de VDI_MUDANZA), vacía y legible por el portal.

    CLAVE=vdi_… DISCO=/ruta/al/disco.qcow2 CARPETA=/ruta/de/los/datos/mudanza URL=http://127.0.0.1:8099 \
        python3 pruebas/real_mudanza_centro.py

Escribe allí mudanza.json y el disco, ensaya, trae, repite (no debe crear nada), crea un escritorio con la plantilla
traída, lo enciende, guarda una captura (hay que mirarla: debe verse el sistema arrancado), lo elimina y deshace la
mudanza. Con UEFI=si y SO=win10 para un Windows. No borra la carpeta.
"""
import hashlib
import json
import os
import pathlib
import shutil
import tempfile
import time
import urllib.error
import urllib.request

URL, CLAVE = os.environ.get("URL", "http://127.0.0.1:8099"), os.environ["CLAVE"]
DISCO, CARPETA = pathlib.Path(os.environ["DISCO"]), pathlib.Path(os.environ["CARPETA"])
SO, UEFI = os.environ.get("SO", "linux"), os.environ.get("UEFI", "no")
FOTOS = pathlib.Path(os.environ.get("FOTOS", tempfile.mkdtemp(prefix="mudanza-fotos-")))
FOTOS.mkdir(parents=True, exist_ok=True)


def pide(metodo, ruta, datos=None, crudo=False):
    cabeceras = {"Authorization": "Bearer " + CLAVE, "Content-Type": "application/json"}
    cuerpo = None if datos is None else json.dumps(datos).encode()
    r = urllib.request.Request(URL + "/api/" + ruta, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        with urllib.request.urlopen(r, timeout=600) as x:
            return x.read() if crudo else json.load(x)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def espera(que, f, segundos=3600):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(2)
    raise SystemExit("Se ha pasado el tiempo: " + que)


def acabada():
    v = pide("GET", "mudanza-centro")
    if v["obra"]["estado"] not in ("trayendo", "acabada"):
        raise SystemExit(f"La mudanza se ha parado: {v['obra']}")
    return v["obra"]["estado"] == "acabada" and v


def traer():
    e = pide("POST", "mudanza-centro/ensayo", {})
    print("   ensayo:", e["resumen"])
    for x in e["lineas"]:
        if x["que"] != "nuevo" or x["avisos"]:
            print("     ", x["tipo"], x["nombre"], x["que"], x["motivo"], x["avisos"])
    pide("POST", "mudanza-centro/traer", {"huella": e["huella"]})
    v = espera("la mudanza", acabada)
    print("   mudanza:", v["resumen"])
    return v


def escritorio(i):
    return next((e for e in pide("GET", "estado")["escritorios"] if e["id"] == i), None)


def main():
    CARPETA.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DISCO, CARPETA / "real.qcow2")
    with (CARPETA / "real.qcow2").open("rb") as f:
        suma = hashlib.file_digest(f, "sha256").hexdigest()
    marca = time.strftime("%H%M%S")
    (CARPETA / "mudanza.json").write_text(json.dumps({
        "version": 1, "origen": "prueba-real-" + marca,
        "categorias": [{"id": "c", "nombre": "Prueba " + marca}],
        "grupos": [{"id": "g", "nombre": "Prueba", "categoria": "c", "docentes": ["d"]}],
        "personas": [{"id": "d", "usuario": "profe" + marca, "nombre": "Docente de prueba", "rol": "docente", "categoria": "c"},
                     {"id": "a", "usuario": "al" + marca, "nombre": "Alumna de prueba", "rol": "alumno", "grupo": "g"}],
        "plantillas": [{"id": "t", "nombre": "Traída " + marca, "dueno": "d", "so": SO, "uefi": UEFI,
                        "compartida": [{"con": "grupo", "valor": "g"}],
                        "disco": {"archivo": "real.qcow2", "bytes": (CARPETA / "real.qcow2").stat().st_size, "sha256": suma}}],
        "despliegues": [{"id": "x", "nombre": "Clase " + marca, "dueno": "d", "para": [{"con": "grupo", "valor": "g"}],
                         "escritorios": [{"nombre": "Equipo", "plantilla": "t", "ram": 2048, "cpu": 2, "red": "internet"}]}],
    }), "utf-8")
    print("== primera vez")
    assert traer()["resumen"]["no"] == 0
    print("== repetida")
    assert traer()["resumen"]["nuevo"] == 0
    t = next(t for t in pide("GET", "estado")["plantillas"] if t["nombre"] == "Traída " + marca)
    print("== arrancar la plantilla traída")
    e = pide("POST", "escritorios", {"nombre": "Prueba " + marca, "plantilla": t["id"], "ram": 2048, "cpu": 2, "red": "internet"})["id"]
    espera("la creación", lambda: escritorio(e)["estado"] == "apagado")
    pide("POST", f"escritorios/{e}/encender", {})
    espera("el encendido", lambda: escritorio(e)["estado"] == "listo")
    time.sleep(int(os.environ.get("ARRANQUE", "90")))
    foto = FOTOS / "traida.jpg"
    foto.write_bytes(pide("GET", f"escritorios/{e}/captura", crudo=True))
    print("   mira la captura:", foto)
    pide("POST", f"escritorios/{e}/forzar", {})
    espera("el apagado", lambda: escritorio(e)["estado"] == "apagado")
    pide("DELETE", f"escritorios/{e}")
    espera("el borrado", lambda: (x := escritorio(e)) is None or x["estado"] == "papelera")
    print("== deshacer")
    print("  ", pide("POST", "mudanza-centro/deshacer", {"confirma": True}))
    print("Terminado. Si algo no se ha podido quitar (por la papelera), vacíala y deshaz otra vez. Borra", CARPETA)


main()
