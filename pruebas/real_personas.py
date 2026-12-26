"""Prueba real de «personas»: navegador y escritorios de verdad contra una instancia propia (pruebas/instancia.sh nueva personas 8091).
Las claves se generan aquí y no se muestran."""
import json, os, pathlib, secrets, sqlite3, subprocess, sys, time
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "personas"), os.environ.get("PUERTO", "8091")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, t0 = Motor("vdi" + INST), 0, time.time()
CLAVE = secrets.token_urlsafe(14)
nuevas = {}
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def bd(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    try: return [dict(f) for f in db.execute(sql, a)]
    finally: db.close()
def mias():       # el motor ve también las de otras instancias: se cuentan solo las de esta
    return {d.name() for d in m.c.listAllDomains(1) if d.name().startswith(f"vdi{INST}-")}
def hasta(f, segundos=60):
    fin = time.time() + segundos
    while time.time() < fin:
        if v := f(): return v
        time.sleep(0.3)
    return None

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    def persona(ancho=1360):
        c = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES", timezone_id="Europe/Madrid"); p = c.new_page(); p.set_default_timeout(15000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text and "HTTP Authentication failed" not in x.text else None)
        return p
    def foto(p, n, **k): p.wait_for_timeout(350); p.screenshot(path=FOTOS / f"p{n}.png", **k)
    def pide(p, ruta, d=None, metodo="POST"):
        return p.evaluate("""([r, m, d]) => fetch('/api/' + r, { method: m, headers: m === 'GET' ? {} : { 'Content-Type': 'application/json' }, body: m === 'POST' ? JSON.stringify(d || {}) : undefined })
          .then(async (x) => ({ s: x.status, d: await x.json().catch(() => null) }))""", [ruta, metodo, d])
    def entrar(p, usuario, clave):
        p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(clave); p.get_by_role("button", name="Entrar").click()
    def estrena(p, usuario):
        entrar(p, usuario, nuevas[usuario]); p.get_by_label("Contraseña temporal").fill(nuevas[usuario]); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE + "x"); p.get_by_label("Repite la contraseña nueva").fill(CLAVE + "x")
        p.get_by_role("button", name="Guardar y continuar").click(); expect(p.locator(".marco")).to_be_visible()
    def ir(p, h): p.goto(URL + "/#" + h); expect(p.locator(".cinta")).to_be_visible(); p.wait_for_timeout(300)
    def menu(p, fila, op): p.locator("tr", has_text=fila).locator("details.menu summary").click(); p.locator("details[open]").get_by_role("button", name=op, exact=True).click()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Marta Jefa"); a.get_by_label("Usuario").fill("marta")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".marco")).to_be_visible()

    # Grupos y categorías
    ir(a, "personas/grupos"); foto(a, "01-grupos-vacio"); a.get_by_role("button", name="Nuevo grupo").click(); a.get_by_label("Nombre").fill("SMX 1A"); a.get_by_label("Descripción").fill("Sistemas, primer curso"); a.get_by_role("button", name="Crear grupo").click()
    expect(a.locator("tbody tr")).to_have_count(1); ok("crea un grupo", True)
    ir(a, "personas/categorias"); a.get_by_role("button", name="Nueva categoría").click(); a.get_by_label("Nombre").fill("Institut Nord"); a.get_by_role("button", name="Crear categoría").click(); expect(a.locator("tr", has_text="Institut Nord")).to_be_visible(); foto(a, "02-categorias")

    # Alta por CSV guardado por Excel (windows-1252 y punto y coma)
    ir(a, "personas"); a.locator("summary", has_text="CSV").click(); a.get_by_role("button", name="Crear cuentas desde un CSV").click(); foto(a, "03-csv")
    csv = "nombre;usuario;grupo;rol;categoria\r\nAna Muñoz;;smx 1a;;\r\nLuis Gil;luis;SMX 1A;alumno;\r\nEva Paz;eva;SMX 1A;;\r\nPep Mas;pep;;docente;\r\nGina Rius;gina;;gestor;\r\nNora Vila;nora;;;Institut Nord\r\nMala Fila;MAL USUARIO;;;\r\nOtra Jefa;otra;;admin;\r\n" + "".join(f"Persona {i:02};persona{i:02};SMX 2B;;\r\n" for i in range(20))
    a.get_by_label("Archivo CSV").set_input_files({"name": "altas.csv", "mimeType": "text/csv", "buffer": csv.encode("cp1252")}); a.wait_for_timeout(300); a.get_by_role("button", name="Revisar").click()
    expect(a.locator("dialog tbody tr")).to_have_count(28); expect(a.locator("dialog .chapa.error")).to_have_count(2); ok("vista previa sin crear nada", len(bd("SELECT id FROM personas")) == 1 and "Muñoz" in a.locator("dialog").inner_text()); foto(a, "04-previa")
    t = time.time(); a.get_by_role("button", name="Crear 26 cuentas").click(); d = a.get_by_role("dialog", name="Cuentas creadas"); expect(d).to_be_visible(timeout=60000); ok("26 cuentas creadas", d.locator("tbody tr").count() == 26, f"{time.time()-t:.1f} s")
    with a.expect_download() as x: d.get_by_role("button", name="Descargar CSV").click()
    for l in pathlib.Path(x.value.path()).read_text("utf-8-sig").splitlines()[1:]: c = [y.strip('"') for y in l.split(";")]; nuevas[c[0]] = c[3]
    ok("claves descargadas", len(nuevas) == 26 and all(nuevas.values()) and "ana.munoz" in nuevas); a.keyboard.press("Escape"); ok("Escape no las cierra sin querer", d.is_visible()); d.get_by_role("button", name="Ya las he guardado").click()
    expect(a.locator("tbody tr")).to_have_count(27); foto(a, "05-cuentas")
    ok("el grupo escrito de otra forma es el mismo", {x["grupo"] for x in bd("SELECT grupo FROM personas WHERE usuario IN('ana.munoz','luis')")} == {"SMX 1A"})

    # Docente de un grupo
    ir(a, "personas/grupos"); a.locator("tr", has_text="SMX 1A").get_by_role("button", name="Asignar").click(); a.get_by_label("Pep Mas (pep)").check(); a.get_by_role("button", name="Guardar").click(); expect(a.locator("tr", has_text="SMX 1A")).to_contain_text("Pep Mas"); foto(a, "06-grupos")
    doc = persona(); estrena(doc, "pep"); ir(doc, "personas"); expect(doc.locator("tbody tr")).to_have_count(4); ok("el docente solo ve su grupo", "Persona 01" not in doc.locator("table").inner_text()); foto(doc, "07-docente")

    # Editar, normas de contraseña y secundarios
    ir(a, "personas"); a.get_by_label("Buscar personas").fill("munoz"); expect(a.locator("tbody tr")).to_have_count(1); menu(a, "Ana Muñoz", "Editar"); a.get_by_label("Nombre").fill("Ana Muñoz Gil"); a.locator("dialog").get_by_role("checkbox", name="SMX 2B").check(); foto(a, "08-editar"); a.get_by_role("button", name="Guardar").click()
    expect(a.locator("tr", has_text="Ana Muñoz Gil")).to_contain_text("y SMX 2B"); ok("edita nombre y otro grupo", bd("SELECT que FROM registro ORDER BY id DESC LIMIT 1")[0]["que"].endswith("nombre, otros grupos SMX 2B")); a.get_by_label("Buscar personas").fill("")
    ir(a, "personas/categorias"); menu(a, "Institut Nord", "Normas de contraseña"); a.get_by_label("Longitud mínima").fill("14"); a.get_by_label("Símbolos, como mínimo").fill("1"); foto(a, "09-normas"); a.get_by_role("button", name="Guardar").click(); expect(a.locator("tr", has_text="Institut Nord")).to_contain_text("14 caracteres")
    no = persona(); entrar(no, "nora", nuevas["nora"]); expect(no.get_by_text("Al menos 14 caracteres, con un símbolo")).to_be_visible(); no.get_by_label("Contraseña temporal").fill(nuevas["nora"]); no.get_by_label("Contraseña nueva", exact=True).fill("sinsimbolos1234"); no.get_by_label("Repite la contraseña nueva").fill("sinsimbolos1234")
    no.get_by_role("button", name="Guardar y continuar").click(); expect(no.get_by_role("alert")).to_contain_text("no vale"); ok("las normas se enseñan y se cumplen", True); no.context.close()

    # Cuotas con escritorios reales
    ir(a, "personas/categorias"); a.locator("tr", has_text="Alumnado").get_by_role("button", name="Cambiar").click(); foto(a, "10-cuota-rol"); a.get_by_label("En marcha a la vez").fill("1"); a.get_by_role("button", name="Guardar").click(); expect(a.locator("tr", has_text="Alumnado")).to_contain_text("en marcha a la vez: 1")
    ids = {x["usuario"]: x["id"] for x in bd("SELECT id, usuario FROM personas")}
    ir(a, "personas"); a.get_by_label("Buscar personas").fill("luis"); menu(a, "Luis Gil", "Cuota"); foto(a, "11-cuota-persona"); a.get_by_label("Escritorios que puede crear", exact=True).fill("2"); a.get_by_role("button", name="Guardar").click(); expect(a.locator("dialog")).to_have_count(0)
    ir(a, "personas/grupos"); menu(a, "SMX 1A", "Cuota y límites"); foto(a, "12-cuota-grupo"); a.get_by_role("button", name="Cancelar").click()
    # La plantilla se comparte por la base: el diálogo de compartir es de otra parte
    db = sqlite3.connect(DATOS / "portal.db"); db.execute("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','categoria','general')"); db.commit(); db.close()
    lu = persona(); estrena(lu, "luis"); base = dict(plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
    r = [pide(lu, "escritorios", {**base, "nombre": n, "encender": i == 0}) for i, n in enumerate(("Uno", "Dos", "Tres"))]
    ok("puede crear dos y no tres", [x["s"] for x in r] == [201, 201, 409], r[2]["d"]["error"]); uno, dos = r[0]["d"]["id"], r[1]["d"]["id"]
    e = hasta(lambda: next((x for x in bd("SELECT * FROM escritorios WHERE id=?", uno) if x["estado"] == "listo"), None), 90); ok("escritorio real en marcha", bool(e) and e["uuid"] in m.en_marcha())
    hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='apagado'", dos)); r = pide(lu, f"escritorios/{dos}/encender"); ok("no deja encender el segundo", r["s"] == 409 and len(mias()) == 1, r["d"]["error"])
    lu.reload(); lu.locator(".cuenta-yo").click(); expect(lu.locator(".medida-propia").first).to_be_visible(); foto(lu, "13-mi-cuenta"); ok("ve su cuota", "1 de 1" in lu.locator(".mi-cuota").inner_text(), lu.locator(".mi-cuota").inner_text().replace("\n", " ")[:150]); lu.get_by_role("button", name="Cerrar", exact=True).click()

    # Ver como otra persona: portal y consola
    ir(a, "personas"); a.get_by_label("Buscar personas").fill("luis"); menu(a, "Luis Gil", "Ver como esta persona"); foto(a, "14-ver-como"); a.locator("dialog").get_by_role("button", name="Ver como esta persona").click()
    expect(a.locator(".suplente")).to_contain_text("Luis Gil"); expect(a.locator(".tarjeta")).to_have_count(2); a.wait_for_timeout(4500); foto(a, "15-suplente"); ok("no puede cambiar su contraseña", pide(a, "clave", dict(actual="x", nueva="una clave muy larga"))["s"] == 403)
    a.goto(f"{URL}/consola?id={uno}"); expect(a.locator(".suplente")).to_contain_text("Luis Gil"); expect(a.locator("#estado")).to_have_text("Conectado"); a.wait_for_timeout(2500); foto(a, "16-suplente-consola"); a.get_by_role("button", name="Volver a mi cuenta").click(); expect(a.locator(".cuenta-yo")).to_contain_text("Marta Jefa"); ok("vuelve a su cuenta", a.locator(".suplente").count() == 0)

    # Desactivar corta la consola abierta, para el escritorio y no lo borra
    time.sleep(max(0, 45 - (time.time() - bd("SELECT desde FROM usos WHERE escritorio=?", uno)[0]["desde"])))
    lu.goto(f"{URL}/consola?id={uno}"); expect(lu.locator("#estado")).to_have_text("Conectado"); ir(a, "personas"); a.get_by_label("Buscar personas").fill("luis"); menu(a, "Luis Gil", "Desactivar"); a.locator("dialog").get_by_role("button", name="Desactivar").click(); t = time.time()
    lu.wait_for_url(URL + "/", timeout=20000); expect(lu.get_by_role("heading", name="Entrar")).to_be_visible(); ok("desactivar corta la pantalla abierta", True, f"{time.time()-t:.1f} s"); expect(a.locator("tr", has_text="Luis Gil")).to_contain_text("Desactivada"); hasta(lambda: e["uuid"] not in m.en_marcha()); fin = time.time(); ok("su escritorio se para y sigue ahí", e["uuid"] not in m.en_marcha() and bd("SELECT estado FROM escritorios WHERE id=?", uno)[0]["estado"] not in ("papelera", "desechando"))

    # Horas de uso contra el reloj
    u = hasta(lambda: next((x for x in bd("SELECT * FROM usos WHERE escritorio=? AND abierto=0", uno)), None))
    ok("el tiempo de uso cuadra con la máquina", u and abs(u["hasta"] - fin) < 3 and u["hasta"] - u["desde"] > 40, f"{u['hasta']-u['desde']:.0f} s")
    # Historia inventada para las gráficas
    db = sqlite3.connect(DATOS / "portal.db"); hoy = time.time()
    for k in range(1, 30):
        for j, (n, g) in enumerate((("ana.munoz", "SMX 1A"), ("eva", "SMX 1A"), ("persona01", "SMX 2B"), ("persona02", "SMX 2B"))):
            if (k * 7 + j * 3) % 5 and time.localtime(hoy - k * 86400).tm_wday < 5:
                ini = hoy - k * 86400 - 7200 + j * 900; db.execute("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) SELECT ?,'Debian 13 de clase',id,usuario,nombre,rol,grupo,categoria,2048,2,?,?,0 FROM personas WHERE usuario=?", (n, ini, ini + 1800 + (k * j * 977) % 9000, n))
    db.commit(); db.close()
    ir(a, "actividad/uso"); expect(a.locator(".grafica")).to_be_visible(); foto(a, "17-uso", full_page=True); c = a.locator(".grafica").bounding_box(); a.mouse.move(c["x"] + c["width"] * .5, c["y"] + c["height"] * .6); expect(a.locator(".globo")).to_be_visible(); foto(a, "18-uso-globo")
    a.get_by_label("Reparto").select_option("grupo"); expect(a.locator("th", has_text="Grupo")).to_be_visible(); expect(a.locator("table").last).to_contain_text("SMX 2B"); a.get_by_label("Periodo", exact=True).select_option("curso"); a.wait_for_timeout(600); foto(a, "19-uso-anual")
    with a.expect_download() as x: a.get_by_role("button", name="Exportar").click()
    ok("exporta el uso", "SMX 1A" in pathlib.Path(x.value.path()).read_text("utf-8-sig"))
    ir(doc, "actividad"); expect(doc.locator(".grafica")).to_be_visible(); ok("el docente ve el uso de su grupo y nada más", "SMX 2B" not in doc.locator("main").inner_text() and doc.locator(".pestanas").count() == 0); foto(doc, "20-uso-docente")
    ir(a, "actividad/entradas"); expect(a.locator("tbody tr").first).to_be_visible(); foto(a, "21-entradas"); ok("entradas con dirección y suplencia", "127.0.0.1" in a.locator("table").inner_text() and "la abrió marta" in a.locator("table").inner_text())
    ir(a, "actividad"); a.get_by_label("Acción").select_option("Edita"); a.wait_for_timeout(600); foto(a, "22-acciones"); ok("filtra por acción", all("Edita" in x for x in a.locator("tbody tr").all_inner_texts()) and a.locator("tbody tr").count() >= 2); a.get_by_label("Acción").select_option("")
    a.get_by_role("button", name="Cuánto se guarda").click(); foto(a, "23-conservacion"); a.get_by_label("Entradas y salidas, con su dirección (días)").fill("90"); a.get_by_role("button", name="Guardar").click(); ir(a, "actividad/entradas"); expect(a.locator(".pie-lista")).to_contain_text("90 días"); ok("conservación", True)

    # Exportar, cambiar en el archivo y volver a cargar
    ir(a, "personas"); a.get_by_label("Buscar personas").fill(""); a.get_by_label("Grupo", exact=True).select_option("SMX 2B"); expect(a.locator("tbody tr")).to_have_count(21); a.locator("summary", has_text="CSV").click()
    with a.expect_download() as x: a.get_by_role("button", name="Exportar las que se ven aquí").click()
    t = pathlib.Path(x.value.path()).read_text("utf-8-sig"); ok("exporta las filtradas", t.count("\n") == 21 and "scrypt" not in t, t.count("\n")); t = t.replace('"Persona 01"', '"Persona Uno"').replace('"persona02";"Persona 02";"SMX 2B"', '"persona02";"";"SMX 2C"')
    a.locator("summary", has_text="CSV").click(); a.get_by_role("button", name="Actualizar cuentas con un CSV").click(); a.get_by_label("Archivo CSV").set_input_files({"name": "c.csv", "mimeType": "text/csv", "buffer": t.encode()}); a.wait_for_timeout(300); a.get_by_role("button", name="Revisar").click()
    expect(a.locator("dialog .previa")).to_contain_text("Persona Uno"); foto(a, "24-cambios"); a.get_by_role("button", name="Actualizar 2 cuentas").click(); expect(a.locator("dialog")).to_have_count(0); ok("actualiza dos y nada más", {x["grupo"] for x in bd("SELECT grupo FROM personas WHERE usuario='persona02'")} == {"SMX 2C"} and len(bd("SELECT 1 FROM personas WHERE grupo='SMX 2B'")) == 19)

    # En bloque
    a.get_by_label("Grupo", exact=True).select_option("SMX 2B"); a.get_by_label("Buscar personas").fill("persona 1"); expect(a.locator("tbody tr")).to_have_count(10); a.get_by_label("Elegir todas").check(); foto(a, "25-bloque"); a.locator(".bloque details summary").click(); foto(a, "26-bloque-menu"); a.get_by_role("button", name="Eliminar", exact=True).click(); a.get_by_label("Escribe el número").fill("10"); a.locator("dialog").get_by_role("button", name="Eliminar").click()
    ok("borra en bloque", bool(hasta(lambda: not bd("SELECT 1 FROM personas WHERE usuario LIKE 'persona1%'"))))

    # Vaciar un grupo con un escritorio real encendido, con el portal cayéndose a medias
    a.get_by_label("Grupo", exact=True).select_option("*"); a.get_by_label("Buscar personas").fill("luis"); menu(a, "Luis Gil", "Activar"); expect(a.locator("tr", has_text="Luis Gil").locator(".chapa")).to_have_count(0); pide(a, f"escritorios/{uno}/encender"); hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='listo'", uno), 90)
    # Límite entre todo el grupo, y eliminar a una persona pasando sus escritorios
    ok("guarda el límite del grupo", pide(a, "cuotas", dict(ambito="grupo", clave="general/SMX 1A", cuota={}, limite={"marcha": 1}))["s"] == 200)
    ev = persona(); estrena(ev, "eva"); r = pide(ev, "escritorios", {**base, "nombre": "De Eva", "encender": False}); eva = r["d"]["id"]; hasta(lambda: bd("SELECT 1 FROM escritorios WHERE id=? AND estado='apagado'", eva))
    r = pide(ev, f"escritorios/{eva}/encender"); ok("el límite del grupo cuenta a los demás", r["s"] == 409 and len(mias()) == 1, r["d"]["error"]); pide(a, "cuotas", dict(ambito="grupo", clave="general/SMX 1A", cuota={}, limite={}))
    ir(a, "personas"); a.get_by_label("Buscar personas").fill("eva"); menu(a, "Eva Paz", "Eliminar"); a.get_by_label("Sus escritorios").select_option(label="Pasarlos a Marta Jefa (tú)"); foto(a, "29-eliminar"); a.locator("dialog").get_by_role("button", name="Eliminar").click(); hasta(lambda: not bd("SELECT 1 FROM personas WHERE usuario='eva'"))
    de = bd("SELECT * FROM escritorios WHERE id=?", eva)[0]; ok("elimina a la persona y traspasa el escritorio con su disco", de["dueno"] == ids["marta"] and de["volumen"] in m.pozo().listVolumes()); ev.reload(); expect(ev.get_by_role("heading", name="Entrar")).to_be_visible(); ev.context.close()
    pide(a, f"escritorios/{eva}", metodo="DELETE"); hasta(lambda: not bd("SELECT 1 FROM escritorios WHERE id=?", eva))
    a.get_by_label("Buscar personas").fill(""); ir(a, "personas/grupos"); menu(a, "SMX 1A", "Vaciar"); foto(a, "27-vaciar"); a.get_by_label("Escribe «SMX 1A»").fill("SMX 1A"); a.locator("dialog").get_by_role("button", name="Vaciar").click(); expect(a.locator("dialog")).to_have_count(0)
    orden = subprocess.run(["systemctl", "--user", "show", "vdi-" + INST, "-p", "MainPID", "--value"], capture_output=True, text=True).stdout.strip(); env = dict(x.split("=", 1) for x in open(f"/proc/{orden}/environ").read().split("\0") if x.startswith("VDI_"))
    subprocess.run(["systemctl", "--user", "kill", "-s", "KILL", "vdi-" + INST]); quedaban = len(bd("SELECT * FROM bajas")); time.sleep(1.5)
    subprocess.run(["systemd-run", "--user", "--quiet", "--unit=vdi-" + INST, "--collect", "-p", "WorkingDirectory=" + str(pathlib.Path(__file__).parents[1]), "-E", "PYTHONDONTWRITEBYTECODE=1", *(y for k, v in env.items() for y in ("-E", f"{k}={v}")), "bash", str(pathlib.Path(__file__).with_name("portal.sh")), os.environ["VENV"] + "/bin/python" if "VENV" in os.environ else sys.executable.replace("venv-pruebas", "venv")], check=True)
    fuera = hasta(lambda: not bd("SELECT 1 FROM bajas") and not bd("SELECT 1 FROM escritorios"), 90); ok("termina de vaciar el grupo tras caerse", bool(fuera), f"quedaban {quedaban} bajas al caer")
    # Los discos salen por la cola de sobrantes, que se repasa cada minuto.
    sueltos = lambda: [d.name() for d in m.c.listAllDomains() if d.name().startswith(f"vdi{INST}-")] + [v for v in m.pozo().listVolumes() if v.startswith(f"vdi{INST}-")]
    ok("sin máquinas ni discos sueltos", bool(hasta(lambda: not sueltos(), 150)), str(sueltos())); ok("quedan su docente y las demás cuentas", len(bd("SELECT 1 FROM docencia")) == 1 and len(bd("SELECT 1 FROM personas WHERE usuario IN('pep','gina','nora','marta')")) == 4)

    # Eliminar una categoría entera
    ir(a, "personas/categorias"); menu(a, "Institut Nord", "Eliminar"); expect(a.locator("dialog")).to_contain_text("1 cuenta"); foto(a, "28-borrar-categoria"); a.get_by_label("Escribe «Institut Nord»").fill("Institut Nord"); a.get_by_role("button", name="Eliminar para siempre").click(); ok("elimina la categoría", bool(hasta(lambda: len(bd("SELECT 1 FROM categorias")) == 1 and not bd("SELECT 1 FROM personas WHERE usuario='nora'"))))

    # Oscuro, móvil y errores
    a.get_by_role("button", name="Cambiar entre claro y oscuro").click()
    for h, n in (("personas", "30-oscuro-cuentas"), ("personas/categorias", "31-oscuro-categorias"), ("actividad/uso", "32-oscuro-uso"), ("actividad", "33-oscuro-acciones")): ir(a, h); foto(a, n)
    a.set_viewport_size({"width": 390, "height": 800})
    for h, n in (("personas", "40-movil-cuentas"), ("personas/grupos", "41-movil-grupos"), ("personas/categorias", "42-movil-categorias"), ("actividad", "43-movil-acciones"), ("actividad/entradas", "44-movil-entradas"), ("actividad/uso", "45-movil-uso")):
        ir(a, h); foto(a, n, full_page=True); ok("sin desbordes en móvil: " + h, a.evaluate("document.documentElement.scrollWidth <= innerWidth"), a.evaluate("document.documentElement.scrollWidth"))
    malas = [x for p in (a, doc, lu) for x in p.errores]; ok("sin errores de JavaScript", not malas, str(malas[:4]))
    nav.close()
print("FALLOS", malos, f"en {time.time()-t0:.0f} s")
sys.exit(bool(malos))
