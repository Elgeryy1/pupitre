"""«Cuidar el disco» en un navegador de verdad, contra el portal en Rust con el motor simulado y qcow2 pequeños. No entra en
«cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/cuidar_discos_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import tempfile

from cuidar_discos_solo import MB, libre, llega, llenar_libres, parar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-discos")
ERRORES = []


async def pagina(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
    await p.goto(url + "/")
    return c, p


async def informacion(p, nombre):
    tarjeta = p.locator("article.tarjeta").filter(has=p.get_by_text(nombre, exact=True))
    await tarjeta.get_by_role("button", name="Información").first.click()
    d = p.get_by_role("dialog", name="Información")
    await d.wait_for()
    return d


async def vuelta(navegador, url, sesiones, ancho, pasos):
    c, p = await pagina(navegador, url, sesiones["gestor"], ancho)

    async def foto(nombre):
        await p.wait_for_timeout(200)
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("[...document.querySelectorAll('dialog[open]')].every(d => d.scrollWidth <= d.clientWidth + 1)"), ("se sale el diálogo", nombre, ancho)

    async def cerrar():
        await d.get_by_role("button", name="Cerrar").click()

    d = await informacion(p, await nombre_de(p, "e"))
    await d.get_by_text("Cuidar el disco").click()
    await d.get_by_text("Sin comprobar").wait_for()
    assert await d.get_by_role("button", name="Compactar").count() == 0
    assert await d.get_by_role("button", name="Soltar de la plantilla").count() == 0
    await d.get_by_text("Compruébalo para saber").scroll_into_view_if_needed()
    await foto("sin-comprobar")
    await d.get_by_role("button", name="Comprobar").click()
    await d.get_by_text("Al compactar se espera recuperar").wait_for()
    await d.get_by_role("button", name="Compactar").scroll_into_view_if_needed()
    await foto("comprobado")
    await d.get_by_role("button", name="Compactar").click()
    q = p.get_by_role("dialog", name="¿Compactar el disco?")
    assert "Se espera recuperar unos" in await q.inner_text()
    await foto("compactar")
    await q.get_by_role("button", name="Cancelar").click()
    parar(pasos, "compactado")
    await d.get_by_role("button", name="Soltar de la plantilla").click()
    q = p.get_by_role("dialog", name="¿Soltar el disco de su plantilla?")
    assert "«Base»" in await q.inner_text() and "ocupará hasta" in await q.inner_text()
    await foto("soltar")
    await q.get_by_role("button", name="Soltar").click()
    await llega(pasos, "compactado")
    await d.get_by_text("Preparando el disco nuevo (paso 3 de 4)").wait_for()
    await d.locator("progress").scroll_into_view_if_needed()
    await foto("en-marcha")
    (pasos / "compactado.para").unlink()
    await d.get_by_text("No depende del disco de ninguna plantilla.").wait_for()
    await d.get_by_text("No depende del disco de ninguna plantilla.").scroll_into_view_if_needed()
    assert await d.get_by_role("button", name="Soltar de la plantilla").count() == 0
    await foto("suelto")
    await cerrar()
    # La tarjeta lo dice, y antes de restaurar se avisa de que volverá a la plantilla.
    tarjeta = p.locator("article.tarjeta").filter(has=p.get_by_text(await nombre_de(p, "e"), exact=True))
    await tarjeta.get_by_text("Suelto", exact=True).wait_for()
    await tarjeta.scroll_into_view_if_needed()
    await foto("chapa-suelto")
    await tarjeta.get_by_role("button", name="Más opciones").click()
    await tarjeta.get_by_role("button", name="Restaurar").click()
    q = p.get_by_role("dialog")
    assert "volverá a depender de «Base»" in await q.inner_text()
    await foto("restaurar")
    await q.get_by_role("button", name="Cancelar").click()
    # El dañado ofrece repararlo, y ni compactar ni soltar.
    d = await informacion(p, await nombre_de(p, "f"))
    await d.get_by_text("Cuidar el disco").click()
    await d.get_by_role("button", name="Comprobar").click()
    await d.get_by_text("Con sitio perdido").wait_for()
    await cerrar()
    # Plantillas: la que tiene escritorios solo se comprueba; la libre se puede compactar.
    await p.goto(url + "/#plantillas")
    for nombre, texto in (("Base", "su disco solo se puede comprobar."), ("Libre", "No depende de ella ningún escritorio.")):
        tarjeta = p.locator("article.tarjeta").filter(has=p.get_by_role("heading", name=nombre, exact=True))
        await tarjeta.get_by_role("button", name="Más opciones").click()
        await tarjeta.get_by_role("button", name="Cuidar el disco").click()
        d = p.get_by_role("dialog", name=f"Disco de «{nombre}»")
        await d.get_by_text(texto).wait_for()
        await d.get_by_role("button", name="Comprobar").click()
        await d.get_by_text("Bien", exact=True).wait_for()
        if nombre == "Libre":
            await d.get_by_role("button", name="Compactar").wait_for()
        else:
            assert await d.get_by_role("button", name="Compactar").count() == 0
        await foto("plantilla-" + nombre.lower())
        await cerrar()
    await c.close()
    # Quien usa el escritorio no lo ve.
    c, p = await pagina(navegador, url, sesiones["alumno"], ancho)
    await p.locator("article.tarjeta").first.wait_for()
    await p.get_by_role("button", name="Información").first.click()
    d = p.get_by_role("dialog", name="Información")
    await d.wait_for()
    assert await d.get_by_text("Cuidar el disco").count() == 0
    await c.close()
    c, p = await pagina(navegador, url, sesiones["admin"], ancho)
    await p.goto(url + "/#almacenamiento")
    await p.get_by_text("Estado de los discos").scroll_into_view_if_needed()
    await foto("almacenamiento")
    await c.close()


async def nombre_de(p, i):
    await p.locator("article.tarjeta").first.wait_for()
    return await p.evaluate("i => fetch('/api/estado').then(r => r.json()).then(x => x.escritorios.find(e => e.id === i).nombre)", i)


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        pasos = Path(t)
        os.environ.update(VDI_PRUEBA_COMPARTIDA="1", VDI_PRUEBA_DISCOS_MS="3600000", VDI_PRUEBA_DISCOS_PASO=str(pasos),
                          VDI_PRUEBA_DISCOS_GANANCIA=str(MB))
        async with async_playwright() as pw:
            for ancho in (1280, 390):
                async with portales(libre) as (_, _, datos, sesiones):
                    llenar_libres(datos)
                    async with rust(datos) as url:
                        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                        await vuelta(navegador, url, sesiones, ancho, pasos)
                        await navegador.close()
                print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Cuidado de discos en el navegador: bien")

asyncio.run(main())
