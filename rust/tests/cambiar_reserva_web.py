"""Cambiar reservas en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/cambiar_reserva_web.py target/debug/pupitre"""
import asyncio
import datetime
import os
from pathlib import Path

from cambiar_reserva_solo import preparar
from recursos import con_f, fecha, pedido
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-cambiar")
ERRORES = []
MANANA = datetime.date.today() + datetime.timedelta(1)


async def vuelta(navegador, url, sesiones, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 900}, reduced_motion="reduce", timezone_id="Europe/Madrid", locale="es-ES")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # Un cambio que no cabe contesta 409: el navegador lo anota y no es un fallo de la página.
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
    await p.goto(url + "/#reservas")

    async def foto(nombre):
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    async def pedir(ruta, metodo="GET", d=None):
        return await p.evaluate("""async ([r, m, d]) => (await fetch('/api/' + r, {method: m, headers: d ? {'Content-Type': 'application/json'} : {},
            body: d && JSON.stringify(d)})).json()""", [ruta, metodo, d])

    async def reservas():
        a = int(datetime.datetime.combine(MANANA, datetime.time()).timestamp())
        x = await pedir(f"reservas?recurso=memoria&desde={a - 86400 * 7}&hasta={a + 86400 * 14}")
        return {y["titulo"]: y for y in x["reservas"]}

    async def ahora_es(titulo, desde, hasta, dia=MANANA):
        for _ in range(100):
            y = (await reservas())[titulo]
            a, b = (datetime.datetime.fromtimestamp(y[k]) for k in ("inicio", "fin"))
            if (a.date(), f"{a:%H:%M}", f"{b:%H:%M}") == (dia, desde, hasta):
                return
            await asyncio.sleep(0.1)
        raise AssertionError((titulo, str(a), str(b), desde, hasta, dia))

    for titulo, desde, hasta, k in (("Redes", "10:00", "11:00", dict(puestos=2)), ("Muro", "13:00", "14:00", dict(puestos=16))):
        x = await pedir("reservas", "POST", pedido(titulo=titulo, fecha=str(MANANA), desde=desde, hasta=hasta, semanas=1, **k))
        assert x.get("hechas") == 1, x
    await p.reload()
    await p.get_by_label("Recurso").select_option(label="Memoria del servidor")
    estrecho = ancho < 760
    if MANANA.weekday() == 0 or estrecho:
        await p.get_by_role("button", name="Siguiente", exact=True).click()
    bloque = p.locator(".cal-reserva", has_text="Redes")
    await bloque.wait_for()
    await foto("antes")

    if not estrecho:
        # Arrastrar: una hora más tarde.
        async def arrastrar(donde, dy, dx=0):
            await p.wait_for_timeout(300)
            r = await donde.bounding_box()
            x, y = r["x"] + r["width"] / 2, r["y"] + r["height"] / 2
            await p.mouse.move(x, y)
            await p.mouse.down()
            for n in range(1, 7):
                await p.mouse.move(x + dx * n / 6, y + dy * n / 6)
            await p.mouse.up()
        await arrastrar(bloque.locator("strong"), 46)
        await ahora_es("Redes", "11:00", "12:00")
        assert await p.get_by_role("dialog").count() == 0, "arrastrar no abre la ficha"
        # Estirar por abajo: media hora más.
        await arrastrar(bloque.locator(".cal-asa"), 23)
        await ahora_es("Redes", "11:00", "12:30")
        # Encima de una que lo llena todo: se queda donde estaba y dice por qué.
        await arrastrar(bloque.locator("strong"), 46 * 2)
        aviso = p.get_by_text("La reserva sigue como estaba.")
        await aviso.wait_for()
        assert "mientras tanto" not in await aviso.inner_text(), "el bloque arrastraba la reserva de antes"
        await ahora_es("Redes", "11:00", "12:30")
        await foto("no-cabe")
        await p.get_by_role("button", name="Cerrar el aviso").click()
        # A otro día de la misma semana.
        dia = MANANA + datetime.timedelta(1 if MANANA.weekday() < 6 else -1)
        ancho_dia = (await p.locator(".cal-dia").first.bounding_box())["width"]
        await arrastrar(bloque.locator("strong"), 0, ancho_dia * (dia - MANANA).days)
        await ahora_es("Redes", "11:00", "12:30", dia)
        await bloque.wait_for()
        await arrastrar(bloque.locator("strong"), 0, ancho_dia * (MANANA - dia).days)
        await ahora_es("Redes", "11:00", "12:30")
        # Con las teclas: se ve lo que va a pasar, Esc lo deja y Intro lo guarda.
        await bloque.focus()
        for t in ("Shift+ArrowUp", "Shift+ArrowUp", "Alt+ArrowUp"):
            await p.keyboard.press(t)
        await p.get_by_text("de 10:30 a 11:45. Sin guardar.").wait_for()
        await foto("teclas")
        await ahora_es("Redes", "11:00", "12:30")
        await p.keyboard.press("Escape")
        await p.get_by_text("Sin guardar.").wait_for(state="detached")
        await bloque.focus()
        await p.keyboard.press("Shift+ArrowUp")
        await p.keyboard.press("Enter")
        await ahora_es("Redes", "10:45", "12:15")
        await p.get_by_text("Sin guardar.").wait_for(state="detached")

    # El formulario, para todo lo anterior y para el móvil.
    await bloque.click()
    await p.get_by_role("dialog", name="Redes").get_by_role("button", name="Cambiar").click()
    d = p.get_by_role("dialog", name="Cambiar la reserva")
    await d.get_by_label("Desde").fill("13:15")
    await d.get_by_label("Hasta").fill("13:45")
    await d.get_by_role("button", name="Guardar").click()
    await d.get_by_text("La reserva sigue como estaba.").wait_for()
    await foto("formulario-no-cabe")
    await d.get_by_label("Desde").fill("09:00")
    await d.get_by_label("Hasta").fill("09:45")
    await d.get_by_label("Título").fill("Redes")
    await d.get_by_label("Escritorios a la vez").fill("3")
    await d.get_by_label("Memoria de cada uno").select_option(value="2048")
    await foto("formulario")
    await d.get_by_role("button", name="Guardar").click()
    await ahora_es("Redes", "09:00", "09:45")
    assert (await reservas())["Redes"]["unidades"] == 6144

    # Reservar para un despliegue: no se pregunta cuántos ni cuánta memoria.
    await p.get_by_role("button", name="Reservar").first.click()
    d = p.get_by_role("dialog", name="Reservar")
    await d.get_by_label("Para", exact=True).select_option(label="Despliegue Redes")
    assert not await d.get_by_label("Escritorios a la vez").is_visible()
    assert not await d.get_by_label("Memoria de cada uno").is_visible()
    await d.get_by_label("Día").fill(str(MANANA))
    await d.get_by_label("Desde").fill("16:00")
    await d.get_by_label("Hasta").fill("17:00")
    await d.get_by_label("Título").fill("Todo el despliegue")
    await foto("despliegue")
    await d.get_by_role("button", name="Reservar").click()
    await ahora_es("Todo el despliegue", "16:00", "17:00")
    assert (await reservas())["Todo el despliegue"]["unidades"] == 3072
    await p.locator(".cal-reserva", has_text="Todo el despliegue").wait_for()
    await foto("despues")
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            async with portales(preparar(9), con_f()) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                await vuelta(navegador, url, sesiones, ancho)
                await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Cambiar reservas en el navegador: bien")

asyncio.run(main())
