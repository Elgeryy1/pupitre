"""La prórroga del apagado en un navegador de verdad, con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/prorroga_web.py target/debug/pupitre"""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-prorroga")
ERRORES = []
# La consola no carga sin el visor, que no está en el repositorio: mejor decirlo que agotar plazos.
assert (Path(__file__).resolve().parents[2] / "web/novnc/core/rfb.js").is_file(), "falta web/novnc: ./instalar.sh --solo-novnc"


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET estado='listo',encendido=?,apagar_tras=60 WHERE id='e'", time.time() - 7200)


def cambiar(datos, sql, *x):
    """Con el portal parado."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        db.execute(sql, x)


async def vuelta(pw, ancho):
    async with portales(inicio) as (_, _, datos, sesiones):
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))

        async def pagina(rol, url):
            c = await navegador.new_context(viewport={"width": ancho, "height": 844}, reduced_motion="reduce")
            await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
            p = await c.new_page()
            p.on("pageerror", lambda x: ERRORES.append(str(x)))
            return c, p

        async def foto(p, nombre):
            await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
            assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
            assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

        async with rust(datos) as url:
            c, p = await pagina("admin", url)
            await p.goto(url + "/#apagado")
            await p.get_by_role("button", name="Nueva regla").click()
            d = p.get_by_role("dialog", name="Nueva regla de apagado")
            await d.get_by_label("Para").select_option("general|rol|alumno")
            await d.get_by_label("Quien lo usa puede prorrogar").select_option("30")
            await d.get_by_label("Cuántas veces cada vez que se enciende").select_option("1")
            await foto(p, "regla")
            await d.get_by_role("button", name="Guardar").click()
            await p.get_by_role("cell", name="30 minutos, 1 vez").wait_for()
            await foto(p, "reglas")
            await c.close()
        cambiar(datos, "UPDATE apagado_cambio SET cuando=0")

        async with rust(datos) as url:
            c, p = await pagina("alumno", url)
            await p.goto(url + "/")
            boton = p.get_by_role("button", name="Seguir 30 minutos más")
            await boton.wait_for(timeout=20000)
            await foto(p, "tarjeta")
            await p.get_by_role("button", name="Información").first.click()
            d = p.get_by_role("dialog", name="Información")
            await d.get_by_text("30 minutos, 1 vez cada vez que se enciende").wait_for()
            await foto(p, "informacion")
            await p.keyboard.press("Escape")
            await boton.dblclick()
            await boton.wait_for(state="detached")
            await c.close()
        cambiar(datos, "UPDATE escritorios SET prorroga=? WHERE id='e'", int(time.time()) + 60)

        async with rust(datos) as url:
            c, p = await pagina("alumno", url)
            await p.goto(url + "/")
            await p.get_by_text("Ya lo has prorrogado 1 vez, que es lo que se puede.").wait_for(timeout=20000)
            assert not await p.get_by_role("button", name="Seguir 30 minutos más").count()
            await foto(p, "gastada")
            await p.goto(url + "/consola?id=e")
            banda = p.locator(".banda-apaga")
            await banda.get_by_text("Ya lo has prorrogado").wait_for(timeout=20000)
            await banda.get_by_role("button", name="Entendido").wait_for()
            await foto(p, "consola")
            await c.close()
        cambiar(datos, "DELETE FROM apagado_prorrogadas")

        async with rust(datos) as url:
            c, p = await pagina("alumno", url)
            await p.goto(url + "/consola?id=e")
            banda = p.locator(".banda-apaga")
            await banda.get_by_role("button", name="Seguir 30 minutos más").wait_for(timeout=20000)
            await foto(p, "consola-boton")
            # Con el motor de mentira el aviso de «sin pantalla» lo tapa en parte.
            await banda.get_by_role("button", name="Seguir 30 minutos más").dispatch_event("click")
            await banda.wait_for(state="hidden", timeout=20000)
            await c.close()
        await navegador.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            await vuelta(pw, ancho)
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Prórroga del apagado en el navegador: bien")

asyncio.run(main())
