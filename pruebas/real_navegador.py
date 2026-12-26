"""Prueba completa con navegador real contra una instancia de pruebas local. Las claves se generan aquí y no se muestran."""
import os, pathlib, re, secrets, subprocess, sys, time
from playwright.sync_api import sync_playwright, expect
# Instancia creada con pruebas/instancia.sh nueva $INSTANCIA $PUERTO
INST, PUERTO = os.environ.get("INSTANCIA", "prueba"), os.environ.get("PUERTO", "8089")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, t0 = Motor("vdi" + INST), 0, time.time()
CLAVE, CLAVE2 = secrets.token_urlsafe(14), secrets.token_urlsafe(14)
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def vm(uuid, orden):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], 15)
    return r[1].decode(errors="replace").strip() if r else None
def uuids():
    import sqlite3
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    return {f["id"]: dict(f) for f in db.execute("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}

# Teclado físico español: tecla (posición), modificador. Playwright, por defecto, imita uno americano.
ES = {"'": ("Minus", 0), "ñ": ("Semicolon", 0), "@": ("Digit2", "g"), "#": ("Digit3", "g"), "/": ("Digit7", "s"), "-": ("Slash", 0), "_": ("Slash", "s"), "€": ("KeyE", "g"),
      "ç": ("Backslash", 0), ">": ("IntlBackslash", "s"), ".": ("Period", 0), " ": ("Space", 0), ";": ("Comma", "s")}
def teclear(p, frase):
    cdp = p.context.new_cdp_session(p)
    def ev(tipo, key, code): cdp.send("Input.dispatchKeyEvent", {"type": tipo, "key": key, "code": code}); p.wait_for_timeout(12)
    for c in frase:
        base = {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u"}.get(c)
        if base: ev("rawKeyDown", "Dead", "Quote"); ev("keyUp", "Dead", "Quote"); c = base
        code, mod = ES.get(c) or (("Digit" + c, 0) if c.isdigit() else ("Key" + c.upper(), 0))
        m1 = {"g": ("AltGraph", "AltRight"), "s": ("Shift", "ShiftLeft")}.get(mod)
        if m1: ev("rawKeyDown", *m1)
        ev("rawKeyDown", c, code); ev("keyUp", c, code)
        if m1: ev("keyUp", *m1)

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    def persona():
        c = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES")
        p = c.new_page(); p.set_default_timeout(20000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e)))
        p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p
    a = persona(); a.goto(URL); a.screenshot(path=FOTOS / "01-primer.png")
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip())
    a.get_by_label("Tu nombre").fill("Docente de Prueba"); a.get_by_label("Usuario").fill("docente")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill("otra distinta")
    a.get_by_role("button", name="Crear cuenta y entrar").click()
    expect(a.get_by_role("alert")).to_contain_text("no coinciden"); ok("avisa si no coinciden", True)
    a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click()
    expect(a.get_by_role("heading", name="Crea tu primer escritorio")).to_be_visible(); a.screenshot(path=FOTOS / "02-vacio.png"); ok("primer acceso", True)

    a.get_by_role("button", name="Nuevo escritorio").first.click(); a.screenshot(path=FOTOS / "03-nuevo.png")
    t = time.time(); a.get_by_role("button", name="Crear escritorio").click()
    expect(a.locator(".chapa.listo")).to_have_count(1, timeout=60000); ok("escritorio propio listo", True, f"{time.time()-t:.1f} s desde pulsar")
    a.wait_for_timeout(6000); a.screenshot(path=FOTOS / "04-lista.png")
    mio = next(iter(uuids().values()))
    a.get_by_role("button", name="Abrir", exact=True).click()
    expect(a.locator("#estado")).to_have_text("Conectado"); a.wait_for_selector("#pantalla canvas"); a.wait_for_timeout(3500)
    a.screenshot(path=FOTOS / "05-consola.png")
    caja = a.locator("#pantalla").bounding_box()
    tam = vm(mio["uuid"], "DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority runuser -u alumno -- xrandr | awk '/\\*/{print $1}'")
    an, al = map(int, tam.split("x")); ok("la resolución sigue a la ventana", abs(an - caja["width"]) <= 8 and abs(al - caja["height"]) <= 2, f"{tam} para {caja['width']:.0f}x{caja['height']:.0f}")
    # Teclado y ratón reales: abrir un terminal y escribir un archivo con caracteres del teclado español
    a.keyboard.press("Control+Alt+t"); a.wait_for_timeout(2500)
    if "xfce4-terminal" not in (vm(mio["uuid"], "pgrep -l xfce4-terminal") or ""):
        icono = caja["x"] + 250, caja["y"] + caja["height"] - 19
        a.mouse.click(*icono)
    # En una máquina lenta el terminal tarda en salir: lo que se teclee antes se pierde en el escritorio, no en el portal.
    for _ in range(60):
        if vm(mio["uuid"], "DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority runuser -u alumno -- xdotool search --onlyvisible --class xfce4-terminal >/dev/null 2>&1 && pgrep -u alumno bash >/dev/null && echo si") == "si": break
        a.wait_for_timeout(500)
    a.wait_for_timeout(1500)
    frase = "echo 'año ñandú @ # / - _ € ç' > prueba.txt"
    teclear(a, frase); a.keyboard.press("Enter"); a.wait_for_timeout(1200); a.screenshot(path=FOTOS / "06-terminal.png")
    leido = vm(mio["uuid"], "cat /home/alumno/prueba.txt"); ok("teclado español hasta el archivo", leido == "año ñandú @ # / - _ € ç", repr(leido))
    a.get_by_role("button", name="Portapapeles").click(); a.get_by_label("Texto compartido").fill("echo pegado-desde-fuera >> prueba.txt"); a.get_by_role("button", name="Enviar al escritorio").click()
    a.wait_for_timeout(1000); a.keyboard.press("Control+Shift+V"); a.wait_for_timeout(600); a.keyboard.press("Enter"); a.wait_for_timeout(800)
    ok("portapapeles hacia dentro", "pegado-desde-fuera" in (vm(mio["uuid"], "cat /home/alumno/prueba.txt") or ""))
    vm(mio["uuid"], "printf copiado-dentro > /tmp/c")
    a.keyboard.press("Control+Shift+A"); a.wait_for_timeout(300); a.keyboard.press("Control+Shift+C"); a.wait_for_timeout(1500)
    ok("portapapeles hacia fuera", "alumno@escritorio" in a.locator("#texto").input_value())
    # Apagar conserva, restaurar borra
    a.get_by_role("link", name="Volver").first.click(); a.get_by_role("button", name="Parar", exact=True).click()
    t = time.time(); expect(a.locator(".chapa", has_text="Parado")).to_be_visible(timeout=60000); ok("apagado limpio", True, f"{time.time()-t:.1f} s"); a.wait_for_selector(".dormido img"); a.screenshot(path=FOTOS / "06b-parado.png")
    a.get_by_role("button", name="Iniciar", exact=True).click(); expect(a.locator(".chapa.listo")).to_have_count(1, timeout=60000)
    ok("los archivos sobreviven al apagado", "ñandú" in (vm(mio["uuid"], "cat /home/alumno/prueba.txt") or ""))
    # Plantilla a partir del escritorio
    vm(mio["uuid"], "echo de-la-plantilla > /home/alumno/marca.txt; chown alumno: /home/alumno/marca.txt; cat /etc/machine-id > /tmp/x"); idmio = vm(mio["uuid"], "cat /etc/machine-id")
    a.locator(".esquina details.menu summary").first.click(); a.get_by_role("button", name="Guardar como plantilla").click()
    a.get_by_label("Nombre de la plantilla").fill("Clase con marca"); t = time.time(); a.get_by_role("button", name="Guardar plantilla").click()
    expect(a.locator(".chapa", has_text="Parado")).to_be_visible(timeout=180000); ok("plantilla guardada", True, f"{time.time()-t:.1f} s")
    a.get_by_role("link", name="Plantillas").click(); expect(a.get_by_role("heading", name="Clase con marca")).to_be_visible(); a.screenshot(path=FOTOS / "07-plantillas.png")
    a.get_by_role("link", name="Escritorios").click(); a.locator(".esquina details.menu summary").first.click(); a.get_by_role("button", name="Restaurar", exact=True).click()
    a.screenshot(path=FOTOS / "08-confirmar.png")
    with a.expect_response(lambda r: r.url.endswith("/restaurar")) as r: a.locator("dialog[open]").get_by_role("button", name=re.compile("estaurar$")).click()
    ok("restaurar se admite", r.value.ok, str(r.value.status))
    # La chapa sigue en «Parado» hasta el siguiente repaso: se espera a que el portal haya cambiado el disco de verdad.
    a.wait_for_function("async () => (await (await fetch('/api/estado')).json()).escritorios.every(e => e.estado === 'apagado')", polling=1000, timeout=60000)
    expect(a.locator(".chapa", has_text="Parado")).to_be_visible(timeout=30000); a.get_by_role("button", name="Iniciar", exact=True).click(); expect(a.locator(".chapa.listo")).to_have_count(1, timeout=60000)
    ok("restaurar borra los archivos", vm(mio["uuid"], "ls /home/alumno/prueba.txt 2>/dev/null || echo no") == "no")
    # Clase de tres con la plantilla nueva
    a.get_by_role("button", name="Preparar una clase").click(); a.get_by_label("Grupo").fill("SMX 1A"); a.get_by_label("Alumnado").fill("Ana Gil\nJosé Núñez\nEva Paz")
    a.locator("dialog select[name=plantilla]").select_option(label="Clase con marca"); a.get_by_label("Iniciar los escritorios ahora").check()
    t = time.time(); a.get_by_role("button", name="Preparar clase").click(); d = a.get_by_role("dialog", name="Cuentas creadas"); expect(d).to_be_visible()
    claves = {f.locator("code").nth(0).inner_text(): f.locator("code").nth(1).inner_text() for f in d.locator("tbody tr").all()}
    ok("tres cuentas", set(claves) == {"ana.gil", "jose.nunez", "eva.paz"}); d.get_by_role("button", name="Ya las he guardado").click()
    expect(a.locator(".chapa.listo")).to_have_count(4, timeout=90000); ok("clase de tres lista", True, f"{time.time()-t:.1f} s"); a.wait_for_timeout(6000); a.screenshot(path=FOTOS / "09-clase.png", full_page=True)
    a.get_by_role("link", name="Aula en vivo").click(); expect(a.locator(".puesto img")).to_have_count(3); a.screenshot(path=FOTOS / "09b-aula.png"); a.get_by_role("link", name="Escritorios").click()
    a.get_by_role("button", name="Ver como tabla").click(); expect(a.locator("tbody tr")).to_have_count(4); a.screenshot(path=FOTOS / "09c-tabla.png"); a.locator("summary", has_text="Filtros").click(); a.get_by_label("De clase").check(); expect(a.locator("tbody tr")).to_have_count(3); ok("filtros", True); a.screenshot(path=FOTOS / "09d-filtros.png"); a.get_by_label("De clase").uncheck(); a.keyboard.press("Escape")
    a.get_by_role("button", name="Información").first.click(); a.screenshot(path=FOTOS / "09e-info.png"); a.get_by_role("button", name="Cerrar").click()
    a.get_by_role("button", name="Cambiar entre claro y oscuro").click(); a.screenshot(path=FOTOS / "09f-oscuro-tabla.png"); a.get_by_role("button", name="Ver como tarjetas").click(); a.get_by_role("button", name="Plegar el menú").click(); a.wait_for_timeout(300); a.screenshot(path=FOTOS / "09g-oscuro.png"); a.get_by_role("button", name="Plegar el menú").click(); a.get_by_role("button", name="Ver como tabla").click(); a.get_by_role("button", name="Cambiar entre claro y oscuro").click()
    ok("nada se sale del menú lateral ni parte la barra", a.evaluate("(() => { const l = document.querySelector('.lado').getBoundingClientRect(), u = document.querySelector('.util'); return [...document.querySelectorAll('.lado button')].every((b) => b.getBoundingClientRect().right <= l.right) && u.offsetHeight < 50; })()"))
    a.keyboard.press("/"); a.keyboard.type("nunez"); expect(a.locator("tbody tr")).to_have_count(1); ok("busca sin tildes y mantiene el cursor", a.get_by_label("Buscar escritorios").input_value() == "nunez")
    a.get_by_label("Buscar escritorios").fill(""); a.get_by_role("button", name="Ver como tarjetas").click()
    al = {e["usuario"]: e for e in uuids().values() if e["usuario"] != "docente"}
    ok("traen el contenido de la plantilla", all(vm(e["uuid"], "cat /home/alumno/marca.txt") == "de-la-plantilla" for e in al.values()))
    ids = {vm(e["uuid"], "cat /etc/machine-id") for e in al.values()}; ok("cada uno con identidad propia", len(ids) == 3 and idmio not in ids)
    ips = {vm(e["uuid"], "ip -4 -o addr show scope global | awk '{print $4}'") for e in al.values()}; ok("cada uno con su dirección", len(ips) == 3 and "" not in ips)
    # Alumna
    e = persona(); e.goto(URL); e.get_by_label("Usuario").fill("ana.gil"); e.get_by_label("Contraseña").fill(claves["ana.gil"]); e.get_by_role("button", name="Entrar").click()
    e.get_by_label("Contraseña temporal").fill(claves["ana.gil"]); e.get_by_label("Contraseña nueva", exact=True).fill(CLAVE2); e.get_by_label("Repite la contraseña nueva").fill(CLAVE2); e.get_by_role("button", name="Guardar y continuar").click()
    expect(e.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); expect(e.locator(".tarjeta")).to_have_count(1); e.wait_for_timeout(5500); e.screenshot(path=FOTOS / "10-alumna.png")
    ok("la alumna solo ve el suyo y sin gestión", e.get_by_role("link", name="Personas").count() == 0)
    est = e.evaluate("id => fetch('/api/escritorios/'+id+'/miniatura').then(r=>r.status)", al["eva.paz"]["id"]); ok("no ve la pantalla de otra persona", est == 404)
    e.goto(f"{URL}/consola?id={al['eva.paz']['id']}"); expect(e.get_by_role("heading", name="Este escritorio no está disponible")).to_be_visible()
    e.goto(f"{URL}/consola?id={al['ana.gil']['id']}"); expect(e.locator("#estado")).to_have_text("Conectado")
    a.goto(f"{URL}/consola?id={al['ana.gil']['id']}"); expect(a.locator("#estado")).to_have_text("Conectado"); expect(e.locator("#mirando")).to_contain_text("2 conexiones", timeout=12000); ok("la alumna ve que hay otra conexión", True)
    # Firefox navega de verdad
    vm(al["ana.gil"]["uuid"], "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority HOME=/home/alumno setsid firefox-esr https://www.debian.org/index.es.html >/dev/null 2>&1 &"); e.wait_for_timeout(13000); e.screenshot(path=FOTOS / "11-firefox.png")
    # El primer arranque de Firefox en una máquina cargada pasa del cuarto de minuto: se espera a la página, no un tiempo fijo.
    for _ in range(45):
        titulo = vm(al["ana.gil"]["uuid"], "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority xdotool search --onlyvisible --class firefox getwindowname")
        if "Debian" in (titulo or ""): break
        e.wait_for_timeout(2000)
    ok("Firefox abre una web", "Debian" in (titulo or ""), titulo)
    # Reinicio desde la consola y corte de sesión
    vm(al["ana.gil"]["uuid"], "(sleep 1; systemctl reboot) >/dev/null 2>&1 &"); e.wait_for_timeout(16000); expect(e.locator("#estado")).to_have_text("Conectado", timeout=40000); ok("sobrevive a un reinicio desde dentro", True)
    s = persona(); s.context.add_cookies(e.context.cookies()); s.goto(URL); expect(s.locator(".tarjeta")).to_have_count(1); s.get_by_role("button", name="Salir").click(); expect(s.get_by_role("heading", name="Entrar")).to_be_visible()
    e.wait_for_url(URL + "/", timeout=30000); ok("cerrar sesión corta la pantalla abierta", True)
    # Vistas restantes y móvil
    a.goto(URL + "/#personas"); expect(a.get_by_role("heading", name="Personas")).to_be_visible(); a.screenshot(path=FOTOS / "12-personas.png")
    a.goto(URL + "/#actividad"); a.reload(); expect(a.locator("tbody tr").first).to_be_visible(); a.screenshot(path=FOTOS / "13-actividad.png")
    a.goto(URL + "/#"); a.set_viewport_size({"width": 390, "height": 800}); a.wait_for_timeout(1500); a.screenshot(path=FOTOS / "14-movil.png"); ok("sin desbordes en móvil", a.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    ok("sin errores de JavaScript", not a.errores and not e.errores, str((a.errores + e.errores)[:4]))
    nav.close()
print("FALLOS", malos, f"en {time.time()-t0:.0f} s")
sys.exit(bool(malos))
