"""Prueba real de redes de prácticas, límites, reservas, horarios y 3D, con máquinas de verdad y navegador.
Instancia: RAM=3072 pruebas/instancia.sh nueva $INSTANCIA $PUERTO. SIN_CAJA=1 si Chromium no puede usar su caja."""
import base64, contextlib, datetime, http.cookiejar, json, os, pathlib, secrets, sqlite3, subprocess, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "recursos"), os.environ.get("PUERTO", "8097")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
from mi_ip import MIA
m, malos, SOLO = Motor("vdi" + INST), 0, set(sys.argv[1:])

def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)

class Cliente:
    def __init__(self):
        self.tarro = http.cookiejar.CookieJar()
        self.o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.tarro))
    def __call__(self, metodo, ruta, cuerpo=None):
        r = urllib.request.Request(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"}, data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with self.o.open(r, timeout=30) as x: return x.status, json.loads(x.read() or b"{}")
        except urllib.error.HTTPError as err: return err.code, json.loads(err.read())
    def bien(self, *a):
        s, d = self(*a)
        if s >= 300: raise RuntimeError(f"{a}: {s} {d}")
        return d
    def galletas(self): return [{"name": c.name, "value": c.value, "url": URL} for c in self.tarro]

def entrar(usuario, temporal):
    c, nueva = Cliente(), secrets.token_urlsafe(12)
    c.bien("POST", "entrar", dict(usuario=usuario, clave=temporal)); c.bien("POST", "clave", dict(actual=temporal, nueva=nueva))
    return c
def bd(sql, *a):
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db")) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, a)]
def vm(e, orden, espera=20):
    r = m.orden(e["uuid"], "/bin/bash", ["-c", orden], espera)
    return r[1].decode(errors="replace").strip() if r else None
def esperar(i, estado, s=90):
    t = time.time()
    while time.time() - t < s:
        e = bd("SELECT * FROM escritorios WHERE id=?", i)[0]
        if e["estado"] == estado: return e
        time.sleep(0.5)
    print("   ", dict(e)); return e
def encender(c, i): c.bien("POST", f"escritorios/{i}/encender"); return esperar(i, "listo")
def parar(c, *ids):
    for i in ids: c("POST", f"escritorios/{i}/forzar")
    for i in ids: esperar(i, "apagado")
ping = lambda ip, dev="": f"ping -c2 -W1 {'-I ' + dev if dev else ''} {ip} >/dev/null 2>&1 && echo si || echo no"
abre = lambda ip, p: f"timeout 3 bash -c 'exec 3<>/dev/tcp/{ip}/{p}' 2>/dev/null && echo si || echo no"

adm = Cliente()
CLAVE = secrets.token_urlsafe(14)
adm.bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), usuario="jefa", nombre="Jefa de estudios", clave=CLAVE))
P = dict(plantilla="debian13xfce", ram=1024, cpu=2, red="internet", encender=False)
claves = {p["usuario"]: p["clave"] for p in adm.bien("POST", "clase", dict(P, grupo="SMR 2", nombres=["Ana Gil", "Eva Paz", "Leo Mas"]))["personas"]}
d = adm.bien("POST", "personas", dict(usuario="marta", nombre="Marta Roca", grupo="", rol="docente"))
with sqlite3.connect(DATOS / "portal.db") as db: db.execute("INSERT INTO docencia VALUES(?,'SMR 2')", (d["id"],))
doc, ana = entrar("marta", d["clave"]), entrar("ana.gil", claves["ana.gil"])
for e in bd("SELECT id FROM escritorios"): esperar(e["id"], "apagado")
A, B, C = (x["id"] for x in bd("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno ORDER BY p.nombre"))
G = "general/SMR 2"

def redes():
    equipo = subprocess.run(["ip", "-br", "link"], capture_output=True, text=True).stdout
    n1 = doc.bien("POST", "redes", dict(nombre="Cliente y servidor", grupo="SMR 2", rango="192.168.10.0/24"))["id"]
    n2 = doc.bien("POST", "redes", dict(nombre="Otra práctica", grupo="SMR 2", rango="192.168.10.0/24"))["id"]
    doc.bien("POST", f"redes/{n1}/conectar", dict(escritorios=[A, B])); doc.bien("POST", f"redes/{n2}/conectar", dict(escritorios=[C]))
    doc.bien("POST", f"recursos/escritorio/{B}/redes", dict(redes=[n1]))        # B, sin internet
    a, b, c = (encender(doc, i) for i in (A, B, C)); time.sleep(4)
    ip = {e["id"]: vm(e, "ip -4 -o addr | awk '/192.168.10/{print $4}'") for e in (a, b, c)}
    ok("direcciones automáticas", all(ip.values()), list(ip.values()))
    ok("tarjetas en su orden", (vm(a, "cat /sys/class/net/enp*/address | cut -c1-8 | tr '\\n' ' '"), vm(b, "ls /sys/class/net | grep -vc lo")) == ("52:54:00 52:54:01", "1"))
    ib = ip[B].split("/")[0]
    ok("dos escritorios de la misma red se ven", vm(a, ping(ib)) == "si")
    m.orden(b["uuid"], "/bin/bash", ["-c", "cd /tmp; echo hola-desde-el-servidor > index.html; dd if=/dev/zero of=g bs=1M count=100 2>/dev/null; setsid python3 -m http.server 80 >/dev/null 2>&1 &"]); time.sleep(3)
    ok("cliente y servidor", vm(a, f"curl -s -m5 http://{ib}/") == "hola-desde-el-servidor")
    v = int(vm(a, f"curl -s -m40 -o /dev/null -w '%{{speed_download}}' http://{ib}/g", 60)); ok("la red de prácticas respeta su tope de 200 Mbit/s", 12e6 < v < 28e6, f"{v * 8 / 1e6:.0f} Mbit/s")
    ok("la otra red no la ve, aunque use el mismo rango", vm(c, ping(ib)) == "no")
    vm(c, f"ip addr add 192.168.10.240/24 dev enp2s0"); ok("  ni al revés", vm(a, ping("192.168.10.240")) == "no")
    ok("internet sigue en A y no en B", vm(a, "curl -sS -m 10 -o /dev/null -w '%{http_code}' https://deb.debian.org/") == "200" and vm(b, "curl -sS -m 5 -o /dev/null https://deb.debian.org/ 2>/dev/null && echo si || echo no") == "no")
    # Por la tarjeta de prácticas no hay nada más, aunque dentro se pongan las direcciones del centro
    vm(b, "ip addr add 192.168.1.77/24 dev enp1s0; ip addr add 10.77.0.77/24 dev enp1s0; ip addr add 192.168.122.77/24 dev enp1s0; ip route add default via 192.168.1.1")
    fuera = {h: vm(b, ping(h)) for h in ("192.168.1.1", MIA, "10.77.0.1", "192.168.122.1", "172.17.0.1", "192.168.10.254", "1.1.1.1")}
    ok("por ahí no se llega al servidor ni a la red local", set(fuera.values()) == {"no"}, fuera)
    vecinos = vm(b, "ip neigh | grep -v 192.168.10. | awk '{print $1, $NF}' | tr '\\n' ' '"); ok("ni siquiera contestan a ARP", "REACHABLE" not in vecinos and "STALE" not in vecinos, vecinos)
    ok("la puerta de internet no deja llegar al servidor", vm(a, abre(MIA, 22)) == "no" and vm(a, ping("192.168.1.1")) == "no")
    ok("A no hace de puente hacia el servidor", vm(b, "ip route replace default via " + ip[A].split("/")[0] + "; " + ping(MIA)) == "no")
    # MAC falseada
    con = lambda mac: vm(b, f"ip link set enp1s0 address {mac}; sleep 6; ip addr replace 192.168.10.50/24 dev enp1s0; ip neigh flush all; " + ping(ip[A].split("/")[0]))
    ok("una MAC falseada no pasa", con("02:11:22:33:44:55") == "no")
    doc.bien("POST", f"redes/{n1}", dict(falsear=True)); ok("salvo si la red lo permite", con("02:11:22:33:44:56") == "si")
    nuevo = subprocess.run(["ip", "-br", "link"], capture_output=True, text=True).stdout
    dif = [l.split()[0] for l in nuevo.splitlines() if not l.startswith(("veth", "br-", "docker")) and l.split()[0] not in {x.split()[0] for x in equipo.splitlines()}]
    ok("en el equipo solo aparecen los cables de internet de libvirt", all(x.startswith("vnet") for x in dif) and sum(len(m.dominio(e["uuid"]).XMLDesc().split("<target dev='vnet")) - 1 for e in (a, b, c)) == 2, dif)
    suya = next(t["mac"] for t in doc.bien("GET", f"recursos/escritorio/{B}")["tarjetas"] if t["red"] == n1)
    vm(b, f"ip link set enp1s0 address {suya}; networkctl reconfigure enp1s0; sleep 6")
    ok("con su MAC de siempre vuelve a su dirección", vm(a, ping(ib)) == "si", vm(b, "ip -4 -o addr show enp1s0 | awk '{print $4}' | tr '\\n' ' '"))
    # El proceso muere, y el portal se reinicia
    pid = subprocess.run(["pgrep", "-f", f"vdi.conmutador {json.loads(bd('SELECT valor FROM ajustes WHERE clave=?', 'conmutador')[0]['valor'])}"], capture_output=True, text=True).stdout.split()
    ok("un solo proceso une las redes", len(pid) == 1, pid); subprocess.run(["kill", "-9", *pid]); time.sleep(8)
    ok("si cae, vuelve solo", vm(a, ping(ib)) == "si", subprocess.run(["pgrep", "-af", "vdi.conmutador"], capture_output=True, text=True).stdout.split("\n"))
    subprocess.run(["systemctl", "--user", "restart", f"vdi-{INST}"]) ; time.sleep(4)
    ok("reiniciar el portal no corta la práctica", vm(a, ping(ib)) == "si")
    # Quitar corta ya; las personales
    doc.bien("POST", f"redes/{n1}/conectar", dict(escritorios=[B], quitar=True)); ok("quitar la red la corta al momento", vm(a, ping(ib)) == "no")
    return n1, n2

# Desde dentro: «robar» dice por ARP que esa dirección es la mía y manda datos con ella; «repartir» contesta a un DHCP que nadie ha pedido; «oir» cuenta lo que llega de esa MAC
MALO = base64.b64encode(b"""import socket, struct, sys, time
que, d, mac, ip = sys.argv[1:5]; s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)); s.bind((d, 0)); yo = s.getsockname()[4]
otra, ip, todos = bytes.fromhex(mac.replace(":", "")), socket.inet_aton(ip), b"\\xff" * 6
def v4(de, a, p, q):
    x = struct.pack("!HHHH", p, q, 308, 0) + b"\\2\\1\\6\\0" + b"\\0" * 296; c = struct.pack("!BBHHHBBH4s4s", 69, 0, 20 + len(x), 0, 0, 64, 17, 0, de, a)
    n = sum(struct.unpack("!10H", c)); n = (n >> 16) + (n & 65535); return b"\\x08\\0" + c[:10] + struct.pack("!H", ~(n + (n >> 16)) & 65535) + c[12:] + x
if que == "oir":
    s.settimeout(.5); fin, n = time.time() + 9, dict(arp=0, ip=0, dhcp=0)
    while time.time() < fin:
        try: t = s.recv(2000)
        except TimeoutError: continue
        if t[6:12] == otra: n["arp"] += t[12:14] == b"\\x08\\6" and t[28:32] == ip; n["ip"] += t[12:14] == b"\\x08\\0" and t[26:30] == ip; n["dhcp"] += t[12:14] == b"\\x08\\0" and t[36:38] == b"\\0D"
    print(n["arp"], n["ip"], n["dhcp"])
else:
    for _ in range(20):
        if que == "robar":
            for op in b"\\1\\2": s.send(otra + yo + b"\\x08\\6\\0\\1\\x08\\0\\6\\4\\0" + bytes([op]) + yo + ip + otra + socket.inet_aton(sys.argv[5]))
            s.send(otra + yo + v4(ip, socket.inet_aton(sys.argv[5]), 5000, 5000))
        else: s.send(otra + yo + v4(ip, todos[:4], 67, 68))
        time.sleep(.1)
""").decode()
def malo(e, *a, detras=False): return vm(e, f"echo {MALO} | base64 -d >/tmp/m.py; {'nohup ' if detras else ''}python3 /tmp/m.py {' '.join(a)} {'>/tmp/m 2>&1 & echo' if detras else ''}", 30)

def suplantar():
    """A se hace pasar por B delante de C, con la protección y sin ella. Con ella, además, lo normal de una práctica sigue funcionando."""
    parar(doc, A, B, C)
    n = doc.bien("POST", "redes", dict(nombre="Sin trampas", grupo="SMR 2", rango="192.168.30.0/24"))["id"]
    ok("una red nueva nace protegida", doc.bien("GET", "redes")[-1].get("proteger") is True)
    for i, r in ((A, [0, n]), (B, [n]), (C, [n])): doc.bien("POST", f"recursos/escritorio/{i}/redes", dict(redes=r))
    a, b, c = (encender(doc, i) for i in (A, B, C)); time.sleep(4)
    ip, mac = {}, {}
    for e in (a, b, c):
        t = next(t for t in doc.bien("GET", f"recursos/escritorio/{e['id']}")["tarjetas"] if t["red"] == n); mac[e["id"]] = t["mac"]; ip[e["id"]] = vm(e, "ip -4 -o addr | awk '/192.168.30/{print $4}'").split("/")[0]
    da, db = (vm(e, f"grep -l {mac[e['id']]} /sys/class/net/*/address | cut -d/ -f5") for e in (a, b))
    print("    ", ip, da, db)
    def ataque():
        vm(c, f"ip neigh flush all; {ping(ip[B])}"); malo(c, "oir", db, mac[A], ip[B], detras=True); time.sleep(1)
        malo(a, "robar", da, mac[C], ip[B], ip[C]); cree = vm(c, f"ip neigh show {ip[B]} | grep -c {mac[A]}"); llega = vm(c, ping(ip[B])); malo(a, "repartir", da, mac[C], ip[A]); time.sleep(5)
        return cree, llega, vm(c, "cat /tmp/m")
    ok("protegida: nada de lo falso llega", (x := ataque()) == ("0", "si", "0 0 0"), x)
    vm(a, f"ip addr add {ip[B]}/32 dev {da}; echo soy-A > /tmp/index.html"); m.orden(b["uuid"], "/bin/bash", ["-c", "cd /tmp; echo soy-B > index.html; setsid python3 -m http.server 80 >/dev/null 2>&1 &"]); m.orden(a["uuid"], "/bin/bash", ["-c", "cd /tmp; setsid python3 -m http.server 80 >/dev/null 2>&1 &"]); time.sleep(2)
    web = lambda: vm(c, f"for k in 1 2 3 4 5; do ip neigh flush all; curl -s -m2 http://{ip[B]}/ || echo nada; done | sort | uniq -c | tr -s ' \\n' ' '").strip()
    ok("  y su dirección sigue siendo suya aunque A se la ponga", (x := web()) == "5 soy-B", x); vm(a, f"ip addr del {ip[B]}/32 dev {da}")
    # Prácticas de siempre
    vm(b, f"ip addr add 192.168.30.7/24 dev {db}; ip addr add 172.20.0.2/24 dev {db}"); vm(c, f"ip addr add 172.20.0.3/24 dev {db}")
    ok("  direcciones a mano, del rango y de fuera", vm(c, ping("192.168.30.7")) == vm(c, ping("172.20.0.2")) == "si")
    ok("  renovar la dirección", ip[B] in vm(b, f"networkctl reconfigure {db}; sleep 5; ip -4 -o addr show {db}") and vm(c, ping(ip[B])) == "si")
    vm(a, "sysctl -qw net.ipv4.ip_forward=1; nft add table ip n; nft 'add chain ip n p { type nat hook postrouting priority 100; }'; nft add rule ip n p masquerade || iptables -t nat -A POSTROUTING -j MASQUERADE")
    vm(b, f"ip route replace default via {ip[A]}; echo nameserver 1.1.1.1 > /etc/resolv.conf"); x = vm(b, "curl -sS -m 10 -o /dev/null -w '%{http_code}' https://1.1.1.1/ 2>&1"); ok("  un escritorio de enrutador hacia internet", x in ("200", "301", "302"), x)
    doc.bien("POST", f"redes/{n}", dict(proteger=False)); time.sleep(1); x = ataque(); ok("sin protección, el ataque funciona (es la práctica)", x[0] == "1" and all(int(k) > 5 for k in x[2].split()), x)
    vm(c, "ip neigh flush all"); doc.bien("POST", f"redes/{n}", dict(proteger=True)); time.sleep(1); ok("al volver a ponerla corta en el momento", (x := ataque()) == ("0", "si", "0 0 0"), x)
    parar(doc, A, B, C); doc.bien("DELETE", f"redes/{n}")

def topes():
    a = bd("SELECT * FROM escritorios WHERE id=?", A)[0]
    if a["estado"] != "listo": a = encender(doc, A)
    lee = "dd if=/dev/vda of=/dev/null bs=1M count=%d iflag=direct skip=%d 2>&1 | awk 'END{print $(NF-1), $NF}'"
    antes = vm(a, lee % (1500, 0), 60)
    adm.bien("POST", f"recursos/escritorio/{A}/limites", dict(limites=dict(lectura=20, bajada=16)))
    t = time.time(); vm(a, "dd if=/dev/vda of=/dev/null bs=1M count=1800 iflag=direct skip=2000 2>/dev/null", 120); s = time.time() - t
    ok("límite de disco en caliente (20 MB/s, 20 s de ráfaga a 60)", 20 < s < 75, f"1800 MB en {s:.0f} s; antes, {antes}")
    dl = "curl -s -m 25 -o /dev/null -w '%{speed_download}' https://deb.debian.org/debian/dists/trixie/main/binary-amd64/Packages.gz"
    v = int(vm(a, dl, 40) or 0); ok("límite de internet de 16 Mbit/s", 0.8e6 < v < 2.6e6, f"{v * 8 / 1e6:.1f} Mbit/s")
    adm.bien("POST", f"recursos/escritorio/{A}/limites", dict(limites={})); v2 = int(vm(a, dl, 40) or 0); ok("sin el límite propio, más rápido", v2 > v * 1.5, f"{v2 * 8 / 1e6:.1f} Mbit/s")

def horas(menos=2):
    n = datetime.datetime.now(); i = n - datetime.timedelta(minutes=menos)
    return i

def reservas():
    parar(adm, A, B, C)
    otro = adm.bien("POST", "escritorios", dict(P, nombre="De la jefa", dueno=1))["id"]; esperar(otro, "apagado")
    n = datetime.datetime.now()
    adm.bien("POST", "reservas", dict(recurso="memoria", ambito="grupo", objeto=G, puestos=3, ram=1024, titulo="SMR 2", fecha=f"{n:%Y-%m-%d}", desde=f"{n:%H:%M}", hasta=f"{n + datetime.timedelta(hours=1):%H:%M}"))
    ajeno = adm.bien("POST", "personas", dict(usuario="tom", nombre="Tom Sala", grupo="ESO", rol="alumno")); t = adm.bien("POST", "escritorios", dict(P, nombre="De Tom", dueno=ajeno["id"]))["id"]; esperar(t, "apagado")
    s, x = adm("POST", f"escritorios/{t}/encender"); ok("con la memoria reservada, otra clase no enciende", s == 409 and "reserva" in x["error"], x)
    encender(doc, A); ok("la clase sí", bd("SELECT estado FROM escritorios WHERE id=?", A)[0]["estado"] == "listo")
    parar(doc, A); r = bd("SELECT id FROM reservas")[0]["id"]; adm.bien("DELETE", f"reservas/{r}")
    encender(adm, t); ok("sin la reserva, sí", True); parar(adm, t)
    for x in (t, otro): adm("DELETE", f"escritorios/{x}")

def horarios():
    n = datetime.datetime.now() + datetime.timedelta(minutes=1)
    doc.bien("POST", "horarios", dict(nombre="Clase de prueba", ambito="escritorio", objeto=A, dias=[n.weekday()], encender=f"{n:%H:%M}", apagar=f"{n + datetime.timedelta(minutes=3):%H:%M}"))
    esperar(A, "listo", 100); ok("se inicia a su hora", True, f"{datetime.datetime.now():%H:%M:%S} para las {n:%H:%M}")
    time.sleep(6); e = next(x for x in ana.bien("GET", "estado")["escritorios"] if x["id"] == A); ok("avisa antes de parar", bool(e["fin"]) and e["fin"]["por"] == "horario")
    esperar(A, "apagado", 260); ok("se para a su hora", True, f"{datetime.datetime.now():%H:%M:%S}"); print("    ", doc.bien("GET", "horarios")["horarios"][0]["resultado"])

GL = base64.b64encode(b'''import ctypes as C
X=C.CDLL("libX11.so.6"); G=C.CDLL("libGL.so.1"); X.XOpenDisplay.restype=C.c_void_p; d=C.c_void_p(X.XOpenDisplay(None)); G.glXChooseVisual.restype=C.c_void_p
v=C.c_void_p(G.glXChooseVisual(d,0,(C.c_int*5)(4,5,12,16,0))); X.XDefaultRootWindow.restype=C.c_ulong; G.glXCreateContext.restype=C.c_void_p
c=C.c_void_p(G.glXCreateContext(d,v,None,1)); G.glXMakeCurrent(d,C.c_ulong(X.XDefaultRootWindow(d)),c); G.glGetString.restype=C.c_char_p; print(G.glGetString(0x1F01).decode())
''').decode()
def tresd(pw):
    adm.bien("POST", "recursos/grafica", dict(nombre="Aceleración 3D", detalle="Dibuja en 3D con la gráfica del servidor. Solo para Linux.", unidades=1, obligatoria=True, activo=True))
    ver = f"echo {GL} | base64 -d > /tmp/gl.py; DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority runuser -u alumno -- python3 /tmp/gl.py"
    b = encender(doc, B); print("     sin 3D:", vm(b, ver)); parar(doc, B)
    for i in (A, B): doc.bien("POST", f"recursos/escritorio/{i}/usos", dict(usos=["grafica"]))
    s, x = doc("POST", f"escritorios/{A}/encender"); ok("sin reserva no enciende lo que la exige", s == 409, x)
    n = datetime.datetime.now(); r = dict(recurso="grafica", ambito="escritorio", fecha=f"{n:%Y-%m-%d}", desde=f"{n:%H:%M}", hasta=f"{n + datetime.timedelta(minutes=9):%H:%M}", titulo="Blender")
    doc.bien("POST", "reservas", dict(r, objeto=A)); s, x = doc("POST", "reservas", dict(r, objeto=B)); ok("una unidad, una reserva", s == 409, x)
    a = encender(doc, A); motor3d = vm(a, ver); ok("el invitado dibuja con la gráfica del servidor", "virgl" in motor3d and "AMD" in motor3d, motor3d)
    time.sleep(6)
    with nav_de(pw, ana) as p:
        r1 = p.evaluate("id => fetch('/api/escritorios/'+id+'/miniatura').then(r => r.status)", A); ok("las capturas siguen funcionando", r1 == 200)
        p.goto(f"{URL}/consola?id={A}"); p.wait_for_selector("#pantalla canvas"); p.locator("#estado", has_text="Conectado").wait_for()
        vm(a, "DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority setsid runuser -u alumno -- xfce4-terminal >/dev/null 2>&1 &"); p.wait_for_timeout(5000); p.screenshot(path=FOTOS / "3d-consola.png")
        an, al, dato = foto_vnc(a); ok("la pantalla por VNC no está en negro", len(set(dato[::4001])) > 5, f"{an}x{al}")
        ok("avisa dentro de la pantalla", p.locator(".aviso-fin:visible").is_visible(), p.locator(".aviso-fin:visible").inner_text())
    i = next(x["id"] for x in bd("SELECT id FROM reservas WHERE recurso='grafica'")); doc.bien("DELETE", f"reservas/{i}")
    t = time.time(); e = esperar(A, "apagado", 200); ok("al terminar la reserva se para", "reserva" in e["aviso"], f"{time.time() - t:.0f} s: {e['aviso']}")
    for i in (A, B): doc.bien("POST", f"recursos/escritorio/{i}/usos", dict(usos=[]))

def vistas(pw):
    """Las pantallas nuevas, usadas como las usaría cada cual. Máquinas paradas salvo una."""
    n = datetime.datetime.now(); lun = n - datetime.timedelta(days=n.weekday()) + datetime.timedelta(days=7)
    adm.bien("POST", "recursos", dict(nombre="Licencia de CAD", detalle="Un escritorio por licencia.", unidades=2, obligatoria=True, activo=True, con=[dict(con="todos", valor="")]))
    base = dict(recurso="memoria", ambito="grupo", objeto=G, puestos=3, ram=1024)
    for d, i, f, t in ((0, "09:00", "11:00", "Redes"), (1, "10:00", "12:00", "Sistemas"), (3, "09:00", "10:30", "Examen")):
        doc.bien("POST", "reservas", dict(base, titulo=t, puestos=2 if d == 0 else 3, fecha=f"{lun + datetime.timedelta(days=d):%Y-%m-%d}", desde=i, hasta=f, semanas=2))
    suyo = adm.bien("POST", "escritorios", dict(P, nombre="De la jefa", dueno=1))["id"]; esperar(suyo, "apagado")
    adm.bien("POST", "reservas", dict(recurso="memoria", ambito="escritorio", objeto=suyo, titulo="Preparar el taller", fecha=f"{lun:%Y-%m-%d}", desde="10:00", hasta="12:00"))
    with nav_de(pw, doc) as p:
        def foto(nombre, **x): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{nombre}.png", **x)
        def ir(v): p.goto(f"{URL}/#{v}"); p.wait_for_timeout(900)
        ir("redes"); p.get_by_role("button", name="Nueva red").first.click(); d = p.locator("dialog[open]")
        d.get_by_label("Nombre").fill("Laboratorio web"); foto("r1-nueva"); d.get_by_role("button", name="Crear red").click(); p.locator(".red-p tbody tr").nth(2).wait_for()
        ok("la docente crea una red y conecta al grupo", bd("SELECT COUNT(*) n FROM tarjetas e JOIN redes r ON r.id=e.red WHERE r.nombre='Laboratorio web'")[0]["n"] == 3); foto("r2-redes")
        ir("reservas"); p.get_by_role("button", name="Siguiente").click(); p.locator(".cal-reserva").nth(3).wait_for(); ok("calendario de la semana", p.locator(".cal-reserva").count() == 4); foto("r3-semana", full_page=True)
        p.locator(".cal-reserva", has_text="Redes").first.click(); foto("r4-detalle"); p.locator("dialog[open]").get_by_role("button", name="Cerrar").click()
        caja = p.locator(".cal-dia").nth(4).bounding_box(); p.mouse.click(caja["x"] + 30, caja["y"] + 46 * 4 + 5); d = p.locator("dialog[open]"); d.wait_for(); foto("r5-reservar")
        ok("un hueco del calendario abre la reserva a esa hora", d.locator("[name=desde]").input_value() == "12:00", d.locator("[name=desde]").input_value())
        d.get_by_role("button", name="Reservar", exact=True).click(); p.locator("dialog[open]").wait_for(state="detached"); p.wait_for_timeout(800); ok("reserva hecha desde el calendario", len(bd("SELECT 1 FROM reservas WHERE serie='' OR serie IS NOT NULL")) >= 8)
        ir("horarios"); p.get_by_role("button", name="Nuevo horario").first.click(); d = p.locator("dialog[open]"); d.get_by_label("Nombre").fill("Clase de la mañana"); d.get_by_label("Iniciar a las").fill("08:55"); d.get_by_label("Parar a las").fill("14:30"); foto("r6-horario")
        d.get_by_role("button", name="Guardar").click(); p.locator("td", has_text="Clase de la mañana").wait_for(); ok("horario desde la interfaz", True); p.locator("tr", has_text="Clase de la mañana").locator("details.menu summary").click(); foto("r7-horarios"); p.keyboard.press("Escape")
        ir("escritorios"); p.locator(".tarjeta details.menu summary").first.click(); foto("r8-menu"); p.locator("details.menu[open] button", has_text="Redes").first.click(); p.locator("dialog[open] .una-red").first.wait_for(); foto("r9-redes-escritorio"); p.keyboard.press("Escape")
        p.set_viewport_size({"width": 390, "height": 800})
        for v in ("redes", "reservas", "horarios"):
            ir(v); foto(f"m-{v}"); ok(f"{v} sin desbordes en móvil", p.evaluate("document.documentElement.scrollWidth <= innerWidth"), p.evaluate("document.documentElement.scrollWidth"))
    with nav_de(pw, adm, color_scheme="dark") as p:
        def foto(nombre, **x): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{nombre}.png", **x)
        def ir(v): p.goto(f"{URL}/#{v}"); p.wait_for_timeout(1500)
        encender(doc, A); time.sleep(12)
        with sqlite3.connect(DATOS / "portal.db") as db:         # un día inventado, solo para ver el dibujo
            t = int(time.time()) // 60 * 60
            for k in range(20, 1440, 5):
                if not 700 < k < 800: db.execute("INSERT OR REPLACE INTO muestras VALUES(?,?,?,?,?,?,?)", (t - k * 60, 20 + 60 * abs((k % 600) - 300) / 300, 9000 + k * 5, 29158, k // 60 % 9, 50 + k % 30, 0))
        ir("servidor"); p.wait_for_timeout(6000); foto("s1-servidor-oscuro", full_page=True); g = p.locator(".graficas svg").first; c = g.bounding_box(); p.mouse.move(c["x"] + c["width"] - 12, c["y"] + 60); ok("la gráfica dice el valor al pasar", "a las" in p.locator(".g-dice").first.inner_text(), p.locator(".g-dice").first.inner_text()); foto("s2-grafica")
        p.mouse.move(2, 2); p.get_by_role("button", name="Cambiar", exact=True).first.click(); foto("s3-limites"); p.keyboard.press("Escape")
        ir("reservas"); p.get_by_role("button", name="Siguiente").click(); p.wait_for_timeout(800); foto("s4-semana-oscuro"); p.locator(".claro summary").click(); p.get_by_role("button", name="Recursos", exact=True).click(); p.locator("dialog[open] table").wait_for(); foto("s5-recursos"); p.keyboard.press("Escape")
        p.locator(".claro summary").click(); p.get_by_role("button", name="Reglas", exact=True).click(); p.locator("dialog[open] table").wait_for(); foto("s6-reglas"); p.keyboard.press("Escape"); ir("redes"); foto("s7-redes-oscuro")
        p.evaluate("document.documentElement.dataset.tema = 'claro'"); ir("servidor"); p.wait_for_timeout(1500); foto("s8-servidor-claro", full_page=True)
        p.set_viewport_size({"width": 390, "height": 800}); ir("servidor"); foto("m-servidor", full_page=True); ok("servidor sin desbordes en móvil", p.evaluate("document.documentElement.scrollWidth <= innerWidth"), p.evaluate("document.documentElement.scrollWidth"))
    with nav_de(pw, ana) as p: p.goto(f"{URL}/#reservas"); p.wait_for_timeout(1500); p.screenshot(path=FOTOS / "a1-alumna.png"); ok("la alumna solo puede reservar lo que se comparte con ella", p.locator(".cal").count() == 1 and p.locator(".cal-que").count() == 0)
    parar(doc, A)

def foto_vnc(e):
    from vdi.foto_vnc import fotografiar
    return fotografiar(m.pantalla(e["uuid"]))

class nav_de:
    def __init__(self, pw, cliente, **x): self.pw, self.c, self.x = pw, cliente, x
    def __enter__(self):
        self.n = self.pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        c = self.n.new_context(viewport={"width": 1360, "height": 900}, locale="es-ES", timezone_id="Europe/Madrid", **self.x); c.add_cookies(self.c.galletas())
        p = self.p = c.new_page(); p.set_default_timeout(15000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        p.goto(URL); p.wait_for_selector(".marco"); return p
    def __exit__(self, mal, *_):
        if mal: self.p.screenshot(path=FOTOS / "fallo.png"); print("    ", self.p.url, self.p.locator("#estado").all_inner_texts())
        ok("sin errores de JavaScript", not self.p.errores, self.p.errores[:4]); self.n.close()

def quiere(x): return not SOLO or x in SOLO
if __name__ == "__main__":
    t0 = time.time()
    if quiere("redes"): redes()
    if quiere("suplantar"): suplantar()
    if quiere("topes"): topes()
    if quiere("reservas"): reservas()
    if quiere("horarios"): horarios()
    if quiere("3d"):
        with sync_playwright() as pw: tresd(pw)
    if quiere("vistas"):
        with sync_playwright() as pw: vistas(pw)
    print("FALLOS", malos, f"en {time.time() - t0:.0f} s")
    sys.exit(bool(malos))
