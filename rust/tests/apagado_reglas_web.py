"""Las reglas de apagado en un navegador de verdad, con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/apagado_reglas_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-apagado")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho):
    async def pagina(rol):
        c = await navegador.new_context(viewport={"width": ancho, "height": 844}, reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
        return c, p

    async def foto(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    c, p = await pagina("admin")
    await p.goto(url + "/#apagado")
    await p.get_by_text("No hay ninguna: se aplica solo lo de arriba.").wait_for()
    await foto(p, "vacio")
    await p.get_by_role("button", name="Nueva regla").click()
    d = p.get_by_role("dialog", name="Nueva regla de apagado")
    await d.get_by_label("Para").select_option("general|grupo|A")
    await d.get_by_role("button", name="Guardar").click()
    await d.get_by_text("Elige al menos un plazo o si se puede prorrogar.").wait_for()
    await d.get_by_label("Si nadie lo usa durante").select_option("60")
    await foto(p, "nueva")
    await d.get_by_role("button", name="Guardar").click()
    await p.get_by_role("cell", name="Grupo A", exact=True).wait_for()
    await p.get_by_role("button", name="Nueva regla").click()
    await d.get_by_label("Para").select_option("general|persona|4")
    await d.get_by_label("Tiempo máximo encendido").select_option("480")
    await d.get_by_role("button", name="Guardar").click()
    await p.get_by_role("cell", name="Alumno", exact=True).wait_for()
    # El límite de la categoría recorta la regla y se dice.
    await p.locator('select[data-k="inactivogeneral"]').select_option("30")
    await p.get_by_text("1 hora (se queda en 30 minutos)").wait_for()
    await foto(p, "reglas")
    await c.close()

    c, p = await pagina("alumno")
    await p.goto(url + "/")
    await p.get_by_role("button", name="Información").first.click()
    d = p.get_by_role("dialog", name="Información")
    await d.get_by_text("límite de la categoría").wait_for()
    await d.get_by_text("8 horas · regla de su cuenta").wait_for()
    await foto(p, "informacion")
    await c.close()

    c, p = await pagina("admin")
    await p.goto(url + "/#apagado")
    await p.get_by_role("button", name="Quitar la regla de Grupo A").click()
    await p.get_by_role("dialog", name="Quitar la regla de Grupo A").get_by_role("button", name="Quitar").click()
    await p.get_by_role("cell", name="Grupo A", exact=True).wait_for(state="detached")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Reglas de apagado en el navegador: bien")

asyncio.run(main())
