"""LTI contra un Moodle de verdad, con navegador. Moodle en otro sitio web (127.0.0.1 frente a localhost), para que las galletas se comporten como en un centro.
El Moodle tiene que ser de pruebas y local: se entra con las contraseñas de su aula.env. Crea un curso y una herramienta propios y los borra al final.
RAM=3072 VENV=… VDI_TLS=propio VDI_NOMBRES=127.0.0.1,localhost PAPELERA=no bash pruebas/instancia.sh nueva lti 8148"""
import base64, hashlib, hmac, json, os, pathlib, re, secrets, shlex, ssl, subprocess, sys, time, traceback, urllib.request, uuid
from playwright.sync_api import expect, sync_playwright
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

INST, PUERTO = os.environ.get("INSTANCIA", "lti"), os.environ.get("PUERTO", "8148")
URL, MOODLE, CURSO = f"https://localhost:{PUERTO}", "http://127.0.0.1:8150", "LTI" + secrets.token_hex(2).upper()
DATOS, FOTOS = pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
AULA = dict(shlex.split(x)[0].split("=", 1) for x in (pathlib.Path.home() / ".config/pupitre-aula/aula.env").read_text().splitlines() if "=" in x)
CLAVES = {"admin": AULA["AULA_ADMIN_CLAVE"], "docente": AULA["AULA_CLAVE_DOCENTE"], "alumno1": AULA["AULA_CLAVE_ALUMNADO"], "alumno2": AULA["AULA_CLAVE_ALUMNADO"]}
CLAVE, malos = secrets.token_urlsafe(14), 0
FOTOS.mkdir(parents=True, exist_ok=True)
expect.set_options(timeout=20000)          # Moodle va despacio si el equipo está ocupado


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, "" if v else dato, flush=True)


def foto(p, n, **x): p.wait_for_timeout(400); p.screenshot(path=FOTOS / (n + ".png"), **x)


with sync_playwright() as pw:
    cert = x509.load_pem_x509_certificates((DATOS / "tls/servidor.pem").read_bytes())[0]
    spki = base64.b64encode(hashlib.sha256(cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--ignore-certificate-errors-spki-list=" + spki] + (["--no-sandbox"] if os.environ.get("SIN_CAJA") else []))
    errores = []

    def persona(usuario=None, **x):
        c = nav.new_context(**{"viewport": {"width": 1360, "height": 900}, "locale": "es-ES", **x}); c.set_default_timeout(25000)
        c.on("console", lambda m: errores.append((m.text, m.location.get("url"))) if m.type == "error" and "localhost:" + PUERTO in (m.location or {}).get("url", "") and not m.location["url"].endswith("/forzar") else None)
        p = c.new_page()
        if usuario:
            p.goto(MOODLE + "/login/index.php?loginredirect=0"); p.locator("#username").fill(usuario); p.locator("#password").fill(CLAVES[usuario]); p.locator("#loginbtn").click(); p.wait_for_load_state()
            assert "login/index" not in p.url, "no se entra en Moodle como " + usuario
        return p

    def api(p, ruta, cuerpo=None, metodo=None):
        return p.evaluate("async ([r, m, c]) => { const x = await fetch('/api/' + r, { method: m, headers: c ? { 'Content-Type': 'application/json' } : {}, body: c ? JSON.stringify(c) : undefined }); return x.json(); }", [ruta, metodo or ("POST" if cuerpo is not None else "GET"), cuerpo])

    def parar(i):
        for _ in range(30):                     # puede estar aún arrancando
            if "error" not in api(a, f"escritorios/{i}/forzar", {}): return
            a.wait_for_timeout(1000)

    # Pupitre: primer acceso, dirección y datos para Moodle
    a = persona(); a.goto(URL); a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Núria Bosch"); a.get_by_label("Usuario").fill("nuria")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    a.goto(URL + "/#acceso"); expect(a.get_by_text("Antes de conectar Moodle")).to_be_visible(); api(a, "acceso/ajustes/direccion", {"direccion": URL}); a.reload()
    a.get_by_role("button", name="Conectar", exact=True).click(); d = a.locator("dialog"); expect(d).to_be_visible(); foto(a, "1-conectar")
    copiar = {x.locator("strong").inner_text(): x.locator("code").inner_text() for x in d.locator(".copia-lti").all()}
    m, curso, tipo = persona("admin"), None, None
    try:
        # Moodle: curso propio con docente y dos alumnos, y la herramienta con lo que dice la pantalla
        m.goto(MOODLE + "/course/edit.php?category=1"); m.locator("#id_fullname").fill("Prueba de Pupitre " + CURSO); m.locator("#id_shortname").fill(CURSO); m.locator("#id_saveanddisplay").click(); m.wait_for_url(re.compile(r"/(course/view|user/index)\.php"))
        curso = re.search(r"[?&]id=(\d+)", m.url)[1]
        m.goto(f"{MOODLE}/enrol/instances.php?id={curso}"); matricula = MOODLE + "/enrol/manual/manage.php?enrolid=" + re.search(r"manual/manage\.php\?enrolid=(\d+)", m.content())[1]
        for usuario, rol in (("docente", "editingteacher"), ("alumno1", "student"), ("alumno2", "student")):
            m.goto(matricula); m.locator("#menuroleid").select_option(value={"editingteacher": "3", "student": "5"}[rol]); m.locator("#addselect option", has_text=usuario + "@example.com").first.wait_for(state="attached")
            m.locator("#addselect").select_option(value=m.locator("#addselect option", has_text=usuario + "@example.com").first.get_attribute("value")); m.locator("#add").click(); m.wait_for_load_state()
        ok("curso propio en Moodle", m.locator("#removeselect option").count() >= 3)
        m.goto(MOODLE + "/mod/lti/toolconfigure.php"); m.get_by_role("link", name="configurar la herramienta manualmente").click(); m.wait_for_selector("#id_lti_typename")
        m.locator("#id_lti_ltiversion").select_option(label="LTI 1.3"); m.locator("#id_lti_keytype").select_option(label="Clave RSA")
        for campo, v in {"typename": "Nombre de la herramienta", "toolurl": "URL de la herramienta", "publickey": "Clave pública", "initiatelogin": "Iniciar URL de inicio de sesión", "redirectionuris": "URI(s) de redirección"}.items(): m.locator("#id_lti_" + campo).fill(copiar[v] + (" " + CURSO if campo == "typename" else ""))
        m.evaluate("document.querySelectorAll('.fcontainer.collapse').forEach((x) => x.classList.add('show'))")
        for campo, v in {"coursevisible": "Mostrar en el selector de actividad como una herramienta preconfigurada", "launchcontainer": "Nueva ventana"}.items(): m.locator("#id_lti_" + campo).select_option(label=v)
        m.locator("#id_lti_contentitem").check()
        for campo, v in {"ltiservice_gradesynchronization": "Utilice este servicio sólo para sincronización de calificaciones", "ltiservice_memberships": "Utilice este servicio para recuperar información de los miembros", "lti_sendname": "Siempre", "lti_sendemailaddr": "Nunca", "lti_acceptgrades": "Siempre"}.items():
            m.locator("#id_" + campo).select_option(label=next(t for t in m.locator(f"#id_{campo} option").all_inner_texts() if t.startswith(v)))
        ok("todas las opciones de la guía existen con ese nombre en Moodle", True)
        m.locator("#id_submitbutton").click(); m.wait_for_url(re.compile("toolconfigure")); tarjeta = m.locator(".tool-card", has_text=CURSO); expect(tarjeta).to_be_visible(); tipo = tarjeta.get_attribute("data-type-id") or re.search(r'data-type-id="(\d+)"', tarjeta.evaluate("e => e.outerHTML"))[1]
        tarjeta.locator("[data-target='#tool-config-modal'], [data-action='tool-config'], .tool-card-actions a, .tool-card-header a").first.scroll_into_view_if_needed(); foto(m, "2-moodle-tarjeta")
        detalle = tarjeta.evaluate("e => e.outerHTML"); pathlib.Path(FOTOS / "tarjeta.html").write_text(detalle)
        tarjeta.locator("a[title*='onfigurac'], a[aria-label*='onfigurac'], [data-clientid]").first.click(); caja = m.locator(".modal.show"); expect(caja).to_be_visible(); m.wait_for_timeout(800); texto = caja.inner_text(); foto(m, "3-moodle-datos")
        saca = lambda n: re.search(re.escape(n) + r"\s*:?\s*(\S+)", texto)[1]
        # Pupitre: los tres datos y la comprobación
        for n in ("ID de plataforma", "ID de cliente", "ID de despliegue"): d.get_by_label(n, exact=True).fill(saca(n))
        d.get_by_label("Nombre, para reconocerla aquí").fill("Moodle de pruebas"); d.get_by_role("button", name="Conectar y probar").click(); r = a.locator("dialog", has_text="Comprobar la conexión"); expect(r.get_by_role("button", name="Cerrar")).to_be_visible(); foto(a, "4-comprobada")
        ok("la conexión se comprueba contra Moodle", r.locator(".chapa.error").count() == 0, r.inner_text()); r.get_by_role("button", name="Cerrar").click(); a.reload(); expect(a.get_by_text("Moodle de pruebas")).to_be_visible(); a.get_by_text("Moodle de pruebas").scroll_into_view_if_needed(); foto(a, "5-acceso")

        # La docente elige contenido desde el curso
        t = persona("docente"); t.goto(f"{MOODLE}/course/modedit.php?add=lti&type=&course={curso}&section=1&return=0&typeid={tipo}")
        t.get_by_role("button", name="Seleccionar contenido").click(); marco = t.frame_locator(".modal iframe, iframe#contentitem-page-iframe").first
        expect(marco.get_by_role("button", name="Crear mi cuenta")).to_be_visible(); foto(t, "6-elegir-cuenta"); marco.get_by_role("button", name="Crear mi cuenta").click()
        marco.locator("input[name=que]").first.check(); marco.locator("#ram").select_option("1024"); marco.locator("#cpu").select_option("1"); marco.locator("#titulo").fill("Práctica: instala un servidor web"); foto(t, "7-elegir")
        marco.get_by_role("button", name="Enlazar").click(); expect(t.locator("#id_name")).to_have_value("Práctica: instala un servidor web"); foto(t, "8-moodle-actividad"); ok("el docente enlaza una plantilla sin salir de Moodle", True)
        t.locator("#id_submitbutton2").click(); t.wait_for_url(re.compile("course/view")); fila = t.locator("li.activity", has_text="instala un servidor web"); expect(fila).to_be_visible(); cmid = fila.get_attribute("data-id") or re.search(r"module-(\d+)", fila.get_attribute("id"))[1]

        def abrir(p, cual="instala un servidor web"):
            """Como lo hace la gente: pulsar la actividad en el curso, que abre otra pestaña."""
            p.goto(f"{MOODLE}/course/view.php?id={curso}")
            with p.context.expect_page() as nueva: p.locator("li.activity", has_text=cual).locator("a.aalink, a.instancename, .activityname a").first.click()
            return nueva.value

        # El alumno entra por primera vez
        al = persona("alumno1"); w = abrir(al); expect(w.get_by_text("Te damos la bienvenida")).to_be_visible(); foto(w, "9-bienvenida"); ok("pestaña nueva, sin cuenta creada a escondidas", len(api(a, "personas")["personas"] if isinstance(api(a, "personas"), dict) else api(a, "personas")) == 2)
        w.get_by_role("button", name="Es mi primera vez").click(); w.wait_for_url(re.compile("/consola")); expect(w.locator("#estado")).to_have_text("Conectado", timeout=150000); w.wait_for_selector("#pantalla canvas"); w.wait_for_timeout(9000); foto(w, "10-escritorio"); ok("el alumno acaba en su escritorio", True)
        yo = api(w, "yo")["persona"]; ok("entra como alumno, en el grupo del curso", yo["rol"] == "alumno" and bool(yo["grupo"]), yo); escritorio = w.url
        g = [x for x in w.context.cookies(URL) if x["name"] == "vdi_sesion"]; ok("la galleta de sesión sigue igual de cerrada", g and g[0]["secure"] and g[0]["httpOnly"] and g[0]["sameSite"] == "Strict", g)
        w = abrir(al); w.wait_for_url(re.compile("/consola")); ok("la segunda vez va directo al mismo escritorio", w.url == escritorio, w.url)

        # Dentro de un marco
        al2 = persona("alumno2"); al2.goto(f"{MOODLE}/course/view.php?id={curso}"); al2.evaluate("(u) => { const f = document.createElement('iframe'); f.src = u; f.id = 'marco'; f.style = 'position:fixed;z-index:99999;top:60px;left:100px;width:900px;height:500px;background:#fff'; document.body.append(f); }", f"{MOODLE}/mod/lti/launch.php?id={cmid}")
        f = al2.frame_locator("#marco"); expect(f.get_by_text("Pupitre se abre en su propia pestaña")).to_be_visible(); foto(al2, "11-marco")
        with al2.context.expect_page() as nueva: f.locator("a, button").first.click()
        w2 = nueva.value; expect(w2.get_by_text("Te damos la bienvenida")).to_be_visible(); w2.get_by_role("button", name="Es mi primera vez").click(); w2.wait_for_url(re.compile("/consola")); ok("dentro de un marco ofrece pestaña nueva y entra", True)
        i2 = w2.url.split("id=")[1]; parar(i2); w2.close()

        # Notas
        w3 = abrir(t); expect(w3.locator(".lado")).to_be_visible(); w3.goto(URL + "/#moodle"); expect(w3.get_by_text("Práctica: instala").first).to_be_visible(); foto(w3, "12-actividades"); w3.get_by_role("link", name="Abrir", exact=True).click(); fila = w3.locator("tr", has_text="Jan"); expect(fila).to_be_visible(); ruta_notas = w3.url
        fila.get_by_role("button", name="Poner nota").click(); w3.get_by_label(re.compile("^Nota")).fill("8,75"); w3.get_by_label("Comentario").fill("Muy bien. Falta el cortafuegos."); foto(w3, "13-poner"); w3.get_by_role("button", name="Guardar sin publicar").click(); expect(fila.get_by_text("Sin publicar")).to_be_visible()

        def nota_en_moodle(p, cual="instala un servidor web"):
            p.goto(f"{MOODLE}/grade/report/user/index.php?id={curso}"); return p.locator("tr", has_text=cual).last.inner_text()
        w3.wait_for_timeout(4000); ok("guardar no la manda a Moodle", "8,75" not in nota_en_moodle(al), nota_en_moodle(al))
        fila.get_by_role("button", name="Cambiar nota").click(); w3.get_by_role("button", name="Publicar en Moodle").click(); expect(fila.get_by_text("En Moodle")).to_be_visible(timeout=40000); foto(w3, "14-publicada")
        x = nota_en_moodle(al); ok("publicada: el alumno la ve en Moodle con el comentario", "8,75" in x and "cortafuegos" in x, x); foto(al, "15-moodle-nota")
        fila.get_by_role("button", name="Cambiar nota").click(); w3.get_by_label(re.compile("^Nota")).fill("9,5"); w3.get_by_role("button", name="Publicar en Moodle").click(); w3.wait_for_timeout(1500); expect(fila.get_by_text("En Moodle")).to_be_visible(timeout=40000); x = nota_en_moodle(al); ok("corregirla la cambia, no la repite", "9,5" in x and "8,75" not in x, x)

        # Una práctica: su nota solo sale cuando se aprueba y se publica
        pr = api(w3, "practicas", {"titulo": "Grupos del sistema", "enunciado": "Crea el grupo clase.", "plantilla": "debian13xfce", "criterios": [{"texto": "Existe el grupo clase", "puntos": 10, "comprobacion": {"tipo": "grupo", "grupo": "clase"}}]}); assert "id" in pr, pr
        t.goto(f"{MOODLE}/course/modedit.php?add=lti&type=&course={curso}&section=1&return=0&typeid={tipo}"); t.get_by_role("button", name="Seleccionar contenido").click(); expect(marco.get_by_text("Grupos del sistema")).to_be_visible(); que = marco.locator("label", has_text="Grupos del sistema").locator("input")
        for n in range(8):                      # Chromium no hace caso a los clics en un marco de otra web que se acaba de mover, y Moodle lo desliza al abrirlo
            que.click(); t.wait_for_timeout(400)
            if que.is_checked(): break
        ok(f"se puede elegir la práctica (clic {n + 1})", que.is_checked())
        marco.locator("#ram").select_option("1024"); marco.locator("#cpu").select_option("1"); foto(t, "17-elegir-practica"); marco.get_by_role("button", name="Enlazar").click(); expect(t.locator("#id_name")).to_have_value("Grupos del sistema"); t.locator("#id_submitbutton2").click(); t.wait_for_url(re.compile("course/view"))
        w = abrir(al, "Grupos del sistema"); w.wait_for_url(re.compile("/consola")); expect(w.locator("#estado")).to_have_text("Conectado", timeout=150000); w.wait_for_timeout(1500); foto(w, "18-practica-alumno"); ok("una práctica enlazada le da su escritorio", w.url != escritorio); parar(w.url.split("id=")[1])
        rep = api(w3, "practicas")["repartos"][0]["id"]; jan_id = yo["id"]; api(w3, f"repartos/{rep}/aprobar", {"persona": jan_id, "nota": 6.5, "comentario": "Revisa el nombre."}); w3.wait_for_timeout(4000); x = nota_en_moodle(al, "Grupos del sistema"); ok("aprobada y sin publicar: Moodle no la tiene", "6,5" not in x, x)
        api(w3, f"repartos/{rep}/publicar", {"personas": [jan_id]}); w3.wait_for_timeout(5000); x = nota_en_moodle(al, "Grupos del sistema"); ok("publicada en «Prácticas»: llega a Moodle", "6,5" in x and "Revisa el nombre" in x, x)
        w3.goto(URL + "/#moodle"); w3.wait_for_timeout(1000); w3.locator("tr", has_text="Grupos del sistema").get_by_role("link", name="Abrir").click(); expect(w3.get_by_text("Es una práctica")).to_be_visible(); foto(w3, "19-practica-notas")
        api(w3, f"repartos/{rep}/retirar", {"personas": [jan_id]}); w3.wait_for_timeout(5000); x = nota_en_moodle(al, "Grupos del sistema"); ok("retirada: Moodle se queda sin ella", "6,5" not in x, x); expect(w3.get_by_text("Retirada")).to_be_visible(); w3.goto(ruta_notas); expect(w3.locator("tr", has_text="Jan")).to_be_visible()

        # Baja en el curso
        m.goto(matricula); m.locator("#removeselect").select_option(value=m.locator("#removeselect option", has_text="alumno2@example.com").first.get_attribute("value")); m.locator("#remove").click(); m.wait_for_load_state()
        w3.get_by_role("button", name="Revisar el curso").click(); expect(w3.get_by_text("1 bajas")).to_be_visible(); q = next(x for x in api(a, "estado")["personas"] if x["nombre"].startswith("Laia")); ok("quien deja el curso sale del grupo", q["grupo"] == "", q)
        ok("y ya no sale en la actividad", w3.locator("tr", has_text="Laia").count() == 0)

        # Vistas en oscuro y en móvil
        for quien, ruta, n in ((w3, ruta_notas.removeprefix(URL), "notas"), (a, "/#acceso", "acceso")):
            for modo, x in (("oscuro", {"color_scheme": "dark"}), ("movil", {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True})):
                c = nav.new_context(locale="es-ES", storage_state=quien.context.storage_state(), **x); p = c.new_page(); p.goto(URL + ruta); p.wait_for_timeout(2500)
                if n == "acceso": p.get_by_text("Moodle de pruebas").first.scroll_into_view_if_needed()
                foto(p, f"20-{n}-{modo}"); ok(f"{n} {modo}: sin desbordar", p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                if n == "acceso": p.get_by_role("button", name="Conectar", exact=True).click(); foto(p, f"21-conectar-{modo}")
                c.close()

        # El plugin de entregas, con peticiones firmadas desde fuera del navegador
        plat = api(a, "lti/plataformas")["plataformas"][0]["id"]; con = api(a, f"lti/plataformas/{plat}/plugin", {})
        def plugin(que, cuerpo):
            b, f, u, ruta = json.dumps(cuerpo).encode(), int(time.time()), secrets.token_hex(16), "/api/moodle/v1/" + que
            mac = lambda *l: hmac.new(con["secreto"].encode(), "\n".join(["PUPITRE-MOODLE-1", *map(str, l)]).encode(), "sha256").hexdigest()
            r = urllib.request.Request(URL + ruta, b, {"Content-Type": "application/json", "X-Pupitre-Conexion": con["conexion"], "X-Pupitre-Fecha": str(f), "X-Pupitre-Unica": u, "X-Pupitre-Firma": mac("peticion", con["conexion"], "POST", ruta, f, u, hashlib.sha256(b).hexdigest())})
            with urllib.request.urlopen(r, context=ssl.create_default_context(cafile=str(DATOS / "tls/raiz.pem"))) as x: t = x.read(); assert x.headers["X-Pupitre-Firma"] == mac("respuesta", con["conexion"], u, 200, hashlib.sha256(t).hexdigest()); return json.loads(t)
        jan = {"id": al.evaluate("M.cfg.userId") and str(al.evaluate("M.cfg.userId")), "rol": "alumno", "nombre": "Jan Serra"}; l = plugin("escritorios", {"persona": jan, "plantilla": ""})["escritorios"]; l = [x for x in l if escritorio.endswith(x["id"])]
        ok("el plugin ve el escritorio del mismo alumno que entró por LTI", len(l) == 1 and l[0]["bytes"] > 0, l)
        pase = plugin("entrada", {"persona": jan, "escritorio": l[0]["id"]})["pase"]; p = al.context.browser.new_context(locale="es-ES").new_page(); p.goto(URL + "/moodle/entrar?pase=" + pase); expect(p.get_by_role("button", name="Entrar como Jan Serra")).to_be_visible(); foto(p, "16-pase"); p.get_by_role("button", name="Entrar como Jan Serra").click(); p.wait_for_url(re.compile("/consola")); expect(p.locator("#estado")).to_have_text("Conectado", timeout=60000); ok("un pase del plugin abre el escritorio", True)
        p.goto(URL + "/moodle/entrar?pase=" + pase); expect(p.get_by_text("ya no vale")).to_be_visible(); ok("el pase no vale dos veces", True)
        # Entregar esa máquina de verdad y abrirla como docente
        pet = str(uuid.uuid4()); mia = l[0]["id"]; r = plugin("entregar", {"peticion": pet, "persona": jan, "escritorio": mia, "titulo": "Servidor web", "solicitada": int(time.time()), "tarea": "1", "intento": 1}); ok("el plugin pide guardar la máquina", r["estado"] == "guardando", r)
        for _ in range(90):
            r = plugin("entrega", {"peticion": pet})
            if r["estado"] != "guardando": break
            time.sleep(2)
        ok("la máquina queda guardada con su recibo", r["estado"] == "guardada" and r["bytes"] > 0 and len(r["huella"]) == 64, r)
        marta = {"id": str(t.evaluate("M.cfg.userId")), "rol": "docente", "nombre": "Marta Vidal"}; pase = plugin("entrada", {"persona": marta, "peticion": pet, "rotulo": "Participante 1"})["pase"]; z = nav.new_context(locale="es-ES").new_page(); z.goto(URL + "/moodle/entrar?pase=" + pase)
        z.get_by_role("button", name="Entrar como Marta Vidal").click(); z.wait_for_url(re.compile("/consola")); expect(z.locator("#estado")).to_have_text("Conectado", timeout=150000); z.wait_for_selector("#pantalla canvas"); z.wait_for_timeout(8000); foto(z, "22-copia-docente"); ok("el docente abre una copia, con el nombre que dice Moodle", "Participante 1" in z.locator("body").inner_text() and "Jan" not in z.locator("body").inner_text())
        parar(z.url.split("id=")[1]); z.context.close(); r = plugin("soltar", {"peticiones": [pet]}); ok("soltarla borra la copia guardada", r == {})
        if os.environ.get("CONTRATO"):          # moodle/pruebas/contrato.py: el trato con el plugin, visto desde el otro lado
            parar(mia); r = subprocess.run([sys.executable, os.environ["CONTRATO"], URL, "entregas"], env={**os.environ, "PUPITRE_CONEXION": con["conexion"], "PUPITRE_SECRETO": con["secreto"], "SIN_CERTIFICADO": "1"}, capture_output=True, text=True)
            ok("contrato del plugin", r.returncode == 0, r.stdout[-900:] + r.stderr[-300:]); print("     ", r.stdout.count("OK "), "comprobaciones del contrato")
        ok("consola del navegador sin errores de Pupitre", not errores, errores)
    except Exception as err:
        ok("línea " + str(next(x.lineno for x in reversed(traceback.extract_tb(err.__traceback__)) if x.filename == __file__)), False, str(err)[:700])
        for n, c in enumerate(nav.contexts):
            for k, p in enumerate(c.pages):
                try: p.screenshot(path=FOTOS / f"zz-{n}-{k}.png")
                except Exception: pass
    finally:
        # Moodle queda como estaba
        if tipo: m.goto(MOODLE + "/mod/lti/toolconfigure.php"); m.goto(f"{MOODLE}/mod/lti/typessettings.php?action=delete&id={tipo}&sesskey=" + m.evaluate("M.cfg.sesskey"))
        if curso: m.goto(f"{MOODLE}/course/delete.php?id={curso}"); m.locator("form[action*='course/delete.php'] button, form[action*='course/delete.php'] input[type=submit]").last.click(); m.wait_for_load_state()
        m.goto(MOODLE + "/course/management.php?categoryid=1"); print("limpio:", CURSO not in m.content()); m.goto(MOODLE + "/mod/lti/toolconfigure.php"); m.wait_for_timeout(1500); print("sin herramienta:", CURSO not in m.content())
    nav.close()
print("fallos:", malos); sys.exit(bool(malos))
