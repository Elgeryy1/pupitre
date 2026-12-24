"""El segundo disco en los puntos, en un navegador de verdad contra el portal en Rust con el motor simulado. No entra en «cargo test».

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/discos_segundo_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from discos_segundo_solo import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-segundo")
ERRORES = []


def con_puntos(a):
    preparar(a)
    # «Antiguo» no tiene fila en puntos_disco2: es de antes.
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco) VALUES('viejo','e','Antiguo','vdi-viejo',1,'mano',1,0)")


async def vuelta(navegador, url, sesion, ancho, datos):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    async def opcion(nombre):
        await p.locator("article .menu:not(.otras) summary").first.click()
        await p.get_by_role("button", name=nombre, exact=True).click()

    async def texto_de_volver(punto):
        await d.locator("li", has_text=punto).get_by_role("button", name="Volver").click()
        x = p.get_by_role("dialog", name=f"Volver a «{punto}»")
        await x.wait_for()
        t = await x.inner_text()
        await foto("volver-" + punto.split()[0].lower())
        await x.get_by_role("button", name="Cancelar").click()
        return t

    await p.goto(url + "/")
    await p.locator("article").first.wait_for()
    await opcion("Restaurar")
    x = p.get_by_role("dialog")
    await x.wait_for()
    assert "El segundo disco se queda como está." in await x.inner_text()
    await foto("restaurar")
    await x.get_by_role("button", name="Cancelar").click()

    await opcion("Puntos de recuperación")
    d = p.get_by_role("dialog", name="Puntos de recuperación")
    await d.get_by_role("textbox", name="Nombre del punto").fill("Con dos")
    await d.get_by_role("button", name="Guardar punto").click()
    await d.get_by_text("con el segundo disco (5 GB)").wait_for()
    await d.get_by_text("no incluye el segundo disco").wait_for()
    await foto("lista")
    assert "ese no vuelve" in await texto_de_volver("Antiguo")
    assert "Vuelven los dos discos" in await texto_de_volver("Con dos")
    await d.locator("li", has_text="Con dos").get_by_role("button", name="Volver").click()
    await p.get_by_role("button", name="Volver a este punto").click()
    await d.get_by_text("Antes de volver a «Con dos»").wait_for()
    await foto("vuelto")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(con_puntos) as (_, _, datos, sesiones):
                (datos / "discos-de-prueba").mkdir()
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones["alumno"], ancho, datos)
                    await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Segundo disco en el navegador: bien")

asyncio.run(main())
