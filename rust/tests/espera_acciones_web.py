"""Señal, clic repetido y reintento con respuestas lentas en tres acciones."""
import asyncio
import os
from atrasados_web import sin_entrega
from solo_base import portales, rust
from playwright.async_api import async_playwright


def preparar(a):
    sin_entrega(a)
    a.hacer("INSERT INTO despliegue_para VALUES('d','grupo','general/A')")
    a.hacer("DELETE FROM escritorios WHERE id='limpio'")


async def main():
    fallos = []
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get('NAV'))
            for nombre, ruta in [('Crear', '/api/reparto/previa'), ('Pasar a la nueva', '/atrasados'), ('programa', '/programa')]:
                if os.environ.get('ACCION') and os.environ['ACCION'] != nombre:
                    continue
                c = await nav.new_context()
                await c.add_cookies([{'name': 'vdi_sesion', 'value': sesiones['docente'], 'url': url}])
                p = await c.new_page()
                if nombre == 'programa':
                    await c.add_init_script("localStorage.setItem('visor-3-encendido', 'programa')")
                    async def estado(r):
                        respuesta = await r.fetch()
                        d = await respuesta.json()
                        for e in d['escritorios']:
                            if e['id'] == 'encendido':
                                e.update(dueno=3, visores=['navegador', 'programa'], abre={'navegador': 'si', 'programa': 'si'})
                        await r.fulfill(response=respuesta, json=d)
                    await p.route('**/api/estado*', estado)
                await p.goto(url + '/#despliegues/d' if nombre != 'programa' else url + '/')
                if nombre == 'programa':
                    boton = p.locator('button[data-k="aencendido"]')
                else:
                    boton = p.get_by_role('button', name=nombre, exact=nombre != 'Crear').first
                await boton.wait_for()
                n = [0]
                async def tarde(r):
                    if ruta in r.request.url:
                        n[0] += 1
                        await asyncio.sleep(2)
                        await r.fulfill(status=403, content_type='application/json', body='{"error":"Prueba de error."}')
                    else:
                        await r.fallback()
                await p.route('**/api/**', tarde)
                await boton.focus()
                await boton.click()
                foco = await boton.evaluate('(e) => document.activeElement === e')
                await boton.click(force=True)
                await p.wait_for_timeout(900)
                if not await p.get_by_text('Un momento…', exact=True).is_visible():
                    fallos.append(nombre)
                    await c.close()
                    continue
                assert n[0] == 1, (nombre, n)
                assert foco and await boton.evaluate('(e) => document.activeElement === e'), nombre
                await p.get_by_text('Prueba de error.', exact=True).wait_for()
                await p.wait_for_timeout(500)
                await boton.focus()
                await boton.press('Enter')
                await p.wait_for_timeout(3000)
                assert n[0] == 2, (nombre, n)
                await c.close()
            await nav.close()
    assert not fallos, f'Sin señal: {fallos}'
    print('Espera de acciones: bien')

asyncio.run(main())
