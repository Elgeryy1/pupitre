"""Prueba real de la red viva: cortar y conectar el cable y contar el tráfico entre máquinas de verdad.
Instancia: RAM=3072 pruebas/instancia.sh nueva $INSTANCIA $PUERTO, con PUPITRE_MODO=solo."""
import contextlib, http.cookiejar, json, os, pathlib, secrets, sqlite3, sys, time, urllib.error, urllib.request
INST, PUERTO = os.environ.get("INSTANCIA", "redviva"), os.environ.get("PUERTO", "8098")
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
red = doc.bien("POST", "redes", dict(nombre="Red viva", grupo="SMR 2", rango="192.168.10.0/24"))["id"]
doc.bien("POST", f"redes/{red}/conectar", dict(escritorios=[A, B]))
for i in (A, B): doc.bien("POST", f"escritorios/{i}/encender")
a, b = (esperar(i, "listo") for i in (A, B)); time.sleep(5)
ip = lambda e: (vm(e, "ip -4 -o addr | awk '/192.168.10/{print $4}'") or "").split("/")[0]
ia, ib = ip(a), ip(b)
ok("direcciones automáticas", bool(ia and ib), (ia, ib))
ok("se ven antes de cortar", vm(a, ping(ib)) == "si")

mapa = doc.bien("GET", f"red-viva/{red}")
ok("el mapa dice que están encendidas y unidas", all(n["encendido"] and n["unido"] for n in mapa["nodos"]) and not mapa["prueba"], mapa["nodos"])
ok("el alumnado no ve el mapa de la red del grupo", ana("GET", f"red-viva/{red}")[0] == 403)

trafico = lambda: doc.bien("POST", f"red-viva/{red}/trafico")
trafico()
m.orden(b["uuid"], "/bin/bash", ["-c", "cd /tmp; echo secreto-que-no-debe-salir > index.html; setsid python3 -m http.server 80 >/dev/null 2>&1 &"]); time.sleep(2)
vm(a, f"(for i in $(seq 40); do curl -s -m2 http://{ib}/ >/dev/null; ping -c1 -W1 {ib} >/dev/null; getent hosts nombre-que-no-debe-salir.example >/dev/null; sleep .2; done) >/dev/null 2>&1 &")
vistos, t, textos = set(), {}, ""
for _ in range(8):
    time.sleep(1.5); t = trafico(); textos += json.dumps(t)
    vistos |= {(f["de"], f["a"], f["tipo"], f["puerto"]) for f in t["flujos"]}
ok("sin contenido ni nombres", "secreto-que" not in textos and "nombre-que" not in textos)
ok("cuenta de verdad, sin ejemplos", not t["prueba"], t)
ok("ve la petición web y la respuesta", (A, B, "tcp", 80) in vistos and (B, A, "tcp", 80) in vistos, sorted(vistos))
ok("ve el ping", (A, B, "icmp", 0) in vistos)
ok("la dueña sabe que la miran", any(x["red"] == red for x in ana.bien("GET", "red-viva/avisos")["miran"]))

doc.bien("POST", f"red-viva/{red}/cable", dict(escritorio=B, cortar=True))
ok("cortar el cable corta al momento", vm(a, ping(ib)) == "no")
ok("dentro, la tarjeta sigue con su enlace (el corte es en el conmutador)", "UP" in (vm(b, "ip -br link | grep -v lo") or ""))
os.system(f"systemctl --user restart vdi-{INST}"); time.sleep(5)
ok("el corte sigue tras reiniciar el portal", vm(a, ping(ib)) == "no")
ok("  y está apuntado", [x["escritorio"] for x in bd("SELECT escritorio FROM red_cortes")] == [B])
doc.bien("POST", f"red-viva/{red}/cable", dict(escritorio=B, cortar=False)); time.sleep(1)
ok("conectarlo lo devuelve", vm(a, ping(ib)) == "si")

for i in (A, B): doc("POST", f"escritorios/{i}/forzar")
print("Fallos:", malos)
sys.exit(1 if malos else 0)
