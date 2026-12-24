"""Llevar una plantilla de un portal a otro con libvirt de verdad. No se ha ejecutado al escribirlo.

Crea dos instancias y entra en cada una como administrador para sacar una clave de la API en «Cuenta → API»:

    bash pruebas/instancia.sh nueva viajera-a 8146
    bash pruebas/instancia.sh nueva viajera-b 8147

En la primera prepara la plantilla: un escritorio, con algo dentro (un archivo en el escritorio, por ejemplo), guardado como
plantilla. Mejor si cuelga de otra, que es lo normal. Hacen falta qemu-img y sitio para dos veces su disco.

    URL_A=http://127.0.0.1:8146 CLAVE_A=vdi_… URL_B=http://127.0.0.1:8147 CLAVE_B=vdi_… PLANTILLA="Mi plantilla" \
        python3 pruebas/real_plantilla_viajera.py

Saca el archivo, lo descarga cortándolo por la mitad y reanudando, comprueba que el disco va sin capas y con sus resúmenes,
lo sube al otro portal, lo guarda, crea dos escritorios, los enciende y deja una captura de cada uno. Hay que mirarlas:
tiene que verse lo que dejaste dentro. Y dentro, a mano: que los dos tengan distinto «machine-id», claves SSH y nombre si la
plantilla se había guardado desde un escritorio encendido (una instalada de un ISO no se limpia sola, ni aquí ni antes).
"""
import hashlib
import json
import os
import pathlib
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

PORTALES = {x: (os.environ[f"URL_{x}"], os.environ[f"CLAVE_{x}"]) for x in "AB"}
NOMBRE = os.environ["PLANTILLA"]
FOTOS = pathlib.Path(os.environ.get("FOTOS", tempfile.mkdtemp(prefix="viajera-fotos-")))
FOTOS.mkdir(parents=True, exist_ok=True)


def abre(portal, metodo, ruta, datos=None, cuerpo=None, **mas):
    url, clave = PORTALES[portal]
    cabeceras = {"Authorization": "Bearer " + clave, "Content-Type": "application/json" if cuerpo is None else "application/octet-stream", **mas}
    if datos is not None or metodo == "POST":
        cuerpo = json.dumps(datos or {}).encode()
    r = urllib.request.Request(url + "/api/" + ruta, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        return urllib.request.urlopen(r, timeout=600)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{portal} {metodo} {ruta}: {e.code} {e.read().decode(errors='replace')}")


def pide(portal, metodo, ruta, datos=None, **k):
    with abre(portal, metodo, ruta, datos, **k) as r:
        return json.load(r)


def espera(que, f, segundos=3600):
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


def main():
    plantilla = next((p for p in pide("A", "GET", "estado")["plantillas"] if p["nombre"] == NOMBRE), None)
    if not plantilla:
        raise SystemExit(f"En el primer portal no hay ninguna plantilla «{NOMBRE}».")
    print("== Sacar", NOMBRE, flush=True)
    i = pide("A", "POST", f"plantillas/{plantilla['id']}/sacar", {"practicas": True})["id"]
    listo = espera("la preparación", lambda: (x := viaje("A", i)) and x["estado"] == "listo" and x)
    print("   ", listo["tam"], "bytes")
    with tempfile.TemporaryDirectory(dir=os.environ.get("TEMPORAL")) as t:
        t = pathlib.Path(t)
        archivo = t / "plantilla.pupitre-plantilla"
        mitad = listo["tam"] // 2
        with abre("A", "GET", f"viajeras/{i}/archivo") as r, archivo.open("wb") as f:
            while f.tell() < mitad and (x := r.read(min(1 << 20, mitad - f.tell()))):
                f.write(x)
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
    nueva = pide("B", "POST", f"viajeras/{j}/guardar", {"nombre": ("Traída " + NOMBRE)[:40]})["id"]
    espera("el guardado", lambda: viaje("B", j) is None)
    p = estado("B", "plantillas", nueva)
    assert p and p["estado"] == "lista", p

    escritorios = []
    for n in (1, 2):
        e = pide("B", "POST", "escritorios", {"nombre": f"Viajera {n}", "plantilla": nueva, "ram": indice["ram"], "cpu": indice["cpu"], "red": "internet", "encender": True})["id"]
        espera("el escritorio", lambda: (x := estado("B", "escritorios", e)) and x["estado"] == "listo")
        escritorios.append(e)
    time.sleep(int(os.environ.get("ARRANQUE", "90")))
    for n, e in enumerate(escritorios, 1):
        foto = FOTOS / f"escritorio-{n}.jpg"
        with abre("B", "GET", f"escritorios/{e}/captura") as r:
            foto.write_bytes(r.read())
        print("    mira la captura:", foto)
    print("Terminado. Los dos escritorios siguen encendidos en el segundo portal para mirarlos por dentro. Capturas en", FOTOS)


main()
