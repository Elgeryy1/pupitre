"""Prueba real de «equipos» contra una instancia de pruebas (INSTANCIA, PUERTO) y libvirt de verdad. Necesita la ISO de iso_minima.py en ISO.
Deja fotos de las pantallas en ~/vdi/fotos/<instancia>: hay que mirarlas. Al final lo borra todo y comprueba que no quedan restos."""
import hashlib, http.client, json, os, pathlib, secrets, socket, sqlite3, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
from vdi.hardware import Taller

INST, PUERTO = os.environ.get("INSTANCIA", "equipos"), int(os.environ.get("PUERTO", "8093"))
CASA = pathlib.Path.home() / "vdi"; DATOS, FOTOS = CASA / "instancias" / INST, CASA / "fotos" / INST
ISO = pathlib.Path(os.environ.get("ISO") or CASA / "agentes/equipos/iso/prueba.iso"); FOTOS.mkdir(parents=True, exist_ok=True)
m = Motor("vdi" + INST); t = Taller(m); malos, GALLETA, T0 = 0, "", time.time()
ORIGEN = f"http://127.0.0.1:{PUERTO}"


def ok(que, v, dato=""):
    global malos
    malos += not v
    print(f"{time.time() - T0:6.0f} s", "OK   " if v else "FALLO", que, dato, flush=True)


def ped(metodo, ruta, cuerpo=None, crudo=None):
    global GALLETA
    c = http.client.HTTPConnection("127.0.0.1", PUERTO, timeout=120)
    cab = {"Origin": ORIGEN, "Cookie": GALLETA, **({} if crudo is not None else {"Content-Type": "application/json"})}
    c.request(metodo, "/api/" + ruta, crudo if crudo is not None else json.dumps(cuerpo or {}) if metodo == "POST" else None, cab)
    r = c.getresponse(); d = r.read()
    if g := r.getheader("Set-Cookie"): GALLETA = g.split(";")[0]
    return r.status, json.loads(d) if "json" in (r.getheader("Content-Type") or "") else d


def bien(*a):
    s, d = ped(*a)
    if s >= 300: raise SystemExit(f"{a[:2]}: {s} {d}")
    return d


def fila(i, tabla="escritorios"):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.row_factory = sqlite3.Row
    f = db.execute(f"SELECT * FROM {tabla} WHERE id=?", (i,)).fetchone(); db.close()
    return dict(f) if f else None


def toca(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.execute(sql, a); db.commit(); db.close()


def pronto(f, espera=150):
    fin = time.time() + espera
    while not f() and time.time() < fin: time.sleep(1)
    return f()


def hasta(i, estado, espera=120):
    fin = time.time() + espera
    while time.time() < fin:
        e = fila(i)
        if (e and e["estado"]) == estado: return e
        time.sleep(0.3)
    ok(f"llega a {estado}", False, str(e and (e["estado"], e["aviso"]))); raise SystemExit(1)


def dentro(i, orden, espera=20):
    r = m.orden(fila(i)["uuid"], "/bin/bash", ["-c", orden], espera)
    return r[1].decode(errors="replace").strip() if r else None


def foto(i, nombre):
    (FOTOS / (nombre + ".jpg")).write_bytes(m.miniatura(fila(i)["uuid"], 1000))


def accion(i, que): bien("POST", f"escritorios/{i}/{que}")
def crear(**x):
    return bien("POST", "escritorios", {**dict(nombre="Equipo", ram=1024, cpu=1, red="internet", encender=True), **x})["id"]
def volumenes(): return [v for v in m.pozo().listVolumes() if v.startswith(m.prefijo + "-")]
def tpm(u): return subprocess.run(["ls", "-d", "/var/lib/libvirt/swtpm/" + u], capture_output=True).returncode == 0


ped("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=secrets.token_urlsafe(16)))
if not GALLETA: raise SystemExit("la instancia no es nueva")

# Medios
dato = ISO.read_bytes()
x = bien("POST", "medios", dict(nombre="ISO de prueba", tipo="iso", tam=len(dato), archivo="prueba.iso")); iso = x["id"]
s = socket.create_connection(("127.0.0.1", PUERTO))
s.sendall(f"PUT /api/medios/{iso}/datos?desde=0 HTTP/1.1\r\nHost: 127.0.0.1:{PUERTO}\r\nOrigin: {ORIGEN}\r\nCookie: {GALLETA}\r\nContent-Length: {min(len(dato), x['trozo'])}\r\n\r\n".encode() + dato[:20_000_000])
time.sleep(1); s.close(); time.sleep(2)
n = fila(iso, "medios")["recibido"]; ok("una subida cortada conserva lo recibido", 0 < n <= 20_000_000, str(n))
t1 = time.time()
while n < len(dato):
    r = bien("PUT", f"medios/{iso}/datos?desde={n}", None, dato[n:n + x["trozo"]]); n = r["recibido"]
ok("la subida continúa y termina", r["listo"], f"{time.time() - t1:.1f} s")
v = fila(iso, "medios")["volumen"]
ok("el volumen es idéntico al archivo", hashlib.sha256(t.leer(v, 0, 0)).digest() == hashlib.sha256(dato).digest())
mal = bien("POST", "medios", dict(nombre="Falso", tipo="iso", tam=100000))["id"]
ok("rechaza lo que no es ISO", ped("PUT", f"medios/{mal}/datos?desde=0", None, b"QFI\xfb" + b"\0" * 99996)[0] == 415 and not fila(mal, "medios"))
for u in ("https://192.168.1.1/a.iso", "https://10.77.0.1/a.iso", "https://[::1]/a.iso", "http://deb.debian.org/a.iso"):
    ok(f"no descarga de {u}", ped("POST", "medios", dict(nombre="R", tipo="iso", url=u))[0] == 400)
for u, dice in (("https://localhost/a.iso", "internet"), ("https://deb.debian.org/debian/README", "ISO")):
    r = bien("POST", "medios", dict(nombre="R", tipo="iso", url=u))["id"]
    for _ in range(100):
        f = fila(r, "medios")
        if f["estado"] == "error": break
        time.sleep(0.3)
    ok(f"{u} acaba en error claro", dice in f["aviso"], f["aviso"]); bien("DELETE", f"medios/{r}")
flo = bien("POST", "medios", dict(nombre="Disquete", tipo="disquete", tam=1474560))["id"]; bien("PUT", f"medios/{flo}/datos?desde=0", None, b"\0" * 1474560)

# Instalar desde un CD, con BIOS y virtio
a = crear(nombre="Linux a mano", medio=iso, so="linux", disco_gb=10); hasta(a, "listo"); time.sleep(20); foto(a, "r1-bios-cd")
ok("sin plantilla no se restaura", ped("POST", f"escritorios/{a}/restaurar")[0] == 409)
ok("no se borra un medio en uso", ped("DELETE", f"medios/{iso}")[0] == 409)
t1 = time.time(); accion(a, "apagar"); hasta(a, "apagado"); ok("se apaga aunque el sistema no atienda", 40 < time.time() - t1 < 60, f"{time.time() - t1:.0f} s")
ok("el instalador del CD escribió en el disco", b"ARRANCADO DESDE EL DISCO" in t.leer(fila(a)["volumen"], 0, 0))
accion(a, "encender"); hasta(a, "listo"); time.sleep(6); foto(a, "r2-bios-disco")
accion(a, "reset"); hasta(a, "listo"); time.sleep(6); foto(a, "r3-tras-reset"); accion(a, "forzar"); hasta(a, "apagado")
bien("POST", f"equipos/{a}", dict(arranque="cd", medios=[flo, iso][::-1], disco2=5, video="vga")); accion(a, "encender"); hasta(a, "listo"); time.sleep(20); foto(a, "r4-cd-primero")
accion(a, "forzar"); hasta(a, "apagado")

# Windows 11: el perfil completo, arrancado con la ISO de prueba (firmada como la de Debian)
w = crear(nombre="Perfil Windows 11", medio=iso, so="win11", disco_gb=64, cpu=2); hasta(w, "listo"); time.sleep(25); foto(w, "r5-win11-cd")
xml = bien("GET", f"equipos/{w}/xml")["xml"].replace('"', "'"); (FOTOS / "win11.xml").write_text(xml)
ok("XML efectivo con arranque seguro, TPM y Hyper-V", all(k in xml for k in ("secure='yes'", "tpm-crb", "persistent_state='yes'", "<hyperv", "offset='localtime'", "e1000e")))
uw = fila(w)["uuid"]; ok("el TPM existe en el servidor", tpm(uw))
accion(w, "forzar"); hasta(w, "apagado"); ok("el TPM sobrevive al apagado", tpm(uw)); bien("DELETE", f"escritorios/{w}")
# Se va a la papelera, que lo conserva todo: se vacía y la cola de discos sobrantes se repasa cada minuto.
bien("POST", "papelera/vaciar", {"ids": [x["id"] for x in bien("GET", "papelera")]}); hasta(w, None)
ok("al eliminarlo no queda NVRAM ni TPM", pronto(lambda: not tpm(uw) and not [q for q in volumenes() if w in q]), str([q for q in volumenes() if w in q]))

# UEFI con arranque seguro y TPM vistos desde un Debian instalado
MARCA = r"printf '\x07\x00\x00\x00hola' > /sys/firmware/efi/efivars/Pupitre-12345678-1234-1234-1234-123456789abc"
TIENE = "ls /sys/firmware/efi/efivars | grep -c Pupitre-"
b = crear(nombre="Debian seguro", plantilla="debian13xfce", encender=False); hasta(b, "apagado")
VARS = f"vdi{INST}-{b}-prueba-vars.fd"
toca("UPDATE escritorios SET firmware='segura', nvram=?, tpm=1, disco_bus='sata', tarjeta_red='e1000e' WHERE id=?", VARS, b)     # la interfaz solo lo ofrece al crear desde un medio
accion(b, "encender"); hasta(b, "listo"); print(dentro(b, "mokutil --sb-state; cat /sys/class/tpm/tpm0/tpm_version_major; lsblk -ndo NAME,TRAN; ls -l /sys/class/net/*/device/driver | sed 's/.*\\///'"))
ok("arranque seguro activo", dentro(b, "mokutil --sb-state") == "SecureBoot enabled"); ok("TPM 2.0", dentro(b, "cat /sys/class/tpm/tpm0/tpm_version_major") == "2")
dentro(b, MARCA); accion(b, "apagar"); hasta(b, "apagado"); accion(b, "encender"); hasta(b, "listo"); ok("la NVRAM sobrevive al apagado", dentro(b, TIENE) == "1")
bien("POST", "plantillas", dict(escritorio=b, nombre="Debian UEFI")); hasta(b, "apagado", 240)
p = next(q for q in bien("GET", "estado")["plantillas"] if q["nombre"] == "Debian UEFI")["id"]
c = crear(nombre="Copia", plantilla=p); f = hasta(c, "listo"); ok("la copia hereda firmware y variables", f["firmware"] == "segura" and dentro(c, TIENE) == "1" and dentro(c, "mokutil --sb-state") == "SecureBoot enabled")
accion(b, "restaurar"); hasta(b, "apagado"); accion(b, "encender"); hasta(b, "listo"); ok("restaurar empieza con NVRAM nueva", dentro(b, TIENE) == "0" and not [q for q in volumenes() if f"{b}-g1" in q or q == VARS])
accion(b, "forzar"); hasta(b, "apagado"); accion(c, "forzar"); hasta(c, "apagado"); bien("DELETE", f"escritorios/{c}"); hasta(c, None); bien("DELETE", f"plantillas/{p}")

# Edición, vista desde dentro
bien("POST", f"equipos/{b}", dict(ram=1536, cpu=2, disco2=7, medios=[iso], disco_bus="virtio", video="qxl")); accion(b, "encender"); hasta(b, "listo")
print(dentro(b, "lsblk -ndo NAME,SIZE,TYPE; nproc; free -m | sed -n 2p; lspci | grep VGA"))
ok("memoria, procesadores, segundo disco y CD", dentro(b, "nproc; lsblk -bndo SIZE /dev/vdb; blkid -o value -s LABEL /dev/sr0").split() == ["2", str(7 * 2**30), "PUPITRE"])
otro = crear(nombre="Otro con el mismo CD", medio=iso, so="linux", disco_gb=5); hasta(otro, "listo"); time.sleep(8); accion(otro, "forzar"); hasta(otro, "apagado")
ok("dos equipos comparten un CD y al parar uno el otro lo sigue leyendo", (dentro(b, "echo 3 > /proc/sys/vm/drop_caches; sha256sum < /dev/sr0") or "").split(" ")[0] == hashlib.sha256(dato).hexdigest()); bien("DELETE", f"escritorios/{otro}"); hasta(otro, None)
ok("con el escritorio en marcha no se toca el hardware", ped("POST", f"equipos/{b}", dict(ram=1024))[0] == 409)

# Tiempo máximo, con sus cinco minutos de aviso
bien("POST", f"equipos/{b}", dict(apagar_tras=10)); toca("UPDATE escritorios SET encendido=? WHERE id=?", time.time() - 700, b); time.sleep(13)
av = bien("GET", f"equipos/{b}/aviso"); ok("avisa antes de apagar por tiempo", av["por"] == "tiempo" and 270 < av["apaga"] - time.time() <= 300, str(av))
# Mientras tanto: temporal y servidor
d = crear(nombre="De usar y tirar", plantilla="debian13xfce", temporal=True); hasta(d, "listo"); dentro(d, "systemd-run --on-active=1 systemctl poweroff"); hasta(d, None); ok("el temporal desaparece al apagarse desde dentro", pronto(lambda: not [q for q in volumenes() if d in q]), str([q for q in volumenes() if d in q]))
f = hasta(b, "apagado", 360); ok("se para solo al cumplirse el aviso", time.time() >= av["apaga"] - 1 and "tiempo máximo" in f["aviso"], f["aviso"])
bien("POST", f"equipos/{b}", dict(servidor=True, apagar_tras=0)); subprocess.run(["systemctl", "--user", "restart", f"vdi-{INST}"], check=True)
hasta(b, "listo", 60); ok("el servidor arranca con el portal", True)
if not os.environ.get("CORTA"):
    e = crear(nombre="Olvidado", plantilla="debian13xfce", apagar_inactivo=10); t1 = time.time(); hasta(e, "listo"); f = hasta(e, "apagado", 700)
    ok("sin nadie mirando se para a los 10 minutos", 580 < time.time() - t1 < 680 and "nadie" in f["aviso"], f"{time.time() - t1:.0f} s")
    ok("el servidor no se para por inactividad", fila(b)["estado"] == "listo")

# Restos
u = fila(b)["uuid"]
for f in bien("GET", "estado")["escritorios"]:
    if f["estado"] == "listo": accion(f["id"], "forzar"); hasta(f["id"], "apagado")
    bien("DELETE", "escritorios/" + f["id"]); hasta(f["id"], None)
for f in bien("GET", "estado")["medios"]: bien("DELETE", "medios/" + f["id"])
time.sleep(12); ok("no queda nada en el almacén", not volumenes(), str(volumenes())); ok("no queda TPM", not tpm(u))
print("FALLOS", malos); sys.exit(bool(malos))
