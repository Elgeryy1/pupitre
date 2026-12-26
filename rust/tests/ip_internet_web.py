"""La dirección en el cuadro de redes, en un navegador: llega después sin mover nada. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium python3 tests/ip_internet_web.py target/debug/pupitre"""
import asyncio
import os

from ip_internet_solo import Agente, preparar, red
from solo_base import portales, rust
from playwright.async_api import async_playwright


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        agente = Agente()
        agente.dice = red("10.77.0.23")
        (datos / "agentes").mkdir()
        servidor = await asyncio.start_unix_server(agente.atender, datos / "agentes" / "vdi-con")
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV") or None)
        try:
            async with rust(datos) as url:
                c = await navegador.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
                await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["alumno"], "url": url}])
                p = await c.new_page()
                errores = []
                p.on("pageerror", lambda x: errores.append(str(x)))
                llega = asyncio.Event()

                async def tarde(ruta):
                    await llega.wait()
                    await ruta.continue_()

                await p.route("**/api/recursos/escritorio/*/ip", tarde)
                await p.goto(url + "/#escritorios")

                async def abrir():
                    llega.clear()
                    menu = p.locator("details.menu[data-k='mcon']")
                    await menu.locator("summary").click()
                    await menu.get_by_role("button", name="Redes", exact=True).click()
                    d = p.get_by_role("dialog", name="Redes de «con»")
                    await d.get_by_role("checkbox", name="Internet").wait_for()
                    assert await d.get_by_text("10.77.0.23").count() == 0      # el cuadro no espera
                    return d

                async def cerrar(d):
                    await d.get_by_role("button", name="Cancelar").click()
                    await d.wait_for(state="hidden")

                async def llegada(d, texto, foco):
                    await foco.focus()
                    llega.set()
                    await d.get_by_text(texto).wait_for()
                    assert await foco.evaluate("x => x === document.activeElement"), ("se pierde el foco", texto)

                # Con el foco en «Red personal».
                d = await abrir()
                await llegada(d, "10.77.0.23", d.get_by_role("checkbox", name="Red personal"))
                await cerrar(d)
                # Con el foco en «Bajar Internet»; y al reordenar, la dirección sigue con Internet.
                d = await abrir()
                await d.get_by_role("checkbox", name="Red personal").check()
                await llegada(d, "desde fuera no se llega", d.get_by_role("button", name="Bajar Internet"))
                await d.get_by_role("button", name="Bajar Internet").click()
                assert await d.locator(".una-red").nth(1).get_by_text("10.77.0.23").count() == 1
                await cerrar(d)
                # Agente mudo.
                agente.dice = None
                d = await abrir()
                llega.set()
                await d.get_by_text("Ahora no se puede saber su dirección").wait_for(timeout=15000)
                assert not errores, errores
        finally:
            await navegador.close()
            servidor.close()
    print("La dirección en el cuadro de redes: bien.")


if __name__ == "__main__":
    asyncio.run(main())
