"""Sucesos en directo en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/sucesos_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-sucesos")
ERRORES = []


def inicio(a):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(1,'Clase','grupo',3,'general','A','10.100.1.0/24',1,0,1,1)")
    a.hacer("INSERT INTO compartido VALUES('red','1','grupo','general/A')")
    a.hacer("INSERT INTO tarjetas VALUES('e',1,1,100,'')")


async def pagina(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 900}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
    return p


async def vuelta(navegador, url, sesiones, ancho):
    p = await pagina(navegador, url, sesiones["docente"], ancho)
    alumno = await pagina(navegador, url, sesiones["alumno"], ancho)

    async def foto(nombre, pag=p):
        await pag.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
        assert await pag.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)

    await alumno.goto(url)
    boton = alumno.locator("button[aria-label], button", has_text="Iniciar").first
    await boton.click()
    await p.goto(url + "/#sucesos")
    try:
        await p.get_by_role("heading", name="Provocar un suceso").wait_for(timeout=8000)
    except Exception:
        print(ERRORES, await p.locator("body").inner_text())
        raise
    await foto("formulario")
    await p.get_by_label("Qué pasa").select_option("lenta")
    await p.get_by_label("Cuánto", exact=True).select_option("500,10")
    await p.wait_for_timeout(4000)    # el refresco no pierde lo elegido
    assert await p.get_by_label("Cuánto", exact=True).input_value() == "500,10"
    await p.get_by_role("button", name="Provocar").click()
    await p.get_by_text("Lanzado en 1 escritorio.").wait_for()
    await p.get_by_text("En marcha, quedan").wait_for()
    await p.get_by_text("Sin lanzar en:").wait_for()
    await foto("en-marcha")
    await alumno.get_by_text("En tu clase puede haber sucesos preparados").wait_for()
    texto = await alumno.locator("main").inner_text()
    assert "lenta" not in texto.lower() and "Red lenta" not in texto
    await foto("alumnado", alumno)
    # A uno concreto, para luego
    await p.get_by_label("Qué pasa").select_option("disco")
    await p.get_by_label("Toda la clase", exact=False).uncheck()
    assert await p.get_by_role("button", name="Provocar").is_disabled()
    await p.get_by_label("Alumno · e").check()
    await p.get_by_label("Cuándo").select_option("5")
    await p.get_by_role("button", name="Provocar").click()
    await p.get_by_text("Empieza en").wait_for()
    await foto("preparado")
    await p.get_by_role("button", name="Anular").click()
    await p.get_by_role("button", name="Anular").wait_for(state="detached")
    await p.get_by_role("button", name="Deshacer").click()
    await p.get_by_role("button", name="Deshacer").wait_for(state="detached")
    await p.get_by_text("Se deshizo.").first.wait_for()
    await alumno.get_by_text("En tu clase puede haber sucesos preparados").wait_for(state="detached")
    await foto("deshecho")
    await p.context.close()
    await alumno.context.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(inicio) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Sucesos en el navegador: bien")

asyncio.run(main())
