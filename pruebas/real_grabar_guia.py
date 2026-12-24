"""Grabar una guía con un escritorio de verdad y el portal ya en marcha. NO está pensada para la batería de pruebas.
Usa la cuenta de un docente y un escritorio SUYO, encendido y de pruebas (se hace clic y se teclea en él).
Lo que crea (un borrador y una práctica) lo elimina al acabar.
Uso: PORTAL=<dirección> USUARIO=<docente> CLAVE=<contraseña> ESCRITORIO=<identificador> python pruebas/real_grabar_guia.py
O, en una instancia recién creada, solo INSTANCIA y PUERTO: se prepara todo."""
import io, os, pathlib, secrets, sys, tempfile
from PIL import Image
from playwright.sync_api import sync_playwright


def alta():
    """En una instancia recién creada (INSTANCIA y PUERTO): administración, una docente y su escritorio encendido."""
    import http.cookiejar, json, sqlite3, time, urllib.request
    datos, url = pathlib.Path.home() / "vdi/instancias" / os.environ["INSTANCIA"], "http://127.0.0.1:" + os.environ["PUERTO"]

    def cliente():
        o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        return lambda ruta, d: json.load(o.open(urllib.request.Request(f"{url}/api/{ruta}", json.dumps(d).encode(), {"Origin": url, "Content-Type": "application/json"}), timeout=60))
    adm, doc, clave = cliente(), cliente(), secrets.token_urlsafe(14)
    adm("configurar", dict(codigo=(datos / "codigo-instalacion").read_text().strip(), usuario="admin", nombre="Administración", clave=secrets.token_urlsafe(14)))
    d = adm("personas", dict(nombre="Marta Soler", usuario="marta", rol="docente", grupo=""))
    doc("entrar", dict(usuario="marta", clave=d["clave"])); doc("clave", dict(actual=d["clave"], nueva=clave))
    adm("escritorios", dict(nombre="Para la guía", plantilla="debian13xfce", dueno=d["id"], cpu=2, ram=2048, red="internet", encender=True))
    for _ in range(300):
        f = sqlite3.connect(datos / "portal.db", timeout=20).execute("SELECT id FROM escritorios WHERE dueno=? AND estado='listo'", (d["id"],)).fetchone()
        if f: break
        time.sleep(1)
    time.sleep(20)
    os.environ.update(PORTAL=url, USUARIO="marta", CLAVE=clave, ESCRITORIO=f[0])


if "PORTAL" not in os.environ:
    alta()
URL, ESCRITORIO = os.environ["PORTAL"].rstrip("/"), os.environ["ESCRITORIO"]
FOTOS = pathlib.Path(tempfile.mkdtemp(prefix="guia-"))
TECLEADO, malos = "zz" + secrets.token_hex(5), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def api(p, metodo, ruta, datos=None):
    r = p.request.fetch(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL}, data=datos)
    return r.status, (r.json() if "json" in r.headers.get("content-type", "") else r.body())


def pasos(p, n):
    for _ in range(150):
        t = p.locator(".guia-grabando strong").text_content() or ""
        if f": {n} paso" in t:
            return True
        p.wait_for_timeout(100)
    return False


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR"))
    p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES").new_page()
    p.set_default_timeout(20000)
    errores, guia, practica = [], None, None
    p.on("pageerror", lambda e: errores.append(str(e)))
    p.goto(URL)
    p.get_by_label("Usuario").fill(os.environ["USUARIO"])
    p.get_by_label("Contraseña", exact=True).fill(os.environ["CLAVE"])
    p.get_by_role("button", name="Entrar", exact=True).click()
    p.locator(".lado").wait_for()
    antes = {g["id"] for g in api(p, "GET", "guias")[1]["guias"]}
    try:
        p.goto(f"{URL}/consola?id={ESCRITORIO}")
        p.wait_for_selector("#pantalla canvas")
        p.locator("#grabar-guia").click()
        p.get_by_role("button", name="Empezar a grabar").click()
        p.locator(".guia-grabando").wait_for()
        p.wait_for_timeout(1500)
        c = p.locator("#pantalla canvas").bounding_box()
        p.mouse.click(c["x"] + c["width"] / 2, c["y"] + c["height"] / 2)
        ok("un clic en la máquina es un paso", pasos(p, 1))
        p.wait_for_timeout(1200)
        p.keyboard.type(TECLEADO)
        p.keyboard.press("Enter")
        ok("Intro es otro paso", pasos(p, 2))
        p.wait_for_timeout(1200)
        p.screenshot(path=FOTOS / "1-grabando.png")
        p.get_by_role("button", name="Parar").click()
        p.locator(".guia-borrador li").first.wait_for()
        guia = next(g["id"] for g in api(p, "GET", "guias")[1]["guias"] if g["id"] not in antes)
        x = api(p, "GET", "guias/" + guia)[1]
        ok("lo tecleado no está en ningún texto", TECLEADO not in str(x))
        for i, paso in enumerate(x["pasos"], 1):
            codigo, foto = api(p, "GET", f"guias/{guia}/pasos/{paso['id']}/imagen")
            im = Image.open(io.BytesIO(foto)).convert("RGB")
            im.save(FOTOS / f"paso-{i}.png")
            ok(f"la captura {i} tiene imagen", codigo == 200 and len(im.getcolors(1 << 24)) > 2, f"{im.size}, {len(foto) // 1024} KiB")
        for paso in x["pasos"]:
            if not paso["texto"]:
                api(p, "POST", f"guias/{guia}/pasos/{paso['id']}", {"texto": "Paso de prueba"})
        codigo, r = api(p, "POST", f"guias/{guia}/publicar", {})
        ok("se publica", codigo == 200, r)
        practica = r.get("practica")
        p.screenshot(path=FOTOS / "2-borrador.png")
        # En un móvil: ni el borrador ni la guía publicada piden barra horizontal
        ancho = lambda: p.evaluate("Math.max(document.documentElement.scrollWidth - innerWidth, ...[...document.querySelectorAll('dialog[open]')].map(d => d.scrollWidth - d.clientWidth))")
        p.set_viewport_size({"width": 390, "height": 800})
        p.goto(f"{URL}/#practicas")
        p.get_by_role("button", name="Revisar la guía", exact=False).first.click()
        p.locator(".guia-borrador li").first.wait_for()
        p.wait_for_timeout(500)
        ok("el borrador cabe a 390 px", ancho() <= 0, ancho())
        p.screenshot(path=FOTOS / "3-movil-borrador.png")
        p.get_by_role("button", name="Tapar parte", exact=False).first.click()
        p.locator(".tapar-mesa canvas").wait_for()
        ok("tapar cabe a 390 px", ancho() <= 0, ancho())
        p.screenshot(path=FOTOS / "4-movil-tapar.png")
        p.keyboard.press("Escape")
        p.get_by_role("button", name="Vista previa").click()
        p.locator(".guia-pasos li").first.wait_for()
        p.wait_for_timeout(500)
        ok("la vista previa cabe a 390 px", ancho() <= 0, ancho())
        p.screenshot(path=FOTOS / "5-movil-previa.png")
    finally:
        if practica:
            ok("se elimina la práctica de prueba", api(p, "DELETE", "practicas/" + practica)[0] == 200)
        for g in api(p, "GET", "guias")[1]["guias"]:
            if g["id"] not in antes:
                ok("se elimina el borrador de prueba", api(p, "DELETE", "guias/" + g["id"])[0] == 200)
        ok("sin errores en la página", not errores, errores)
        nav.close()
print(f"Fallos: {malos}. Capturas en {FOTOS}: míralas, comprueba la marca del clic y bórralas.")
sys.exit(bool(malos))
