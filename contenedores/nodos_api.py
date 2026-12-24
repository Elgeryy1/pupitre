#!/usr/bin/env python3
"""Lo llama nodos.sh: crea la cuenta de administración y da de alta los nodos, comprobando la huella de cada uno.
La contraseña se pide aquí, a quien lo lanza, y no se guarda."""
import getpass
import http.cookiejar
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

N = int(sys.argv[1])


def ajuste(clave, si_no):
    v = [x.split("=", 1)[1] for x in Path(".env").read_text().splitlines() if x.startswith(clave + "=")]
    return v[-1] if v and v[-1] else si_no


puerto = ajuste("PUPITRE_PUERTO", "443")
URL = "https://127.0.0.1" + ("" if puerto == "443" else ":" + puerto)
# Se habla con la propia máquina; el certificado es el que acaba de crear esta instalación.
sin_verificar = ssl.create_default_context()
sin_verificar.check_hostname, sin_verificar.verify_mode = False, ssl.CERT_NONE
web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=sin_verificar),
                                  urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def pedir(metodo, ruta, datos=None):
    r = urllib.request.Request(f"{URL}/api/{ruta}", json.dumps(datos).encode() if datos is not None else None,
                               {"Origin": URL, "Content-Type": "application/json"}, method=metodo)
    try:
        with web.open(r, timeout=30) as x:
            return json.load(x)
    except urllib.error.HTTPError as e:
        try:
            motivo = json.load(e).get("error", "")
        except ValueError:
            motivo = ""
        raise SystemExit(f"MAL: el portal contesta {e.code} a {metodo} {ruta}. {motivo}") from None


def hecho():
    """Todos los nodos conectados: no hace falta volver a entrar."""
    return Path("nodos/dados-de-alta").exists() and Path("nodos/dados-de-alta").read_text() == str(N)


def entrar():
    codigo = Path(ajuste("PUPITRE_DATOS", "./datos")) / "portal/codigo-instalacion"
    usuario = os.environ.get("PUPITRE_USUARIO", "admin")
    if codigo.exists():
        print(f"Se crea la cuenta de administración «{usuario}».")
        while True:
            clave = getpass.getpass("Contraseña nueva (10 letras o más): ")
            if len(clave) >= 10 and clave == getpass.getpass("Repítela: "):
                break
            print("No vale o no coincide.")
        pedir("POST", "configurar", {"codigo": codigo.read_text().strip(), "usuario": usuario, "nombre": "Administración",
                                     "clave": clave})
    else:
        clave = getpass.getpass(f"Contraseña de «{usuario}»: ")
    pedir("POST", "entrar", {"usuario": usuario, "clave": clave})


def buscar(direccion):
    return next((n for n in pedir("GET", "nodos")["nodos"] if n["direccion"] == direccion), None)


def esperar(direccion, estados, segundos=180):
    fin = time.monotonic() + segundos
    while True:
        n = buscar(direccion)
        if n["estado"] in estados:
            return n
        if time.monotonic() > fin:
            raise SystemExit(f"MAL: {direccion} sigue «{n['estado']}»: {n['aviso']}")
        time.sleep(3)


def alta(i):
    nombre, direccion = f"nodo{i}", f"nodo@nodo{i}:2222"
    if not buscar(direccion):
        pedir("POST", "nodos", {"nombre": nombre, "direccion": direccion, "ram": 2048})
    carpeta = Path(f"nodos/{nombre}/nodo")
    publica = pedir("GET", "nodos")["clave"] + "\n"
    destino = carpeta / "portal.pub"
    if not destino.exists() or destino.read_text() != publica:
        destino.write_text(publica)
        os.chown(destino, 10004, 10001)
        destino.chmod(0o600)
        nodo = ["docker", "compose", "-p", f"pupitre-{nombre}", "--env-file", f"nodos/{nombre}.env", "-f", "compose.nodo.yaml"]
        subprocess.run([*nodo, "restart", "nodo"], check=True)
        subprocess.run([*nodo, "up", "-d", "--wait", "--wait-timeout", "300"], check=True)
    n = esperar(direccion, ("conectado", "por-confirmar", "identidad"))
    if n["estado"] != "conectado":
        # La huella que dice el nodo en su carpeta tiene que ser la que ve el portal por la red.
        suya = subprocess.run(["ssh-keygen", "-lf", str(carpeta / "maquina.pub")], check=True, capture_output=True,
                              text=True).stdout.split()[1]
        if n["huella"] != suya:
            raise SystemExit(f"MAL: {nombre} presenta {n['huella']} y su clave es {suya}. No se confirma.")
        print(f"{nombre}: huella comprobada, {suya}")
        pedir("POST", f"nodos/{n['id']}/confirmar", {"huella": suya})
    esperar(direccion, ("conectado",))
    print(f"{nombre}: conectado.")


if hecho():
    print("La cuenta y los nodos ya estaban.")
else:
    entrar()
    for i in range(1, N + 1):
        alta(i)
    Path("nodos/dados-de-alta").write_text(str(N))
