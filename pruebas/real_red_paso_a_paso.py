"""Prueba real de la red paso a paso: ARP y ping de máquinas de verdad, detenidos y soltados uno a uno.
Instancia: RAM=3072 pruebas/instancia.sh nueva $INSTANCIA $PUERTO, con PUPITRE_MODO=solo."""
import contextlib, http.cookiejar, json, os, pathlib, secrets, sqlite3, sys, time, urllib.error, urllib.request
INST, PUERTO = os.environ.get("INSTANCIA", "pasoapaso"), os.environ.get("PUERTO", "8099")
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos = Motor("vdi" + INST), 0

def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)

class Cliente:
    def __init__(self):
        self.o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def __call__(self, metodo, ruta, cuerpo=None):
        r = urllib.request.Request(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"}, data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with self.o.open(r, timeout=30) as x: return x.status, json.loads(x.read() or b"{}")
        except urllib.error.HTTPError as err: return err.code, json.loads(err.read())
    def bien(self, *a):
        s, d = self(*a)
        if s >= 300: raise RuntimeError(f"{a}: {s} {d}")
        return d

def entrar(usuario, temporal):
    c, nueva = Cliente(), secrets.token_urlsafe(12)
    c.bien("POST", "entrar", dict(usuario=usuario, clave=temporal)); c.bien("POST", "clave", dict(actual=temporal, nueva=nueva))
    return c
def bd(sql, *a):
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db:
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
ping = lambda ip: f"ping -c2 -W1 {ip} >/dev/null 2>&1 && echo si || echo no"

adm = Cliente()
CLAVE = secrets.token_urlsafe(14)
adm.bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), usuario="jefa", nombre="Jefa de estudios", clave=CLAVE))
P = dict(plantilla="debian13xfce", ram=1024, cpu=2, red="aislada", encender=False)
claves = {p["usuario"]: p["clave"] for p in adm.bien("POST", "clase", dict(P, grupo="SMR 2", nombres=["Ana Gil", "Eva Paz"]))["personas"]}
d = adm.bien("POST", "personas", dict(usuario="marta", nombre="Marta Roca", grupo="", rol="docente"))
with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db, db: db.execute("INSERT INTO docencia VALUES(?,'SMR 2')", (d["id"],))
doc, ana = entrar("marta", d["clave"]), entrar("ana.gil", claves["ana.gil"])
for e in bd("SELECT id FROM escritorios"): esperar(e["id"], "apagado")
A, B = (x["id"] for x in bd("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno ORDER BY p.nombre"))
red = doc.bien("POST", "redes", dict(nombre="Paso a paso", grupo="SMR 2", rango="192.168.10.0/24"))["id"]
doc.bien("POST", f"redes/{red}/conectar", dict(escritorios=[A, B]))
for i in (A, B): doc.bien("POST", f"escritorios/{i}/encender")
a, b = (esperar(i, "listo") for i in (A, B)); time.sleep(5)
ip = lambda e: (vm(e, "ip -4 -o addr | awk '/192.168.10/{print $4}'") or "").split("/")[0]
ia, ib = ip(a), ip(b)
ok("direcciones automáticas", bool(ia and ib), (ia, ib))
ok("se ven antes de cortar", vm(a, ping(ib)) == "si")

def paso(accion="", cod=200, **mas):
    s, d = doc("POST", f"red-viva/{red}/paso", dict(accion=accion, **mas))
    if s != cod: raise RuntimeError(f"{accion}: {s} {d}")
    return d
def estado(cumple, s=15):
    fin = time.time() + s
    while True:
        e = paso().get("estado")
        if e and cumple(e): return e
        if time.time() > fin: return e
        time.sleep(0.4)
def fondo(e, orden):
    m.orden(e["uuid"], "/bin/bash", ["-c", f"setsid sh -c '{orden}' >/dev/null 2>&1 &"])
def seguir(n=30):
    """Pulsa «Siguiente» y devuelve lo que se ha ido viendo."""
    vistos = []
    for _ in range(n):
        e = estado(lambda x: x["cola"] > 0, 6)
        if not e or not e["cola"]: break
        p = next(x for x in e["pasos"] if x["n"] == e["actual"])
        vistos.append((p["de"], p["a"], p["tipo"], p["titulo"]))
        paso("siguiente", n=p["n"])
    return vistos

# ARP y ping de una máquina a la otra, sin caché
vm(a, "ip neigh flush all")
paso("empezar", modo="paso", tipos=["arp", "icmp"], entre=[A, B])
estado(lambda x: x["detener"])
fondo(a, f"ping -c5 -i2 -W20 {ib} > /tmp/ping.txt")
vistos = seguir(14)
ok("se ven la pregunta ARP, la respuesta y el ping en los dos sentidos",
   any(v[:3] == (A, "todos", "arp") for v in vistos) and any(v[:3] == (B, A, "arp") for v in vistos)
   and any(v[:3] == (A, B, "icmp") for v in vistos) and any(v[:3] == (B, A, "icmp") for v in vistos), vistos)
ok("el ping acaba recibiendo respuestas", "bytes from" in (vm(a, "sleep 3; cat /tmp/ping.txt") or ""), vm(a, "cat /tmp/ping.txt"))
paso("salir")
ok("al salir va como siempre", vm(a, ping(ib)) == "si")

# Cuánto aguantan las máquinas: con la respuesta retenida
for espera in (5, 30, 90):
    vm(a, "ip neigh flush all; rm -f /tmp/ping.txt")
    paso("empezar", modo="paso", tipos=["arp"])
    estado(lambda x: x["detener"])
    fondo(a, f"ping -c3 -i1 -W{espera + 10} {ib} > /tmp/ping.txt")
    fin = time.time() + espera
    while time.time() < fin: paso(); time.sleep(1)
    paso("salir"); time.sleep(5)
    print("   esperando", espera, "s:", vm(a, "cat /tmp/ping.txt; ip neigh"), flush=True)

# DHCP: al volver a conectar la tarjeta se pide otra vez la dirección
paso("empezar", modo="paso", tipos=["dhcp"])
estado(lambda x: x["detener"])
fondo(a, 'n=$(ip -o -4 addr | grep 192.168.10. | tr -s " " | cut -d" " -f2); ip link set $n down; sleep 1; ip link set $n up')
vistos = seguir(20)
ok("se ve DHCP", any(v[2] == "dhcp" for v in vistos), vistos)
paso("salir")
for _ in range(40):
    if "192.168.10." in (vm(a, "ip -o -4 addr") or ""): break
    time.sleep(2)
ok("y vuelve a tener dirección", "192.168.10." in (vm(a, "ip -o -4 addr") or ""), vm(a, "ip -o -4 addr"))

# El comienzo de una conexión TCP
paso("empezar", modo="paso", tipos=["tcp"])
estado(lambda x: x["detener"])
m.orden(b["uuid"], "/bin/bash", ["-c", "cd /tmp; setsid python3 -m http.server 80 >/dev/null 2>&1 &"]); time.sleep(2)
fondo(a, rf"""timeout 60 python3 -c "import urllib.request as u; print(u.urlopen(\"http://{ib}/\", timeout=50).status)" > /tmp/web.txt""")
vistos = seguir(20)
ok("se ve el saludo TCP", any("paso 1" in v[3] for v in vistos) and any("paso 2" in v[3] for v in vistos), vistos)

# Abandono y reinicio
paso("salir")
paso("empezar", modo="paso", tipos=["icmp"])
estado(lambda x: x["detener"])
time.sleep(9)
ok("si nadie mira, en segundos todo sigue", vm(a, ping(ib)) == "si")
paso("empezar", modo="paso", tipos=["icmp"])
estado(lambda x: x["detener"])
os.system(f"systemctl --user restart vdi-{INST}"); time.sleep(5)
ok("tras reiniciar el portal no queda nada detenido", vm(a, ping(ib)) == "si")

# Grabar no detiene
paso("empezar", modo="grabar", tipos=["arp", "icmp"])
estado(lambda x: x["grabando"])
ok("grabando, el ping va normal", vm(a, "ip neigh flush all; " + ping(ib)) == "si")
e = estado(lambda x: len(x["pasos"]) >= 4)
ok("y queda apuntado", e and len(e["pasos"]) >= 4 and not e["cola"], e and [x["titulo"] for x in e["pasos"]])
paso("salir")

for i in (A, B): doc("POST", f"escritorios/{i}/forzar")
print("Fallos:", malos)
sys.exit(1 if malos else 0)
