"""Disco lleno de verdad para QEMU, sin llenar el servidor: se le enchufa a un escritorio un disco que contesta «no queda sitio» a la primera
escritura. La máquina debe quedarse en pausa, el portal decirlo y seguir sola sin perder lo que escribía (que espere mientras no haya sitio está en test_costuras). Contra una instancia (INSTANCIA, PUERTO)."""
import contextlib, http.client, json, libvirt, os, pathlib, socket, sqlite3, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
from vdi.servicio import CONGELADO

INST, PUERTO = os.environ.get("INSTANCIA", "congelado"), int(os.environ.get("PUERTO", "8131"))
DATOS = pathlib.Path.home() / "vdi/instancias" / INST
m = Motor("vdi" + INST); malos, GALLETA, T0 = 0, "", time.time()


def ok(que, v, dato=""):
    global malos
    malos += not v
    print(f"{time.time() - T0:6.0f} s", "OK   " if v else "FALLO", que, dato, flush=True)


def bien(metodo, ruta, cuerpo=None):
    global GALLETA
    c = http.client.HTTPConnection("127.0.0.1", PUERTO, timeout=120)
    c.request(metodo, "/api/" + ruta, json.dumps(cuerpo or {}) if metodo == "POST" else None, {"Origin": f"http://127.0.0.1:{PUERTO}", "Cookie": GALLETA, "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read())
    if g := r.getheader("Set-Cookie"): GALLETA = g.split(";")[0]
    if r.status >= 300: raise SystemExit(f"{metodo} {ruta}: {r.status} {d}")
    return d


def fila(i):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.row_factory = sqlite3.Row
    f = db.execute("SELECT * FROM escritorios WHERE id=?", (i,)).fetchone(); db.close()
    return dict(f) if f else {"estado": None, "aviso": ""}


def espera(cond, plazo):
    fin = time.time() + plazo
    while time.time() < fin:
        if cond(): return True
        time.sleep(0.2)
    return False


bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), usuario="jefa", nombre="Jefa", clave="una clave larga"))
i = bien("POST", "escritorios", dict(nombre="Congelado", plantilla="debian13xfce", ram=1024, cpu=1, red="aislada", encender=True))["id"]
ok("el escritorio arranca", espera(lambda: fila(i)["estado"] == "listo", 180)); u = fila(i)["uuid"]
with socket.socket() as s: s.bind(("127.0.0.1", 0)); puerto = s.getsockname()[1]
crudo = DATOS / "falso.raw"; crudo.write_bytes(b""); os.truncate(crudo, 64 * 2**20)
regla = "inject-error.0.event=write_aio,inject-error.0.errno=28,inject-error.0.once=on"
nbd = subprocess.Popen(["qemu-nbd", "-t", "-b", "127.0.0.1", "-p", str(puerto), "--image-opts", f"driver=raw,file.driver=blkdebug,file.image.driver=file,file.image.filename={crudo}," + ",".join("file." + x for x in regla.split(","))])
try:
    time.sleep(1); d = m.dominio(u)
    d.attachDevice(f"<disk type='network' device='disk'><driver name='qemu' type='raw' cache='none'/><source protocol='nbd'><host name='127.0.0.1' port='{puerto}'/></source><target dev='vdb' bus='virtio'/></disk>")
    with contextlib.suppress(libvirt.libvirtError):      # se queda en pausa mientras se espera la respuesta
        m.orden(u, "/bin/sh", ["-c", "sleep 1; head -c 1048576 /dev/urandom >/root/dato; (dd if=/root/dato of=/dev/vdb bs=64k oflag=direct && touch /root/hecho) >/dev/null 2>&1 &"], 15)
    ok("la máquina se queda en pausa y el portal lo dice", espera(lambda: fila(i)["aviso"] == CONGELADO, 20), str(d.state()))
    ok("al haber sitio sigue sola y se quita el aviso", espera(lambda: not fila(i)["aviso"] and u not in m.congeladas(), 60))
    r = m.orden(u, "/bin/sh", ["-c", "for x in $(seq 50); do [ -e /root/hecho ] && break; sleep .2; done; [ -e /root/hecho ] && head -c 1048576 /dev/vdb | cmp - /root/dato && echo igual"], 20)
    ok("lo que estaba escribiendo ha llegado entero", bool(r) and r[1].strip() == b"igual", str(r))
finally:
    nbd.kill(); nbd.wait()
bien("POST", f"escritorios/{i}/forzar"); espera(lambda: fila(i)["estado"] == "apagado", 60)
bien("DELETE", f"escritorios/{i}"); ok("no queda nada", espera(lambda: not fila(i)["estado"], 60) and not [v for v in m.volumenes() if v.startswith(f"vdi{INST}-")])
print("FALLOS:", malos); sys.exit(malos > 0)
