"""El portal y la consola en un teléfono, con el dedo. La pantalla del escritorio es de mentira. No entra en «cargo test»:
necesita Playwright y web/novnc.

    [NAV=/ruta/de/chromium] [FOTOS=carpeta] python3 tests/movil_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path

from accesibilidad_web import preparar
from aula_filtros_web import FALSA
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-movil")
FALLOS = []
# En el teléfono, el teclado tapa la página sin encogerla: cambia lo que se ve («visualViewport»), no la ventana.
TECLADO = r"""(() => { const v = visualViewport, falso = new EventTarget(); let alto = 0;
  Object.defineProperties(falso, { height: { get: () => alto || v.height }, width: { get: () => v.width }, scale: { value: 1 },
    saca: { value: (h) => { alto = h; falso.dispatchEvent(new Event('resize')); } } });
  Object.defineProperty(window, 'visualViewport', { value: falso, configurable: true }); })();"""


def ver(vale, que):
    if not vale:
        FALLOS.append(que)


async def caja(p, sel):
    return await p.evaluate("(s) => { const c = document.querySelector(s).getBoundingClientRect(); return [c.left, c.top, c.right, c.bottom, c.width, c.height]; }", sel)


async def dedos(p, sel, donde):
    """Lo que se toca con el dedo mide 44 px, o al menos 34 y con 8 px hasta el siguiente."""
    for nombre, w, h, hueco in await p.evaluate("""(s) => { const l = [...document.querySelectorAll(s)].filter((e) => e.checkVisibility() && !e.hidden);
            return l.map((e) => { const c = e.getBoundingClientRect(); let hueco = 999;
              for (const o of l) if (o !== e) { const k = o.getBoundingClientRect(); hueco = Math.min(hueco, Math.hypot(Math.max(k.left - c.right, c.left - k.right, 0), Math.max(k.top - c.bottom, c.top - k.bottom, 0))); }
              return [e.id || e.getAttribute("aria-label") || e.textContent.trim(), c.width, c.height, hueco]; }); }""", sel):
        ver(min(w, h) >= 43.5 or min(w, h) >= 33.5 and hueco >= 4.5, f"{donde}: «{nombre}» mide {w:.0f}×{h:.0f} a {hueco:.0f} px del siguiente")


async def abrir(nav, url, sesion, ancho, alto):
    c = await nav.new_context(viewport={"width": ancho, "height": alto}, screen={"width": ancho, "height": alto}, is_mobile=True, has_touch=True, reduced_motion="reduce", bypass_csp=True)
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    await c.add_init_script(FALSA)
    await c.add_init_script("window.WebSocket = new Proxy(WebSocket, { construct: (t, a) => { const s = new t(...a); if (String(a[0]).endsWith('/pantalla')) window.__ws = s; return s; } });")
    await c.add_init_script(TECLADO)
    p = await c.new_page()
    p.on("pageerror", lambda x: ver(False, f"error de JavaScript: {x}"))
    return c, p


async def portal(nav, url, sesiones, ancho, alto):
    c, p = await abrir(nav, url, sesiones["alumno"], ancho, alto)
    await p.goto(url + "/")
    await p.wait_for_selector("main#contenido h1")
    await dedos(p, ".yo .limpio", f"cabecera {ancho}")
    ver(await p.evaluate("document.documentElement.scrollWidth <= screen.width"), f"el portal se sale a lo ancho a {ancho}")
    await p.screenshot(path=str(FOTOS / f"portal-{ancho}.png"))
    await c.close()


async def consola(nav, url, sesiones, ancho, alto):
    c, p = await abrir(nav, url, sesiones["docente"], ancho, alto)
    donde = f"consola {ancho}×{alto}"
    await p.goto(url + "/consola?id=m")
    await p.wait_for_selector("#pantalla canvas")
    await p.wait_for_function("document.getElementById('estado').textContent === 'Conectado'")
    for girado in (False, True):
        if girado:
            await p.set_viewport_size({"width": alto, "height": ancho})
            await p.wait_for_timeout(400)
            donde = f"consola {alto}×{ancho}"
        w, h = await p.evaluate("[innerWidth, innerHeight]")
        ver(await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), donde + ": se sale a lo ancho")
        await dedos(p, ".barra button, .barra .boton", donde)
        for b in await p.evaluate("[...document.querySelectorAll('.barra button, .barra .boton')].filter((e) => e.checkVisibility()).map((e) => { const c = e.getBoundingClientRect(); return [e.id, c.left, c.right, c.top, c.bottom]; })"):
            ver(b[1] >= -1 and b[2] <= w + 1 and b[3] >= -1 and b[4] <= h, f"{donde}: «{b[0]}» queda fuera {b[1:]}")
        x = await caja(p, "#pantalla canvas")
        ver(x[4] > w * 0.6 or x[5] > h * 0.4, f"{donde}: el escritorio se ve en {x[4]:.0f}×{x[5]:.0f}")
        await p.screenshot(path=str(FOTOS / f"consola-{w}x{h}.png"))
        # Teclado: se abre, el campo coge el foco y lo escrito llega al escritorio.
        await p.tap("#teclado")
        ver(await p.evaluate("document.activeElement.id") == "tactil", donde + ": el teclado no abre el del teléfono")
        antes = await p.evaluate("__teclas")
        await p.keyboard.type("hola")
        await p.wait_for_timeout(200)
        ver(await p.evaluate("__teclas") - antes >= 8, donde + ": lo escrito no llega")
        await dedos(p, "#teclas button", donde + " teclas")
        sale = int(h * 0.55)        # lo que deja libre el teclado del teléfono
        await p.evaluate("(h) => visualViewport.saca(h)", sale)
        await p.wait_for_timeout(300)
        t = await caja(p, "#teclas")
        x = await caja(p, "#pantalla")
        ver(t[3] <= sale + 1, f"{donde}: las teclas quedan bajo el teclado del teléfono ({t[3]:.0f} de {sale})")
        ver(x[5] >= 60, f"{donde}: con el teclado fuera el escritorio queda en {x[5]:.0f} px")
        await p.screenshot(path=str(FOTOS / f"teclado-{w}x{h}.png"))
        await p.evaluate("visualViewport.saca(0)")
        await p.tap("#teclado")
        # Los paneles caben y se cierran.
        for boton, panel in (("#portapapeles", "#panel"), ("#opciones", "#ajustes")):
            if await p.locator(boton).is_visible():
                await p.tap(boton)
                k = await caja(p, panel)
                ver(k[0] >= -1 and k[2] <= w + 1 and (k[3] <= h + 1 or await p.evaluate("(s) => /auto|scroll/.test(getComputedStyle(document.querySelector(s)).overflowY)", panel)), f"{donde}: el panel {panel} no cabe {k[:4]}")
                await p.tap(boton)
                ver(not await p.locator(panel).is_visible(), f"{donde}: el panel {panel} no se cierra")
    # Volver de minimizar: el teléfono ha cortado la conexión y la consola la rehace sola.
    await p.evaluate("__ws.readyState = 3; __ws.onclose({ code: 1006, wasClean: false, reason: '' })")
    await p.wait_for_function("document.getElementById('estado').textContent !== 'Conectado'")
    await p.wait_for_function("document.getElementById('estado').textContent === 'Conectado'", timeout=20000)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho, alto in ((390, 844), (360, 640)):
                await portal(nav, url, sesiones, ancho, alto)
                await consola(nav, url, sesiones, ancho, alto)
            await nav.close()
    for x in FALLOS:
        print(x)
    assert not FALLOS, f"{len(FALLOS)} fallos"
    print("Móvil: bien")


asyncio.run(main())
