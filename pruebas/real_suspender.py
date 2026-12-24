"""Suspender con máquinas de verdad y navegador a 1280 y 390 px: lo abierto sigue ahí, la hora queda bien, y lo que puede salir mal
(memoria estropeada, disco cambiado, portal o libvirt cortados a mitad) no pierde nada sin avisar.
Antes: RAM=8192 bash pruebas/instancia.sh nueva suspender 8089. Necesita «sudo -n»: estropea archivos y corta libvirt."""
import json, os, pathlib, secrets, sqlite3, subprocess, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "suspender"), os.environ.get("PUERTO", "8089")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, os.environ.get("CLAVE") or secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def sh(*orden): return subprocess.run(orden, capture_output=True, text=True).stdout.strip()


def vm(uuid, orden, s=30):
    try:
        r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    except Exception:
        return None
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    for intento in range(20):
        db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
        try:
            return [dict(f) for f in db.execute(sql, a)]
        except sqlite3.OperationalError as e:      # el portal está escribiendo su diario
            if intento == 19: raise
            print("     base:", e, flush=True); time.sleep(.5)
        finally:
            db.close()


def espera(f, s=60):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.3)
    return f()


def escritorio(i): return filas("SELECT * FROM escritorios WHERE id=?", i)[0]
def en(i, estado, s=180): return espera(lambda: escritorio(i)["estado"] == estado, s)
def guardadas(): return [v for v in sh("sudo", "-n", "ls", "/var/lib/libvirt/images/vdi").split() if v.startswith(f"vdi{INST}-") and v.endswith(".save")]
def ruta(): return "/var/lib/libvirt/images/vdi/" + guardadas()[0]
def encendida(e): return f"vdi{INST}-{e['id']}-" in sh("virsh", "-c", "qemu:///system", "list", "--name")


ABRIR = ("echo marca > /run/marca; u='runuser -u alumno -- env DISPLAY=:0 setsid'; $u firefox-esr about:support >/dev/null 2>&1 & $u libreoffice --writer >/dev/null 2>&1 & "
         "setsid sleep 100000 >/dev/null 2>&1 & echo $!")
ABIERTOS = "pgrep -o firefox-esr; pgrep -o soffice.bin; pgrep -xf 'sleep 100000'; cat /run/marca"

with sync_playwright() as pw:
    nav = pw.chromium.launch(args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    errores = []

    def persona(ancho=1280, galletas=None):
        p = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES").new_page(); p.set_default_timeout(30000)
        p.on("pageerror", lambda e: errores.append(str(e)))
        if galletas: p.context.add_cookies(galletas); p.goto(URL)
        return p

    def foto(p, n): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png")
    def pide(p, ruta, d=None, metodo=None): return p.evaluate("([r, d, m]) => fetch('/api/' + r, d || m ? { method: m || 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d || {}) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d, metodo])
    def sobra(p): return p.evaluate("() => document.documentElement.scrollWidth - innerWidth")
    def tarjeta(p, nombre): return p.locator("article.tarjeta", has=p.locator("h3", has_text=nombre))
    def menu(p, nombre, opcion):
        t = tarjeta(p, nombre); t.locator("details.menu:not(.otras) summary").click(); t.get_by_role("button", name=opcion, exact=True).click()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    s, r = pide(a, "escritorios", {"nombre": "Trabajo", "plantilla": "debian13xfce", "ram": 2048, "cpu": 2, "red": "internet", "encender": True}); ok("se crea el escritorio", s == 201, (s, r)); i = r["id"]
    ok("queda listo", en(i, "listo")); e = escritorio(i)
    espera(lambda: vm(e["uuid"], "pgrep xfce4-session"), 90)
    vm(e["uuid"], ABRIR); time.sleep(40)
    antes = vm(e["uuid"], ABIERTOS); ok("hay navegador, documento y un proceso abiertos", antes and len(antes.split()) == 4, repr(antes))
    galletas = a.context.cookies()
    nonlocal_antes = [antes]

    def suspender(p, donde=""):
        nonlocal_antes[0] = vm(e["uuid"], ABIERTOS)
        t = time.time(); menu(p, "Trabajo", "Suspender"); q = p.get_by_role("dialog")
        expect(q).to_contain_text("Ocupa hasta 3 GB"); foto(p, f"01-preguntar{donde}"); ok(f"{donde}: el diálogo cabe", sobra(p) <= 0, sobra(p))
        t = time.time(); q.get_by_role("button", name="Suspender").click()
        bien = en(i, "suspendido", 300); dura = time.time() - t
        ok(f"queda suspendido ({dura:.1f} s)", bien, escritorio(i)["aviso"])
        peso = int(sh("sudo", "-n", "stat", "-c", "%s", ruta()) or 0)
        ok(f"su memoria está en el almacén ({peso / 2**20:.0f} MiB) y la máquina no", peso > 100 << 20 and not encendida(e), peso)

    def reanudar(p, donde=""):
        t = time.time(); tarjeta(p, "Trabajo").get_by_role("button", name="Reanudar").click()
        bien = en(i, "listo", 180); dura = time.time() - t
        ok(f"{donde}: se reanuda ({dura:.1f} s)", bien, escritorio(i)["aviso"])

    for ancho in (1280, 390):
        p = persona(ancho, galletas); suspender(p, str(ancho))
        expect(tarjeta(p, "Trabajo").locator(".chapa", has_text="Suspendido")).to_be_visible(); foto(p, f"02-suspendido-{ancho}"); ok(f"{ancho}: nada se sale", sobra(p) <= 0, sobra(p))
        s, r = pide(p, f"escritorios/{i}/restaurar", metodo="POST"); ok("no se puede restaurar suspendido", s == 409 and "suspendido" in r["error"], (s, r))
        time.sleep(30)
        reanudar(p, str(ancho))
        antes = nonlocal_antes[0]; despues = espera(lambda: vm(e["uuid"], ABIERTOS), 30)
        ok("lo abierto sigue, con los mismos procesos", despues == antes, (antes, despues, vm(e["uuid"], "ps -o pid,lstart,args -C soffice.bin,oosplash")))
        dentro = vm(e["uuid"], "date +%s"); ok("la hora de dentro está bien", dentro and abs(int(dentro) - time.time()) < 5, dentro and int(dentro) - time.time())
        ok("lo guardado se borra", espera(lambda: not guardadas(), 90), guardadas())
        foto(p, f"03-reanudado-{ancho}"); p.context.close()

    # La consola web
    for ancho in (1280, 390):
        s, r = pide(a, f"escritorios/{i}/suspender", metodo="POST"); ok("se suspende por la API", s == 200 and en(i, "suspendido", 300), (s, r))
        p = persona(ancho, galletas); p.goto(f"{URL}/consola?id={i}"); expect(p.locator("#corte-titulo")).to_have_text("El escritorio está suspendido"); foto(p, f"04-consola-{ancho}")
        p.locator("#corte-boton").click(); expect(p.locator("#estado")).to_have_text("Conectado", timeout=60000); ok(f"{ancho}: desde la consola se reanuda y conecta", True); p.context.close()
        en(i, "listo")

    # Descartar
    p = persona(390, galletas); suspender(p, "descartar"); menu(p, "Trabajo", "Descartar lo abierto")
    expect(p.get_by_role("dialog")).to_contain_text("Se pierde lo que quedó abierto"); foto(p, "05-descartar-390"); p.get_by_role("dialog").get_by_role("button", name="Descartar").click()
    ok("queda parado y sin memoria guardada", en(i, "apagado") and espera(lambda: not guardadas(), 90), guardadas()); p.context.close()
    pide(a, f"escritorios/{i}/encender", metodo="POST"); en(i, "listo"); espera(lambda: vm(e["uuid"], "echo"), 60)

    def pausado():
        s, r = pide(a, f"escritorios/{i}/suspender", metodo="POST")
        if s != 200 or not en(i, "suspendido", 300): ok("se suspende", False, (s, r, escritorio(i)["aviso"]))

    def arrancar(): pide(a, f"escritorios/{i}/encender", metodo="POST")

    # Una memoria estropeada no se carga ni se borra sola
    pausado(); sh("sudo", "-n", "dd", "if=/dev/urandom", "of=" + ruta(), "bs=1M", "seek=20", "count=2", "conv=notrunc"); arrancar()
    ok("con la memoria estropeada se queda suspendido y lo dice", espera(lambda: escritorio(i)["estado"] == "suspendido" and "No se ha podido recuperar" in escritorio(i)["aviso"], 60), escritorio(i)["aviso"])
    ok("y no la borra", len(guardadas()) == 1 and not encendida(e), guardadas())
    for ancho in (1280, 390):
        p = persona(ancho, galletas); expect(tarjeta(p, "Trabajo").get_by_role("button", name="Arrancar normal")).to_be_visible(); foto(p, f"06-fallo-{ancho}"); ok(f"{ancho}: el aviso cabe", sobra(p) <= 0, sobra(p)); p.context.close()
    p = persona(1280, galletas); tarjeta(p, "Trabajo").get_by_role("button", name="Arrancar normal").click(); p.get_by_role("dialog").get_by_role("button", name="Descartar e iniciar").click()
    ok("«Arrancar normal» inicia de cero y borra lo guardado", en(i, "listo") and espera(lambda: not guardadas(), 90) and espera(lambda: vm(e["uuid"], "test -e /run/marca || echo de-cero") == "de-cero", 60), guardadas()); p.context.close()

    # Un disco cambiado por fuera
    espera(lambda: vm(e["uuid"], "echo"), 60); pausado(); sh("sudo", "-n", "touch", "/var/lib/libvirt/images/vdi/" + escritorio(i)["volumen"]); arrancar()
    ok("con el disco cambiado no se carga", espera(lambda: "disco ha cambiado" in escritorio(i)["aviso"], 60) and not encendida(e) and len(guardadas()) == 1, escritorio(i)["aviso"])
    pide(a, f"escritorios/{i}/descartar", metodo="POST"); arrancar(); en(i, "listo"); espera(lambda: vm(e["uuid"], "echo"), 60)

    # El portal muere a mitad de guardar
    vm(e["uuid"], "echo marca > /run/marca; head -c 600M /dev/urandom > /dev/shm/peso", 60)
    pid = sh("systemctl", "--user", "show", f"vdi-{INST}", "-p", "MainPID", "--value")
    entorno = dict(x.split("=", 1) for x in pathlib.Path(f"/proc/{pid}/environ").read_text().split("\0") if "=" in x); carpeta = os.readlink(f"/proc/{pid}/cwd")
    orden = [x for x in pathlib.Path(f"/proc/{pid}/cmdline").read_text().split("\0") if x]
    pide(a, f"escritorios/{i}/suspender", metodo="POST"); time.sleep(1.5)
    ok("a mitad, se está suspendiendo", escritorio(i)["estado"] == "suspendiendo", escritorio(i)["estado"])
    os.kill(int(pid), 9); time.sleep(1)
    registro = open(FOTOS / "portal.log", "w"); portal = subprocess.Popen(orden, cwd=carpeta, env=entorno, stdout=registro, stderr=registro)
    try:
        ok("al volver, termina de guardarse", en(i, "suspendido", 300), (escritorio(i)["estado"], escritorio(i)["aviso"]))
        a.goto(URL); arrancar(); ok("y se recupera con lo que había", en(i, "listo") and espera(lambda: vm(e["uuid"], "cat /run/marca") == "marca", 30), escritorio(i)["aviso"])
        espera(lambda: not guardadas(), 90)

        # libvirt muere a mitad de guardar: la máquina sigue y el archivo a medias se borra
        pide(a, f"escritorios/{i}/suspender", metodo="POST"); time.sleep(1.5)
        sh("sudo", "-n", "systemctl", "kill", "-s", "KILL", "virtqemud.service", "libvirtd.service")
        ok("sigue en marcha y lo dice", espera(lambda: escritorio(i)["estado"] == "listo" and "suspend" in escritorio(i)["aviso"], 120), (escritorio(i)["estado"], escritorio(i)["aviso"]))
        ok("sin archivo a medias", espera(lambda: not guardadas(), 150), guardadas())
        ok("y lo de dentro intacto", espera(lambda: vm(e["uuid"], "cat /run/marca") == "marca", 60))

        # Temporal: no se ofrece, y dice por qué
        s, r = pide(a, "escritorios", {"nombre": "Suelto", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet", "temporal": True, "encender": True}); t = r["id"]; en(t, "listo")
        for ancho in (1280, 390):
            p = persona(ancho, galletas); menu(p, "Suelto", "Suspender"); expect(p.get_by_role("dialog")).to_contain_text("usar y tirar"); foto(p, f"07-no-se-puede-{ancho}"); ok(f"{ancho}: dice por qué no", True); p.context.close()
        pide(a, f"escritorios/{t}", metodo="DELETE")

        # Eliminar uno suspendido se lleva su memoria
        pausado(); s, r = pide(a, f"escritorios/{i}", metodo="DELETE"); ok("se elimina suspendido", s == 200, (s, r))
        ok("sin restos", espera(lambda: not guardadas() and not filas("SELECT 1 FROM suspendidos"), 120), (guardadas(), filas("SELECT * FROM suspendidos")))
    finally:
        portal.terminate(); portal.wait(20)
    ok("sin errores de JavaScript", not errores, errores)
    nav.close()

print("FALLOS", malos)
sys.exit(bool(malos))
