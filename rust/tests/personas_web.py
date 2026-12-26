"""Una cuenta recién creada ya se puede elegir, sin esperar al siguiente repaso de la página. Contra el portal de Rust.
Necesita Playwright y Chromium:  NAV=…/chrome python rust/tests/personas_web.py rust/target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playwright.async_api import async_playwright, expect
from solo_base import portales, rust

os.environ["VDI_PRUEBA_SIN_REPASOS"] = "1"


async def main():
    async with portales() as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            c = await nav.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
            await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["admin"], "url": url}])
            p = await c.new_page()
            errores = []
            p.on("pageerror", lambda x: errores.append(str(x)))
            await p.clock.install()          # el reloj de la página no avanza solo: no hay repasos periódicos que lo arreglen
            await p.goto(url + "/#personas/grupos")
            await p.get_by_role("button", name="Nuevo grupo").first.click()
            await p.get_by_label("Nombre").fill("Redes")
            await p.get_by_role("button", name="Crear grupo").click()
            await expect(p.locator("tr", has_text="Redes")).to_be_visible()
            await p.goto(url + "/#personas")
            await p.get_by_role("button", name="Nueva cuenta").first.click()
            await p.locator("dialog [name=nombre]").fill("Pep Mas")
            await p.locator("dialog [name=usuario]").fill("pep.mas")
            await p.locator("dialog [name=rol]").select_option("docente")
            await p.locator("dialog button[type=submit]").click()
            await p.get_by_role("button", name="Ya las he guardado").click()
            await expect(p.locator("main tbody tr", has_text="Pep Mas")).to_be_visible()
            await p.goto(url + "/#personas/grupos")
            await p.locator("tr", has_text="Redes").get_by_role("button", name="Asignar").click()
            await expect(p.locator("dialog[open]")).to_contain_text("Pep Mas (pep.mas)", timeout=3000)
            assert not errores, errores
            await nav.close()
    print("Cuenta recién creada: bien")


asyncio.run(main())
