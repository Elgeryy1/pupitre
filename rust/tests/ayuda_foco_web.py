"""Dónde empieza quien abre la ayuda. No entra en «cargo test»: necesita Playwright.

    [NAV=/ruta/de/chromium] python3 tests/ayuda_foco_web.py target/debug/pupitre"""
import asyncio
import os

from accesibilidad_web import nueva, preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            # En la consola, con poco sitio: el diálogo empieza por su título y se puede cerrar sin bajar.
            c, p = await nueva(navegador, url, sesiones["docente"], 390, 500)
            await p.goto(url + "/consola?id=m")
            await p.click("#manual")
            await p.wait_for_selector("dialog.ayuda-consola")
            await p.wait_for_timeout(300)
            x = await p.evaluate("() => [document.activeElement.tagName, document.querySelector('dialog.ayuda-consola').scrollTop]")
            assert x == ["H2", 0], x
            await p.click("button[aria-label='Cerrar la ayuda']", timeout=2000)
            assert not await p.locator("dialog[open]").count()
            await c.close()
            # Una página de la ayuda con mucho zoom: el título tiene el foco y queda a la vista.
            c, p = await nueva(navegador, url, sesiones["docente"], 320, 256)
            await p.goto(url + "/#inicio")
            await p.wait_for_timeout(800)
            await p.evaluate("location.hash = '#ayuda/primera-clase'")
            await p.wait_for_selector("#ayuda-titulo")
            await p.wait_for_timeout(500)
            x = await p.evaluate("() => { const t = document.getElementById('ayuda-titulo'), r = t.getBoundingClientRect(); return [document.activeElement === t, r.top > -1 && r.bottom <= innerHeight + 1, r.top, r.bottom] }")
            assert x[:2] == [True, True], x
            await navegador.close()
    print("bien")


asyncio.run(main())
