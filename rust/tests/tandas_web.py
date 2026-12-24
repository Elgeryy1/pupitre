"""Arranque por tandas en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/tandas_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from tandas_solo import SESIONES, dentro_de, preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-tandas")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho):
    async def pagina(donde):
        c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
        await p.goto(url + "/" + donde)
        return p

    async def foto(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    p = await pagina("#horarios")
    await p.get_by_role("button", name="Nuevo horario").first.click()
    d = p.get_by_role("dialog", name="Nuevo horario")
    await d.get_by_label("Nombre").fill("Primera hora")
    await d.get_by_label("Para", exact=True).select_option(label="Grupo A")
    await d.get_by_label("Iniciar a las").fill(dentro_de(4).strftime("%H:%M"))
    await d.get_by_label("Cómo se inician").select_option(label="Por tandas, 10 minutos antes")
    # Todos los días, para que hoy cuente sea cual sea.
    for caja in await d.locator(".semana input").all():
        await caja.check(force=True)
    await foto(p, "horario")
    await d.get_by_role("button", name="Guardar").click()
    await p.get_by_text("por tandas, 10 min antes").wait_for()

    aviso = p.locator(".nota.tanda")
    await aviso.get_by_text("de 9").wait_for(timeout=15000)
    await foto(p, "en-marcha")
    await aviso.get_by_role("button", name="Parar lo que queda").click()
    seguro = p.get_by_role("dialog", name="Parar lo que queda de «Primera hora»")
    await seguro.get_by_text("no se iniciarán").wait_for()
    await foto(p, "antes-de-parar")
    await seguro.get_by_role("button", name="Parar", exact=True).click()
    await aviso.get_by_text("Se ha parado el resto.").wait_for()
    assert await aviso.get_by_role("button").count() == 0
    await foto(p, "parado")

    # La reserva de una clase también lo ofrece; la de un escritorio suelto, no.
    await p.goto(url + "/#reservas")
    await p.get_by_role("button", name="Reservar").first.click()
    d = p.get_by_role("dialog", name="Reservar")
    await d.get_by_label("Para", exact=True).select_option(label="Grupo B")
    await d.get_by_label("Iniciar los escritorios").select_option(label="Por tandas, 5 minutos antes")
    await foto(p, "reserva")
    await d.get_by_label("Para", exact=True).select_option(value="e:a1")
    assert not await d.get_by_label("Iniciar los escritorios").is_visible()
    await p.context.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                sesiones.update(SESIONES)
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Arranque por tandas en el navegador: bien")

asyncio.run(main())
