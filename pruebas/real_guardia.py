"""La guardia de verdad, con navegador y máquinas reales: el guion de la panadería, una alumna que arregla las averías y un alumno que no.
Antes: RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva guardia 8143, con el binario de Rust en modo solo. Las claves se generan aquí
y no se muestran. Las averías se ejecutan solo dentro de las máquinas de esa instancia."""
import os, pathlib, secrets, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "guardia"), os.environ.get("PUERTO", "8143")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=30):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def escritorios():
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
    l = {f["usuario"]: dict(f) for f in db.execute("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}
    db.close(); return l


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todos = []

    def persona(ancho=1360):
        p = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES").new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text and not ("/sonido" in x.text and "409" in x.text) else None)
        return p

    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)

    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def espera(f, s=90):
        fin = time.time() + s
        while time.time() < fin:
            if v := f(): return v
            time.sleep(1)
        return f()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c = {}
    for n, u, rol, g in (("Marta Soler", "marta", "docente", ""), ("Ana Gil", "ana", "alumno", "SMX 1A"), ("José Núñez", "jose", "alumno", "SMX 1A")):
        s, c[u] = pide(a, "personas", {"nombre": n, "usuario": u, "rol": rol, "grupo": g}); assert s < 300, c[u]
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.execute("INSERT INTO docencia VALUES(?,?)", (c["marta"]["id"], "SMX 1A")); db.commit(); db.close()
    d = entra("marta", c["marta"]["clave"])

    # Los escritorios: un despliegue con una Debian por persona
    s, r = pide(d, "despliegues", {"nombre": "Guardia SMX", "para": [{"con": "grupo", "valor": "general/SMX 1A"}], "piezas": [{"nombre": "Equipo", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}], "encender": True})
    ok("despliegue creado", s < 300, r)
    ok("los dos escritorios, encendidos", espera(lambda: [e["estado"] for e in escritorios().values()].count("listo") == 2, 180))

    # El guion de ejemplo, desde la interfaz
    d.get_by_role("link", name="Guardia", exact=True).click(); foto(d, "01-vacio")
    d.get_by_role("button", name="Empezar con un ejemplo").click(); d.get_by_role("dialog").get_by_role("button", name="Verlo y guardarlo").first.click()
    q = d.get_by_role("dialog").last; expect(q.locator("fieldset").first).to_be_visible(); foto(d, "02-editor"); q.get_by_role("button", name="Guardar").click()
    d.get_by_role("button", name="Lanzar").click(); q = d.get_by_role("dialog"); q.get_by_label("Duración en minutos").fill("40"); foto(d, "03-lanzar"); q.get_by_role("button", name="Empezar el turno").click()
    expect(d.get_by_text("Lo que va pasando")).to_be_visible(); tid = d.url.split("/")[-1]; esc = escritorios()

    def turno(): return pide(d, f"guardia/turnos/{tid}")[1]
    def verdes(): l = turno()["personas"]; return len(l) == 2 and all(p["montado"] and p["servicios"] and all(s["bien"] for s in p["servicios"]) for p in l)
    ok("la empresa se monta y todo está en verde", espera(verdes, 180), turno()["personas"])
    r = vm(esc["ana"]["uuid"], "python3 -c \"import urllib.request as u; print(u.urlopen('http://127.0.0.1:8081/', timeout=9).read().decode())\" 2>&1")
    ok("las páginas responden dentro", "Hornos La Miga" in (r or ""), r)

    A, J = entra("ana", c["ana"]["clave"]), entra("jose", c["jose"]["clave"])
    for p, u in ((A, "ana"), (J, "jose")):
        p.goto(f"{URL}/consola?id={esc[u]['id']}"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=40000); expect(p.locator(".guardia-pp")).to_be_visible()
    r = A.evaluate("() => [document.querySelector('#pantalla canvas').getBoundingClientRect().right, document.querySelector('.guardia-pp').getBoundingClientRect().left]"); ok("el panel no tapa el escritorio", r[0] <= r[1] + 1, r)
    foto(A, "04-al-lado")

    # Las dos averías, adelantadas
    for suceso in ("web", "noa", "pedidos"):
        d.get_by_role("button", name="Adelantar").first.wait_for(); s, r = pide(d, f"guardia/turnos/{tid}/adelantar", {"suceso": suceso}); ok("adelanta " + suceso, s == 200, r)
    ok("las averías quedan puestas y se ven en rojo", espera(lambda: all(not any(s["bien"] for s in p["servicios"]) for p in turno()["personas"])))
    ok("el alumnado no recibe guiones ni lo que no ha pasado", all(x not in str(pide(A, "guardia/mias")[1]) for x in ("miga-base", "systemctl", "chmod", "Copia de la web")))

    # Ana lo arregla; José contesta que ya está sin tocar nada
    vm(esc["ana"]["uuid"], "systemctl enable --now miga-tienda && chmod 644 /srv/miga/pedidos/index.html && useradd -m noa")
    for asunto in ("No se abre vuestra web", "¡Los pedidos no salen!", "Usuario para Noa"):
        J.locator(".mensaje-gd", has_text=asunto).get_by_role("button", name="Resuelta").click()
    def de(nombre): return next(p for p in turno()["personas"] if p["nombre"] == nombre)
    ok("lo de Ana se comprueba solo", espera(lambda: de("Ana Gil")["resueltas"] == 3, 120), de("Ana Gil"))
    ok("a José se le dice que todavía no", espera(lambda: J.get_by_text("Todavía no está resuelto").count() == 3, 120))
    foto(A, "05-arreglado"); foto(J, "06-negado")

    # Un escritorio parado no cuenta como caída
    pide(d, f"escritorios/{esc['jose']['id']}/apagar", {}); espera(lambda: escritorios()["jose"]["estado"] == "apagado", 120)
    espera(lambda: all(s["bien"] is None for s in de("José Núñez")["servicios"])); antes = de("José Núñez")["servicios"]; time.sleep(40)
    ok("parado, no suma ni caída ni vigilancia", de("José Núñez")["servicios"] == antes, antes)
    pide(d, f"escritorios/{esc['jose']['id']}/encender", {}); espera(lambda: escritorios()["jose"]["estado"] == "listo", 120)

    d.goto(f"{URL}/#guardia/{tid}"); foto(d, "07-turno", full_page=True)
    d.get_by_role("button", name="Terminar").click(); d.get_by_role("dialog").get_by_role("button", name="Terminar").click(); expect(d.get_by_role("button", name="Limpiar")).to_be_visible()
    d.get_by_role("button", name="Ver el parte de Ana Gil").click(); q = d.get_by_role("dialog"); q.get_by_label("Nota, de 0 a 10").fill("9"); foto(d, "08-parte"); q.get_by_role("button", name="Guardar nota").click()
    M = persona(390); M.context.add_cookies(A.context.cookies()); M.goto(f"{URL}/#guardia"); expect(M.get_by_text("Disponibilidad")).to_be_visible(); foto(M, "09-movil", full_page=True)
    ok("en el móvil no desborda", M.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"))
    d.get_by_role("button", name="Limpiar").click(); d.get_by_role("dialog").get_by_role("button", name="Limpiar").click()
    limpio = lambda u: vm(esc[u]["uuid"], "ls /srv/miga /etc/systemd/system/miga-* /var/lib/pupitre-guardia 2>/dev/null | wc -l") == "0"
    ok("limpiar quita todo lo de la empresa", espera(lambda: limpio("ana") and limpio("jose"), 120))

    for p in todos:
        ok("sin errores en el navegador", not p.errores, p.errores[:3])
    nav.close()

print("Fallos:", malos)
sys.exit(1 if malos else 0)
