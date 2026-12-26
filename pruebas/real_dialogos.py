"""Diálogos y avisos en un Chromium de verdad: lo que solo se enseña una vez no se pierde, lo escrito no se tira y los errores se ven siempre.
No enciende ninguna máquina. Las claves se generan aquí y no se muestran. Instancia: pruebas/instancia.sh nueva $INSTANCIA $PUERTO"""
import json, os, pathlib, secrets, sys
from playwright.sync_api import sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "prueba"), os.environ.get("PUERTO", "8089")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path(os.environ.get("FOTOS") or pathlib.Path.home() / "vdi/fotos" / INST)
FOTOS.mkdir(parents=True, exist_ok=True)
CLAVE, malos = secrets.token_urlsafe(14), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])

    def persona():
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES").new_page(); p.set_default_timeout(8000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e))); return p

    def pide(p, ruta, d=None, metodo="POST"):
        r = p.request.fetch(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"}, data=json.dumps(d or {}) if metodo == "POST" else None)
        x = r.json()
        if not r.ok: raise SystemExit(f"{ruta}: {r.status} {x}")
        return x

    def foto(p, n):
        """En claro, en oscuro y en un móvil."""
        for tema in ("claro", "oscuro"):
            p.evaluate("t => { document.documentElement.dataset.tema = t; }", tema); p.wait_for_timeout(120); p.screenshot(path=FOTOS / f"{n}-{tema}.png")
        p.evaluate("() => { document.documentElement.dataset.tema = 'claro'; }"); p.set_viewport_size({"width": 390, "height": 800}); p.wait_for_timeout(150); p.screenshot(path=FOTOS / f"{n}-movil.png"); p.set_viewport_size({"width": 1360, "height": 850})

    abierto = lambda p, t: p.locator(f"dialog[open][aria-label='{t}']").count() == 1
    a = persona(); a.goto(URL)
    pide(a, "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), nombre="Jefa", usuario="jefa", clave=CLAVE)); a.reload()

    # Contraseñas temporales
    a.goto(URL + "/#personas"); a.get_by_role("button", name="Nueva cuenta").first.click()
    a.get_by_label("Nombre", exact=False).first.fill("Ana Gil"); a.locator("dialog [name=usuario]").fill("ana.gil")
    a.locator("dialog button[type=submit]").click(); a.wait_for_selector("dialog[open] code")
    for _ in range(4): a.keyboard.press("Escape"); a.wait_for_timeout(120)
    ok("cuatro Escape no cierran las contraseñas", a.locator("dialog[open] tbody code").count() == 2); foto(a, "01-contrasena")
    if a.locator("dialog[open]").count(): a.get_by_role("button", name="Ya las he guardado").click(); a.wait_for_timeout(150)
    ok("su botón sí", a.locator("dialog").count() == 0)
    a.evaluate("""async () => { const m = await import('/web/nucleo.js'); m.credenciales([{ nombre: 'Eva Paz', usuario: 'eva.paz', clave: 'prueba-uno' }], ['Leo Mas: No caben más cuentas en este grupo.']); }"""); a.wait_for_timeout(150); foto(a, "02-clase-a-medias")
    a.evaluate("async () => { const m = await import('/web/nucleo.js'); m.fijar({ yo: null }); m.reiniciar(); }"); a.wait_for_timeout(600)
    ok("aguantan aunque caduque la sesión", a.locator("dialog[open] tbody code").count() == 2)
    if a.locator("dialog[open]").count(): a.get_by_role("button", name="Ya las he guardado").click()
    a.reload(); a.wait_for_selector("main")

    # Lo escrito
    a.goto(URL + "/#personas/grupos"); a.get_by_role("button", name="Nuevo grupo").first.click(); a.keyboard.press("Escape"); a.wait_for_timeout(200)
    ok("sin nada escrito, Escape cierra", not abierto(a, "Nuevo grupo"))
    a.get_by_role("button", name="Nuevo grupo").first.click(); a.locator("dialog [name=nombre]").fill("SMX 1A"); a.keyboard.press("Escape"); a.wait_for_timeout(200)
    ok("con algo escrito, pregunta", abierto(a, "Nuevo grupo") and abierto(a, "¿Descartar lo que has escrito?")); foto(a, "03-descartar")
    for _ in range(3): a.keyboard.press("Escape"); a.wait_for_timeout(150)
    ok("más Escape no lo tiran", abierto(a, "Nuevo grupo") and a.locator("dialog [name=nombre]").input_value() == "SMX 1A")
    if not abierto(a, "¿Descartar lo que has escrito?") and abierto(a, "Nuevo grupo"): a.keyboard.press("Escape"); a.wait_for_timeout(150)
    if abierto(a, "¿Descartar lo que has escrito?"): a.get_by_role("button", name="Descartar").click(); a.wait_for_timeout(200)
    ok("«Descartar» sí", a.locator("dialog[open]").count() == 0)

    # Avisos
    avisa = lambda t, mal: a.evaluate("async ([t, mal]) => { const m = await import('/web/nucleo.js'); m.avisar(t, mal); }", [t, mal])
    encima = lambda: a.evaluate("""() => { const e = document.querySelector('#avisos div:last-child'); if (!e) return 'no está'; const c = e.getBoundingClientRect(), x = document.elementFromPoint(c.left + 15, c.top + c.height / 2); return e.contains(x) ? '' : (x?.tagName || 'nada'); }""")
    a.get_by_role("button", name="Nuevo grupo").first.click(); avisa("No se ha podido parar «E».", True); a.wait_for_timeout(200)
    ok("con un diálogo abierto, el error queda encima", encima() == "", encima()); foto(a, "04-error-con-dialogo")
    try: a.locator("#avisos .mal button").click(timeout=2000); cerrado = a.locator("#avisos div").count() == 0
    except Exception: cerrado = False
    ok("y se puede cerrar", cerrado and abierto(a, "Nuevo grupo"))
    avisa("Este error sigue.", True); a.locator("dialog[open]").get_by_role("button", name="Cancelar").click(); a.wait_for_timeout(200)
    ok("al cerrar el diálogo, el error sigue a la vista", encima() == "", encima())
    a.wait_for_timeout(9000); ok("a los nueve segundos, también", a.locator("#avisos .mal").count() == 1)
    avisa("Este error sigue.", True); ok("el mismo no se repite", a.locator("#avisos .mal").count() == 1)
    for n in range(5): avisa(f"Error {n}", True)
    ok("no tapan la página", a.locator("#avisos .mal").count() == 3); avisa("Guardado.", False); a.wait_for_timeout(5000); ok("lo que va bien se quita solo", a.locator("#avisos div").count() == 3)
    # Una clase con un alumno que lleva el grupo como secundario, y su docente
    g = pide(a, "clase", dict(grupo="SMX 1A", nombres=["Leo Mas", "Eva Paz"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)); usuarios = {x["nombre"]: x["id"] for x in pide(a, "personas", metodo="GET")}
    a.goto(URL + "/#aula"); a.wait_for_timeout(800); avisa("Este error sigue.", True); a.get_by_role("button", name="Pantalla completa").click(); a.wait_for_timeout(500)
    ok("a pantalla completa se ven", a.evaluate("() => !!document.fullscreenElement && getComputedStyle(document.querySelector('.lado')).display === 'none'") and encima() == "", encima())
    avisa("Otro más.", True); a.wait_for_timeout(200); ok("y los nuevos también", encima() == "", encima()); a.screenshot(path=FOTOS / "05-pantalla-completa.png")
    a.evaluate("async () => { const m = await import('/web/nucleo.js'); m.pedir('Diálogo', null, [['x', 'Algo']], 'Vale', () => {}); m.avisar('Y con diálogo.', true); }"); a.wait_for_timeout(200); ok("y con un diálogo a pantalla completa", encima() == "", encima())
    a.evaluate("() => document.exitFullscreen()"); a.wait_for_timeout(300); a.locator("dialog[open]").get_by_role("button", name="Cancelar").click(); a.wait_for_timeout(200)
    a.get_by_title("Mi cuenta", exact=True).click()
    b = a.get_by_role("button", name="Últimos avisos")
    if b.count(): b.click(); a.wait_for_timeout(200)
    # Un error repetido ocupa un solo sitio: el de parar, el que sigue, los cinco numerados y los dos del final. Además, lo que fue bien.
    ok("se pueden releer", a.locator("dialog[open] .nota.mal").count() == 9 and "Guardado." in a.locator("dialog[open]").inner_text() and a.locator("#avisos .mal").count() == 0, a.locator("dialog[open] .nota").all_inner_texts()); foto(a, "06-ultimos-errores"); a.reload(); a.wait_for_selector("main")

    # Parar los míos: dos escritorios inventados y uno que falla
    def estado(ruta):
        r = ruta.fetch(); d = r.json(); yo = pide(a, "yo", metodo="GET")["persona"]
        base = dict(dueno=yo["id"], dueno_nombre="Jefa", grupo="", categoria="general", plantilla="p", plantilla_nombre="Debian", ram=1024, cpu=1, red="internet", estado="listo", aviso="", creado=1, visto=1, creador=yo["id"], version=1, disco=8, edita=None, mirando=0, redes=[], recursos=[], fin=None)
        d["escritorios"] = [{**base, "id": i, "nombre": n} for i, n in (("aaa", "Uno"), ("bbb", "Dos"), ("ccc", "Tres"))]; estado.veces += 1; ruta.fulfill(response=r, json=d)
    estado.veces = 0; pedidos = []
    a.route("**/api/estado", estado)
    a.route("**/apagar", lambda x: (pedidos.append(x.request.url), x.fulfill(status=409, json={"error": "Espera un momento."}) if "/aaa/" in x.request.url or "/ccc/" in x.request.url else x.fulfill(json={"ok": True}))[1])
    a.goto(URL + "/#"); a.reload(); a.get_by_role("button", name="Parar los míos").click(); antes = estado.veces
    a.locator("dialog[open]").get_by_role("button", name="Parar").click(); a.wait_for_timeout(600)
    t = a.locator("#avisos").inner_text(); ok("dice todos los que no se han parado", len(pedidos) == 3 and "Uno" in t and "Tres" in t and "Dos" not in t, t.replace("\n", " | ")); ok("y se refresca", estado.veces > antes); foto(a, "07-parar")
    a.unroute("**/api/estado"); a.unroute("**/apagar")
    # Pantallas de los arreglos de permisos
    doc = pide(a, "personas", dict(usuario="doc", nombre="Marta Ruiz", rol="docente", grupo="")); otra = pide(a, "personas", dict(usuario="otra", nombre="Joan Vila", rol="docente", grupo=""))
    pide(a, "grupos/docentes", dict(categoria="general", nombre="SMX 1A", personas=[doc["id"], otra["id"]])); d = persona(); pide(d, "entrar", dict(usuario="doc", clave=doc["clave"])); pide(d, "clave", dict(actual=doc["clave"], nueva=CLAVE + "x"))
    i = pide(d, "despliegues", dict(nombre="Práctica de redes", para=[dict(con="grupo", valor="general/SMX 1A")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")]))["id"]
    pide(d, "horarios", dict(nombre="Mañana", ambito="grupo", objeto="general/SMX 1A", dias=[0, 1], encender="08:00", apagar="09:00"))
    pide(a, "personas", dict(usuario="nuevo", nombre="Nil Roca", rol="alumno", grupo="smx 1a")); d.goto(URL + "/#despliegues/" + i); d.get_by_role("button", name="Crear el que falta").click(); d.wait_for_selector("dialog[open] li")
    ok("dice a quién le falta antes de crear", "Nil Roca" in d.locator("dialog[open]").inner_text()); foto(d, "08-crear-faltan"); d.keyboard.press("Escape")
    pide(a, "grupos/docentes", dict(categoria="general", nombre="SMX 1A", personas=[otra["id"]])); a.goto(URL + "/#despliegues/" + i); a.wait_for_selector(".nota.franjas")
    try: a.wait_for_selector("main :text('ya no lleva')")      # el aviso llega con el siguiente repaso de la página
    except Exception: pass
    ok("gestión ve que se ha quedado sin docente", "Marta Ruiz ya no lleva SMX 1A" in a.locator("main").inner_text()); foto(a, "09-sin-docente")
    a.goto(URL + "/#horarios"); a.wait_for_selector("text=En pausa"); foto(a, "10-horario-en-pausa"); a.locator("main tbody details.menu summary").first.click(); a.get_by_role("button", name="Pasar a otro docente").click(); a.wait_for_selector("dialog[open] select")
    a.locator("dialog[open] select").select_option(label="Joan Vila"); foto(a, "11-pasar-horario"); a.get_by_role("button", name="Pasar", exact=True).click(); a.wait_for_timeout(700); ok("y pasa el horario", a.get_by_text("En pausa").count() == 0)
    a.goto(URL + "/#despliegues/" + i); a.get_by_role("button", name="Cambiar de responsable").first.click(); a.get_by_label("Joan Vila").check(); a.locator("dialog[open] button[type=submit]").click(); a.wait_for_timeout(800); ok("y el despliegue", "ya no lleva" not in a.locator("main").inner_text())
    ok("sin errores de JavaScript", not a.errores, str(a.errores[:3])); nav.close()
print("MAL" if malos else "TODO BIEN", malos); sys.exit(bool(malos))
