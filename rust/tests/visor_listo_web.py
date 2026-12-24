"""«Preparando…» en un navegador de verdad, contra el portal en Rust con máquinas de mentira. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/visor_listo_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from visor_listo_solo import montaje
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-visor-listo")
ERRORES = []


async def vuelta(navegador, casa, pide, ancho):
    m = casa.maquinas["a"]
    m.pantalla, m.rdp, m.puertos = False, False, []
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": pide.sesiones["alumno"], "url": pide.url}])
    # La última vez lo abrió con el escritorio remoto.
    await c.add_init_script("localStorage.setItem('visor-4-a', 'rdp')")
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda x: x.type == "error" and ERRORES.append(x.text))

    async def foto(nombre, cabe=True):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert not cabe or await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("""[...document.querySelectorAll('details[open]>div')].every((d) => {
            const c = d.getBoundingClientRect(); return c.left >= 0 && c.right <= innerWidth + 1; })"""), ("se sale el menú", nombre, ancho)

    await p.goto(pide.url + "/")
    tarjeta = p.locator("article.tarjeta")
    # Aún no responde nada: «Preparando…», alcanzable con el teclado, y sin pedir que se recargue.
    preparando = tarjeta.get_by_role("button", name="Preparando…")
    await preparando.wait_for()
    assert await preparando.get_attribute("aria-disabled") == "true"
    await preparando.focus()
    await foto("preparando")

    # La pantalla responde: se ofrece primero lo que ya funciona y se dice qué falta.
    m.pantalla = True
    principal = tarjeta.get_by_role("button", name="Abrir en el navegador", exact=True)
    await principal.wait_for(timeout=15000)
    await expect(tarjeta.get_by_text("Escritorio remoto: preparando…")).to_be_visible()
    # El foco sigue en el botón aunque se repinte.
    assert await p.evaluate("document.activeElement.dataset.k") == "aa"

    mas = tarjeta.locator("summary[aria-label='Más formas de abrir']")
    await mas.focus()
    await p.keyboard.press("Enter")
    menu = tarjeta.get_by_role("group", name="Más formas de abrir")
    await menu.wait_for()
    remoto = menu.get_by_role("button", name="Escritorio remoto, aquí en el navegador")
    await expect(remoto).to_have_attribute("aria-disabled", "true")
    await remoto.press("Enter")
    await p.get_by_text("Aún se está preparando.").wait_for()
    assert p.url == pide.url + "/", p.url
    await foto("menu")

    # Pasado el plazo, una frase: qué falla y qué hacer. Y se anuncia a quien usa un lector de pantalla.
    await p.keyboard.press("Escape")
    await expect(tarjeta.locator("p.nota")).to_contain_text("Reinicia el escritorio", timeout=40000)
    await expect(p.locator("p[role=status].fuera-de-vista")).to_contain_text("«a»: El escritorio remoto no responde.")
    await mas.press("Enter")
    await expect(menu.get_by_role("button", name="Ver mi web")).to_contain_text("Nada responde en el puerto 8000", timeout=40000)
    await foto("falla")
    await p.keyboard.press("Escape")

    # Se arregla dentro: pasa a disponible sola.
    m.rdp, m.puertos = True, [8000]
    await tarjeta.get_by_role("button", name="Abrir", exact=True).wait_for(timeout=40000)
    await expect(tarjeta.locator("p.nota")).to_have_count(0)
    await expect(p.locator("p[role=status].fuera-de-vista")).to_contain_text("«a» ya se puede abrir.")
    await mas.press("Enter")
    await expect(menu.get_by_role("button", name="Ver mi web")).to_have_text("Ver mi web", timeout=40000)
    await foto("lista")
    await p.keyboard.press("Escape")

    # La vista de tabla lo dice igual.
    m.rdp = False
    await p.get_by_role("button", name="Ver como tabla").click()
    await expect(p.locator("td p.explica")).to_contain_text("Escritorio remoto", timeout=60000)
    # A 1280 px la tabla ya sobresalía un poco antes de esto (igual sin «abre»): ahí no se exige que quepa.
    await foto("tabla", cabe=ancho < 1000)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
        for ancho in (1280, 390):
            async with montaje(plazo=18) as (casa, pide):
                await vuelta(navegador, casa, pide, ancho)
            print("bien a", ancho, flush=True)
        await navegador.close()
    assert not ERRORES, ERRORES
    print("«Preparando…» en el navegador: bien")

asyncio.run(main())
