"""«Probar» una práctica cuando el escritorio de pruebas no ha podido iniciarse: se dice por qué. Necesita Playwright y Chromium:
  NAV=…/chrome python rust/tests/probar_practica_web.py rust/target/debug/pupitre"""
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playwright.async_api import async_playwright, expect
from practicas_solo import base, crit, practica
from solo_base import portales, rust

MOTIVO = "El servidor va justo de memoria ahora mismo. Apaga algún escritorio."


def preparar(a):
    base(a)
    practica(a, "p", 3, [crit(1, "grupo", grupo="root")])
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,aviso) VALUES('mio','Prueba',3,3,'base','mio','vdi-mio',2048,2,'internet','apagado',0,?)", MOTIVO)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url, async_playwright() as pw:
        nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
        c = await nav.new_context(reduced_motion="reduce")
        await c.add_cookies([{"name": "vdi_sesion", "value": sesiones["docente"], "url": url}])
        p = await c.new_page()
        errores = []
        p.on("pageerror", lambda x: errores.append(str(x)))
        await p.goto(url + "/#practicas")
        await p.locator("tr", has_text="Práctica p").get_by_role("button", name="Probar").click()
        d = p.get_by_role("dialog")
        await d.get_by_label("Escritorio").select_option("mio")
        await expect(d.get_by_role("button", name="Está recién creado")).to_be_disabled()
        await expect(d.get_by_text(MOTIVO)).to_be_visible()
        assert not errores, errores
        await nav.close()
    print("«Probar» dice por qué no se puede: bien")

asyncio.run(main())
