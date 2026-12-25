"""El aula con navegador y máquinas reales: tres escritorios de 1 GB. Antes: RAM=3072 bash pruebas/instancia.sh nueva clase 8096
Las claves se generan aquí y no se muestran."""
import re, io, os, pathlib, secrets, sqlite3, sys, time, zipfile
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "clase"), os.environ.get("PUERTO", "8096")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, t0, CLAVE = Motor("vdi" + INST), 0, time.time(), secrets.token_urlsafe(14)
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def vm(uuid, orden, s=20):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None
def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    return [dict(f) for f in db.execute(sql, a)]
def hasta(f, s=40):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.3)
    return f()
X = "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority "
def terminal(e):
    """Un terminal que guarda lo que se teclee: así se mide lo que de verdad llega a la máquina."""
    vm(e["uuid"], f"rm -f /tmp/tecleado; {X} setsid xfce4-terminal --maximize -e 'bash -c \"stty -echo; exec tee /tmp/tecleado\"' >/dev/null 2>&1 &"); time.sleep(3)
llegado = lambda e: vm(e["uuid"], "cat /tmp/tecleado") or ""

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todos = []
    def persona(**k):
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES", **k).new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e)))
        p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text and not ("WebSocket" in x.text and "/emision/" in x.text) else None)
        return p
    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)
    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json()])", [ruta, d])
    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p
    vista = lambda p, n: p.get_by_role("link", name=n, exact=True).click()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c, r = pide(a, "personas", {"nombre": "Marta Soler", "usuario": "marta", "rol": "docente", "grupo": ""}); assert c < 300, r
    d = entra("marta", r["clave"])
    for n in ("Aula en vivo", "Despliegues", "Tareas", "Asistencia"): vista(d, n); foto(d, "00-vacio-" + n.split()[0].lower())

    # Una clase y su despliegue
    vista(d, "Escritorios"); d.get_by_role("button", name="Preparar una clase").first.click(); d.get_by_label("Grupo").fill("SMX 1A"); d.get_by_label("Alumnado").fill("Ana Gil\nJosé Núñez"); d.locator("dialog select[name=ram]").select_option("1024"); d.get_by_label("Iniciar los escritorios ahora").check()
    d.get_by_role("button", name="Preparar clase").click(); q = d.get_by_role("dialog", name="Cuentas creadas"); expect(q).to_be_visible()
    claves = {f.locator("code").nth(0).inner_text(): f.locator("code").nth(1).inner_text() for f in q.locator("tbody tr").all()}; q.get_by_role("button", name="Ya las he guardado").click()
    expect(d.locator(".chapa.listo")).to_have_count(2, timeout=90000)
    vista(d, "Despliegues"); expect(d.locator(".tarjeta")).to_have_count(1); foto(d, "01-despliegues"); ok("preparar una clase deja su despliegue", True)
    d.get_by_role("link", name="Gestionar").click(); expect(d.locator("tbody tr")).to_have_count(2); foto(d, "02-despliegue")
    esc = {f["usuario"]: f for f in filas("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}; ana, jose = esc["ana.gil"], esc["jose.nunez"]
    A, J = entra("ana.gil", claves["ana.gil"]), entra("jose.nunez", claves["jose.nunez"])

    # Ocultar y mostrar desde la tabla
    A.goto(f"{URL}/consola?id={ana['id']}"); expect(A.locator("#estado")).to_have_text("Conectado")
    d.get_by_role("button", name="Ocultar a Ana Gil").click(); d.get_by_role("button", name="Solo ocultar").click()
    expect(A.get_by_role("heading", name="Este escritorio no está disponible")).to_be_visible(timeout=15000); ok("ocultar cierra la consola del alumnado y no lo para", vm(ana["uuid"], "echo si") == "si")
    ok("oculto no existe para ella", pide(A, f"escritorios/{ana['id']}/encender", {})[0] == 404 and not pide(A, "estado")[1]["escritorios"]); foto(d, "03-oculto")
    d.get_by_role("button", name="Mostrar a Ana Gil").click(); A.goto(f"{URL}/consola?id={ana['id']}"); expect(A.locator("#estado")).to_have_text("Conectado")
    J.goto(f"{URL}/consola?id={jose['id']}"); expect(J.locator("#estado")).to_have_text("Conectado"); expect(A.locator(".senal:not(.graba):not(.cap-aviso)")).to_have_text("Tu docente puede ver esta pantalla"); ok("el alumnado ve que pueden mirarle", True)

    # Mirar y controlar
    terminal(ana); A.locator("#pantalla canvas").click(); A.keyboard.type("uno"); A.keyboard.press("Enter"); time.sleep(1); ok("la alumna teclea", llegado(ana) == "uno", repr(llegado(ana))); foto(A, "04-alumna")
    vista(d, "Aula en vivo"); expect(d.locator(".puesto")).to_have_count(2); expect(d.locator(".puesto .chapa.listo")).to_have_count(2, timeout=15000); d.wait_for_timeout(3500); foto(d, "05-aula")
    d.get_by_role("button", name="Mirar la pantalla de Ana Gil").click(); expect(d.locator("#estado")).to_have_text("Conectado"); expect(A.locator(".senal:not(.graba):not(.cap-aviso)")).to_have_text("Marta Soler está mirando tu pantalla"); foto(A, "06-la-miran")
    d.locator("#pantalla canvas").click(); d.keyboard.type("intruso"); d.keyboard.press("Enter"); d.evaluate("() => 0"); time.sleep(1); ok("mirar no teclea", llegado(ana) == "uno", repr(llegado(ana))); foto(d, "07-mirar")
    d.get_by_role("button", name="Controlar").click(); expect(A.locator(".senal:not(.graba):not(.cap-aviso)")).to_have_text("Marta Soler está controlando tu escritorio"); d.locator("#pantalla canvas").click(); d.keyboard.type("dos"); d.keyboard.press("Enter"); time.sleep(1)
    ok("controlar sí teclea, y ella lo ve", llegado(ana).split() == ["uno", "dos"], repr(llegado(ana))); foto(d, "08-controlar")
    def copia(p): p.keyboard.press("Control+Shift+A"); p.wait_for_timeout(300); p.keyboard.press("Control+Shift+C"); p.wait_for_timeout(2000)
    texto = lambda p: p.locator("#texto").input_value()
    copia(d); ok("quien controla recibe el portapapeles", "dos" in texto(d), repr(texto(d).strip())); d.get_by_role("button", name="Solo mirar").click(); time.sleep(1)
    A.locator("#pantalla canvas").click(); A.keyboard.type("privado"); A.keyboard.press("Enter"); time.sleep(.5); copia(A)
    ok("quien solo mira no recibe lo que se copia", "privado" in texto(A) and "privado" not in texto(d), repr((texto(A).strip(), texto(d).strip())))

    # Parar la clase
    d.goto(URL + "/#aula"); d.locator("[data-k=bloquea]").click(); expect(A.get_by_role("heading", name="Atención, por favor")).to_be_visible(); expect(J.get_by_role("heading", name="Atención, por favor")).to_be_visible(); foto(A, "09-atencion"); foto(d, "10-aula-parada")
    # Quien se salte el aviso en el navegador tampoco teclea: conexión propia, sin nuestra página
    antes = llegado(ana)
    A.evaluate("""async (id) => { const { default: RFB } = await import('/web/novnc/core/rfb.js'); const n = document.createElement('div'); document.body.append(n); window.r = new RFB(n, `ws://${location.host}/api/escritorios/${id}/pantalla`); await new Promise((f) => r.addEventListener('connect', f)); for (const k of [120, 121, 65293]) { r.sendKey(k); } }""", ana["id"]); time.sleep(1.5)
    ok("parada: ni con un cliente propio llega el teclado", llegado(ana) == antes, repr(llegado(ana))); A.evaluate("() => r.disconnect()")
    d.get_by_role("button", name="Soltar la clase").first.click(); expect(A.locator(".capa")).to_be_hidden(); A.locator("#pantalla canvas").first.click(); A.keyboard.type("tres"); A.keyboard.press("Enter"); time.sleep(1); ok("al soltar vuelve a teclear", llegado(ana).split()[-1] == "tres", repr(llegado(ana)))

    # Mostrar una pantalla a la clase
    d.locator(".puesto", has_text="Ana Gil").get_by_role("button", name="Mostrar a la clase").click(); d.get_by_role("button", name="Mostrar", exact=True).click()
    expect(J.locator(".capa .emision.viva")).to_be_visible(); expect(A.locator(".senales")).to_contain_text("Tu pantalla se está mostrando a la clase"); J.wait_for_timeout(1500); foto(J, "11-muestra"); foto(A, "12-la-muestran"); foto(d, "13-aula-mostrando")
    brillo = lambda: J.evaluate("() => { const c = document.querySelector('.capa canvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let s = 0; for (let i = 0; i < d.length; i += 401) s = (s * 31 + d[i]) >>> 0; return s; }")
    b = brillo(); vm(ana["uuid"], f"{X} setsid xfce4-terminal >/dev/null 2>&1 &"); ok("lo que hace Ana se ve en la pantalla de José", hasta(lambda: brillo() != b, 8)); vm(ana["uuid"], "pkill -n xfce4-terminal")
    J.get_by_role("button", name="Hacer pequeña").click(); foto(J, "14-muestra-pequena"); ok("José no abre la pantalla de Ana por su cuenta", pide(J, f"escritorios/{ana['id']}/miniatura")[0] == 404)
    d.get_by_role("button", name="Dejar de mostrar").click(); expect(J.locator(".capa")).to_be_hidden()
    d.locator(".puesto", has_text="José").get_by_role("button", name="Fijar arriba").click(); expect(d.locator(".puesto.fija .emision.viva")).to_be_visible(); expect(J.locator(".senal:not(.graba):not(.cap-aviso)")).to_have_text("Marta Soler está mirando tu pantalla"); foto(d, "15-fijada")
    d.get_by_role("button", name="Dejar de fijar").click(); expect(J.locator(".senal:not(.graba):not(.cap-aviso)")).to_have_text("Tu docente puede ver esta pantalla")

    # Ayuda y mensajes
    J.get_by_role("button", name="Pedir ayuda").click(); expect(J.get_by_role("button", name="Ayuda pedida")).to_be_visible(); A.get_by_role("button", name="Pedir ayuda").click(); expect(A.get_by_role("button", name="Ayuda pedida")).to_contain_text("puesto 2")
    expect(d.locator(".cola li")).to_have_count(2, timeout=8000); ok("cola de ayuda en orden", "José" in d.locator(".cola li").first.inner_text()); foto(d, "16-cola")
    d.locator(".cola li").first.get_by_role("button", name="Atendida").click(); expect(J.get_by_role("button", name="Pedir ayuda")).to_be_visible(); expect(A.get_by_role("button", name="Ayuda pedida")).to_contain_text("te toca")
    d.locator(".util").get_by_role("button", name="Mensaje").click(); d.get_by_label("Mensaje", exact=True).fill("Guardad el trabajo: quedan 5 minutos"); d.get_by_role("button", name="Enviar", exact=True).click(); expect(A.locator(".notas")).to_contain_text("quedan 5 minutos"); foto(A, "17-mensaje"); A.get_by_role("button", name="Entendido").click(); expect(A.locator(".notas .nota")).to_have_count(0); ok("mensaje a la clase", True)

    # Tareas: el escritorio de José está parado y recibe al iniciar
    J.goto(URL); pide(J, f"escritorios/{jose['id']}/apagar", {}); hasta(lambda: filas("SELECT estado FROM escritorios WHERE id=?", jose["id"])[0]["estado"] == "apagado", 60)
    vista(d, "Tareas"); d.get_by_role("button", name="Repartir archivos o una tarea").click(); d.get_by_label("Título").fill("Práctica 3: redes"); d.get_by_label("Instrucciones").fill("Rellena la tabla y guárdala en Entregar.")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f: f.writestr("datos/tabla.csv", "red;máscara\n"); f.writestr("../../../etc/colado.txt", "x")
    d.locator("[data-que=archivos]").set_input_files([{"name": "enunciado.txt", "mimeType": "text/plain", "buffer": b"Hola"}, {"name": "material.zip", "mimeType": "application/zip", "buffer": z.getvalue()}, {"name": "grande.bin", "mimeType": "application/octet-stream", "buffer": os.urandom(40 * 2**20)}])
    d.get_by_label("Recoger lo que haga cada persona").check(); foto(d, "18-nueva-tarea"); t = time.time(); d.get_by_role("button", name="Repartir", exact=True).click(); expect(d.locator("tbody tr")).to_have_count(2)
    expect(d.locator("tr", has_text="Ana Gil").locator(".chapa").first).to_have_text("Recibido", timeout=60000); ok("reparto de 40 MB", True, f"{time.time() - t:.1f} s con la subida"); expect(d.locator("tr", has_text="José")).to_contain_text("En espera"); foto(d, "19-tarea")
    carpeta = "/home/alumno/Escritorio/Práctica 3 - redes"; ok("en su sitio y sin salirse", vm(ana["uuid"], f"cd '{carpeta}' && find . -type f | sort | tr '\\n' ' '; ls /etc/colado.txt 2>&1 | grep -c 'No existe\\|cannot'") == "./datos/tabla.csv ./enunciado.txt ./etc/colado.txt ./grande.bin 1", vm(ana["uuid"], f"cd '{carpeta}' && find . -type f | sort | tr '\\n' ' '"))
    pide(J, f"escritorios/{jose['id']}/encender", {}); expect(d.locator("tr", has_text="José").locator(".chapa").first).to_have_text("Recibido", timeout=90000); ok("pendiente entregado al encender", "enunciado.txt" in (vm(jose["uuid"], f"ls '{carpeta}'") or ""))
    vm(ana["uuid"], f"cd '{carpeta}/Entregar' && runuser -u alumno -- bash -c 'echo hecho > \"mi tabla.csv\"; ln -s /etc/shadow sombra; ln -s / raiz; mkfifo tubo; echo x > \"=CMD().txt\"'")
    A.get_by_role("button", name="Tareas").click(); foto(A, "20-tareas-consola"); A.get_by_role("button", name="Entregar", exact=True).click(); expect(A.locator(".tareas-pp")).to_contain_text("Entregaste 2 archivos", timeout=20000); foto(A, "21-entregada")
    expect(d.locator("tr", has_text="Ana Gil")).to_contain_text("Entregado", timeout=8000); d.get_by_role("button", name="Recoger ahora").click(); d.get_by_role("button", name="Recoger", exact=True).click(); expect(d.locator("tr", has_text="José")).to_contain_text("Carpeta vacía", timeout=30000); foto(d, "22-entregas")
    with d.expect_download() as baja: d.get_by_role("link", name="Descargar entregas").click()
    with zipfile.ZipFile(baja.value.path()) as f: n = f.namelist(); ok("zip con una carpeta por persona y sin enlaces", f.testzip() is None and sorted(x.split("/", 1)[1] for x in n) == ["Ana Gil (ana.gil)/=CMD().txt", "Ana Gil (ana.gil)/mi tabla.csv", "Resumen.csv"], str(n))
    J.goto(URL + "/#tareas"); expect(J.locator(".tarea")).to_have_count(1); foto(J, "23-tareas-alumno")

    # Asistencia
    vista(d, "Asistencia"); d.get_by_role("button", name="Ver asistencia").click(); expect(d.locator("tbody tr")).to_have_count(2); ok("asistencia", d.locator("tbody .chapa.listo").count() == 2, d.locator("tbody tr").first.inner_text().replace("\t", " ").replace("\n", " ")); foto(d, "24-asistencia")
    with d.expect_download() as baja: d.get_by_role("button", name="Descargar CSV").click()
    ok("CSV de asistencia", "Ana Gil;ana.gil;SMX 1A;" in pathlib.Path(baja.value.path()).read_text("utf-8-sig"))

    # Despliegue nuevo desde la interfaz, con dos escritorios por persona, sin iniciar
    vista(d, "Despliegues"); d.get_by_role("button", name="Nuevo despliegue").click(); d.get_by_label("Nombre", exact=True).fill("Cliente y servidor"); d.get_by_role("checkbox", name="SMX 1A 2 personas").check(); d.get_by_role("button", name="Añadir otro escritorio por persona").click()
    d.get_by_label("Nombre del escritorio").nth(0).fill("Cliente"); d.get_by_label("Nombre del escritorio").nth(1).fill("Servidor"); foto(d, "25-nuevo-despliegue"); d.get_by_role("button", name="Ver qué se creará").click(); d.locator("dialog[open] button[type=submit]", has_text="Crear").click()
    expect(d.locator("td .chapa", has_text="Parado")).to_have_count(4, timeout=60000); foto(d, "26-dos-por-persona"); ok("dos escritorios por persona", True)
    uno = filas("SELECT e.id FROM escritorios e JOIN despliegues x ON x.id=e.despliegue WHERE x.nombre='Cliente y servidor'")[0]["id"]; d.evaluate("(i) => fetch('/api/escritorios/' + i, { method: 'DELETE' })", uno); expect(d.get_by_role("button", name="Crear el que falta")).to_be_visible(timeout=20000); foto(d, "27-falta"); d.get_by_role("button", name="Crear el que falta").click(); expect(d.locator("dialog .previa [role=status]")).to_contain_text("Se creará 1 escritorio para 1 persona"); d.locator("dialog").get_by_role("button", name="Crear 1 escritorio", exact=True).click(); expect(d.locator("td .chapa", has_text="Parado")).to_have_count(4, timeout=60000); ok("crea el que falta", True)
    d.locator(".util details.menu summary").click(); foto(d, "28-menu"); d.get_by_role("button", name="Eliminar el despliegue").click(); d.get_by_role("button", name="Eliminar todo").click(); expect(d.locator(".tarjeta")).to_have_count(1, timeout=30000); ok("eliminar se lleva solo lo suyo", len(filas("SELECT id FROM escritorios")) == 2)

    # Restaurar en bloque se lleva la carpeta: vuelve a repartirse sola. Y un plazo que vence con José sin entregar
    vm(ana["uuid"], "touch /home/alumno/mio"); d.get_by_role("link", name="Gestionar").click(); d.locator(".util details.menu summary").click(); d.get_by_role("button", name="Restaurar todos").click(); d.locator("dialog[open]").get_by_role("button", name=re.compile("estaurar$")).click()
    hasta(lambda: len(filas("SELECT 1 FROM escritorios WHERE estado IN('listo','apagado') AND generacion>1")) == 2, 60)
    for q, e in ((A, ana), (J, jose)): pide(q, f"escritorios/{e['id']}/encender", {})
    ok("restaurar en bloque borra lo suyo y repite el reparto", hasta(lambda: all("enunciado.txt" in (vm(e["uuid"], f"ls '{carpeta}' 2>/dev/null") or "") for e in (ana, jose)), 60) and "mio" not in vm(ana["uuid"], "ls /home/alumno").split())
    c, r = pide(d, "tareas", {"titulo": "Examen", "recoge": True, "limite": time.time() + 12, "escritorios": [ana["id"], jose["id"]]}); assert c == 201, r
    pide(d, f"tareas/{r['id']}/repartir", {}); hasta(lambda: all("Entregar" in (vm(e["uuid"], "ls /home/alumno/Escritorio/Examen") or "") for e in (ana, jose)), 15); vm(jose["uuid"], "echo a medias > /home/alumno/Escritorio/Examen/Entregar/examen.txt")
    ok("al vencer el plazo se recoge solo", hasta(lambda: filas("SELECT 1 FROM tarea_para WHERE tarea=? AND persona=? AND entrega='hecho' AND entrega_por='limite'", r["id"], jose["dueno"]), 40)); ok("y ya no puede sustituir lo recogido", pide(J, f"tareas/{r['id']}/entregar", {"escritorio": jose["id"]})[0] == 409)

    # Oscuro, móvil y desbordes
    d.get_by_role("button", name="Cambiar entre claro y oscuro").click()
    for ruta, n in (("aula", "Aula"), ("despliegues", "Desp"), ("tareas", "Tareas")): d.goto(f"{URL}/#{ruta}"); d.wait_for_timeout(1500); foto(d, "30-oscuro-" + ruta)
    d.get_by_role("link", name="Ver", exact=True).first.click(); foto(d, "30-oscuro-tarea")
    for p, l in ((d, ("aula", "despliegues", "tareas", "asistencia")), (J, ("", "tareas"))):
        p.set_viewport_size({"width": 390, "height": 800})
        for ruta in l: p.goto(f"{URL}/#{ruta}"); p.wait_for_timeout(1200); foto(p, f"31-movil-{ruta or 'inicio'}-{'d' if p is d else 'a'}"); ok(f"móvil sin desbordes: {ruta or 'inicio'}", p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    A.set_viewport_size({"width": 390, "height": 800}); foto(A, "32-movil-consola")
    # La docente se va con la clase parada: nadie se queda bloqueado
    A.goto(f"{URL}/consola?id={ana['id']}"); expect(A.locator("#estado")).to_have_text("Conectado"); d.set_viewport_size({"width": 1360, "height": 850}); d.goto(URL + "/#aula"); d.locator("[data-k=bloquea]").click(); expect(A.locator(".capa")).to_be_visible(); d.context.close(); t = time.time()
    expect(A.locator(".capa")).to_be_hidden(timeout=130000); ok("se suelta sola si la docente se va", True, f"{time.time() - t:.0f} s")
    ok("sin errores de JavaScript", not any(p.errores for p in todos), str([e for p in todos for e in p.errores][:5]))
    print("Actividad:", "; ".join(x["que"] for x in filas("SELECT que FROM registro ORDER BY rowid"))[-1800:])
    nav.close()
print("FALLOS", malos, f"en {time.time() - t0:.0f} s"); sys.exit(bool(malos))
