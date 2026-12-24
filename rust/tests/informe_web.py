"""El informe mensual en un navegador de verdad, y como saldría impreso. No entra en «cargo test»: necesita Playwright.

    [NAV=/ruta/de/chromium] [FOTOS=carpeta] python3 tests/informe_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from informe_solo import ANTERIOR, HOY, VIEJO, inicio, mes
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-informe")
ERRORES = []


async def vuelta(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)

    await p.goto(url + "/#informe")
    await p.get_by_role("heading", name="Qué conviene decidir").wait_for()
    assert "Zulema" not in await p.inner_text("article")
    elegir = p.get_by_label("Mes")
    assert await elegir.input_value() == mes(ANTERIOR)
    await foto("informe")
    await p.wait_for_timeout(3500)          # el refresco no mueve el mes
    await elegir.select_option(mes(HOY))
    await p.get_by_text("El mes no ha terminado").wait_for()
    assert await elegir.input_value() == mes(HOY)
    await foto("sin-terminar")
    await elegir.select_option(mes(ANTERIOR))
    await p.get_by_role("heading", name="Por grupos").wait_for()
    await p.emulate_media(media="print")
    for fuera in ("nav", "header.cinta", "select"):
        assert not await p.locator(fuera).first.is_visible(), ("se imprime", fuera)
    assert await p.locator("article").inner_text()
    if ancho == 1280:
        await p.set_viewport_size({"width": 794, "height": 1100})
        await foto("impreso")
        await p.pdf(path=str(FOTOS / "informe.pdf"), format="A4", margin=dict.fromkeys(("top", "bottom", "left", "right"), "15mm"))
    await p.emulate_media(media="screen")
    await p.set_viewport_size({"width": ancho, "height": 800})
    await p.goto(url + "/#ayuda/de/informe")
    await p.get_by_role("heading", name="Preparar el informe mensual").first.wait_for()
    await foto("ayuda")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho, rol in ((1280, "admin"), (390, "gestor")):
            async with portales(inicio) as (_, _, datos, sesiones):
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones[rol], ancho)
                    await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Informe mensual en el navegador: bien")

asyncio.run(main())
