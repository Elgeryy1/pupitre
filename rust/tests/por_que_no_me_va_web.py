"""«¿Por qué no me va?» en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/por_que_no_me_va_web.py target/debug/pupitre

Los cortes de la red se fingen interceptando las peticiones y el WebSocket."""
import asyncio
import os
from pathlib import Path
import sys

from diagnostico_solo import maquina, preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-diagnostico")
ERRORES = []


async def nueva(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce", permissions=["clipboard-read", "clipboard-write"])
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # Las peticiones y los WebSocket que se cortan a propósito, o que la pantalla simulada no atiende, lo dicen en la consola.
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and "WebSocket" not in m.text and ERRORES.append(m.text))
    return c, p


async def hecho(p):
    d = p.get_by_role("dialog", name="¿Por qué no me va?")
    await d.locator("button:has-text('Copiar el resumen'):not([disabled])").wait_for()
    pasos = {x: c for x, c in await d.locator("li").evaluate_all("l => l.map((x) => [x.dataset.paso, x.className])")}
    return d, pasos, await d.locator("[role=status]").first.inner_text()


async def foto(p, nombre, ancho):
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
    assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)


async def abrir(p, nombre="Mio"):
    t = p.locator(".tarjeta", has=p.locator("h3", has_text=nombre))
    await t.locator("summary[aria-label='Más opciones']").click()
    await t.get_by_role("button", name="¿Por qué no me va?").click()


async def vuelta(navegador, url, sesiones, ancho):
    c, p = await nueva(navegador, url, sesiones["alumno"], ancho)
    await p.goto(url)
    await abrir(p)
    d, pasos, titular = await hecho(p)
    assert pasos == {"red": "bien", "ws": "bien", "portal": "bien", "escritorio": "bien", "pantalla": "bien", "agente": "bien", "clase": "bien", "visor": "bien"}, pasos
    assert titular == "No se ha visto ningún fallo en lo que se ha comprobado.", titular
    await foto(p, "bien", ancho)
    await d.get_by_role("button", name="Copiar el resumen").click()
    copiado = await d.locator("textarea").input_value()
    assert "Escritorio: Mio" in copiado and "- El escritorio: Bien." in copiado and "://" not in copiado and "127.0.0.1" not in copiado and sesiones["alumno"] not in copiado, copiado
    await d.get_by_text("Copiado.").wait_for()
    assert await p.evaluate("navigator.clipboard.readText()") == copiado
    await foto(p, "resumen", ancho)
    await d.get_by_role("button", name="Cerrar").click()

    # Parado: se dice qué hacer.
    await abrir(p, "Parado")
    d, pasos, titular = await hecho(p)
    assert pasos["escritorio"] == "mal" and "«El escritorio»" in titular, (pasos, titular)
    await foto(p, "parado", ancho)
    await d.get_by_role("button", name="Cerrar").click()

    # Una red que corta los WebSocket y pierde peticiones.
    await p.route_web_socket("**/aula", lambda ws: ws.close())
    cuenta = []

    async def a_veces(ruta):
        cuenta.append(1)
        await (ruta.abort() if len(cuenta) % 2 else ruta.continue_())
    await p.route("**/api/yo", a_veces)
    await p.goto(url)
    await abrir(p)
    d, pasos, titular = await hecho(p)
    assert pasos["ws"] == "mal" and pasos["red"] in ("aviso", "mal") and titular.startswith("Hay un fallo en «Conexión continua"), (pasos, titular)
    await foto(p, "red", ancho)
    await d.get_by_role("button", name="Cerrar").click()
    await p.unroute("**/api/yo")

    # Sin portal: lo que no se ha mirado se dice como tal.
    await p.route("**/diagnostico", lambda ruta: ruta.abort())
    await abrir(p)
    d, pasos, titular = await hecho(p)
    assert pasos["portal"] == "sin" and "escritorio" not in pasos and "No se han podido comprobar" in await d.locator("li[data-paso=portal]").inner_text(), pasos
    await foto(p, "sin-portal", ancho)
    await c.close()

    # En la consola.
    c, p = await nueva(navegador, url, sesiones["alumno"], ancho)
    await p.goto(url + "/consola?id=mio")
    await p.get_by_role("button", name="¿No va?").click()
    d, pasos, titular = await hecho(p)
    assert pasos["escritorio"] == "bien" and pasos["visor"] == "bien", pasos
    await foto(p, "consola", ancho)
    await c.close()

    # Quien da la clase no tiene el botón en los escritorios de otros.
    c, p = await nueva(navegador, url, sesiones["docente"], ancho)
    await p.goto(url)
    await p.wait_for_selector(".tarjeta")
    t = p.locator(".tarjeta", has_text="Alumno").first
    await t.locator("summary[aria-label='Más opciones']").click()
    assert await t.get_by_role("button", name="¿Por qué no me va?").count() == 0
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        for ancho in (1280, 390):
            # Cada anchura con el portal recién arrancado: hay un tope de pruebas por minuto.
            async with rust(datos) as url:
                servidores = await maquina(datos, "mio")
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
                for x in servidores:
                    x.close()
            for carpeta in ("agentes", "pantallas"):
                (datos / carpeta / "mio").unlink(missing_ok=True)
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("«¿Por qué no me va?»: bien")

asyncio.run(main())
