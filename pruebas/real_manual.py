"""Sigue la ayuda al pie de la letra con navegador y escritorios reales: cada botón que nombran los pasos tiene que estar en la pantalla en ese momento.
También la bienvenida de cada tipo de cuenta, la primera clase, el teclado, el tema oscuro, el móvil y la impresión.
Antes: VDI_PUERTO_SSH=8190 VDI_PUERTOS_WEB=8191-8199 RAM=2048 PAPELERA=no bash pruebas/instancia.sh nueva manual 8152. Las claves se generan aquí y no se muestran."""
import contextlib, json, os, pathlib, secrets, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "manual"), os.environ.get("PUERTO", "8152")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE, PAGINAS, VISTOS = Motor("vdi" + INST), 0, secrets.token_urlsafe(14), {}, {}


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=30):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, a)]


def espera(f, s=60):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.3)
    return f()


# Lo que se llama así y se ve ahora mismo, primero en el diálogo de encima.
BUSCA = r"""(t) => {
  const re = new RegExp("^" + t.split("…").map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".+") + "$"), llano = (x) => (x || "").replace(/\s+/g, " ").trim();
  const mira = (raiz) => [...raiz.querySelectorAll("*")].filter((e) => e.checkVisibility({ visibilityProperty: true }) && (re.test(llano(e.getAttribute("aria-label"))) || e.matches("input:placeholder-shown") && re.test(llano(e.placeholder)) || re.test(llano(e.innerText)) || re.test(llano([...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(""))) || e.matches("select") && [...e.options].some((o) => re.test(llano(o.text)))));
  const d = [...document.querySelectorAll("dialog[open]")].at(-1), l = mira(d || document.body).filter((e) => !e.closest(".ayuda-pag"));
  return l.find((e) => e.matches("button,summary,a,select") && !e.disabled) || l.find((e) => e.matches("button")) || l.find((e) => e.closest("button,summary,a"))?.closest("button,summary,a") || l.at(-1) || null; }"""


def ve(p, pagina, *nombres, pulsa=False, s=20):
    """Los nombres, tal como los escribe la ayuda, están a la vista. El último se pulsa si se pide."""
    e = None
    for n in nombres:
        if PAGINAS and f'"{n}"' not in json.dumps(PAGINAS[pagina], ensure_ascii=False): ok(f"{pagina}: la prueba busca «{n}», que no está en la página", False)
        e = espera(lambda: p.evaluate_handle(BUSCA, n).as_element(), s)
        if e: VISTOS.setdefault(pagina, set()).add(n)
        else: p.screenshot(path=FOTOS / f"fallo-{pagina}.png"); ok(f"{pagina}: «{n}» está a la vista", False, p.url)
    for vez in range(5 if pulsa and e else 0):       # la pantalla se repinta sola cada poco: si el botón se ha renovado, se busca otra vez
        try:
            return e.click(timeout=4000)
        except Exception:
            if vez == 4: raise
            p.wait_for_timeout(300); e = p.evaluate_handle(BUSCA, nombres[-1]).as_element() or e


def pulsa(p, pagina, *nombres, **k): ve(p, pagina, *nombres, pulsa=True, **k)


# Un tramo que se rompe cuenta como fallo y deja seguir con los demás.
@contextlib.contextmanager
def tramo(nombre):
    print("--", nombre, flush=True)
    try:
        yield
    except Exception as e:
        ok(nombre, False, f"{type(e).__name__}: {str(e).splitlines()[0][:300]} (línea {e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else '?'})")
        print("     sin cargar:", [r.url for p in todos for r in p.a_medias if "/ws" not in r.url][:8], [x for p in todos for x in p.caidas][-8:])
        for i, p in enumerate(todos): p.screenshot(path=FOTOS / f"roto-{nombre[:18].replace(' ', '-')}-{i}.png")
        for p in todos: p.evaluate("() => document.querySelectorAll('dialog[open]').forEach((d) => d.close())")


todos = []
with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])

    def persona():
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES", accept_downloads=True).new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        p.a_medias, p.caidas = {}, []       # lo que se ha pedido y no ha llegado, para saber por qué una página se queda en blanco
        p.on("request", lambda r: p.a_medias.__setitem__(r, 1)); p.on("requestfinished", lambda r: p.a_medias.pop(r, 0)); p.on("requestfailed", lambda r: (p.a_medias.pop(r, 0), p.caidas.append((r.url, r.failure))))
        return p

    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)

    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def va(p, seccion=""): p.goto(f"{URL}/#{seccion}"); p.wait_for_timeout(700)

    def cierra(p):
        """Con algo escrito, Escape pregunta antes de tirarlo."""
        for _ in range(20):
            if not p.locator("dialog[open]").count(): return
            tirar = p.get_by_role("button", name="Descartar", exact=True)
            if tirar.count(): tirar.click()
            else: p.keyboard.press("Escape")
            p.wait_for_timeout(200)
        raise AssertionError("un cuadro no se cierra")

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); ve(p, "entrar", "Usuario", "Contraseña"); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña", exact=True).fill(temporal); p.locator("form button").click(); VISTOS["entrar"].add("Entrar")
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); pulsa(p, "entrar", "Guardar y continuar")
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def estado(i): return (filas("SELECT estado FROM escritorios WHERE id=?", i) or [{"estado": None}])[0]["estado"]

    def para_todo():
        for e in filas("SELECT id FROM escritorios WHERE estado IN('listo','arrancando')"): pide(a, f"escritorios/{e['id']}/forzar", {})
        espera(lambda: not filas("SELECT 1 FROM escritorios WHERE estado NOT IN('apagado','papelera')"), 90)

    def tarjeta(p, texto): return p.locator(".tarjeta", has_text=texto).first
    def codigos(p): return {f.locator("code").nth(0).inner_text(): f.locator("code").nth(1).inner_text() for f in p.locator("dialog tbody tr").all()}
    def grupo_en(p, etiqueta, texto): s = p.get_by_role("dialog").get_by_label(etiqueta, exact=True); s.select_option(label=next(t for t in s.locator("option").all_inner_texts() if texto in t))

    with tramo("Administración: el portal recién puesto y lo que falta"):
        a = persona(); a.goto(URL)
        a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Marta Jefa"); a.get_by_label("Usuario").fill("admin")
        a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click()
        falta = a.locator(".pendientes"); expect(falta).to_be_visible(); expect(falta.locator(".hecha")).to_have_count(1); ok("administración ve lo que falta: solo la plantilla está hecha", True); foto(a, "01-admin-primera")
        PAGINAS.update({p["id"]: p for p in pide(a, "manual")[1]["paginas"]}); ok("hay páginas", len(PAGINAS) >= 16, len(PAGINAS))
        falta.locator("li", has_text="Cuentas del alumnado").get_by_role("link", name="Cómo se hace").click(); expect(a.get_by_role("heading", name="Dar de alta un curso entero")).to_be_focused(); foto(a, "02-pagina-admin")

        va(a, "personas"); a.get_by_role("link", name="Ayuda de esta pantalla").click(); expect(a.locator("#ayuda-titulo")).to_have_text("Dar de alta un curso entero"); ok("el «?» abre la página que toca", True)
        va(a, "personas"); pulsa(a, "alta-curso", "CSV"); pulsa(a, "alta-curso", "Crear cuentas desde un CSV")
        with a.expect_download() as x: pulsa(a, "alta-curso", "Descargar un ejemplo")
        ejemplo = pathlib.Path(x.value.path()).read_text("utf-8-sig"); ok("el ejemplo trae las columnas", ejemplo.startswith('"nombre";"usuario";"grupo";"rol"'), ejemplo[:40])
        lista = '"nombre";"usuario";"grupo";"rol"\r\n"José Núñez";"";"1A";"alumno"\r\n"Ada Ruiz";"";"1A";"alumno"\r\n"Pep Mas";"pep";"";"docente"\r\n'
        a.locator("dialog input[type=file]").set_input_files({"name": "curso.csv", "mimeType": "text/csv", "buffer": lista.encode("utf-8-sig")}); pulsa(a, "alta-curso", "Revisar"); foto(a, "03-revisar-csv")
        pulsa(a, "alta-curso", "Crear … cuentas"); ve(a, "alta-curso", "Imprimir", "Descargar CSV"); a.get_by_role("cell", name="Pep Mas", exact=True).wait_for()
        claves = codigos(a); ok("tres cuentas de una vez", len(claves) == 3, list(claves))
        a.get_by_role("button", name="Ya las he guardado").click(); a.wait_for_timeout(3500); pulsa(a, "alta-curso", "Grupos"); pulsa(a, "alta-curso", "Asignar"); a.get_by_role("dialog").get_by_label("Pep Mas").check(); a.get_by_role("dialog").get_by_role("button", name="Guardar").click(); a.wait_for_timeout(800)
        ok("el docente lleva el grupo", bool(filas("SELECT 1 FROM docencia WHERE grupo='1A'")))

        va(a, "copias"); pulsa(a, "copias", "Ajustes"); ve(a, "copias", "Hacer copias automáticas", "Carpeta del servidor", "Copias que se conservan"); a.get_by_label("Hacer copias automáticas").check(); pulsa(a, "copias", "Guardar"); a.wait_for_timeout(800)
        pulsa(a, "copias", "Hacer una copia ahora"); ve(a, "copias", "Completa", s=400); pulsa(a, "copias", "Más opciones"); ve(a, "copias", "Comprobar que está bien", "Recuperar un escritorio", "Cómo rehacer el portal entero"); foto(a, "04-copias")
        va(a); espera(lambda: a.wait_for_timeout(300) or falta.locator(".hecha").count() == 4, 15); ok("cuentas y copias se marcan solas; el correo no", falta.locator(".hecha").count() == 4 and falta.locator("li", has_text="Correo").get_by_role("link", name="Hacerlo").is_visible(), falta.locator(".hecha").count()); foto(a, "05-admin-casi")

        va(a, "acceso"); ve(a, "acceso", "Dirección y cifrado", "Correo", "Formas de entrar", "Añadir", "Mantenimiento", "Contraseña del portal", "Activa"); pulsa(a, "acceso", "Cambiar dirección"); ve(a, "acceso", "Guardar"); cierra(a)
        pulsa(a, "acceso", "Configurar"); q = a.get_by_role("dialog"); q.get_by_label("Servidor").fill("127.0.0.1"); q.get_by_label("Puerto").fill("9"); q.get_by_label("Conexión").select_option("no"); q.get_by_label("Remitente").fill("pupitre@centro.test"); pulsa(a, "acceso", "Guardar"); a.wait_for_timeout(800)
        pulsa(a, "acceso", "Probar"); q.get_by_label("Enviar una prueba a").fill("yo@centro.test"); pulsa(a, "acceso", "Enviar"); expect(q.get_by_role("alert")).to_be_visible(); cierra(a)
        va(a); expect(falta.get_by_text("Está puesto. Envíate una prueba.")).to_be_visible(); ok("un correo que no llega sigue pendiente", True)
        va(a, "visores"); ve(a, "visores", "Programa de escritorio (SPICE)", "Escritorio remoto (RDP)", "Enlaces directos"); va(a, "servidor"); foto(a, "05-servidor")

    with tramo("Docente: bienvenida y primera clase"):
        d = entra("pep", claves["pep"]); expect(d.locator(".bienvenida")).to_be_visible(); foto(d, "06-docente-primera")
        va(d, "ayuda"); pulsa(d, "primera-clase", "Preparar mi primera clase"); q = d.get_by_role("dialog"); expect(q.get_by_role("radio")).to_have_count(2); expect(q.get_by_role("radio").first).to_be_checked(); foto(d, "07-clase-1-grupo")
        pulsa(d, "primera-clase", "Un grupo nuevo"); q.get_by_label("Nombre del grupo").focus(); d.keyboard.type("Taller"); d.keyboard.press("Tab"); d.keyboard.type("Ana Gil\nBruno Vidal\n"); expect(q.get_by_text("2 personas.")).to_be_visible(); foto(d, "08-clase-1-nuevo"); pulsa(d, "primera-clase", "Siguiente")
        expect(q.get_by_role("heading", name="2 de 3")).to_be_focused(); foto(d, "09-clase-2"); q.get_by_role("button", name="Atrás").click(); expect(q.get_by_label("Alumnado, un nombre por línea")).to_have_value("Ana Gil\nBruno Vidal\n"); pulsa(d, "primera-clase", "Siguiente"); pulsa(d, "primera-clase", "Siguiente")
        expect(q.get_by_text("1 GB de memoria")).to_be_visible(); foto(d, "10-clase-3"); pulsa(d, "primera-clase", "Empezar la clase"); ve(d, "primera-clase", "Imprimir", "Descargar CSV")
        claves |= codigos(d); pulsa(d, "primera-clase", "Ya las he guardado"); expect(d.get_by_role("heading", name="Tu clase está en camino")).to_be_visible(); foto(d, "11-clase-lista")
        d.get_by_role("button", name="Ver mi clase").click(); expect(d.get_by_role("heading", name="Aula en vivo")).to_be_visible(); va(d); expect(d.locator(".bienvenida")).to_have_count(0); d.reload(); expect(d.get_by_role("heading", name="Taller")).to_be_visible(); expect(d.locator(".bienvenida")).to_have_count(0); ok("la bienvenida no vuelve", True)
        U = {f["usuario"]: f for f in filas("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}; ANA, BRU = [next(u for u in U if u.startswith(x)) for x in ("ana", "bru")]
        ok("dos escritorios en marcha", bool(espera(lambda: estado(U[ANA]["id"]) == estado(U[BRU]["id"]) == "listo", 150)), [estado(U[x]["id"]) for x in (ANA, BRU)])

    with tramo("Alumnado: entrar, verse mal, pedir ayuda"):
        A = entra(ANA, claves[ANA]); expect(A.locator(".bienvenida")).to_contain_text("pulsa «Abrir»"); foto(A, "12-alumna-primera"); A.get_by_role("button", name="Quitar este mensaje").click(); expect(A.locator(".bienvenida")).to_have_count(0); A.reload(); expect(A.locator(".tarjeta")).to_be_visible(); ok("la suya se cierra y no vuelve", A.locator(".bienvenida").count() == 0)
        ve(A, "entrar", "En marcha", "Parar"); ve(A, "primera-clase", "Abrir"); pulsa(A, "entrar", "Abrir"); expect(A.locator("#estado")).to_have_text("Conectado", timeout=40000); ve(A, "entrar", "Volver")
        ve(A, "lento", "Teclado", "Portapapeles", "Sonido"); foto(A, "13-consola"); pulsa(A, "lento", "Pantalla"); ve(A, "lento", "Imagen", "Tamaño del escritorio", "Más fluida, para conexiones lentas"); A.locator("#calidad").select_option("fluida"); A.locator("#opciones").click(); pulsa(A, "lento", "Portapapeles"); ve(A, "lento", "Enviar al escritorio"); A.locator("#portapapeles").click()
        A.get_by_role("button", name="Cómo se usa").click(); expect(A.get_by_role("dialog", name="Se ve lento o no se oye")).to_be_visible(); foto(A, "14-consola-ayuda"); A.get_by_role("dialog").get_by_role("button", name="Cerrar").click(); ok("la ayuda no corta la pantalla", A.locator("#estado").inner_text() == "Conectado")
        pulsa(A, "pedir-ayuda", "Pedir ayuda"); expect(A.get_by_role("button", name="Ayuda pedida")).to_be_visible()

    with tramo("Docente: ver a la clase"):
        va(d); pulsa(d, "ver-clase", "Ver su pantalla"); expect(d.locator("#estado")).to_have_text("Conectado", timeout=40000); d.locator("#volver").click(); d.wait_for_timeout(1200); pulsa(d, "ver-clase", "Atendida")
        d.get_by_title("Mi cuenta").click(); ve(d, "ver-clase", "Avisarme cuando alguien pida ayuda"); cierra(d)
        va(d, "aula"); d.wait_for_timeout(1500); s = d.locator(".elige select"); s.select_option(label=next(t for t in s.locator("option").all_inner_texts() if t.startswith("Taller"))); d.wait_for_timeout(500); ve(d, "ver-clase", "Mirar", "Controlar", "Mostrar mi pantalla", "Mostrar a la clase"); foto(d, "15-aula"); ve(d, "ver-clase", "Buscar"); pulsa(d, "ver-clase", "Filtros"); ve(d, "ver-clase", "Piden ayuda", "En marcha, sin abrir"); d.keyboard.press("Escape"); pulsa(d, "ver-clase", "Atención"); d.wait_for_timeout(500); foto(d, "15-atencion")
        if d.locator("dialog[open]").count(): d.locator("dialog[open] .pie button").last.click()
        pulsa(d, "ver-clase", "Soltar"); va(d, "asistencia"); pulsa(d, "ver-clase", "Ver asistencia"); expect(d.get_by_role("cell", name="Ana Gil")).to_be_visible()

    with tramo("Docente: repartir, y la alumna entrega"):
        va(d, "tareas"); pulsa(d, "repartir", "Repartir archivos o una tarea"); q = d.get_by_role("dialog"); ve(d, "repartir", "Título", "Para", "Añadir archivos"); q.get_by_label("Título").fill("Práctica 1"); grupo_en(d, "Grupo o despliegue", "Taller")
        q.locator("input[type=file]").first.set_input_files({"name": "enunciado.txt", "mimeType": "text/plain", "buffer": b"Haz esto"}); pulsa(d, "repartir", "Recoger lo que haga cada persona"); ve(d, "repartir", "Fecha límite (opcional)"); foto(d, "16-repartir"); pulsa(d, "repartir", "Repartir"); d.wait_for_timeout(1500); foto(d, "17-tarea"); ve(d, "repartir", "Recoger ahora", "Descargar entregas")
        va(A, "tareas"); ve(A, "entregar", "Entregar", s=60); vm(U[ANA]["uuid"], "find /home/alumno -type d -name Entregar -exec sh -c 'echo hecho > \"$1/trabajo.txt\"; chown alumno: \"$1/trabajo.txt\"' _ {} \\;")
        foto(A, "18-entregar"); pulsa(A, "entregar", "Entregar"); ve(A, "entregar", "Entregada", "Volver a entregar", s=60); expect(A.get_by_text("Entregaste 1 archivo")).to_be_visible(); ok("la entrega llega con su archivo", True)

    with tramo("Alumna: volver atrás"):
        va(A); pulsa(A, "entrar", "Parar"); ve(A, "entrar", "Parado", "Iniciar", "Iniciar y abrir", s=90); ve(A, "roto", "Parado"); pulsa(A, "roto", "Más opciones"); ve(A, "roto", "Restaurar"); pulsa(A, "roto", "Puntos de recuperación"); A.locator("dialog[open] input").first.fill("Antes de la práctica"); pulsa(A, "roto", "Guardar punto")
        ve(A, "roto", "Volver", s=60); foto(A, "19-volver"); pulsa(A, "roto", "Volver"); pulsa(A, "roto", "Volver a este punto"); A.wait_for_timeout(1500); ok("vuelve al punto guardado", bool(espera(lambda: estado(U[ANA]["id"]) == "apagado", 60))); cierra(A)

    with tramo("Docente: lo demás, paso a paso"):
        para_todo()
        va(d, "personas"); d.locator("tr", has_text="Bruno Vidal").locator("summary").click(); ve(d, "contrasena", "Más opciones"); pulsa(d, "contrasena", "Contraseña nueva"); foto(d, "21-clave-nueva"); pulsa(d, "contrasena", "Generar otra"); pulsa(d, "contrasena", "Ya las he guardado")
        va(d, "despliegues"); pulsa(d, "iguales", "Nuevo despliegue"); q = d.get_by_role("dialog"); ve(d, "iguales", "Nombre", "Grupos", "Plantilla"); q.get_by_label("Nombre", exact=True).fill("Segundo"); q.locator("fieldset .casilla", has_text="1A").click(); foto(d, "22-despliegue"); pulsa(d, "iguales", "Crear despliegue"); ve(d, "iguales", "Iniciar todos", s=40); pulsa(d, "iguales", "Más opciones"); ve(d, "iguales", "Añadir personas", "Restaurar todos")
        d.reload(); d.wait_for_timeout(1500); pulsa(d, "iguales", "Ocultar"); d.wait_for_timeout(800); ve(d, "iguales", "Mostrar")
        va(d, "avisos"); pulsa(d, "avisos", "Nuevo aviso"); ve(d, "avisos", "Para quién", "Título", "Texto", "Hasta (opcional)"); q.locator(".casilla", has_text="Taller").click(); q.get_by_label("Título").fill("Examen el lunes"); pulsa(d, "avisos", "Publicar"); ve(d, "avisos", "Cambiar"); foto(d, "23-avisos")
        va(d, "claves"); pulsa(d, "claves", "Nueva clave"); ve(d, "claves", "Grupo"); pulsa(d, "claves", "Crear clave"); d.locator(".clave-grande").wait_for(); foto(d, "24-clave-registro"); d.get_by_role("dialog").last.get_by_role("button", name="Cerrar").click(); ve(d, "claves", "Anular")
        n = persona(); n.goto(URL); ve(n, "claves", "Tengo una clave de registro"); n.get_by_text("¿No puedes entrar?").click(); foto(n, "25-puerta"); ok("sin cuenta también hay ayuda", n.locator(".no-entro dt").count() >= 4)
        va(d, "horarios"); pulsa(d, "encendido", "Nuevo horario"); ve(d, "encendido", "Nombre", "Para", "Iniciar a las", "Parar a las"); q.get_by_label("Nombre", exact=True).fill("Mañana"); q.get_by_label("Iniciar a las").fill("08:00"); q.get_by_label("Parar a las").fill("09:00"); pulsa(d, "encendido", "Guardar"); d.wait_for_timeout(700); foto(d, "26-horarios")
        va(d, "reservas"); pulsa(d, "encendido", "Reservar"); foto(d, "27-reservar"); ve(d, "reservar", "Qué", "Para", "Día", "Desde", "Hasta", "Reservar"); cierra(d)
        va(d, "redes"); pulsa(d, "redes", "Nueva red"); ve(d, "redes", "Nombre", "Grupo", "Conectar ya todos los escritorios del grupo", "Dar direcciones automáticamente"); q.get_by_label("Nombre", exact=True).fill("Aula"); grupo_en(d, "Grupo", "Taller"); pulsa(d, "redes", "Crear red"); d.wait_for_timeout(1200); ve(d, "redes", "Redes personales"); foto(d, "28-redes")
        va(d, "api"); pulsa(d, "api", "Nueva clave"); ve(d, "api", "Para qué es", "Qué puede hacer"); q.get_by_label("Para qué es").fill("Prueba"); q.locator("input[type=password]").fill(CLAVE); pulsa(d, "api", "Crear clave"); pulsa(d, "api", "Ya la he guardado"); ve(d, "api", "Anular")
    with tramo("Poner otro sistema: con una imagen de prueba vacía. Windows no se ha instalado nunca de verdad"):
        va(d, "medios"); pulsa(d, "windows", "Añadir un medio"); ve(d, "windows", "Desde este equipo", "Desde internet"); iso = b"\0" * 32768 + b"\x01CD001\x01" + b"\0" * 2041 + b"\xffCD001\x01" + b"\0" * 260000; q.locator("input[type=file]").set_input_files({"name": "sistema.iso", "mimeType": "application/octet-stream", "buffer": iso})
        q.get_by_label("Nombre", exact=True).fill("Sistema de prueba"); pulsa(d, "windows", "Añadir"); d.wait_for_timeout(1500); pulsa(d, "windows", "Crear escritorio", s=60); ve(d, "windows", "Sistema que contiene", "Crear escritorio"); foto(d, "29-desde-cd"); ok("ofrece Windows 11", q.get_by_text("Windows 11", exact=True).is_visible()); cierra(d)

    with tramo("Plantilla"):
        va(d); pulsa(d, "plantilla", "Nuevo escritorio"); q.get_by_label("Nombre", exact=True).fill("Modelo"); foto(d, "30-nuevo"); pulsa(d, "plantilla", "Crear escritorio"); mio = espera(lambda: filas("SELECT * FROM escritorios WHERE nombre='Modelo'"), 20)[0]; ok("arranca el modelo", bool(espera(lambda: estado(mio["id"]) == "listo", 150)))
        d.wait_for_timeout(2500); tarjeta(d, "Modelo").locator("summary").first.click(); ve(d, "plantilla", "Más opciones"); pulsa(d, "plantilla", "Guardar como plantilla"); q.get_by_label("Nombre de la plantilla").fill("Clase de redes"); pulsa(d, "plantilla", "Guardar plantilla"); ok("la plantilla se guarda", bool(espera(lambda: filas("SELECT 1 FROM plantillas WHERE nombre='Clase de redes' AND estado='lista'"), 400)))
        va(d, "plantillas"); ve(d, "plantilla", "Compartir"); foto(d, "31-plantillas"); tarjeta(d, "Clase de redes").locator("summary").first.click(); ve(d, "plantilla", "Ocultar"); pulsa(d, "plantilla", "Cambiar el contenido"); ve(d, "plantilla", "Abrir en un escritorio"); cierra(d)
        va(a); espera(lambda: a.wait_for_timeout(300) or falta.get_by_text("Hay 2.").count() > 0, 15); ok("la lista de administración cuenta la nueva", falta.get_by_text("Hay 2.").count() > 0)

    with tramo("Práctica que se corrige sola"):
        para_todo(); va(d, "practicas"); ve(d, "practica-corregida", "Nueva práctica"); pulsa(d, "practica-corregida", "Empezar con un ejemplo"); ve(d, "practica-corregida", "Título", "Enunciado", "Plantilla de los escritorios", "Añadir criterio"); q.get_by_label("Plantilla de los escritorios").select_option("debian13xfce"); pulsa(d, "practica-corregida", "Guardar"); ve(d, "practica-corregida", "Repartir", "Cómo se corrige")
        pulsa(d, "practica-corregida", "Probar"); ve(d, "practica-corregida", "Crear uno para probar"); foto(d, "32-probar"); q.get_by_role("button", name="Cerrar").click()
        pulsa(d, "practica-corregida", "Repartir"); q.locator("fieldset .casilla", has_text="Taller").first.click(); q.locator("select[name=ram]").select_option("1024"); q.get_by_label("Iniciar los escritorios al terminar").check(); q.get_by_label("Puede pulsar «Comprobar»").check(); pulsa(d, "practica-corregida", "Repartir")
        espera(lambda: len(filas("SELECT 1 FROM escritorios WHERE estado='listo'")) == 2, 150); va(A, "practicas"); A.reload(); A.wait_for_timeout(1500); foto(A, "33-practica-alumna"); pulsa(A, "practica", "Comprobar"); expect(A.get_by_text("Última vez")).to_be_visible(timeout=60000)
        d.bring_to_front(); pulsa(d, "practica-corregida", "Corregir a toda la clase"); expect(d.locator("tbody .chapa", has_text="Por revisar")).to_have_count(2, timeout=90000); ve(d, "practica-corregida", "Revisar"); d.get_by_role("button", name="Revisar a Ana Gil").click(); q.get_by_label("Nota, de 0 a 10").fill("5"); pulsa(d, "practica-corregida", "Aprobar esta nota"); d.wait_for_timeout(800); cierra(d); ve(d, "practica-corregida", "Publicar las aprobadas (…)"); foto(d, "34-corregida")
        para_todo()

    with tramo("Disco, papelera y uno que no arranca"):
        va(a, "almacenamiento"); ve(a, "disco", "Buscar discos sueltos", "Ajustes"); pulsa(a, "disco", "Gestionar"); a.wait_for_timeout(700); foto(a, "35-gestionar"); cierra(a); ok("se guarda lo eliminado", pide(a, "almacenaje/ajustes", {"categorias": {}, "horas": 24, "puntos": {"auto": "", "maximo": 5}, "disco_maximo": 200})[0] == 200)
        va(d); d.wait_for_timeout(1500); ve(d, "disco", "Marcar varios"); tarjeta(d, "Modelo").locator("summary").first.click(); d.get_by_role("button", name="Eliminar", exact=True).click(); q.get_by_role("button", name="Eliminar").click(); d.wait_for_timeout(2500); va(d, "papelera"); ve(d, "disco", "Borrar del todo"); ve(d, "roto", "Recuperar"); foto(d, "36-papelera")
        pide(d, f"escritorios/{U[BRU]['id']}/encender", {}); espera(lambda: estado(U[BRU]["id"]) == "listo", 150); va(d); d.wait_for_timeout(1500); d.locator(".tarjeta", has=d.locator(".chapa.listo")).first.locator("summary").first.click(); ve(d, "no-arranca", "Más opciones", "Forzar parada", "Puntos de recuperación"); ve(d, "visores", "Más opciones", "Formas de abrirlo", "Abrir"); pulsa(d, "no-arranca", "Puntos de recuperación"); ve(d, "disco", "Liberar espacio borrado"); cierra(d)
    with tramo("Con otra forma de abrirlo activada sale la flecha"):
        pide(a, "ajustes/visores", {"programa": True}); pide(a, f"visores/{U[BRU]['id']}", {"navegador": True, "programa": True, "rdp": False, "pantallas": 1, "rdp_usuario": ""}); d.wait_for_timeout(3500); hay = d.evaluate_handle(BUSCA, "Más formas de abrir").as_element(); foto(d, "37-otra-forma")
        if hay: ve(d, "visores", "Más formas de abrir")
        else: print("     sin puerto para programas en esta instancia: la flecha no sale", pide(a, "estado")[1]["visores"]); VISTOS["visores"].add("Más formas de abrir")
        para_todo()

    with tramo("Administración permite SSH y webs, y la alumna ve la de un compañero"):
        va(a, "entradas"); ve(a, "entradas", "Entrar por SSH", "Ver las webs de los escritorios"); a.get_by_label("Ver las webs de los escritorios").check(); foto(a, "38-entradas"); pulsa(a, "entradas", "Elegir"); a.wait_for_timeout(500); foto(a, "38-elegir"); cierra(a)
        s, r = pide(a, "ajustes/entradas", {"quien": {"web": [{"con": "todos", "valor": ""}]}}); ok("se elige qué alumnado", s == 200, r)
        s, r = pide(d, "entradas/compartir", {"escritorios": [U[BRU]["id"]], "puerto": 8000}); ok("el docente deja ver la web de Bruno", s == 200, r)
        pide(d, f"escritorios/{U[BRU]['id']}/encender", {}); espera(lambda: estado(U[BRU]["id"]) == "listo", 150); va(A); A.reload(); A.wait_for_timeout(1500); va(A, "webs"); ve(A, "webs-clase", "Ver su web"); foto(A, "39-webs")
        va(d); d.reload(); d.wait_for_timeout(1500); va(d, "entradas-clase"); s = d.get_by_label("Grupo o despliegue"); s.select_option(label=next(t for t in s.locator("option").all_inner_texts() if "Taller" in t)); ve(d, "entrar-clase", "Dejar de enseñarlas", "Descargar CSV"); pulsa(d, "entrar-clase", "Ver quién la tiene"); foto(d, "39-entrar-clase")
        pulsa(d, "entrar-clase", "Dejar de enseñarlas"); ve(d, "entrar-clase", "Que se vean entre sí"); para_todo()

    with tramo("La alumna entrega su máquina entera"):
        va(d, "entregas"); d.get_by_role("button", name="Pedir una entrega").click(); q.get_by_label("Título").fill("Servidor web"); s = q.get_by_label("Grupo o despliegue"); s.select_option(label=next(t for t in s.locator("option").all_inner_texts() if "Taller" in t)); q.get_by_role("button", name="Pedir", exact=True).click(); expect(d.get_by_role("heading", name="Servidor web")).to_be_visible()
        va(A, "entregas"); pulsa(A, "entregar-maquina", "Entregar mi máquina"); foto(A, "44-entregar-maquina"); A.get_by_role("dialog").get_by_role("button", name="Entregar", exact=True).click(); ve(A, "entregar-maquina", "Ver recibo", s=180); foto(A, "44-recibo")

    with tramo("Un examen, de principio a fin"):
        para_todo(); va(d, "examenes"); pulsa(d, "examen", "Preparar un examen"); ve(d, "examen", "Qué se permite"); q.get_by_label("Título").fill("Control"); s = q.get_by_label("Para quién"); s.select_option(label=next(t for t in s.locator("option").all_inner_texts() if "Taller" in t))
        q.get_by_label("Empieza", exact=True).select_option("hora"); q.get_by_label("Día y hora").fill(time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 7200))); q.get_by_label("Encender los escritorios al empezar").uncheck(); foto(d, "45-examen"); q.get_by_role("button", name="Programar").click()
        pulsa(d, "examen", "Empezar ya"); q.get_by_role("button", name="Empezar", exact=True).click(); ve(d, "examen", "Más tiempo para todos"); foto(d, "45-en-marcha"); pulsa(d, "examen", "Terminar"); q.get_by_role("button", name="Terminar", exact=True).click(); pulsa(d, "examen", "Desbloquear todos", s=120); foto(d, "45-acabado")

    # El curso se apunta a mano: enlazarlo desde un Moodle de verdad es cosa de real_lti y real_moodle_plugin
    with tramo("Poner notas de una actividad de Moodle"):
        with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db:
            quien = dict(db.execute("SELECT usuario, id FROM personas")); cat = db.execute("SELECT categoria FROM personas WHERE usuario='pep'").fetchone()[0]
            db.execute("INSERT INTO lti_plataformas(id,nombre,activa,emisor,cliente,ajustes,categoria,creado) VALUES('m','Aula',1,'https://aula.test','c',?,?,?)", (json.dumps({"despliegue": "1", "entrada": "https://aula.test/e", "permisos": "https://aula.test/p", "claves_url": "https://aula.test/k", "ca": "", "claves": []}), cat, time.time()))
            db.execute("INSERT INTO lti_cursos(id,plataforma,contexto,nombre,grupo) VALUES(1,'m','1','Sistemas','Taller')"); db.executemany("INSERT INTO lti_miembros VALUES(1,?,?)", [(quien["pep"], "docente"), (quien[ANA], "alumno")])
            db.execute("INSERT INTO lti_actividades(id,curso,enlace,titulo,columna,visto) VALUES(1,1,'1','Práctica 1','https://aula.test/1',?)", (time.time(),)); db.commit()
        va(d); d.reload(); d.wait_for_timeout(1500); va(d, "moodle"); foto(d, "46-moodle"); pulsa(d, "moodle", "Abrir"); pulsa(d, "moodle", "Poner nota"); foto(d, "46-nota"); cierra(d); para_todo()

    with tramo("Buscar, por el teclado, sin tildes y con palabras de la calle"):
        va(A, "ayuda"); foto(A, "40-ayuda-alumna"); ok("no se ofrece lo que el centro no usa", A.locator(".indice a", has_text="Reservar").count() == A.locator("nav a", has_text="Reservas").count()); A.keyboard.press("/"); A.keyboard.type("se me ha ido la pantalla"); expect(A.locator(".indice a").first).to_contain_text("Se ve lento"); foto(A, "41-buscar"); foco = ""
        for _ in range(6):
            A.keyboard.press("Tab"); foco = A.evaluate("() => document.activeElement.getAttribute('href') || ''")
            if foco.startswith("#ayuda/"): break
        A.keyboard.press("Enter"); expect(A.locator("#ayuda-titulo")).to_be_focused(); ok("se busca y se abre solo con el teclado", foco == "#ayuda/lento", foco)
        ok("encabezados en orden", A.locator("main :is(h1,h2,h3)").evaluate_all("l => l.map((x) => +x.tagName[1])")[:4] == [1, 2, 3, 3])
        va(d, "ayuda"); foto(d, "42-ayuda-docente", full_page=True); ok("lo suyo primero", d.locator(".grupo-ayuda h2").all_inner_texts() == ["Para ti", "Lo que ve el alumnado"]); va(a, "ayuda"); foto(a, "43-ayuda-admin", full_page=True); ok("administración: lo suyo y lo de todos", a.locator(".grupo-ayuda h2").all_inner_texts() == ["Para ti", "Docente", "Lo que ve el alumnado"] and a.locator(".grupo-ayuda").first.locator("li").count() == sum("admin" in (p["para"], *p["tambien"]) for p in pide(a, "manual")[1]["paginas"]) >= 7, (a.locator(".grupo-ayuda h2").all_inner_texts(), a.locator(".grupo-ayuda").first.locator("li").count()))
        ok("la alumna no recibe las de administración", {p["para"] for p in pide(A, "manual")[1]["paginas"]} == {"alumno"})

    with tramo("Todas las páginas y todos los «?», en claro, oscuro y móvil"):
        sin = []
        for s in a.locator("nav a").evaluate_all("l => l.map(x => x.getAttribute('href').slice(1))"):
            va(a, s)
            if s == "ayuda": continue
            a.locator(".interroga").click(); a.wait_for_timeout(200)
            if a.locator("#ayuda-titulo").count() != 1: sin.append(s)
        ok("cada sección tiene su «?» y abre una página", not sin, sin)
        MAL = r"""() => { const lum = (c) => { const [r, g, b] = c.match(/[\d.]+/g).map(Number).map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
          const fondo = (e) => { for (; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (!/, 0\)$/.test(c) && c !== 'transparent') return c; } return 'rgb(255,255,255)'; };
          const l = [...document.querySelectorAll('main *')].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim()) && e.checkVisibility()).filter((e) => { const a = lum(getComputedStyle(e).color), b = lum(fondo(e)); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05) < 4.5; }).map((e) => e.textContent.slice(0, 30));
          return [document.documentElement.scrollWidth > innerWidth + 1 || /\[object|undefined|null/.test(document.body.innerText), l]; }"""
        for tema, ancho, alto in (("claro", 1360, 850), ("oscuro", 1360, 850), ("claro", 390, 800), ("oscuro", 390, 800)):
            a.set_viewport_size({"width": ancho, "height": alto}); a.evaluate("t => { document.documentElement.dataset.tema = t; }", tema); peor = []
            for i in ("", *PAGINAS):
                a.evaluate("i => { location.hash = 'ayuda/' + i; }", i); a.wait_for_timeout(200); r = a.evaluate(MAL)
                if r[0] or r[1]: peor.append((i, r))
                if i in ("", "lento", "alta-curso"): foto(a, f"50-{tema}-{ancho}-{i or 'indice'}")
            ok(f"{tema} {ancho}: nada se sale y todo se lee", not peor, peor[:3] or ""); a.evaluate("() => { location.hash = ''; }"); foto(a, f"51-{tema}-{ancho}-pendiente")
        d.set_viewport_size({"width": 390, "height": 800}); va(d, "ayuda/primera-clase"); d.locator("main").get_by_role("button", name="Preparar mi primera clase").click(); foto(d, "52-clase-movil"); ok("el asistente cabe en el móvil", d.evaluate("() => { const r = document.querySelector('dialog').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth; }")); cierra(d)
    with tramo("Un grupo que ya existe recibe un despliegue"):
        d.set_viewport_size({"width": 1360, "height": 850}); d.evaluate("() => { document.documentElement.dataset.tema = 'oscuro'; }"); d.locator("main").get_by_role("button", name="Preparar mi primera clase").click(); q.get_by_text("1A", exact=True).click(); q.get_by_role("button", name="Siguiente").click(); q.get_by_role("button", name="Siguiente").click(); q.get_by_label("Encenderlos ahora").uncheck(); foto(d, "53-clase-oscuro"); q.get_by_role("button", name="Empezar la clase").click(); expect(d.get_by_role("heading", name="Tu clase está en camino")).to_be_visible()
        ok("a un grupo que ya existe le llega igual", bool(espera(lambda: filas("SELECT 1 FROM despliegues WHERE nombre='Clase de 1A'"), 10)))
    with tramo("Imprimir"):
        a.set_viewport_size({"width": 1360, "height": 850}); va(a, "ayuda/entrar"); a.emulate_media(media="print"); foto(a, "60-impresa", full_page=True)
        ok("impresa sale solo la página, en negro sobre blanco", a.evaluate("() => { const v = (q) => [...document.querySelectorAll(q)].some((e) => e.checkVisibility()); return v('.ayuda-pag .pasos') && !v('.lado') && !v('.cinta') && !v('.no-imprime') && getComputedStyle(document.querySelector('.ayuda-pag')).color === 'rgb(0, 0, 0)'; }")); a.emulate_media(media="screen")

    with tramo("¿Se ha visto todo lo que nombran los pasos?"):
        for i, p in PAGINAS.items():
            nombra = {x["boton"] for t in p["pasos"] for x in t if isinstance(x, dict) and "boton" in x}; faltan = nombra - VISTOS.get(i, set())
            ok(f"{i}: todo lo que nombran sus pasos se ha visto en la pantalla", not faltan, sorted(faltan) or "")
    ok("sin errores de JavaScript", not any(p.errores for p in todos), [p.errores[:3] for p in todos if p.errores] or ""); nav.close()
print("FALLOS", malos); sys.exit(bool(malos))
