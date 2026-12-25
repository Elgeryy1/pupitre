"""Las confirmaciones de borrado en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/efecto_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from efecto_solo import SESIONES, preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-efecto")
ERRORES = []


async def vuelta(navegador, url, datos, sesiones, ancho):
    async def entrar(rol, donde):
        c = await navegador.new_context(viewport={"width": ancho, "height": 900}, reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and "409" not in m.text and "404" not in m.text and ERRORES.append(m.text))
        await p.goto(url + "/#" + donde)
        return p

    async def foto(p, nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => [...document.querySelectorAll('dialog[open]')].every((d) => d.scrollWidth <= d.clientWidth + 1))()"), ("se sale el diálogo", nombre, ancho)

    async def menu(p, donde, texto, opcion):
        await p.locator(donde).filter(has=p.get_by_text(texto, exact=True)).last.get_by_label("Más opciones").click()
        # Con el teclado: la chapa «De fábrica» de la tarjeta de abajo puede tapar el final del menú (ya pasaba antes).
        await p.get_by_role("button", name=opcion, exact=True).press("Enter")

    async def abierto(p, titulo, *trozos):
        d = p.get_by_role("dialog", name=titulo)
        await d.wait_for()
        await d.get_by_text("Calculando…").wait_for(state="detached")
        texto = await d.inner_text()
        for t in trozos:
            assert t in texto, (t, texto)
        return d

    # Una cuenta: cambia el aviso según lo que se haga con sus escritorios.
    p = await entrar("gestor", "personas")
    await menu(p, "tr", "Sale", "Eliminar")
    d = await abierto(p, "Eliminar a Sale", "Se pierde para siempre: 1 cuenta («Sale»), 1 escritorio («S1»), 3 puntos de recuperación, 1 escritorio de la papelera («S2»), 1 red («Personal»).",
                      "Pasa a ser tuyo: ", "1 plantilla («Suya»)", "Se conserva, ya sin cuenta: 1 máquina entregada («S1»).")
    await foto(p, "cuenta")
    await d.get_by_label("Sus escritorios").select_option(label="Pasarlos a Docente")
    await d.get_by_text("Pasa a Docente:").wait_for()
    assert "escritorio («S1»)" not in await d.locator(".efecto p").first.inner_text()
    await d.get_by_label("Sus escritorios").select_option("")
    await d.get_by_text("1 escritorio («S1»)").first.wait_for()
    # Algo cambia con el diálogo abierto: no se borra y se cuenta otra vez.
    assert await p.evaluate("fetch('/api/medios/m1', {method: 'DELETE'}).then((r) => r.status)") == 200
    await d.get_by_role("button", name="Eliminar", exact=True).click()
    await d.get_by_text("Ha cambiado lo que se va a borrar. Revísalo otra vez.").wait_for()
    await d.locator(".efecto").filter(has_not_text="1 medio").wait_for()
    await foto(p, "cambiado")
    await d.get_by_role("button", name="Eliminar", exact=True).click()
    await p.get_by_text("Cuenta eliminada.").wait_for()

    # Un grupo
    await p.goto(url + "/#personas/grupos")
    fila = p.locator("tbody tr").filter(has=p.locator("strong", has_text="C"))
    await fila.get_by_label("Más opciones").click()
    await p.get_by_role("button", name="Eliminar", exact=True).click()
    d = await abierto(p, "Eliminar C", "Se pierde para siempre: 2 cuentas", "2 escritorios", "1 escritorio de la papelera", "Deja de llevarlo: 1 docente («Docente»).", "Afecta a")
    await foto(p, "grupo")
    await d.get_by_role("checkbox").uncheck()
    await d.get_by_text("Se queda sin grupo: 3 cuentas").wait_for()
    assert "2 cuentas («" not in await d.locator(".efecto").inner_text()
    await d.get_by_role("button", name="Cancelar").click()
    await p.context.close()

    # Plantilla, con y sin papelera
    p = await entrar("admin", "plantillas")
    await menu(p, "article, .ficha, li, tr", "Usada", "Eliminar")
    d = await abierto(p, "Eliminar «Usada»", "Va a la papelera, hasta el ", "1 plantilla («Usada»), 2 escritorios («U1», «U2»).", "Se queda sin plantilla para escritorios nuevos: 1 despliegue («D3»).")
    await foto(p, "plantilla")
    await d.get_by_role("button", name="Cancelar").click()
    await menu(p, "article, .ficha, li, tr", "Corta", "Eliminar")
    d = await abierto(p, "Eliminar «Corta»", "Se pierde para siempre: 1 plantilla («Corta»), 1 escritorio («B1»), 2 puntos de recuperación, 1 escritorio de la papelera.")
    await d.get_by_role("button", name="Cancelar").click()

    await p.goto(url + "/#despliegues/d2")
    await p.get_by_role("heading", name="D2").wait_for()
    await p.get_by_label("Más opciones").first.click()
    await p.get_by_role("button", name="Eliminar el despliegue").click()
    d = await abierto(p, "Eliminar «D2»", "Va a la papelera, hasta el ", "Se pierde para siempre: 1 escritorio («W3»), 1 punto de recuperación.", "Las tareas y entregas guardadas en Pupitre se conservan.")
    await foto(p, "despliegue")
    await d.get_by_role("button", name="Cancelar").click()
    await p.context.close()

    # Medio, red y prácticas, como docente: de quien no es suyo solo ve el número.
    p = await entrar("docente", "medios")
    await menu(p, "article, .ficha, li, tr", "M2", "Eliminar")
    d = await abierto(p, "Eliminar «M2»", "Se le quita a: 2 escritorios («W1» y 1 más).")
    await foto(p, "medio")
    await d.get_by_role("button", name="Cancelar").click()

    await p.goto(url + "/#redes")
    await menu(p, "section", "Prácticas", "Eliminar")
    d = await abierto(p, "Eliminar «Prácticas»", "Se pierde para siempre: 1 red", "Los escritorios no se borran.")
    await foto(p, "red")
    await d.get_by_role("button", name="Cancelar").click()

    # Un portal que no sabe contarlo (el de Python) deja el texto de siempre.
    await p.route("**/api/efecto", lambda r: r.fulfill(status=404, body="404: Not Found"))
    await menu(p, "section", "Prácticas", "Eliminar")
    d = p.get_by_role("dialog", name="Eliminar «Prácticas»")
    await d.get_by_text("Se desconecta de 2 escritorios. Los escritorios no se borran.").wait_for()
    await d.get_by_role("button", name="Cancelar").click()
    await p.unroute("**/api/efecto")

    await p.goto(url + "/#practicas")
    await p.get_by_role("heading", name="Mis prácticas").wait_for()
    await p.locator("tbody tr").filter(has=p.get_by_role("button", name="Redes", exact=True)).get_by_label("Más opciones").click()
    await p.get_by_role("button", name="Eliminar", exact=True).click()
    d = await abierto(p, "Eliminar «Redes»", "1 propuesta", "Se queda, con sus notas: 1 práctica repartida («Redes repartida»).")
    await d.get_by_role("button", name="Cancelar").click()
    await p.goto(url + "/#practicas/r2")
    await p.get_by_role("button", name="Corregir a toda la clase").wait_for()
    await p.get_by_label("Más opciones").first.click()
    await p.get_by_role("button", name="Eliminar la práctica repartida").click()
    d = await abierto(p, "Eliminar «Redes repartida»", "2 correcciones, 1 nota publicada", "Los escritorios se quedan.")
    await foto(p, "repartida")
    await d.get_by_role("button", name="Eliminar", exact=True).click()
    await p.get_by_text("Eliminada.").wait_for()
    await p.context.close()


def inicio(a):
    """Sin criterios no hay nada que corregir y «Corregir a toda la clase» no sale: la repartida lleva uno."""
    preparar(a)
    a.hacer("UPDATE practica_repartos SET criterios=? WHERE id='r2'",
            '[{"id":"crit0001","texto":"Responde","puntos":1,"comprobacion":{"tipo":"orden","orden":"true"}}]')


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(inicio) as (_, _, datos, sesiones), rust(datos) as url:
                sesiones.update(SESIONES)
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, datos, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Efecto de los borrados en el navegador: bien")

asyncio.run(main())
