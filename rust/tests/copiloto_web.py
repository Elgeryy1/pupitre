"""Conductor y copiloto en dos navegadores a la vez contra el portal en Rust, con una pantalla de mentira. No entra en «cargo test»: necesita Playwright y web/novnc.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/copiloto_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from copiloto_solo import QUIEN, preparar
from pantalla_solo import Cruda
from solo_base import portales, rust
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-copiloto")
ERRORES = []
# La consola no carga sin el visor, que no está en el repositorio: mejor decirlo que agotar plazos.
assert (Path(__file__).resolve().parents[2] / "web/novnc/core/rfb.js").is_file(), "falta web/novnc: ./instalar.sh --solo-novnc"


async def pagina(navegador, url, sesion, ancho, quien):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(f"{quien}: {x}"))
    # La consola pregunta por Windows en todos los escritorios, y en los de Linux contesta 403: ya pasaba antes.
    p.on("response", lambda r: r.status == 403 and "/api/windows/" not in r.url and ERRORES.append(f"{quien}: 403 {r.url}"))
    # Cuando se corta al copiloto, su consola reintenta una vez y recibe 404: es lo previsto.
    p.on("console", lambda m: m.type == "error" and "404" not in m.text and "403" not in m.text and ERRORES.append(f"{quien}: {m.text}"))
    return p


async def foto(p, nombre, ancho):
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
    assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)


async def vuelta(navegador, url, sesiones, ancho):
    docente = await pagina(navegador, url, sesiones["docente"], ancho, "docente")
    await docente.goto(url + "/#despliegues/d")
    await docente.locator("summary[aria-label*='Más opciones'], details.menu summary").first.click()
    await docente.get_by_role("button", name="Permitir copiloto").click()
    d = docente.get_by_role("dialog", name="Permitir copiloto")
    await foto(docente, "1-permitir", ancho)
    await d.get_by_role("button", name="Permitir").click()
    await docente.get_by_text("Ya pueden invitar a un copiloto.").wait_for()

    ana = await pagina(navegador, url, sesiones["ana"], ancho, "ana")
    await ana.goto(url + "/consola?id=par")
    await ana.get_by_role("button", name="Copiloto").click()
    d = ana.get_by_role("dialog", name="Invitar a un copiloto")
    await d.wait_for()
    await foto(ana, "2-invitar", ancho)
    await d.get_by_role("button", name="Invitar").click()
    await ana.get_by_text("Esperando a Beto").wait_for()

    beto = await pagina(navegador, url, sesiones["beto"], ancho, "beto")
    await beto.goto(url + "/")
    await beto.get_by_text("Ana te invita a su escritorio").wait_for()
    await foto(beto, "3-invitacion", ancho)
    await beto.get_by_role("button", name="Aceptar").click()
    await beto.get_by_text("Teclea Ana").wait_for()
    await beto.get_by_role("button", name="Pedir teclado").wait_for()
    assert not await beto.locator("#portapapeles").is_visible()
    await foto(beto, "4-copiloto-mira", ancho)
    await ana.get_by_text("Beto está mirando tu pantalla").wait_for()

    await beto.get_by_role("button", name="Pedir teclado").click()
    await ana.get_by_text("Beto pide el teclado").wait_for()
    await foto(ana, "5-pide", ancho)
    await ana.get_by_role("button", name="Ceder teclado").click()
    await beto.get_by_text("Tienes el teclado").wait_for()
    await ana.get_by_text("Beto está controlando tu escritorio").wait_for()
    await expect(ana.locator("body")).to_have_class("consola solo-mira")
    await expect(beto.locator("body")).not_to_have_class("consola solo-mira controlando")
    await foto(ana, "6-dueno-sin-teclado", ancho)
    await foto(beto, "7-copiloto-teclea", ancho)
    await ana.get_by_label("Cambio de turno").select_option("5")
    await ana.wait_for_timeout(2500)
    assert await ana.get_by_label("Cambio de turno").input_value() == "5"

    await docente.goto(url + "/#despliegues/d")
    await docente.reload()
    await docente.get_by_text("Copiloto", exact=True).first.wait_for()
    await foto(docente, "8-docente-ve", ancho)

    await ana.get_by_role("button", name="Recuperar teclado").click()
    await ana.get_by_text("Tienes el teclado").wait_for()
    await ana.get_by_role("button", name="Cortar").click()
    await beto.get_by_text("Ya no estás de copiloto").wait_for()
    await beto.get_by_role("button", name="Pedir teclado").wait_for(state="detached")   # no se quedan sus botones
    assert not await beto.get_by_text("Teclea Ana").count(), "se queda la chapa tras el corte"
    await foto(beto, "9-cortado", ancho)
    await ana.get_by_role("button", name="Copiloto").wait_for()
    await foto(ana, "10-solo", ancho)
    for p in (docente, ana, beto):
        await p.context.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar) as (_, _, datos, sesiones):
                sesiones.update(beto=QUIEN["ficha-beto"], ana=sesiones["alumno"])
                (datos / "pantallas").mkdir()
                maquina = Cruda()
                servidor = await asyncio.start_unix_server(maquina.atender, datos / "pantallas" / "vdi-par")
                async with rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones, ancho)
                    await navegador.close()
                servidor.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Copiloto en el navegador: bien")

asyncio.run(main())
