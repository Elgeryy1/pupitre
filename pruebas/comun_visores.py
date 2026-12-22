"""Lo que comparten las pruebas reales de visores: instancia configurada, un escritorio propio y un cliente SPICE mínimo."""
import json, os, pathlib, secrets, socket, sqlite3, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import libvirt
from vdi.motor import Motor
INST, PUERTO = os.environ.get("INSTANCIA", "visores"), os.environ.get("PUERTO", "8095")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
m, malos = Motor("vdi" + INST), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
    return v


class Api:
    def __init__(self, galleta=None):
        self.galleta = galleta

    def __call__(self, ruta, cuerpo=None, metodo=None):
        r = urllib.request.Request(f"{URL}/api/{ruta}", method=metodo or ("GET" if cuerpo is None else "POST"), data=None if cuerpo is None else json.dumps(cuerpo).encode(),
                                   headers={"Content-Type": "application/json", "Origin": URL, **({"Cookie": self.galleta} if self.galleta else {})})
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                if x.headers.get("Set-Cookie"):
                    self.galleta = x.headers["Set-Cookie"].split(";")[0]
                return x.status, json.loads(x.read() or b"null")
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read() or b"null")


def admin():
    """Configura la instancia la primera vez. La clave se genera aquí y solo vive en la carpeta de la instancia."""
    f, a = DATOS / "clave-prueba", Api()
    if not f.exists():
        f.write_text(secrets.token_urlsafe(16)); f.chmod(0o600)
        a("configurar", {"codigo": (DATOS / "codigo-instalacion").read_text().strip(), "usuario": "docente", "nombre": "Marta Soler", "clave": f.read_text()})
    else:
        a("entrar", {"usuario": "docente", "clave": f.read_text()})
    return a


def fila(i):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    return dict(db.execute("SELECT * FROM escritorios WHERE id=?", (i,)).fetchone())


def esperar(a, i, estado, s=120):
    fin = time.time() + s
    while time.time() < fin:
        if fila(i)["estado"] == estado:
            return True
        time.sleep(.3)
    return False


def escritorio(a, nombre="Pruebas", **mas):
    """El escritorio de ese nombre, encendido. Lo crea si falta."""
    ya = [e for e in a("estado")[1]["escritorios"] if e["nombre"] == nombre]
    if ya:
        i = ya[0]["id"]
        if ya[0]["estado"] in ("apagado", "error"):
            a(f"escritorios/{i}/encender", {})
    else:
        c, d = a("escritorios", {"nombre": nombre, "plantilla": "debian13xfce", "ram": 1024, "cpu": 2, "red": "internet", "encender": True, **mas})
        assert c == 201, d
        i = d["id"]
    assert esperar(a, i, "listo"), fila(i)
    return i


def vm(i, orden, s=20):
    for vez in range(5):                    # el agente atiende de uno en uno y el portal también lo usa
        try:
            r = m.orden(fila(i)["uuid"], "/bin/bash", ["-c", orden], s)
            break
        except libvirt.libvirtError:
            if vez == 4:
                raise
            time.sleep(1)
    return r[1].decode(errors="replace").strip() if r else None


def alumno(i, orden, s=20):
    return vm(i, f"runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority HOME=/home/alumno XDG_RUNTIME_DIR=/run/user/$(id -u alumno) bash -c {json.dumps(orden)}", s)


# Cliente SPICE mínimo: el saludo real del protocolo, con su contraseña cifrada en RSA, a través del proxy que dice el archivo .vv
PRINCIPAL, IMAGEN, ENTRADA, CURSOR, AUDIO, USB = 1, 2, 3, 4, 5, 9
MONITORES, CLIP, CAPS, TENGO, DAME = 2, 4, 6, 7, 8


def leer_vv(texto):
    return dict(l.split("=", 1) for l in texto.splitlines() if "=" in l)


class Canal:
    def __init__(self, vv, tipo, numero=0, sesion=0, caps=0, desde=""):
        servidor, puerto = vv["proxy"].removeprefix("http://").rsplit(":", 1)
        self.s = s = socket.create_connection((servidor, int(puerto)), 10, (desde, 0) if desde else None)
        s.sendall(f"CONNECT {vv['host']}:{vv['port']} HTTP/1.0\r\nHost: {vv['host']}:{vv['port']}\r\nProxy-Connection: keep-alive\r\nUser-Agent: GLib/2.0\r\n\r\n".encode())
        r = b""
        while not r.endswith(b"\r\n\r\n"):
            c = s.recv(1)
            if not c:
                raise ConnectionError("cortado")
            r += c
        if b" 200 " not in r:
            raise PermissionError(r.split(b"\r\n")[0].decode())
        cuerpo = struct.pack("<IBBIII", sesion, tipo, numero, 1, 1, 18) + struct.pack("<II", 0b1011, caps)
        s.sendall(b"REDQ" + struct.pack("<III", 2, 2, len(cuerpo)) + cuerpo)
        assert self.leer(4) == b"REDQ"
        resp = self.leer(struct.unpack("<III", self.leer(12))[2])
        assert struct.unpack("<I", resp[:4])[0] == 0, "enlace rechazado"
        with tempfile.NamedTemporaryFile() as f:
            f.write(resp[4:166])
            f.flush()
            clave = subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-keyform", "DER", "-inkey", f.name, "-pkeyopt", "rsa_padding_mode:oaep"],
                                   input=vv["password"].encode() + b"\0", capture_output=True, check=True).stdout
        s.sendall(struct.pack("<I", 1) + clave)
        assert self.leer(4) == bytes(4), "contraseña rechazada"
        self.ventana = self.vistos = self.octetos = 0

    def leer(self, n):
        b = b""
        while len(b) < n:
            t = self.s.recv(n - len(b))
            if not t:
                raise ConnectionError("cortado")
            b += t
        return b

    def mandar(self, tipo, dato=b""):
        self.s.sendall(struct.pack("<HI", tipo, len(dato)) + dato)

    def recibir(self, espera=5):
        """Siguiente mensaje, contestando a lo que el protocolo obliga (acuses y pulsos). None si no llega nada."""
        while True:
            self.s.settimeout(espera)
            try:
                cab = self.leer(6)
            except TimeoutError:
                return None
            self.s.settimeout(10)
            tipo, n = struct.unpack("<HI", cab)
            d = self.leer(n)
            self.octetos += n
            self.vistos += 1
            if self.ventana and tipo != 3 and self.vistos % self.ventana == 0:
                self.mandar(2)
            if tipo == 3:
                gen, self.ventana = struct.unpack("<II", d)
                self.vistos = 0
                self.mandar(1, struct.pack("<I", gen))
            elif tipo == 4:
                self.mandar(3, d[:12])
            else:
                return tipo, d

    def leer_siempre(self):
        """Lee en otro hilo y guarda los tamaños de superficie. Un cliente SPICE que no lee llega a parar la máquina."""
        self.tamanos, self.tipos = [], {}

        def f():
            try:
                while True:
                    x = self.recibir(3600)
                    if x:
                        self.tipos[x[0]] = self.tipos.get(x[0], 0) + 1
                        if x[0] == 314:
                            self.tamanos.append(struct.unpack_from("<III", x[1])[1:])
            except (OSError, ValueError):
                self.tipos["fin"] = time.time()
        threading.Thread(target=f, daemon=True).start()

    def hasta(self, tipo, s=10):
        fin = time.time() + s
        while time.time() < fin:
            x = self.recibir(max(.1, fin - time.time()))
            if x and x[0] == tipo:
                return x[1]


class Principal(Canal):
    """Canal principal con agente: portapapeles y tamaño de pantalla."""
    def __init__(self, vv):
        super().__init__(vv, PRINCIPAL, caps=0b111)
        self.sesion, _, _, self.raton, self.agente, self.fichas = struct.unpack_from("<IIIIII", self.hasta(103))
        self.mandar(104)
        d = self.hasta(104)
        self.canales = [tuple(d[4 + 2 * k:6 + 2 * k]) for k in range(struct.unpack_from("<I", d)[0])]
        self.resto = b""
        self.mandar(106, struct.pack("<I", 0xffffffff))

    def al_agente(self, tipo, dato):
        t = struct.pack("<IIQI", 1, tipo, 0, len(dato)) + dato
        for k in range(0, len(t), 2048):
            self.mandar(107, t[k:k + 2048])

    def del_agente(self, tipo, s=8):
        fin = time.time() + s
        while time.time() < fin:
            while len(self.resto) >= 20:
                _, q, _, n = struct.unpack_from("<IIQI", self.resto)
                if len(self.resto) < 20 + n:
                    break
                d, self.resto = self.resto[20:20 + n], self.resto[20 + n:]
                if q == tipo:
                    return d
            x = self.recibir(max(.1, fin - time.time()))
            if x and x[0] == 109:
                self.resto += x[1]

    def copiar(self, texto):
        """Como copiar fuera: se ofrece, y se entrega cuando dentro lo piden al pegar."""
        self.pendiente = texto
        self.al_agente(TENGO, struct.pack("<II", 0, 1))

    def entregar(self, s=8):
        if self.del_agente(DAME, s) is None:
            return False
        self.al_agente(CLIP, struct.pack("<II", 0, 1) + self.pendiente.encode())
        return True

    def pegar(self, s=8):
        self.al_agente(DAME, struct.pack("<II", 0, 1))
        d = self.del_agente(CLIP, s)
        return d and d[8:].decode()
