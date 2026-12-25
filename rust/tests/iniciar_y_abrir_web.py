"""«Iniciar y abrir» en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/iniciar_y_abrir_web.py target/debug/pupitre

El motor simulado arranca al momento y no tiene pantalla: lo que tarda, falla o se para solo se finge interceptando /api/estado,
igual que el programa de escritorio y el archivo que descarga."""
import asyncio
import os
from pathlib import Path
import sys

from aula_solo import gente
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-iniciar")
ERRORES = []
BOTON = "Iniciar y abrir"


def preparar(a):
    gente(a)
    for i, nombre, ram in (("mio", "Mío", 1024), ("enorme", "Enorme", 900000)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,4,4,'base',?,?,?,1,'aislada','apagado',0)",
                i, nombre, i, "vdi-" + i, ram)


async def refresco(p):
    async with p.expect_response("**/api/estado"):
        await p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await p.wait_for_timeout(300)


async def nueva(navegador, url, sesion, ancho, fingido):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce", accept_downloads=True)
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])

    async def estado(ruta):
        r = await ruta.fetch()
        d = await r.json()
        for e in d["escritorios"]:
            e.update(fingido.get(e["id"], {}))
        await ruta.fulfill(response=r, json=d)
    await c.route("**/api/estado", estado)
    p = await c.new_page()
    p.bajadas = []
    p.on("download", lambda x: p.bajadas.append(x.suggested_filename))
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # Las máquinas de mentira no tienen pantalla: al llegar a la consola, el portal contesta 409 y noVNC lo apunta.
    sin_pantalla = ("/pantalla' failed", "Failed when connecting")
    p.on("console", lambda m: m.type == "error" and not any(x in m.text for x in ("Failed to load resource", *sin_pantalla)) and ERRORES.append(m.text))
    await p.goto(url)
    await p.wait_for_selector(".tarjeta")
    return c, p


def tarjeta(p, nombre="Mío"):
    return p.locator(".tarjeta", has=p.locator("h3", has_text=nombre))


async def pedir(p, ruta, cuerpo=None):
    return await p.evaluate("""async ([r, c]) => { const x = await fetch('/api/' + r, c ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(c) } : {});
        return [x.status, await x.json()]; }""", [ruta, cuerpo])


async def estado_de(p, i="mio"):
    return next(e["estado"] for e in (await pedir(p, "estado"))[1]["escritorios"] if e["id"] == i)


async def parado(p, fingido):
    fingido.clear()
    await pedir(p, "escritorios/mio/forzar", {})
    await refresco(p)
    await tarjeta(p).get_by_role("button", name=BOTON).wait_for()


async def foto(p, nombre, ancho):
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)


async def en_navegador(navegador, url, sesiones, ancho):
    fingido = {}
    c, p = await nueva(navegador, url, sesiones["alumno"], ancho, fingido)
    await parado(p, fingido)
    await tarjeta(p).scroll_into_view_if_needed()
    await foto(p, "parado", ancho)
    # «Iniciar» a secas sigue solo iniciando.
    await tarjeta(p).get_by_role("button", name="Iniciar", exact=True).click()
    await tarjeta(p).get_by_role("button", name="Parar").wait_for()
    await p.wait_for_timeout(500)
    assert "/consola" not in p.url and not p.bajadas, p.url
    # Uno que no cabe: se dice por qué y no se va a ningún sitio.
    await tarjeta(p, "Enorme").get_by_role("button", name=BOTON).click()
    await p.locator("#avisos .mal", has_text="No queda memoria").wait_for()
    await foto(p, "sin-memoria", ancho)
    assert "/consola" not in p.url and await estado_de(p, "enorme") == "apagado"
    await p.locator("#avisos .mal button").click()
    # El de verdad: en la misma pestaña, a la consola, que espera a que arranque.
    await parado(p, fingido)
    await tarjeta(p).get_by_role("button", name=BOTON).click()
    await p.wait_for_url("**/consola?id=mio")
    await p.wait_for_timeout(500)
    await p.screenshot(path=str(FOTOS / f"consola-{ancho}.png"))
    assert len(c.pages) == 1
    await p.goto(url)
    await p.wait_for_selector(".tarjeta")
    assert await estado_de(p) == "listo"
    await c.close()
    # El escritorio de otra persona se inicia, pero no se abre solo.
    c, p = await nueva(navegador, url, sesiones["docente"], ancho, {})
    ajeno = p.locator(".tarjeta", has=p.get_by_role("button", name="Iniciar", exact=True)).filter(has_not=p.locator("h3", has_text="Mío"))
    assert await p.get_by_role("button", name=BOTON).count() == 0, "el docente no tiene ninguno propio parado"
    assert await ajeno.count()
    await c.close()


async def con_programa(navegador, url, sesiones, ancho):
    fingido = {}
    c, p = await nueva(navegador, url, sesiones["alumno"], ancho, fingido)
    await c.route("**/api/visores/mio/programa", lambda ruta: ruta.fulfill(json={"nombre": "Mio.vv", "tipo": "application/x-virt-viewer", "contenido": "[virt-viewer]\n"}))

    async def pulsar():
        await parado(p, fingido)
        fingido["mio"] = {"visores": ["programa"]}
        await refresco(p)
        fingido["mio"] = {"estado": "arrancando", "visores": ["programa"]}
        p.bajadas.clear()
        await tarjeta(p).get_by_role("button", name=BOTON).click()
        await tarjeta(p).get_by_role("button", name="No abrir solo").wait_for()
        await refresco(p)
        assert not p.bajadas, "se ha abierto antes de estar en marcha"

    async def en_marcha():
        fingido["mio"] = {"estado": "listo", "visores": ["programa"]}
        await refresco(p)
        await refresco(p)
        await p.wait_for_timeout(300)
        return list(p.bajadas)

    # Al estar en marcha se abre con el programa, una sola vez y sin salir de la página.
    await pulsar()
    await tarjeta(p).scroll_into_view_if_needed()
    await foto(p, "arrancando", ancho)
    bajadas = await en_marcha()
    assert len(bajadas) == 1 and bajadas[0].endswith(".vv"), (bajadas, await p.locator("#avisos").inner_text())
    assert p.url.rstrip("/") == url.rstrip("/") and len(c.pages) == 1
    await foto(p, "abierto", ancho)
    await p.keyboard.press("Escape")
    await p.reload()
    await p.wait_for_selector(".tarjeta")

    # Cambiar de idea: ninguna de estas deja nada para después.
    await pulsar()
    await tarjeta(p).get_by_role("button", name="No abrir solo").click()
    await tarjeta(p).get_by_text("Arrancando…").last.wait_for()
    assert not await en_marcha(), "tras «No abrir solo»"
    await pulsar()
    await tarjeta(p).get_by_role("button", name="Parar").click()
    await p.wait_for_timeout(300)
    assert not await en_marcha(), "tras «Parar»"
    await pulsar()
    await p.evaluate("location.hash = 'ayuda'")
    await p.wait_for_timeout(300)
    await p.evaluate("location.hash = ''")
    await p.wait_for_selector(".tarjeta")
    assert not await en_marcha(), "tras cambiar de sección"

    # Si no llega a arrancar, o tarda demasiado, se dice y se olvida.
    for que, cambio, texto in (("error", {"estado": "error", "aviso": "No ha arrancado."}, "No ha arrancado."),
                               ("parado", {"estado": "apagado"}, "se ha parado antes de estar en marcha"),
                               ("tarde", None, "tarda demasiado")):
        await pulsar()
        if cambio:
            fingido["mio"] = {**cambio, "visores": ["programa"]}
        else:
            await p.evaluate("window.ahora = Date.now; Date.now = () => ahora() + 200000")
        await refresco(p)
        await p.locator("#avisos .mal", has_text="«Mío» no se ha abierto").filter(has_text=texto).wait_for()
        await foto(p, "fallo-" + que, ancho)
        await p.locator("#avisos .mal button").last.click()
        if not cambio:
            await p.evaluate("Date.now = ahora")
        assert not await en_marcha(), que
    # En la tabla también cabe.
    await parado(p, fingido)
    await p.get_by_role("button", name="Ver como tabla").click()
    await p.locator("tr", has_text="Mío").get_by_role("button", name=BOTON).scroll_into_view_if_needed()
    await foto(p, "tabla", ancho)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho in (1280, 390):
                await en_navegador(navegador, url, sesiones, ancho)
                await con_programa(navegador, url, sesiones, ancho)
                print("bien a", ancho)
            await navegador.close()
    assert not ERRORES, ERRORES
    print("Iniciar y abrir: bien")

asyncio.run(main())
