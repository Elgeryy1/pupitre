"""Varios servidores en un navegador de verdad, con dos nodos simulados (los de segundo_nodo_solo.py). No entra en
«cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/nodos_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile

import aiohttp
from segundo_nodo_solo import Nodo, Portal, estado_de, poner_plantilla, preparar, queda
from solo_base import portales, rust
from accesibilidad_web import CONTRASTE, DESBORDE, ENFOCADO, FALLOS, sin_nombre
from playwright.async_api import async_playwright, expect

# solo_base quita estas variables al cargarse: la web es la de este árbol.
os.environ["PUPITRE_WEB"] = str(Path(__file__).resolve().parents[2] / "web")
FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-nodos")
ERRORES = []
# Lo que allí no se hace y por eso no se ofrece.
NO_SE_OFRECE = ("Guardar como plantilla", "Publicar en la plantilla", "Hora punta", "Redes", "Recursos reservables", "Formas de abrirlo", "Enlace directo", "Ver mi web")


async def abrir_pagina(navegador, url, sesion, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce", bypass_csp=True)
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.set_default_timeout(20000)
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # El navegador apunta cada respuesta negada; las que se provocan aquí a propósito son 409.
    p.on("console", lambda m: m.type == "error" and "409" not in m.text and ERRORES.append(m.text))
    return c, p


async def mirar(p, donde):
    """Lo mismo que accesibilidad_web: nada se sale, contraste y todo control con nombre."""
    for que, guion in (("desborde", DESBORDE), ("contraste", CONTRASTE)):
        r = await p.evaluate(guion)
        assert not r, (que, donde, r)
    antes = len(FALLOS)
    await sin_nombre(p, await p.context.new_cdp_session(p), donde)
    assert len(FALLOS) == antes, FALLOS
    await p.screenshot(path=str(FOTOS / f"{donde}.png"))


async def enfocado(p):
    x = await p.evaluate(ENFOCADO)
    assert x and x["marca"] and x["visible"], x
    return x["que"]


async def menu(p, i):
    """Las opciones del menú de un escritorio."""
    tarjeta = p.locator(f"article[data-id='{i}']")
    await tarjeta.get_by_label("Más opciones").click()
    lista = tarjeta.locator("details.menu:not(.otras) > div button")
    await lista.first.wait_for()
    textos = [t.strip() for t in await lista.all_inner_texts()]
    await p.keyboard.press("Escape")
    return textos


async def vuelta(navegador, url, sesiones, p_api, uno, dos, ancho):
    c, p = await abrir_pagina(navegador, url, sesiones["admin"], ancho)
    d = p.get_by_role("dialog")
    await p.goto(url + "/#servidor")
    caja = p.locator("section.nodos")
    await caja.get_by_text("No hay ninguno: todos los escritorios van en este equipo.").wait_for()

    # Añadir, ver la huella y confirmarlo.
    ids = {}
    for nodo in (uno, dos):
        await caja.get_by_role("button", name="Añadir servidor").click()
        await d.get_by_label("Nombre").fill(nodo.nombre)
        await d.get_by_label("Dirección").fill(nodo.direccion)
        if nodo is uno:
            await mirar(p, f"anadir-{ancho}")
        await d.get_by_role("button", name="Añadir", exact=True).click()
        fila = caja.locator("li").filter(has=p.locator("strong", has_text=nodo.nombre))
        await fila.get_by_text("Falta confirmarlo").wait_for()
        ids[nodo.nombre] = (await p_api.nodos())[nodo.nombre]["id"]
        huella = (await p_api.nodos())[nodo.nombre]["huella"]
        await fila.get_by_role("button", name=f"Confirmar {nodo.nombre}").click()
        await d.get_by_text(huella).wait_for()
        if nodo is uno:
            await mirar(p, f"huella-{ancho}")
        await d.get_by_role("button", name="Es la misma, confirmar").click()
        await fila.get_by_text("Conectado", exact=True).wait_for()
    fila = caja.locator("li").filter(has=p.locator("strong", has_text="uno"))

    await fila.get_by_role("button", name="Probar conexión con uno").click()
    await p.get_by_text("«uno» responde.").first.wait_for()

    # Con el teclado: se abre, se sale con Escape y el foco vuelve a quien lo abrió, aunque la lista se repinte.
    boton = fila.get_by_role("button", name="Cambiar uno")
    await boton.focus()
    await p.keyboard.press("Enter")
    await d.get_by_label("En mantenimiento").wait_for()
    await p.keyboard.press("Escape")
    await expect(d).to_have_count(0)
    await expect(boton).to_be_focused()
    await p.keyboard.press("Shift+Tab")
    await p.keyboard.press("Tab")
    assert "Cambiar" in await enfocado(p)

    # Mantenimiento, ida y vuelta.
    for marcar, texto in ((True, "En mantenimiento"), (False, "Conectado")):
        await fila.get_by_role("button", name="Cambiar uno").click()
        await d.get_by_label("En mantenimiento").set_checked(marcar)
        if marcar:
            await mirar(p, f"cambiar-{ancho}")
        await d.get_by_role("button", name="Guardar").click()
        await fila.locator(".chapa", has_text=texto).wait_for()
    await mirar(p, f"servidores-{ancho}")
    # El foco sigue en su sitio cuando la lista se pone al día sola.
    await fila.get_by_role("button", name="Cambiar uno").focus()
    await p.wait_for_timeout(9000)
    await expect(fila.get_by_role("button", name="Cambiar uno")).to_be_focused()

    # Crear eligiendo servidor, con el aviso de los almacenes. Con teclado y etiquetas.
    await p.goto(url + "/#escritorios")
    await p.get_by_role("button", name="Nuevo escritorio").click()
    await d.get_by_label("Nombre").fill("Elegido en dos")
    await d.locator("label.ficha-elige").filter(has_text="Debian").first.click()
    await d.locator("label.casilla", has_text="Iniciarlo al terminar").click()
    await d.locator("summary", has_text="Opciones avanzadas").click()
    campo = d.get_by_label("Servidor")
    await expect(campo).to_have_accessible_description("En otro servidor el disco se guarda allí, no en el almacén elegido.")
    await campo.select_option(str(ids["dos"]))
    await campo.scroll_into_view_if_needed()
    await mirar(p, f"crear-{ancho}")
    await d.get_by_role("button", name="Crear escritorio").click()
    await expect(d).to_have_count(0)
    nuevo = p_api.sql("SELECT id FROM escritorios WHERE nombre='Elegido en dos'")[0][0]
    assert p_api.fila(nuevo)["nodo"] == ids["dos"], p_api.fila(nuevo)
    await queda(p_api, nuevo, "apagado")

    # Uno aquí y dos allí, uno de ellos de un alumno, en marcha.
    alumno = p_api.sql("SELECT id FROM personas WHERE usuario='alumno'")[0][0]
    aqui = await p_api.crear("Propio aqui", nodo=0, encender=True)
    alli = await p_api.crear("Propio alli", nodo=ids["uno"], encender=True)
    suyo = await p_api.crear("De alumno", nodo=ids["uno"], encender=True, dueno=alumno)
    for i in (aqui, alli, suyo):
        await queda(p_api, i, "listo")
    await p.reload()
    normal, remoto = await menu(p, aqui), await menu(p, alli)
    assert "Restaurar" in normal and "Puntos de recuperación" in normal, normal
    assert not [x for x in remoto if x.startswith(NO_SE_OFRECE)], remoto
    assert {"Restaurar", "Puntos de recuperación", "Suspender"} <= set(remoto), remoto
    assert "Eliminar" in remoto and "Forzar parada" in remoto, remoto
    await p.locator(f"article[data-id='{alli}']").get_by_role("button", name="Información").click()
    await d.get_by_text("Plantilla").first.wait_for()
    await p.wait_for_timeout(500)
    await expect(d.get_by_role("button", name="Puntos de recuperación")).to_have_count(1)
    await expect(d.get_by_text("Cuidar el disco")).to_have_count(0)
    await p.keyboard.press("Escape")
    # «Editar»: lo que allí no se puede no se ofrece, y se dice.
    tarjeta = p.locator(f"article[data-id='{alli}']")
    await tarjeta.get_by_label("Más opciones").click()
    await tarjeta.get_by_role("button", name="Editar").click()
    e = p.get_by_role("dialog", name="Editar escritorio")
    await expect(e.get_by_text("no se pueden conectar CD")).to_have_count(1)
    await expect(e.get_by_label("Conectar un medio")).to_have_count(0)
    await expect(e.get_by_label("Añadir un segundo disco, en GB")).to_have_count(0)
    await expect(e.get_by_label("Arranca desde")).to_have_count(0)
    await expect(e.get_by_label("Conexión de los discos")).to_have_count(1)
    await p.keyboard.press("Escape")

    # El alumnado: su escritorio, sin nada de servidores.
    ca, a = await abrir_pagina(navegador, url, sesiones["alumno"], ancho)
    await a.goto(url + "/#escritorios")
    tarjeta = a.locator(f"article[data-id='{suyo}']")
    await tarjeta.wait_for()
    visto = await menu(a, suyo)
    assert not [x for x in visto if x.startswith(NO_SE_OFRECE)], visto
    assert "servidor" not in (await a.inner_text("body")).lower()
    await a.get_by_role("button", name="Nuevo escritorio").click()
    await a.get_by_role("dialog").locator("summary", has_text="Opciones avanzadas").click()
    await expect(a.get_by_role("dialog").get_by_label("Servidor")).to_have_count(0)
    await a.keyboard.press("Escape")
    await a.goto(url + "/#servidor")
    await expect(a.locator("section.nodos")).to_have_count(0)
    await a.goto(url + "/#escritorios")

    # Un servidor se cae y vuelve.
    await p.goto(url + "/#servidor")
    uno.poner("caido")
    await fila.get_by_text("Sin conexión").wait_for(timeout=60000)
    await mirar(p, f"caido-{ancho}")
    await tarjeta.get_by_text("no contesta").wait_for(timeout=40000)
    await a.screenshot(path=str(FOTOS / f"alumno-caido-{ancho}.png"))
    await tarjeta.get_by_role("button", name="Parar").click()
    await a.get_by_text("El servidor de este escritorio no contesta. Sigue como estaba.").nth(1).wait_for()
    assert p_api.fila(suyo)["estado"] == "listo"
    uno.quitar("caido")
    await fila.locator(".chapa", has_text="Conectado").wait_for(timeout=60000)
    await expect(tarjeta.get_by_text("no contesta")).to_have_count(0, timeout=40000)
    await ca.close()

    # Con escritorios no se deja quitar; sin ellos, sí.
    quitar = fila.get_by_role("button", name="Quitar uno")
    await expect(quitar).to_be_disabled()
    await expect(quitar).to_have_attribute("title", "Antes hay que eliminar sus escritorios")
    tres = Nodo(uno.c.parent, f"tres{ancho}", 8000)
    await caja.get_by_role("button", name="Añadir servidor").click()
    await d.get_by_label("Nombre").fill("tres")
    await d.get_by_label("Dirección").fill(tres.direccion)
    await d.get_by_role("button", name="Añadir", exact=True).click()
    otra = caja.locator("li").filter(has=p.locator("strong", has_text="tres"))
    await otra.get_by_role("button", name="Quitar tres").click()
    await d.get_by_role("button", name="Quitar", exact=True).click()
    await expect(otra).to_have_count(0)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    os.environ.update(VDI_RAM_MAX="8192", VDI_PRUEBA_COMPARTIDA="1", VDI_PRUEBA_SIN_MONTAR="1")
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV") or None, args=["--no-sandbox"])
        for ancho in (1280, 390):
            almacen = Path(tempfile.mkdtemp(dir="/var/tmp"))
            os.environ["VDI_ALMACENES"] = f"Grande={almacen}"
            try:
                async with portales(preparar) as (_, _, datos, sesiones):
                    uno, dos = Nodo(datos.parent, "uno", 40000), Nodo(datos.parent, "dos", 30000)
                    poner_plantilla(datos)
                    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, rust(datos) as url:
                        await vuelta(navegador, url, sesiones, Portal(cliente, url, datos, sesiones), uno, dos, ancho)
            finally:
                shutil.rmtree(almacen, ignore_errors=True)
            assert not ERRORES, ERRORES
            print(f"nodos_web a {ancho}: bien", flush=True)
        await navegador.close()


if __name__ == "__main__":
    asyncio.run(main())
