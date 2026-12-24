"""La máquina mínima con máquinas de verdad y navegador: crear a 1280 y 390 px, consola web y teclado, dos en una red de prácticas,
repartir y corregir una práctica, y guardar la suya como plantilla.
Antes: pupitre instalar minima …/debian13-minima.qcow2 y RAM=8192 PAPELERA=no bash pruebas/instancia.sh nueva minima 8089."""
import json, os, pathlib, re, secrets, sqlite3, subprocess, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "minima"), os.environ.get("PUERTO", "8089")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, os.environ.get("CLAVE") or secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=30):
    try:
        r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    except Exception:
        return None
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
    return [dict(f) for f in db.execute(sql, a)]


def espera(f, s=60):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.5)
    return f()


def escritorio(i): return filas("SELECT * FROM escritorios WHERE id=?", i)[0]
def listo(i, s=180): return espera(lambda: escritorio(i)["estado"] == "listo", s)


def gasta(e):
    """Lo que ocupa de verdad su QEMU, en MB."""
    pid = subprocess.run(["sudo", "-n", "sh", "-c", f"cat /run/libvirt/qemu/*{e['id']}*.pid"], capture_output=True, text=True).stdout.strip()
    r = subprocess.run(["sudo", "-n", "cat", f"/proc/{pid}/smaps_rollup"], capture_output=True, text=True).stdout
    x = re.search(r"^Pss:\s+(\d+)", r, re.M)
    return int(x[1]) // 1024 if x else None


with sync_playwright() as pw:
    nav = pw.chromium.launch(args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    errores = []

    def persona(ancho=1280):
        p = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES").new_page(); p.set_default_timeout(30000)
        p.on("pageerror", lambda e: errores.append(str(e)))
        return p

    def foto(p, n): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png")
    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])
    def sobra(p): return p.evaluate("() => document.documentElement.scrollWidth - innerWidth")

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    s, alumna = pide(a, "personas", {"nombre": "Ana Gil", "usuario": "ana", "rol": "alumno", "grupo": "SMX 1A"}); assert s < 300, alumna
    plantillas = {p["id"]: p for p in pide(a, "estado")[1]["plantillas"]}
    ok("la mínima de fábrica aparece y está marcada", plantillas.get("debian13minima", {}).get("minima") is True and not plantillas["debian13xfce"].get("minima"))

    # La memoria según la plantilla, a 1280 y a 390
    galletas = a.context.cookies()
    for ancho in (1280, 390):
        p = persona(ancho); p.context.add_cookies(galletas); p.goto(URL)
        p.get_by_role("button", name="Nuevo escritorio").first.click(); q = p.get_by_role("dialog"); q.locator("summary").click(); ram = q.locator("select[name=ram]")
        opciones = lambda: ram.locator("option").all_text_contents()
        ok(f"{ancho}: con la plantilla de clase no se ofrece menos de 1 GB", opciones()[0] == "1 GB", opciones())
        q.locator("label:has(input[value=debian13minima])").click()
        ok(f"{ancho}: con la mínima se ofrece desde 256 MB y propone 512", opciones()[:4] == ["256 MB", "384 MB", "512 MB", "768 MB"] and ram.input_value() == "512", (opciones(), ram.input_value()))
        ram.select_option("256"); ram.scroll_into_view_if_needed(); foto(p, f"01-nuevo-{ancho}"); ok(f"{ancho}: nada se sale de la pantalla", sobra(p) <= 0, sobra(p))
        q.locator("label:has(input[value=debian13xfce])").click()
        ok(f"{ancho}: al volver a la de clase desaparecen", opciones()[0] == "1 GB" and ram.input_value() == "2048", (opciones(), ram.input_value()))
        p.context.close()

    # Dos en una red de prácticas
    ids = []
    for nombre, ram in (("Servidor", 256), ("Cliente", 384)):
        s, r = pide(a, "escritorios", {"nombre": nombre, "plantilla": "debian13minima", "ram": ram, "cpu": 1, "red": "internet", "red_practicas": "personal", "encender": True}); ok(f"se crea «{nombre}» de {ram} MB", s == 201, (s, r)); ids.append(r["id"])
        t = time.time(); ok(f"«{nombre}» queda listo", listo(ids[-1]), f"{time.time() - t:.0f} s")
    uno, dos = (escritorio(i) for i in ids)
    for e in (uno, dos):
        print("     dentro:", e["nombre"], vm(e["uuid"], "free -m | awk '/Mem/{print \"total\",$2,\"libre\",$7}'"), "| QEMU", gasta(e), "MB")
    redes = lambda e: (vm(e["uuid"], "ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1") or "").split()
    practicas = espera(lambda: next((x for x in redes(uno) if not x.startswith("10.77.")), None), 90)
    ok("la primera tiene dirección en la red de prácticas", practicas, redes(uno))
    ok("se inicia nginx y se pone una página", vm(uno["uuid"], "echo '<h1>Hola</h1>' > /var/www/html/index.html; systemctl enable --now nginx ssh 2>&1; systemctl is-active nginx ssh", 60) is not None)
    ok("la segunda ve la web de la primera", espera(lambda: "Hola" in (vm(dos["uuid"], f"curl -s -m 5 http://{practicas}/") or ""), 60))
    ok("y SSH con claves recién creadas", espera(lambda: "SSH-2.0" in (vm(dos["uuid"], f"echo | nc -w 3 {practicas} 22") or ""), 30))
    ok("sale a internet y puede instalar", vm(dos["uuid"], "apt-get update >/dev/null 2>&1 && apt-get install -y --no-install-recommends jq >/dev/null 2>&1; command -v jq", 180) == "/usr/bin/jq")

    # La consola web y el teclado
    for ancho in (1280, 390):
        p = persona(ancho); p.context.add_cookies(galletas); p.goto(f"{URL}/consola?id={uno['id']}"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=40000); p.wait_for_timeout(1500)
        p.locator("#pantalla canvas").click(); # Playwright teclea como un teclado de EE. UU. y la máquina lo tiene en español: solo teclas que coinciden.
        p.keyboard.type(f"touch tecla{ancho}\n", delay=40)
        tecleado = espera(lambda: vm(uno["uuid"], f"stat -c %U /home/alumno/tecla{ancho} 2>/dev/null"), 30)
        ok(f"{ancho}: la consola web entra sola con la sesión del alumno y el teclado llega", tecleado == "alumno", repr(tecleado)); foto(p, f"02-consola-{ancho}"); p.context.close()

    # Práctica: repartir y corregir
    archivo = {"texto": "Página", "puntos": 1, "comprobacion": {"tipo": "archivo", "ruta": "/var/www/html/index.html", "contiene": "Hola"}}
    servicio = {"texto": "Servidor web en marcha", "puntos": 1, "tiempo": 10, "comprobacion": {"tipo": "orden", "orden": "systemctl is-active nginx", "como": "admin", "codigo": 0, "salida": "active", "compara": "igual"}}
    s, r = pide(a, "practicas", {"titulo": "Una web", "plantilla": "debian13minima", "criterios": [archivo, servicio]}); ok("práctica sobre la mínima", s < 300, (s, r)); practica = r["id"]
    a.goto(URL + "/#practicas"); a.locator("tr", has_text="Una web").get_by_role("button", name="Repartir").click(); q = a.get_by_role("dialog"); q.locator("fieldset .casilla").first.click()
    o = q.locator("select[name=ram] option").all_text_contents(); ok("al repartir se ofrece desde 256 MB", o[0] == "256 MB", (o, pide(a, "practicas")[1]["practicas"][0]["plantilla"])); q.locator("select[name=ram]").select_option("256"); q.get_by_label("Iniciar los escritorios al terminar").check(); foto(a, "03-repartir"); q.get_by_role("button", name="Repartir").click()
    expect(a.get_by_role("button", name="Corregir a toda la clase")).to_be_visible(); rid = a.url.split("/")[-1]
    suyo = espera(lambda: next(iter(filas("SELECT * FROM escritorios WHERE dueno=?", alumna["id"])), None), 30); ok("el de la alumna es de 256 MB y queda listo", suyo and suyo["ram"] == 256 and listo(suyo["id"]))
    ok("la alumna hace media práctica", vm(suyo["uuid"], "echo '<h1>Hola</h1>' > /var/www/html/index.html; echo ya") == "ya")
    de = lambda: pide(a, f"repartos/{rid}")[1]["personas"][0]
    a.get_by_role("button", name="Corregir a toda la clase").click(); ok("corrige: mitad de la nota", espera(lambda: de()["estado"] == "hecha" and de()["propuesta"] == 5, 90), de())
    vm(suyo["uuid"], "systemctl start nginx"); a.wait_for_timeout(3000); a.get_by_role("button", name="Corregir a toda la clase").click(); ok("y al terminarla, un 10", espera(lambda: de()["estado"] == "hecha" and de()["propuesta"] == 10, 90), de()); foto(a, "04-corregida")

    # Guardar la suya como plantilla
    s, r = pide(a, "plantillas", {"escritorio": uno["id"], "nombre": "Web de clase"}); ok("se guarda como plantilla", s == 202, (s, r))
    nueva = espera(lambda: next((p for p in pide(a, "estado")[1]["plantillas"] if p["nombre"] == "Web de clase" and p["estado"] == "lista"), None), 300)
    ok("la plantilla guardada sigue siendo mínima", nueva and nueva.get("minima") is True, nueva)
    s, r = pide(a, "escritorios", {"nombre": "Heredado", "plantilla": nueva["id"], "ram": 256, "cpu": 1, "red": "internet", "encender": True}); ok("de ella sale otro de 256 MB", s == 201, (s, r))
    ok("que arranca con la web puesta", listo(r["id"]) and espera(lambda: "Hola" in (vm(escritorio(r["id"])["uuid"], "curl -s -m 5 http://127.0.0.1/") or ""), 60))
    encendidos = filas("SELECT * FROM escritorios WHERE estado='listo'")
    pesos = {e["nombre"]: (e["ram"], gasta(e)) for e in encendidos}
    ok("ninguna ocupa más que lo apartado (memoria + 64 MB)", pesos and all(g and g <= ram + 64 for ram, g in pesos.values()), pesos)
    ok("sin errores de JavaScript", not errores, errores)
    nav.close()

print("FALLOS", malos)
sys.exit(bool(malos))
