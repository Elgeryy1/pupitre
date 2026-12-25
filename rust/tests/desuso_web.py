"""«Sin usar» en un navegador de verdad, con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/desuso_web.py target/debug/pupitre"""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

os.environ["VDI_PRUEBA_PRISA"] = "1"
FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-desuso")
ERRORES = []


def inicio(a):
    preparar(a)
    for i, dias in (("e", 400), ("f", 200), ("g", 45)):
        a.hacer("UPDATE escritorios SET nombre=?,visto=? WHERE id=?", {"e": "Redes de primero", "f": "Pruebas de Windows", "g": "Base de datos"}[i], time.time() - dias * 86400, i)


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
            await p.goto(url + "/#desuso")
            await p.get_by_text("Desactivada: no se avisa a nadie").wait_for(timeout=20000)
            # De fábrica se ven los de medio año: «Base de datos» no llega.
            await p.locator(".desuso strong", has_text="Redes de primero").wait_for()
            assert not await p.locator(".desuso strong", has_text="Base de datos").count()
            await p.get_by_label("Ver los que no se usan desde hace").select_option("30")
            await p.locator(".desuso strong", has_text="Base de datos").wait_for()
            await foto(p, "apagada")
            await p.get_by_role("button", name="Proteger «Pruebas de Windows» de Alumno").click()
            await p.get_by_text("Nada: está protegido").wait_for()
            await p.get_by_role("button", name="Activar", exact=True).click()
            d = p.get_by_role("dialog", name="Activar la limpieza")
            await d.get_by_text("quien vacíe la papelera lo borra del todo").wait_for()
            await d.get_by_text("No hay correo configurado").wait_for()
            await foto(p, "activar")
            await d.get_by_role("button", name="Activar").click()
            await p.get_by_text("Activa: tras 30 días sin usar").wait_for()
            await p.get_by_text("A la papelera a partir del").first.wait_for(timeout=30000)
            await foto(p, "activa")
            await c.close()

        async with rust(datos) as url:
            c, p = await pagina("alumno", url)
            await p.goto(url + "/")
            boton = p.get_by_role("button", name="Lo sigo necesitando")
            await boton.first.wait_for(timeout=20000)
            assert await boton.count() == 1, "el protegido no se avisa"
            await foto(p, "tarjeta")
            await boton.click()
            await boton.wait_for(state="detached", timeout=20000)
            await c.close()
        # Pasada la fecha de «g», de otra persona: a su papelera.
        cambiar(datos, "UPDATE desuso_avisos SET fecha=?", time.time() - 60)
        cambiar(datos, "INSERT OR REPLACE INTO desuso_avisos VALUES('e',?,?,0)", time.time() - 9 * 86400, time.time() - 60)
        cambiar(datos, "DELETE FROM desuso_usos WHERE escritorio='e'")
        cambiar(datos, "UPDATE desuso SET pasada=0,tope=5")

        async with rust(datos) as url:
            c, p = await pagina("alumno", url)
            await asyncio.sleep(3)
            await p.goto(url + "/#papelera")
            await p.get_by_role("cell", name="No se borra solo").wait_for(timeout=20000)
            await foto(p, "papelera")
            await c.close()
            c, p = await pagina("alumno", url)
            await p.goto(url + "/#desuso")
            await p.get_by_role("button", name="Información").first.wait_for(timeout=20000)
            assert not await p.get_by_role("link", name="Sin usar").count(), "solo administración"
            await c.close()
        await navegador.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            await vuelta(pw, ancho)
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Sin usar en el navegador: bien")

asyncio.run(main())
