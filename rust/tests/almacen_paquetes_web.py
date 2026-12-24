"""La ficha del almacén de paquetes en «Servidor», en Chromium. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/almacen_paquetes_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from almacen_paquetes_solo import preparar
from playwright.async_api import async_playwright
from solo_base import portales, rust

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-paquetes")


async def vuelta(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p, errores = await c.new_page(), []
    p.on("pageerror", lambda x: errores.append(str(x)))

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)

    await p.goto(url + "/#servidor")
    ficha = p.locator("section", has=p.get_by_role("heading", name="Almacén de paquetes"))
    await ficha.get_by_role("button", name="Cambiar").click()
    d = p.get_by_role("dialog", name="Almacén de paquetes")
    await foto("1-cambiar")
    await d.get_by_label("Usar el almacén").set_checked(True)
    await d.get_by_label("Repositorios, uno por línea").fill("deb.debian.org\n10.0.0.1")
    await d.get_by_role("button", name="Guardar").click()
    await d.get_by_text("sin direcciones ni rutas").wait_for()
    await foto("2-mal")
    await d.get_by_label("Repositorios, uno por línea").fill("deb.debian.org\nsecurity.debian.org")
    await d.get_by_role("button", name="Guardar").click()
    await ficha.get_by_text("Lo ya bajado no se vuelve a bajar").wait_for()
    await p.wait_for_timeout(1500)   # la página se repinta con lo que llega
    await p.evaluate("[...document.querySelectorAll('h2')].find((x) => x.textContent === 'Almacén de paquetes').closest('section').scrollIntoView()")
    await foto("3-activo")
    assert not errores, errores
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV") or None)
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                await vuelta(navegador, url, sesiones["admin"], ancho)
            print("bien a", ancho)
        await navegador.close()
    print("Almacén de paquetes en el navegador: bien")


asyncio.run(main())
