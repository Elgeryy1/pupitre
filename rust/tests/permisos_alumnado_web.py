"""Permisos del alumnado en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/permisos_alumnado_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from permisos_alumnado_solo import SESIONES, preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-permisos")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho):
    async def pagina(quien, donde):
        c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[quien], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
        await p.goto(url + "/" + donde)
        return p

    async def foto(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    tarjeta = lambda p: p.locator("article").filter(has_text="repartido")
    docente = await pagina("docente", "#despliegues/d")
    await docente.get_by_text("El alumnado puede restaurar y guardar puntos. No puede crear enlaces.").wait_for()

    async def editar(**marcas):
        await docente.locator("details.menu[data-k='mdd'] summary").click()
        await docente.get_by_role("button", name="Editar", exact=True).click()
        d = docente.get_by_role("dialog", name="Editar despliegue")
        for nombre, si in marcas.items():
            await d.get_by_label(CASILLAS[nombre]).set_checked(si)
        return d

    d = await editar(enlaces=True)
    await foto(docente, "editar")
    await d.get_by_role("button", name="Guardar").click()
    await docente.get_by_text("El alumnado puede restaurar, guardar puntos y crear enlaces.").wait_for()

    # El alumno crea su enlace.
    alumno = await pagina("ana", "")
    await tarjeta(alumno).locator("summary[aria-label='Más opciones']").click()
    await alumno.get_by_role("button", name="Enlace directo").click()
    await alumno.get_by_role("button", name="Crear enlace").click()
    await alumno.get_by_text("Enlace directo creado").wait_for()
    await foto(alumno, "enlace-del-alumno")
    enlace = await alumno.get_by_role("textbox", name="Enlace directo").input_value()
    await alumno.get_by_role("button", name="Ya lo he copiado").click()

    # Al quitar el permiso se dice antes qué pasa; cancelar no toca nada.
    await docente.reload()
    d = await editar(enlaces=False, puntos=False, restaurable=False)
    await d.get_by_role("button", name="Guardar").click()
    aviso = docente.get_by_role("dialog", name="Quitar los enlaces del alumnado")
    await aviso.get_by_text("Se anula 1 enlace que ha creado el alumnado").wait_for()
    await foto(docente, "antes-de-anular")
    await aviso.get_by_role("button", name="Cancelar").click()
    await docente.reload()
    await docente.get_by_text("El alumnado puede restaurar, guardar puntos y crear enlaces.").wait_for()
    d = await editar(enlaces=False, puntos=False, restaurable=False)
    await d.get_by_role("button", name="Guardar").click()
    await aviso.get_by_role("button", name="Anular el enlace").click()
    await docente.get_by_text("No puede restaurar, guardar puntos ni crear enlaces.").wait_for()
    await foto(docente, "sin-nada")
    # El enlace anulado ya no vale (la consola necesita noVNC, que no está en el árbol: se pregunta a la API).
    r = await docente.request.post(url + "/api/enlace/ver", data={"ficha": enlace.partition("#")[2]}, headers={"Origin": url})
    assert r.status == 404, r.status
    ERRORES[:] = [e for e in ERRORES if "404" not in e]
    # Lo que no puede, se le explica.
    await alumno.reload()
    await tarjeta(alumno).locator("summary[aria-label='Más opciones']").click()
    assert await tarjeta(alumno).get_by_role("button", name="Restaurar").count() == 0
    assert await tarjeta(alumno).get_by_role("button", name="Enlace directo").count() == 0
    await tarjeta(alumno).get_by_role("button", name="Información").click()
    info = alumno.get_by_role("dialog", name="Información")
    for texto in ("no permite restaurar", "no permite guardar puntos", "los crea tu docente"):
        await info.get_by_text(texto).wait_for()
    await foto(alumno, "informacion")
    await info.get_by_role("button", name="Puntos de recuperación").click()
    puntos = alumno.get_by_role("dialog", name="Puntos de recuperación")
    await puntos.get_by_text("Tu docente no permite guardar puntos en este escritorio.").wait_for()
    assert await puntos.get_by_role("button", name="Guardar punto").count() == 0
    await foto(alumno, "puntos")
    for p in (docente, alumno):
        await p.context.close()


CASILLAS = {"restaurable": "El alumnado puede restaurar su escritorio", "puntos": "El alumnado puede guardar puntos de recuperación",
            "enlaces": "El alumnado puede crear enlaces directos a su escritorio"}


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                sesiones.update(SESIONES)
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Permisos del alumnado en el navegador: bien")

asyncio.run(main())
