"""Lo que se ve con el programa de los escritorios caído, cuando algo se ha dejado de intentar y según dónde estén las copias.
En un navegador de verdad, con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/avisos_motor_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import tempfile

from papelera import preparar
from solo_base import portales, rust
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-avisos-motor")
ERRORES = []
AGOTADO = "No se ha podido {}: al intentarlo, el programa que mueve los escritorios deja de contestar. No se repetirá solo. Avisa a quien administra el servidor."
SIN_MOTOR = "El programa que mueve los escritorios no contesta."
NOTAS = {
    "mismo": "Las copias están en el mismo disco que los escritorios",
    "otro": "Las copias se guardan en otro disco de este mismo equipo",
    "red": "Las copias se guardan en otro equipo (nas)",
    "desconocido": "No se ha podido saber en qué disco está",
    "memoria": "está en la memoria del servidor",
}


def inicio(a):
    preparar(a)  # «e» y «f» son del alumnado; «g», de otra persona
    for i, nombre in (("e", "Práctica de Redes"), ("f", "Ofimática"), ("g", "Diseño")):
        a.hacer("UPDATE escritorios SET nombre=?,dueno=4,creador=4 WHERE id=?", nombre, i)
    # Lo que se ha dejado de intentar: necesita un libvirt que solo se caiga con esa orden, así que se deja ya así.
    for i, verbo in (("f", "eliminar"), ("g", "preparar")):
        a.hacer("UPDATE escritorios SET estado='error',aviso=? WHERE id=?", AGOTADO.format(verbo), i)


def trabajos():
    """El motor simulado no tiene cola: la lista se le da hecha, con los textos que manda el servidor."""
    filas = [("Eliminar", "Ofimática", "fallo", AGOTADO.format("eliminar")), ("Crear", "Diseño", "fallo", AGOTADO.format("preparar")),
             ("Iniciar", "Práctica de Redes", "fallo", SIN_MOTOR + " Vuelve a intentarlo dentro de un momento.")]
    return {"ahora": 2000000000, "trabajos": [{"id": n, "que": q, "nombre": e, "dueno_nombre": "A", "mio": True, "estado": s, "texto": t,
            "puesto": None, "creado": 1999999900, "empezado": 1999999930, "fin": 1999999990, "cancelar": False,
            "reintentar": q == "Iniciar", "porque": ""} for n, (q, e, s, t) in enumerate(filas, 1)]}


async def vuelta(navegador, url, sesiones, caido, ancho, tema):
    async def pagina(rol, ruta=""):
        c = await navegador.new_context(viewport={"width": ancho, "height": 844}, reduced_motion="reduce", has_touch=ancho < 500)
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
        await c.add_init_script(f"localStorage.setItem('tema', '{tema}')")
        p = await c.new_page()
        p.on("pageerror", lambda x: ERRORES.append(str(x)))
        await p.goto(url + "/" + ruta)
        return c, p

    async def foto(p, nombre):
        await p.wait_for_timeout(200)
        await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}-{tema}.png"), full_page=True)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("[...document.querySelectorAll('dialog[open]')].every(d => d.scrollWidth <= d.clientWidth + 1)"), ("se sale el diálogo", nombre, ancho)
        assert await p.evaluate("[...document.querySelectorAll('.nota, td .tenue')].every(n => n.scrollWidth <= n.clientWidth + 1)"), ("un aviso cortado", nombre, ancho)

    c, p = await pagina("alumno")
    redes = p.locator("article", has_text="Práctica de Redes")
    await redes.wait_for()
    caido.touch()
    await redes.get_by_role("button", name="Iniciar", exact=True).click()
    await expect(p.get_by_text(SIN_MOTOR).first).to_be_visible(timeout=20000)
    await foto(p, "tarjeta-caido")
    for nombre in ("Ofimática", "Diseño"):
        await expect(p.locator("article", has_text=nombre)).to_contain_text("No se repetirá solo")
    # De «Error» se puede salir: el menú ofrece eliminar y se puede cerrar sin hacer nada.
    ofi = p.locator("article", has_text="Ofimática")
    await ofi.get_by_role("button", name="Más opciones").or_(ofi.locator("summary[aria-label='Más opciones']")).first.click()
    await expect(ofi.get_by_role("button", name="Eliminar")).to_be_visible()
    await foto(p, "tarjeta-menu")
    await ofi.get_by_role("button", name="Eliminar").click()
    await p.get_by_role("dialog").get_by_role("button", name="Cancelar").click()
    await expect(p.get_by_role("dialog")).to_have_count(0)
    await p.route("**/api/trabajos", lambda ruta: ruta.fulfill(json=trabajos()))
    await p.goto(url + "/#trabajos")
    await expect(p.get_by_text("No se repetirá solo").first).to_be_visible()
    await foto(p, "trabajos")
    caja = await p.get_by_role("button", name="Reintentar").bounding_box()
    assert caja["x"] >= 0 and caja["x"] + caja["width"] <= ancho, ("«Reintentar» queda fuera", ancho, caja)
    await p.get_by_role("link", name="Escritorios").first.click() if ancho >= 500 else await p.go_back()
    await redes.wait_for()
    caido.unlink()
    await p.goto(url + "/")
    await redes.wait_for()
    # Con el programa de vuelta, «Iniciar» sirve y el aviso se va.
    await redes.get_by_role("button", name="Iniciar", exact=True).click()
    await redes.get_by_role("button", name="Parar").wait_for(timeout=30000)
    await expect(redes).not_to_contain_text(SIN_MOTOR)
    await redes.get_by_role("button", name="Parar").click()
    await redes.get_by_role("button", name="Iniciar", exact=True).wait_for(timeout=30000)
    await c.close()

    c, p = await pagina("admin")
    for donde, texto in NOTAS.items():
        async def sitio(ruta, _, donde=donde):
            real = await ruta.fetch()
            x = await real.json()
            x.update(mal="", sitio={"donde": donde, "equipo": "nas" if donde == "red" else ""})
            await ruta.fulfill(response=real, json=x)
        await p.unroute("**/api/copias")
        await p.route("**/api/copias", sitio)
        await p.goto(url + "/#copias")
        await p.reload()
        nota = p.locator("p.nota", has_text=texto)
        await expect(nota).to_be_visible()
        assert ("mal" in (await nota.get_attribute("class"))) == (donde in ("mismo", "memoria")), ("color", donde)
        await foto(p, "copias-" + donde)
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV") or None)
        for ancho, tema in ((1280, "claro"), (1280, "oscuro"), (390, "claro"), (390, "oscuro")):
            with tempfile.TemporaryDirectory() as t:
                caido = Path(t) / "caido"
                os.environ["VDI_PRUEBA_SIN_MOTOR"] = str(caido)
                async with portales(inicio) as (a, original, datos, sesiones):
                    async with rust(datos) as url:
                        await vuelta(navegador, url, sesiones, caido, ancho, tema)
            print("bien", ancho, tema, flush=True)
        await navegador.close()
    assert not ERRORES, ERRORES


asyncio.run(main())
