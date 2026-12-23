"""La interfaz de «equipos» con navegador real, contra una instancia nueva (INSTANCIA, PUERTO). Necesita la ISO de iso_minima.py en ISO. Las fotos hay que mirarlas."""
import os, pathlib, secrets, sqlite3, time
from PIL import Image
from playwright.sync_api import sync_playwright, expect

INST, PUERTO = os.environ.get("INSTANCIA", "equipos"), os.environ.get("PUERTO", "8093")
CASA = pathlib.Path.home() / "vdi"; URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", CASA / "instancias" / INST, CASA / "fotos" / INST
ISO = os.environ.get("ISO") or str(CASA / "agentes/equipos/iso/prueba.iso"); FOTOS.mkdir(parents=True, exist_ok=True)
CLAVE, CLAVE2, malos = secrets.token_urlsafe(14), secrets.token_urlsafe(14), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def sql(orden, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.row_factory = sqlite3.Row
    r = [dict(f) for f in db.execute(orden, a)]; db.commit(); db.close(); return r


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    def persona(**x):
        p = nav.new_context(**{**dict(viewport={"width": 1360, "height": 850}, locale="es-ES"), **x}).new_page(); p.set_default_timeout(20000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e)))
        p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p
    def foto(p, n, **k): p.wait_for_timeout(350); p.screenshot(path=FOTOS / f"w{n}.png", **k)
    def tema(p, x): p.evaluate("x => { document.documentElement.dataset.tema = x; localStorage.setItem('tema', x); }", x)
    def menu(p, nombre, que):
        p.locator(".tarjeta, .medio", has_text=nombre).first.locator("details.menu summary").last.click(); p.get_by_role("button", name=que, exact=True).click()
    def api(p, metodo, ruta, d=None):
        return p.evaluate("([m, r, d]) => fetch('/api/' + r, { method: m, headers: { 'Content-Type': 'application/json' }, body: m === 'POST' ? JSON.stringify(d || {}) : undefined }).then(async (x) => [x.status, await x.json()])", [metodo, ruta, d])
    a = persona(); a.goto(URL); a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip())
    a.get_by_label("Tu nombre").fill("Docente de Prueba"); a.get_by_label("Usuario").fill("docente"); a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE)
    a.get_by_role("button", name="Crear cuenta y entrar").click()

    # Medios: subir despacio, detener, continuar, recargar y continuar con el mismo archivo
    a.get_by_role("link", name="Medios").click(); expect(a.get_by_role("heading", name="Instala cualquier sistema")).to_be_visible(); foto(a, "01-medios-vacio")
    red = a.context.new_cdp_session(a); red.send("Network.enable")
    def freno(n): red.send("Network.emulateNetworkConditions", dict(offline=False, latency=0, downloadThroughput=-1, uploadThroughput=n))
    a.get_by_role("button", name="Añadir un medio").click(); foto(a, "02-medio-nuevo")
    a.get_by_text("Desde internet").click(); a.get_by_label("Dirección").fill("https://192.168.1.1/a.iso"); a.get_by_label("Nombre", exact=True).fill("Interno"); a.get_by_role("button", name="Añadir", exact=True).click()
    expect(a.locator("dialog [role=alert]")).to_be_visible(); foto(a, "03-medio-red"); ok("explica que no baja de la red local", "internet" in a.locator("dialog [role=alert]").inner_text())
    a.get_by_text("Desde este equipo").click(); a.get_by_label("Nombre", exact=True).fill(""); a.get_by_label("Archivo", exact=True).set_input_files(ISO); ok("propone el nombre del archivo", a.get_by_label("Nombre", exact=True).input_value() == "prueba")
    a.get_by_label("Nombre", exact=True).fill("Debian de prueba"); freno(4_000_000); a.get_by_role("button", name="Añadir", exact=True).click()
    expect(a.locator(".avance-medio progress")).to_be_visible(); a.wait_for_timeout(5000); foto(a, "04-subiendo"); v = a.locator(".avance-medio progress").evaluate("e => e.value"); ok("la barra avanza", 0 < v < 66e6, f"{v / 1e6:.0f} MB")
    a.get_by_role("button", name="Detener").click(); a.wait_for_timeout(2500); n1 = sql("SELECT recibido FROM medios")[0]["recibido"]; ok("al detener se conserva lo subido", n1 > 0, f"{n1 / 1e6:.0f} MB"); foto(a, "05-detenida")
    a.get_by_role("button", name="Continuar").click(); a.wait_for_timeout(4000); a.on("dialog", lambda x: x.accept()); a.reload(); expect(a.get_by_text("Sin terminar")).to_be_visible(); a.wait_for_timeout(1500)
    n2 = sql("SELECT recibido FROM medios")[0]["recibido"]; ok("recargar a mitad tampoco pierde lo subido", n2 >= n1, f"{n2 / 1e6:.0f} MB"); freno(-1)
    with a.expect_file_chooser() as fc: a.get_by_role("button", name="Continuar").click()
    fc.value.set_files(ISO); expect(a.get_by_role("button", name="Crear escritorio")).to_be_visible(timeout=60000); foto(a, "06-medio-listo")
    v = sql("SELECT * FROM medios")[0]; ok("termina entera", v["estado"] == "listo" and v["recibido"] == os.path.getsize(ISO))

    # Asistente
    a.get_by_role("button", name="Crear escritorio").click(); a.get_by_text("Windows 11", exact=True).click(); foto(a, "07-win11"); a.locator("details.avanzado summary").click(); foto(a, "08-win11-avanzado"); ok("Windows 11 no deja elegir otro arranque", a.locator("dialog [name=firmware]").count() == 0)
    a.get_by_text("Linux", exact=True).click(); a.get_by_label("Memoria", exact=True).select_option("1024"); a.get_by_label("Nombre", exact=True).fill("Instalado a mano"); a.get_by_label("Disco, en GB").fill("10")
    a.locator("dialog button[type=submit]").click(); expect(a.locator("dialog")).to_have_count(0); a.get_by_role("link", name="Escritorios").click(); expect(a.locator(".chapa.listo")).to_have_count(1, timeout=60000); a.wait_for_timeout(18000); foto(a, "09-instalando")
    a.get_by_role("button", name="Nuevo escritorio").first.click(); foto(a, "10-nuevo"); a.get_by_label("Nombre", exact=True).fill("De paso"); a.get_by_label("De usar y tirar").check(); a.locator("details.avanzado summary").click(); a.get_by_label("Memoria", exact=True).select_option("1024")
    a.get_by_label("Descripción").fill("Para la práctica de redes"); foto(a, "11-nuevo-avanzado"); a.locator("dialog button[type=submit]").click(); expect(a.locator(".chapa.listo")).to_have_count(2, timeout=60000)
    a.get_by_role("button", name="Nuevo escritorio").first.click(); a.get_by_label("Nombre", exact=True).fill("Mi equipo"); a.get_by_label("Iniciarlo al terminar").uncheck(); a.locator("dialog button[type=submit]").click(); expect(a.locator(".chapa", has_text="Parado")).to_have_count(1, timeout=30000)

    # Editar, con portada propia
    menu(a, "Mi equipo", "Editar"); foto(a, "12-editar"); Image.new("RGB", (800, 600), (190, 60, 120)).save("/tmp/equipos-portada.png")
    with a.expect_file_chooser() as fc: a.get_by_role("button", name="Cambiar imagen").click()
    fc.value.set_files("/tmp/equipos-portada.png"); expect(a.get_by_role("button", name="Quitar", exact=True)).to_be_visible(); os.unlink("/tmp/equipos-portada.png")
    a.get_by_label("Nombre", exact=True).fill("Equipo editado"); a.get_by_label("Memoria", exact=True).select_option("1024"); a.get_by_label("Conectar un medio").select_option(label="Debian de prueba"); a.get_by_label("Añadir un segundo disco").fill("5"); a.get_by_label("Es un servidor").check()
    foto(a, "13-editar-lleno"); a.locator("dialog").evaluate("e => e.scrollTo(0, 9999)"); foto(a, "13b-editar-abajo"); a.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0)
    e = sql("SELECT * FROM escritorios WHERE nombre='Equipo editado'")[0]; ok("guarda la edición", (e["ram"], e["disco2_gb"], e["servidor"], e["portada"] > 0) == (1024, 5, 1, True) and len(sql("SELECT 1 FROM escritorio_medios WHERE escritorio=?", e["id"])) == 1)
    expect(a.locator(".tarjeta", has_text="Equipo editado").locator("img")).to_be_visible(); a.locator(".tarjeta", has_text="Equipo editado").get_by_role("button", name="Información").click(); foto(a, "14-informacion"); a.keyboard.press("Escape")
    menu(a, "Instalado a mano", "Editar"); expect(a.get_by_label("Memoria", exact=True)).to_be_disabled(); foto(a, "15-editar-en-marcha"); a.keyboard.press("Escape")
    menu(a, "Instalado a mano", "Ver el XML"); expect(a.locator("pre.xml")).to_contain_text("<domain"); foto(a, "16-xml"); a.keyboard.press("Escape")
    a.locator(".tarjeta", has_text="Instalado a mano").locator("details.menu summary").last.click(); ok("sin plantilla no se ofrece restaurar", a.get_by_role("button", name="Restaurar", exact=True).count() == 0); foto(a, "17-menu"); a.keyboard.press("Escape"); a.reload()

    # Aviso de apagado, en la tarjeta y en la consola
    i = sql("SELECT id FROM escritorios WHERE nombre='De paso'")[0]["id"]; api(a, "POST", "equipos/" + i, dict(apagar_tras=10)); sql("UPDATE escritorios SET encendido=? WHERE id=?", time.time() - 700, i)
    expect(a.get_by_text("es su tiempo máximo")).to_be_visible(timeout=20000); foto(a, "18-aviso"); a.goto(f"{URL}/consola?id={i}"); expect(a.locator(".banda-apaga")).to_be_visible(timeout=20000); a.wait_for_timeout(3000); foto(a, "19-aviso-consola")
    a.get_by_role("button", name="Dar 30 minutos más").click(); expect(a.locator(".banda-apaga")).to_be_hidden(); ok("la prórroga quita el aviso", sql("SELECT prorroga FROM escritorios WHERE id=?", i)[0]["prorroga"] > time.time() + 1500)
    a.goto(URL); a.locator(".tarjeta", has_text="De paso").get_by_role("button", name="Parar", exact=True).click(); expect(a.locator(".tarjeta", has_text="De paso")).to_have_count(0, timeout=60000); ok("el temporal se va al pararlo", True)
    a.get_by_role("link", name="Apagado automático").click(); a.locator("tbody select").first.select_option("60"); expect(a.get_by_text("Guardado.")).to_be_visible(); foto(a, "20-apagado"); ok("límite por categoría", sql("SELECT inactivo FROM apagados")[0]["inactivo"] == 60)

    # Medio en uso y alumnado
    a.get_by_role("link", name="Medios").click(); menu(a, "Debian de prueba", "Eliminar"); expect(a.locator("dialog")).to_contain_text("«Instalado a mano»"); foto(a, "21-borrar-medio"); a.get_by_role("button", name="Cancelar").click()
    s, d = api(a, "POST", "personas", dict(usuario="ana.gil", nombre="Ana Gil", grupo="SMX 1A", rol="alumno")); sql("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')"); al = persona(viewport={"width": 390, "height": 844}); al.goto(URL)
    clave = d["clave"]; al.get_by_label("Usuario").fill("ana.gil"); al.get_by_label("Contraseña").fill(clave); al.get_by_role("button", name="Entrar").click()
    al.get_by_label("Contraseña temporal").fill(clave); al.get_by_label("Contraseña nueva", exact=True).fill(CLAVE2); al.get_by_label("Repite la contraseña nueva").fill(CLAVE2); al.get_by_role("button", name="Guardar y continuar").click()
    al.get_by_role("button", name="Nuevo escritorio").first.click(); foto(al, "22-alumna-movil"); ok("la alumna no elige dueño ni medios que no tiene", al.locator("dialog [name=dueno], dialog [name=origen]").count() == 0)
    al.get_by_label("Iniciarlo al terminar").uncheck(); al.locator("dialog button[type=submit]").click(); expect(al.locator(".chapa", has_text="Parado")).to_be_visible(timeout=30000); foto(al, "23-alumna-tarjeta")
    ok("la alumna no ve Medios ni Apagado", al.get_by_role("link", name="Medios").count() + al.get_by_role("link", name="Apagado automático").count() == 0)

    a.get_by_role("link", name="Escritorios").click(); a.reload(); menu(a, "Equipo editado", "Cambiar de dueño"); a.get_by_label("Nuevo dueño").select_option(label="Ana Gil · SMX 1A"); foto(a, "24-dueno"); a.get_by_role("button", name="Cambiar", exact=True).click()
    expect(al.locator(".tarjeta", has_text="Equipo editado")).to_be_visible(timeout=15000); ok("el cambio de dueño le llega a la alumna", True)
    api(a, "POST", f"equipos/{e['id']}/dueno", dict(dueno=e["dueno"]))

    # Más de sesenta: se pintan poco a poco
    base = sql("SELECT * FROM escritorios WHERE nombre='Equipo editado'")[0]
    for n in range(150):
        f = {**base, "id": f"relleno{n:04}", "uuid": f"00000000-0000-4000-8000-{n:012}", "nombre": f"Relleno {n:03}", "volumen": f"vdi{INST}-relleno{n}", "disco2": "", "disco2_gb": 0, "servidor": 0, "portada": 0}
        sql(f"INSERT INTO escritorios({','.join(f)}) VALUES({','.join('?' * len(f))})", *f.values())
    a.get_by_role("link", name="Escritorios").click(); a.reload(); expect(a.locator(".tarjeta").first).to_be_visible(); a.wait_for_timeout(1500); n1 = a.locator(".tarjeta").count(); a.locator("[data-k=mas]").scroll_into_view_if_needed(); a.wait_for_timeout(1500); n2 = a.locator(".tarjeta").count()
    ok("con 153 escritorios pinta 60 y el resto al bajar", n1 == 60 and n2 >= 120, f"{n1} y luego {n2}")
    a.evaluate("scrollTo(0, 0)"); a.get_by_label("Buscar escritorios").fill("relleno 149"); expect(a.locator(".tarjeta")).to_have_count(1); ok("la búsqueda mira en todos", True); a.get_by_label("Buscar escritorios").fill("")
    sql("DELETE FROM escritorios WHERE id LIKE 'relleno%'")

    # Oscuro y móvil
    tema(a, "oscuro"); a.reload(); expect(a.locator(".tarjeta").first).to_be_visible(); foto(a, "30-oscuro"); a.get_by_role("button", name="Nuevo escritorio").first.click(); a.get_by_text("Instalar desde un CD").click(); a.locator("details.avanzado summary").click(); foto(a, "31-oscuro-nuevo"); a.keyboard.press("Escape")
    menu(a, "Equipo editado", "Editar"); foto(a, "32-oscuro-editar"); a.keyboard.press("Escape"); a.get_by_role("link", name="Medios").click(); foto(a, "33-oscuro-medios")
    a.set_viewport_size({"width": 390, "height": 844}); foto(a, "34-movil-medios"); a.get_by_role("button", name="Añadir un medio").click(); foto(a, "35-movil-medio"); a.keyboard.press("Escape"); a.get_by_role("link", name="Escritorios").click(); menu(a, "Equipo editado", "Editar"); foto(a, "36-movil-editar"); a.keyboard.press("Escape")
    ok("nada se sale por el lado en el móvil", a.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    for q in sql("SELECT id, estado FROM escritorios"):
        if q["estado"] == "listo": api(a, "POST", f"escritorios/{q['id']}/forzar")
    a.wait_for_timeout(4000)
    for q in sql("SELECT id FROM escritorios"): api(a, "DELETE", "escritorios/" + q["id"])
    a.wait_for_timeout(5000); [api(a, "DELETE", "medios/" + q["id"]) for q in sql("SELECT id FROM medios")]; a.wait_for_timeout(12000)
    ok("sin errores en la consola del navegador", not a.errores and not al.errores, str((a.errores + al.errores)[:4])); ok("todo eliminado", not sql("SELECT 1 FROM escritorios") and not sql("SELECT 1 FROM medios"))
print("FALLOS", malos); raise SystemExit(bool(malos))
