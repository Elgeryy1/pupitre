"""El portal de Rust puesto con «systemctl edit» sobre una instalación, y «pupitre actualizar» cortado a la mitad o con «--volver»:
la base que se vuelve a poner tiene que dejar que el portal arranque. Carpeta, servicio, base y escritorio propios; solo en una
máquina desechable.

    VDI_PRUEBA_PORTAL=…/pupitre VENV=<bibliotecas de Python> python pruebas/real_volver_diario.py"""
import http.cookiejar, json, os, pathlib, secrets, shutil, signal, subprocess, sys, time, urllib.error, urllib.request

N, PUERTO = "volverd", os.environ.get("PUERTO", "8170")
AQUI, CASA = pathlib.Path(__file__).resolve().parents[1], pathlib.Path.home()
BIN, VENV = os.environ["VDI_PRUEBA_PORTAL"], pathlib.Path(os.environ["VENV"])
R = CASA / f"vdi/agentes/{N}/raiz"; NUEVA = R.parent / "nueva"; S = f"vdi-{N}"
UNIDADES = pathlib.Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user"
ENT = {**os.environ, "UNIDADES": str(UNIDADES), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
base, URL = R / "datos/portal.db", f"http://127.0.0.1:{PUERTO}"
WEB = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
fallos = []


def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, env=ENT, stdin=subprocess.DEVNULL, **k)
def sc(*a): return sh("systemctl", "--user", *a)
def bien(que, si, mas=""):
    print("OK   " if si else "FALLO", que, "" if si else mas, flush=True)
    if not si: fallos.append(que)
def diario(): return "wal" if base.read_bytes()[18:20] == b"\x02\x02" else "sin wal"
def marcha(): return set(sh("virsh", "list", "--name").stdout.split())
def mio(): return sorted(d for d in marcha() if d.startswith(f"vdi{N}-"))


def pide(metodo, ruta, datos=None):
    r = urllib.request.Request(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"},
                               data=json.dumps(datos or {}).encode() if metodo == "POST" else None)
    try:
        with WEB.open(r, timeout=60) as x: return json.load(x)
    except urllib.error.HTTPError as e: raise RuntimeError(f"{ruta}: {e.code} {e.read().decode(errors='replace')}")


def contesta(segundos=30):
    fin = time.time() + segundos
    while time.time() < fin:
        try: return pide("GET", "yo")
        except (OSError, RuntimeError): time.sleep(0.5)


def actualizar(*a):
    t = time.monotonic(); r = sh(BIN, "actualizar", *map(str, a), "--carpeta", str(R), "--servicio", S, timeout=600)
    print("   |", (r.stdout + r.stderr).strip().replace("\n", "\n   | "), f"\n   | ({time.monotonic() - t:.0f} s, sale con {r.returncode})", flush=True); return r


def registro(): return sh("journalctl", "--user", "-u", S, "-n", "4", "--no-pager", "-o", "cat").stdout.strip()


def quitar():
    sc("stop", S)
    for d in mio(): sh("virsh", "destroy", d)
    for l in sh("virsh", "vol-list", "vdi").stdout.splitlines():
        if (v := (l.split() or [""])[0]).startswith(f"vdi{N}-"): sh("virsh", "vol-delete", "--pool", "vdi", v)
    sh("virsh", "nwfilter-undefine", f"vdi{N}-alumno")
    (UNIDADES / f"{S}.service").unlink(missing_ok=True); shutil.rmtree(UNIDADES / f"{S}.service.d", ignore_errors=True)
    sc("daemon-reload"); sc("reset-failed", S); shutil.rmtree(R.parent, ignore_errors=True)


def montar():
    quitar(); (R / "datos").mkdir(parents=True, mode=0o700); (R / "venv").symlink_to(VENV); (UNIDADES / f"{S}.service.d").mkdir(parents=True)
    shutil.copytree(AQUI, R / "portal", ignore=shutil.ignore_patterns("__pycache__", "fotos", "target"))
    shutil.copytree(R / "portal", NUEVA)
    (R / "portal.conf").write_text(f"VDI_ESCUCHA=127.0.0.1\nVDI_PUERTO={PUERTO}\nVDI_RAM_MAX=2048\nVDI_PREFIJO=vdi{N}\nVDI_FILTRO=vdi{N}-alumno\n")
    (UNIDADES / f"{S}.service").write_text((AQUI / "vdi-portal.service").read_text().replace("%h/vdi", str(R)))
    # Lo de «systemctl edit»: el que sirve es el de Rust. actualizar rehace el servicio, pero esto se queda.
    (UNIDADES / f"{S}.service.d/rust.conf").write_text(f"[Service]\nWorkingDirectory={AQUI}\nEnvironment=VDI_PRUEBA_PORTAL={BIN}\nExecStart=\nExecStart=/usr/bin/bash {AQUI}/pruebas/portal.sh\n")
    sc("daemon-reload"); sc("start", S)


def main():
    montar()
    bien("el portal de Rust arranca de cero", bool(contesta()), registro())
    clave = secrets.token_urlsafe(14)
    pide("POST", "configurar", dict(codigo=(R / "datos/codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=clave))
    i = pide("POST", "escritorios", dict(nombre="En marcha", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True))["id"]
    estado = lambda: next(e for e in pide("GET", "estado")["escritorios"] if e["id"] == i)
    for _ in range(180):
        if estado()["estado"] == "listo": break
        time.sleep(1)
    bien("escritorio en marcha", estado()["estado"] == "listo", estado())
    maquina = mio()
    pid = lambda: sh("pgrep", "-f", f"guest={maquina[0]},").stdout.split()
    antes = pid()
    time.sleep(6)

    print("— Actualizar (queda guardada la de antes)")
    r = actualizar(NUEVA, "--si", "--con-gente"); bien("sale bien", r.returncode == 0 and "Hecho" in r.stdout)

    print("— Cortado a la mitad y recuperado")
    time.sleep(6)
    p = subprocess.Popen([BIN, "actualizar", str(NUEVA), "--si", "--con-gente", "--carpeta", str(R), "--servicio", S], env=ENT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    marca = R / "versiones/.en-curso.json"
    while not marca.exists() and p.poll() is None: time.sleep(0.002)
    os.kill(p.pid, signal.SIGKILL); p.wait(); sc("stop", S)
    bien("se ha quedado a medias", marca.exists())
    r = actualizar("--volver", "--si", "--perder-lo-nuevo")
    bien("al repetir, lo deshace y el portal contesta", "a medias" in r.stdout and "no contesta" not in r.stdout + r.stderr, "")
    bien("la base tiene diario WAL", diario() == "wal", diario())
    bien("y el portal de Rust está en marcha", bool(contesta()), registro())
    bien("el escritorio es el mismo proceso", pid() == antes, (antes, pid()))

    print("— «actualizar --volver» con la base de antes")
    sc("start", S); time.sleep(6)
    r = actualizar(NUEVA, "--si", "--con-gente"); bien("otra actualización sale bien", r.returncode == 0 and "Hecho" in r.stdout)
    guarda = sorted((R / "versiones").glob("2*"))[-1]
    f = json.loads((guarda / "ficha.json").read_text()); f["esquema"] = 2; (guarda / "ficha.json").write_text(json.dumps(f))   # como si fuera de un esquema anterior: hay que poner su base
    time.sleep(6)
    r = actualizar("--volver", "--si", "--perder-lo-nuevo", "--con-gente")
    bien("vuelve", r.returncode == 0 and "Hecho" in r.stdout)
    bien("la base tiene diario WAL", diario() == "wal", diario())
    bien("y el portal de Rust está en marcha", bool(contesta()), registro())
    bien("el escritorio es el mismo proceso", pid() == antes, (antes, pid()))


try:
    main()
except BaseException as err:
    fallos.append(str(err)); print("SE HA CORTADO:", type(err).__name__, err); print(registro())
finally:
    if not os.environ.get("DEJAR"): quitar()
print("TODO BIEN" if not fallos else f"FALLOS: {fallos}"); sys.exit(bool(fallos))
