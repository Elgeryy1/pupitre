"""Una subida que se contesta con 507, en un navegador de verdad: se ve el texto y no se reintenta. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium python3 tests/subida_llena_web.py target/debug/pupitre"""
import asyncio
import json
import os

from solo_base import portales, rust
from playwright.async_api import async_playwright

TEXTO = "No queda sitio en el servidor, prueba de navegador."


async def una(navegador, url, sesion, vista, abre, envia, ruta, archivo):
    c = await navegador.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    errores, pedidos = [], []
    p.on("pageerror", lambda x: errores.append(str(x)))

    async def lleno(r):
        pedidos.append(r.request.url)
        await r.fulfill(status=507, content_type="application/json", body=json.dumps({"error": TEXTO}))

    await p.route(f"**/api/{ruta}/*/datos*", lleno)
    await p.goto(f"{url}/#{vista}")
    await p.get_by_role("button", name=abre).first.click()
    d = p.locator("dialog[open]")
    await d.locator("input[type=file]").set_input_files({"name": archivo, "mimeType": "application/octet-stream", "buffer": b"x" * (1 << 20)})
    await d.get_by_role("button", name=envia, exact=True).click()
    await p.get_by_text(TEXTO).first.wait_for()
    await asyncio.sleep(7)  # con reintentos, a los 2 y a los 4 s ya habría pedido más
    assert len(pedidos) == 1, (vista, pedidos)
    assert await p.get_by_text("falta de conexión").count() == 0 and not errores, (vista, errores)
    await c.close()


async def principal():
    async with portales() as (_, _, datos, sesiones), async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ["NAV"])
        async with rust(datos) as url:
            for caso in (("medios", "Añadir un medio", "Añadir", "medios", "a.iso"), ("traer", "Traer un disco", "Subir", "traidos", "a.qcow2"),
                         ("plantillas", "Traer una plantilla", "Subir", "viajeras", "a.pupitre-plantilla")):
                await una(navegador, url, sesiones["docente"], *caso)
                print(caso[0], "bien", flush=True)
        await navegador.close()


asyncio.run(principal())
