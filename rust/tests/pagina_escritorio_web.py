"""La página de un escritorio y su enlace, en un navegador de verdad contra el portal en Rust con el motor simulado. No entra en «cargo test».

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/pagina_escritorio_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import re

from historia_solo import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright, expect
from vdi.almacen import cifrar

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-pagina")
CLAVE = "Clave de prueba 12"
ERRORES = []
expect.set_options(timeout=15000)


def con_clave(a):
    preparar(a)
    a.hacer("UPDATE personas SET clave=? WHERE usuario='alumno'", cifrar(CLAVE))


async def vuelta(navegador, url, sesiones, ancho):
    async def abre(rol=None):
        c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
        await c.grant_permissions(["clipboard-read", "clipboard-write"], origin=url)
        if rol:
            await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        return c, p

    async def sin_desbordar(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)

    titulo = lambda p, t: p.get_by_role("heading", name=t, exact=True)

    # Permitido: se llega desde la tarjeta, con el teclado, y se ve lo suyo.
    c, p = await abre("alumno")
    await p.goto(url + "/")
    await p.locator("article details.menu:not(.otras) summary").first.press("Enter")
    await p.get_by_role("button", name="Ver su página", exact=True).press("Enter")
    await expect(p).to_have_url(url + "/#escritorio/e")
    for t in ("Puesto", "Datos", "Puntos de recuperación", "Historia"):
        await expect(titulo(p, t)).to_be_visible()
    await expect(p.locator("#contenido")).to_be_focused()
    await expect(p.locator("ul.puntos")).to_contain_text("Antiguo")
    await expect(p.locator("ol.historia li").first).to_be_visible()
    await expect(p.locator(".lado nav a", has_text=re.compile("^Escritorio$"))).to_have_count(0)
    await p.locator("article details.menu:not(.otras) summary").first.press("Enter")
    await expect(p.get_by_role("button", name="Ver su página", exact=True)).to_have_count(0)
    await p.keyboard.press("Escape")
    await sin_desbordar(p, "pagina")
    # El refresco no rehace los paneles ni se lleva el foco o lo escrito.
    punto = p.get_by_label("Nombre del punto")
    await punto.fill("A medias")
    await punto.focus()
    async with p.expect_response("**/api/estado"):
        await p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await p.wait_for_timeout(300)
    await expect(punto).to_have_value("A medias")
    await expect(punto).to_be_focused()
    copiar = p.locator("main [data-k=enlace]")
    await p.locator("#contenido").focus()
    for _ in range(12):
        await p.keyboard.press("Tab")
        if await copiar.evaluate("(e) => e === document.activeElement"):
            break
    await expect(copiar).to_be_focused()
    await p.keyboard.press("Enter")
    await expect(p.locator("#avisos")).to_contain_text("Enlace copiado")
    assert await p.evaluate("navigator.clipboard.readText()") == url + "/#escritorio/e"
    # Salir y volver: los paneles se montan otra vez.
    await p.get_by_role("link", name="Todos los escritorios").press("Enter")
    await expect(titulo(p, "Escritorios")).to_be_visible()
    await p.go_back()
    await expect(p.locator("ul.puntos")).to_contain_text("Antiguo")

    # Denegado: uno ajeno y uno que no existe dicen lo mismo, sin nombre ni pista.
    dicho = []
    for i in ("x", "nada"):
        await p.goto(url + "/#escritorio/" + i)
        await expect(titulo(p, "Este escritorio no está disponible")).to_be_visible()
        dicho.append(await p.locator("#contenido").inner_text())
        entera = await p.content()
        assert "De otra" not in entera and "Ajena" not in entera
    assert dicho[0] == dicho[1], dicho
    await sin_desbordar(p, "denegado")

    # Se elimina con la página abierta.
    await p.goto(url + "/#escritorio/e")
    await expect(titulo(p, "Puesto")).to_be_visible()
    await copiar.focus()
    d, _ = await abre("docente")
    r = await d.request.delete(url + "/api/escritorios/e", headers={"Origin": url})
    assert r.ok, (r.status, await r.text())
    aviso = titulo(p, "Este escritorio no está disponible")
    await expect(aviso).to_be_visible()
    await expect(aviso).to_be_focused()
    await expect(titulo(p, "Puesto")).to_have_count(0)
    await expect(p.locator("ul.puntos")).to_have_count(0)
    await expect(p.get_by_role("link", name="Mirar en la papelera")).to_be_visible()
    await sin_desbordar(p, "eliminado")
    await d.close()
    await c.close()


async def al_entrar(navegador, url, ancho):
    """Con el enlace y sin sesión: después de identificarse se vuelve a la página."""
    for i, t in (("e", "Puesto"), ("x", "Este escritorio no está disponible")):
        c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        await p.goto(url + "/#escritorio/" + i)
        await p.get_by_label("Usuario").fill("alumno")
        await p.get_by_label("Contraseña").first.fill(CLAVE)
        await p.get_by_label("Contraseña").first.press("Enter")
        await expect(p.get_by_role("heading", name=t, exact=True)).to_be_visible()
        await expect(p).to_have_url(url + "/#escritorio/" + i)
        await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(con_clave) as (_, _, datos, sesiones):
                (datos / "discos-de-prueba").mkdir()
                for v in ("vdi-e", "vdi-x", "vdi-viejo"):
                    (datos / "discos-de-prueba" / v).write_text("A")
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await al_entrar(navegador, url, ancho)
                    await vuelta(navegador, url, sesiones, ancho)
                    await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Página del escritorio en el navegador: bien")

asyncio.run(main())
