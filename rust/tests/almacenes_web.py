"""Los almacenes en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/almacenes_web.py target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import sys
import tempfile

from almacenes_solo import DISCOS, semilla
from copias_solo import disco
from solo_base import portales, rust
from playwright.async_api import async_playwright

# solo_base quita estas variables al cargarse: la web es la de este árbol.
os.environ["PUPITRE_WEB"] = str(Path(__file__).resolve().parents[2] / "web")
FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-almacenes")
ERRORES = []


async def vuelta(navegador, url, sesiones, ancho, mando):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["admin"], "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))

    async def foto(nombre, que=None):
        if que:
            await que.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        else:
            await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"))
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho)
        assert await p.evaluate("(() => { const d = document.querySelector('dialog[open]'); return !d || d.scrollWidth <= d.clientWidth + 1; })()"), ("se sale el diálogo", nombre, ancho)

    await p.goto(url + "/#almacenamiento")
    caja = p.locator("section.almacenes")
    await caja.get_by_role("heading", name="Almacenes").wait_for()
    for n in ("Principal", "Grande", "Otro"):
        await caja.get_by_role("listitem").filter(has_text=n).first.wait_for()
    await foto("almacenes", caja)
    await caja.get_by_label("Escritorios").select_option("Grande")
    await caja.get_by_role("listitem").filter(has_text="Grande").get_by_text("Escritorios").wait_for()
    # Las copias preguntan antes; cancelar no cambia nada.
    await caja.get_by_label("Copias de seguridad").select_option("Otro")
    d = p.get_by_role("dialog")
    await d.get_by_text("Las que ya hay se quedan donde están").wait_for()
    await foto("copias")
    await d.get_by_role("button", name="Cancelar").click()
    assert await caja.get_by_label("Copias de seguridad").input_value() == "Principal"
    await caja.get_by_text("Mover escritorios y plantillas").click()
    await foto("lista", caja)
    assert await caja.get_by_role("button", name="Mover Base").is_disabled()
    mando.write_text("lento")
    await caja.get_by_role("button", name="Mover e", exact=True).click()
    await d.get_by_label("Mover a").select_option("Grande")
    await foto("mover")
    await d.get_by_role("button", name="Mover", exact=True).click()
    await caja.get_by_text("Moviendo «e» a «Grande»").wait_for()
    assert await caja.get_by_role("button", name="Mover f", exact=True).is_disabled()
    await foto("moviendo", caja)
    mando.unlink()
    await caja.get_by_text("«e» ya está en «Grande».").wait_for()
    await foto("movido", caja)
    mando.write_text("lleno")
    await caja.get_by_role("button", name="Mover f", exact=True).click()
    await d.get_by_label("Mover a").select_option("Otro")
    await d.get_by_role("button", name="Mover", exact=True).click()
    await caja.get_by_text("No queda sitio en «Otro»").wait_for()
    await foto("lleno", caja)
    mando.unlink()
    await c.close()

    # Sin permiso no hay sección.
    c = await navegador.new_context(viewport={"width": ancho, "height": 800})
    await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    await p.goto(url + "/#almacenamiento")
    await p.get_by_role("heading", name="Almacenamiento").first.wait_for()
    await p.wait_for_timeout(1500)
    assert await p.locator("section.almacenes").count() == 0
    await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for ancho in (1280, 390):
            with tempfile.TemporaryDirectory(dir="/var/tmp") as t:
                t = Path(t)
                grande, otro, mando = t / "grande", t / "otro", t / "mando"
                grande.mkdir()
                otro.mkdir()
                os.environ.update(VDI_ALMACENES=f"Grande={grande};Otro={otro}", VDI_PRUEBA_SIN_MONTAR="1",
                                  VDI_PRUEBA_MOVER=str(mando))
                async with portales(semilla) as (_, _, datos, sesiones):
                    (datos / "discos-de-prueba").mkdir()
                    for n, (base, dentro) in DISCOS.items():
                        (datos / "discos-de-prueba" / n).write_bytes(disco(dentro, base))
                    async with rust(datos) as url:
                        navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                        await vuelta(navegador, url, sesiones, ancho, mando)
                        await navegador.close()
            print("bien a", ancho)
    assert not ERRORES, ERRORES
    print("Almacenes en el navegador: bien")

asyncio.run(main())
