"""Redes del centro en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/redes_centro_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from redes_centro_solo import inicio
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-redes-centro")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho):
    async def persona(rol):
        c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        # Los rechazos que se esperan llegan a la consola como recurso fallido.
        p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
        return c, p

    def con(p):
        async def foto(nombre):
            await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
            assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
            assert await p.evaluate("(() => { const d = [...document.querySelectorAll('dialog[open]')].at(-1); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)
        return foto

    c, p = await persona("admin")
    foto = con(p)
    dialogo = lambda n: p.get_by_role("dialog", name=n)
    await p.goto(url + "/#redes")
    await p.get_by_role("heading", name="Redes del centro").wait_for()
    await foto("vacio")

    await p.get_by_role("button", name="Puentes").click()
    await dialogo("Puentes permitidos").get_by_role("button", name="Permitir un puente").click()
    d = dialogo("Permitir un puente")
    assert "llegará también al servidor" in await d.inner_text()
    await d.get_by_label("Puente").select_option("brv")
    await d.get_by_label("VLAN").fill("20")
    await foto("permitir")
    await d.get_by_role("button", name="Permitir").click()
    d = dialogo("Puentes permitidos")
    await d.get_by_text("Puente brv, VLAN 20").wait_for()
    await foto("puentes")
    await d.get_by_role("button", name="Cerrar").click()

    await p.get_by_role("button", name="Nueva red del centro").click()
    d = dialogo("Nueva red del centro")
    await d.get_by_label("Clase de red").select_option("20/brv")
    assert not await d.get_by_label("Rango de direcciones").is_visible()
    await foto("nueva-puente")
    await d.get_by_label("Clase de red").select_option("aislada")
    await d.get_by_label("Nombre").fill("Servidores de DAW")
    await d.get_by_label("Descripción").fill("Para las prácticas de cliente y servidor")
    await foto("nueva")
    await d.get_by_role("button", name="Crear red").click()
    d = dialogo("Quién puede usar «Servidores de DAW»")
    await d.get_by_label("Alumno (alumno)").check()
    await foto("compartir")
    await d.get_by_role("button", name="Guardar").click()
    await p.get_by_text("Compartida", exact=True).wait_for()
    await foto("lista")

    # La plantilla la lleva a sus escritorios.
    await p.goto(url + "/#plantillas")
    menu = p.locator("[data-k='mtbase']")
    await menu.locator("summary").click()
    await menu.get_by_role("button", name="Nombre y descripción").click()
    d = dialogo("Nombre y descripción")
    await d.get_by_label("Red del centro de sus escritorios").select_option(label="Servidores de DAW")
    await foto("plantilla")
    await d.get_by_role("button", name="Guardar").click()
    await d.wait_for(state="hidden")
    await p.goto(url + "/#redes")
    tarjeta = p.locator(".red-p").filter(has_text="Servidores de DAW")

    async def del_menu(que):
        await tarjeta.get_by_label("Más opciones").click()
        await tarjeta.get_by_role("button", name=que, exact=True).click()

    # Al crear un escritorio se elige junto a las opciones de siempre.
    await p.goto(url + "/#escritorios")
    await p.get_by_role("button", name="Nuevo escritorio").first.click()
    await p.get_by_text("Opciones avanzadas").click()
    otra = p.get_by_label("Otra red")
    await otra.wait_for()
    assert await otra.locator("option").all_inner_texts() == ["La de la plantilla, si tiene", "Ninguna", "La personal de cada persona", "Servidores de DAW"]
    await otra.scroll_into_view_if_needed()
    await foto("crear")
    await p.goto(url + "/#redes")
    await p.reload()
    # En uso no se elimina, y dice quién la usa.
    await del_menu("Eliminar")
    await dialogo("Eliminar «Servidores de DAW»").get_by_role("button", name="Eliminar").click()
    await p.get_by_text("la plantilla «Base»", exact=False).wait_for()
    await foto("en-uso")
    await p.reload()  # el aviso tapa el menú en el móvil

    # El alumno la elige en su escritorio.
    ca, a = await persona("alumno")
    fa = con(a)
    await a.goto(url + "/#escritorios")
    menu = a.locator("details.menu[data-k='me']")
    await menu.locator("summary").click()
    await menu.get_by_role("button", name="Redes", exact=True).click()
    d = a.get_by_role("dialog", name="Redes de «e»")
    await d.get_by_role("checkbox", name="Servidores de DAW", exact=False).check()
    await fa("escritorio")
    await d.get_by_role("button", name="Guardar").click()
    await a.get_by_text("Redes guardadas.").wait_for()

    # Quitar el permiso: se avisa a quien lo da y a quien lo pierde.
    await del_menu("Compartir")
    d = dialogo("Quién puede usar «Servidores de DAW»")
    await d.get_by_label("Alumno (alumno)").uncheck()
    await d.get_by_role("button", name="Guardar").click()
    await p.get_by_text("dejará de tenerla al volver a iniciarse", exact=False).wait_for()
    await p.get_by_text("Sin compartir").wait_for()
    await foto("quitado")
    await a.get_by_text("no se conectará a la red «Servidores de DAW»", exact=False).wait_for()
    await fa("aviso")
    await menu.locator("summary").click()
    await menu.get_by_role("button", name="Redes", exact=True).click()
    d = a.get_by_role("dialog", name="Redes de «e»")
    await d.get_by_text("Ya no se comparte con su dueño", exact=False).wait_for()
    await fa("sin-permiso")
    await ca.close()
    await c.close()

    # Quien da clase la ve cuando se comparte con ella, sin poder cambiarla.
    c, p = await persona("docente")
    await p.goto(url + "/#redes")
    await p.get_by_role("heading", name="Redes de prácticas").wait_for()
    await p.wait_for_load_state("networkidle")
    assert await p.get_by_text("Redes del centro").count() == 0
    await con(p)("docente-sin")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(inicio) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
    assert not ERRORES, ERRORES
    print("Redes del centro en el navegador: bien.")

if __name__ == "__main__":
    asyncio.run(main())
