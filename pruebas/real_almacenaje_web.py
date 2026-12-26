"""Papelera, puntos, plantillas, espacio y copias desde un navegador real.
Antes: RAM=3072 bash pruebas/instancia.sh nueva almacenaje 8094. Uso: INSTANCIA=almacenaje PUERTO=8094 SIN_CAJA=1 ~/vdi/venv-pruebas/bin/python pruebas/real_almacenaje_web.py"""
import io, os, pathlib, secrets, subprocess, sys, time
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "almacenaje"), os.environ.get("PUERTO", "8094")
expect.set_options(timeout=20000)     # como al pulsar: con máquinas en marcha el panel puede tardar más de 5 s en pintar
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
CLAVE, malos = secrets.token_urlsafe(14), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    c = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES"); p = c.new_page(); p.set_default_timeout(20000); errores = []
    p.on("pageerror", lambda e: errores.append(str(e))); p.on("console", lambda x: errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)

    def api(metodo, ruta, cuerpo=None):
        r = c.request.fetch(f"{URL}/api/{ruta}", method=metodo, data=cuerpo if cuerpo is not None else {} if metodo == "POST" else None, headers={"Origin": URL})
        assert r.ok, (metodo, ruta, r.status, r.text())
        return r.json()

    def hasta(nombre, estado, limite=180):
        fin = time.time() + limite
        while time.time() < fin:
            e = next((e for e in api("GET", "estado")["escritorios"] if e["nombre"] == nombre), None)
            if (e and e["estado"]) == estado: return e
            time.sleep(0.4)
        raise AssertionError(f"{nombre}: {e and (e['estado'], e['aviso'])}")

    def foto(n, completa=False):
        p.wait_for_timeout(350); p.screenshot(path=FOTOS / f"{n}.png", full_page=completa)
        ancho = p.evaluate("document.documentElement.scrollWidth - innerWidth"); ok(f"«{n}» cabe a lo ancho", ancho <= 0, "" if ancho <= 0 else f"sobran {ancho}")

    def ir(vista): p.goto(f"{URL}/#{vista}"); p.wait_for_timeout(700)
    def menu(donde): donde.locator("summary[aria-label='Más opciones']").click()
    def tarjeta(n): return p.locator("article", has_text=n).first
    def pulsa(n, **x): p.get_by_role("button", name=n, exact=True, **x).last.click()

    api("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Marta Ruiz", clave=CLAVE))
    # Volver, restaurar y eliminar solo guardan algo si la papelera conserva: que no dependa de cómo venga la instancia.
    print("Papelera al empezar:", api("GET", "almacenaje/ajustes")["horas"], "horas", flush=True); api("POST", "almacenaje/ajustes", dict(horas=168))
    ana = api("POST", "personas", dict(usuario="ana", nombre="Ana Soler", grupo="SMX 1A", rol="alumno"))["id"]; leo = api("POST", "personas", dict(usuario="leo", nombre="Leo Vidal", grupo="SMX 1A", rol="alumno"))["id"]
    api("POST", "personas", dict(usuario="pau", nombre="Pau Ferrer", grupo="", rol="docente"))
    equipo = dict(plantilla="debian13xfce", ram=1024, cpu=2, red="internet")
    api("POST", "escritorios", dict(nombre="Redes", dueno=ana, encender=True, **equipo)); api("POST", "escritorios", dict(nombre="Ofimática", dueno=leo, encender=False, **equipo)); api("POST", "escritorios", dict(nombre="Diseño web", encender=False, **equipo))
    hasta("Redes", "listo"); ir(""); foto("01-escritorios")

    # Puntos
    menu(tarjeta("Ana Soler")); foto("02-menu"); pulsa("Puntos de recuperación"); d = p.locator("dialog").first
    d.get_by_label("Nombre del punto").fill("Antes de la práctica 3"); d.get_by_role("button", name="Guardar punto").click(); foto("03-aviso-parar"); pulsa("Parar y guardar")
    expect(d.get_by_text("Copiando el disco…")).to_be_visible(); expect(d.locator(".puntos li")).to_have_count(1, timeout=60000); ok("guardar un punto desde la web", "false" not in d.inner_text()); hasta("Redes", "listo"); p.wait_for_timeout(1500); foto("04-puntos")
    d.get_by_role("button", name="Volver", exact=True).click(); expect(p.locator("dialog").last).to_contain_text("se guarda en esta lista"); pulsa("Volver a este punto"); expect(d.locator(".puntos li")).to_have_count(2, timeout=60000); ok("volver deja un punto para arrepentirse", "Antes de volver" in d.inner_text()); hasta("Redes", "listo")
    d.get_by_role("button", name="Liberar espacio borrado").click(); expect(p.locator("#avisos div").last).to_be_visible(timeout=60000); d.get_by_role("button", name="Cerrar").click()
    menu(tarjeta("Leo Vidal")); pulsa("Puntos de recuperación"); d = p.locator("dialog").first; d.get_by_role("button", name="Ampliar").click(); p.get_by_label("Tamaño nuevo").select_option("40"); foto("05-ampliar"); p.locator("dialog").last.get_by_role("button", name="Ampliar", exact=True).click()
    expect(d.get_by_text("Tamaño: 40 GB")).to_be_visible(); ok("ampliar desde la web", True); d.get_by_role("button", name="Cerrar").click()
    tarjeta("Ana Soler").get_by_role("button", name="Información").click(); expect(p.locator("dialog .disco-info button")).to_be_visible(); foto("06-informacion"); p.get_by_role("button", name="Cerrar").click()
    menu(tarjeta("Ana Soler")); pulsa("Restaurar"); foto("07-restaurar"); pulsa("Cancelar")

    # Plantillas
    api("POST", "plantillas", dict(escritorio=hasta("Redes", "listo")["id"], nombre="Redes con Wireshark", detalle="Para las prácticas de primero")); hasta("Redes", "apagado", 240); ir("plantillas"); foto("10-plantillas")
    t = tarjeta("Redes con Wireshark"); menu(t); foto("11-menu-plantilla"); pulsa("Poner una portada")
    img = Image.new("RGB", (1200, 800), "#264653"); q = ImageDraw.Draw(img)
    for n in range(12): q.ellipse([n * 100, 200 + n % 3 * 120, n * 100 + 160, 360 + n % 3 * 120], fill=["#e9c46a", "#e76f51", "#2a9d8f"][n % 3])
    b = io.BytesIO(); img.save(b, "PNG"); p.get_by_label("Imagen").set_input_files(dict(name="x.png", mimeType="image/png", buffer=b.getvalue())); foto("12-portada"); pulsa("Usar esta imagen")
    expect(t.locator(".visor img")).to_be_visible(); p.wait_for_timeout(500); ok("la portada se ve", p.evaluate("document.querySelector('.visor img').naturalWidth") == 640)
    t.get_by_role("button", name="Compartir").click(); p.get_by_label("SMX 1A").check(); foto("13-compartir"); pulsa("Guardar"); expect(p.locator("dialog")).to_have_count(0)
    tid = next(x["id"] for x in api("GET", "estado")["plantillas"] if x["nombre"].startswith("Redes con")); ok("compartida con el grupo", api("GET", f"plantillas/{tid}/detalle")["compartido"] == [dict(con="grupo", valor="general/SMX 1A")])
    api("POST", "escritorios", {**equipo, "plantilla": tid, "nombre": "Wireshark", "dueno": ana, "encender": False}); hasta("Wireshark", "apagado")
    menu(t); pulsa("Cambiar el contenido"); foto("14-cambiar"); p.locator("dialog").get_by_label("Memoria").select_option("1024"); pulsa("Abrir en un escritorio"); hasta("Cambios: Redes con Wireshark", "listo"); expect(t.get_by_role("button", name="Publicar")).to_be_enabled(timeout=20000); foto("15-sin-publicar")
    t.get_by_role("button", name="Publicar").click(); foto("16-publicar"); pulsa("Publicar"); hasta("Cambios: Redes con Wireshark", "apagado", 240); expect(t.get_by_text("Versión 2")).to_be_visible(); ok("versión nueva publicada desde la web", True)
    menu(t); pulsa("Duplicar"); pulsa("Duplicar"); antes = time.time(); expect(tarjeta("Copia de Redes")).to_be_visible(); print(f"La copia aparece a los {time.time() - antes:.1f} s", flush=True); menu(tarjeta("Copia de Redes")); pulsa("Ocultar"); expect(tarjeta("Copia de Redes").get_by_text("Oculta")).to_be_visible(); menu(t); pulsa("Ver quién la usa"); uso = p.locator("dialog .arbol"); expect(uso).to_contain_text("Versión 2 (actual)"); expect(uso).to_contain_text("Ana Soler: Wireshark"); foto("17-uso"); pulsa("Cerrar"); foto("18-plantillas")
    ir(""); expect(p.get_by_label("Plantilla actualizada")).to_have_count(1); foto("19-novedad")
    ir("plantillas"); menu(t); pulsa("Eliminar"); expect(p.locator("dialog table")).to_be_visible(); foto("20-eliminar-plantilla"); p.locator("dialog .fuerte").click(); hasta("Wireshark", None); ir("papelera")
    expect(p.locator("tbody tr")).to_have_count(3, timeout=20000)
    api("DELETE", f"escritorios/{hasta('Diseño web', 'apagado')['id']}"); hasta("Diseño web", None); expect(p.locator("tbody tr")).to_have_count(4, timeout=20000); foto("21-papelera")
    p.locator("tr", has_text="Diseño web").get_by_role("button", name="Recuperar").click(); expect(p.locator("tbody tr")).to_have_count(3); hasta("Diseño web", "apagado"); ok("recuperar de la papelera", True)
    p.locator("tr", has_text="Plantilla con").get_by_role("button", name="Recuperar").click(); expect(p.get_by_text("La papelera está vacía")).to_be_visible(); foto("22-vacia"); ok("la plantilla vuelve con sus escritorios", bool(hasta("Wireshark", "apagado")))
    pulsa("Ajustes"); foto("23-ajustes"); p.get_by_label("Cuánto se guarda lo eliminado").select_option("720"); p.get_by_label("Puntos de recuperación automáticos").select_option("semana"); pulsa("Guardar"); expect(p.locator("dialog")).to_have_count(0); x = api("GET", "almacenaje/ajustes"); ok("ajustes guardados", (x["horas"], x["puntos"]["auto"]) == (720, "semana"))

    # Espacio
    subprocess.run(["virsh", "-c", "qemu:///system", "vol-create-as", "vdi", f"vdi{INST}-olvidado.qcow2", "1G", "--format", "qcow2"], check=True, capture_output=True); ir("almacenamiento"); expect(p.locator("tbody tr").first).to_be_visible(); foto("30-almacenamiento", True); pulsa("Personas"); foto("31-por-persona"); pulsa("Plantillas"); foto("32-por-plantilla")
    pulsa("Buscar discos sueltos"); p.locator("dialog input").check(); foto("33-sueltos"); pulsa("Borrar los marcados"); pulsa("Borrar"); expect(p.get_by_text("1 disco borrado.")).to_be_visible(); ok("disco suelto borrado", True)

    # Copias
    ir("copias"); foto("40-sin-copias"); api("POST", f"escritorios/{hasta('Redes', 'apagado')['id']}/encender"); hasta("Redes", "listo"); pulsa("Hacer una copia ahora"); expect(p.locator(".trabajo")).to_be_visible(); p.wait_for_timeout(2500); foto("41-copiando")
    # La página tiene otra tabla, plegada, con la última copia de cada escritorio: aquí cuentan las filas de las copias.
    copias = p.locator("tbody tr", has=p.get_by_role("button", name="Recuperar un escritorio"))
    expect(copias).to_have_count(1, timeout=180000); foto("42-copias"); ok("copia hecha desde la web", "Completa" in copias.inner_text(), copias.inner_text().replace("\n", " "))
    menu(copias); pulsa("Comprobar que está bien"); expect(p.get_by_text("Comprobada", exact=True)).to_be_visible(timeout=120000); ok("copia comprobada", True)
    p.get_by_role("button", name="Recuperar un escritorio").click(); foto("43-recuperar"); p.locator("dialog select").select_option(label="Leo Vidal: Ofimática"); pulsa("Recuperar"); expect(p.get_by_text("se ha recuperado")).to_be_visible(timeout=60000); ok("escritorio recuperado desde la web", True)
    pulsa("Ajustes"); p.get_by_label("Hacer copias automáticas").check(); foto("44-ajustes-copias"); p.get_by_label("Carpeta del servidor").fill("/no/existe"); pulsa("Guardar"); expect(p.get_by_role("alert").last).to_contain_text("no existe"); p.get_by_label("Carpeta del servidor").fill(""); pulsa("Guardar"); expect(p.get_by_text("Se hace sola cada día a las 03:00")).to_be_visible(); ok("copias programadas", True)
    p.locator(".rehacer summary").click(); foto("45-rehacer")

    # A su hora, sin que nadie lo pida
    en = time.localtime(time.time() + 60); api("POST", "copias/ajustes", dict(activa=True, cada="dia", dia=0, hora=time.strftime("%H:%M", en), conservar=7, carpeta="")); fin = time.time() + 170
    while time.time() < fin and not any(x["quien"] == "El portal" for x in api("GET", "copias")["copias"]): time.sleep(2)
    x = api("GET", "copias")["copias"][0]; ok("la copia programada se hace sola", x["quien"] == "El portal" and not x["saltados"], time.strftime("%X", time.localtime(x["cuando"])))
    ps = [q for e in api("GET", "estado")["escritorios"] for q in api("GET", f"discos/{e['id']}")["puntos"] if q["tipo"] == "auto"]; ok("los puntos automáticos se guardan solos", len(ps) >= 1, len(ps))

    # Oscuro y móvil
    p.evaluate("localStorage.setItem('tema','oscuro')"); p.reload()
    for n, v in ((50, "copias"), (51, "almacenamiento"), (52, "plantillas")): ir(v); foto(f"{n}-oscuro-{v}")
    api("DELETE", f"escritorios/{hasta('Diseño web', 'apagado')['id']}"); hasta("Diseño web", None); ir("papelera"); expect(p.locator("tbody tr")).to_have_count(1); foto("53-oscuro-papelera")
    ir(""); menu(tarjeta("Ana Soler")); pulsa("Puntos de recuperación"); expect(p.locator(".puntos li").first).to_be_visible(); foto("54-oscuro-puntos"); p.get_by_role("button", name="Cerrar").click()
    p.evaluate("localStorage.setItem('tema','claro')"); p.set_viewport_size({"width": 390, "height": 844}); p.reload()
    for n, v in ((60, "copias"), (61, "almacenamiento"), (62, "plantillas"), (63, "papelera")): ir(v); foto(f"{n}-movil-{v}", True)
    ir(""); menu(tarjeta("Ana Soler")); pulsa("Puntos de recuperación"); expect(p.locator(".puntos li").first).to_be_visible(); foto("64-movil-puntos")

    # Alumnado: sin papelera hasta que tira algo, y sin nada de gestión
    clave = api("POST", f"personas/{ana}/clave")["clave"]; c2 = nav.new_context(viewport={"width": 1200, "height": 800}, locale="es-ES"); a = c2.new_page(); a.set_default_timeout(20000); a.on("pageerror", lambda e: errores.append("alumna: " + str(e))); a.goto(URL)
    a.get_by_label("Usuario").fill("ana"); a.get_by_label("Contraseña").fill(clave); a.get_by_role("button", name="Entrar").click(); nueva = secrets.token_urlsafe(12)
    a.get_by_label("Contraseña temporal").fill(clave); a.get_by_label("Contraseña nueva", exact=True).fill(nueva); a.get_by_label("Repite la contraseña nueva").fill(nueva); a.get_by_role("button", name="Guardar y continuar").click()
    expect(a.locator("article")).to_have_count(2); ok("la alumna no ve secciones que no le tocan", sorted(a.locator("nav a").all_inner_texts()) == sorted(["Escritorios", "Cuaderno", "Tareas", "Prácticas", "Entregas", "Guardia", "Trabajos", "Ayuda"]), a.locator("nav a").all_inner_texts())
    a.locator("article", has_text="Redes").first.locator("summary[aria-label='Más opciones']").click(); a.get_by_role("button", name="Puntos de recuperación").click(); expect(a.locator(".puntos li").first).to_be_visible(); a.screenshot(path=FOTOS / "70-alumna.png")
    ok("sin errores de JavaScript", not errores, errores[:5]); nav.close()
print("TODO BIEN" if not malos else f"{malos} FALLOS"); sys.exit(bool(malos))
