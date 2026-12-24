"""Capturas de las redes de prácticas con máquinas de verdad y navegador: un ping entre dos máquinas de una alumna llega al
.pcapng, la red no se resiente, los topes se cumplen y la captura se para si entra una máquina ajena.
Antes: cargo build en rust/ y VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva captura 8146
Entorno: el del portal y «playwright». SIN_CAJA=1 si Chromium no puede usar su caja. Si hay tshark y capinfos, también se usan."""
import contextlib, http.cookiejar, json, os, pathlib, secrets, shutil, sqlite3, struct, subprocess, sys, time, urllib.error, urllib.request
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "captura"), os.environ.get("PUERTO", "8146")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from vdi.motor import Motor
m, malos = Motor("vdi" + INST), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


class Cliente:
    def __init__(self):
        self.tarro = http.cookiejar.CookieJar()
        self.o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.tarro))

    def pedir(self, metodo, ruta, cuerpo=None):
        datos = json.dumps(cuerpo or {}).encode() if metodo == "POST" else None
        r = urllib.request.Request(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"}, data=datos)
        try:
            with self.o.open(r, timeout=60) as x: return x.status, x.read()
        except urllib.error.HTTPError as err: return err.code, err.read()

    def __call__(self, metodo, ruta, cuerpo=None):
        s, d = self.pedir(metodo, ruta, cuerpo)
        return s, json.loads(d or b"{}")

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
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db:
        db.row_factory = sqlite3.Row
        r = [dict(f) for f in db.execute(sql, a)]
        db.commit()
        return r


def vm(e, orden, espera=30):
    r = m.orden(e["uuid"], "/bin/bash", ["-c", orden], espera)
    return r[1].decode(errors="replace").strip() if r else None


def esperar(i, estado, s=600):
    t = time.time()
    while time.time() - t < s:
        e = bd("SELECT * FROM escritorios WHERE id=?", i)[0]
        if e["estado"] == estado: return e
        time.sleep(1)
    raise RuntimeError(f"{i} no llega a {estado}: {e}")


def tramas(datos):
    """(trama, comentario) de cada bloque. Falla si el archivo no está bien formado."""
    res, i = [], 0
    while i < len(datos):
        tipo, largo = struct.unpack_from("<II", datos, i)
        assert largo >= 12 and largo % 4 == 0 and struct.unpack_from("<I", datos, i + largo - 4)[0] == largo, i
        if tipo == 6:
            dentro = struct.unpack_from("<I", datos, i + 20)[0]
            j = i + 28 + (dentro + 3 & ~3)
            n = struct.unpack_from("<HH", datos, j)[1] if j < i + largo - 4 else 0
            res.append((datos[i + 28:i + 28 + dentro], datos[j + 4:j + 4 + n].decode() if n else ""))
        i += largo
    return res


def eco(t, tipo): return t[12:14] == b"\x08\x00" and t[23] == 1 and t[14 + (t[14] & 15) * 4] == tipo


def archivo(c, i):
    s, d = c.pedir("GET", f"capturas/{i}/archivo")
    assert s == 200, (s, d)
    return d


def cuantas(datos, programa, orden):
    with open(DATOS / "captura-de-prueba.pcapng", "wb") as f: f.write(datos)
    if not shutil.which(programa):
        print("      sin", programa); return None
    # tshark lleva AppArmor y no lee en cualquier carpeta: a él se le da por la entrada.
    ruta = DATOS / "captura-de-prueba.pcapng"
    with open(ruta, "rb") as f:
        return subprocess.run([programa, *orden, "-" if programa == "tshark" else str(ruta)], stdin=f, capture_output=True, text=True, check=True).stdout


def estado(c, red, i): return next(x for x in c.bien("GET", f"redes/{red}/captura")["capturas"] if x["id"] == i)


adm, CLAVE = Cliente(), secrets.token_urlsafe(14)
adm.bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), usuario="jefa", nombre="Jefa de estudios", clave=CLAVE))
P = dict(plantilla="debian13xfce", ram=1024, cpu=2, red="internet", encender=False)
clase = adm.bien("POST", "clase", dict(P, grupo="SMR 2", nombres=["Ana Gil", "Eva Paz", "Leo Mas"]))["personas"]
claves = {p["usuario"]: p["clave"] for p in clase}
d = adm.bien("POST", "personas", dict(usuario="marta", nombre="Marta Roca", grupo="", rol="docente"))
bd("INSERT INTO docencia VALUES(?,'SMR 2')", d["id"])
doc, ana = entrar("marta", d["clave"]), entrar("ana.gil", claves["ana.gil"])
for e in bd("SELECT id FROM escritorios"): esperar(e["id"], "apagado")
A, B, C = (x["id"] for x in bd("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno ORDER BY p.nombre"))
# Ana necesita dos máquinas: se le pasa la de Eva.
bd("UPDATE escritorios SET dueno=(SELECT dueno FROM escritorios WHERE id=?) WHERE id=?", A, B)
for nombre, i in (("Ana uno", A), ("Ana dos", B)): bd("UPDATE escritorios SET nombre=? WHERE id=?", nombre, i)   # de fábrica se llaman igual
for i in (A, B): doc.bien("POST", f"recursos/escritorio/{i}/redes", dict(redes=[0, "personal"]))
red = bd("SELECT red FROM tarjetas WHERE escritorio=?", A)[0]["red"]
for i in (A, B): ana.bien("POST", f"escritorios/{i}/encender")
a, b = esperar(A, "listo"), esperar(B, "listo")
time.sleep(20)
ips = [vm(e, "ip -4 -o addr | awk '$4 !~ /^(127|10\\.7[67])\\./{split($4,x,\"/\"); print x[1]}' | head -1") for e in (a, b)]
ok("las dos tienen dirección en la red de prácticas", all(ips), ips)
ib = ips[1]
ping = f"ping -c5 -i .2 -W1 {ib} >/dev/null 2>&1 && echo si || echo no"
ok("se ven", vm(a, ping) == "si")

# El recorrido de la alumna
i = ana.bien("POST", f"redes/{red}/captura")["captura"]["id"]
time.sleep(1)
ok("con la captura en marcha siguen viéndose", vm(a, ping) == "si")
vm(a, "timeout 10 python3 -c 'import urllib.request as u; u.urlopen(\"https://deb.debian.org/\", timeout=9).read()' || true")
time.sleep(1); ana.bien("POST", f"capturas/{i}/parar"); time.sleep(1)
datos = archivo(ana, i)
l = tramas(datos)
ok("están las cinco peticiones de eco y sus respuestas", sum(eco(t, 8) for t, _ in l) >= 5 and sum(eco(t, 0) for t, _ in l) >= 5, len(l))
ok("cada trama dice de qué máquina sale", {n for t, n in l if eco(t, 8)} == {a["nombre"]} and {n for t, n in l if eco(t, 0)} == {b["nombre"]}, {n for _, n in l})
ok("nada de la tarjeta de internet", not any(t[12:14] == b"\x08\x00" and t[26:28] in (b"\x0a\x4c", b"\x0a\x4d") for t, _ in l))
r = cuantas(datos, "capinfos", ["-c", "-M"]); ok("capinfos lo abre", r is None or int(r.split()[-1]) == len(l), r)
r = cuantas(datos, "tshark", ["-Y", "icmp.type==8", "-r"]); ok("tshark ve los ping", r is None or len(r.splitlines()) >= 5, r)
s, _ = doc.pedir("GET", f"capturas/{i}/archivo"); ok("quien da clase no descarga la de la alumna", s == 404, s)

# La red no se resiente y el tope de tamaño se cumple
vm(b, "cd /tmp; dd if=/dev/urandom of=g bs=1M count=60 2>/dev/null; sha256sum g | cut -c1-64 > h; setsid python3 -m http.server 8000 >/dev/null 2>&1 &", 60)
time.sleep(3)
suma = vm(b, "cat /tmp/h")
bajar = f"""timeout 120 python3 -c 'import time, urllib.request as u; t = time.time(); print(u.urlretrieve("http://{ib}:8000/g", "/tmp/g") and int(60e6 / (time.time() - t)))'; sha256sum /tmp/g | cut -c1-64"""
antes = vm(a, bajar, 150).split()
i = ana.bien("POST", f"redes/{red}/captura")["captura"]["id"]
durante = vm(a, bajar, 150).split()
time.sleep(6)
c = estado(ana, red, i)
ok("la copia llega entera mientras se captura", durante[1] == suma and antes[1] == suma, (antes, durante, suma))
ok("sin frenarla a la mitad", float(durante[0]) > float(antes[0]) * .5, (antes[0], durante[0]))
ok("se para sola al llegar a 20 MB y lo dice", c["acabada"] and c["motivo"] == "Se ha llegado al tamaño máximo.", c)
ok("el archivo respeta el tope y se abre", len(tramas(archivo(ana, i))) > 1000 and len(archivo(ana, i)) <= 20 << 20, c)
print("      tramas", c["tramas"], "perdidas en la captura", c["perdidas"], "velocidad sin y con", antes[0], durante[0])

# La web, a lo ancho y a 390 px en oscuro
with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    errores = []
    for ancho, tema in ((1360, "light"), (390, "dark")):
        ctx = nav.new_context(viewport={"width": ancho, "height": 844}, locale="es-ES", color_scheme=tema, accept_downloads=True)
        ctx.add_cookies(ana.galletas())
        p = ctx.new_page(); p.set_default_timeout(30000); p.on("pageerror", lambda e: errores.append(str(e)))
        p.goto(URL)
        p.locator("summary[aria-label='Más opciones']").first.click()
        p.get_by_role("button", name="Capturar tráfico de «Red personal»").click()
        q = p.get_by_role("dialog")
        q.get_by_role("button", name="Capturar", exact=True).click()
        expect(q.locator("p[role=status]")).to_contain_text("Capturando")
        vm(a, ping)
        expect(p.get_by_text("Se está capturando el tráfico de esta red")).to_be_visible()
        expect(q.get_by_role("cell", name="ICMP").first).to_be_visible()
        q.get_by_label("Protocolo").select_option("icmp")
        expect(q.get_by_role("cell", name="ARP")).to_have_count(0)
        p.screenshot(path=FOTOS / f"capturando-{ancho}.png")
        q.get_by_role("button", name="Parar").press("Enter")
        with p.expect_download() as bajada:
            q.get_by_role("button", name="Descargar").first.click()
        ok(f"se descarga desde la web a {ancho} px", bajada.value.suggested_filename.endswith(".pcapng") and tramas(pathlib.Path(bajada.value.path()).read_bytes()))
        ok(f"sin barra horizontal a {ancho} px", p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        p.screenshot(path=FOTOS / f"parada-{ancho}.png")
        q.get_by_role("button", name="Cerrar", exact=True).click()
        ctx.close()
    ok("sin errores de JavaScript", not errores, errores[:3]); nav.close()

# Entra la máquina de otra persona, con la red de quien da clase
grupo = doc.bien("POST", "redes", dict(nombre="Pareja", grupo="SMR 2"))["id"]
doc.bien("POST", f"redes/{grupo}/conectar", dict(escritorios=[A, B]))
i = ana.bien("POST", f"redes/{grupo}/captura")["captura"]["id"]
doc.bien("POST", f"redes/{grupo}/conectar", dict(escritorios=[C]))
c = estado(ana, grupo, i)
ok("la captura de la alumna se para sola", c["motivo"] == "Ha entrado en la red una máquina de otra persona.", c)
s, x = ana("POST", f"redes/{grupo}/captura"); ok("y no puede empezar otra", s == 403, (s, x))

# Al reiniciar no queda nada
subprocess.run(["systemctl", "--user", "restart", f"vdi-{INST}"]); time.sleep(5)
ok("tras reiniciar el portal no queda ninguna captura", not ana.bien("GET", f"redes/{red}/captura")["capturas"] and not list((DATOS / "tramas").iterdir()))
ok("y la red sigue", vm(a, ping) == "si")
print("FALLOS", malos); sys.exit(bool(malos))
