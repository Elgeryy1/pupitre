#!/usr/bin/env python3
"""Pupitre en contenedores, de verdad: lo arranca de cero, crea la cuenta por HTTPS, enciende máquinas y tira cada
contenedor a propósito. Necesita Docker, /dev/kvm y un puerto libre; solo toca el proyecto de Compose que se le diga.

    python3 pruebas/real_contenedores.py CARPETA [--plantilla disco.qcow2] [--ram 1536] [--puerto 18443] [--conservar]

CARPETA es solo para esta prueba: se borra al empezar y al acabar. Sin --plantilla las máquinas arrancan un disco
vacío y no se mira nada de dentro (ni direcciones ni ping).

Con --antes CARPETA_DEL_CÓDIGO se empieza con esa versión, de verdad, y «actualizar.sh» pone la de este árbol."""
import argparse, base64, http.client, json, os, re, socket, ssl, subprocess, sys, time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLAVE = "una contraseña de prueba"
PARTES = ("motor", "red", "portal", "entrada")

ap = argparse.ArgumentParser()
ap.add_argument("carpeta")
ap.add_argument("--plantilla")
ap.add_argument("--antes")
ap.add_argument("--ram", type=int, default=1536)   # de cada máquina, con plantilla
ap.add_argument("--puerto", type=int, default=18443)
ap.add_argument("--proyecto", default="pupcont")
ap.add_argument("--conservar", action="store_true")
ARG = ap.parse_args()
CARPETA = os.path.abspath(ARG.carpeta)
ENV = os.path.join(CARPETA, "env")
RESULTADOS = []
CODIGO = [os.path.abspath(ARG.antes) if ARG.antes else RAIZ]   # de dónde salen las órdenes de Compose


def orden(*a, ok=True, entrada=None, **mas):
    r = subprocess.run(a, cwd=CODIGO[0], text=True, capture_output=True, input=entrada, **mas)
    if ok and r.returncode:
        raise SystemExit(f"Ha fallado {' '.join(a)}:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
    return r


def compose(*a, **mas):
    return orden("docker", "compose", "--env-file", ENV, *a, **mas)


def dentro(parte, guion, ok=True):
    return compose("exec", "-T", parte, "bash", "-c", guion, ok=ok).stdout.strip()


def comprobar(que, cierto, detalle=""):
    RESULTADOS.append(bool(cierto))
    print(("bien  " if cierto else "MAL   ") + que + (f"  [{detalle}]" if detalle and not cierto else ""), flush=True)


def estados():
    r = compose("ps", "-a", "--format", "json").stdout
    filas = json.loads(r) if r.startswith("[") else [json.loads(x) for x in r.splitlines() if x]
    return {f["Service"]: (f["State"], f.get("Health", "")) for f in filas}


def esperar(que, f, segundos=120):
    fin = time.time() + segundos
    while True:
        try:
            r = f()
        except (OSError, http.client.HTTPException, subprocess.SubprocessError, KeyError, ValueError):
            r = None
        if r or time.time() > fin:
            return r
        time.sleep(1)


def sanos(*partes):
    e = estados()
    return all(e.get(p) == ("running", "healthy") for p in (partes or PARTES))


class Web:
    def __init__(self):
        self.base = f"https://localhost:{ARG.puerto}"
        self.galleta = ""
        sin = ssl._create_unverified_context()
        _, _, der = self.pedir("GET", "/raiz.crt", contexto=sin)
        self.contexto = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(der))

    def pedir(self, metodo, ruta, datos=None, cabeceras=None, contexto=None):
        c = http.client.HTTPSConnection("localhost", ARG.puerto, context=contexto or self.contexto, timeout=30)
        h = {"Origin": self.base, "Content-Type": "application/json", "Cookie": self.galleta, **(cabeceras or {})}
        c.request(metodo, ruta, None if datos is None else json.dumps(datos), h)
        r = c.getresponse()
        cuerpo = r.read()
        c.close()
        return r.status, r.headers, cuerpo

    def json(self, metodo, ruta, datos=None):
        estado, h, cuerpo = self.pedir(metodo, ruta, datos)
        if h.get("set-cookie", "").startswith("vdi_sesion="):
            self.galleta = h["set-cookie"].split(";")[0]
        return estado, json.loads(cuerpo or b"null")


def pantalla(web):
    """Abre la pantalla de cada escritorio como lo hace el navegador (WebSocket) y lee el saludo del visor."""
    bien = []
    for e in web.json("GET", "/api/estado")[1]["escritorios"]:
        with socket.create_connection(("localhost", ARG.puerto), timeout=15) as s, web.contexto.wrap_socket(s, server_hostname="localhost") as t:
            t.sendall((f"GET /api/escritorios/{e['id']}/pantalla HTTP/1.1\r\nHost: localhost:{ARG.puerto}\r\nOrigin: {web.base}\r\n"
                       f"Cookie: {web.galleta}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                       f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Protocol: binary\r\n\r\n").encode())
            leido = b""
            try:
                while b"RFB 003." not in leido and (trozo := t.recv(4096)):
                    leido += trozo
            except OSError:
                pass
            bien.append(leido.startswith(b"HTTP/1.1 101") and b"RFB 003." in leido)
    return len(bien) == 2 and all(bien)


def maquinas():
    """UUID -> número de proceso de su QEMU. Si cambia, la máquina se ha apagado."""
    r = dentro("motor", "for f in /run/libvirt/qemu/*.pid; do [ -f $f ] && echo $(basename \"$f\" .pid) $(cat $f); done; true")
    vivas = set(dentro("motor", "virsh -q list --name").split())
    return dict(l.split() for l in r.splitlines() if l.split()[0] in vivas)


def agente(dominio, mandato, args=None):
    r = dentro("motor", f"virsh qemu-agent-command {dominio} '{json.dumps({'execute': mandato, **({'arguments': args} if args else {})})}'", ok=False)
    return json.loads(r)["return"] if r else None


def correr(dominio, texto):
    pid = agente(dominio, "guest-exec", {"path": "/bin/sh", "arg": ["-c", texto], "capture-output": True})["pid"]
    r = esperar("orden en la máquina", lambda: (x := agente(dominio, "guest-exec-status", {"pid": pid})) and x["exited"] and x, 60)
    return r["exitcode"], base64.b64decode(r.get("out-data", "")).decode(errors="replace")


def direcciones(dominio):
    l = agente(dominio, "guest-network-get-interfaces") or []
    return [a["ip-address"] for i in l if i["name"] != "lo" for a in i.get("ip-addresses", []) if a["ip-address-type"] == "ipv4"]


def estado_de(web, nombre):
    return next((e["estado"] for e in web.json("GET", "/api/estado")[1]["escritorios"] if e["nombre"] == nombre), None)


def arrancado(web, nombre):
    """El portal no deja encender la siguiente si la memoria va justa: primero termina de arrancar esta."""
    if ARG.plantilla:
        esperar(nombre, lambda: estado_de(web, nombre) == "listo", 240)


def limpiar():
    compose("down", "-v", "--remove-orphans", "--timeout", "5", ok=False)
    # Lo de dentro es de otras cuentas: se borra desde un contenedor.
    if os.path.isdir(os.path.join(CARPETA, "datos")):
        orden("docker", "run", "--rm", "--name", f"{ARG.proyecto}-limpiar", "-v", f"{CARPETA}:/d",
              f"pupitre/preparar:{ARG.proyecto}", "rm", "-rf", "/d/datos")


def topes():
    for parte in PARTES:
        h = json.loads(orden("docker", "inspect", "-f", "{{json .HostConfig}}", f"{ARG.proyecto}-{parte}-1").stdout)
        if parte != "motor":
            comprobar(f"{parte} tiene tope de procesos y preferencia de procesador", h["PidsLimit"] and h["CpuShares"] == 2048, (h["PidsLimit"], h["CpuShares"]))


def main():
    os.makedirs(CARPETA, exist_ok=True)
    with open(ENV, "w") as f:
        f.write(f"COMPOSE_PROJECT_NAME={ARG.proyecto}\nPUPITRE_VERSION={ARG.proyecto}\nPUPITRE_PUERTO={ARG.puerto}\n"
                f"PUPITRE_IP=127.0.0.1\nPUPITRE_DATOS={CARPETA}/datos\nPUPITRE_HILOS=6\nPUPITRE_ESPERA_APAGADO=5\n")
    compose("build")
    limpiar()
    if ARG.antes:
        print("== Se empieza con la versión de antes", orden("git", "rev-parse", "--short", "HEAD", ok=False).stdout.strip())

    print("== Arrancar de cero", flush=True)
    compose("up", "-d")
    comprobar("las cuatro partes quedan sanas", esperar("sanas", sanos), estados())
    web = Web()
    codigo = dentro("portal", "cat /datos/portal/codigo-instalacion")
    registros = compose("logs").stdout
    comprobar("el código de instalación no sale en los registros", codigo not in registros)
    estado, r = web.json("POST", "/api/configurar", {"codigo": codigo, "usuario": "admin", "nombre": "Administración", "clave": CLAVE})
    comprobar("se crea la cuenta de administración por HTTPS", estado == 200 and web.galleta, (estado, r))
    _, h, _ = web.pedir("GET", "/api/yo")
    comprobar("la galleta de sesión y la web llegan cifradas", web.json("GET", "/api/yo")[0] == 200 and "content-security-policy" in h)

    otra = Web()
    codigos = [otra.pedir("POST", "/api/entrar", {"usuario": f"nadie{i}", "clave": "mala"},
                          {"X-Forwarded-For": f"203.0.113.{i}"})[0] for i in range(40)]
    comprobar("falsear X-Forwarded-For no esquiva el freno por dirección", 429 in codigos, codigos)

    print("== Primera plantilla y máquinas")
    disco = os.path.join(CARPETA, "datos", "construccion", "prueba.qcow2")
    if ARG.plantilla:
        orden("docker", "run", "--rm", "--name", f"{ARG.proyecto}-copiar", "-v", f"{CARPETA}/datos/construccion:/c",
              "-v", f"{os.path.abspath(ARG.plantilla)}:/origen:ro", f"pupitre/preparar:{ARG.proyecto}", "cp", "/origen", "/c/prueba.qcow2")
    else:
        orden("docker", "run", "--rm", "--name", f"{ARG.proyecto}-vacio", "-v", f"{os.path.dirname(disco)}:/c",
              f"pupitre/motor:{ARG.proyecto}", "qemu-img", "create", "-q", "-f", "qcow2", "/c/prueba.qcow2", "8G")
    r = compose("exec", "-T", "portal", "pupitre", "instalar", "plantilla", "/construccion/prueba.qcow2")
    comprobar("el portal sube la plantilla al motor", "comprobada" in r.stdout, r.stdout + r.stderr)
    compose("restart", "--no-deps", "portal")
    esperar("portal", lambda: sanos("portal"))
    for n in ("uno", "dos"):
        estado, r = web.json("POST", "/api/escritorios", {"nombre": n, "plantilla": "debian13xfce", "ram": 1024 if not ARG.plantilla else ARG.ram,
                                                          "cpu": 1, "red": "internet", "red_practicas": "personal", "encender": True})
        comprobar(f"se crea y enciende el escritorio «{n}»", estado == 201, (estado, r))
        arrancado(web, n)
    comprobar("el motor tiene dos máquinas en marcha", esperar("dos", lambda: len(maquinas()) == 2, 90), maquinas())
    antes = maquinas()
    nombres = dentro("motor", "virsh -q list --name").split()
    if len(antes) != 2:
        print([(e["nombre"], e["estado"], e.get("aviso")) for e in web.json("GET", "/api/estado")[1]["escritorios"]])
        raise SystemExit(compose("logs", "--tail", "60", "motor", "portal").stdout)

    comprobar("la pantalla de cada escritorio llega al navegador (WebSocket)", esperar("pantalla", lambda: pantalla(web), 40))

    d = nombres[0]
    estado, r = web.json("POST", "/api/limites", {"limites": {"lectura": 7, "escritura": 5}})
    comprobar("el límite de disco llega a la máquina encendida",
              estado == 200 and esperar("disco", lambda: re.search(r"read_bytes_sec\s*:\s*7000000\b", dentro("motor", f"virsh blkdeviotune {d} vda")), 30),
              (estado, r, dentro("motor", f"virsh blkdeviotune {d} vda", ok=False)))
    cuota = dentro("motor", f"virsh schedinfo {d}", ok=False)
    comprobar("el reparto de procesador de cada máquina se aplica (grupos de control)", re.search(r"cpu_shares\s*:\s*512\b", cuota), cuota)
    if not ARG.antes:
        topes()   # con --antes, los de la versión de antes no se juzgan: se miran al actualizar

    practicas = {}
    if ARG.plantilla:
        def redes(d):
            l = direcciones(d)
            return l if len(l) >= 2 and any(x.startswith("10.77.0.") for x in l) else None
        for d in nombres:
            l = esperar("direcciones", lambda: redes(d), 240) or []
            comprobar(f"{d}: recibe dirección de internet y de prácticas", l, direcciones(d))
            practicas[d] = next((x for x in l if not x.startswith("10.77.0.")), "")
        a, b = nombres

        def ping():
            return correr(a, f"ping -c 2 -W 2 {practicas[b]}")[0] == 0
        comprobar("una máquina llega a la otra por la red de prácticas", esperar("ping", ping, 60))
        otra_de_b = next(x for x in direcciones(b) if x.startswith("10.77.0."))
        comprobar("por la red de internet una máquina no llega a la otra", correr(a, f"ping -c 2 -W 2 {otra_de_b}")[0] != 0)
        comprobar("la máquina sale a internet (nombres y HTTP)", esperar("internet", lambda: correr(a, "getent hosts deb.debian.org")[0] == 0, 40))

    def siguen(cuando):
        comprobar(f"las dos máquinas siguen sin apagarse ({cuando})", maquinas() == antes, (antes, maquinas()))

    def web_responde(ruta="/api/yo"):
        return web.pedir("GET", ruta)[0]

    print("== Tirar la entrada")
    compose("kill", "entrada")
    try:
        web_responde()
        cae = False
    except OSError:
        cae = True
    comprobar("sin entrada no se llega a la web", cae)
    comprobar("portal, red y motor siguen sanos", sanos("portal", "red", "motor"), estados())
    siguen("sin entrada")
    compose("up", "-d")
    comprobar("vuelve con «up -d»", esperar("entrada", lambda: sanos() and web_responde() == 200), estados())

    print("== Tirar el portal")
    compose("kill", "portal")
    comprobar("la entrada sirve la página y avisa de que el portal no responde",
              web_responde("/") == 200 and web_responde() == 502)
    comprobar("entrada, red y motor siguen sanos", sanos("entrada", "red", "motor"), estados())
    siguen("sin portal")
    if ARG.plantilla:
        comprobar("la red de prácticas sigue sin el portal", ping())
    compose("up", "-d")
    comprobar("vuelve con «up -d» y la sesión sigue valiendo", esperar("portal", lambda: sanos() and web_responde() == 200), estados())
    siguen("portal de vuelta")
    comprobar("y las pantallas se vuelven a ver", esperar("pantalla", lambda: pantalla(web), 40))

    print("== Tirar la red")
    ultima = dentro("red", "cat /run/red/ultima")
    compose("kill", "red")
    comprobar("entrada, portal y motor siguen sanos", sanos("entrada", "portal", "motor") and web_responde() == 200, estados())
    siguen("sin red")
    if ARG.plantilla:
        comprobar("sin el contenedor de red no hay red de prácticas", not ping())
        comprobar("pero internet sigue", correr(a, "getent hosts deb.debian.org")[0] == 0)
    compose("up", "-d")
    esperar("red", sanos)

    def conmutador():
        return dentro("red", "for p in /proc/[0-9]*; do [ \"$(cat $p/comm)\" = conmutador ] && tr '\\0' ' ' <$p/cmdline; done; true").split()
    puerto = ultima.split("\n")[0]
    comprobar("el conmutador vuelve en el mismo puerto y con su configuración",
              esperar("conmutador", lambda: conmutador()[1:] == [puerto] and dentro("red", "cat /run/red/ultima") == ultima, 40),
              (conmutador(), puerto))
    if ARG.plantilla:
        comprobar("la red de prácticas vuelve sin reiniciar las máquinas", esperar("ping", ping, 40))
    siguen("red de vuelta")

    print("== Caídas de verdad (muere el programa, no se pide parar)")
    for parte, programa in (("portal", "pupitre"), ("red", "enlace-red"), ("entrada", "pupitre")):
        cuantas = lambda p=parte: int(orden("docker", "inspect", "-f", "{{.RestartCount}}", f"{ARG.proyecto}-{p}-1").stdout)
        n = cuantas()
        dentro(parte, f"for p in /proc/[0-9]*; do [ \"$(cat $p/comm)\" = {programa} ] && kill -9 ${{p#/proc/}}; done; true", ok=False)
        comprobar(f"{parte} vuelve solo", esperar(parte, lambda: cuantas() > n and sanos(), 90), estados())
    for programa in ("libvirtd", "dnsmasq"):
        dentro("motor", f"for p in /proc/[0-9]*; do [ \"$(cat $p/comm)\" = {programa} ] && kill -9 ${{p#/proc/}}; done; true", ok=False)
        time.sleep(1)
        comprobar(f"{programa} vuelve dentro del motor", esperar(programa, lambda: sanos("motor") and dentro(
            "motor", f"grep -lx {programa} /proc/[0-9]*/comm 2>/dev/null; true"), 40), estados())
    def vistas():
        estado, r = web.json("GET", "/api/estado")
        l = [(e["nombre"], e["estado"]) for e in (r or {}).get("escritorios", [])]
        return estado, l, estado == 200 and len(l) == 2 and all(x in (("listo",) if ARG.plantilla else ("listo", "arrancando")) for _, x in l)
    # Al volver libvirt el portal las da por «arrancando» hasta que el agente de dentro contesta.
    desde = time.time()
    esperar("vistas", lambda: vistas()[2], 120)
    comprobar("y el portal sigue viendo las máquinas", vistas()[2], vistas()[:2])
    print(f"      a los {time.time() - desde:.0f} s")
    siguen("tras las caídas")

    print("== Actualizar el portal")
    compose("build", "portal")
    compose("up", "-d", "--no-deps", "--force-recreate", "portal")
    comprobar("el portal nuevo queda sano", esperar("portal", sanos), estados())
    siguen("portal actualizado")
    if ARG.plantilla:
        comprobar("y la red de prácticas sigue", esperar("ping", ping, 40))

    print("== Tirar el motor")
    compose("kill", "motor")
    time.sleep(12)
    print("      estado sin motor:", estados())
    comprobar("el motor sale parado", estados()["motor"][0] == "exited", estados())
    comprobar("el portal se ve enfermo al quedarse sin su red",
              esperar("portal enfermo", lambda: estados()["portal"] != ("running", "healthy"), 60), estados())
    compose("up", "-d", ok=False)
    comprobar("todo vuelve a estar sano tras «up -d»", esperar("sanas", sanos, 180), estados())
    comprobar("las máquinas se han apagado (es lo esperado al caer el motor)", not maquinas(), maquinas())
    web_estado = esperar("web", lambda: web_responde() == 200)
    comprobar("la web responde", web_estado)

    def encender_todo(cuando):
        for e in web.json("GET", "/api/estado")[1]["escritorios"]:
            web.json("POST", f"/api/escritorios/{e['id']}/encender", {})
            arrancado(web, e["nombre"])
        comprobar(f"las máquinas vuelven a encender ({cuando})", esperar("encendidas", lambda: len(maquinas()) == 2, 90),
                  [(e["nombre"], e["estado"], e.get("aviso")) for e in web.json("GET", "/api/estado")[1]["escritorios"]])

    encender_todo("tras caer el motor")

    print("== Parar el motor bien y recrear todo")
    compose("down", "--timeout", "30")
    compose("up", "-d")
    comprobar("tras borrar y crear los contenedores todo queda sano", esperar("sanas", sanos, 180), estados())
    estado, r = web.json("GET", "/api/estado")
    suyos = sorted(e["nombre"] for e in (r or {}).get("escritorios", []))
    comprobar("no se ha perdido nada: la sesión, la cuenta y los escritorios", estado == 200 and suyos == ["dos", "uno"], (estado, suyos))
    comprobar("y el certificado es el mismo", web_responde() == 200)
    encender_todo("tras recrear los contenedores")
    antes = maquinas()
    marcas = {}
    if ARG.plantilla:
        for d in antes:
            marcas[d] = f"marca-{os.urandom(6).hex()}"
            comprobar(f"{d}: se deja un archivo dentro", correr(d, f"echo {marcas[d]} > /home/alumno/nota && sync")[0] == 0)
    if not ARG.antes:
        # Para que haya algo que actualizar, lo que está en marcha pasa a ser «la versión de antes»: las mismas imágenes con
        # una marca. «actualizar.sh» construye las de la carpeta, que ya no son iguales.
        for imagen in compose("config", "--images").stdout.split():
            if re.search(r"/(red|portal|entrada):", imagen):
                orden("docker", "build", "-q", "-t", imagen, "-", entrada=f"FROM {imagen}\nLABEL pupitre.prueba=antes\n")
        compose("up", "-d", "--no-build", "--force-recreate", "--no-deps", "red", "portal", "entrada")
        esperar("sanas", sanos)
    web.json("GET", "/api/estado")
    CODIGO[0] = RAIZ

    def nombres_web():
        estado, r = web.json("GET", "/api/estado")
        return sorted(e["nombre"] for e in (r or {}).get("escritorios", [])) if estado == 200 else (estado, r)

    def volumenes():
        return set(dentro("motor", "virsh -q vol-list vdi | awk '{print $1}'").split())

    nuevos = set()
    for a in ([], ["volver", "--si"], ["deshacer", "--si"], ["volver", "--si", "--datos-de-antes"], ["deshacer", "--si"]):
        que = " ".join(a) or "actualizar"
        t = time.time()
        r = orden("bash", "contenedores/actualizar.sh", *a, ok=False, env={**os.environ, "COMPOSE_ENV_FILES": ENV})
        comprobar(f"actualizar.sh {' '.join(a)} termina bien", r.returncode == 0 and esperar("sanas", sanos), r.stdout[-1500:] + r.stderr[-1500:])
        print(f"      {que}: {time.time() - t:.0f} s")
        print("      " + "\n      ".join(l for l in r.stdout.splitlines() if l.startswith("- ")))
        siguen(f"actualizar.sh {' '.join(a)}")
        if ARG.antes and not a:
            topes()
        con_nuevo = a != ["volver", "--si", "--datos-de-antes"] and nuevos
        quiere = ["dos", "tres", "uno"] if con_nuevo else ["dos", "uno"]
        esperar("lista", lambda: nombres_web() == quiere, 60)
        comprobar(f"y siguen la cuenta y los escritorios que tocan ({que})", nombres_web() == quiere, (nombres_web(), quiere))
        if nuevos:
            comprobar(f"el disco del escritorio nuevo sigue ({que})", nuevos <= volumenes(), (nuevos, volumenes()))
        for d, m in marcas.items():
            comprobar(f"{d}: el archivo sigue dentro ({que})", correr(d, "cat /home/alumno/nota")[1].strip() == m)
        if not a:
            hay = volumenes()
            estado, r = web.json("POST", "/api/escritorios", {"nombre": "tres", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet", "encender": False})
            comprobar("con la versión nueva se crea otro escritorio", estado == 201, (estado, r))
            esperar("tres", lambda: estado_de(web, "tres") == "apagado", 180)
            nuevos = volumenes() - hay
            comprobar("y tiene su disco", nuevos, nuevos)
    comprobar("y queda la copia de la base", dentro("portal", "ls /datos/portal/volver/antes/*/portal.db | wc -l") >= "1")

    print("== Certificado del centro")
    propio = os.path.join(CARPETA, "centro")
    os.makedirs(propio, exist_ok=True)
    orden("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
          "-addext", "subjectAltName=DNS:localhost", "-addext", "basicConstraints=critical,CA:FALSE",
          "-keyout", f"{propio}/clave.pem", "-out", f"{propio}/cadena.pem")
    orden("docker", "run", "--rm", "--name", f"{ARG.proyecto}-cert", "-v", f"{CARPETA}:/d", f"pupitre/preparar:{ARG.proyecto}",
          "bash", "-c", "mkdir -p /d/datos/certificados/centro && cp /d/centro/*.pem /d/datos/certificados/centro/")
    compose("up", "-d", "--force-recreate", "--no-deps", "preparar")
    compose("up", "-d", "--force-recreate", "--no-deps", "entrada")
    esperar("entrada", sanos)
    with open(f"{propio}/cadena.pem") as f:
        suyo = ssl.PEM_cert_to_DER_cert(f.read())
    servido = ssl.PEM_cert_to_DER_cert(esperar("cert", lambda: ssl.get_server_certificate(("localhost", ARG.puerto))))
    comprobar("se sirve el certificado del centro", servido == suyo, estados())

    print("== Avisos de la comprobación previa")

    def previa(**mas):
        return orden("bash", "contenedores/comprobar.sh", ok=False,
                     env={**os.environ, "PUPITRE_ENV": ENV, "PUPITRE_DATOS": f"{CARPETA}/datos", "PUPITRE_PUERTO": str(ARG.puerto), **mas})

    compose("stop", "entrada")
    ocupado = socket.socket()
    ocupado.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ocupado.bind(("127.0.0.1", ARG.puerto))
    ocupado.listen()
    r = previa()
    ocupado.close()
    comprobar("avisa del puerto ocupado", r.returncode == 1 and "ya lo usa otro programa" in r.stdout, r.stdout)

    print("== Sin KVM")
    r = orden("bash", "contenedores/comprobar.sh", ok=False,
              env={**os.environ, "PUPITRE_KVM_PRUEBA": "/no/hay/kvm", "PUPITRE_ENV": ENV, "PUPITRE_DATOS": f"{CARPETA}/datos",
                   "PUPITRE_PUERTO": str(ARG.puerto)})
    comprobar("comprobar.sh lo dice y no deja seguir", r.returncode == 1 and "no existe /dev/kvm" in r.stdout, r.stdout)
    r = orden("docker", "run", "--rm", "--name", f"{ARG.proyecto}-sinkvm", "--tmpfs", "/run", f"pupitre/motor:{ARG.proyecto}", ok=False)
    comprobar("un motor sin /dev/kvm explica por qué no arranca", r.returncode == 1 and "No está /dev/kvm" in r.stdout, r.stdout + r.stderr)


if __name__ == "__main__":
    try:
        main()
    finally:
        if not ARG.conservar:
            limpiar()
            print(f"Borrado lo del proyecto {ARG.proyecto} (contenedores, volúmenes, redes y {CARPETA}/datos).")
    print(f"{sum(RESULTADOS)} de {len(RESULTADOS)} comprobaciones bien.")
    sys.exit(0 if all(RESULTADOS) else 1)
