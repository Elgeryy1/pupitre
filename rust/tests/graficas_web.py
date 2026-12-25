"""Las gráficas en un navegador de verdad, contra el portal en Rust con el motor simulado y un /sys de mentira.
No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/graficas_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import shutil
import tempfile

import aiohttp
from graficas_solo import Portal, preparar
from solo_base import portales, rust
import sys_falso
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-graficas")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho):
    async def pagina(rol, donde):
        c = await navegador.new_context(viewport={"width": ancho, "height": 900}, reduced_motion="reduce", timezone_id="Europe/Madrid", locale="es-ES")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
        await p.goto(url + "/" + donde)
        return p

    async def foto(p, nombre, entera=False):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=entera)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    admin = await pagina("admin", "#servidor")
    seccion = admin.locator(".graficas-c")
    await seccion.get_by_text("Las usa: solo administración.").wait_for()
    for texto in ("NVIDIA 10de:1f07", "La está usando el sistema, con el controlador «nvidia».", "Su grupo IOMMU está incompleto", "Van juntas: 0000:01:00.0, 0000:01:00.1"):
        await expect(seccion).to_contain_text(texto)
    await seccion.scroll_into_view_if_needed()
    await seccion.screenshot(path=str(FOTOS / f"servidor-graficas-{ancho}.png"))
    await foto(admin, "servidor", True)
    await seccion.get_by_role("button", name="Elegir quién").click()
    d = admin.get_by_role("dialog")
    await d.wait_for()
    await foto(admin, "compartir")
    await d.get_by_label("Docente", exact=True).check()
    await d.get_by_role("button", name="Guardar").click()
    await seccion.get_by_text("Las usa: docentes.").wait_for()
    await seccion.get_by_role("link", name="Cómo apartar una tarjeta").click()
    await admin.get_by_role("heading", name="Ceder una gráfica a un escritorio").wait_for()
    await foto(admin, "ayuda", True)
    # La línea _DEFAULT de GRUB la pisan otros archivos: la ayuda tiene que mandar a la otra.
    await admin.get_by_text("GRUB_CMDLINE_LINUX=").first.wait_for()

    p = await pagina("docente", "#")

    async def opciones(nombre):
        tarjeta = p.locator("article.tarjeta").filter(has=p.get_by_role("heading", name=nombre, exact=True))
        await tarjeta.locator("summary[aria-label='Más opciones']").first.click()

    for i in ("h1", "h2", "h3"):
        await opciones(i)
        # En esta base, a 390 px el menú queda bajo la tarjeta siguiente (lo arregla g/refresco-fino): se pulsa sin puntero.
        await p.get_by_role("button", name="Recursos reservables").dispatch_event("click")
        d = p.get_by_role("dialog")
        await d.get_by_label("Necesita gráfica").check()
        if i == "h1":
            await foto(p, "necesita")
        await d.get_by_role("button", name="Guardar").click()
        await d.wait_for(state="detached")
    await expect(p.get_by_title("Necesita una tarjeta gráfica entera").first).to_be_visible()

    async def pedir(ruta, metodo="GET"):
        return await p.evaluate("async ([r, m]) => { const x = await fetch('/api/' + r, m === 'GET' ? {} : {method: m, headers: {'Content-Type': 'application/json'}, body: '{}'}); return [x.status, await x.json()]; }", [ruta, metodo])
    assert (await pedir("escritorios/h1/encender", "POST"))[0] == 200
    assert (await pedir("escritorios/h2/encender", "POST"))[0] == 200
    await p.reload()
    await p.locator("article.tarjeta").filter(has=p.get_by_role("heading", name="h3", exact=True)).get_by_role("button", name="Iniciar", exact=True).click()
    await p.get_by_text("La gráfica la tiene un escritorio encendido sin hora de fin.").first.wait_for()
    await foto(p, "ocupada")

    await admin.goto(url + "/#servidor")
    await admin.locator(".graficas-c").get_by_text("La tiene «h1»").wait_for()
    await admin.locator(".graficas-c").screenshot(path=str(FOTOS / f"servidor-ocupadas-{ancho}.png"))

    await admin.goto(url + "/#reservas")
    await admin.get_by_label("Recurso").select_option(label="Gráfica entera")
    await admin.get_by_text("Hay 2 unidades en total.").wait_for()
    await foto(admin, "reservas")
    for i in ("h1", "h2"):
        await pedir(f"escritorios/{i}/forzar", "POST")


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    carpeta = Path(tempfile.mkdtemp(prefix="sys-web-"))
    try:
        sys_falso.montar(carpeta / "sys")
        os.environ["VDI_PRUEBA_SYS"] = str(carpeta / "sys")
        async with async_playwright() as pw:
            for ancho in (1280, 390):
                async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                    navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                    await vuelta(navegador, url, sesiones, ancho)
                    await navegador.close()
                print("bien a", ancho)
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)
    assert not ERRORES, ERRORES
    print("Gráficas en el navegador: bien")

asyncio.run(main())
