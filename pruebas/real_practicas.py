"""Una práctica de verdad, con navegador y máquinas reales: el ejemplo del portal (un servicio web propio), una alumna que la hace bien y un alumno a medias.
Antes: RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva practicas 8141. Las claves se generan aquí y no se muestran."""
import csv, io, json, os, pathlib, secrets, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "practicas"), os.environ.get("PUERTO", "8141")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=30):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    return [dict(f) for f in db.execute(sql, a)]


def activo(e, orden): return (vm(e["uuid"], orden) or "").split("\n")[-1] == "active"


SERVICIO = "printf '[Unit]\\nDescription=Mi web\\n[Service]\\n%bExecStart=/usr/bin/python3 -m http.server 8080 --directory /srv/web\\n[Install]\\nWantedBy=multi-user.target\\n' '{}' > /etc/systemd/system/miweb.service; systemctl daemon-reload; "
BIEN = "useradd -r web; mkdir -p /srv/web; echo '<h1>Bienvenida a mi web</h1>' > /srv/web/index.html; chmod 644 /srv/web/index.html; " + SERVICIO.format("User=web\\n") + "systemctl enable --now miweb 2>&1; sleep 2; systemctl is-active miweb"
MEDIAS = "mkdir -p /srv/web; echo '<h1>Bienvenida a mi web</h1>' > /srv/web/index.html; chmod 666 /srv/web/index.html; " + SERVICIO.format("") + "systemctl start miweb; sleep 2; systemctl is-active miweb"

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todos = []

    def persona():
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES", accept_downloads=True).new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p

    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)

    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def espera(f, s=60):
        fin = time.time() + s
        while time.time() < fin:
            if v := f(): return v
            time.sleep(.3)
        return f()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c = {}
    for n, u, rol, g in (("Marta Soler", "marta", "docente", ""), ("Ana Gil", "ana", "alumno", "SMX 1A"), ("José Núñez", "jose", "alumno", "SMX 1A")):
        s, c[u] = pide(a, "personas", {"nombre": n, "usuario": u, "rol": rol, "grupo": g}); assert s < 300, c[u]
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.execute("INSERT INTO docencia VALUES(?,?)", (c["marta"]["id"], "SMX 1A")); db.commit(); db.close()
    d = entra("marta", c["marta"]["clave"])

    # Crear la práctica del ejemplo
    d.get_by_role("link", name="Prácticas", exact=True).click(); foto(d, "01-vacio"); d.get_by_role("button", name="Empezar con un ejemplo").click()
    q = d.get_by_role("dialog"); expect(q.locator(".criterio")).to_have_count(7); foto(d, "02-editor"); q.locator(".criterio").nth(6).scroll_into_view_if_needed(); foto(d, "03-editor-orden")
    q.get_by_role("button", name="Guardar").click(); expect(d.get_by_role("button", name="Repartir")).to_be_visible(); foto(d, "04-lista")
    pid = pide(d, "practicas")[1]["practicas"][0]["id"]

    # Probar en dos pasadas
    d.get_by_role("button", name="Probar").click(); q = d.get_by_role("dialog"); q.get_by_role("button", name="Crear uno para probar").click()
    vacia = q.get_by_role("button", name="Está recién creado"); expect(vacia).to_be_enabled(timeout=120000); mio = filas("SELECT * FROM escritorios WHERE dueno=?", c["marta"]["id"])[0]
    ok("la plantilla no lleva Apache y no hace falta internet", vm(mio["uuid"], "ls /var/cache/apt/archives | grep -c apache2") == "0")
    vacia.click(); expect(q.locator(".bloques .senal-pp.no")).to_have_count(7, timeout=60000); ok("en un escritorio recién creado no se cumple nada", True)
    ok("la práctica se puede resolver", activo(mio, BIEN)); q.get_by_role("button", name="Ya la he resuelto").click()
    expect(q.locator(".bloques .senal-pp.si")).to_have_count(7, timeout=60000); expect(q.get_by_text("Todo cuadra")).to_be_visible(); foto(d, "05-probada"); ok("resuelta, se cumple todo", True)

    # Lo que se pasa de tiempo muere, y una orden no deja nada corriendo; la salida enorme no hace daño
    libre = lambda orden, **x: {"texto": "x", "puntos": 1, "tiempo": x.pop("tiempo", 5), "comprobacion": {"tipo": "orden", "orden": orden, "como": x.pop("como", "admin"), "codigo": 0, "salida": "", "compara": "contiene", **x}}
    s, r = pide(d, "practicas", {"titulo": "Raros", "plantilla": "debian13xfce", "criterios": [libre("yes MARCA", tiempo=2), libre("trap '' TERM; echo antes; while :; do sleep 0.1; done", tiempo=2), libre("(while :; do sleep 0.1; done) & echo ya", salida="ya"),
        libre("whoami; pwd; echo mal >&2", como="persona", salida="alumno /home/alumno mal"), libre("printf '\\033[31m<img src=x onerror=alert(1)>\\a\\n'; exit 0"), libre("systemctl show miweb -p User --value", salida="web", compara="igual"),
        {"texto": "x", "puntos": 1, "comprobacion": {"tipo": "archivo", "ruta": "/dev/zero", "contiene": "a"}}, {"texto": "x", "puntos": 1, "comprobacion": {"tipo": "archivo", "ruta": "~/.profile", "contiene": "bash"}}]}); raros = r["id"]
    t = time.time(); pide(d, f"practicas/{raros}/probar", {"escritorio": mio["id"], "pasada": "resuelta"}); espera(lambda: pide(d, f"practicas/{raros}/prueba")[1]["estado"] != "probando"); r = pide(d, f"practicas/{raros}/prueba")[1]
    ok("tiempo agotado, segundo plano, persona, salida de error y archivo sin fin", [x["pasa"] for x in r["criterios"]] == [None, None, True, True, True, True, None, True], [(x["pasa"], x["dice"], x["salida"][:60]) for x in r["criterios"]])
    ok("la salida se recorta y se limpia", "(recortado)" in r["criterios"][0]["salida"] and len(r["criterios"][0]["salida"]) < 1600 and "\x1b" not in r["criterios"][4]["salida"], f"{time.time() - t:.1f} s")
    quedan = vm(mio["uuid"], "ps -eo args | grep -c '[M]ARCA\\|[s]leep 0.1'"); ok("no queda nada corriendo en la máquina", quedan == "0", quedan)

    # Lo que se guardaría en una plantilla no cuenta la solución
    vm(mio["uuid"], "echo solucion | tee /root/.bash_history /home/alumno/.bash_history /home/alumno/.python_history /var/log/apt/history.log /var/log/dpkg.log; journalctl --flush")
    m.limpiar_identidad(mio["uuid"]); r = vm(mio["uuid"], "grep -rl solucion /root /home /var/log/apt /var/log/dpkg.log 2>/dev/null | wc -l; journalctl --no-pager | grep -c miweb"); ok("sin historiales ni registros al guardar la plantilla", r.split() == ["0", "0"], r.split())
    pide(d, f"escritorios/{mio['id']}/apagar", {}); espera(lambda: filas("SELECT estado FROM escritorios WHERE id=?", mio["id"])[0]["estado"] == "apagado", 90); d.evaluate("i => fetch('/api/escritorios/' + i, { method: 'DELETE' })", mio["id"])
    q.get_by_role("button", name="Cerrar").click()

    # Repartir
    d.locator("tr", has_text="Una web que arranca sola").get_by_role("button", name="Repartir").click(); q = d.get_by_role("dialog"); q.locator("fieldset .casilla").first.click(); q.locator("select[name=ram]").select_option("1024"); q.get_by_label("Iniciar los escritorios al terminar").check()
    q.get_by_label("Puede pulsar «Comprobar»").check(); foto(d, "06-repartir"); q.get_by_role("button", name="Ver qué se creará").click(); q.get_by_role("button", name="Crear 2 escritorios").click(); expect(d.get_by_role("button", name="Corregir a toda la clase")).to_be_visible(); expect(d.locator("tbody tr")).to_have_count(2)
    espera(lambda: len(filas("SELECT 1 FROM escritorios WHERE estado='listo'")) == 2, 120); esc = {f["usuario"]: f for f in filas("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}; rid = d.url.split("/")[-1]
    A, J = entra("ana", c["ana"]["clave"]), entra("jose", c["jose"]["clave"])

    # El alumnado, con el enunciado al lado
    A.goto(f"{URL}/consola?id={esc['ana']['id']}"); expect(A.locator("#estado")).to_have_text("Conectado", timeout=40000); expect(A.locator(".practica-pp:not(.guardia-pp)")).to_be_visible()
    r = A.evaluate("() => [document.querySelector('#pantalla canvas').getBoundingClientRect().right, document.querySelector('.practica-pp').getBoundingClientRect().left]"); ok("el panel no tapa el escritorio", r[0] <= r[1] + 1, r)
    A.get_by_role("button", name="Comprobar").click(); expect(A.locator(".practica-pp .senal-pp.no")).to_have_count(6, timeout=60000); foto(A, "07-al-lado"); ok("comprobar en vacío: nada, y con pistas", A.locator(".pista").count() > 0)
    ok("la alumna y el alumno trabajan", activo(esc["ana"], BIEN) and activo(esc["jose"], MEDIAS))
    A.get_by_role("button", name="Comprobar").click(); expect(A.locator(".practica-pp .senal-pp.si")).to_have_count(6, timeout=60000); foto(A, "08-al-lado-bien"); ok("comprobar después: los seis que ve", True)
    s = json.dumps(pide(A, "repartos/mios")) + json.dumps(pide(A, "estado")); ok("no le llegan órdenes, ocultos ni propuestas", not any(x in s for x in ("systemctl show", "comprobacion", "propuesta", "no es root")))
    ok("no puede abrir lo del docente", [pide(A, x)[0] for x in ("practicas", f"practicas/{pid}", f"repartos/{rid}", f"repartos/{rid}/personas/{c['jose']['id']}", f"practicas/{pid}/exportar")] == [403] * 5)
    pide(A, f"repartos/{rid}/comprobar", {}); espera(lambda: not pide(A, "repartos/mios")[1][0]["comprobando"]); ok("límite por minuto", pide(A, f"repartos/{rid}/comprobar", {})[0] == 429)

    # Corregir a la clase
    d.bring_to_front(); t = time.time(); d.get_by_role("button", name="Corregir a toda la clase").click(); expect(d.locator("tbody .chapa", has_text="Por revisar")).to_have_count(2, timeout=60000); foto(d, "09-clase")
    n = {x["usuario"]: x["propuesta"] for x in pide(d, f"repartos/{rid}")[1]["personas"]}; ok("la hecha saca 10 y la de a medias 5", n == {"ana": 10, "jose": 5}, (n, f"{time.time() - t:.1f} s"))
    d.get_by_role("button", name="Revisar a José Núñez").click(); q = d.get_by_role("dialog"); expect(q.get_by_label("Nota, de 0 a 10")).to_have_value("5"); q.locator(".bloques summary").nth(1).click(); expect(q.locator(".salida").nth(1)).to_be_visible(); foto(d, "10-persona")
    J.goto(URL + "/#practicas"); expect(J.locator(".practica")).to_be_visible(); ok("sin publicar, él no ve nota", J.locator(".notaza").count() == 0 and "publicado" not in json.dumps(pide(J, "repartos/mios")))
    q.get_by_label("Nota, de 0 a 10").fill("5.5"); q.get_by_label("Comentario para José Núñez").fill("La página funciona.\nTe falta que el servicio se inicie solo y no lo ejecute root."); q.get_by_role("button", name="Aprobar esta nota").click()
    expect(d.get_by_role("button", name="Publicar las aprobadas (1)")).to_be_visible(); d.get_by_role("button", name="Publicar las aprobadas (1)").click(); d.get_by_role("button", name="Publicar", exact=True).click(); expect(d.locator(".chapa", has_text="Publicada")).to_be_visible(); foto(d, "11-publicada")
    J.reload(); expect(J.locator(".notaza")).to_contain_text("5,5"); J.get_by_text("Ver criterio a criterio").click(); foto(J, "12-nota-alumno", full_page=True); ok("al publicar, ve su nota y su comentario; la de Ana sigue sin publicar", J.get_by_text("Te falta que").is_visible() and "publicado" not in json.dumps(pide(A, "repartos/mios")))
    with d.expect_download() as x: d.get_by_role("link", name="Notas en CSV").click()
    t = list(csv.reader(io.StringIO(pathlib.Path(x.value.path()).read_text(encoding="utf-8-sig")), delimiter=";")); ok("CSV", [f[7] for f in t[1:]] == ["", "5,5"] and t[1][6] == "10", t[2][:9])

    # Se puede engañar: por eso lo avisa la guía
    vm(esc["jose"]["uuid"], "printf '#!/bin/sh\\nprintf \"active\\\\nenabled\\\\n\"\\n' > /usr/local/sbin/systemctl; chmod +x /usr/local/sbin/systemctl")
    # Apagado: se dice, y si el docente lo pide se inicia, se corrige y se vuelve a parar
    pide(J, f"escritorios/{esc['jose']['id']}/apagar", {}); espera(lambda: filas("SELECT estado FROM escritorios WHERE id=?", esc["jose"]["id"])[0]["estado"] == "apagado", 90); d.wait_for_timeout(3000); d.get_by_role("button", name="Corregir a toda la clase").click()
    foto(d, "13-parados"); d.get_by_role("button", name="Iniciarlos y corregir").click(); de = lambda u: next(x for x in pide(d, f"repartos/{rid}")[1]["personas"] if x["usuario"] == u)
    espera(lambda: de("jose")["estado"] == "hecha" and filas("SELECT estado FROM escritorios WHERE id=?", esc["jose"]["id"])[0]["estado"] == "apagado", 150); j = de("jose")
    ok("se inicia, se corrige y se vuelve a parar", j["estado"] == "hecha" and filas("SELECT estado FROM escritorios WHERE id=?", esc["jose"]["id"])[0]["estado"] == "apagado", (j["estado"], j["aviso"], j["propuesta"]))
    ok("un systemctl falso engaña a la comprobación, y al cambiar el resultado hay que aprobar otra vez", j["pasa"][pide(d, f"repartos/{rid}")[1]["criterios"][1]["id"]] is True and j["aprobada"] is None, j["pasa"])

    # Exportar, importar y revisar
    with d.expect_download() as x: d.evaluate("i => { const a = document.createElement('a'); a.href = `/api/practicas/${i}/exportar`; a.download = ''; document.body.append(a); a.click(); a.remove(); }", pid)
    f = json.loads(pathlib.Path(x.value.path()).read_text(encoding="utf-8")); s, r = pide(d, "practicas/importar", f); ok("exportar e importar", s == 201 and len(f["criterios"]) == 7, x.value.suggested_filename); ok("importada: hay que leer las órdenes antes de repartir", pide(d, f"practicas/{r['id']}/repartir", {"despliegue": esc["ana"]["despliegue"]})[0] == 409)
    pide(d, f"repartos/{rid}/propuestas", {"de": "Agente de prueba", "persona": c["ana"]["id"], "comentario": "Todo en orden. Buen trabajo con el usuario propio.", "nota": 10, "motivo": "Cumple los siete criterios."})
    d.goto(URL + "/#practicas"); d.get_by_role("button", name="Revisar sus órdenes").click(); foto(d, "14-revisar-ordenes"); d.get_by_role("button", name="Ahora no").click(); d.get_by_role("button", name="Cómo se corrige").click(); foto(d, "15-guia"); d.get_by_role("button", name="Entendido").click()

    # Aspecto
    for tema, ancho, alto in (("oscuro", 1360, 850), ("claro", 390, 800), ("oscuro", 390, 800)):
        for p in (d, J, A): p.set_viewport_size({"width": ancho, "height": alto}); p.evaluate("t => { document.documentElement.dataset.tema = t; }", tema)
        for n, r in (("lista", "practicas"), ("clase", "practicas/" + rid)):
            d.evaluate("r => { location.hash = r; }", r); d.wait_for_timeout(1500); foto(d, f"20-{n}-{tema}-{ancho}"); ok(f"{n} {tema} {ancho}: nada se sale", d.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"))
        d.get_by_role("button", name="Revisar a Ana Gil").click(); foto(d, f"21-persona-{tema}-{ancho}"); ok(f"persona {tema} {ancho}: cabe", d.evaluate("() => { const q = document.querySelector('dialog'); return q.scrollWidth <= q.clientWidth + 1; }")); d.get_by_role("button", name="Cancelar").click()
        foto(J, f"22-alumno-{tema}-{ancho}"); foto(A, f"23-consola-{tema}-{ancho}"); ok(f"consola {tema} {ancho}: el panel no tapa la barra", A.evaluate("() => document.querySelector('.practica-pp').getBoundingClientRect().top >= document.querySelector('header.barra').getBoundingClientRect().bottom - 1"))
    ok("sin errores de JavaScript", not any(p.errores for p in todos), [p.errores[:3] for p in todos if p.errores]); nav.close()
print("FALLOS", malos); sys.exit(bool(malos))
