"""Prueba real del aviso de apagado dentro del escritorio, con el portal en Rust de depuración y libvirt de verdad. Unos 12 minutos.
Uso: VDI_PRUEBA_PORTAL=…/rust/target/debug/pupitre bash pruebas/instancia.sh nueva apagon 8153; <entorno del portal>/bin/python pruebas/real_aviso_apagado.py
Comprueba que llegan dos avisos (al saberse la hora y a los 2 minutos), que la parada no se retrasa y que sin agente se para igual.
A mano, y esta prueba no lo mira: con la sesión gráfica abierta por SPICE o por Escritorio remoto, que la notificación se VEA. Y lo mismo en un Windows."""
import http.client, json, os, pathlib, secrets, sqlite3, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor

INST, PUERTO = os.environ.get("INSTANCIA", "apagon"), int(os.environ.get("PUERTO", "8153"))
DATOS = pathlib.Path.home() / "vdi/instancias" / INST
m = Motor("vdi" + INST); malos, GALLETA, T0 = 0, "", time.time()


def ok(que, v, dato=""):
    global malos
    malos += not v
    print(f"{time.time() - T0:6.0f} s", "OK   " if v else "FALLO", que, "" if v else dato, flush=True)


def bien(metodo, ruta, cuerpo=None):
    global GALLETA
    c = http.client.HTTPConnection("127.0.0.1", PUERTO, timeout=120)
    c.request(metodo, "/api/" + ruta, json.dumps(cuerpo or {}) if metodo == "POST" else None,
              {"Origin": f"http://127.0.0.1:{PUERTO}", "Cookie": GALLETA, "Content-Type": "application/json"})
    r = c.getresponse(); d = r.read()
    if g := r.getheader("Set-Cookie"): GALLETA = g.split(";")[0]
    if r.status >= 300: raise SystemExit(f"{metodo} {ruta}: {r.status} {d}")
    return json.loads(d)


def base(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); f = db.execute(sql, a).fetchone(); db.commit(); db.close()
    return f


def estado(i): return base("SELECT estado FROM escritorios WHERE id=?", i)[0]


def dentro(i, orden):
    try: r = m.orden(base("SELECT uuid FROM escritorios WHERE id=?", i)[0], "/bin/sh", ["-c", orden], 20)
    except Exception: return None
    return r[1].decode(errors="replace").strip() if r else None


def espera(que, plazo, mira):
    fin = time.time() + plazo
    while time.time() < fin:
        if x := mira(): return x
        time.sleep(1)
    ok(que, False, "no ha pasado a tiempo"); raise SystemExit(1)


# En el invitado, delante de las órdenes de verdad: apuntan lo que les llega y luego las llaman.
APUNTA = r"""mkdir -p /usr/local/bin
for n in wall notify-send; do
printf '#!/bin/sh\nif [ %s = wall ]; then t=$(cat); echo "wall|$(date +%%s)|$(echo $t)" >>/tmp/avisos; echo "$t" | /usr/bin/wall; else echo "nota|$(date +%%s)|$*" >>/tmp/avisos; /usr/bin/notify-send "$@"; fi\n' $n >/usr/local/bin/$n
chmod 755 /usr/local/bin/$n; done; : >/tmp/avisos; chmod 666 /tmp/avisos; echo puesto"""


def preparar(nombre):
    i = bien("POST", "escritorios", dict(nombre=nombre, plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True))["id"]
    espera(f"{nombre} se inicia", 300, lambda: estado(i) == "listo")
    espera(f"el agente de {nombre} contesta", 120, lambda: dentro(i, "echo si") == "si")
    ok(f"{nombre}: queda la trampa puesta", dentro(i, APUNTA) == "puesto")
    return i


bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=secrets.token_urlsafe(16)))

# Con agente: tiempo máximo de 1 minuto, así que se para 5 minutos después de saberse.
a = preparar("Con agente")
base("UPDATE escritorios SET apagar_tras=1,encendido=? WHERE id=?", time.time() - 60, a)
fin = espera("el portal da la hora", 30, lambda: bien("GET", f"equipos/{a}/aviso")["apaga"])
def avisos(): return [l for l in (dentro(a, "cat /tmp/avisos") or "").splitlines() if "apagar" in l]
espera("llega el primer aviso", 40, avisos); time.sleep(10); primero = avisos()
ok("el primero dice la hora y qué hacer", time.strftime("%H:%M", time.localtime(fin)) in primero[0] and "Guarda tu trabajo" in primero[0], primero)
print("      ", primero[0])
time.sleep(max(0, fin - 180 - time.time()))
ok("entre medias no se repite", len(avisos()) == len(primero), avisos())
time.sleep(max(0, fin - 60 - time.time()))
dos = avisos()
ok("a los 2 minutos llega el segundo, y solo uno", len(dos) == 2 * len(primero) and "2 minutos" in dos[-1], dos)
espera("se para", 180, lambda: estado(a) == "apagado")
ok("la parada no se retrasa", time.time() - fin < 90, f"{time.time() - fin:.0f} s tarde")

# Sin agente: no hay a quién avisar y se para igual.
b = preparar("Sin agente")
dentro(b, "systemd-run --on-active=2 --timer-property=AccuracySec=100ms systemctl stop qemu-guest-agent"); time.sleep(5)
ok("el agente ya no contesta", dentro(b, "echo si") is None)
base("UPDATE escritorios SET apagar_tras=1,encendido=? WHERE id=?", time.time() - 60, b)
fin = espera("el portal da la hora", 30, lambda: bien("GET", f"equipos/{b}/aviso")["apaga"])
espera("se para sin agente", 450, lambda: estado(b) == "apagado")
ok("y sin retraso", time.time() - fin < 120, f"{time.time() - fin:.0f} s tarde")

for i in (a, b): bien("DELETE", f"escritorios/{i}")
print("FALLOS", malos); sys.exit(bool(malos))
