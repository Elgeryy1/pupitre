"""Entregar la máquina desde la web, con dos alumnos y su docente. Antes: PAPELERA=no pruebas/instancia.sh nueva $INSTANCIA $PUERTO. Deja capturas en ~/vdi/fotos/$INSTANCIA."""
import json, os, pathlib, secrets, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "entregas"), os.environ.get("PUERTO", "8142")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True); sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_hex(10)      # en hexadecimal no puede salir el nombre de nadie


def ok(que, v, dato=""):
    global malos
    malos += not v; print("OK   " if v else "FALLO", que, dato, flush=True)


def sql(q, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.row_factory = sqlite3.Row
    with db: r = [dict(x) for x in db.execute(q, a)]
    db.close(); return r


def vm(i, orden):
    r = m.orden(sql("SELECT uuid FROM escritorios WHERE id=?", i)[0]["uuid"], "/bin/bash", ["-c", orden], 20); return r[1].decode(errors="replace").strip() if r else None


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"))
    def persona():
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES", color_scheme="light").new_page(); p.set_default_timeout(20000); p.errores = []
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None); return p
    def llama(p, metodo, ruta, d=None):
        r = p.request.fetch(f"{URL}/api/{ruta}", method=metodo, headers={"Origin": URL, "Content-Type": "application/json"}, data=json.dumps(d or {}) if metodo == "POST" else None); assert r.ok, (ruta, r.status, r.text()); return r.json()
    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)
    def aspectos(p, n):
        """Oscuro y móvil de la misma página."""
        p.evaluate("() => { document.documentElement.dataset.tema = 'oscuro'; }"); foto(p, n + "-oscuro"); p.evaluate("() => { document.documentElement.dataset.tema = 'claro'; }"); p.set_viewport_size({"width": 390, "height": 844}); foto(p, n + "-movil")
        ancho = p.evaluate("document.documentElement.scrollWidth"); ok(f"{n}: en el móvil no se sale por el lado", ancho <= 391, str(ancho)); p.set_viewport_size({"width": 1360, "height": 850})
    j = persona(); llama(j, "POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
    ps, ids = {}, {}
    for u, n, rol, g in (("ana", "Ana Gil", "alumno", "2º SMX"), ("luis", "Luis Paz", "alumno", "2º SMX"), ("eva", "Eva Mora", "alumno", "2º SMX"), ("doc", "Marta Docente", "docente", "")):
        x = llama(j, "POST", "personas", dict(usuario=u, nombre=n, grupo=g, rol=rol)); p = persona(); ids[u] = x["id"]; ps[u] = p
        llama(p, "POST", "entrar", dict(usuario=u, clave=x["clave"])); llama(p, "POST", "clave", dict(actual=x["clave"], nueva=CLAVE))
    sql("INSERT INTO docencia VALUES(?,?)", ids["doc"], "2º SMX")
    pc = {u: llama(j, "POST", "escritorios", dict(nombre="Servidor", dueno=ids[u], plantilla="debian13xfce", ram=1024, cpu=2, red="internet", encender=u != "eva"))["id"] for u in ("ana", "luis", "eva")}
    def espera(f, s=180):
        fin = time.time() + s
        while time.time() < fin:
            if f(): return True
            time.sleep(0.3)
        return False
    estado = lambda i: (sql("SELECT estado FROM escritorios WHERE id=?", i) or [{"estado": None}])[0]["estado"]
    ok("escritorios listos", espera(lambda: estado(pc["ana"]) == estado(pc["luis"]) == "listo" and estado(pc["eva"]) == "apagado"))
    d, a, l = ps["doc"], ps["ana"], ps["luis"]

    d.goto(URL + "/#entregas"); expect(d.get_by_role("heading", name="Recoge la máquina, no solo los archivos")).to_be_visible(); foto(d, "01-vacio")
    d.get_by_role("button", name="Pedir una entrega").click(); d.get_by_label("Título").fill("Práctica 4: servidor web"); d.get_by_label("Instrucciones").fill("Apache con dos sitios. Deja el servicio en marcha.")
    d.get_by_label("Fecha límite (opcional)").fill(time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 86400 * 2))); d.get_by_label("Admitir entregas tardías").check(); foto(d, "02-pedir")
    aspectos(d, "02-pedir"); d.get_by_role("button", name="Pedir", exact=True).click(); expect(d.get_by_role("heading", name="Práctica 4: servidor web")).to_be_visible(); ok("el docente la pide", True)

    vm(pc["ana"], "echo de-antes > /home/alumno/nota; chown alumno: /home/alumno/nota"); a.goto(URL + "/#entregas"); expect(a.get_by_role("button", name="Entregar mi máquina")).to_be_visible(); foto(a, "03-alumna"); aspectos(a, "03-alumna")
    a.get_by_role("button", name="Entregar mi máquina").click(); foto(a, "04-confirmar"); aspectos(a, "04-confirmar"); a.get_by_role("dialog").get_by_role("button", name="Entregar", exact=True).click()
    expect(a.get_by_role("button", name="Guardando tu máquina…")).to_be_visible(); foto(a, "05-guardando"); expect(a.get_by_role("button", name="Ver recibo")).to_be_visible(timeout=120000); ok("la alumna entrega y tiene recibo", True)
    a.get_by_role("button", name="Ver recibo").click(); foto(a, "06-recibo"); aspectos(a, "06-recibo")
    with a.expect_download() as b: a.get_by_role("button", name="Descargar").click()
    texto = pathlib.Path(b.value.path()).read_text("utf-8-sig"); ok("el recibo descargado lleva la huella", sql("SELECT huella FROM maquinas_entregadas")[0]["huella"] in texto); (FOTOS / "recibo.txt").write_text(texto)
    a.get_by_role("button", name="Cerrar", exact=True).click(); espera(lambda: estado(pc["ana"]) == "listo"); vm(pc["ana"], "echo de-despues > /home/alumno/nota; sync")

    # Luis, tarde: el plazo se adelanta en la base de datos para no esperar dos días
    sql("UPDATE maquinas_pedidas SET limite=(SELECT solicitada+1 FROM maquinas_entregadas)"); l.goto(URL + "/#entregas"); l.get_by_role("button", name="Entregar mi máquina").click(); expect(l.get_by_text("constará como fuera de plazo")).to_be_visible(); foto(l, "07-tarde")
    l.get_by_role("dialog").get_by_role("button", name="Entregar", exact=True).click(); expect(l.get_by_role("button", name="Ver recibo")).to_be_visible(timeout=120000)
    q = sql("SELECT id FROM maquinas_pedidas")[0]["id"]; d.goto(f"{URL}/#entregas/{q}"); expect(d.get_by_text("Fuera de plazo")).to_be_visible(); foto(d, "08-clase"); aspectos(d, "08-clase"); ok("la lista dice entregada, tarde y sin entregar", d.get_by_text("Sin entregar").count() == 1)

    llama(l, "POST", f"escritorios/{pc['luis']}/apagar"); espera(lambda: estado(pc["luis"]) == "apagado")
    fila = d.locator("tr", has_text="Ana Gil"); fila.get_by_role("button", name="Abrir", exact=True).click(); expect(fila.get_by_role("button", name="Ver", exact=True)).to_be_visible(timeout=120000); foto(d, "09-abierta")
    c = sql("SELECT id FROM escritorios WHERE entrega<>''")[0]["id"]; ok("la copia tiene lo de antes, sin red", vm(c, "cat /home/alumno/nota; ls /sys/class/net") == "de-antes\nlo" and vm(pc["ana"], "cat /home/alumno/nota") == "de-despues")
    fila.get_by_role("button", name="Ver", exact=True).click(); expect(d.locator("#estado")).to_have_text("Conectado", timeout=40000); d.wait_for_timeout(3500); foto(d, "10-consola"); d.goto(f"{URL}/#entregas/{q}")
    d.goto(URL + "/#escritorios"); d.wait_for_timeout(1500); foto(d, "11-escritorios"); d.goto(f"{URL}/#entregas/{q}")
    fila.locator("summary").click(); foto(d, "12-menu"); d.get_by_role("button", name="Devolver con un comentario").click(); d.get_by_label("Comentario").fill("Falta el segundo sitio. Revisa los permisos de /var/www."); d.get_by_label("Puede volver a entregar, aunque haya acabado el plazo").check(); foto(d, "13-devolver")
    d.get_by_role("button", name="Devolver", exact=True).click(); expect(d.get_by_text("Reabierta: puede volver a entregar")).to_be_visible(); a.goto(URL + "/#entregas"); expect(a.get_by_text("Falta el segundo sitio")).to_be_visible(); foto(a, "14-devuelta"); ok("la alumna ve el comentario y puede repetir", a.get_by_role("button", name="Volver a entregar").is_enabled())
    fila.locator("summary").click(); d.get_by_role("button", name="Comprobar que no ha cambiado").click(); expect(d.get_by_text("La huella coincide")).to_be_visible(timeout=60000); ok("la huella se comprueba", True)
    fila.locator("summary").click(); d.get_by_role("button", name="Cerrar mi copia").click(); ok("la copia se cierra y se borra", espera(lambda: not sql("SELECT 1 FROM escritorios WHERE id=?", c), 60))
    d.goto(URL + "/#almacenamiento"); d.wait_for_timeout(2500); ok("Almacenamiento las cuenta", d.get_by_text("Máquinas entregadas").count() == 1); d.get_by_role("button", name="Entregas", exact=True).click(); foto(d, "15-almacenamiento")
    sql("UPDATE maquinas_entregadas SET congelada=?", time.time() - 86 * 86400); sql("UPDATE maquinas_pedidas SET limite=?", time.time() - 86 * 86400); d.goto(URL + "/#entregas"); expect(d.get_by_role("button", name="Guardarlas más tiempo")).to_be_visible(timeout=20000); foto(d, "16-aviso"); aspectos(d, "16-aviso")
    d.get_by_role("button", name="Guardarlas más tiempo").click(); expect(d.get_by_role("button", name="Guardarlas más tiempo")).to_have_count(0, timeout=15000); ok("se avisa antes de borrar y se puede alargar", True)
    for u, p in ps.items(): ok(f"sin errores en la consola de {u}", not p.errores, str(p.errores[:3] or ""))
print("TODO BIEN" if not malos else f"{malos} FALLOS"); sys.exit(bool(malos))
