"""Prueba real de las cuentas: sesiones, normas de contraseña, cuotas, proveedores, correo y mudanzas, en un navegador y contra una instancia recién creada
(RAM=1024 PAPELERA=no pruebas/instancia.sh nueva cuentas 8155). SOLO=sesion,normas… hace solo esos apartados. Las contraseñas se generan aquí y no se muestran.
Los proveedores y el correo son los simulados de servicios.py; SERVICIOS es el python que tiene las dependencias del portal."""
import atexit, json, os, pathlib, re, secrets, sqlite3, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "cuentas"), os.environ.get("PUERTO", "8155")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
SOLO, malos, CLAVE = [x for x in os.environ.get("SOLO", "").split(",") if x], 0, secrets.token_urlsafe(14)
CLAVES = {}
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def bd(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
    try:
        f = [dict(x) for x in db.execute(sql, a)]
        db.commit(); return f
    finally: db.close()
def ajuste(clave, valor): bd("INSERT INTO ajustes VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", clave, json.dumps(valor))
def hasta(f, segundos=60):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f(): return v
        time.sleep(0.3)
    return None

def servicios():
    """Los simulados, en marcha solo si hacen falta."""
    if not SRV:
        tmp = pathlib.Path(tempfile.mkdtemp()); SRV["_proc"] = subprocess.Popen([os.environ.get("SERVICIOS", sys.executable), "-m", "pruebas.servicios", str(tmp)], cwd=pathlib.Path(__file__).parents[1], stderr=subprocess.DEVNULL); atexit.register(SRV["_proc"].terminate)
        j = tmp / "servicios.json"; assert hasta(lambda: j.exists() and j.stat().st_size); time.sleep(.3); SRV.update(json.loads(j.read_text()))
    return SRV
SRV = {}
def cartas():
    with urllib.request.urlopen(SRV["cartas"]) as x: return json.load(x)
def enlace(texto): return re.search(r"https?://\S+", texto)[0]

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todas = []
    def persona(ancho=1360, alto=850, oscuro=False, movil=False):
        c = nav.new_context(viewport={"width": ancho, "height": alto}, locale="es-ES", timezone_id="Europe/Madrid", color_scheme="dark" if oscuro else "light", has_touch=movil, is_mobile=movil); p = c.new_page(); p.set_default_timeout(15000); p.errores = []; todas.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p
    def foto(p, n, **k):
        p.wait_for_timeout(350); p.screenshot(path=FOTOS / f"{n}.png", **k)
        ancho = p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if ancho > 0: ok(f"{n}: nada se sale por la derecha", False, f"{ancho} px")
    def pide(p, ruta, d=None, metodo="POST"):
        return p.evaluate("""([r, m, d]) => fetch('/api/' + r, { method: m, headers: m === 'GET' ? {} : { 'Content-Type': 'application/json' }, body: m === 'POST' ? JSON.stringify(d || {}) : undefined })
          .then(async (x) => ({ s: x.status, d: await x.json().catch(() => null) }))""", [ruta, metodo, d])
    def escribe(p, usuario, clave=None):
        p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(clave or CLAVES[usuario]); p.get_by_role("button", name="Entrar", exact=True).click()
    def entra(p, usuario, clave=None): p.goto(URL); escribe(p, usuario, clave); expect(p.locator(".marco")).to_be_visible()
    def ir(p, h): p.goto(URL + "/#" + h); expect(p.locator(".cinta")).to_be_visible(); p.wait_for_timeout(300)
    def menu(p, fila, op): p.locator("tr", has_text=fila).locator("details.menu summary").click(); p.locator("details[open]").get_by_role("button", name=op, exact=True).click()
    def crea(usuario, nombre, rol="alumno", grupo=""):
        """Cuenta con su contraseña ya elegida."""
        r = pide(a, "personas", dict(usuario=usuario, nombre=nombre, rol=rol, grupo=grupo)); assert r["s"] == 201, r
        p = persona(); p.goto(URL); assert pide(p, "entrar", dict(usuario=usuario, clave=r["d"]["clave"]))["s"] == 200
        CLAVES[usuario] = secrets.token_urlsafe(12) + "aB1!"; assert pide(p, "clave", dict(actual=r["d"]["clave"], nueva=CLAVES[usuario]))["s"] == 200
        pide(p, "salir"); p.context.close(); todas.remove(p); return r["d"]["id"]

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Marta Jefa"); a.get_by_label("Usuario").fill("marta")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".marco")).to_be_visible(); CLAVES["marta"] = CLAVE
    luis, eva, pep, gina = crea("luis", "Luis Gil", grupo="SMX 1A"), crea("eva", "Eva Paz", grupo="SMX 1A"), crea("pep", "Pep Mas", "docente"), crea("gina", "Gina Rius", "gestor")
    r = pide(a, "grupos/docentes", dict(categoria="general", nombre="SMX 1A", personas=[pep])); assert r["s"] == 200, r

    def sesion():
        ir(a, "acceso"); foto(a, "s01-acceso"); c = a.locator("article", has_text="Sesiones"); ok("de fábrica: 12 horas y dos horas sin tocar nada", "12 horas" in c.inner_text() and "2 horas" in c.inner_text())
        c.get_by_role("button", name="Cambiar").click(); foto(a, "s02-ajuste"); a.get_by_label("Volver a entrar cada").select_option("8"); a.get_by_label("Cerrar si nadie toca nada durante").select_option("60"); a.get_by_role("button", name="Guardar").click()
        expect(c).to_contain_text("8 horas"); ok("se cambia desde el portal", json.loads(bd("SELECT valor FROM ajustes WHERE clave='sesion'")[0]["valor"]) == dict(horas=8, inactiva=60))
        ajuste("sesion", dict(horas=8, inactiva=1))             # un minuto, para no esperar una hora
        bd("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','categoria','general')")
        p = persona(); entra(p, "luis"); r = pide(p, "escritorios", dict(nombre="Prácticas", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True)); ok("un escritorio de verdad", r["s"] == 201, r["d"]); i = r["d"]["id"]
        ok("arranca", hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='listo'", i), 120))
        p.goto(f"{URL}/consola?id={i}"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=60000)
        caja = p.locator("#pantalla canvas").bounding_box(); t = time.time()
        while time.time() - t < 75: p.mouse.move(caja["x"] + 100 + (time.time() - t) * 3, caja["y"] + 150); p.wait_for_timeout(3000)
        ok("usando el escritorio no se cierra ni avisa", p.locator("#estado").inner_text() == "Conectado" and p.locator("dialog").count() == 0)
        aviso = p.get_by_role("dialog", name="¿Sigues ahí?"); expect(aviso).to_be_visible(timeout=60000); foto(p, "s03-aviso-consola"); aviso.get_by_role("button", name="Seguir aquí").click(); expect(aviso).to_have_count(0)
        ok("con «Seguir aquí» no se corta la pantalla", p.locator("#estado").inner_text() == "Conectado")
        otra = p.context.new_page(); otra.set_default_timeout(15000); otra.goto(URL + "/#api"); expect(otra.locator(".cinta")).to_be_visible()
        t = time.time()
        while time.time() - t < 65: otra.mouse.move(200 + (time.time() - t), 300); otra.wait_for_timeout(3000)
        ok("en otra pestaña hay alguien: la consola no molesta", p.locator("dialog").count() == 0 and p.locator("#estado").inner_text() == "Conectado"); otra.close()
        p.get_by_label("Usuario").wait_for(timeout=120000); expect(p.locator(".nota.guia")).to_contain_text("hacía rato que no tocabas nada"); foto(p, "s04-entrada-tras-cierre")
        ok("nadie delante: se cierra", not bd("SELECT 1 FROM sesiones WHERE persona=? AND caduca>unixepoch()", luis)); ok("el escritorio sigue en marcha", bool(bd("SELECT 1 FROM escritorios WHERE id=? AND estado='listo'", i)))
        escribe(p, "luis"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000); ok("vuelve a su escritorio", p.url.endswith("/consola?id=" + i), p.url); foto(p, "s05-de-vuelta")
        # Otra persona en el mismo ordenador no acaba en la página de la anterior
        p.get_by_label("Usuario").wait_for(timeout=120000); escribe(p, "eva"); expect(p.locator(".marco")).to_be_visible(); p.wait_for_timeout(1500); ok("si entra otra persona, va a su portal", "/consola" not in p.url and "Eva Paz" in p.locator(".yo").inner_text(), p.url)
        # Salir a propósito no deja rastro
        p.get_by_role("button", name="Salir", exact=True).click(); expect(p.get_by_label("Usuario")).to_be_visible(); ok("al salir a propósito no dice que se ha cerrado", p.locator(".nota.guia").count() == 0)
        p.context.close(); todas.remove(p)
        # La duración tiene un final: antes, con la contraseña se sigue sin perder lo que haya a medias
        ajuste("sesion", dict(horas=8, inactiva=0)); d = persona(390, 800, oscuro=True, movil=True); entra(d, "pep"); ir(d, "avisos"); bd("UPDATE plazos SET fin=unixepoch()+75 WHERE huella IN(SELECT huella FROM sesiones WHERE persona=?)", pep); bd("UPDATE sesiones SET caduca=unixepoch()+75 WHERE persona=?", pep); d.reload(); expect(d.locator(".cinta")).to_be_visible()
        d.get_by_role("button", name="Nuevo aviso").click(); d.get_by_label("Título").fill("Traed el portátil"); fin = d.get_by_role("dialog", name="Tu sesión está a punto de acabar"); expect(fin).to_be_visible(timeout=60000); foto(d, "s06-fin-movil-oscuro")
        fin.get_by_label("Tu contraseña").fill("no es esta"); fin.get_by_role("button", name="Seguir").click(); expect(fin.get_by_role("alert")).to_contain_text("no es correcta"); fin.get_by_label("Tu contraseña").fill(CLAVES["pep"]); fin.get_by_role("button", name="Seguir").click(); expect(fin).to_have_count(0)
        ok("sigue con lo que tenía a medias", d.get_by_label("Título").input_value() == "Traed el portátil"); q = pide(d, "acceso/sesion", metodo="GET")["d"]; ok("y vuelve a contar desde cero", q["fin"] > 28000, q)
        # Si se acaba, vuelve al mismo apartado
        d.keyboard.press("Escape"); d.get_by_role("button", name="Descartar").click(); bd("DELETE FROM sesiones WHERE persona=?", pep); d.get_by_label("Usuario").wait_for(timeout=20000); foto(d, "s07-entrada-movil"); escribe(d, "pep"); expect(d.locator(".cinta")).to_contain_text("Avisos"); ok("vuelve al mismo apartado", d.url.endswith("#avisos"), d.url)
        ajuste("sesion", dict(horas=12, inactiva=120)); a.goto(URL); escribe(a, "marta"); expect(a.locator(".marco")).to_be_visible(); x = pide(a, f"escritorios/{i}", metodo="DELETE"); ok("limpia", x["s"] in (200, 202), x["d"])

    def normas():
        ir(a, "personas/categorias"); menu(a, "General", "Normas de contraseña"); foto(a, "n01-normas")
        a.get_by_label("Números, como mínimo").fill("2"); a.get_by_label("Sin repetir las últimas").fill("3"); a.get_by_role("button", name="Guardar").click(); expect(a.locator("tr", has_text="General")).to_contain_text("2 números")
        menu(a, "General", "Normas de contraseña"); a.get_by_label("Para", exact=True).select_option("docente"); expect(a.get_by_label("Longitud mínima")).to_be_disabled(); a.get_by_label("Con normas distintas de las de la categoría").check(); a.get_by_label("Longitud mínima").fill("16"); foto(a, "n02-normas-docente"); a.get_by_role("button", name="Guardar").click()
        expect(a.locator("tr", has_text="General")).to_contain_text("Normas propias: docente"); foto(a, "n03-categorias")
        # Pedir contraseñas nuevas a un grupo, desde el móvil de su docente
        d = persona(390, 800, oscuro=True, movil=True); entra(d, "pep"); ir(d, "personas"); foto(d, "n04-docente-movil", full_page=True)
        l = persona(); entra(l, "luis")
        ir(a, "personas/grupos"); menu(a, "SMX 1A", "Pedir que cambien la contraseña"); foto(a, "n05-pedir"); a.get_by_role("button", name="Pedirla").click(); expect(a.locator("#avisos")).to_contain_text("Pedida a 2 cuentas")
        l.reload(); expect(l.locator(".marco")).to_be_visible(); ok("a media clase no se corta", True)
        ir(a, "personas"); expect(a.locator("tr", has_text="Luis Gil")).to_contain_text("Elegirá contraseña al entrar"); foto(a, "n06-lista")
        l.get_by_role("button", name="Salir", exact=True).click(); escribe(l, "luis"); expect(l.get_by_label("Contraseña actual")).to_be_visible(); ok("dice por qué y qué normas hay", "Te han pedido" in l.locator("body").inner_text() and "2 números" in l.locator("body").inner_text()); foto(l, "n07-elegir")
        def pone(c): l.get_by_label("Contraseña actual").fill(CLAVES["luis"]); l.get_by_label("Contraseña nueva", exact=True).fill(c); l.get_by_label("Repite la contraseña nueva").fill(c); l.get_by_role("button", name="Guardar y continuar").click()
        pone("sin numeros aqui"); expect(l.get_by_role("alert")).to_contain_text("2 números"); nueva = secrets.token_urlsafe(9) + " 1 y 2"; pone(nueva); expect(l.locator(".marco")).to_be_visible(); CLAVES["luis"] = nueva; ok("elige la suya y entra", True)
        r = pide(l, "clave", dict(actual=nueva, nueva=nueva)); ok("no puede repetirla", r["s"] == 400, r)
        # Cerrar las sesiones de otra persona
        ir(d, "personas"); d.locator("tr, .ficha, li", has_text="Luis Gil").locator("details.menu summary").first.click(); foto(d, "n09-menu-movil"); d.locator("details[open]").get_by_role("button", name="Cerrar sus sesiones").click(); l.get_by_label("Usuario").wait_for(timeout=30000); ok("cerradas desde el móvil del docente: Luis sale solo", True); foto(l, "n08-sesion-cerrada")
        for x in ("", "/docente"): pide(a, "categorias/general/politica" + x, dict(largo=10, minuscula=0, mayuscula=0, numero=0, simbolo=0, sin_usuario=True, dias=0, ultimas=0, **({"propia": False} if x else {})))
        pide(a, "personas/claves", dict(a="todos", no=True))
        for x in (d, l): x.context.close(); todas.remove(x)

    def cuotas():
        bd("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','categoria','general')")
        ir(a, "personas"); menu(a, "Pep Mas", "Cuota"); d = a.get_by_role("dialog"); d.get_by_label("De usar y tirar, contados aparte", exact=True).fill("2"); d.get_by_label("Escritorios que puede crear", exact=True).fill("5")
        d.get_by_label("Personas en cada despliegue", exact=True).fill("1"); d.get_by_label("Escritorios en cada despliegue", exact=True).fill("3"); foto(a, "c01-cuota"); d.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0)
        q = pide(a, f"cuotas?ambito=persona&clave={pep}", metodo="GET")["d"]["cuota"]; ok("la cuota queda guardada", (q["escritorios"], q["temporales"], q["en_despliegue"], q["gente_despliegue"]) == (5, 2, 3, 1), q)
        p = persona(390, 800, oscuro=True, movil=True); entra(p, "pep"); r = pide(p, "escritorios", dict(nombre="Prueba rápida", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False, temporal=True)); ok("un escritorio de usar y tirar", r["s"] == 201, r["d"]); t = r["d"]["id"]
        p.locator(".yo").click(); expect(p.locator(".mi-cuota")).to_contain_text("De usar y tirar"); expect(p.locator(".mi-cuota")).to_contain_text("1 de 2"); p.locator(".mi-cuota").scroll_into_view_if_needed(); foto(p, "c02-lo-que-usas-movil")
        hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='apagado'", t)); r = pide(p, "despliegues", dict(nombre="Redes", para=[dict(con="grupo", valor="general/SMX 1A")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")], visible=True)); ok("un despliegue para más gente de la permitida no se crea, y dice el tope", r["s"] in (400, 403, 409) and "máximo en cada despliegue es de 1" in str(r["d"]), r)
        ok("y no deja nada a medias", not bd("SELECT 1 FROM despliegues")); pide(p, f"escritorios/{t}", metodo="DELETE"); pide(a, "cuotas", dict(ambito="persona", clave=str(pep), cuota={})); p.context.close(); todas.remove(p)

    def proveedores():
        s = servicios(); ir(a, "acceso"); a.get_by_role("button", name="Cambiar dirección").click(); a.get_by_role("dialog").get_by_role("button", name="Guardar").click(); expect(a.locator("dialog")).to_have_count(0)
        a.get_by_role("button", name="Añadir", exact=True).click(); a.get_by_role("dialog").get_by_role("button", name=re.compile("^SAML")).click(); d = a.get_by_role("dialog")
        ok("de fábrica, como mucho docente", d.locator("[name=rol_maximo]").input_value() == "docente"); ok("y al salir se cierra también la otra web", d.locator("[name=salir]").count() == 1 and d.locator("[name=salir]").is_checked())
        d.evaluate("d => d.querySelectorAll('details').forEach((x) => { x.open = true; })"); d.locator("[name=atributo_grupos]").fill("grupos"); d.locator("[name=nombre]").fill("el portal educativo"); d.locator("[name=metadatos_url]").fill(s["saml"] + "/metadatos"); d.locator("[name=rol]").select_option("alumno"); d.locator("[name=rol_maximo]").select_option("alumno")
        d.get_by_role("button", name="Añadir regla").click(); d.get_by_label("Grupo o valor en el directorio").fill("profes"); d.get_by_label("Tipo de cuenta", exact=True).select_option("docente"); d.get_by_role("button", name="Guardar", exact=True).click(); expect(d.get_by_role("alert")).to_contain_text("máximo"); foto(a, "p01-tope")
        ok("una regla por encima del máximo no se guarda", True); d.locator("[name=rol_maximo]").select_option("docente"); d.locator("[name=mudanza]").check(); d.evaluate("x => x.scrollTo(0, 400)"); foto(a, "p02-proveedor"); d.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0); foto(a, "p03-acceso", full_page=True)
        # Entra por primera vez: ya tenía cuenta, con un escritorio
        bd("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','categoria','general')"); p = persona(); entra(p, "luis"); r = pide(p, "escritorios", dict(nombre="De antes", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)); i = r["d"]["id"]; hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='apagado'", i))
        p.get_by_role("button", name="Salir", exact=True).click(); p.get_by_role("link", name="Entrar con el portal educativo").click(); p.get_by_role("button", name="Seguir").click(); expect(p.get_by_label("Usuario de antes")).to_be_visible(); foto(p, "p04-antes")
        ok("administración ve quién falta por contestar", [x["usuario"] for x in pide(a, "acceso/mudanzas", metodo="GET")["d"]["esperan"]] == ["gil"])
        def trae(c): p.get_by_label("Usuario de antes").fill("luis"); p.get_by_label("Contraseña de antes").fill(c); p.get_by_role("button", name="Traer lo mío").click()
        trae("no es esta"); expect(p.get_by_role("alert")).to_contain_text("no son de ninguna cuenta"); trae(CLAVES["luis"]); expect(p.locator(".marco")).to_be_visible(); expect(p.locator("main")).to_contain_text("De antes"); foto(p, "p05-traido")
        ok("la de antes queda desactivada", bd("SELECT activa FROM personas WHERE id=?", luis) == [{"activa": 0}])
        # Salir de aquí es salir también de allí
        visto = []; p.on("request", lambda q: visto.append(q.url) if q.is_navigation_request() else None); p.get_by_role("button", name="Salir", exact=True).click(); expect(p.get_by_label("Usuario")).to_be_visible(); p.wait_for_timeout(500)
        ok("pasa por la salida del proveedor (firmada) y vuelve a la entrada", any("/slo?SAMLRequest=" in x and "Signature=" in x for x in visto) and p.url.rstrip("/").split("#")[0].rstrip("/") == URL, p.url)
        # Códigos: se ven y se anulan
        e = persona(390, 800, oscuro=True, movil=True); entra(e, "eva"); r = pide(e, "acceso/mudanza/salida", dict(clave=CLAVES["eva"])); assert r["s"] == 201, r
        ir(a, "acceso"); a.locator("article", has_text="Paso de una cuenta a otra").get_by_role("button", name="Ver").click(); d = a.get_by_role("dialog"); expect(d).to_contain_text("eva"); foto(a, "p06-mudanzas"); d.get_by_role("button", name="Anular").click(); expect(a.get_by_role("dialog")).to_contain_text("Anulado"); a.get_by_role("dialog").get_by_role("button", name="Cerrar").click()
        ok("un código anulado ya no vale", pide(p, "salir")["s"] in (200, 401) and not bd("SELECT 1 FROM fichas WHERE tipo='mudanza'"))
        # La pregunta, en el móvil y en oscuro
        bd("UPDATE personas SET mudar=1, activa=1 WHERE usuario='eva'"); e.reload(); expect(e.get_by_label("Usuario de antes")).to_be_visible(); foto(e, "p07-antes-movil"); e.get_by_role("button", name="No tenía cuenta").click(); expect(e.locator(".marco")).to_be_visible(); ok("«No tenía cuenta» y dentro", bd("SELECT mudar FROM personas WHERE usuario='eva'") == [{"mudar": 0}])
        bd("UPDATE personas SET activa=1 WHERE id=?", luis); pide(a, f"escritorios/{i}", metodo="DELETE")
        for x in (p, e): x.context.close(); todas.remove(x)

    def correo():
        s = servicios(); ir(a, "acceso")
        if a.get_by_role("button", name="Cambiar dirección").count(): a.get_by_role("button", name="Cambiar dirección").click(); a.get_by_role("dialog").get_by_role("button", name="Guardar").click(); expect(a.locator("dialog")).to_have_count(0)
        r = pide(a, "acceso/ajustes/correo", dict(servidor="127.0.0.1", puerto=s["smtp"], cifrado="no", remitente="pupitre@centro.test")); assert r["s"] == 200, r
        bd("UPDATE personas SET correo='marta@centro.test' WHERE usuario='marta'"); a.reload(); expect(a.locator(".cinta")).to_be_visible(); a.get_by_role("button", name="Correo obligatorio").click(); d = a.get_by_role("dialog"); ok("administración no está en la lista: nunca se queda fuera", d.locator("input[type=checkbox]").count() == 3 and "Administración" not in d.inner_text())
        d.get_by_label("Alumnado").check(); d.get_by_label("Docente").check(); foto(a, "m01-obligatorio"); d.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0); ok("antes de exigirlo, comprueba que el correo sale", any("marta@centro.test" in x["para"] for x in cartas()))
        ir(a, "acceso"); foto(a, "m02-acceso", full_page=True)
        p = persona(390, 800, oscuro=True, movil=True); p.goto(URL); escribe(p, "eva"); expect(p.get_by_role("heading", name="Tu correo")).to_be_visible(); foto(p, "m03-tu-correo-movil"); p.get_by_role("button", name="Ahora no").click(); expect(p.locator(".marco")).to_be_visible(); ok("puede dejarlo para luego", True)
        d = persona(); d.goto(URL); escribe(d, "pep"); d.get_by_label("Correo", exact=True).fill("pep@centro.test"); c = d.get_by_label("Tu contraseña"); c.fill(CLAVES["pep"]) if c.count() else None; d.get_by_role("button", name="Enviarme el enlace").click(); expect(d.get_by_role("heading", name="Mira tu correo")).to_be_visible(); foto(d, "m04-mira")
        carta = hasta(lambda: next((x for x in cartas() if "pep@centro.test" in x["para"]), None)); o = d.context.new_page(); o.goto(enlace(carta["texto"])); o.wait_for_timeout(800)
        b = o.get_by_role("button", name=re.compile("onfirmar")); b.first.click() if b.count() else None; hasta(lambda: bd("SELECT 1 FROM personas WHERE id=? AND correo='pep@centro.test'", pep), 15); expect(o.locator(".marco")).to_be_visible(); foto(o, "m05-confirmado"); o.close()
        ya = d.get_by_role("button", name="Ya lo he abierto"); ya.click() if ya.count() else None; expect(d.locator(".marco")).to_be_visible(); ok("confirma y sigue", bd("SELECT correo FROM personas WHERE id=?", pep) == [{"correo": "pep@centro.test"}])
        g = persona(); entra(g, "gina"); ok("a gestión, que no se ha marcado, no se le pide", True)
        pide(a, "acceso/ajustes/correo_obligatorio", dict(roles=[])); [(x.context.close(), todas.remove(x)) for x in (p, d, g)]

    def api():
        ir(a, "api"); a.get_by_role("heading", name="Todo lo que puedes pedir").scroll_into_view_if_needed(); foto(a, "a01-api")
        with a.expect_download() as b: a.get_by_role("link", name="Descargar en OpenAPI").click()
        x = json.loads(pathlib.Path(b.value.path()).read_text()); ok("se descarga la descripción", x["openapi"] == "3.1.0" and "/api/escritorios" in x["paths"] and b.value.suggested_filename == "pupitre-openapi.json", len(x["paths"]))

    def eliminar():
        i = crea("tom", "Tom Vila", "docente"); bd("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('detom','Redes con Tom','no-existe','lista',1,?)", i); bd("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d-tom','Práctica 3',?,'general',1)", i)
        ir(a, "personas"); menu(a, "Tom Vila", "Eliminar"); d = a.get_by_role("dialog"); expect(d).to_contain_text("Pasa a ser tuyo: plantillas (Redes con Tom), despliegues (Práctica 3)"); foto(a, "e01-eliminar"); d.get_by_role("button", name="Eliminar", exact=True).click()
        ok("lo que se comparte pasa a quien elimina", hasta(lambda: not bd("SELECT 1 FROM personas WHERE id=?", i), 30) and bd("SELECT p.dueno a, d.dueno b FROM plantillas p, despliegues d WHERE p.id='detom' AND d.id='d-tom'") == [{"a": 1, "b": 1}])
        bd("DELETE FROM plantillas WHERE id='detom'"); bd("DELETE FROM despliegues WHERE id='d-tom'")

    for f in (sesion, normas, cuotas, proveedores, correo, api, eliminar):
        if not SOLO or f.__name__ in SOLO:
            print("==", f.__name__, flush=True)
            try: f()
            except Exception:
                for n, p in enumerate(todas): p.screenshot(path=FOTOS / f"zz-fallo-{n}.png")
                raise
    for p in todas: ok("sin errores en la página", not p.errores, p.errores[:3])
    nav.close()
print("FALLOS:", malos); sys.exit(bool(malos))
