"""El asistente de cierre de curso en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    [NAV=/ruta/de/chromium] [FOTOS=carpeta] python3 tests/cierre_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from cierre_solo import discos, inicio
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-cierre")
ERRORES = []


async def vuelta(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and "409" not in m.text and ERRORES.append(m.text))

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)

    await p.goto(url + "/#cierre")
    await p.get_by_role("button", name="Ver qué va a pasar").wait_for()
    for grupo, que in (("A", "baja"), ("B", "pasa"), ("M", "baja")):
        await p.get_by_label(f"Qué pasa con las cuentas de {grupo}").select_option(que)
    nuevo = p.get_by_label("Nuevo grupo de B")
    await nuevo.press_sequentially("B2", delay=20)
    await p.wait_for_timeout(3500)          # el refresco no se lleva lo escrito
    assert await nuevo.input_value() == "B2"
    await foto("elegir")
    await p.get_by_role("button", name="Ver qué va a pasar").click()
    await p.get_by_role("heading", name="Qué va a pasar").wait_for()
    await p.get_by_text("No hay ninguna copia de seguridad.").wait_for()
    empezar = p.get_by_role("button", name="Empezar el cierre")
    assert await empezar.is_disabled()
    await foto("previa")
    await p.get_by_role("button", name="Cambiar lo elegido").click()
    assert await p.get_by_label("Nuevo grupo de B").input_value() == "B2"
    await p.get_by_role("button", name="Ver qué va a pasar").click()
    # Un escritorio en marcha no lo copia el motor de mentira: se para y se hace la copia desde aquí.
    await p.evaluate("fetch('/api/escritorios/encendido/forzar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'})")
    await p.wait_for_timeout(500)
    await p.get_by_role("button", name="Hacer una copia y comprobarla").click()
    await p.get_by_text("Hay una copia comprobada del").wait_for(timeout=30000)
    await empezar.click()
    d = p.get_by_role("dialog", name="Empezar el cierre de curso")
    await d.wait_for()
    await foto("confirmar")
    await d.get_by_role("button", name="Empezar").click()
    await p.get_by_role("heading", name="Cierre terminado").wait_for(timeout=30000)
    await foto("resumen")
    await p.goto(url + "/#ayuda/de/cierre")
    await p.get_by_role("heading", name="Cerrar el curso").first.wait_for()
    await foto("ayuda")
    await c.close()


async def a_medias(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    h = "{method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(%s)}"
    await p.goto(url + "/#cierre")
    await p.get_by_role("button", name="Ver qué va a pasar").wait_for()
    for ruta, d in (("cierre", "{grupos: [{clave: 'general/M', que: 'baja', escritorios: true}]}"), ("cierre/empezar", "{sin_copia: true}"), ("cierre/seguir", "{sin_copia: true}")):
        assert await p.evaluate(f"fetch('/api/{ruta}', {h % d}).then(r => r.status)") == 200
    await p.reload()
    await p.get_by_role("heading", name="Cierre a medias").wait_for()
    await p.screenshot(path=str(FOTOS / f"a-medias-{ancho}.png"), full_page=True)
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale a medias", ancho)
    await p.get_by_role("button", name="Seguir").click()
    await p.get_by_role("heading", name="Cierre terminado").wait_for(timeout=30000)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            for parte in (vuelta, a_medias):
                async with portales(inicio) as (_, _, datos, sesiones):
                    discos(datos)
                    async with rust(datos) as url:
                        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                        await parte(navegador, url, sesiones["admin"], ancho)
                        await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Cierre de curso en el navegador: bien")

asyncio.run(main())
