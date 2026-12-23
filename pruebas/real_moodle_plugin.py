"""El plugin de entregas dentro de un Moodle de verdad y conectado a este Pupitre: preparar el escritorio, entregarlo, abrir la copia y calificar, todo desde Moodle.
El Moodle es una segunda aula de pruebas hecha con «aula.sh demo». Entorno: INSTANCIA, PUERTO, AULA_CONFIG (su carpeta), AULA_PROYECTO y PUENTE (dirección de este equipo vista desde los contenedores)."""
import asyncio, os, pathlib, re, shlex, subprocess, sys, threading, time, traceback
from playwright.sync_api import expect, sync_playwright
import comun_visores as C
from comun_visores import DATOS, FOTOS, PUERTO, URL, admin, ok, vm

CONFIG, PUENTE = pathlib.Path(os.environ["AULA_CONFIG"]) / "aula.env", os.environ["PUENTE"]
AULA_SH, TAREA = pathlib.Path(__file__).resolve().parents[1] / "moodle/aula.sh", "Servidor web con plantilla"
AULA = dict(shlex.split(x)[0].split("=", 1) for x in CONFIG.read_text().splitlines() if "=" in x)
MOODLE = AULA["AULA_URL"]
NOTA = "/home/alumno/entrega.txt"
expect.set_options(timeout=20000)


def puente():
    """El portal solo escucha en 127.0.0.1 y los contenedores no llegan ahí: se le abre paso por la red de esta aula, y por ninguna otra."""
    async def pasa(r, w):
        try:
            while d := await r.read(65536): w.write(d); await w.drain()
        except OSError: pass
        finally: w.close()

    async def uno(r, w):
        r2, w2 = await asyncio.open_connection("127.0.0.1", int(PUERTO)); await asyncio.gather(pasa(r, w2), pasa(r2, w))

    async def abre():
        s = await asyncio.start_server(uno, PUENTE, int(PUERTO)); listo.set(); await s.serve_forever()
    listo = threading.Event(); threading.Thread(target=lambda: asyncio.run(abre()), daemon=True).start(); assert listo.wait(5), "no se puede abrir el paso"


def conecta(a):
    s, d = a("acceso/ajustes/direccion", {"direccion": URL}); assert s < 300, d
    s, d = a("lti/plataformas", {"nombre": "Aula de pruebas", "emisor": MOODLE, "cliente": "plugin", "despliegue": "1", "docentes": True}); assert s < 300, d
    s, c = a(f"lti/plataformas/{d['id']}/plugin", {}); assert s == 201, c
    t = CONFIG.read_text()
    for k, v in (("AULA_CONEXION", c["conexion"]), ("AULA_SECRETO", c["secreto"])): t = re.sub(rf"^{k}=.*$", lambda _: f"{k}='{v}'", t, flags=re.M)
    CONFIG.write_text(t)
    r = subprocess.run(["bash", str(AULA_SH), "orden", "/opt/pupitre/configurar.php"], env={**os.environ, "PUPITRE_URL": f"http://{PUENTE}:{PUERTO}", "PUPITRE_URL_PUBLICA": URL}, capture_output=True, text=True); assert r.returncode == 0, r.stderr[-400:]


def con_agente(i, orden):
    """Recién arrancado, el agente de dentro tarda un poco en contestar."""
    for _ in range(60):
        try:
            if (r := vm(i, orden)) is not None: return r
        except Exception: pass
        time.sleep(2)
    raise AssertionError("el agente no contesta")


def main(pw):
    a = admin(); puente(); conecta(a); ok("Moodle conectado con este Pupitre", True)
    chrome = str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome"))); nav = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox"])

    def entra(quien, clave):
        p = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 850}).new_page(); p.set_default_timeout(25000); p.goto(MOODLE + "/login/index.php"); p.fill("#username", quien); p.fill("#password", AULA[clave]); p.click("#loginbtn"); p.wait_for_url("**/my/courses.php"); return p

    def tarea(p): p.goto(MOODLE + "/my/courses.php"); p.get_by_role("link", name="Sistemas operativos en red").first.click(); p.get_by_role("link", name=TAREA).first.click(); p.wait_for_url("**/mod/assign/view.php*")

    def abre(p, enlace, nombre):
        """Del enlace de Moodle a la pantalla del escritorio. Devuelve la ventana y el identificador del escritorio."""
        with p.expect_popup() as v: enlace.click()
        z = v.value; z.get_by_role("button", name="Entrar como " + nombre).click(); z.wait_for_url(re.compile("/consola"), timeout=30000); expect(z.locator("#estado")).to_have_text(re.compile("Parado|Conectado"), timeout=60000)
        if z.locator("#estado").inner_text() == "Parado": z.get_by_role("button", name="Iniciar", exact=True).click()
        expect(z.locator("#estado")).to_have_text("Conectado", timeout=180000); return z, z.url.split("id=")[1].split("&")[0]
    try:
        d = entra("docente", "AULA_CLAVE_DOCENTE"); tarea(d); num = re.search(r"id=(\d+)", d.url)[1]; d.goto(f"{MOODLE}/course/modedit.php?update={num}"); s = d.locator("#id_assignsubmission_pupitre_template")
        ok("los ajustes de la tarea enseñan las plantillas de Pupitre", "debian13xfce" in s.locator("option").evaluate_all("l => l.map(o => o.value)"), s.locator("option").all_inner_texts()); s.evaluate("e => { for (let x = e; x; x = x.parentElement) if (x.classList?.contains('collapse')) x.classList.add('show'); }")
        s.select_option("debian13xfce"); d.locator("#id_submitbutton").click(); d.wait_for_url("**/mod/assign/view.php*"); ok("la tarea queda con esa plantilla", True)
        al = entra("alumno1", "AULA_CLAVE_ALUMNADO"); tarea(al); al.get_by_role("link", name="Preparar mi escritorio").click(); expect(al.get_by_role("link", name="Abrir mi escritorio").first).to_be_visible(); al.screenshot(path=str(FOTOS / "1-preparado.png")); ok("el alumno prepara su escritorio desde Moodle", True)
        z, mio = abre(al, al.get_by_role("link", name="Abrir mi escritorio").first, "Jan Serra"); ok("y lo abre sin otra contraseña", True); z.screenshot(path=str(FOTOS / "2-escritorio.png")); C.esperar(a, mio, "listo")
        vm(mio, f"echo 'lo que entrego' > {NOTA}; sync"); tarea(al); al.get_by_role("button", name=re.compile("ntregar mi máquina")).first.click(); al.wait_for_url("**action=editsubmission**"); al.get_by_role("button", name="Entregar mi máquina").click()
        expect(al.get_by_text("Máquina entregada").first).to_be_visible(timeout=240000); al.screenshot(path=str(FOTOS / "3-entregada.png"), full_page=True); ok("entrega la máquina y Moodle enseña el recibo", al.locator(".assignsubmission_pupitre-receipt").count() > 0)
        a(f"escritorios/{mio}/encender", {}); ok("su escritorio sigue siendo suyo", C.esperar(a, mio, "listo", 180), C.fila(mio)["estado"]); con_agente(mio, "true")      # al entregar se apaga
        con_agente(mio, f"echo 'lo cambio después' > {NOTA}; sync"); z.close()
        a(f"escritorios/{mio}/forzar", {}); C.esperar(a, mio, "apagado")
        tarea(d); d.goto(d.url + "&action=grading"); f = d.locator("tr", has_text="Jan Serra"); z, copia = abre(d, f.get_by_role("link", name="Abrir la máquina"), "Marta Vidal")
        ok("el docente abre una copia, no la del alumno", copia != mio); C.esperar(a, copia, "listo"); r = None
        for _ in range(40):
            if r := vm(copia, f"cat {NOTA}"): break
            time.sleep(2)
        ok("la copia es lo entregado, no lo de después", (r or "").strip() == "lo que entrego", r); z.screenshot(path=str(FOTOS / "4-copia.png")); z.close()
        tarea(d); d.goto(d.url + "&action=grading"); m = d.locator("tr", has_text="Jan Serra").locator(".action-menu", has=d.locator("a[href*='action=grader']")).first; m.locator("[data-bs-toggle=dropdown], .dropdown-toggle").first.click(); m.locator("a[href*='action=grader']").first.click(); d.wait_for_url("**action=grader**")
        d.fill("#id_grade", "8"); d.get_by_role("button", name="Guardar cambios").first.click(); expect(d.locator(".submissiongraded")).to_be_visible(timeout=15000); tarea(al); expect(al.get_by_text("8,00").first).to_be_visible(); ok("la nota puesta en Moodle le llega al alumno", True)
        al.goto(MOODLE + "/my/courses.php?lang=ca"); expect(al.get_by_role("heading", name="Els meus cursos")).to_be_visible(); tarea(al); al.screenshot(path=str(FOTOS / "5-catalan.png"), full_page=True); ok("en catalán", "El teu escriptori" in al.locator("body").inner_text() or "màquina" in al.locator("body").inner_text())
    except Exception as err:
        ok("línea " + str(next(x.lineno for x in reversed(traceback.extract_tb(err.__traceback__)) if x.filename == __file__)), False, str(err)[:600])
        for n, c in enumerate(nav.contexts):
            for k, p in enumerate(c.pages): p.screenshot(path=str(FOTOS / f"fallo-{n}-{k}.png"), full_page=True); print("    ", p.url.split("pase=")[0])
    nav.close()


if __name__ == "__main__":
    with sync_playwright() as pw: main(pw)
    print("FALLOS", C.malos); sys.exit(bool(C.malos))
