"""Prueba real de entradas (VM + ssh, scp y sftp de verdad + Chromium). La instancia necesita VDI_PUERTO_SSH, VDI_PUERTOS_WEB y VDI_PUERTO_RDP, y PAPELERA=no.
Uso: INSTANCIA=entradas PUERTO=8153 python pruebas/real_entradas.py [ssh] [web] [ataques] [fotos] [rdp]"""
import contextlib, json, os, pathlib, re, secrets, socket, sqlite3, subprocess, sys, tempfile, threading, time
import comun_visores as C
from comun_visores import Api, DATOS, FOTOS, INST, PUERTO, URL, admin, escritorio, fila, ok, vm

SSH = int(os.environ.get("VDI_PUERTO_SSH", "8155"))
CLAVES = DATOS / "claves-prueba"
CLAVES.mkdir(mode=0o700, exist_ok=True)


def clave(n, tipo="ed25519"):
    f = CLAVES / n
    if not f.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", tipo, "-N", "", "-C", n + "@casa", "-f", f], check=True)
    return f


def opciones(k):
    return ["-F", "/dev/null", "-i", str(k), "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={CLAVES}/conocidos"]


def ssh(k, quien, *orden, entrada=None, mas=(), s=60):
    r = subprocess.run(["ssh", *opciones(k), "-p", str(SSH), *mas, f"{quien}@127.0.0.1", *orden], input=entrada, capture_output=True, timeout=s)
    return r.returncode, r.stdout, r.stderr.decode(errors="replace")


def cuenta(a, usuario, nombre, grupo="SMX 1A", rol="alumno"):
    """Entra con esa cuenta; la crea la primera vez. Su contraseña solo está en la carpeta de la instancia."""
    f, c = DATOS / f"clave-{usuario}", Api()
    if not f.exists():
        d = a("personas", {"usuario": usuario, "nombre": nombre, "grupo": grupo, "rol": rol})[1]
        nueva = secrets.token_urlsafe(16)
        c("entrar", {"usuario": usuario, "clave": d["clave"]}); c("clave", {"actual": d["clave"], "nueva": nueva})
        f.write_text(nueva); f.chmod(0o600)
    else:
        c("entrar", {"usuario": usuario, "clave": f.read_text()})
    c.id = c("yo")[1]["persona"]["id"]
    return c


def de(a, c, nombre, **mas):
    ya = [e for e in a("estado")[1]["escritorios"] if e["dueno"] == c.id and e["nombre"] == nombre]
    if ya and ya[0]["estado"] == "listo":
        return ya[0]["id"]
    if ya:
        a(f"escritorios/{ya[0]['id']}/encender", {}); i = ya[0]["id"]
    else:
        s, d = a("escritorios", {"nombre": nombre, "plantilla": "debian13xfce", "ram": 1024, "cpu": 2, "red": "internet", "encender": True, "dueno": c.id, **mas})
        assert s == 201, d
        i = d["id"]
    assert C.esperar(a, i, "listo", 180), fila(i)
    return i


def espera(f, s=15):
    fin = time.time() + s
    while time.time() < fin:
        if f():
            return True
        time.sleep(.2)
    return False


def actividad(texto):
    db = sqlite3.connect(DATOS / "portal.db")
    return [q for q, in db.execute("SELECT quien FROM registro WHERE que LIKE ? ORDER BY rowid DESC LIMIT 1", (texto + "%",))]


def probar_ssh(a, ana, i):
    k, otra = clave("ana"), clave("nadie")
    print("— Clave y entrada")
    for x in ana("claves-ssh")[1]:
        ana(f"claves-ssh/{x['id']}", metodo="DELETE")
    ok("sin clave puesta no se entra", ssh(k, "mi-debian")[0] == 255)
    s, d = ana("claves-ssh", {"clave": k.read_text(), "nombre": "x"})
    ok("la clave privada se rechaza y se avisa", s == 400 and "privada" in d["error"])
    s, d = ana("claves-ssh", {"clave": k.with_suffix(".pub").read_text(), "nombre": "Portátil de casa"})
    ok("clave pública puesta", s == 201, d)
    t = time.time(); r = ssh(k, "mi-debian", "whoami; hostname; echo aparte >&2; exit 7")
    ok("ssh con una orden: salida, errores y código", r[0] == 7 and r[1].startswith(b"alumno\n") and "aparte" in r[2], (r, round(time.time() - t, 1)))
    t = time.time(); r = ssh(k, i, "echo $SSH_CONNECTION")
    ok("también con el identificador, y la segunda vez es rápido", r[0] == 0 and time.time() - t < 3, (r, round(time.time() - t, 1)))
    ok("lo de dentro va por la tarjeta cerrada", b"10.0.2." in r[1], r[1])
    r = ssh(otra, "mi-debian", "id"); ok("otra clave no entra", r[0] == 255 and "Permission denied" in r[2], r[2])
    r = ssh(k, "no-existe", "id"); ok("nombre equivocado: lo dice y enseña los suyos", r[0] == 1 and "mi-debian" in r[2], r[2])
    r = subprocess.run(["ssh", *opciones(k), "-p", str(SSH), "-tt", "mi-debian@127.0.0.1", "stty size; tty; echo $TERM"], capture_output=True, stdin=subprocess.DEVNULL, env={**os.environ, "TERM": "xterm-256color"}, timeout=30)
    ok("con terminal", b"/dev/pts/" in r.stdout and b"xterm-256color" in r.stdout, r.stdout)
    r = ssh(k, "mi-debian", entrada=b"echo hola-$((6*7))\nexit 3\n"); ok("sesión interactiva", b"hola-42" in r[1] and r[0] == 3, r[:2])
    grande = os.urandom(30 * 2**20); t = time.time(); r = ssh(k, "mi-debian", "cat", entrada=grande)
    ok("30 MB de ida y vuelta sin perder nada", r[1] == grande, f"{60 / (time.time() - t):.0f} MB/s")
    r = subprocess.run(["timeout", "3", "ssh", *opciones(k), "-p", str(SSH), "mi-debian@127.0.0.1", "yes"], stdout=subprocess.PIPE); ok("una salida sin fin no llena el portal", len(r.stdout) > 2**20, len(r.stdout))
    print("— Archivos")
    with tempfile.TemporaryDirectory() as td:
        f = pathlib.Path(td) / "grande.bin"; f.write_bytes(grande)
        for modo in ((), ("-O",)):
            r = subprocess.run(["scp", *modo, *opciones(k), "-P", str(SSH), str(f), "mi-debian@127.0.0.1:copia.bin"], capture_output=True, timeout=60)
            r2 = subprocess.run(["scp", *modo, *opciones(k), "-P", str(SSH), "mi-debian@127.0.0.1:copia.bin", td + "/vuelta.bin"], capture_output=True, timeout=60)
            ok("scp " + (modo[0] if modo else "(sftp)"), r.returncode == r2.returncode == 0 and (pathlib.Path(td) / "vuelta.bin").read_bytes() == grande, r.stderr + r2.stderr)
        r = subprocess.run(["sftp", *opciones(k), "-P", str(SSH), "-b", "-", "mi-debian@127.0.0.1"], input=f"put {f} por-sftp.bin\nls -l\nrm por-sftp.bin\n".encode(), capture_output=True, timeout=60)
        ok("sftp", r.returncode == 0 and b"por-sftp.bin" in r.stdout, r.stderr)
        r = subprocess.run(["sftp", *opciones(k), "-P", str(SSH), "-b", "-", "mi-debian@127.0.0.1"], input=b"ls /home\nget /etc/hostname " + td.encode() + b"/h\n", capture_output=True, timeout=60)
        ok("sftp ve los archivos del escritorio, no los del servidor", (pathlib.Path(td) / "h").read_text() != pathlib.Path("/etc/hostname").read_text() and b"gery" not in r.stdout, r.stdout)
    print("— Túneles")
    vm(i, "cd /tmp && echo soy-la-web > prueba.txt && (setsid python3 -m http.server 8000 --bind 127.0.0.1 >/dev/null 2>&1 &)")
    p = subprocess.Popen(["ssh", *opciones(k), "-p", str(SSH), "-N", "-o", "ExitOnForwardFailure=yes", "-L", "127.0.0.1:18153:localhost:8000", "-L", "127.0.0.1:18154:10.77.0.1:22", "-L", "127.0.0.1:18155:127.0.0.1:9",
                          "-L", f"127.0.0.1:18156:127.0.0.2:{PUERTO}", "mi-debian@127.0.0.1"], stderr=subprocess.PIPE)

    def pide(puerto, ruta="/prueba.txt"):
        try:
            with socket.create_connection(("127.0.0.1", puerto), 5) as s:
                s.sendall(f"GET {ruta} HTTP/1.0\r\n\r\n".encode()); s.settimeout(8)
                return b"".join(iter(lambda: s.recv(4096), b""))
        except OSError as e:
            return type(e).__name__.encode()
    ok("túnel al propio escritorio", espera(lambda: b"soy-la-web" in pide(18153)), pide(18153))
    ok("túnel a otra máquina de la red: rechazado", pide(18154) in (b"", b"ConnectionResetError"), pide(18154))
    ok("túnel a un puerto cerrado: rechazado sin tumbar la conexión", pide(18155) in (b"", b"ConnectionResetError") and p.poll() is None)
    ok("túnel al propio portal con otro nombre: rechazado", pide(18156, "/api/yo") in (b"", b"ConnectionResetError"), pide(18156, "/api/yo"))
    r = ssh(k, "mi-debian", mas=("-N", "-o", "ExitOnForwardFailure=yes", "-R", "18157:localhost:22")); ok("túnel inverso: no se abre ningún puerto en el portal", r[0] == 255, r[2])
    r = ssh(k, "mi-debian", mas=("-W", "10.77.0.1:22")); ok("ssh -W a otra máquina: rechazado", r[0] != 0 and "localhost" in r[2], r[2])
    r = ssh(k, "mi-debian", "echo ag=$SSH_AUTH_SOCK d=$DISPLAY; ls -la ~/.ssh 2>&1 | grep -c pupitre", mas=("-A", "-X")); ok("ni agente ni X11, y su .ssh no se toca", b"ag= d=\n0" in r[1], r)
    p.terminate(); p.wait()

    print("— Cortes")
    def dentro(*mas):
        p = subprocess.Popen(["ssh", *opciones(k), "-p", str(SSH), *mas, "mi-debian@127.0.0.1", "echo ya; sleep 600"], stdout=subprocess.PIPE, stderr=subprocess.PIPE); assert p.stdout.readline() == b"ya\n", p.stderr.read()
        return p

    def cae(p, s=9):
        t = time.time()
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(s)
        r = p.poll() is not None, f"{time.time() - t:.1f} s"
        p.kill(); return r
    grupo = {"con": "grupo", "valor": "general/SMX 1A"}
    p = dentro(); ok("cuenta como alguien dentro", [e["mirando"] for e in a("estado")[1]["escritorios"] if e["id"] == i] == [1])
    a("ajustes/entradas", {"quien": {"ssh": []}}); ok("quitar el grupo corta la sesión abierta", *cae(p)); ok("y no deja volver a entrar", ssh(k, "mi-debian", "id")[0] == 255)
    a("ajustes/entradas", {"quien": {"ssh": [grupo]}})
    p = dentro(); a(f"personas/{ana.id}", {"activa": False}); r = cae(p); ok("cerrar la cuenta corta", *r); ok("y no deja entrar", ssh(k, "mi-debian", "id")[0] == 255); a(f"personas/{ana.id}", {"activa": True})
    ana.galleta = None; ana("entrar", {"usuario": "ana", "clave": (DATOS / "clave-ana").read_text()})
    p = dentro(); ana(f"claves-ssh/{ana('claves-ssh')[1][0]['id']}", metodo="DELETE"); ok("quitar la clave corta", *cae(p))
    ana("claves-ssh", {"clave": k.with_suffix(".pub").read_text(), "nombre": "Portátil"})
    p = dentro(); s, d = a("aula/bloquear", {"ambito": {"tipo": "grupo", "valor": "general/SMX 1A"}}); ok("parar la clase corta", *cae(p)); r = ssh(k, "mi-debian", "id"); ok("y mientras dure no se entra, y se dice por qué", r[0] == 1 and "parado la clase" in r[2], r[2])
    for b in a("estado")[1]["bloqueos"]:
        a("aula/soltar", {"id": b["id"]})
    ps = [dentro() for _ in range(6)]; r = ssh(k, "mi-debian", "id"); ok("como mucho seis conexiones a la vez, y se dice", r[0] == 1 and "demasiadas" in r[2], r[2]); [x.kill() for x in ps]; time.sleep(1)
    p = dentro(); a("ajustes/entradas", {"ssh": False}); ok("desactivarlo corta y cierra el puerto", cae(p)[0] and ssh(k, "mi-debian", "id")[0] == 255)
    a("ajustes/entradas", {"ssh": True}); r = ssh(k, "mi-debian", "id"); ok("al volver, misma clave de host: no salta el aviso", r[0] == 0, r)
    print("— Docente")
    kd = clave("docente", "ecdsa"); a("claves-ssh", {"clave": kd.with_suffix(".pub").read_text(), "nombre": ""})
    r = ssh(kd, "ana.mi-debian", "whoami"); ok("quien da clase entra en el de su alumnado", r[0] == 0 and r[1] == b"alumno\n", r)
    ben = cuenta(a, "ben", "Ben Roca"); kb = clave("ben"); ben("claves-ssh", {"clave": kb.with_suffix(".pub").read_text(), "nombre": "b"})
    r, r2 = ssh(kb, "ana.mi-debian", "id"), ssh(kb, i, "id"); ok("un compañero no, ni por nombre ni por identificador", r[0] == r2[0] == 1 and "ningún" in r[2] and r[2] == r2[2], r[2])
    s, d = ben("claves-ssh", {"clave": k.with_suffix(".pub").read_text(), "nombre": "b"}); ok("la clave de otra persona no se puede poner", s == 409, d)
    ok("queda en Actividad a nombre de cada cual", actividad("Entra por SSH en «Mi Debian» de ana") == ["docente"])
    p = dentro(); a(f"escritorios/{i}/forzar", {}); ok("parar el escritorio corta", *cae(p)); C.esperar(a, i, "apagado"); r = ssh(k, "mi-debian", "id"); ok("parado: lo dice", r[0] == 1 and "parado" in r[2], r[2])
    a(f"escritorios/{i}/encender", {}); C.esperar(a, i, "listo"); r = ssh(k, "mi-debian", "whoami"); ok("encendido otra vez, se vuelve a entrar", r[1] == b"alumno\n", r)
    ok("nada secreto en el registro del portal", not re.search(r"PRIVATE KEY|echo ya", subprocess.run(["journalctl", "--user", "-u", f"vdi-{INST}", "--no-pager", "-o", "cat"], capture_output=True, text=True).stdout))
    crudo = b"".join(f.read_bytes() for f in DATOS.glob("portal.db*")); ok("ninguna clave privada en la base de datos", b"PRIVATE KEY" not in crudo)


if __name__ == "__main__":
    que = set(sys.argv[1:]) or {"ssh", "web", "ataques", "fotos", "rdp"}
    a = admin()
    ana = cuenta(a, "ana", "Ana Pérez")
    s, d = a("ajustes/entradas", {"ssh": True, "web": True, "quien": {q: [{"con": "grupo", "valor": "general/SMX 1A"}] for q in ("ssh", "web")}})
    ok("activar en administración", s == 200, d)
    i = de(a, ana, "Mi Debian")
    if "ssh" in que:
        probar_ssh(a, ana, i)
    print("\nTodo bien" if not C.malos else f"\n{C.malos} fallos")
    sys.exit(bool(C.malos))
