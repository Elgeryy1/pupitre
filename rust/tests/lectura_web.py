"""Con la red lenta, lo que solo lee y después abre algo dice que va en camino, tarda un viaje y no dos, y nunca se abre encima de otra cosa.

    python3 rust/tests/lectura_web.py rust/target/debug/pupitre
"""
import asyncio
import os
import time

from accesibilidad_web import preparar
from aula_filtros_web import FALSA
from solo_base import portales, rust
from playwright.async_api import async_playwright

LENTO = 2
FALLOS = []
ESTADO = """() => { const s = [...document.querySelectorAll('#avisos div')].find((e) => e.textContent === 'Un momento…');
  return { senal: !!s, anunciada: !!s?.closest('[role=status]'), dialogos: [...document.querySelectorAll('dialog[open] h2')].map((e) => e.textContent),
    errores: document.querySelector('#avisos .mal')?.textContent || '', foco: document.activeElement.outerHTML.slice(0, 80),
    apuntada: (sessionStorage.getItem('avisos') || '').includes('Un momento') }; }"""


def ver(vale, que):
    if not vale:
        FALLOS.append(que)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))

            async def pide(que, falla=False):
                c = await nav.new_context(viewport={"width": 1280, "height": 800}, bypass_csp=True)
                await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
                await c.add_init_script(FALSA)
                p = await c.new_page()
                p.set_default_timeout(15000)
                p.on("pageerror", lambda x: ver(False, f"error de JavaScript: {x}"))
                await p.goto(url + "/")
                await p.wait_for_selector("button.toca")
                await p.wait_for_timeout(1000)

                async def tarde(r):
                    await asyncio.sleep(LENTO)
                    if falla and "/api/visores/" in r.request.url:
                        await r.fulfill(status=403, content_type="application/json", body='{"error": "Ya no puedes."}')
                    else:
                        await r.fallback()
                await p.route("**/api/**", tarde)
                await p.locator("article details.menu summary[aria-label='Más opciones']").first.click()
                await p.locator("article details.menu[open]").first.get_by_role("button", name=que, exact=True).click()
                return c, p, time.monotonic()

            async def a_los(p, desde, segundos):
                await p.wait_for_timeout(max(0, int(1000 * (desde + segundos - time.monotonic()))))
                return await p.evaluate(ESTADO)

            for que in ("Formas de abrirlo", "Enlace directo"):
                c, p, t = await pide(que)
                antes = (await a_los(p, t, 0.2))["foco"]
                e = await a_los(p, t, 1.2)
                ver(e["senal"] and e["anunciada"], f"{que}: a 1,2 s no hay señal anunciada ({e})")
                ver(not e["dialogos"] and e["foco"] == antes and not e["apuntada"], f"{que}: la señal se lleva el foco o se apunta ({e})")
                e = await a_los(p, t, 3.3)
                ver(e["dialogos"] == [que], f"{que}: a los 3,3 s no está abierto ({e})")
                ver(not e["senal"], f"{que}: la señal sigue con el diálogo abierto")
                await c.close()

            c, p, t = await pide("Formas de abrirlo")
            await p.wait_for_timeout(300)
            await p.get_by_role("button", name="Nuevo escritorio").first.click()
            e = await a_los(p, t, 5)
            ver(e["dialogos"] == ["Nuevo escritorio"] and not e["senal"], f"lo que llega tarde se abre encima: {e}")
            await c.close()

            c, p, t = await pide("Formas de abrirlo")
            await p.wait_for_timeout(300)
            await p.evaluate("location.hash = '#practicas'")
            e = await a_los(p, t, 5)
            ver(not e["dialogos"] and not e["senal"], f"al cambiar de página se abre igual: {e}")
            await c.close()

            c, p, t = await pide("Formas de abrirlo", falla=True)
            e = await a_los(p, t, 3.3)
            ver("Ya no puedes." in e["errores"] and not e["senal"] and not e["dialogos"], f"con un error: {e}")
            await c.close()
            # «Nueva sesión» de timos pulsada antes de que lleguen los escenarios, y con el primer intento fallido.
            for falla in (False, True):
                c = await nav.new_context(viewport={"width": 1280, "height": 800}, bypass_csp=True)
                await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
                p = await c.new_page()
                p.set_default_timeout(15000)
                roto = [falla]

                async def escenarios(r):
                    await asyncio.sleep(LENTO)
                    if roto[0]:
                        await r.fulfill(status=503, content_type="application/json", body='{"error": "El portal está ocupado."}')
                    else:
                        await r.fallback()
                await p.route("**/api/timos/escenarios", escenarios)
                await p.goto(url + "/#timos")
                boton = p.get_by_role("button", name="Nueva sesión")
                await boton.click()
                await p.wait_for_timeout(1000 * LENTO + 1500)
                if falla:
                    e = await p.evaluate(ESTADO)
                    ver(not e["dialogos"] and "ocupado" in e["errores"], f"timos sin escenarios: {e}")
                    roto[0] = False
                    await boton.click()
                    await p.wait_for_timeout(1000 * LENTO + 1500)
                n = await p.evaluate("document.querySelector('dialog[open] select[name=escenario]')?.options.length || 0")
                ver(n > 0, f"timos{' al reintentar' if falla else ''}: el desplegable de escenarios sale con {n} opciones")
                await c.close()
            await nav.close()

    for f in FALLOS:
        print(f)
    assert not FALLOS, f"{len(FALLOS)} fallos"
    print("Lectura: bien")


if __name__ == "__main__":
    asyncio.run(main())
