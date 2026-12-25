"""Buscar y mandar órdenes con el teclado, en un navegador de verdad y con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/ordenes_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-ordenes")
ERRORES = []


def inicio(a):
    preparar(a)  # «e» y «f» son del alumnado de general; «g», de la categoría «otra»
    a.hacer("UPDATE escritorios SET nombre='Práctica de Redes' WHERE id='e'")
    a.hacer("UPDATE escritorios SET nombre='Secreto' WHERE id='g'")
    a.hacer("UPDATE personas SET nombre='Óscar Núñez' WHERE id=6")


async def vuelta(navegador, url, sesiones, ancho):
    async def pagina(rol):
        c = await navegador.new_context(viewport={"width": ancho, "height": 844}, reduced_motion="reduce", has_touch=ancho < 500)
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
        await p.goto(url + "/")
        await p.get_by_role("heading", name="Escritorios").wait_for()
        return c, p

    async def foto(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    c, p = await pagina("alumno")
    d = p.get_by_role("dialog", name="Buscar y mandar órdenes")
    caja = d.get_by_role("combobox")
    boton = p.get_by_role("button", name="Buscar y mandar órdenes")
    await foto(p, "portada")
    # Con el botón: el foco entra en la caja y vuelve al botón al salir con Escape, sin preguntar nada.
    await boton.click()
    await expect(caja).to_be_focused()
    await caja.fill("x")
    await p.keyboard.press("Escape")
    await expect(d).to_have_count(0)
    await expect(boton).to_be_focused()
    # Con el teclado, sin tildes ni mayúsculas.
    await p.keyboard.press("Control+k")
    await caja.fill("PRACTICA redes")
    primera = d.get_by_role("option").first
    await expect(primera).to_have_attribute("aria-selected", "true")
    await expect(primera).to_contain_text("Iniciar Práctica de Redes")
    assert await caja.get_attribute("aria-activedescendant") == await primera.get_attribute("id")
    await foto(p, "buscando")
    # Lo que no es suyo no aparece: ni escritorios de otros, ni personas, ni secciones de docencia.
    for q in ("Secreto", "Óscar", "Apagado automático", "Personas"):
        await caja.fill(q)
        await expect(d.get_by_role("option").filter(has_text=q)).to_have_count(0)
    await caja.fill("zzzz")
    await expect(d.get_by_role("status")).to_have_text("Nada coincide.")
    # Las flechas recorren la lista y dan la vuelta.
    await caja.fill("")
    n = await d.get_by_role("option").count()
    await p.keyboard.press("ArrowUp")
    await expect(d.get_by_role("option").nth(n - 1)).to_have_attribute("aria-selected", "true")
    # Iniciar de verdad.
    await caja.fill("iniciar practica")
    await p.keyboard.press("Enter")
    await expect(d).to_have_count(0)
    await p.wait_for_function("fetch('/api/estado').then(r => r.json()).then(x => ['listo','arrancando'].includes(x.escritorios.find(e => e.id === 'e').estado))", polling=500)
    await p.locator("article", has_text="Práctica de Redes").get_by_role("button", name="Parar").wait_for()
    await p.keyboard.press("Control+k")
    await caja.fill("parar practica")
    await foto(p, "parar")
    await p.keyboard.press("Enter")
    await p.locator("article", has_text="Práctica de Redes").get_by_role("button", name="Iniciar", exact=True).wait_for(timeout=15000)
    # Ayuda.
    await p.keyboard.press("Control+k")
    await caja.fill("contraseña")
    await d.get_by_role("group", name="Ayuda").get_by_role("option").first.click()
    await p.wait_for_url("**/#ayuda/*")
    # Escribiendo en un formulario o con un diálogo abierto, Ctrl+K no hace nada.
    await p.goto(url + "/")
    await p.get_by_role("searchbox", name="Buscar escritorios").click()
    await p.keyboard.press("Control+k")
    await expect(d).to_have_count(0)
    await p.get_by_role("searchbox", name="Buscar escritorios").blur()
    await p.get_by_role("button", name="Información").first.click()
    await p.keyboard.press("Control+k")
    await expect(d).to_have_count(0)
    await c.close()

    c, p = await pagina("gestor")
    d = p.get_by_role("dialog", name="Buscar y mandar órdenes")
    caja = d.get_by_role("combobox")
    await p.get_by_role("button", name="Buscar y mandar órdenes").click()
    # La categoría ajena no se ve ni buscándola.
    await caja.fill("Secreto")
    await expect(d.get_by_role("status")).to_have_text("Nada coincide.")
    await caja.fill("oscar nunez")
    await foto(p, "personas")
    await d.get_by_role("group", name="Personas").get_by_role("option").click()
    await p.wait_for_url("**/#personas")
    await p.get_by_role("cell", name="Óscar Núñez").first.wait_for()
    await p.get_by_role("button", name="Buscar y mandar órdenes").click()
    await caja.fill("apagado")
    await d.get_by_role("option", name="Apagado automático").click()
    await p.get_by_role("heading", name="Apagado automático").wait_for()
    # Ver en la lista deja el buscador de escritorios puesto.
    await p.keyboard.press("Control+k")
    await caja.fill("ver practica")
    await p.keyboard.press("Enter")
    await expect(p.get_by_role("searchbox", name="Buscar escritorios")).to_have_value("Práctica de Redes")
    # Lo que borra no está en la lista.
    await p.keyboard.press("Escape")
    await p.get_by_role("searchbox", name="Buscar escritorios").blur()
    await p.keyboard.press("Control+k")
    for q in ("eliminar", "borrar", "restaurar"):
        await caja.fill(q)
        await expect(d.get_by_role("group", name="Escritorios")).to_have_count(0)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(inicio) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Órdenes con el teclado en el navegador: bien")

asyncio.run(main())
