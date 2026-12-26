"""«Pasar a la versión nueva» en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/atrasados_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from atrasados_solo import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-atrasados")
ERRORES = []


def sin_entrega(a):
    """La entrega a medias no aguanta aquí: el portal repasa las entregas cada 2 s y la cierra, antes o
    después de abrirse la página según lo que tarde Chromium. Ese caso lo cubre atrasados_solo.py."""
    preparar(a)
    a.hacer("DELETE FROM maquinas_turno")


async def vuelta(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    await p.goto(url + "/#despliegues/d")
    await p.get_by_text("escritorios van con una versión vieja de la plantilla.").wait_for()
    await foto("despliegue")
    await p.get_by_role("button", name="Pasar a la nueva").click()
    d = p.get_by_role("dialog", name="Pasar a la versión nueva")
    await d.wait_for()
    texto = await d.inner_text()
    for trozo in ("5 escritorios de 5 personas", "No se pierde nada", "Se borran para siempre", "2 días como punto de recuperación",
                  "el más antiguo de los que ya se guardaron antes de restaurar", "2 se quedan como están", "Está encendido"):
        assert trozo in texto, (trozo, texto)
    await foto("que-cambia")
    # Cancelar no toca nada.
    await d.get_by_role("button", name="Cancelar").click()
    await p.get_by_role("button", name="Pasar a la nueva").click()
    await d.get_by_role("button", name="Borrar y pasar 5").click()
    await p.get_by_text("Pasando 5 escritorios a la versión nueva.").wait_for()
    await p.get_by_text("2 escritorios van con una versión vieja de la plantilla.").wait_for()
    await foto("hecho")
    await p.get_by_role("button", name="Pasar a la nueva").click()
    await d.get_by_text("Ahora no se puede pasar ninguno.").wait_for()
    assert await d.get_by_role("button", name="Pasar", exact=False).count() == 0
    await foto("ninguno")
    await d.get_by_role("button", name="Cerrar").last.click()
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(sin_entrega) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones["docente"], ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Atrasados en el navegador: bien")

asyncio.run(main())
