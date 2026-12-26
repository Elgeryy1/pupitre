"""Prueba real de SPICE cifrado: escritorio Debian de verdad y remote-viewer (virt-viewer) abriendo el archivo que da el portal.
Antes: VDI_TLS=propio VDI_PUERTO_SPICE=8195 VDI_PUERTO_RDP=8196 RAM=4096 bash pruebas/instancia.sh nueva visores 8095
Uso: python pruebas/real_spice_tls.py. Necesita remote-viewer, xvfb-run y tcpdump (como root)."""
import os, pathlib, re, shutil, signal, socket, ssl, subprocess, sys, tempfile, time, urllib.request
import comun_visores as cv
from comun_visores import INST, PUERTO, DATOS, admin, escritorio, leer_vv, ok, Canal, PRINCIPAL

cv.URL = f"https://127.0.0.1:{PUERTO}"
raiz = os.environ.get("RAIZ") or next(DATOS.rglob("raiz.pem"))
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=raiz))))
a = admin()
i = escritorio(a)


def descargar():
    c, d = a(f"visores/{i}/programa", {})
    assert c == 200, d
    return d["contenido"]


def abrir(texto, segundos):
    """remote-viewer con ese archivo en una pantalla virtual. Devuelve lo que cuenta de sus canales."""
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "e.vv").write_text(texto)
    p = subprocess.Popen(["xvfb-run", "-a", "remote-viewer", "--spice-debug", str(d / "e.vv")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                         env={**os.environ, "G_MESSAGES_DEBUG": "all", "NO_AT_BRIDGE": "1"})
    try:
        salida = p.communicate(timeout=segundos)[0]
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM)
        salida = p.communicate(timeout=10)[0]
    shutil.rmtree(d, ignore_errors=True)
    return salida


texto = descargar()
vv = leer_vv(texto)
ok("el archivo pide cifrar", "tls-port" in vv and "port" not in vv and vv.get("ca", "").startswith("-----BEGIN") and "host-subject" in vv, sorted(vv))
puerto = vv["proxy"].rsplit(":", 1)[1]

# Lo que pasa por el cable mientras un programa de verdad está dentro
captura = pathlib.Path(tempfile.mkdtemp()) / "spice.pcap"
t = subprocess.Popen(["tcpdump", "-i", "lo", "-U", "-w", str(captura), "tcp", "port", puerto], stderr=subprocess.DEVNULL)
time.sleep(1)
salida = abrir(texto, 25)
time.sleep(1)
t.send_signal(signal.SIGINT)
t.wait(10)
abiertos = sorted(set(re.findall(r"(\w+-\d+:\d+): channel up", salida)))
ok("remote-viewer entra cifrado", any(x.startswith("main-") for x in abiertos) and any(x.startswith("display-") for x in abiertos), abiertos or salida[-1500:])
ok("llega la imagen del escritorio", re.search(r"surface.create|SURFACE_CREATE|create primary", salida, re.I) is not None)
cable = captura.read_bytes()
ok("por el cable va TLS y no SPICE en claro", len(cable) > 100000 and b"CONNECT pupitre-" in cable and b"REDQ" not in cable, (len(cable), cable.count(b"REDQ")))

# Con otro nombre de certificado el programa no sigue
salida = abrir(re.sub(r"(?m)^host-subject=.*$", "host-subject=2.5.4.3=impostor", descargar()), 15)
ok("otro nombre de certificado se rechaza", ": channel up" not in salida and re.search(r"verif|certificate|ssl", salida, re.I) is not None)

# Quien no cifra no pasa, aunque tenga una ficha buena
limpio = leer_vv(descargar())
try:
    Canal({**limpio, "port": limpio["tls-port"]}, PRINCIPAL, caps=0b111)
    ok("sin cifrar se corta", False)
except (ConnectionError, OSError, AssertionError) as err:
    ok("sin cifrar se corta", True, repr(err))

print("Fallos:", cv.malos)
sys.exit(bool(cv.malos))
