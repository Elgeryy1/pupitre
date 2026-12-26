"""El enlace de un correo abre su pantalla aunque haya que entrar antes. No entra en «cargo test»: necesita Playwright.

    [NAV=/ruta/de/chromium] python3 tests/enlace_correo_web.py target/debug/pupitre"""
import asyncio
import os

from solo_base import portales, rust
from playwright.async_api import async_playwright
from vdi.almacen import cifrar

CLAVE = "Clave-de-prueba-1"


def preparar(a):
    a.hacer("UPDATE personas SET clave=?, cambiar=0 WHERE id=1", cifrar(CLAVE))


async def entrar(p):
    await p.fill("input[name=usuario]", "admin")
    await p.fill("input[name=clave]", CLAVE)
    await p.click(".puerta form button")


async def main():
    async with portales(preparar) as (_, _, datos, _), async_playwright() as pw:
        async with rust(datos) as url:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            # Los dos que van en los correos: el de los avisos del servidor y el de las reservas.
            for ruta, titulo in (("servidor", "Servidor"), ("reservas", "Reservas")):
                c = await navegador.new_context()
                p = await c.new_page()
                await p.goto(url + "/#" + ruta)
                await entrar(p)
                await p.wait_for_selector("main#contenido h1")
                assert p.url.endswith("#" + ruta) and await p.title() == titulo + " · Pupitre", (p.url, await p.title())
                # Al salir se olvida: quien entra después empieza por el principio.
                await p.get_by_role("button", name="Salir").first.click()
                await p.wait_for_selector("input[name=usuario]")
                await entrar(p)
                await p.wait_for_selector("main#contenido h1")
                assert "#" not in p.url, p.url
                await c.close()
            await navegador.close()
    print("bien")


asyncio.run(main())
