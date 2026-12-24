"""La historia de un escritorio, en un navegador de verdad contra el portal en Rust con el motor simulado. No entra en «cargo test».

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/historia_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import time

from historia_solo import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-historia")
ERRORES = []


def con_muchos(a):
    preparar(a)
    # Para que haya más de una página.
    ahora = time.time()
    for n in range(20):
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto)"
                " VALUES('e','Puesto',4,'alumno','Alumno','alumno','A','general',1024,1,?,?,0)", ahora - 6000 + n * 60, ahora - 5990 + n * 60)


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

    await p.goto(url + "/")
    await p.locator("article").first.wait_for()
    await p.locator("article .menu:not(.otras) summary").first.click()
    await foto("menu")
    await p.get_by_role("button", name="Historia", exact=True).click()
    d = p.get_by_role("dialog", name="Historia de «Puesto»")
    await d.locator("li").first.wait_for()
    assert await d.locator("li").count() == 30
    assert "De antes solo se ve" in await d.inner_text()
    await foto("historia")
    await d.get_by_role("button", name="Ver anteriores").click()
    await d.get_by_text("Se creó.").wait_for()
    assert await d.locator("li").count() == 44, await d.locator("li").count()
    assert not await d.get_by_role("button", name="Ver anteriores").is_visible()
    await d.get_by_text("Se creó.").scroll_into_view_if_needed()
    await foto("final")
    await d.get_by_role("combobox", name="Mostrar").select_option("discos")
    await d.get_by_text("Punto de recuperación «Antiguo».").wait_for()
    assert await d.locator("li").count() == 1
    await foto("filtro")
    await d.get_by_role("combobox", name="Mostrar").select_option("errores")
    await d.get_by_text("No hay nada apuntado.").wait_for()
    await foto("vacio")
    await d.get_by_role("button", name="Cerrar").click()
    await d.wait_for(state="detached")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(con_muchos) as (_, _, datos, sesiones):
                (datos / "discos-de-prueba").mkdir()
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones["alumno"], ancho)
                    await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Historia en el navegador: bien")

asyncio.run(main())
