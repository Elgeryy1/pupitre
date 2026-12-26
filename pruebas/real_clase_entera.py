#!/usr/bin/env python3
"""Una clase entera de escritorios reales a la vez, por niveles (5, 10, 15, 20, 25 y 30): cuántos llegan, en cuánto,
cuántos fallan y por qué, y lo que le cuesta al servidor, en reposo y con el navegador abierto en todos. Primero los
inicia quien da la clase y después cada alumno. Antes, un nivel con el tope de memoria que pone la instalación.

    python3 pruebas/real_clase_entera.py CARPETA --plantilla disco.qcow2 --programas DIR --version ETIQUETA
    python3 pruebas/real_clase_entera.py CARPETA --desmontar

Monta Pupitre con Docker Compose (proyecto «pupcarga»): su propio libvirt, sus redes y sus discos dentro de CARPETA.
No habla con el libvirt del servidor, así que no puede tocar sus máquinas ni sus discos. Usa imágenes ya construidas
(--version) y, encima, los programas de DIR («pupitre», «conmutador» y «enlace-red», compilados con --release).
No descarga ni construye nada. CARPETA queda fuera del repositorio: los datos en bruto se guardan en
CARPETA/resultados y lo demás se borra al acabar, también si se corta.

El motor lleva un tope de memoria e intercambio que deja --para-el-equipo MiB libres, y sus máquinas son las primeras
que el núcleo mata si falta memoria: quien paga es la prueba, no los demás servicios.

Se para sola, apagando en orden, si quedan menos de --minimo MiB disponibles o si hay intercambio entrando y saliendo
de forma sostenida (las dos cosas a la vez: que solo salga, con memoria de sobra, no para nada), y dice en qué nivel.
Si la guardia salta en un nivel, ese modo no sube más y se pasa al siguiente.

Para ensayar la guardia sin quitar memoria a nadie: un número escrito en CARPETA/minimo manda, mientras exista, sobre
--minimo. Más de lo disponible apaga en orden; más del doble, a la fuerza."""
import argparse, base64, csv, datetime, http.client, ipaddress, json, math, os, secrets, signal, socket, ssl, struct, subprocess
import sys, threading, time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROYECTO = "pupcarga"
PLANTILLA = "debian13xfce"
X = "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority HOME=/home/alumno "
# Lo que el portal contesta cuando no inicia algo porque no cabe (memoria, cuota o disco), no porque haya fallado.
NEGADO = ("justo de memoria", "No queda memoria", "El máximo para", "No queda sitio", "reserva")

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("carpeta")
ap.add_argument("--plantilla", help="disco qcow2 de la Debian de clase, con agente")
ap.add_argument("--programas", help="carpeta con pupitre, conmutador y enlace-red compilados")
ap.add_argument("--version", help="etiqueta de las imágenes pupitre/* que ya hay")
ap.add_argument("--niveles", default="5,10,15,20,25,30")
ap.add_argument("--modos", default="docente,alumnado")
ap.add_argument("--ram", type=int, default=1024, help="MiB de cada escritorio")
ap.add_argument("--cpu", type=int, default=2)
ap.add_argument("--ram-max", type=int, default=0, help="VDI_RAM_MAX de los niveles; 0: toda la memoria, y que frene la que queda libre")
ap.add_argument("--fabrica", type=int, default=16, help="nivel que se mide antes con el VDI_RAM_MAX de la instalación; 0: ninguno")
ap.add_argument("--tope-de-fabrica", type=int, default=0, help="VDI_RAM_MAX de ese nivel; 0: el de la instalación (para ensayar en pequeño)")
ap.add_argument("--ventana", type=float, default=60, help="segundos en los que el alumnado pulsa «Iniciar»")
ap.add_argument("--plazo", type=float, default=600, help="segundos como mucho para que un nivel esté listo")
ap.add_argument("--reposo", type=float, default=60, help="segundos que se mide en reposo y otros tantos con el navegador")
ap.add_argument("--minimo", type=int, default=2048, help="MiB disponibles por debajo de los cuales se para")
ap.add_argument("--margen", type=int, default=2048, help="no empieza un nivel si, al estimarlo, quedarían menos MiB")
ap.add_argument("--esperar", type=float, default=900, help="segundos como mucho esperando, antes de cada nivel, a que no haya intercambio")
ap.add_argument("--arranques", type=int, help="VDI_ARRANQUES, para probar otros valores")
ap.add_argument("--para-el-equipo", type=int, default=3072, help="MiB que el tope del motor deja libres al equipo")
ap.add_argument("--swap-motor", type=int, default=2048, help="MiB de intercambio que puede usar el motor")
ap.add_argument("--subredes", default="10.213.90.0/24,10.213.91.0/24", help="las dos redes de Docker de la prueba")
ap.add_argument("--puerto", type=int, default=18471)
ap.add_argument("--conservar", action="store_true", help="no desmonta al acabar")
ap.add_argument("--desmontar", action="store_true")
ARG = ap.parse_args()
CARPETA = os.path.abspath(ARG.carpeta)
ENV, ENCIMA = os.path.join(CARPETA, "env"), os.path.join(CARPETA, "encima.yaml")
CORTAR = threading.Event()  # la guardia ha visto que el servidor no aguanta
MOTIVO = []


class Corte(Exception):
    pass


def ahora():
    return datetime.datetime.now().strftime("%H:%M:%S")


def di(*x):
    print(ahora(), *x, flush=True)


def orden(*a, ok=True, plazo=600):
    r = subprocess.run(a, cwd=RAIZ, text=True, capture_output=True, timeout=plazo)
    if ok and r.returncode:
        raise SystemExit(f"Ha fallado {' '.join(a)}:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
    return r


def compose(*a, **mas):
    return orden("docker", "compose", "-p", PROYECTO, "--env-file", ENV, "-f", os.path.join(RAIZ, "compose.yaml"), "-f", ENCIMA,
                 "--project-directory", RAIZ, *a, **mas)


def en(parte, *a, ok=True, plazo=60):
    return orden("docker", "exec", f"{PROYECTO}-{parte}-1", *a, ok=ok, plazo=plazo).stdout


def virsh(*a, ok=False, plazo=60):
    return en("motor", "virsh", "-c", "qemu:///system", *a, ok=ok, plazo=plazo)


def memoria():
    with open("/proc/meminfo") as f:
        return {l.split(":")[0]: int(l.split()[1]) // 1024 for l in f}


# ---------------------------------------------------------------- montar y desmontar

def fabrica():
    """El VDI_RAM_MAX que pone la instalación: el 55 % de la memoria, en gigas enteros."""
    return ARG.tope_de_fabrica or memoria()["MemTotal"] * 55 // 100 // 1024 * 1024


def comprobar_redes():
    """Ni las redes de Docker ni las rutas del equipo pueden solaparse con las de la prueba."""
    mias = [ipaddress.ip_network(x) for x in ARG.subredes.split(",")]
    otras = [l.split()[0] for l in orden("ip", "-4", "route").stdout.splitlines() if "/" in l.split()[0]]
    for r in orden("docker", "network", "ls", "-q").stdout.split():
        d = json.loads(orden("docker", "network", "inspect", r).stdout)[0]
        otras += [c["Subnet"] for c in (d["IPAM"].get("Config") or []) if "Subnet" in c]
    for o in otras:
        for m in mias:
            if ipaddress.ip_network(o, strict=False).overlaps(m):
                raise SystemExit(f"La red {m} pisa {o}, que ya está en el equipo. Elige otras con --subredes.")
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", ARG.puerto))
        except OSError:
            raise SystemExit(f"El puerto {ARG.puerto} está ocupado.")


def escribir_entorno(ram_max):
    with open(ENV, "w") as f:
        fuera, maquinas = ARG.subredes.split(",")
        f.write(f"COMPOSE_PROJECT_NAME={PROYECTO}\nPUPITRE_VERSION={ARG.version}\nPUPITRE_PUERTO={ARG.puerto}\n"
                f"PUPITRE_IP=127.0.0.1\nPUPITRE_DATOS={CARPETA}/datos\nPUPITRE_ESPERA_APAGADO=20\nPUPITRE_RAM_MAX={ram_max}\n"
                f"PUPITRE_SUBRED_FUERA={fuera}\nPUPITRE_SUBRED_MAQUINAS={maquinas}\n")


def escribir_encima(tope):
    p = os.path.abspath(ARG.programas)

    def monta(*pares):
        return "".join(f"      - {json.dumps(f'{a}:{b}:ro')}\n" for a, b in pares)

    pupitre = (f"{p}/pupitre", "/usr/local/lib/pupitre/pupitre")
    encima = ("services:\n"
              # Si falta memoria, el núcleo mata antes estas máquinas que cualquier otra cosa, y el motor no pasa de su tope.
              f"  motor:\n    oom_score_adj: 900\n    mem_limit: {tope}m\n    memswap_limit: {tope + ARG.swap_motor}m\n"
              f"    volumes:\n{monta((os.path.join(RAIZ, 'contenedores/motor.sh'), '/usr/local/bin/motor.sh'))}"
              f"  portal:\n    volumes:\n{monta(pupitre, (f'{p}/enlace-red', '/usr/local/lib/pupitre/conmutador'))}")
    if ARG.arranques:
        encima += f"    environment:\n      VDI_ARRANQUES: \"{ARG.arranques}\"\n"
    encima += (f"  entrada:\n    volumes:\n{monta(pupitre)}"
               f"  red:\n    volumes:\n{monta(*((f'{p}/{n}', f'/usr/local/lib/pupitre/{n}') for n in ('conmutador', 'enlace-red')))}")
    with open(ENCIMA, "w") as f:
        f.write(encima)


def lo_mio():
    """Contenedores, volúmenes y redes con la etiqueta del proyecto."""
    r = {}
    for que, mandato, campo in (("contenedores", ["ps", "-a"], "{{.Names}}"), ("volúmenes", ["volume", "ls"], "{{.Name}}"),
                                ("redes", ["network", "ls"], "{{.Name}}")):
        r[que] = orden("docker", *mandato, "--filter", f"label=com.docker.compose.project={PROYECTO}",
                       "--format", campo).stdout.split()
    return r


def desmontar():
    mio, datos = lo_mio(), os.path.join(CARPETA, "datos")
    if not os.path.exists(ENV):
        if any(mio.values()):
            raise SystemExit(f"Hay cosas del proyecto {PROYECTO} y no está {ENV}: no se toca nada. {mio}")
        return
    di("se va a borrar:", mio, "y la carpeta", datos)
    if any(not x.startswith(PROYECTO) for l in mio.values() for x in l):
        raise SystemExit("Hay algo que no lleva el nombre del proyecto: no se toca nada.")
    compose("down", "-v", "--remove-orphans", "--timeout", "30", ok=False, plazo=300)
    if os.path.isdir(datos):  # lo de dentro es de otras cuentas: se borra desde un contenedor
        with open(ENV) as f:
            imagen = next(l.split("=", 1)[1].strip() for l in f if l.startswith("PUPITRE_VERSION="))
        orden("docker", "run", "--rm", "--name", f"{PROYECTO}-limpiar", "--pull", "never", "--network", "none",
              "-v", f"{CARPETA}:/d", f"pupitre/preparar:{imagen}", "rm", "-rf", "/d/datos", ok=False)
    quedan = lo_mio()
    di("desmontado, sin restos" if not any(quedan.values()) and not os.path.isdir(datos) else f"QUEDAN RESTOS: {quedan} {datos}")


# ---------------------------------------------------------------- el portal

class Web:
    """Una persona con su sesión, por HTTPS como el navegador."""
    contexto = None

    def __init__(self):
        self.base, self.galleta = f"https://localhost:{ARG.puerto}", ""
        if Web.contexto is None:
            sin = ssl._create_unverified_context()
            der = self.pedir("GET", "/raiz.crt", contexto=sin)[2]
            Web.contexto = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(der))

    def pedir(self, metodo, ruta, datos=None, contexto=None):
        c = http.client.HTTPSConnection("localhost", ARG.puerto, context=contexto or Web.contexto, timeout=120)
        h = {"Origin": self.base, "Content-Type": "application/json", "Cookie": self.galleta}
        try:
            c.request(metodo, ruta, None if datos is None else json.dumps(datos), h)
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    def json(self, metodo, ruta, datos=None, bien=None):
        estado, h, cuerpo = self.pedir(metodo, ruta, datos)
        if h.get("set-cookie", "").startswith("vdi_sesion="):
            self.galleta = h["set-cookie"].split(";")[0]
        try:
            r = json.loads(cuerpo or b"null")
        except ValueError:
            r = {"error": cuerpo[:200].decode(errors="replace")}
        if bien and estado not in bien:
            raise SystemExit(f"{metodo} {ruta} ha contestado {estado}: {r}")
        return estado, r


class Visor:
    """Lo justo del protocolo del visor, sobre el WebSocket del portal: primer fotograma y teclas."""

    def __init__(self, web, escritorio):
        s = socket.create_connection(("localhost", ARG.puerto), timeout=20)
        self.s, self.buf, self.ws = Web.contexto.wrap_socket(s, server_hostname="localhost"), b"", b""
        self.s.sendall((f"GET /api/escritorios/{escritorio}/pantalla HTTP/1.1\r\nHost: localhost:{ARG.puerto}\r\n"
                        f"Origin: {web.base}\r\nCookie: {web.galleta}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                        "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n"
                        f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.ws:
            self.ws += self._recibe()
        cabecera, self.ws = self.ws.split(b"\r\n\r\n", 1)
        if b" 101 " not in cabecera.split(b"\r\n")[0]:
            raise OSError(cabecera.split(b"\r\n")[0].decode(errors="replace"))
        self.lee(12)
        self.envia(b"RFB 003.008\n")
        n = self.lee(1)[0]
        if 1 not in self.lee(n):
            raise OSError("el visor no ofrece entrar sin contraseña")
        self.envia(b"\x01")
        if self.lee(4) != b"\0\0\0\0":
            raise OSError("el visor no deja entrar")
        self.envia(b"\x01")  # compartida
        self.ancho, self.alto = struct.unpack(">HH", self.lee(4))
        self.lee(16)
        self.lee(struct.unpack(">I", self.lee(4))[0])

    def _recibe(self):
        t = self.s.recv(65536)
        if not t:
            raise OSError("el visor se ha cerrado")
        return t

    def _trama(self):
        while True:
            if len(self.ws) >= 2:
                codigo, n, desde = self.ws[0] & 15, self.ws[1] & 127, 2
                if n in (126, 127):
                    largo = 2 if n == 126 else 8
                    desde = 2 + largo
                    n = int.from_bytes(self.ws[2:desde], "big") if len(self.ws) >= desde else math.inf
                if len(self.ws) >= desde + n:
                    dato, self.ws = self.ws[desde:desde + n], self.ws[desde + n:]
                    if codigo == 8:
                        raise OSError("el portal ha cerrado el visor")
                    if codigo in (0, 1, 2):
                        return dato
                    continue
            self.ws += self._recibe()

    def lee(self, n):
        while len(self.buf) < n:
            self.buf += self._trama()
        r, self.buf = self.buf[:n], self.buf[n:]
        return r

    def envia(self, dato):
        mascara, n = os.urandom(4), len(dato)
        largo = bytes([0x80 | n]) if n < 126 else b"\xfe" + n.to_bytes(2, "big")
        self.s.sendall(b"\x82" + largo + mascara + bytes(b ^ mascara[i % 4] for i, b in enumerate(dato)))

    def fotograma(self):
        self.envia(struct.pack(">BBHHHH", 3, 0, 0, 0, min(64, self.ancho), min(64, self.alto)))
        while self.lee(1) != b"\0":  # 0: actualización de la pantalla
            pass

    def teclea(self, texto):
        for c in texto:
            k = 0xFF0D if c == "\n" else ord(c)
            for abajo in (1, 0):
                self.envia(struct.pack(">BBHI", 4, abajo, 0, k))
                time.sleep(.02)

    def cierra(self):
        self.s.close()


def agente(dominio, mandato, argumentos=None):
    pide = json.dumps({"execute": mandato, **({"arguments": argumentos} if argumentos else {})})
    r = virsh("qemu-agent-command", dominio, pide)
    return json.loads(r)["return"] if r.strip() else None


def dentro(dominio, guion, plazo=30):
    """Una orden dentro del escritorio. None: no ha contestado."""
    r = agente(dominio, "guest-exec", {"path": "/bin/bash", "arg": ["-c", guion], "capture-output": True})
    if not r:
        return None
    fin = time.time() + plazo
    while time.time() < fin:
        e = agente(dominio, "guest-exec-status", {"pid": r["pid"]})
        if e and e["exited"]:
            return base64.b64decode(e.get("out-data", "")).decode(errors="replace").strip()
        time.sleep(.3)
    return None


def dominios():
    l = virsh("list", "--all", "--name").split()
    return {n.rsplit("-g", 1)[0]: n for n in l}


# ---------------------------------------------------------------- medir el servidor

def ksm():
    """Si el núcleo comparte páginas iguales y cuántos MiB ahorra ahora. Solo se lee."""
    def lee(n):
        try:
            with open(f"/sys/kernel/mm/ksm/{n}") as f:
                return int(f.read())
        except OSError:
            return 0

    return {"activo": lee("run") == 1, "ahorra_mib": lee("pages_sharing") * os.sysconf("SC_PAGE_SIZE") // 2 ** 20}


def presion_io():
    try:
        with open("/proc/pressure/io") as f:
            valores = {l.split()[0]: int(l.rsplit("=", 1)[1]) for l in f}
        return valores.get("some"), valores.get("full")
    except (OSError, ValueError, IndexError):
        return None, None


def porcentaje_presion(antes, despues, segundos):
    return tuple(round(min(100, max(0, (b - a) / 1e4 / segundos))) if a is not None and b is not None else None
                 for a, b in zip(antes, despues))


def disco_libre():
    try:
        v = os.statvfs(CARPETA)
        return v.f_bavail * v.f_frsize
    except OSError:
        return None


def motivo_guardia(disponible, minimo, ventana, fase, disco=None):
    if disponible < minimo:
        return f"poca memoria: quedan {disponible} MiB disponibles"
    if disco is not None and disco < 20 * 2 ** 30:
        return "queda poco espacio en disco"
    if fase not in ("montaje", "esperando") and sum(e > 1024 for e, _ in ventana) >= 8 and sum(s > 1024 for _, s in ventana) >= 8:
        return "intercambio entrando y saliendo de forma sostenida"
    return None


class Muestreo(threading.Thread):
    """Cada segundo: procesador, carga, memoria, intercambio y disco del servidor, y la presión que mide el núcleo."""
    CAMPOS = ("hora", "fase", "cpu", "iowait", "carga", "disponible", "swap", "swap_entra_kib", "swap_sale_kib",
              "lee_mib", "escribe_mib", "presion_cpu", "presion_memoria", "presion_disco", "ksm_ahorra", "motor_mib",
              "motor_swap_mib", "disco_parado_algo", "disco_parado_todo", "disco_libre_bytes")

    def __init__(self, ruta):
        super().__init__(daemon=True)
        self.fase, self.filas, self.fin, self.grupo = "montaje", [], threading.Event(), ""
        self.f = open(ruta, "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(self.CAMPOS)
        d = os.stat(CARPETA).st_dev
        self.disco = (str(os.major(d)), str(os.minor(d)))

    def lectura(self):
        with open("/proc/stat") as f:
            c = list(map(int, f.readline().split()[1:9]))
        with open("/proc/vmstat") as f:
            v = dict(l.split() for l in f)
        sectores = (0, 0)
        with open("/proc/diskstats") as f:
            for l in f:
                x = l.split()
                if (x[0], x[1]) == self.disco:
                    sectores = (int(x[5]), int(x[9]))
        return time.monotonic(), sum(c), c[3] + c[4], c[4], int(v["pswpin"]), int(v["pswpout"]), sectores, presion_io()

    def run(self):
        def presion(que):
            try:
                with open(f"/proc/pressure/{que}") as f:
                    return float(f.readline().split()[1].split("=")[1])
            except OSError:
                return -1

        def motor(que):
            if not self.grupo:
                r = orden("docker", "inspect", "-f", "{{.Id}}", f"{PROYECTO}-motor-1", ok=False).stdout.strip()
                self.grupo = f"/sys/fs/cgroup/system.slice/docker-{r}.scope" if r else ""
            try:
                with open(f"{self.grupo}/memory.{que}") as f:
                    return int(f.read()) // 2 ** 20
            except OSError:
                return 0

        def umbral():
            try:
                with open(os.path.join(CARPETA, "minimo")) as f:
                    return int(f.read())
            except (OSError, ValueError):
                return ARG.minimo

        antes, ventana, a_la_fuerza = self.lectura(), [], False
        while not self.fin.wait(1):
            d = self.lectura()
            t, m = max(d[0] - antes[0], .001), memoria()
            total = max(d[1] - antes[1], 1)
            entra, sale = (d[4] - antes[4]) * 4 / t, (d[5] - antes[5]) * 4 / t
            fila = (ahora(), self.fase, round(100 * (1 - (d[2] - antes[2]) / total)), round(100 * (d[3] - antes[3]) / total),
                    os.getloadavg()[0], m["MemAvailable"], m["SwapTotal"] - m["SwapFree"], round(entra), round(sale),
                    round((d[6][0] - antes[6][0]) / 2048 / t, 1), round((d[6][1] - antes[6][1]) / 2048 / t, 1),
                    presion("cpu"), presion("memory"), presion("io"), ksm()["ahorra_mib"],
                    motor("current"), motor("swap.current"),
                    *porcentaje_presion(antes[7], d[7], t), disco_libre())
            antes = d
            self.filas.append(dict(zip(self.CAMPOS, fila)))
            self.w.writerow(fila)
            self.f.flush()
            # La guardia: poca memoria, o intercambio de ida y vuelta: más de 1 MiB/s entrando en 8 de los últimos 20
            # segundos y saliendo en otros 8.
            ventana = (ventana + [(entra, sale)])[-20:]
            minimo = umbral()
            motivo = motivo_guardia(m["MemAvailable"], minimo, ventana, self.fase, fila[-1])
            if motivo and not CORTAR.is_set():
                MOTIVO.append(f"{motivo} en «{self.fase}» (en intercambio, del motor: {self.filas[-1]['motor_swap_mib']} MiB)")
                CORTAR.set()
                di("LA GUARDIA PARA LA PRUEBA:", MOTIVO[-1])
            if m["MemAvailable"] < minimo // 2:  # sin esperar a apagar en orden
                vivas = virsh("list", "--name").split()
                if vivas and not a_la_fuerza:
                    di(f"quedan {m['MemAvailable']} MiB: se apagan a la fuerza {len(vivas)} escritorios de la prueba")
                a_la_fuerza = bool(vivas)
                for n in vivas:
                    virsh("destroy", n)

    def cerrar(self):
        self.fin.set()
        self.join(5)
        self.f.close()


def calma(muestreo):
    """Antes de cada nivel: 30 segundos sin que nada salga al intercambio. Si no, lo que se mida no es de la clase."""
    muestreo.fase = "esperando"
    fin, desde = time.monotonic() + ARG.esperar, len(muestreo.filas)
    while time.monotonic() < fin:
        vigila()
        ultimas = muestreo.filas[desde:][-30:]
        if len(ultimas) == 30 and all(f["swap_sale_kib"] <= 1024 for f in ultimas):
            return True
        time.sleep(1)
    return False


def vigila():
    if CORTAR.is_set():
        raise Corte(MOTIVO[-1])


def qemus():
    """Memoria real (RSS) y en intercambio de cada QEMU, en MiB."""
    r = en("motor", "bash", "-c", "for p in /proc/[0-9]*; do case $(cat $p/comm 2>/dev/null) in qemu-system*) "
           "awk '/^VmRSS|^VmSwap/{printf \"%s \", $2} END{print \"\"}' $p/status;; esac; done; true", ok=False)
    return [[int(x) // 1024 for x in l.split()] for l in r.splitlines() if l.split()]


class Sucesos:
    """Cuándo define, inicia y para libvirt cada máquina: separa lo que se espera en la cola de lo que tarda el sistema."""

    def __init__(self):
        self.lineas = []
        self.p = subprocess.Popen(["docker", "exec", f"{PROYECTO}-motor-1", "stdbuf", "-oL", "virsh", "-c", "qemu:///system",
                                   "event", "--all", "--loop"], stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._lee, daemon=True).start()

    def _lee(self):
        for l in self.p.stdout:
            self.lineas.append((time.monotonic(), l.strip()))

    def primero(self, dominio, que, desde):
        return next((round(t - desde, 1) for t, l in self.lineas if t >= desde and dominio in l and que in l), None)

    def cerrar(self):
        self.p.terminate()
        # El «virsh» de dentro no se entera: se para el que ha arrancado esta prueba.
        en("motor", "bash", "-c", "for p in /proc/[0-9]*; do grep -qa 'event.--all' $p/cmdline 2>/dev/null && "
           "[ $(cat $p/comm) = virsh ] && kill ${p#/proc/}; done; true", ok=False)


# ---------------------------------------------------------------- un nivel

def estado(web):
    return {e["id"]: e for e in web.json("GET", "/api/estado", bien=(200,))[1]["escritorios"]}


def esperar(web, que, f, plazo, cada=.5):
    fin = time.monotonic() + plazo
    while True:
        r = f(estado(web))
        if r or time.monotonic() > fin:
            return r
        vigila()
        time.sleep(cada)


def mirar_por_dentro(e, dominio, web, t0, r):
    """Con el escritorio listo: primer fotograma en el visor de su dueño y primera tecla que llega dentro."""
    try:
        v = Visor(web, e)
        v.fotograma()
        r["fotograma"] = round(time.monotonic() - t0, 1)
        dentro(dominio, f"rm -f /tmp/tecleado; {X}setsid xfce4-terminal --maximize -e "
                        "'bash -c \"stty -echo; exec tee /tmp/tecleado\"' >/dev/null 2>&1 &")
        fin = time.monotonic() + 60
        while time.monotonic() < fin and not CORTAR.is_set():
            time.sleep(1)
            v.teclea("a\n")
            if "a" in (dentro(dominio, "cat /tmp/tecleado 2>/dev/null", 10) or ""):
                r["teclado"] = round(time.monotonic() - t0, 1)
                break
        v.cierra()
        dentro(dominio, "pkill -x xfce4-terminal; true", 10)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as x:
        r["visor_fallo"] = str(x)[:200]


def navegador(dominio, r, salida):
    salida.wait()
    t = time.monotonic()
    dentro(dominio, "echo '<title>Prueba</title><h1>hola</h1>' >/tmp/prueba.html; chmod 644 /tmp/prueba.html; "
           + X + "setsid firefox-esr file:///tmp/prueba.html >/dev/null 2>&1 &")
    while time.monotonic() - t < 180 and not CORTAR.is_set():
        if "Prueba" in (dentro(dominio, X + "xdotool search --onlyvisible --class firefox getwindowname %@ 2>/dev/null", 10) or ""):
            r["navegador"] = round(time.monotonic() - t, 1)
            return
        time.sleep(1)


def apagar_todo(admin, despliegue, res):
    pedir_orden(res, admin, "apagar", "docente", f"/api/despliegues/{despliegue}/apagar")


def borrar_despliegue(admin, despliegue):
    admin.json("POST", f"/api/despliegues/{despliegue}/forzar", {})
    admin.json("DELETE", f"/api/despliegues/{despliegue}", {})
    fin = time.monotonic() + 300
    while time.monotonic() < fin:
        admin.json("POST", "/api/papelera/vaciar", {})
        if not estado(admin) and not virsh("list", "--all", "--name").split():
            return
        time.sleep(3)
    di("aviso: no se han borrado todos los escritorios del nivel")


def pedir_orden(res, web, que, quien, ruta):
    """Una orden al portal. Apunta a qué hora se pide y cuánto tarda en contestar."""
    hora, t = ahora(), time.monotonic()
    c, r = web.json("POST", ruta, {})
    res["ordenes"].append({"hora": hora, "orden": que, "quien": quien, "respuesta_s": round(time.monotonic() - t, 3), "codigo": c})
    return c, r


def nivel(modo, n, admin, clase, muestreo, sucesos, de_fabrica=False):
    nombre = f"{modo} {n}" + (" de fábrica" if de_fabrica else "")
    res = {"modo": modo, "pedidos": n, "de_fabrica": de_fabrica, "nombre": nombre, "escritorios": {}, "ordenes": []}
    muestreo.fase = f"{nombre} crear"
    antes = memoria()
    gente = clase[:n]
    t = time.monotonic()
    _, d = admin.json("POST", "/api/despliegues", {
        "nombre": f"Clase {nombre}", "para": [{"con": "persona", "valor": str(p["id"])} for p in gente], "encender": False,
        "piezas": [{"nombre": "Escritorio", "plantilla": PLANTILLA, "ram": ARG.ram, "cpu": ARG.cpu, "red": "internet"}]}, bien=(200, 201))
    despliegue = d["id"]
    res["sin_crear"] = d.get("fallos", [])
    try:
        esperar(admin, "crear", lambda e: len(e) == d["hechos"] and all(x["estado"] == "apagado" for x in e.values()), 600)
        res["crear_s"] = round(time.monotonic() - t, 1)
        e = estado(admin)
        por_dueno = {x["dueno"]: i for i, x in e.items()}
        mios = [(por_dueno[p["id"]], p) for p in gente if p["id"] in por_dueno]
        dom = dominios()  # antes de iniciar puede no estar definida ninguna: se vuelve a mirar
        time.sleep(10)
        muestreo.fase = f"{nombre} iniciar"
        t0, pulsado = time.monotonic(), {}
        datos = {i: {"persona": p["nombre"]} for i, p in mios}
        res["escritorios"] = datos
        if modo == "docente":
            _, r = pedir_orden(res, admin, "iniciar", "docente", f"/api/despliegues/{despliegue}/encender")
            res["ve_el_docente"] = r
            for f in (r or {}).get("fallos", []) if isinstance(r, dict) else []:
                quien, _, motivo = f.partition(": ")
                for i, p in mios:
                    if p["nombre"] == quien:
                        datos[i]["negado" if any(x in motivo for x in NEGADO) else "fallo"] = motivo
            for i, _ in mios:
                pulsado[i] = 0.0
        else:
            def pulsa(i, p, cuando):
                time.sleep(cuando)
                if CORTAR.is_set():
                    return
                pulsado[i] = round(time.monotonic() - t0, 1)
                c, r = pedir_orden(res, p["web"], "iniciar", p["nombre"], f"/api/escritorios/{i}/encender")
                if c >= 300:
                    motivo = str((r or {}).get("error", r))
                    datos[i]["negado" if any(x in motivo for x in NEGADO) else "fallo"] = motivo

            hilos = [threading.Thread(target=pulsa, args=(i, p, k * ARG.ventana / max(len(mios), 1))) for k, (i, p) in enumerate(mios)]
            for h in hilos:
                h.start()
        webs = {i: p["web"] for i, p in mios}
        miradas, fin = {}, t0 + ARG.plazo
        while time.monotonic() < fin:
            vigila()
            e = estado(admin)
            resueltos = 0
            for i, _ in mios:
                r, x = datos[i], e.get(i, {})
                if x.get("estado") == "listo" and "listo" not in r:
                    r["listo"] = round(time.monotonic() - t0, 1)
                    r["listo_desde_su_orden"] = round(r["listo"] - pulsado.get(i, 0), 1)
                    dom = dom if f"vdi-{i}" in dom else dominios()
                    miradas[i] = threading.Thread(target=mirar_por_dentro, args=(i, dom.get(f"vdi-{i}", ""), webs[i], t0, r), daemon=True)
                    miradas[i].start()
                elif x.get("estado") == "error":
                    r["fallo"] = x.get("aviso") or "en error sin aviso"
                if x.get("aviso"):
                    r["aviso"] = x["aviso"]
                resueltos += any(k in r for k in ("listo", "negado", "fallo"))
            if resueltos == len(mios):
                break
            time.sleep(.5)
        if modo != "docente":
            for h in hilos:
                h.join()
        for h in miradas.values():
            h.join(max(1, fin - time.monotonic()) + 90)
        dom = dominios()
        for i, _ in mios:
            r = datos[i]
            if not any(k in r for k in ("listo", "negado", "fallo")):
                r["fallo"] = f"no ha llegado a listo en {ARG.plazo:.0f} s; aviso: {r.get('aviso', 'ninguno')}"
            if f"vdi-{i}" in dom:
                r["iniciada_en_libvirt"] = sucesos.primero(dom[f"vdi-{i}"], "Started", t0)
        negados = [(i, p) for i, p in mios if "negado" in datos[i]]
        if negados:  # lo que tiene delante el primero que se queda fuera
            i, p = negados[0]
            x = estado(p["web"]).get(i, {})
            res["ve_el_alumno"] = {"persona": p["nombre"], "estado": x.get("estado"), "aviso": x.get("aviso"), "al_pulsar": None}
            c, r = p["web"].json("POST", f"/api/escritorios/{i}/encender", {})
            res["ve_el_alumno"]["al_pulsar"] = [c, (r or {}).get("error") if isinstance(r, dict) else r]

        def medir(fase):
            muestreo.fase = f"{nombre} {fase}"
            fin = time.monotonic() + ARG.reposo
            while time.monotonic() < fin:
                vigila()
                time.sleep(1)
            res[fase] = {"qemu_mib": qemus(), "disponible": memoria()["MemAvailable"], "ksm": ksm(),
                         "en_marcha": len(virsh("list", "--name").split())}

        res["disponible_antes"] = antes["MemAvailable"]
        medir("reposo")
        muestreo.fase = f"{nombre} abrir_navegador"
        salida = threading.Event()
        hilos = [threading.Thread(target=navegador, args=(dom[f"vdi-{i}"], datos[i], salida), daemon=True)
                 for i, _ in mios if "listo" in datos[i] and f"vdi-{i}" in dom]
        for h in hilos:
            h.start()
        salida.set()
        for h in hilos:
            h.join(240)
        vigila()
        medir("con_navegador")

        muestreo.fase = f"{nombre} apagar"
        vivos = [i for i, _ in mios if estado(admin).get(i, {}).get("estado") == "listo"]
        t1 = time.monotonic()
        apagar_todo(admin, despliegue, res)
        fin = t1 + 400
        while vivos and time.monotonic() < fin:
            e = estado(admin)
            for i in list(vivos):
                if e.get(i, {}).get("estado") in ("apagado", "error"):
                    datos[i]["apagado"] = round(time.monotonic() - t1, 1)
                    if f"vdi-{i}" in dom:
                        datos[i]["parada_en_libvirt"] = sucesos.primero(dom[f"vdi-{i}"], "Stopped", t1)
                    vivos.remove(i)
            vigila()
            time.sleep(.5)
        for i in vivos:
            datos[i]["sin_apagar"] = True
    except Corte as x:
        res["cortado"] = str(x)
        muestreo.fase = f"{nombre} apagado de emergencia"
        apagar_todo(admin, despliegue, res)
        fin = time.monotonic() + 60
        while virsh("list", "--name").split() and time.monotonic() < fin:
            time.sleep(2)
    finally:
        muestreo.fase = f"{nombre} borrar"
        res["registro"] = [l for l in compose("logs", "--no-color", "--since", f"{int(time.monotonic() - t) + 5}s", "portal", "motor",
                                              ok=False).stdout.splitlines() if "Guest agent is not" not in l  # el portal pregunta mientras arrancan
                           and any(p in l.lower() for p in ("no se ha", "error", "fall", "killed"))][-40:]
        borrar_despliegue(admin, despliegue)
    res["muestras"] = resumir_muestras(muestreo.filas, nombre)
    return res


# ---------------------------------------------------------------- resultados

def cuantil(l, q):
    l = sorted(l)
    return l[max(0, math.ceil(q * len(l)) - 1)] if l else None


def resumir_muestras(filas, nombre):
    l = [f for f in filas if f["fase"].rsplit(" ", 1)[0] == nombre]
    if not l:
        return {}
    r = {"disponible_min": min(f["disponible"] for f in l), "swap_max": max(f["swap"] for f in l), "ksm_max": max(f["ksm_ahorra"] for f in l),
         "motor_max": max(f["motor_mib"] for f in l), "motor_swap_max": max(f["motor_swap_mib"] for f in l),
         "swap_entra_mib": round(sum(f["swap_entra_kib"] for f in l) / 1024), "swap_sale_mib": round(sum(f["swap_sale_kib"] for f in l) / 1024)}
    for fase in ("iniciar", "reposo", "abrir_navegador", "con_navegador", "apagar"):
        x = [f for f in l if f["fase"] == f"{nombre} {fase}"]
        if x:
            r[fase] = {"cpu_media": round(sum(f["cpu"] for f in x) / len(x)), "cpu_max": max(f["cpu"] for f in x),
                       "disco_parado_media": round(sum(f["disco_parado_todo"] for f in x if f["disco_parado_todo"] is not None) / sum(f["disco_parado_todo"] is not None for f in x)) if any(f["disco_parado_todo"] is not None for f in x) else "-",
                       **{k: max(f[k] for f in x) for k in ("iowait", "carga", "lee_mib", "escribe_mib", "presion_cpu", "presion_memoria",
                                                            "presion_disco")},
                       **{k: max((f[k] for f in x if f[k] is not None), default="-") for k in ("disco_parado_algo", "disco_parado_todo")}}
    return r


def valores(res, campo):
    return [x[campo] for x in res["escritorios"].values() if x.get(campo) is not None]


def tres(res, campo):
    l = valores(res, campo)
    return f"{cuantil(l, .5)}/{cuantil(l, .9)}/{max(l)} ({len(l)})" if l else "-"


def respuestas(res, que):
    l = [o["respuesta_s"] for o in res["ordenes"] if o["orden"] == que]
    return f"{cuantil(l, .5)}/{cuantil(l, .9)}/{max(l)} ({len(l)})" if l else "-"


def por_qemu(res, fase):
    l = [q[0] for q in res.get(fase, {}).get("qemu_mib", []) if q]
    return round(sum(l) / len(l)) if l else None


def mal(res):
    """Lo que no cumple de la referencia: listo en 2 min de mediana, navegador en 30 s, 10 % de fallos y sin intercambio continuo."""
    n, m = res["pedidos"], res.get("muestras", {})
    listo, nav = valores(res, "listo"), valores(res, "navegador")
    r = []
    if "cortado" in res:
        r.append("cortado")
    if n - len(listo) > n * .1:
        r.append("fallan o no caben más del 10 %")
    if not listo or cuantil(listo, .5) > 120:
        r.append("listo tarda")
    if len(nav) < len(listo) * .9 or not nav or cuantil(nav, .9) > 30:
        r.append("navegador tarda")
    if m.get("swap_entra_mib", 0) > 100 and m.get("swap_sale_mib", 0) > 100:
        r.append("intercambio")
    return r


CABECERA = ["nivel", "VDI_RAM_MAX", "listos", "negados", "fallos", "listo s (med/p90/peor)", "fotograma s", "teclado s", "navegador s",
            "apagado s", "respuesta a iniciar s", "respuesta a apagar s",
            "disco parado % iniciar/apagar (media)", "QEMU MiB reposo/nav", "disp. MiB reposo/nav/mín", "swap ent/sal MiB", "motor MiB/swap", "KSM MiB", "CPU % iniciar med/máx",
            "carga", "disco MiB/s lee/escr", "cumple"]


def fila(res):
    e = res["escritorios"].values()
    m = res.get("muestras", {})
    ini = m.get("iniciar", {})
    disp = [res.get(f, {}).get("disponible", "-") for f in ("reposo", "con_navegador")]
    return [res["nombre"], res.get("ram_max"), sum("listo" in x for x in e), sum("negado" in x for x in e) + len(res["sin_crear"]),
            sum("fallo" in x for x in e), tres(res, "listo"), tres(res, "fotograma"), tres(res, "teclado"), tres(res, "navegador"),
            tres(res, "apagado"), respuestas(res, "iniciar"), respuestas(res, "apagar"),
            f"{ini.get('disco_parado_media', '-')}/{m.get('apagar', {}).get('disco_parado_media', '-')}", f"{por_qemu(res, 'reposo') or '-'}/{por_qemu(res, 'con_navegador') or '-'}",
            f"{disp[0]}/{disp[1]}/{m.get('disponible_min', '-')}", f"{m.get('swap_entra_mib', '-')}/{m.get('swap_sale_mib', '-')}",
            f"{m.get('motor_max', '-')}/{m.get('motor_swap_max', '-')}",
            m.get("ksm_max", "-"), f"{ini.get('cpu_media', '-')}/{ini.get('cpu_max', '-')}", ini.get("carga", "-"),
            f"{ini.get('lee_mib', '-')}/{ini.get('escribe_mib', '-')}", ", ".join(mal(res)) or "sí"]


def cabida(todo):
    """El mayor nivel que cumple con el navegador abierto, y la memoria que harían falta para 30."""
    lineas = []
    for modo in ARG.modos.split(","):
        l = [r for r in todo["niveles"] if r["modo"] == modo and not r["de_fabrica"]]
        bien = [r["pedidos"] for r in l if not mal(r)]
        lineas.append(f"- {modo}: mayor nivel que cumple la referencia: {max(bien) if bien else 'ninguno'}")
    medidos = [r for r in todo["niveles"] if por_qemu(r, "con_navegador")]
    if medidos:
        uno = max(por_qemu(r, "con_navegador") for r in medidos)
        # Lo que ya ocupaba el equipo antes de montar nada no es de Pupitre: se dice aparte y no se suma.
        ya = todo["servidor"]["memoria_mib"] - todo["servidor"]["disponible_al_empezar"]
        propio = max(0, todo["servidor"]["disponible_al_empezar"] - medidos[0]["disponible_antes"])
        lineas.append(f"- cada escritorio con navegador: {uno} MiB reales. Para 30 hacen falta {propio + 30 * uno + 3072} MiB libres "
                      f"(Pupitre sin escritorios {propio}, los 30 y 3072 de reserva), sin contar los {ya} MiB que el equipo ya "
                      f"tenía ocupados al empezar. Para que el freno admita 30 de {ARG.ram} MiB de una vez (cuenta lo asignado): "
                      f"{propio + 30 * ARG.ram + 3072} MiB libres.")
    return lineas


def informe(todo, ruta):
    lineas = ["| " + " | ".join(CABECERA) + " |", "|" + "---|" * len(CABECERA)]
    lineas += ["| " + " | ".join(map(str, fila(r))) + " |" for r in todo["niveles"]]
    lineas += ["", f"KSM al empezar: {todo['servidor']['ksm']}", *cabida(todo)]
    for r in todo["niveles"]:
        motivos = {}
        for x in r["escritorios"].values():
            for k in ("negado", "fallo", "visor_fallo"):
                if k in x:
                    motivos.setdefault((k, x[k]), []).append(x["persona"])
        for m in r["sin_crear"]:
            motivos.setdefault(("sin crear", m.partition(": ")[2]), []).append(m.partition(":")[0])
        for (k, m), quien in motivos.items():
            lineas.append(f"- {r['nombre']}, {k} ({len(quien)}): {m}")
        for k in ("ve_el_docente", "ve_el_alumno"):
            if k in r and (r["de_fabrica"] or k == "ve_el_alumno"):
                lineas.append(f"- {r['nombre']}, {k.replace('_', ' ')}: {json.dumps(r[k], ensure_ascii=False)}")
        if "cortado" in r:
            lineas.append(f"- {r['nombre']}: CORTADO, {r['cortado']}")
    texto = "\n".join(lineas) + "\n"
    with open(os.path.join(ruta, "resumen.md"), "w") as f:
        f.write(texto)
    with open(os.path.join(ruta, "ordenes.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(("nivel", "hora", "orden", "quien", "respuesta_s", "codigo"))
        w.writerows((r["nombre"], *o.values()) for r in todo["niveles"] for o in r["ordenes"])
    with open(os.path.join(ruta, "datos.json"), "w") as f:
        json.dump(todo, f, indent=1, ensure_ascii=False)
    return texto


# ---------------------------------------------------------------- todo

def montar_clase():
    di("montando", PROYECTO)
    compose("up", "-d", "--no-build", "--pull", "never", plazo=300)

    def sanos():
        r = compose("ps", "-a", "--format", "json", ok=False).stdout
        l = json.loads(r) if r.startswith("[") else [json.loads(x) for x in r.splitlines() if x]
        e = {f["Service"]: (f["State"], f.get("Health", "")) for f in l}
        return all(e.get(p) == ("running", "healthy") for p in ("motor", "red", "portal", "entrada"))

    def hasta_sanos():
        fin = time.time() + 180
        while not sanos():
            if time.time() > fin:
                raise SystemExit("No llega a estar sano:\n" + compose("logs", "--tail", "40", ok=False).stdout[-4000:])
            time.sleep(2)

    hasta_sanos()
    origen = os.path.abspath(ARG.plantilla)
    orden("docker", "run", "--rm", "--pull", "never", "--network", "none", "-v", f"{CARPETA}/datos/construccion:/c",
          "-v", f"{origen}:/origen:ro", f"pupitre/preparar:{ARG.version}", "cp", "/origen", "/c/clase.qcow2")
    en("portal", "pupitre", "instalar", "plantilla", "/construccion/clase.qcow2", plazo=600)
    compose("restart", "--no-deps", "portal")
    hasta_sanos()
    time.sleep(3)
    admin = Web()
    clave = secrets.token_urlsafe(14)
    codigo = en("portal", "cat", "/datos/portal/codigo-instalacion").strip()
    admin.json("POST", "/api/configurar", {"codigo": codigo, "usuario": "admin", "nombre": "Docente", "clave": clave}, bien=(200,))
    return admin


def cambiar_tope(ram_max):
    """Solo se recrea el portal, con otro VDI_RAM_MAX. Las cuentas y las sesiones siguen."""
    escribir_entorno(ram_max)
    compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", "portal", plazo=300)
    fin = time.time() + 120
    while time.time() < fin:
        try:
            if Web().json("GET", "/api/yo")[0] == 200:
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise SystemExit("El portal no vuelve con el tope nuevo.")


def crear_alumnado(admin, n):
    clase = []
    for k in range(1, n + 1):
        nombre = f"Alumno {k:02d}"
        _, p = admin.json("POST", "/api/personas", {"nombre": nombre, "usuario": f"alumno{k:02d}", "rol": "alumno", "grupo": "Carga"}, bien=(201,))
        web, nueva = Web(), secrets.token_urlsafe(14)
        web.json("POST", "/api/entrar", {"usuario": p["usuario"], "clave": p["clave"]}, bien=(200,))
        web.json("POST", "/api/clave", {"actual": p["clave"], "nueva": nueva}, bien=(200,))
        clase.append({"id": p["id"], "nombre": nombre, "web": web})
    return clase


def finalizar(todo, ruta, muestreo, sucesos):
    try:
        if muestreo and muestreo.is_alive():
            muestreo.cerrar()
        if sucesos:
            sucesos.cerrar()
        print(informe(todo, ruta), flush=True)
        di("datos en bruto en", ruta)
    finally:
        if not ARG.conservar:
            desmontar()


def main():
    os.makedirs(CARPETA, exist_ok=True)
    if RAIZ == CARPETA or CARPETA.startswith(RAIZ + os.sep):
        raise SystemExit("La carpeta tiene que estar fuera del repositorio.")
    if ARG.desmontar:
        return desmontar()
    if not (ARG.plantilla and ARG.programas and ARG.version):
        ap.error("faltan --plantilla, --programas o --version")
    for p in (ARG.plantilla, *(os.path.join(ARG.programas, x) for x in ("pupitre", "conmutador", "enlace-red"))):
        if not os.path.isfile(p):
            raise SystemExit(f"No está {p}")
    if any(lo_mio().values()) or os.path.isdir(os.path.join(CARPETA, "datos")):
        raise SystemExit("Quedan restos de otra vez. Primero: --desmontar")
    niveles = sorted(int(x) for x in ARG.niveles.split(","))
    modos = ARG.modos.split(",")
    comprobar_redes()
    disco = disco_libre()
    if disco is not None and disco < 20 * 2 ** 30:
        raise SystemExit("Quedan menos de 20 GiB libres en disco.")
    libre = memoria()["MemAvailable"]
    tope = libre - ARG.para_el_equipo
    if tope < 2048:
        raise SystemExit(f"Hay {libre} MiB disponibles: no sobra bastante dejando {ARG.para_el_equipo} al equipo.")
    ruta = os.path.join(CARPETA, "resultados", datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(ruta)
    maximo = ARG.ram_max or memoria()["MemTotal"] // 1024 * 1024
    inicial = fabrica() if ARG.fabrica else maximo
    escribir_entorno(inicial)
    escribir_encima(tope)
    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda *_: sys.exit("Cortada desde fuera."))
    todo = {"cuando": ahora(), "ajustes": vars(ARG), "VDI_RAM_MAX": {"instalacion": fabrica(), "niveles": maximo},
            "tope_del_motor_mib": tope,
            "servidor": {"procesadores": os.cpu_count(), "memoria_mib": memoria()["MemTotal"], "disponible_al_empezar": memoria()["MemAvailable"],
                         "swap_al_empezar": memoria()["SwapTotal"] - memoria()["SwapFree"], "carga_al_empezar": os.getloadavg()[0], "ksm": ksm()},
            "niveles": []}
    di("servidor", todo["servidor"], "VDI_RAM_MAX", todo["VDI_RAM_MAX"], "tope del motor", tope)
    muestreo, sucesos = Muestreo(os.path.join(ruta, "muestras.csv")), None
    try:
        muestreo.start()  # la guardia vigila desde antes de montar
        admin = montar_clase()
        clase = crear_alumnado(admin, max(niveles + [ARG.fabrica]))
        sucesos = Sucesos()
        por_escritorio = 750 * ARG.ram // 1024 + 100  # MiB que se estima que gasta cada uno de verdad
        actual = inicial

        def toca(modo, n, de_fabrica):
            nonlocal actual
            libre = memoria()["MemAvailable"]
            # De fábrica el portal no deja pasar de su tope: no se gasta más que eso.
            gasta = min(n, inicial // ARG.ram if de_fabrica else n) * por_escritorio
            if libre - gasta < ARG.margen:
                di(f"{modo} {n}: no se empieza, hay {libre} MiB y se estiman {gasta}; margen {ARG.margen}")
                todo.setdefault("sin_empezar", []).append([modo, n, libre])
                return False
            quiere = inicial if de_fabrica else maximo
            if quiere != actual:
                cambiar_tope(quiere)
                actual = quiere
            if not calma(muestreo):
                di("aviso: el equipo sigue mandando memoria al intercambio; se mide así")
            libre = memoria()["MemAvailable"]
            di(f"== {modo} {n}{' de fábrica' if de_fabrica else ''}: hay {libre} MiB disponibles, VDI_RAM_MAX {actual}")
            r = nivel(modo, n, admin, clase, muestreo, sucesos, de_fabrica)
            r["ram_max"] = actual
            todo["niveles"].append(r)
            print(informe(todo, ruta), flush=True)
            if "cortado" in r:  # ese modo no sigue subiendo; el otro se mide, cuando vuelva la calma
                CORTAR.clear()
                return False
            time.sleep(20)
            return True

        if ARG.fabrica:
            for modo in modos:
                toca(modo, ARG.fabrica, True)
        for modo in modos:
            for n in niveles:
                if not toca(modo, n, False):
                    break
    except Corte as x:
        todo["cortado"] = str(x)
        di("CORTADO:", x)
    finally:
        finalizar(todo, ruta, muestreo, sucesos)


if __name__ == "__main__":
    main()
