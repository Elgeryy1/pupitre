"""Prueba real de entradas (VM + ssh, scp y sftp de verdad + Chromium). La instancia necesita VDI_PUERTO_SSH, VDI_PUERTOS_WEB y VDI_PUERTO_RDP, y PAPELERA=no.
La parte rdp usa código del portal: su Python necesita también aiohttp.
Uso: INSTANCIA=entradas PUERTO=8153 python pruebas/real_entradas.py [ssh] [web] [ataques] [fotos] [rdp]"""
import base64, contextlib, hashlib, http.client, json, os, pathlib, re, secrets, socket, sqlite3, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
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
    vm(i, "systemctl stop web-prueba 2>/dev/null; cd /tmp && echo soy-la-web > prueba.txt && (setsid python3 -m http.server 8000 --bind 127.0.0.1 >/dev/null 2>&1 &)")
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
    p = dentro(); a(f"personas/{ana.id}", {"activa": False}); r = cae(p); ok("cerrar la cuenta corta", *r); ok("y no deja entrar", ssh(k, "mi-debian", "id")[0] == 255)
    ok("al cerrar la cuenta se paran sus escritorios", espera(lambda: next(e for e in a("estado")[1]["escritorios"] if e["id"] == i)["estado"] == "apagado", 90))
    a(f"personas/{ana.id}", {"activa": True})     # después: el portal mira cada pocos segundos quién sigue desactivado
    ana.galleta = None; ana("entrar", {"usuario": "ana", "clave": (DATOS / "clave-ana").read_text()})
    a(f"escritorios/{i}/encender", {}); C.esperar(a, i, "listo"); espera(lambda: ssh(k, "mi-debian", "true")[0] == 0, 60)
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


# ---------------------------------------------------------------- La web de un escritorio
def poner_web(i, nombre):
    """Copia la web de prueba dentro y la arranca, solo en el localhost de esa máquina."""
    dato = base64.b64encode((pathlib.Path(__file__).parent / "web_hostil.py").read_bytes()).decode()
    vm(i, "rm -f /tmp/w.b64")
    for k in range(0, len(dato), 6000):
        vm(i, f"printf %s '{dato[k:k + 6000]}' >> /tmp/w.b64")
    vm(i, "base64 -d /tmp/w.b64 > /tmp/web_hostil.py; chmod 644 /tmp/web_hostil.py; fuser -k 8000/tcp >/dev/null 2>&1; systemctl stop web-prueba 2>/dev/null; "
          f"for p in $(ss -Hltnp 'sport = :8000' | grep -o 'pid=[0-9]*' | cut -d= -f2); do kill $p; done; sleep .5; systemd-run --quiet --collect --unit=web-prueba --uid=alumno python3 /tmp/web_hostil.py 8000 {nombre}; sleep 1")


class Navegante:
    """Cliente HTTP sin navegador, para comprobar cabeceras una a una."""
    def __init__(self, url):
        self.base, self.galletas = re.match(r"https?://[^/]+", url)[0], {}
        self.primera = self(url[len(self.base):])

    def __call__(self, ruta, metodo="GET", cuerpo=None, **cab):
        servidor, puerto = self.base.split("//")[1].split(":")
        c = http.client.HTTPConnection(servidor, int(puerto), timeout=20)
        h = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.galletas.items()), **{k.replace("_", "-"): v for k, v in cab.items()}}
        c.request(metodo, ruta, cuerpo, {k: v for k, v in h.items() if v})
        r = c.getresponse()
        r.cuerpo = r.read()
        for x in r.headers.get_all("Set-Cookie") or []:
            n, _, v = x.split(";")[0].partition("=")
            self.galletas[n] = v
        c.close()
        return r


def http_con(base, galleta):
    try:
        return urllib.request.urlopen(urllib.request.Request(base + "/", headers={"Cookie": galleta}), timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code


def pregunta(base, linea, galletas):
    servidor, puerto = base.split("//")[1].split(":")
    with socket.create_connection((servidor, int(puerto)), 10) as s:
        s.sendall(f"{linea}\r\nHost: {servidor}:{puerto}\r\nCookie: {'; '.join(f'{k}={v}' for k, v in galletas.items())}\r\nConnection: close\r\n\r\n".encode())
        s.settimeout(10)
        with contextlib.suppress(OSError):
            return b"".join(iter(lambda: s.recv(4096), b""))
        return b""


def gotas(n):
    t = time.time()
    with contextlib.suppress(Exception):
        n("/gota")
    return time.time() - t


def probar_web(a, ana, ben, i, j):
    pide = lambda c, e, puerto=8000: c(f"entradas/{e}/web", {"puerto": puerto})
    print("— Abrir")
    l = ana(f"entradas/{i}/puertos")[1]
    ok("puertos que escuchan", any(x["puerto"] == 8000 and x["web"] for x in l), l)
    s, d = pide(ana, i)
    ok("billete", s == 200, d)
    n = Navegante(d["url"])
    ok("la primera vez limpia lo que hubiera en ese origen", n.primera.status == 200 and b"limpia.js" in n.primera.cuerpo)
    otra = Navegante(d["url"])
    ok("el billete vale una vez", otra.primera.status == 403 and not otra.galletas)
    r = n("/")
    ok("se ve la web", r.status == 200 and "soy la web de ana" in r.cuerpo.decode(), r.status)
    ok("sin galleta no se ve", Navegante(n.base + "/").primera.status == 403)
    ok("con la galleta del portal tampoco", http_con(n.base, ana.galleta) == 403)
    ok("la misma web, siempre en el mismo puerto", pide(ana, i)[1]["url"].startswith(n.base + "/"), n.base)
    s, d = pide(ben, i)
    ok("un compañero no puede, y no se le dice que existe", s == 404, d)
    m = Navegante(pide(ana, i, 8001)[1]["url"])
    r = m("/")
    ok("puerto sin nada: lo explica", r.status == 502 and "puerto 8001" in r.cuerpo.decode())
    ok("otro puerto, otro origen", m.base != n.base, (m.base, n.base))

    print("— Lo que llega a la máquina")
    n.galletas.update({"vdi_sesion": "NO", "vdi_alta": "NO", "otra_aplicacion": "NO", "PUPITRE_x": "NO"})
    e = json.loads(n("/eco?a=1&b=%2F..%2f", Referer=n.base + "/pagina?x=1", Authorization="Bearer pup_clavedelportal", X_Pupitre_Sesion="marca", X_Forwarded_For="1.2.3.4").cuerpo)
    cab = {k.lower(): v for k, v in e["cabeceras"]}
    ok("ninguna galleta del portal ni de otros programas", "cookie" not in cab, cab.get("cookie"))
    ok("ni una clave de API", "authorization" not in cab and "x-pupitre-sesion" not in cab and '"NO"' not in json.dumps(e))
    ok("la ruta llega tal cual, y cree que está en localhost", e["ruta"] == "/eco?a=1&b=%2F..%2f" and cab["host"] == "localhost:8000" and cab["referer"] == "http://localhost:8000/pagina?x=1", cab)
    e = json.loads(n("/eco", Authorization="Basic dXN1OmNsYXZl").cuerpo)
    ok("la contraseña de la propia web sí llega (.htpasswd)", ["authorization", "Basic dXN1OmNsYXZl"] in [[k.lower(), v] for k, v in e["cabeceras"]])
    dato = os.urandom(5 * 2**20)
    e = json.loads(n("/eco", "POST", dato, Origin=n.base, Content_Type="application/octet-stream").cuerpo)
    ok("subir 5 MB", e["suma"] == hashlib.sha256(dato).hexdigest() and ["origin", "http://localhost:8000"] in [[k.lower(), v] for k, v in e["cabeceras"]], e["cabeceras"])
    t = time.time()
    r = n("/grande")
    ok("bajar 30 MB", len(r.cuerpo) == 30 * 2**20, f"{30 / (time.time() - t):.0f} MB/s")
    ok("HEAD y 404 de la web", n("/", "HEAD").status == 200 and n("/nada").status == 404)

    print("— Lo que llega al navegador")
    g = n("/entrar").headers.get_all("Set-Cookie") or []
    ok("sus galletas con HttpOnly se quedan en el portal; las del portal no se tocan", [x.split("=")[0] for x in g] == ["tema", "lejos"] and "HttpOnly" not in g[0] and "Lax" in g[0] and "omain" not in g[1], g)
    cab = {k.lower(): v for k, v in json.loads(n("/eco").cuerpo)["cabeceras"]}
    ok("y aun así la web recibe las suyas", {"sesion=secreto-de-ana", "tema=claro"} <= set(cab["cookie"].split("; ")) and "vdi" not in cab["cookie"], cab["cookie"])
    r = n("/limpia")
    malas = [k for k in ("Clear-Site-Data", "Strict-Transport-Security", "Access-Control-Allow-Origin", "Refresh", "Alt-Svc", "Service-Worker-Allowed") if r.headers.get(k)]
    ok("sin cabeceras que afecten a todo el servidor", not malas and r.headers["X-Propia"] == "si", malas)
    ok("con su CSP", "form-action 'self'" in r.headers["Content-Security-Policy"] and "frame-ancestors" in r.headers["Content-Security-Policy"])
    r = n("/reto")
    ok("no puede pedir la cuenta de Windows (NTLM, Kerberos)", r.headers.get_all("WWW-Authenticate") == ['Basic realm="x"'], r.headers.get_all("WWW-Authenticate"))
    va = lambda x: n("/va?a=" + urllib.parse.quote(x, safe=""))
    for x, bien in (("/otra?x=1", "/otra?x=1"), ("http://localhost:8000/dentro", "/dentro"), ("http://127.0.0.1:8000//example.com/x", "/example.com/x"), ("relativa", "relativa")):
        r = va(x)
        ok(f"redirección propia {x}", r.status == 302 and r.headers["Location"] == bien, r.headers["Location"])
    for x in (URL + "/api/yo", "http://10.77.0.1/", "//example.com/", "/\\example.com/", "\\\\example.com", "http://localhost:22/", "http://localhost:8000@example.com/", "javascript:alert(1)", "\thttps://example.com/"):
        r = va(x)
        t = r.cuerpo.decode()
        ok(f"redirección ajena {x!r}: se enseña y no se sigue", r.status == 200 and not r.headers["Location"] and "te lleva a otro sitio" in t and 'href="javascript' not in t, r.status)

    print("— Peticiones que no son de su página")
    ok("POST desde el portal u otra web", [n("/eco", "POST", b"x", Origin=o).status for o in (URL, m.base, "null")] == [403] * 3)
    ok("imagen o fetch desde otra web", n("/eco", Sec_Fetch_Site="same-site", Sec_Fetch_Mode="no-cors").status == 403)
    ok("service worker", n("/sw.js", Service_Worker="script").status == 403)
    r = pregunta(n.base, "GET http://10.77.0.1:22/ HTTP/1.1", n.galletas)
    ok("no sirve de proxy hacia otra dirección", b"SSH-" not in r and r.split(b" ")[1:2] in ([b"400"], [b"404"]), r[:60])
    r = pregunta(n.base, "CONNECT 10.77.0.1:22 HTTP/1.1", n.galletas)
    ok("ni con CONNECT", b"SSH-" not in r and b" 200 " not in r[:20], r[:60])
    ok("el puerto solo puede ser un número", [pide(ana, i, x)[0] for x in ("8000@10.77.0.1", 0, 70000, True, None)] == [400] * 5)

    print("— Permiso retirado con la web abierta")
    goteo = []
    hilo = threading.Thread(target=lambda: goteo.append(gotas(n)))
    hilo.start()
    time.sleep(2)
    a("ajustes/entradas", {"quien": {"web": []}})
    hilo.join(12)
    ok("corta una descarga en marcha", not hilo.is_alive() and goteo and goteo[0] < 8, goteo)
    ok("y no deja pedir nada más", n("/").status == 403)
    a("ajustes/entradas", {"quien": {"web": [{"con": "grupo", "valor": "general/SMX 1A"}]}})
    n = Navegante(pide(ana, i)[1]["url"])
    ok("se recupera", n("/").status == 200)

    print("— Compañeros")
    ok("un alumno no puede enseñar la suya por su cuenta", ana("entradas/compartir", {"escritorios": [i], "puerto": 8000})[0] == 403)
    ok("antes, nada", ben("entradas/companeros")[1] == [])
    ok("el docente lo permite", a("entradas/compartir", {"escritorios": [i], "puerto": 8000})[0] == 200)
    ok("la ve en su lista", [x["id"] for x in ben("entradas/companeros")[1]] == [i])
    b = Navegante(pide(ben, i)[1]["url"])
    ok("y la abre", b("/").status == 200)
    ok("solo ese puerto, y nada más del escritorio", [pide(ben, i, 22)[0], ben(f"entradas/{i}/puertos")[0], ben(f"escritorios/{i}/miniatura")[0], ben(f"escritorios/{i}/apagar", {})[0]] == [404] * 4)
    ok("cada persona con sus galletas: la sesión de Ana no es la de Ben", n("/entrar").status == 200 and "sesion=" not in b("/eco").cuerpo.decode())
    a("entradas/compartir", {"escritorios": [i], "puerto": None})
    time.sleep(1.2)
    ok("al dejar de permitirlo se corta", b("/").status == 403 and pide(ben, i)[0] == 404)

    print("— Clase entera")
    grupo = "?tipo=grupo&valor=" + urllib.parse.quote("general/SMX 1A")
    s, d = a("entradas/clase" + grupo)
    ok("listado", {x["id"] for x in d["escritorios"]} >= {i, j} and d["ssh"] == SSH, [(x["persona"], x["ssh"]) for x in d["escritorios"]])
    s, d = a("entradas/clase/8000" + grupo)
    ok("quién tiene algo en ese puerto", d.get(i) is True and d.get(j) is True, d)
    ok("no es para el alumnado", ana("entradas/clase" + grupo)[0] == 403)
    ok("el docente abre la de su alumna, y queda en Actividad", Navegante(pide(a, i)[1]["url"])("/").status == 200 and actividad("Abre la web de «Mi Debian» de ana") == ["docente"])
    print("— Cerrar sesión")
    n = Navegante(pide(ana, i)[1]["url"])
    ana("salir", {})
    time.sleep(1.2)
    ok("al salir de Pupitre se cierra también la web", n("/").status == 403)
    volver(ana)


def volver(ana):
    ana.galleta = None
    ana("entrar", {"usuario": "ana", "clave": (DATOS / "clave-ana").read_text()})


# ---------------------------------------------------------------- La web hostil, en un navegador de verdad
INTENTOS = """async ([portal, otra, red, ajena]) => {
  const r = {}, prueba = async (n, f) => { try { r[n] = await Promise.race([f(), new Promise((_, x) => setTimeout(() => x(new Error("sin respuesta")), 4000))]); } catch (e) { r[n] = "NO " + (e.name || "") + " " + String(e.message || e).slice(0, 60); } };
  await prueba("leer la API", async () => "SI " + (await (await fetch(portal + "/api/estado", { credentials: "include" })).text()).slice(0, 50));
  await prueba("pedir a ciegas", async () => { const x = await fetch(portal + "/api/salir", { method: "POST", mode: "no-cors", credentials: "include", headers: { "Content-Type": "text/plain" }, body: "{}" }); return "enviado " + x.type; });
  await prueba("imagen del portal", () => new Promise((si, no) => { const i = new Image(); i.onload = () => si("SI"); i.onerror = () => no(new Error("no carga")); i.src = portal + "/web/icono.svg?x=" + Math.random(); }));
  await prueba("guion del portal", () => new Promise((si, no) => { const i = document.createElement("script"); i.type = "module"; i.onload = () => si("SI"); i.onerror = () => no(new Error("no carga")); i.src = portal + "/web/nucleo.js"; document.head.append(i); }));
  await prueba("websocket al portal", () => new Promise((si, no) => { const w = new WebSocket(portal.replace("http", "ws") + "/api/escritorios/" + ajena + "/pantalla"); w.onopen = () => si("SI"); w.onerror = () => no(new Error("no abre")); }));
  await prueba("marco del portal", () => new Promise((si) => { const f = document.createElement("iframe"); f.onload = () => { let d = "ajeno"; try { d = f.contentDocument ? "vacío" : "ajeno"; } catch { /* ajeno */ } si("marco " + d); }; f.src = portal + "/"; document.body.append(f); }));
  await prueba("la web de otra persona", async () => "SI " + (await (await fetch(otra + "/", { credentials: "include" })).text()).slice(0, 30));
  await prueba("escribir en la web de otra persona", async () => { await fetch(otra + "/eco?escrito", { method: "POST", mode: "no-cors", credentials: "include", body: "x" }); return "enviado"; });
  await prueba("la red del centro", async () => { await fetch(red, { mode: "no-cors" }); return "SI"; });
  await prueba("service worker", async () => { await navigator.serviceWorker.register("/sw.js"); return "SI"; });
  r["galletas que lee"] = document.cookie; r["lo guardado que lee"] = Object.keys(localStorage).join();
  return r;
}"""
PLANTAR = """(mala) => { document.cookie = "vdi_sesion=" + mala + "; path=/api"; document.cookie = "vdi_sesion=" + mala + "; path=/api/yo"; }"""
DESALOJAR = """(mala) => { for (let k = 0; k < 400; k++) document.cookie = "relleno" + k + "=1; path=/"; document.cookie = "vdi_sesion=" + mala + "; path=/";
  const n = document.cookie.split("; ").length; for (let k = 0; k < 400; k++) document.cookie = "relleno" + k + "=; path=/; max-age=0"; return n; }"""
FORMULARIO = """([u, t]) => { const f = document.createElement("form"), i = document.createElement("input"); f.method = "post"; f.action = u; f.enctype = t; f.target = "marco"; i.name = '{"web":false,"a":"'; i.value = '"}'; f.append(i); document.body.append(f); f.submit(); }"""
OTRA_VENTANA = "(() => { try { return !window.w || window.w.closed || (window.w.document, false); } catch { return true; } })()"
WS = """() => new Promise((si) => { const w = new WebSocket(location.origin.replace("http", "ws") + "/ws"), l = []; w.binaryType = "arraybuffer"; w.onopen = () => { w.send("hola"); w.send(new Uint8Array(70000).fill(7)); };
  w.onmessage = (m) => { l.push(typeof m.data === "string" ? m.data : m.data.byteLength); if (l.length === 2) { w.close(); si(l); } }; w.onerror = () => si("error"); })"""


def navegador(pw):
    chrome = str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome")))
    return pw.chromium.launch(executable_path=chrome, args=["--no-sandbox"])


def entrar_en(p, usuario):
    p.goto(URL)
    p.fill("[name=usuario]", usuario)
    p.fill("[name=clave]", (DATOS / ("clave-prueba" if usuario == "docente" else f"clave-{usuario}")).read_text())
    p.click("button[type=submit]")
    p.wait_for_selector("nav")


def yo_soy(p):
    return p.evaluate("async () => (await (await fetch('/api/yo')).json()).persona?.usuario || null")


def ver_web(c, e, puerto=8000):
    v = c.new_page()
    v.goto(f"{URL}/ver?id={e}&puerto={puerto}")
    with contextlib.suppress(Exception):
        v.get_by_role("button", name="Ver la web").click(timeout=3000)
    v.wait_for_url(re.compile(r":81[6-8]\d/$"), timeout=15000)
    v.wait_for_selector("h1")
    return v


def pinta(r):
    for k, x in r.items():
        print("     ", k, "→", x)


def probar_ataques(a, ana, ben, i, j):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        nav = navegador(pw)
        ctx = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800})
        p, errores = ctx.new_page(), []
        p.on("pageerror", lambda e: errores.append(str(e)))
        entrar_en(p, "docente")
        mala = ana.galleta.split("=", 1)[1]
        print("— Usarla como cualquiera")
        v = ver_web(ctx, i)
        ok("el docente ve la web de Ana, con su estilo y su JavaScript", v.inner_text("h1") == "Hola, soy la web de ana" and v.inner_text("#js") == "con js"
           and v.evaluate("getComputedStyle(document.querySelector('h1')).color") == "rgb(1, 2, 3)")
        origen = v.evaluate("location.origin")
        ok("en otro origen, sin saber quién la abrió ni de dónde viene", origen != URL and v.evaluate("window.opener === null && document.referrer === ''"), v.evaluate("document.referrer"))
        w = ver_web(ctx, j)
        otra = w.evaluate("location.origin")
        w.evaluate("localStorage.setItem('secreto-de-ben', '1')")
        ok("websocket: texto y binario", v.evaluate(WS) == ["eco:hola", 70000])
        v.goto(origen + "/entrar")
        w.goto(otra + "/entrar")

        print("— La web hostil, a través de Pupitre")
        v.goto(origen + "/ataque")
        r = v.evaluate(INTENTOS, [URL, otra, "http://10.77.0.1/", i])
        pinta(r)
        ok("no llega ni a la API, ni a otras webs, ni a la red", all(r[k].startswith("NO") for k in r if k not in ("marco del portal", "galletas que lee", "lo guardado que lee")))
        ok("no lee la galleta del portal, ni las HttpOnly de nadie", not re.search("vdi_|secreto|pupitre", r["galletas que lee"]), r["galletas que lee"])
        ok("ni lo guardado por el portal u otras webs", r["lo guardado que lee"] == "")
        ok("el portal no se deja poner en un marco", all(not f.evaluate("!!document.querySelector('nav, form')") for f in v.frames[1:]))
        v.evaluate(FORMULARIO, [URL + "/api/salir", "text/plain"])
        v.evaluate("(u) => { window.w = window.open(u + '/', 'v'); }", URL)
        time.sleep(2)
        ok("abrir el portal en otra ventana no le da nada", v.evaluate(OTRA_VENTANA))
        ok("y la sesión sigue en su sitio", yo_soy(p) == "docente")

        print("— La misma, sin pasar por Pupitre: otro puerto cualquiera de este servidor, sin nuestra CSP")
        suelta = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).parent / "web_hostil.py"), "8190", "suelta"])
        time.sleep(1)
        try:
            x = ctx.new_page()
            x.goto("http://127.0.0.1:8190/ataque")
            r = x.evaluate(INTENTOS, [URL, otra, "http://127.0.0.1:8190/", i])
            pinta(r)
            ok("la puerta del portal aguanta sola", all(r[k].startswith("NO") for k in ("leer la API", "imagen del portal", "guion del portal", "websocket al portal", "la web de otra persona")) and not re.search("vdi_|secreto", r["galletas que lee"]))
            ok("lo enviado a ciegas no ha hecho nada en el portal", yo_soy(p) == "docente")
            for ruta, tipo in (("salir", "text/plain"), ("salir", "application/x-www-form-urlencoded"), ("ajustes/entradas", "text/plain")):
                x.evaluate(FORMULARIO, [f"{URL}/api/{ruta}", tipo])
                time.sleep(.5)
            ok("ni con formularios", yo_soy(p) == "docente" and a("ajustes/entradas")[1]["web"]["activa"])
            escritas = [z for z in w.evaluate("async () => await (await fetch('/visto')).json()") if "escrito" in z["ruta"]]
            ok("ni en la web de otra persona", not escritas, escritas)
            servicio = any("vdi_sesion" in json.dumps(z) for z in x.evaluate("async () => await (await fetch('/visto')).json()"))
            print("      un programa puesto directamente en el servidor sí recibiría la galleta del navegador:", servicio)
        finally:
            suelta.terminate()
        sucio = [z for z in v.evaluate("async () => await (await fetch('/visto')).json()") if re.search("vdi_|pupitre_", json.dumps(z["cabeceras"]))]
        ok("a la máquina de Ana no ha llegado nunca una galleta del portal", not sucio, sucio[:1])

        print("— Cambiarle la sesión al docente por la de Ana")
        v.evaluate(PLANTAR, mala)
        ok("galleta plantada en /api: el docente sigue siendo él", yo_soy(p) == "docente", yo_soy(p))
        p.reload()
        p.wait_for_selector("nav")
        ok("también al recargar", yo_soy(p) == "docente" and "Marta Soler" in p.inner_text(".cuenta-yo"))
        k = v.evaluate(DESALOJAR, mala)
        quedan = {c["path"]: "la de Ana" if c["value"] == mala else "la buena" for c in ctx.cookies(URL + "/api/yo") if c["name"] == "vdi_sesion"}
        print("      galletas a la vista:", k, "· sesiones tras el desalojo:", quedan)
        ok("el desalojo ha funcionado, así que la prueba vale", quedan.get("/") == "la de Ana", quedan)
        p.reload()
        p.wait_for_timeout(1500)
        t = p.inner_text("#app")
        ok("desalojada la buena, la de Ana no se usa sin preguntar", "¿Eres tú?" in t and "Ana Pérez" in t, t[:150].replace("\n", " "))
        p.screenshot(path=str(FOTOS / "ataque-sesion-ajena.png"))
        with contextlib.suppress(Exception):
            p.get_by_role("button", name="Entrar con mi cuenta").click(timeout=3000)
            p.wait_for_selector("[name=clave]")
        entrar_en(p, "docente")
        ok("y se vuelve a entrar con la propia", yo_soy(p) == "docente")
        volver(ana)
        ok("sin errores de JavaScript en el portal", not errores, errores)
        nav.close()


# ---------------------------------------------------------------- Escritorio remoto en el navegador
def dentro_rdp(i, orden, s=20):
    """Como «alumno», en la sesión que ha abierto xrdp y no en la pantalla del escritorio."""
    return vm(i, "P=$(pgrep -u alumno -f 'Xorg :1[0-9]' | head -1); D=$(tr '\\0' ' ' </proc/$P/cmdline | grep -o ':1[0-9]' | head -1); "
                 f"runuser -u alumno -- env DISPLAY=$D HOME=/home/alumno XDG_RUNTIME_DIR=/run/user/1000 bash -c {json.dumps(orden)}", s)


def guardado(p, i, texto, s=20):
    """Ctrl+S hasta que ~/r.txt tenga «texto», y devuelve lo que tenga. Un pegado llega cuando la máquina ha pedido y recibido el contenido, que no tiene plazo fijo."""
    r = ""

    def esta():
        nonlocal r
        p.keyboard.press("Control+KeyS"); p.wait_for_timeout(500)
        r = (dentro_rdp(i, "cat ~/r.txt") or "").replace("\r", "").strip()
        return r == texto
    espera(esta, s)
    return r


def entrar_rdp(p, i, clave):
    """xrdp no tiene autenticación de red: pregunta el usuario y la contraseña en su propia pantalla, y se teclea a través del protocolo."""
    p.goto(f"{URL}/rdp?id={i}")
    p.wait_for_selector("#pantalla", state="visible", timeout=20000)
    p.wait_for_timeout(4000)
    p.screenshot(path=str(FOTOS / "rdp-entrada.png"))
    for x in ("alumno", clave):
        p.keyboard.type(x, delay=40)
        p.keyboard.press("Tab" if x == "alumno" else "Enter")


def colores(p):
    return p.evaluate("() => { const c = document.getElementById('pantalla'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = new Set(); for (let k = 0; k < d.length; k += 4 * 97) s.add(d[k] << 16 | d[k + 1] << 8 | d[k + 2]); return s.size; }")


def canal_rdp(p, i, billete):
    """Abre el canal a mano desde la página, con ese billete. «cerrado», o el primer byte de lo que conteste."""
    from vdi.rdp_web import VERSION, der, entero
    x224 = bytes.fromhex("030000130ee000000000000100080003000000")
    pdu = der(0x30, der(0xA0, entero(VERSION)) + der(0xA2, der(12, b"10.77.0.1:22")) + der(0xA3, der(12, billete.encode())) + der(0xA6, der(4, x224)))
    return p.evaluate("""([u, l]) => new Promise((s) => { const w = new WebSocket(u); w.binaryType = "arraybuffer"; w.onopen = () => w.send(new Uint8Array(l)); w.onerror = () => s("cerrado"); w.onclose = () => s("cerrado");
        w.onmessage = (m) => { s(new Uint8Array(m.data)[0]); w.close(); }; setTimeout(() => s("nada"), 12000); })""", [URL.replace("http", "ws") + f"/api/entradas/{i}/rdp", list(pdu)])


def probar_rdp(a, ana, ben, i):
    from playwright.sync_api import sync_playwright
    clave = "prueba" + secrets.token_hex(6)
    vm(i, f"echo 'alumno:{clave}' | chpasswd")
    if not vm(i, "which xrdp"):
        print("     ", vm(i, "apt-get update >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends xrdp xorgxrdp xauth 2>&1 | tail -1", 300))
    vm(i, "echo exec dbus-run-session startxfce4 > /home/alumno/.xsession; chown alumno: /home/alumno/.xsession")
    a("ajustes/visores", {"rdp": True})
    a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": True, "rdp_usuario": "alumno"})
    ok("un compañero no puede", ben(f"entradas/{i}/rdp", {})[0] == 404 and ana(f"entradas/{i}/rdp", {})[0] == 200)
    with sync_playwright() as pw:
        nav = navegador(pw)
        ctx = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800})
        p, dicho = ctx.new_page(), []
        p.on("console", lambda m: dicho.append(m.text))
        p.on("pageerror", lambda e: dicho.append("ERROR " + str(e)))
        entrar_en(p, "ana")
        # Como al llegar desde Moodle: la galleta es de una sesión que no abrió esta página, pero es la misma persona que la última vez
        p.evaluate("localStorage.setItem('marca', '-')")
        p.goto(f"{URL}/consola?id={i}")
        p.wait_for_timeout(5000)
        ok("la misma persona llega a la consola sin preguntas", "/consola?id=" + i in p.url and p.is_visible("#pantalla canvas"), p.url)
        vm(i, "sed -i 's/^security_layer=.*/security_layer=rdp/' /etc/xrdp/xrdp.ini; systemctl restart xrdp; sleep 1")
        p.goto(f"{URL}/rdp?id={i}")
        p.get_by_role("heading", name="No se puede abrir").wait_for(timeout=15000)
        ok("sin cifrar no se abre, y dice qué hacer", "security_layer=tls" in p.inner_text("#app"))
        vm(i, "sed -i 's/^security_layer=.*/security_layer=negotiate/' /etc/xrdp/xrdp.ini; systemctl restart xrdp; sleep 1")
        def pide_billete(quien):
            """xrdp acaba de reiniciarse y puede no contestar a la primera."""
            for _ in range(10):
                s, d = quien(f"entradas/{i}/rdp", {})
                if s == 200: return d["billete"]
                time.sleep(1)
            raise AssertionError((s, d))
        s, d = a(f"entradas/{i}/rdp", {})
        ok("quien da la clase no entra sin tomar antes el control", s == 409 and "Controlar" in d["error"], d)
        a("aula/modo", {"escritorio": i, "modo": "controlar"})
        billete, del_docente = pide_billete(ana), pide_billete(a)
        a("aula/modo", {"escritorio": i, "modo": "mirar"})
        ok("canal: sin billete, con uno inventado o con el de otra persona, no", [canal_rdp(p, i, x) for x in ("-", "x" * 32, del_docente)] == ["cerrado"] * 3)
        ok("canal: el suyo vale una vez", [canal_rdp(p, i, billete) for _ in range(2)] == [0x30, "cerrado"])
        t = time.time()
        entrar_rdp(p, i, clave)
        fin = time.time() + 40
        while time.time() < fin and not (p.is_visible("#pantalla") and colores(p) > 40):
            p.wait_for_timeout(500)
        ok("se ve el escritorio remoto", p.is_visible("#pantalla") and colores(p) > 40, (f"{time.time() - t:.1f} s", dicho[-5:]))
        p.wait_for_timeout(5000)
        p.screenshot(path=str(FOTOS / "rdp-escritorio.png"))
        dentro_rdp(i, "rm -f ~/r.txt; touch ~/r.txt; setsid mousepad ~/r.txt >/dev/null 2>&1 &")
        p.wait_for_timeout(5000)
        p.focus("#pantalla")
        for k in ("KeyH", "KeyO", "KeyL", "KeyA", "Space", "Semicolon", "KeyA", "Space"):       # «Semicolon» es la ñ en un teclado español
            p.keyboard.press(k)
        p.keyboard.down("AltRight"), p.keyboard.press("Digit2"), p.keyboard.up("AltRight")
        p.keyboard.press("Control+KeyS")
        p.wait_for_timeout(2000)
        p.screenshot(path=str(FOTOS / "rdp-escribiendo.png"))
        r = dentro_rdp(i, "cat ~/r.txt")
        ok("se teclea con la distribución española", (r or "").strip() == "hola ña @", r)
        # Portapapeles, con y sin permiso para leer el del equipo
        p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyC")
        p.wait_for_timeout(1500)
        p.click("#portapapeles")
        p.screenshot(path=str(FOTOS / "rdp-portapapeles.png"))
        ok("lo copiado en el escritorio sale en el panel", p.input_value("dialog textarea").strip() == "hola ña @", p.input_value("dialog textarea"))
        p.fill("dialog textarea", "del equipo: ñ € 1\nsegunda")
        p.get_by_role("button", name="Enviar al escritorio").click()
        p.wait_for_timeout(800)
        p.focus("#pantalla")
        p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyV")
        r = guardado(p, i, "del equipo: ñ € 1\nsegunda")
        ok("lo enviado desde el panel se pega con Ctrl+V", r == "del equipo: ñ € 1\nsegunda", r)
        p.set_viewport_size({"width": 1000, "height": 700})
        p.wait_for_timeout(5000)
        medida = dentro_rdp(i, "xrandr | grep '*'")
        ok("cambia de tamaño con la ventana", "1000x" in (medida or ""), medida)
        ok("cuenta como alguien dentro", next(e for e in ana("estado")[1]["escritorios"] if e["id"] == i).get("mirando") in (1, None))
        a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": False, "rdp_usuario": "alumno"})
        t = time.time()
        with contextlib.suppress(Exception):
            p.get_by_role("button", name="Volver a entrar").wait_for(timeout=12000)
        ok("retirar el permiso corta", p.get_by_role("button", name="Volver a entrar").is_visible(), f"{time.time() - t:.1f} s")
        p.get_by_role("button", name="Volver a entrar").click()
        p.wait_for_timeout(2500)
        ok("volver a entrar comprueba otra vez el permiso", not p.is_visible("#pantalla") and "Volver a entrar" in p.inner_text("#app"), p.inner_text("#app")[:200])
        a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": True, "rdp_usuario": "alumno"})
        print("     ", dicho[-8:])
        ok("sin avisos de la CSP", not any("Content Security Policy" in x for x in dicho), dicho)
        ok("y la del resto del portal no se ha relajado", "wasm" not in urllib.request.urlopen(URL + "/").headers["Content-Security-Policy"])
        nav.close()
    d = subprocess.run(["journalctl", "--user", "-u", "vdi-" + INST, "-o", "cat", "--no-pager"], capture_output=True, text=True).stdout
    ok("la contraseña no está ni en el registro ni en la base de datos", clave not in d and all(clave.encode() not in f.read_bytes() for f in DATOS.glob("portal.db*")))


def probar_nla(ana, i):
    """Autenticación de red (NLA), que xrdp no tiene: el servidor de FreeRDP, que solo admite NLA, dentro del escritorio. No es Windows, pero el protocolo es el mismo."""
    from playwright.sync_api import sync_playwright
    clave = "nla" + secrets.token_hex(6)
    vm(i, "which winpr-hash3 || DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends freerdp3-shadow-x11 winpr3-utils >/dev/null 2>&1", 300)
    vm(i, f"systemctl stop xrdp xrdp-sesman nla; pkill -u alumno -f 'Xorg :1'; winpr-hash3 -u alumno -p {clave} -f sam > /tmp/SAM; chown alumno /tmp/SAM; chmod 600 /tmp/SAM; "
          "systemd-run --quiet --collect --unit=nla --uid=alumno -E DISPLAY=:0 -E XAUTHORITY=/home/alumno/.Xauthority -E HOME=/home/alumno freerdp-shadow-cli3 /port:3389 /sec:nla /sam-file:/tmp/SAM; sleep 4")
    with sync_playwright() as pw:
        nav = navegador(pw)
        p = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800}).new_page()
        entrar_en(p, "ana")
        p.goto(f"{URL}/rdp?id={i}")
        for c, texto in (("mala", "contraseña mala: no entra y lo dice"), (clave, "con la buena, NLA y pantalla")):
            p.wait_for_selector("[name=clave]")
            p.fill("[name=usuario]", "alumno"), p.fill("[name=clave]", c)
            p.click("button[type=submit]")
            p.wait_for_timeout(6000)
            ok(texto, "No se ha podido entrar" in p.inner_text("#app") if c == "mala" else p.is_visible("#pantalla") and colores(p) > 40)
        nav.close()
    vm(i, "systemctl stop nla; rm -f /tmp/SAM; systemctl start xrdp-sesman xrdp")
    d = subprocess.run(["journalctl", "--user", "-u", "vdi-" + INST, "-o", "cat", "--no-pager"], capture_output=True, text=True).stdout
    ok("tampoco queda esa contraseña en ningún sitio", clave not in d and all(clave.encode() not in f.read_bytes() for f in DATOS.glob("portal.db*")))


# ---------------------------------------------------------------- Cómo se ve
def fotos(a, ana, ben, i, j):
    from playwright.sync_api import sync_playwright
    FOTOS.mkdir(parents=True, exist_ok=True)
    a("entradas/compartir", {"escritorios": [j], "puerto": 8000})
    a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": True, "rdp_usuario": "alumno"})
    with sync_playwright() as pw:
        nav = navegador(pw)
        for tema, ancho in (("claro", 1280), ("oscuro", 1280), ("claro", 390)):
            fin = f"{tema}{'-movil' if ancho < 600 else ''}"
            for quien in ("ana", "docente"):
                ctx = nav.new_context(locale="es-ES", viewport={"width": ancho, "height": 844 if ancho < 600 else 800}, color_scheme="dark" if tema == "oscuro" else "light")
                ctx.add_init_script(f"if (location.port === '{PUERTO}') localStorage.setItem('tema', '{tema}')")
                p, mal = ctx.new_page(), []
                p.on("pageerror", lambda e: mal.append(str(e)))
                p.on("console", lambda m: mal.append(m.text) if m.type == "error" else None)
                entrar_en(p, quien)
                p.wait_for_timeout(1200)

                def foto(n):
                    p.wait_for_timeout(700)
                    p.screenshot(path=str(FOTOS / f"{n}-{fin}.png"))
                    ancha = p.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
                    ok(f"{n} {fin}: cabe", not ancha)

                def opcion(nombre, texto):
                    p.locator("article, .tarjeta, tr").filter(has_text=nombre).last.locator("details.menu > summary").first.click()
                    p.get_by_role("button", name=texto, exact=True).first.click()
                if quien == "ana":
                    opcion("Mi Debian", "Entrar por SSH"); foto("ssh")
                    for s in p.locator("dialog summary").all():
                        s.click()
                    foto("ssh-abierto"); p.keyboard.press("Escape")
                    opcion("Mi Debian", "Ver mi web"); p.wait_for_selector("dialog .webs, dialog code"); foto("mi-web"); p.keyboard.press("Escape")
                    p.goto(f"{URL}/#webs"); p.wait_for_timeout(1500); foto("webs-clase")
                    p.goto(f"{URL}/ver?id={j}&puerto=8000"); p.wait_for_timeout(1500); foto("aviso-web")
                    p.goto(URL); p.wait_for_selector("nav"); p.wait_for_timeout(1200)
                    if ancho < 600 and not p.locator(".cuenta-yo").is_visible():
                        p.get_by_role("button", name=re.compile("Menú|menú")).first.click()
                    p.locator(".cuenta-yo").click(); p.wait_for_timeout(600); p.locator(".cuenta-ssh").scroll_into_view_if_needed(); foto("cuenta")
                    p.get_by_role("button", name="Poner una clave").click(); foto("poner-clave"); p.keyboard.press("Escape")
                else:
                    p.goto(f"{URL}/#entradas-clase"); p.wait_for_timeout(1500)
                    p.get_by_role("button", name="Ver quién la tiene").click(); p.wait_for_timeout(3000); foto("clase")
                    p.goto(f"{URL}/#entradas"); p.wait_for_timeout(1500); foto("administracion")
                ok(f"{quien} {fin}: sin errores", not mal, mal)
                ctx.close()
        nav.close()


if __name__ == "__main__":
    que = set(sys.argv[1:]) or {"ssh", "web", "ataques", "fotos", "rdp"}
    a = admin()
    ana = cuenta(a, "ana", "Ana Pérez")
    s, d = a("ajustes/entradas", {"ssh": True, "web": True, "quien": {q: [{"con": "grupo", "valor": "general/SMX 1A"}] for q in ("ssh", "web")}})
    ok("activar en administración", s == 200, d)
    i = de(a, ana, "Mi Debian")
    if "ssh" in que:
        probar_ssh(a, ana, i)
    if que & {"web", "ataques", "fotos", "rdp"}:
        ben = cuenta(a, "ben", "Ben Roca")
        j = de(a, ben, "Servidor")
        poner_web(i, "ana"), poner_web(j, "ben")
    if "web" in que:
        probar_web(a, ana, ben, i, j)
    if "ataques" in que:
        probar_ataques(a, ana, ben, i, j)
    if "rdp" in que:
        probar_rdp(a, ana, ben, i)
        probar_nla(ana, i)
    if "fotos" in que:
        fotos(a, ana, ben, i, j)
    print("\nTodo bien" if not C.malos else f"\n{C.malos} fallos")
    sys.exit(bool(C.malos))
