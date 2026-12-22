"""Recorre el aula de demostración como docente y como alumnado, con un navegador de verdad. Antes: aula.sh quitar --borrar-datos y aula.sh demo.
Uso: python navegador.py <carpeta para las capturas> [axe.min.js]. Necesita Playwright. Lee las contraseñas de aula.env y no las enseña."""
import os, pathlib, re, sys
from playwright.sync_api import expect, sync_playwright

FOTOS = pathlib.Path(sys.argv[1])
FOTOS.mkdir(parents=True, exist_ok=True)
AXE = sys.argv[2] if len(sys.argv) > 2 else ""
ENV = dict(re.findall(r"^(\w+)='(.*)'$", (pathlib.Path(os.environ.get("AULA_CONFIG", pathlib.Path.home() / ".config/pupitre-aula")) / "aula.env").read_text(), re.M))
URL = ENV["AULA_URL"]
CLAVES = {"admin": ENV["AULA_ADMIN_CLAVE"], "docente": ENV["AULA_CLAVE_DOCENTE"]}
PC, MOVIL = {"viewport": {"width": 1280, "height": 800}}, {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2}
problemas = []


def foto(pg, nombre, entera=False):
    pg.wait_for_load_state("networkidle")
    ancho = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if ancho > 1:
        problemas.append(f"{nombre}: la página se sale {ancho} px de ancho")
    if AXE:
        pg.add_script_tag(path=AXE)
        for v in pg.evaluate("axe.run(document, {runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']}).then(r => r.violations.map(v => [v.id, v.nodes.map(n => n.target.join(' ') + ' | ' + (n.any[0]?.message ?? '')).slice(0, 4)]))"):
            problemas.append(f"{nombre}: axe {v[0]}: {v[1]}")
    pg.screenshot(path=FOTOS / f"{nombre}.png", full_page=entera)


def entra(nav, quien, forma, oscuro=False):
    c = nav.new_context(locale="es-ES", color_scheme="dark" if oscuro else "light", **forma)
    pg = c.new_page()
    pg.on("pageerror", lambda e: problemas.append(f"{quien}: error de JavaScript: {e}"))
    pg.goto(URL + "/login/index.php")
    pg.fill("#username", quien)
    pg.fill("#password", CLAVES.get(quien, ENV["AULA_CLAVE_ALUMNADO"]))
    pg.click("#loginbtn")
    pg.wait_for_url("**/my/courses.php")
    return pg


def tarea(pg, nombre="Instala un servidor web"):
    pg.get_by_role("link", name="Sistemas operativos en red").first.click()
    pg.get_by_role("link", name=nombre).first.click()
    pg.wait_for_url("**/mod/assign/view.php*")


def escribe(pg, nota):
    """Abre el escritorio en otra ventana y cambia lo que hay dentro."""
    with pg.expect_popup() as v:
        pg.get_by_role("link", name="Abrir mi escritorio").first.click()
    v.value.fill("textarea", nota)
    v.value.click("button")
    expect(v.value.locator("textarea")).to_have_value(nota)
    v.value.close()


def entrega(pg):
    pg.get_by_role("button", name=re.compile("ntregar mi máquina")).first.click()
    pg.wait_for_url("**action=editsubmission**")


with sync_playwright() as pw:
    nav = pw.chromium.launch()
    for nombre, forma in (("ordenador", PC), ("movil", MOVIL)):
        pg = nav.new_context(locale="es-ES", **forma).new_page()
        pg.goto(URL)
        foto(pg, f"01-portada-{nombre}")
        pg.get_by_role("link", name="Entrar").first.click()
        foto(pg, f"02-entrar-{nombre}")

    # Alumno, en el ordenador
    pg = entra(nav, "alumno1", PC)
    foto(pg, "03-mis-cursos-ordenador")
    pg.get_by_role("link", name="Sistemas operativos en red").first.click()
    foto(pg, "04-curso-ordenador")
    pg.get_by_role("link", name="Instala un servidor web").first.click()
    foto(pg, "05-tarea-ordenador")
    escribe(pg, "Apache funcionando. Soy Jan.")
    entrega(pg)
    foto(pg, "06-elegir-ordenador")
    pg.get_by_role("button", name="Entregar mi máquina").click()
    expect(pg.get_by_text("Guardando la máquina").first).to_be_visible()
    foto(pg, "07-guardando-ordenador")
    expect(pg.get_by_text("Máquina entregada").first).to_be_visible(timeout=60000)      # la página se entera sola
    foto(pg, "08-entregada-ordenador", True)
    huella = pg.locator(".assignsubmission_pupitre-receipt details code").nth(1).text_content().strip()
    escribe(pg, "Esto lo he escrito después de entregar.")

    # Alumna, en el móvil, con un fallo por el camino
    pg = entra(nav, "alumno2", MOVIL)
    foto(pg, "03-mis-cursos-movil")
    tarea(pg)
    foto(pg, "05-tarea-movil", True)
    escribe(pg, "FALLA a propósito")
    entrega(pg)
    foto(pg, "06-elegir-movil", True)
    pg.get_by_role("button", name="Entregar mi máquina").click()
    expect(pg.get_by_text("No se ha podido guardar la máquina").first).to_be_visible(timeout=60000)
    foto(pg, "09-fallo-movil", True)
    escribe(pg, "Arreglado. Soy Laia.")
    pg.get_by_role("link", name="Volver a intentarlo").click()
    expect(pg.get_by_text("Máquina entregada").first).to_be_visible(timeout=60000)
    foto(pg, "08-entregada-movil", True)

    # Tarea con plantilla: el escritorio se prepara desde Moodle
    pg = entra(nav, "alumno3", MOVIL)
    tarea(pg, "Servidor web con plantilla")
    foto(pg, "10-preparar-movil", True)
    pg.get_by_role("link", name="Preparar mi escritorio").click()
    expect(pg.get_by_role("link", name="Abrir mi escritorio").first).to_be_visible()
    foto(pg, "11-preparado-movil", True)

    # Docente
    pg = entra(nav, "docente", PC)
    tarea(pg)
    foto(pg, "12-docente-tarea-ordenador")
    pg.goto(pg.url + "&action=grading")
    foto(pg, "13-entregas-ordenador")
    fila = pg.locator("tr", has_text="Jan Serra")
    with pg.expect_popup() as v:
        fila.get_by_role("link", name="Abrir la máquina").click()
    expect(v.value.locator("textarea")).to_have_value("Apache funcionando. Soy Jan.")        # lo entregado, no lo de después
    v.value.fill("textarea", "La docente toca su copia")
    v.value.click("button")
    v.value.close()
    fila.get_by_role("link", name="Calificación").first.click()
    expect(pg.get_by_role("link", name="Abrir la máquina")).to_be_visible()
    foto(pg, "14-calificar-ordenador")
    pg.fill("#id_grade", "8")
    pg.get_by_role("button", name="Guardar cambios").first.click()
    pg.get_by_text("Los cambios se han guardado").first.wait_for(timeout=15000)
    pg = entra(nav, "docente", MOVIL)
    tarea(pg)
    pg.goto(pg.url + "&action=grading")
    foto(pg, "13-entregas-movil")

    pg = entra(nav, "alumno1", PC)
    tarea(pg)
    expect(pg.get_by_text("8,00").first).to_be_visible()
    assert pg.locator(".assignsubmission_pupitre-receipt details code").nth(1).text_content().strip() == huella, "la huella ha cambiado"
    pg.goto(URL + "/admin/settings.php?section=assignsubmission_pupitre")
    assert "Secreto" not in pg.content(), "un alumno ve los ajustes"

    pg = entra(nav, "docente", PC)
    tarea(pg)
    pg.goto(re.sub(r"/mod/assign/view.php\?id=(\d+).*", r"/course/modedit.php?update=\1", pg.url))
    foto(pg, "15-ajustes-tarea-ordenador", True)
    pg = entra(nav, "admin", PC)
    pg.goto(URL + "/admin/settings.php?section=assignsubmission_pupitre")
    foto(pg, "16-conexion-ordenador", True)
    nav.close()

print(f"Recorrido completo. {len(problemas)} cosas que mirar.", *problemas, sep="\n- ")
sys.exit(bool(problemas))
