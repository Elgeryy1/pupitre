"""«¿Cabe la clase de mañana?» en el navegador, contra el portal de Rust, en ordenador y a 390 px. Necesita Playwright y Chromium:
  NAV=…/chrome OUT=/carpeta/capturas python rust/tests/cabe_web.py rust/target/debug/pupitre"""
import asyncio
from datetime import date, timedelta
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aiohttp
from playwright.async_api import async_playwright
import cabe_solo as t
from solo_base import portales, rust

OUT = Path(os.environ.get("OUT") or "target/fotos-cabe")
OUT.mkdir(parents=True, exist_ok=True)
ERRORES = []


async def pagina(nav, url, sesion, ancho=1280, alto=900):
    c = await nav.new_context(viewport={"width": ancho, "height": alto}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text + " " + str(m.location.get("url"))))
    await p.goto(url + "/#reservas")
    return c, p


async def ancho_bien(p):
    ancho, ventana = await p.evaluate("[document.documentElement.scrollWidth,innerWidth]")
    assert ancho <= ventana, (ancho, ventana)


async def main():
    async with aiohttp.ClientSession() as cliente, portales(t.base) as (_, _, datos, sesiones), async_playwright() as pw:
        sesiones = {**sesiones, **t.SESIONES}
        async with rust(datos) as url:
            b = t.Banco(cliente, url, datos, sesiones)
            b.reserva("general/A", 10 * t.GB, "10:00", "11:00", de="docente", titulo="Redes")
            b.horario("general/B", "10:00", "11:00", nombre="Mañanas de B")
            b.horario("otra/Secreto", "12:00", "13:00", de="jefa", nombre="Secreto")
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho in (1280, 390):
                c, p = await pagina(nav, url, sesiones["admin"], ancho)
                await p.get_by_text("Mañana a las 10:00 no caben A y B: faltan 6 GB.").wait_for()
                await p.get_by_text("Ver por horas (2 tramos)").click()
                await p.get_by_text("Secreto (Otra)").wait_for()
                await ancho_bien(p)
                await p.screenshot(path=OUT / f"1-admin-{ancho}.png", full_page=True)
                # Otro día, elegido en el campo; sigue abierto el detalle tras repintar
                await p.locator("[data-k=cabe-dia]").fill(str(date.today() + timedelta(3)))
                await p.locator(".cabe-resumen", has_text="cabe todo").wait_for()
                assert await p.locator(".cabe h2").inner_text() == "¿Cabe la clase?"
                await c.close()

                c, p = await pagina(nav, url, sesiones["docente"], ancho)
                await p.get_by_text("Mañana a las 10:00 no caben A y otra clase: faltan 6 GB.").wait_for()
                await p.get_by_text("Ver por horas").click()
                texto = await p.inner_text(".cabe")
                assert "Tuya" in texto and "Otra clase" in texto and "Secreto" not in texto and "B (" not in texto, texto
                await ancho_bien(p)
                await p.screenshot(path=OUT / f"2-docente-{ancho}.png", full_page=True)
                await c.close()

            # Al alumnado no le sale, ni aunque lo pida
            c, p = await pagina(nav, url, sesiones["alumno"])
            await p.wait_for_selector("main h1")
            await p.wait_for_timeout(1000)
            assert await p.locator(".cabe").count() == 0
            assert await p.evaluate("async()=>(await fetch('/api/reservas/cabe')).status") == 403
            await c.close()
            ERRORES[:] = [x for x in ERRORES if "/api/reservas/cabe" not in x]
            await nav.close()
    assert not ERRORES, ERRORES
    print("¿Cabe la clase? en el navegador: bien")

asyncio.run(main())
