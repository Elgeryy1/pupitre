"""Borrar un despliegue y recuperarlo desde la Papelera en un navegador de verdad, contra el portal en Rust con el motor simulado.
No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/despliegues_borrados_web.py target/debug/pupitre
"""
import asyncio
import os
from pathlib import Path

from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-despliegues-borrados")
ERRORES = []


def preparar(a):
    for usuario, nombre in (("alumna2", "Berta Ruiz"), ("alumna3", "Carla Soto")):
        a.crear_persona(usuario, nombre, "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")


async def pedir(p, ruta, metodo="GET", cuerpo=None):
    return await p.evaluate("""async ([r, m, c]) => { const x = await fetch('/api/' + r, { method: m, headers: c ? { 'Content-Type': 'application/json' } : {}, body: c ? JSON.stringify(c) : undefined });
        return [x.status, await x.json()]; }""", [ruta, metodo, cuerpo])


async def hasta(f, segundos=30):
    for _ in range(segundos * 10):
        if await f():
            return
        await asyncio.sleep(.1)
    raise AssertionError("No llega a pasar.")


async def foto(p, nombre, ancho):
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)


async def eliminar(p, url, d, ancho):
    await p.goto(f"{url}/#despliegues/{d}")
    await p.locator("h1", has_text="Redes de primero").wait_for()
    await p.locator(".util details.menu summary").first.click()
    await p.get_by_role("button", name="Eliminar el despliegue").click()
    aviso = p.locator("dialog[open]")
    await aviso.wait_for()
    texto = await aviso.inner_text()
    assert "recuperar entero" in texto and "Las reservas" in texto and "1 semana" in texto, texto
    await foto(p, "eliminar", ancho)
    await aviso.get_by_role("button", name="Eliminar todo").click()
    await hasta(lambda: enteros(p))
    await p.goto(f"{url}/#papelera")
    await p.locator(".borrado").wait_for()


async def enteros(p):
    estado = (await pedir(p, "estado"))[1]
    return not estado["despliegues"] and len((await pedir(p, "despliegues-borrados"))[1]) == 1


async def en_navegador(navegador, url, sesiones, ancho):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
    await p.goto(url)
    await p.wait_for_selector("h1")
    for x in (await pedir(p, "despliegues-borrados"))[1]:
        await pedir(p, "despliegues-borrados/" + x["id"], "DELETE")
    for x in (await pedir(p, "estado"))[1]["despliegues"]:
        await pedir(p, "despliegues/" + x["id"], "DELETE")
    await hasta(lambda: vacio(p))
    pieza = {"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}
    estado, r = await pedir(p, "despliegues", "POST", {"nombre": "Redes de primero", "detalle": "", "para": [{"con": "grupo", "valor": "general/A"}],
                            "piezas": [{**pieza, "nombre": "Servidor"}, {**pieza, "nombre": "Cliente"}]})
    assert estado == 201 and r["hechos"] == 6, r
    d = r["id"]

    await eliminar(p, url, d, ancho)
    assert await p.locator(".borrado").count() == 1 and await p.locator("main table").count() == 0, "los escritorios van dentro"
    await foto(p, "papelera", ancho)
    await p.locator(".borrado").get_by_role("button", name="Recuperar").click()
    aviso = p.locator("dialog[open]")
    assert "Vuelven 6 escritorios." in await aviso.inner_text()
    await foto(p, "recuperar", ancho)
    await aviso.get_by_role("button", name="Recuperar").click()
    await p.locator(".borrado").wait_for(state="detached")
    assert [x["id"] for x in (await pedir(p, "estado"))[1]["despliegues"]] == [d]

    # Con uno ya vaciado de la papelera se dice antes.
    await eliminar(p, url, d, ancho)
    fila = (await pedir(p, "despliegues-borrados"))[1][0]["papelera"][0]
    assert (await pedir(p, f"papelera/{fila}", "DELETE"))[0] == 200

    async def cinco():
        return len((await pedir(p, "despliegues-borrados"))[1][0]["papelera"]) == 5
    await hasta(cinco)
    await p.reload()
    await p.locator(".borrado").get_by_role("button", name="Recuperar").click()
    texto = await p.locator("dialog[open]").inner_text()
    assert "Vuelven 5 escritorios, 1 no." in texto and ("Ya se borró" in texto or "Se está borrando" in texto), texto
    await foto(p, "recuperar-parcial", ancho)
    await p.locator("dialog[open]").get_by_role("button", name="Cancelar").click()
    await p.locator(".borrado").get_by_role("button", name="Borrar del todo").click()
    await p.locator("dialog[open]").get_by_role("button", name="Borrar del todo").click()
    await p.locator(".borrado").wait_for(state="detached")
    await c.close()


async def vacio(p):
    return not (await pedir(p, "estado"))[1]["despliegues"]


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones):
        async with rust(datos) as url, async_playwright() as pw:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho in (1280, 390):
                await en_navegador(navegador, url, sesiones, ancho)
            await navegador.close()
    assert not ERRORES, ERRORES
    print("despliegues borrados en el navegador: bien")


asyncio.run(main())
