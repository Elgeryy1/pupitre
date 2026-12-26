"""El laboratorio de timos en el navegador: crear la sesión, responder, ver la solución y borrarla. Contra el portal de Rust.
Necesita Playwright y Chromium:  NAV=…/chrome python rust/tests/timos_web.py rust/target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playwright.async_api import async_playwright, expect
from solo_base import portales, rust


async def main():
    async with portales() as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            errores = []

            async def entrar(rol, ancho):
                c = await nav.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
                await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
                p = await c.new_page()
                p.on("pageerror", lambda x: errores.append(str(x)))
                await p.goto(url + "/#timos")
                await expect(p.get_by_role("heading", name="Laboratorio de timos")).to_be_visible()
                return p

            async def cabe(p):
                anchos = await p.evaluate("[...document.querySelectorAll('main *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 6).map((e) => e.tagName + '.' + e.className)")
                assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale a lo ancho", anchos)
                assert "=>" not in await p.inner_text("main") and "function" not in await p.inner_text("main")

            d = await entrar("admin", 1280)
            await cabe(d)
            await d.get_by_role("button", name="Nueva sesión").click()
            await d.get_by_label("Título").fill("Práctica de timos")
            await d.get_by_role("button", name="Crear sesión").click()           # grupo e indicaciones son opcionales
            await expect(d.get_by_role("heading", name="Práctica de timos")).to_be_visible()
            await cabe(d)

            a = await entrar("alumno", 390)
            await a.get_by_role("button", name="Abrir").click()
            await cabe(a)
            await a.get_by_role("button", name="Es un timo").click()
            await a.get_by_label("Justificación (opcional)").fill("El remitente no cuadra")
            await a.get_by_role("button", name="Guardar respuesta").click()
            await expect(a.get_by_role("button", name="Timo ·").first.or_(a.locator(".tm-item", has_text="· Timo").first)).to_be_visible()

            await d.get_by_role("button", name="Mostrar solución").click()
            await expect(d.get_by_role("heading", name="Solución: ES", exact=False)).to_be_visible()
            await cabe(d)
            await d.get_by_role("button", name="Borrar sesión").click()
            await d.get_by_role("dialog").get_by_role("button", name="Borrar sesión").click()
            await expect(d.get_by_text("Todavía no hay sesiones")).to_be_visible()
            assert not errores, errores
            await nav.close()
    print("timos_web: OK")


if __name__ == "__main__":
    asyncio.run(main())
