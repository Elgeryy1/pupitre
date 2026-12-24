"""Los últimos avisos y el número de un error, en un navegador de verdad contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/averias_web.py target/debug/pupitre"""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3

from aula_solo import gente
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-averias")
ERRORES = []


def preparar(a):
    gente(a)
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('propio','Taller de avisos',4,4,'base','propio','vdi-propio',1024,1,'aislada','listo',0)")


async def abrir(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # Los 403, 404 y 500 de la prueba los apunta el navegador por su cuenta.
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
    await p.goto(url)
    return c, p


async def foto(p, nombre, ancho):
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
    assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)


async def mi_cuenta(p, ancho):
    boton = p.locator("button[title='Mi cuenta']:visible").first
    await boton.click()
    return p.get_by_role("dialog", name="Mi cuenta")


async def vuelta(navegador, url, sesiones, ancho):
    c, p = await abrir(navegador, url, sesiones["alumno"], ancho)
    await p.get_by_text("Taller de avisos").first.wait_for()
    # Un aviso de los que se van solos y un fallo del portal.
    await p.evaluate("import('/web/nucleo.js').then((m) => m.avisar('Contraseña cambiada.'))")
    error = await p.evaluate("""import('/web/nucleo.js').then(async (m) => { try { await m.api('escritorios/propio/forzar', 'POST'); } catch (e) { m.avisar(e.message, true); return e.message; } })""")
    numero = re.search(r"Número para pedir ayuda: (\d{6})", error)[1]
    await foto(p, "error", ancho)
    await p.get_by_role("button", name="Cerrar el aviso").click()
    # Tras recargar la pestaña siguen ahí.
    await p.reload()
    await p.get_by_text("Taller de avisos").first.wait_for()
    d = await mi_cuenta(p, ancho)
    await d.get_by_role("button", name="Últimos avisos (2)").click()
    lista = p.get_by_role("dialog", name="Últimos avisos")
    texto = await lista.inner_text()
    assert numero in texto and "Contraseña cambiada." in texto and re.search(r"\d\d:\d\d", texto), texto
    assert "fallo de prueba" not in texto, texto
    await foto(p, "lista", ancho)
    await lista.get_by_role("button", name="Cerrar").last.click()
    # Al salir se borran.
    await p.evaluate("import('/web/nucleo.js').then((m) => m.salir())")
    await p.get_by_label("Contraseña").first.wait_for()
    assert await p.evaluate("sessionStorage.getItem('avisos')") is None
    await c.close()

    c, p = await abrir(navegador, url + "/#actividad", sesiones["docente"], ancho)
    await p.get_by_role("heading", name="Actividad").first.wait_for()
    assert await p.get_by_role("button", name="Buscar un error").count() == 0
    await c.close()

    c, p = await abrir(navegador, url + "/#actividad", sesiones["admin"], ancho)
    await p.get_by_role("button", name="Buscar un error").click()
    d = p.get_by_role("dialog", name="Buscar un error")
    await d.get_by_label("Número").fill("000000" if numero != "000000" else "000001")
    await d.get_by_role("button", name="Buscar").click()
    await d.get_by_text("No hay ningún error con ese número.").wait_for()
    await foto(p, "no-hay", ancho)
    await d.get_by_label("Número").fill(numero)
    await d.get_by_role("button", name="Buscar").click()
    hallado = p.get_by_role("dialog", name="Error " + numero)
    texto = await hallado.inner_text()
    assert all(x in texto for x in ("alumno", "POST /api/escritorios/propio/forzar", "fallo de prueba")), texto
    await foto(p, "hallado", ancho)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones):
                async with rust(datos):
                    pass
                with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                    db.execute("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.quien='alumno' AND NEW.que<>'Salida' BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END")
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones, ancho)
                    await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Avisos y números de error en el navegador: bien")

asyncio.run(main())
