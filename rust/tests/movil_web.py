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


def con_tamanos(falsa):
    """El servidor de mentira admite cambiar de resolución y apunta cada tamaño que le piden en __pedidos.
    Contesta como QEMU: tarda, dice «petición reenviada» (estado 4, que noVNC toma por un rechazo) y el escritorio cambia más tarde."""
    def cambia(a, b):
        nonlocal falsa
        assert falsa.count(a) == 1, a
        falsa = falsa.replace(a, b)
    cambia("function Falsa() {", """window.__pedidos = [];
  const tam = (razon, estado, w, h) => [0, 0, 0, 1, 0, razon, 0, estado, w >> 8, w & 255, h >> 8, h & 255, 255, 255, 254, 204, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, w >> 8, w & 255, h >> 8, h & 255, 0, 0, 0, 0];
  function Falsa() {
    let hay = [W, H];""")
    cambia("llega(b);\n          }", "llega(b); llega(tam(0, 0, W, H));\n          }")
    cambia("if (!largo) { buf = []; return; }", """if (k === 251) { if (buf.length < 8) return; largo = 8 + 16 * buf[6]; if (buf.length >= largo) { const w = buf[2] * 256 + buf[3], h = buf[4] * 256 + buf[5]; __pedidos.push([w, h]); setTimeout(() => { llega(tam(1, 4, ...hay)); setTimeout(() => { if (w !== hay[0] || h !== hay[1]) llega(tam(0, 0, ...(hay = [w, h]))); }, 300); }, 300); } }
          if (!largo) { buf = []; return; }""")
    return falsa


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


async def abrir(nav, url, sesion, ancho, alto, escala=1):
    c = await nav.new_context(viewport={"width": ancho, "height": alto}, screen={"width": ancho, "height": alto}, device_scale_factor=escala, is_mobile=True, has_touch=True, reduced_motion="reduce", bypass_csp=True)
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    await c.add_init_script(con_tamanos(FALSA))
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


async def tarjetas(nav, url, sesiones, ancho, alto):
    """Los huecos de la esquina de una tarjeta, donde van sus chapas y botones, no se tragan el toque de «Abrir»."""
    c, p = await abrir(nav, url, sesiones["docente"], ancho, alto)
    await p.goto(url + "/")
    await p.wait_for_selector("button.toca")
    await p.wait_for_timeout(500)
    for n in await p.evaluate("""() => [...document.querySelectorAll('button.toca')].filter((b) => { b.scrollIntoView({ block: 'center' }); const c = b.getBoundingClientRect();
        return document.elementFromPoint(c.left + c.width / 2, c.top + c.height / 2)?.className === 'esquina'; }).map((b) => b.getAttribute('aria-label'))"""):
        ver(False, f"tarjetas {ancho}: en el centro de «{n}» el toque lo coge un hueco de la esquina")
    await c.close()


# Lo que se tiene que poder tocar con avisos pendientes: el campo con el foco, el pie del diálogo y el aspa de cada aviso.
CON_AVISOS = r"""() => { const d = document.querySelector("dialog[open]"), a = document.getElementById("avisos"), mal = [];
  if (a.parentElement !== d || a.getAttribute("role") !== "status" || [...a.querySelectorAll(".mal")].some((x) => x.getAttribute("role") !== "alert")) mal.push("los avisos ya no se anuncian igual");
  const ra = a.getBoundingClientRect(), rd = d.getBoundingClientRect();
  if (ra.top < -1 || ra.bottom > rd.top + 1 && ra.top < rd.bottom - 1) mal.push(`los avisos (${Math.round(ra.top)}-${Math.round(ra.bottom)}) pisan el diálogo (${Math.round(rd.top)}-${Math.round(rd.bottom)})`);
  if (rd.bottom > innerHeight + 1) mal.push("el diálogo se sale por abajo");
  const toca = (e, que) => { e.scrollIntoView({ block: "nearest" }); const c = e.getBoundingClientRect(), x = document.elementFromPoint(c.left + c.width / 2, c.top + c.height / 2); if (!(x && e.contains(x))) mal.push("no se puede tocar " + que); };
  const campo = d.querySelector("input:not([type=checkbox]), textarea, select"); campo.focus(); toca(campo, "el campo con el foco");
  for (const b of d.querySelectorAll(".pie button")) toca(b, `«${b.textContent}»`);
  a.scrollTop = 0;
  const u = a.lastElementChild.getBoundingClientRect(), hueco = a.getBoundingClientRect();
  if (u.top < hueco.top - 1 || u.bottom > hueco.bottom + 1) mal.push("el aviso que acaba de salir no se ve entero");
  for (const b of a.querySelectorAll(".mal button")) toca(b, "el aspa de un aviso");
  return mal; }"""


async def avisos(nav, url, sesiones, ancho, alto):
    c, p = await abrir(nav, url, sesiones["docente"], ancho, alto)
    await p.goto(url + "/#practicas")
    await p.get_by_role("button", name="Nueva práctica").first.tap()
    await p.wait_for_selector("dialog[open] .pie button")
    for tema in ("light", "dark"):
        await p.emulate_media(color_scheme=tema)
        for cuantos in (1, 3):
            await p.evaluate("""async (n) => { document.querySelectorAll("#avisos .mal button").forEach((b) => b.click()); const m = await import("/web/nucleo.js");
                for (let i = 1; i <= n; i++) m.avisar(`${i}. No se ha podido guardar: el servidor no tiene sitio para otro disco. Borra algún escritorio que no uses o pide más a quien lleva el portal.`, true); }""", cuantos)
            await p.wait_for_timeout(200)
            for que in await p.evaluate(CON_AVISOS):
                ver(False, f"avisos {ancho}×{alto} {tema}, {cuantos}: {que}")
    await p.screenshot(path=str(FOTOS / f"avisos-{ancho}x{alto}.png"))
    await p.set_viewport_size({"width": 1280, "height": 800})
    await p.wait_for_timeout(300)
    ver(await p.evaluate("document.getElementById('avisos').getBoundingClientRect().top > innerHeight / 2"), "en ordenador los avisos ya no salen abajo")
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
        await p.wait_for_timeout(700)
        tamanos = await p.evaluate("__pedidos")
        ver(bool(tamanos), donde + ": el escritorio no se ajusta a la ventana")
        await p.tap("#teclado")
        await p.wait_for_timeout(700)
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
        await p.wait_for_timeout(700)
        nuevos = [x for x in (await p.evaluate("__pedidos"))[len(tamanos):] if x != tamanos[-1]]       # con medidas con decimales noVNC repite la misma
        ver(not nuevos, f"{donde}: abrir las teclas cambia la resolución, de {tamanos[-1:]} a {nuevos}")
        # Los paneles caben y se cierran.
        for boton, panel in (("#portapapeles", "#panel"), ("#opciones", "#ajustes")):
            if await p.locator(boton).is_visible():
                await p.tap(boton)
                k = await caja(p, panel)
                ver(k[0] >= -1 and k[2] <= w + 1 and (k[3] <= h + 1 or await p.evaluate("(s) => /auto|scroll/.test(getComputedStyle(document.querySelector(s)).overflowY)", panel)), f"{donde}: el panel {panel} no cabe {k[:4]}")
                await p.tap(boton)
                ver(not await p.locator(panel).is_visible(), f"{donde}: el panel {panel} no se cierra")
    # Girar con las teclas fuera sí cambia la resolución, a la misma que sin ellas.
    await p.set_viewport_size({"width": ancho, "height": alto})
    await p.wait_for_timeout(700)
    recto = (await p.evaluate("__pedidos"))[-1]
    await p.tap("#teclado")
    await p.set_viewport_size({"width": alto, "height": ancho})
    await p.wait_for_timeout(900)
    girado_abierto = (await p.evaluate("__pedidos"))[-1]
    ver(girado_abierto != recto and girado_abierto[0] > girado_abierto[1], f"{donde}: al girar con las teclas fuera la resolución queda en {girado_abierto}")
    n = len(await p.evaluate("__pedidos"))
    await p.tap("#teclado")
    await p.wait_for_timeout(700)
    cerrado = (await p.evaluate("__pedidos"))[n:]
    ver(not cerrado or cerrado[-1] == girado_abierto, f"{donde}: al cerrar las teclas tras girar pasa de {girado_abierto} a {cerrado}")
    await giro_seguido(nav, url, sesiones, ancho, alto)
    # Volver de minimizar: el teléfono ha cortado la conexión y la consola la rehace sola.
    await p.evaluate("__ws.readyState = 3; __ws.onclose({ code: 1006, wasClean: false, reason: '' })")
    await p.wait_for_function("document.getElementById('estado').textContent !== 'Conectado'")
    await p.wait_for_function("document.getElementById('estado').textContent === 'Conectado'", timeout=20000)
    await c.close()


async def giro_seguido(nav, url, sesiones, ancho, alto):
    """La secuencia de la prueba real: cerrar las teclas y girar sin esperar a que el servidor conteste. Con la densidad de un
    teléfono las medidas tienen decimales y al cerrar las teclas noVNC pide un tamaño."""
    c, p = await abrir(nav, url, sesiones["docente"], ancho, alto, 3)
    await p.goto(url + "/consola?id=m")
    await p.wait_for_function("document.getElementById('estado').textContent === 'Conectado'")
    lienzo = "(() => { const c = document.querySelector('#pantalla canvas'); return [c.width, c.height]; })()"
    await p.wait_for_timeout(1500)
    await p.tap("#teclado")
    await p.keyboard.type("hola")
    await p.evaluate("(h) => visualViewport.saca(h)", int(alto * 0.55))
    await p.wait_for_timeout(700)
    await p.evaluate("visualViewport.saca(0)")
    await p.tap("#teclado")
    await p.set_viewport_size({"width": alto, "height": ancho})
    await p.wait_for_timeout(2500)
    w, h = await p.evaluate(lienzo)
    ver(w > h, f"consola {ancho}×{alto}: al cerrar las teclas y girar enseguida el escritorio queda en {w}×{h}; pedidos {(await p.evaluate('__pedidos'))[-3:]}")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho, alto in ((390, 844), (360, 640)):
                await portal(nav, url, sesiones, ancho, alto)
                await consola(nav, url, sesiones, ancho, alto)
                await tarjetas(nav, url, sesiones, ancho, alto)
                await avisos(nav, url, sesiones, ancho, alto)
            await nav.close()
    for x in FALLOS:
        print(x)
    assert not FALLOS, f"{len(FALLOS)} fallos"
    print("Móvil: bien")


asyncio.run(main())
