"""«Hora punta» de verdad: un escritorio con una web que se satura, con navegador y máquinas reales.
Antes: VDI_PUERTOS_WEB=8290-8299 RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva horapunta 8142, y en ese portal el ejemplo de «Prácticas» guardado
(para tener la plantilla debian13xfce). Las claves se generan aquí y no se muestran."""
import os, pathlib, secrets, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "horapunta"), os.environ.get("PUERTO", "8142")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=60):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
    return [dict(f) for f in db.execute(sql, a)]


# Una web que gasta 40 ms de procesador por visita y atiende de una en una por procesador: con poca gente va bien y con mucha no.
# El puerto 8081 redirige fuera: no se debe seguir.
WEB = r"""
import http.server, threading, time, os
turno = threading.BoundedSemaphore(os.cpu_count())
class W(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        with turno:
            fin = time.thread_time() + .04
            while time.thread_time() < fin: pass
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
class F(W):
    def do_GET(self):
        self.send_response(302); self.send_header("Location", "http://192.0.2.1/"); self.send_header("Content-Length", "0"); self.end_headers()
class S(http.server.ThreadingHTTPServer): request_queue_size = 128
threading.Thread(target=S(("0.0.0.0", 8080), F).serve_forever, daemon=True).start()
S(("0.0.0.0", 8000), W).serve_forever()
"""

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todos = []

    def persona(ancho=1360):
        p = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES").new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p

    def foto(p, n): p.wait_for_timeout(400); p.screenshot(path=FOTOS / f"{n}.png")

    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def entra(usuario, temporal, ancho=1360):
        p = persona(ancho); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def espera(f, s=60):
        fin = time.time() + s
        while time.time() < fin:
            if v := f(): return v
            time.sleep(.3)
        return f()

    def acaba(p, e, s=120):
        espera(lambda: pide(p, "hora-punta/" + e)[1]["en_curso"] is None, s)
        return pide(p, "hora-punta/" + e)[1]["pruebas"][0]

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    s, ana = pide(a, "personas", {"nombre": "Ana Gil", "usuario": "ana", "rol": "alumno", "grupo": "SMX 1A"}); assert s < 300, ana
    # Sin esto el escritorio no tiene la tarjeta por la que se entra, y se dice.
    s, r = pide(a, "escritorios", {"nombre": "Sin entrada", "plantilla": "debian13xfce", "dueno": 1, "cpu": 1, "ram": 1024, "red": "aislada", "encender": True}); assert s < 300, r
    x = espera(lambda: (filas("SELECT * FROM escritorios WHERE nombre='Sin entrada' AND estado='listo'") or [None])[0], 300)
    s, r = pide(a, "hora-punta/" + x["id"], {"nivel": "tranquilo", "puerto": 8000}); ok("sin las entradas activadas se dice qué activar", s == 409 and "Ver las webs" in r["error"], (s, r))
    pide(a, f"escritorios/{x['id']}/apagar", {})
    s, r = pide(a, "ajustes/entradas", {"web": True}); assert s < 300, r
    s, r = pide(a, "escritorios", {"nombre": "Mi web", "plantilla": "debian13xfce", "dueno": ana["id"], "cpu": 1, "ram": 1024, "red": "internet", "encender": True}); assert s < 300, r
    e = espera(lambda: (filas("SELECT * FROM escritorios WHERE dueno=? AND estado='listo'", ana["id"]) or [None])[0], 300); assert e, "no se ha creado el escritorio"
    assert espera(lambda: vm(e["uuid"], "echo si") == "si", 300), "el agente no contesta"
    d = entra("ana", ana["clave"], 390)

    # Sin web todavía: dice qué mirar
    s, r = pide(d, "hora-punta/" + e["id"], {"nivel": "tranquilo", "puerto": 8000}); ok("se lanza sin servicio", s == 200, r)
    r = acaba(d, e["id"]); ok("sin web se dice qué mirar", r["aguanta"] == 0 and "cortafuegos" in r["resumen"], r["resumen"])

    vm(e["uuid"], "cat > /root/web.py <<'FIN'\n" + WEB + "\nFIN\nsystemd-run --unit=web python3 /root/web.py; sleep 2; systemctl is-active web")
    ok("la web está en marcha", vm(e["uuid"], "systemctl is-active web") == "active")

    # Desde la pantalla, a 390 px y en oscuro
    d.reload(); d.evaluate("document.documentElement.dataset.tema = 'oscuro'")
    d.locator("summary[aria-label='Más opciones']").first.click(); d.get_by_role("button", name="Hora punta").click()
    q = d.get_by_role("dialog"); time.sleep(31); q.get_by_label("Prueba").select_option("punta"); q.get_by_role("button", name="Empezar").click()
    expect(q.get_by_role("button", name="Parar la prueba")).to_be_visible(); time.sleep(20); foto(d, "01-en-directo")
    r = acaba(d, e["id"]); time.sleep(2); foto(d, "02-resultado")
    ok("la prueba fuerte termina", r["fin"] == "completa", (r["fin"], r["aviso"]))
    ok("encuentra dónde empieza a ir mal o aguanta el tope", r["aguanta"] is not None, r["resumen"])
    cpu = [x["cpu"] for x in r["serie"] if x["cpu"] is not None]; ram = [x["ram"] for x in r["serie"] if x["ram"] is not None]
    ok("procesador del escritorio de verdad", cpu and max(cpu) > 60, cpu[-10:])
    ok("memoria del escritorio de verdad", ram and 0 < max(ram) <= 100, ram[-5:])
    ok("no se sale de 390 px", d.evaluate("document.querySelector('dialog[open]').scrollWidth <= innerWidth"))

    # Redirección: no se sigue
    time.sleep(31); pide(d, "hora-punta/" + e["id"], {"nivel": "tranquilo", "puerto": 8080}); r = acaba(d, e["id"])
    ok("la redirección se cuenta y no se sigue", r["totales"]["redirigidas"] > 0 and r["totales"]["bien"] == 0, r["totales"])

    # Parar
    time.sleep(31); pide(d, "hora-punta/" + e["id"], {"nivel": "punta", "puerto": 8000}); time.sleep(8)
    t = time.time(); pide(d, f"hora-punta/{e['id']}/parar", {}); r = acaba(d, e["id"], 10); ok("parar para de verdad", r["fin"] == "parada" and time.time() - t < 3, time.time() - t)

    # Apagar a mitad
    time.sleep(31); pide(d, "hora-punta/" + e["id"], {"nivel": "punta", "puerto": 8000}); time.sleep(8)
    pide(a, f"escritorios/{e['id']}/forzar", {}); r = acaba(a, e["id"], 30); ok("si se apaga, se corta", r["fin"] == "escritorio", (r["fin"], r["aviso"]))

    ok("sin errores en la consola", not any(p.errores for p in todos), [p.errores for p in todos])
    nav.close()
print("fallos:", malos)
sys.exit(bool(malos))
