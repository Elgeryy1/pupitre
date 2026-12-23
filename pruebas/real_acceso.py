"""Acceso con navegador y escritorios de verdad, contra una instancia creada con: RAM=3072 VENV=… bash pruebas/instancia.sh nueva acceso 8092
Los proveedores son los de servicios.py, en esta misma máquina. Uso: SERVICIOS=<python con las dependencias del portal> python pruebas/real_acceso.py"""
import json, os, pathlib, re, secrets, sqlite3, subprocess, sys, tempfile, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "acceso"), os.environ.get("PUERTO", "8092")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
AQUI, malos = pathlib.Path(__file__).parents[1], 0
C1, C2, C3 = (secrets.token_urlsafe(14) for _ in range(3))
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def uno(q, *a):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    f = db.execute(q, a).fetchone(); db.close(); return dict(f) if f else None
def pide(metodo, ruta, clave, cuerpo=None):
    r = urllib.request.Request(URL + "/api/" + ruta, method=metodo, data=json.dumps(cuerpo or {}).encode() if metodo != "GET" else None, headers={"Authorization": "Bearer " + clave, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as x: return x.status, json.load(x)
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def espera(f, s=60):
    t = time.time()
    while time.time() - t < s:
        if v := f(): return v
        time.sleep(.3)
def cartas():
    with urllib.request.urlopen(srv["cartas"]) as x: return json.load(x)

tmp = pathlib.Path(tempfile.mkdtemp()); proc = subprocess.Popen([os.environ.get("SERVICIOS", sys.executable), "-m", "pruebas.servicios", str(tmp)], cwd=AQUI)
try:
    espera(lambda: (tmp / "servicios.json").exists() and (tmp / "servicios.json").stat().st_size); time.sleep(.3); srv = json.loads((tmp / "servicios.json").read_text())
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        todas = []
        def persona(**k):
            p = nav.new_context(**{"viewport": {"width": 1360, "height": 850}, "locale": "es-ES", **k}).new_page(); p.set_default_timeout(15000); p.errores = []; todas.append(p)
            p.on("pageerror", lambda e: p.errores.append(str(e)))
            p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
            return p
        foto = lambda p, n, **k: (p.wait_for_timeout(250), p.screenshot(path=FOTOS / f"{n}.png", **k))
        def ver(p, vista): p.goto(f"{URL}/#{vista}"); p.wait_for_timeout(500)
        def dialogo(p): return p.locator("dialog").last
        def entra(p, u, c):
            p.goto(URL); p.get_by_label("Usuario").fill(u); p.get_by_label("Contraseña", exact=True).fill(c); p.get_by_role("button", name="Entrar", exact=True).click()
        dentro = lambda p: expect(p.locator(".lado")).to_be_visible()

        a = persona(); a.goto(URL)
        a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Marta Vidal"); a.get_by_label("Usuario").fill("marta")
        a.get_by_label("Contraseña", exact=True).fill(C1); a.get_by_label("Repite la contraseña").fill(C1); a.get_by_role("button", name="Crear cuenta y entrar").click(); dentro(a)

        # Configurar todo desde la interfaz
        ver(a, "acceso"); foto(a, "01-acceso-vacio", full_page=True)
        a.get_by_role("button", name="Cambiar dirección").click(); d = dialogo(a); ok("propone la dirección en uso", d.get_by_label("Dirección").input_value() == URL); d.get_by_role("button", name="Guardar").click(); expect(a.get_by_text("El portal está en")).to_be_visible()
        def nuevo(tipo, campos, regla=None, abrir=(), n=None):
            a.get_by_role("button", name="Añadir", exact=True).click()
            if n: foto(a, n + "-elige")
            dialogo(a).get_by_role("button", name=re.compile("^" + tipo)).click(); d = dialogo(a)
            for x in abrir: d.locator("summary", has_text=x).click()
            for k, v in campos.items():
                c = d.locator(f"[name={k}]"); (c.select_option(v) if c.evaluate("x=>x.tagName") == "SELECT" else c.set_checked(v) if isinstance(v, bool) else c.fill(v))
            if regla:
                d.get_by_role("button", name="Añadir regla").click(); d.get_by_label("Grupo o valor en el directorio").fill(regla[0]); d.get_by_label("Tipo de cuenta", exact=True).select_option(regla[1]); d.get_by_label("Grupo en Pupitre").fill(regla[2])
            if n: foto(a, n); d.evaluate("d=>d.scrollTo(0,99999)"); foto(a, n + "-fin")
            d.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0)
        nuevo("LDAP", {"nombre": "Centro", "servidor": "127.0.0.1", "puerto": str(srv["ldap"]), "cifrado": "starttls", "cuenta": "cn=portal,dc=centro,dc=test", "secreto": "clave de servicio", "base": "dc=centro,dc=test", "ca": srv["ca"], "grupo_atributo": "departmentNumber"},
              ("profes", "docente", "ASIX 2"), ("Certificado y opciones", "Sacar el grupo"), "02-ldap")
        nuevo("OpenID", {"nombre": "la cuenta del centro", "emisor": srv["oidc"], "cliente": "pupitre", "secreto": "secreto con : y ñ", "rol": "alumno", "grupo": "SMX 1A"}, ("profes", "docente", "ASIX 1"), (), "03-oidc")
        nuevo("SAML", {"nombre": "el portal educativo", "metadatos_url": srv["saml"] + "/metadatos", "rol": "alumno", "grupo": "SMX 1A"}, None, (), "04-saml")
        a.get_by_role("button", name="Configurar").nth(0).click(); expect(dialogo(a).locator("[name=secreto]")).to_have_attribute("placeholder", re.compile("Guardada")); ok("la contraseña guardada no vuelve", dialogo(a).locator("[name=secreto]").input_value() == ""); dialogo(a).get_by_role("button", name="Cancelar").click()
        a.locator("tr", has_text="LDAP").get_by_label("Más opciones").click(); a.get_by_role("button", name="Probar", exact=True).first.click(); dialogo(a).get_by_label("Usuario del directorio").fill("bruno"); dialogo(a).get_by_role("button", name="Buscar").click()
        expect(dialogo(a)).to_contain_text("Docente"); foto(a, "05-probar"); ok("probar LDAP sin crear cuenta", not uno("SELECT 1 FROM personas WHERE usuario='bruno'")); dialogo(a).get_by_role("button", name="Cancelar").click()
        a.locator("article", has_text="recuperar su contraseña sin").get_by_role("button", name="Configurar").click(); d = dialogo(a)
        d.locator("[name=servidor]").fill("127.0.0.1"); d.locator("[name=puerto]").fill(str(srv["smtp"])); d.locator("[name=cifrado]").select_option("no"); d.locator("[name=remitente]").fill("pupitre@centro.test"); foto(a, "06-correo"); d.get_by_role("button", name="Guardar", exact=True).click(); expect(a.locator("dialog")).to_have_count(0)
        a.locator("article", has_text="Envía como").get_by_role("button", name="Probar").click(); dialogo(a).get_by_label("Enviar una prueba a").fill("marta@centro.test"); dialogo(a).get_by_role("button", name="Enviar").click(); espera(cartas, 10); ok("correo de prueba", cartas()[0]["para"] == ["marta@centro.test"])
        ver(a, "avisos"); foto(a, "07-avisos-vacio")
        a.get_by_role("button", name="Nuevo aviso").click(); d = dialogo(a); d.get_by_label("Dónde se ve").select_option("entrada"); ok("en la entrada no se eligen destinatarios", not d.locator(".destinos").is_visible()); d.get_by_label("Título").fill("El viernes no hay portal"); d.get_by_label("Texto").fill("Cambiamos los discos del servidor de 15:00 a 18:00."); d.get_by_label("Tipo").select_option("ojo"); d.get_by_role("button", name="Publicar").click()
        expect(a.locator("tbody tr")).to_have_count(1)
        a.get_by_role("button", name="Nuevo aviso").click(); d = dialogo(a); d.get_by_label("Título").fill("Ya tenéis la plantilla de redes"); d.get_by_label("Texto").fill("Guardad el trabajo de esta semana antes de cambiar."); d.get_by_label("Todo el mundo").check(); d.get_by_label("Enlace").fill("https://centro.test/redes"); foto(a, "08-aviso"); d.get_by_role("button", name="Publicar").click()
        expect(a.locator("tbody tr")).to_have_count(2); foto(a, "09-avisos")
        ver(a, "claves"); a.get_by_role("button", name="Nueva clave").click(); d = dialogo(a); d.get_by_label("Grupo").fill("SMX 1A"); foto(a, "10-clave-nueva"); d.get_by_role("button", name="Crear clave").click(); k = a.locator(".clave-grande"); expect(k).to_be_visible(); kreg = k.inner_text(); foto(a, "11-clave"); dialogo(a).get_by_role("button", name="Cerrar").click(); foto(a, "12-claves")

        # Página de entrada y registro
        e = persona(); e.goto(URL); expect(e.get_by_role("link", name="Entrar con la cuenta del centro")).to_be_visible(); foto(e, "13-entrada", full_page=True)
        mv = persona(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True); mv.goto(URL); expect(mv.get_by_role("link", name="Entrar con la cuenta del centro")).to_be_visible(); foto(mv, "14-entrada-movil", full_page=True)
        os_ = persona(color_scheme="dark"); os_.goto(URL); expect(os_.get_by_role("link", name="Entrar con la cuenta del centro")).to_be_visible(); foto(os_, "15-entrada-oscuro", full_page=True)
        e.get_by_role("button", name="Tengo una clave de registro").click(); foto(e, "16-registro"); e.get_by_label("Clave de registro").fill(kreg.lower()); e.get_by_role("button", name="Seguir").click()
        e.get_by_label("Tu nombre").fill("Ana Gil"); e.get_by_label("Usuario").fill("ana.gil"); e.get_by_label("Contraseña", exact=True).fill(C2); e.get_by_label("Repite la contraseña").fill(C2); foto(e, "17-registro-datos"); e.get_by_role("button", name="Crear cuenta y entrar").click(); dentro(e)
        x = uno("SELECT * FROM personas WHERE usuario='ana.gil'"); ok("registro con clave", (x["rol"], x["grupo"]) == ("alumno", "SMX 1A")); expect(e.locator(".nota.aviso")).to_contain_text("plantilla de redes"); foto(e, "18-alumna-aviso")
        e.get_by_role("button", name="No volver a mostrar").click(); expect(e.locator(".nota.aviso")).to_have_count(0); e.reload(); dentro(e); ok("el aviso cerrado no vuelve", e.locator(".nota.aviso").count() == 0)

        # LDAP, OpenID Connect y SAML con el navegador entero
        l = persona(); entra(l, "bruno", "mal"); expect(l.get_by_role("alert").last).to_be_visible(); entra(l, "bruno", "clave de bruno"); dentro(l); x = uno("SELECT * FROM personas WHERE usuario='bruno'"); ok("LDAP crea y reparte", (x["rol"], x["grupo"]) == ("docente", "Informática"), f"{x['rol']} {x['grupo']}")
        o = persona(); o.goto(URL); o.get_by_role("link", name="Entrar con la cuenta del centro").click(); dentro(o); x = uno("SELECT * FROM personas WHERE usuario='eva'"); ok("OpenID Connect", (x["rol"], x["grupo"]) == ("docente", "ASIX 1"), f"{x['rol']} {x['grupo']}")
        s = persona(); s.goto(URL); s.get_by_role("link", name="Entrar con el portal educativo").click(); s.get_by_role("button", name="Seguir").click(); dentro(s); ok("SAML: la vuelta desde otra web entra a la primera", uno("SELECT nombre FROM personas WHERE usuario='gil'") == {"nombre": "Gil Roca"})
        g = {c["name"]: c for c in s.context.cookies()}; ok("cookies de sesión estrictas y sin restos de la ida", g["vdi_sesion"]["sameSite"] == "Strict" and g["vdi_sesion"]["httpOnly"] and "vdi_ida" not in g, str(list(g)))
        c = persona(); c.goto(URL + "/#entrada/permiso"); expect(c.get_by_role("alert").first).to_contain_text("no tiene permiso"); foto(c, "19-entrada-fallo"); ok("el fallo se va de la barra de direcciones", "#" not in c.url)

        # Mi cuenta: correo confirmado y recuperar la contraseña
        cuenta = lambda p: (p.goto(URL), dentro(p), p.locator("header button, .barra button, .lado button").filter(has_text=re.compile("cuenta|Ana|Marta", re.I)).first.click())
        cuenta(e); expect(e.locator(".mi-acceso")).to_contain_text("Correo"); foto(e, "20-cuenta")
        e.locator(".mi-acceso .entre", has_text="Correo").get_by_role("button").click(); d = dialogo(e); d.get_by_label("Correo").fill("ana@casa.test"); d.get_by_label("Tu contraseña").fill(C2); foto(e, "21-correo"); d.get_by_role("button", name="Guardar").click()
        carta = espera(lambda: next((x for x in cartas() if x["para"] == ["ana@casa.test"]), None), 10); e.goto(re.search(r"http\S+", carta["texto"])[0]); e.reload(); dentro(e)
        ok("correo confirmado con el enlace", bool(espera(lambda: uno("SELECT correo FROM personas WHERE usuario='ana.gil'")["correo"] == "ana@casa.test", 5)))
        r = persona(); r.goto(URL); foto(r, "22-antes"); r.get_by_role("button", name="He olvidado mi contraseña").click(); r.get_by_label("Usuario o correo").fill("ana.gil"); foto(r, "22-olvidada"); r.get_by_role("button", name="Enviar enlace").click(); expect(r.get_by_role("heading", name="Mira tu correo")).to_be_visible()
        carta = espera(lambda: (x := [x for x in cartas() if x["para"] == ["ana@casa.test"]]) and len(x) > 1 and x[-1], 10); en = re.search(r"http\S+#recuperar\S+", carta["texto"])[0]
        r.goto("about:blank"); r.goto(en); r.get_by_label("Contraseña nueva", exact=True).fill(C3); r.get_by_label("Repite la contraseña nueva").fill(C3); foto(r, "23-nueva"); r.get_by_role("button", name="Guardar").click(); expect(r.get_by_role("button", name="Entrar", exact=True)).to_be_visible()
        entra(r, "ana.gil", C3); dentro(r); e.reload(); expect(e.get_by_role("button", name="Entrar", exact=True)).to_be_visible(); ok("contraseña recuperada y sesión anterior cerrada", True)

        # API de verdad: crear y encender un escritorio con la clave, sin navegador
        ver(a, "api"); foto(a, "24-api"); a.get_by_role("button", name="Nueva clave").click(); d = dialogo(a); d.get_by_label("Para qué es").fill("Encender el aula a las 8"); d.get_by_label("Qué puede hacer").select_option(label="Todo"); d.get_by_label("Tu contraseña").fill(C1); foto(a, "25-api-nueva"); d.get_by_role("button", name="Crear clave").click()
        kapi = a.locator("dialog code.largo"); expect(kapi).to_be_visible(); kapi = kapi.inner_text(); a.get_by_role("button", name="Ya la he guardado").click(); expect(a.locator("tbody tr").first).to_contain_text("Encender el aula"); foto(a, "26-api", full_page=True)
        est, d = pide("GET", "estado", kapi); pl = d["plantillas"][0]["id"]; ana = uno("SELECT id FROM personas WHERE usuario='ana.gil'")["id"]
        est, d = pide("POST", "escritorios", kapi, {"nombre": "Redes", "plantilla": pl, "ram": 1024, "cpu": 1, "red": "internet", "encender": True, "dueno": ana}); ok("escritorio creado por la API", est == 201, str(d)[:200]); eid = d.get("id")
        estado = lambda: uno("SELECT estado FROM escritorios WHERE id=?", eid)["estado"]
        ok("en marcha de verdad", bool(espera(lambda: estado() == "listo", 90)), estado()); dom = subprocess.run(["virsh", "-c", "qemu:///system", "list", "--name"], capture_output=True, text=True).stdout; ok("libvirt lo tiene", eid in dom or "vdi" + INST in dom)

        # Mantenimiento con alguien dentro de su escritorio
        r.goto(f"{URL}/consola?id={eid}"); expect(r.locator("#estado")).to_have_text("Conectado", timeout=30000); r.wait_for_timeout(1500)
        ver(a, "acceso"); foto(a, "27-acceso", full_page=True); a.locator("article", has_text="Mantenimiento").get_by_role("button", name="Cambiar").click(); d = dialogo(a); d.get_by_label("Todo el portal").check(); d.get_by_label("Mensaje").fill("Volvemos a las 10."); foto(a, "28-mantenimiento"); d.get_by_role("button", name="Guardar").click(); expect(a.locator(".nota.aviso").first).to_contain_text("Modo mantenimiento activado")
        t = time.time(); r.wait_for_url(URL + "/", timeout=20000); ok("quien estaba en su escritorio sale", True, f"{time.time()-t:.1f} s"); foto(r, "29-consola-fuera"); ok("el escritorio sigue en marcha", estado() == "listo")
        r.goto(URL); expect(r.locator(".nota.aviso").first).to_contain_text("Volvemos a las 10"); foto(r, "30-entrada-mantenimiento"); pide("POST", f"escritorios/{eid}/apagar", kapi); espera(lambda: estado() == "apagado", 60)
        est, d = pide("POST", f"escritorios/{eid}/encender", kapi); ok("en mantenimiento no se inician escritorios", est == 503 and estado() == "apagado", d.get("error", "")); entra(l, "bruno", "clave de bruno"); expect(l.get_by_role("alert").last).to_contain_text("Volvemos"); ok("el directorio tampoco deja entrar", True)
        a.locator("article", has_text="Mantenimiento").get_by_role("button", name="Cambiar").click(); d = dialogo(a); d.get_by_label("Todo el portal").uncheck(); d.get_by_role("button", name="Guardar").click(); expect(a.locator("dialog")).to_have_count(0)

        # Condiciones de uso
        a.locator("article", has_text="Condiciones de uso").get_by_role("button", name="Escribir").click(); d = dialogo(a); d.get_by_label("Texto").fill("Este portal es para clase.\n\nEl profesorado puede ver tu pantalla durante la clase.\n\nGuarda una copia de lo importante: los escritorios se borran al acabar el curso."); foto(a, "31-condiciones"); d.get_by_role("button", name="Guardar").click()
        r.goto(URL); expect(r.get_by_role("heading", name="Condiciones de uso")).to_be_visible(); foto(r, "32-condiciones-alumna"); r.get_by_role("button", name="Aceptar y continuar").click(); expect(r.get_by_role("alert")).to_contain_text("Marca la casilla"); r.get_by_label("He leído las condiciones").check(); r.get_by_role("button", name="Aceptar y continuar").click(); r.wait_for_url("**/consola?id=*"); ok("condiciones aceptadas, y vuelve al escritorio en el que estaba", True); r.goto(URL); dentro(r)

        # Mudanza del escritorio de verdad, y encenderlo desde la otra cuenta
        est, d = pide("POST", "personas", kapi, {"usuario": "ana.nueva", "nombre": "Ana Gil", "grupo": "SMX 1A", "rol": "alumno"}); n = persona(); entra(n, "ana.nueva", d["clave"]); n.get_by_label("Contraseña temporal").fill(d["clave"]); n.get_by_label("Contraseña nueva", exact=True).fill(C2); n.get_by_label("Repite la contraseña nueva").fill(C2); n.get_by_role("button", name="Guardar y continuar").click()
        n.get_by_label("He leído").check(); n.get_by_role("button", name="Aceptar y continuar").click(); dentro(n)
        cuenta(r); r.locator(".mi-acceso").get_by_role("button", name="Llevar").click(); dialogo(r).get_by_label("Tu contraseña").fill(C3); dialogo(r).get_by_role("button", name="Crear código").click(); cod = r.locator("dialog code.largo"); expect(cod).to_be_visible(); foto(r, "33-mudanza"); cod = cod.inner_text()
        cuenta(n); n.locator(".mi-acceso").get_by_role("button", name="Traer").click(); dialogo(n).get_by_label("Código").fill(cod); dialogo(n).get_by_role("button", name="Seguir").click(); expect(dialogo(n)).to_contain_text("Redes"); foto(n, "34-mudanza-traer"); dialogo(n).get_by_role("button", name="Traer", exact=True).click()
        ok("el escritorio cambia de dueña", bool(espera(lambda: uno("SELECT p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?", eid)["usuario"] == "ana.nueva", 10)))
        n.goto(URL); n.get_by_role("button", name="Iniciar", exact=True).click(); expect(n.locator(".chapa.listo")).to_have_count(1, timeout=90000); ok("y arranca en la cuenta nueva", True)

        # Vincular desde «Mi cuenta»
        cuenta(n); n.locator(".mi-acceso .entre", has_text="Centro").first.get_by_role("button", name="Vincular").click(); d = dialogo(n); d.get_by_label("Usuario de Centro").fill("ana"); d.get_by_label("Contraseña de Centro").fill("clave de ana"); d.get_by_label("Tu contraseña").fill(C2); foto(n, "35-vincular"); d.get_by_role("button", name="Vincular").click(); expect(n.locator(".mi-acceso .entre", has_text="Centro").first).to_contain_text("Vinculada"); foto(n, "36-cuenta-vinculada")
        z = persona(); entra(z, "ana", "clave de ana"); dentro(z); ok("entra en la suya con la cuenta del directorio", uno("SELECT COUNT(*) n FROM personas WHERE usuario='ana'")["n"] == 0)
        ver(a, "personas"); a.locator("tr", has_text="ana.nueva").get_by_label("Más opciones").click(); a.get_by_role("button", name="Correo y cuentas externas").click(); expect(dialogo(a)).to_contain_text("Centro"); foto(a, "37-persona"); dialogo(a).get_by_role("button", name="Cancelar").click()

        # Solo cuentas externas: nadie de administración se queda fuera
        ver(a, "acceso"); a.locator("tr", has_text="Contraseña del portal").get_by_role("button", name="Desactivar").click(); foto(a, "38-solo-externos"); dialogo(a).get_by_role("button", name="Desactivar").click(); espera(lambda: False, 1)
        q = persona(); q.goto(URL); expect(q.get_by_role("link", name="Entrar con la cuenta del centro")).to_be_visible(); foto(q, "39-entrada-externos"); entra(q, "marta", C1); dentro(q); ok("administración entra igual con su contraseña", True)

        # Oscuro y móvil
        for nombre, k in (("oscuro", {"color_scheme": "dark"}), ("movil", {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True})):
            w = persona(**k); entra(w, "marta", C1); w.wait_for_timeout(1200)
            for v in ("acceso", "avisos", "claves", "api"):
                ver(w, v); foto(w, f"40-{nombre}-{v}", full_page=True); ok(f"{nombre}: {v} no se sale por los lados", w.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            ver(w, "acceso"); w.get_by_role("button", name="Configurar").first.click(); foto(w, f"41-{nombre}-ldap"); ok(f"{nombre}: el diálogo cabe", w.evaluate("(()=>{const r=document.querySelector('dialog').getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&document.querySelector('dialog').scrollWidth<=Math.ceil(r.width)})()"))
            w.locator("dialog").get_by_role("button", name="Añadir regla").click(); foto(w, f"42-{nombre}-reglas")
        pide("DELETE", f"escritorios/{eid}", kapi); ok("escritorio eliminado", bool(espera(lambda: not uno("SELECT 1 FROM escritorios WHERE id=?", eid), 60)))
        er = [x for p in todas for x in p.errores]; ok("sin errores en la consola del navegador", not er, str(er[:5]))
        sec = (DATOS / "secretos.json"); ok("secretos solo para el servicio", oct(sec.stat().st_mode)[-3:] == "600")
        reg = subprocess.run(["journalctl", "--user", "-u", "vdi-" + INST, "--no-pager", "-o", "cat"], capture_output=True, text=True).stdout
        ok("ni contraseñas ni claves en el registro", not [x for x in (C1, C2, C3, kapi, cod, "clave de servicio", "clave de ana", "clave de bruno", "secreto con", en.split("/")[-1]) if x in reg], f"{len(reg)} caracteres")
finally:
    proc.terminate(); proc.wait(5); import shutil; shutil.rmtree(tmp, ignore_errors=True)
print("FALLOS:", malos); sys.exit(bool(malos))
