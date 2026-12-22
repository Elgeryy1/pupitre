"""Un libvirt que deja de contestar no debe dejar mudo el portal. Solo lee: habla con libvirt a través de un paso que se congela. Uso: python pruebas/real_libvirt.py"""
import os, pathlib, socket, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from vdi import motor

abierto, fallos = threading.Event(), 0; abierto.set()


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, nota, flush=True)
def pasa(a, b):
    try:
        while d := a.recv(65536): abierto.wait(); b.sendall(d)
    except OSError: pass
    for s in (a, b): s.close()
def tarda(f):
    t = time.monotonic()
    try: r = f()
    except Exception as err: r = err
    return r, time.monotonic() - t


with tempfile.TemporaryDirectory() as d:
    s = socket.socket(socket.AF_UNIX); s.bind(d + "/paso"); s.listen(20)
    def acepta():
        while True:
            a, b = s.accept()[0], socket.socket(socket.AF_UNIX); b.connect("/run/libvirt/libvirt-sock")
            for x in ((a, b), (b, a)): threading.Thread(target=pasa, args=x, daemon=True).start()
    threading.Thread(target=acepta, daemon=True).start()
    motor.URI = f"qemu+unix:///system?socket={d}/paso"; m = motor.Motor("vdinadie")
    n, t = tarda(m.en_marcha); ok("contesta", isinstance(n, set), f"{t:.2f} s")
    time.sleep(20); n, t = tarda(m.en_marcha); ok("en reposo la conexión aguanta", isinstance(n, set) and t < 1, f"{t:.2f} s")
    abierto.clear(); r, t = tarda(m.en_marcha); ok("congelado: la llamada pendiente falla sola", isinstance(r, Exception) and t < 35, f"{t:.0f} s, {r}")
    r, t = tarda(m.en_marcha); ok("y las siguientes, al momento", isinstance(r, Exception) and t < 11, f"{t:.1f} s, {r}")
    r, t = tarda(m.en_marcha); ok("sin gastar más hilos", isinstance(r, Exception) and t < 1 and threading.active_count() < 12, f"{t:.1f} s, {threading.active_count()} hilos")
    abierto.set(); time.sleep(3); n, t = tarda(m.en_marcha); ok("al volver, se recupera solo", isinstance(n, set), f"{t:.2f} s, {n if isinstance(n, Exception) else ''}")
print("FALLOS", fallos, flush=True); os._exit(bool(fallos))      # el paso vive en este proceso: al cerrar ya no habría quien contestara
