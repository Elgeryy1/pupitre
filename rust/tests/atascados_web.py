"""«Atascados en este paso» en el navegador, contra el portal de Rust, en ordenador y a 390 px. Necesita Playwright y Chromium:
  NAV=…/chrome OUT=/carpeta/capturas python rust/tests/atascados_web.py rust/target/debug/pupitre"""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aiohttp
from playwright.async_api import async_playwright
from practicas_solo import base, crit, poner, practica, reparto
from aula_solo import sesiones_de
from solo_base import portales, rust

OUT = Path(os.environ.get("OUT") or "target/fotos-atascados")
OUT.mkdir(parents=True, exist_ok=True)
ERRORES, SESIONES = [], {}


def preparar(a):
    base(a)
    sesiones_de(a, SESIONES)
    practica(a, "p", 3, [crit(1, "grupo", grupo="root", texto="Crea el usuario de la práctica"), crit(2, "grupo", grupo="x", texto="Añade la impresora compartida y deja permiso de escritura a su grupo")])
    reparto(a, "r", "p")
    poner(a, "a4", 4)
    poner(a, "a6", 6)
    poner(a, "a8", 8, estado="apagado")


async def main():
    async with aiohttp.ClientSession() as cliente, portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        sesiones = {**sesiones, **SESIONES}
        async with rust(datos):
            pass                        # crea las tablas que solo tiene Rust
        ahora = time.time()
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            for persona, desde, visto in ((4, 1500, 1200), (6, 180, 60), (8, 4000, 3900)):
                db.execute("INSERT INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) SELECT 'r',id,nombre,usuario,grupo FROM personas WHERE id=?", (persona,))
                db.execute("INSERT INTO practica_avances VALUES('r',?,'crit0002',?,?,?)", (persona, json.dumps(dict(crit0001=True, crit0002=False)), ahora - desde, ahora - visto))
            db.execute("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(6,'a6',?)", (ahora,))
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))

            async def pagina(rol, ancho, ruta):
                c = await nav.new_context(viewport={"width": ancho, "height": 900}, reduced_motion="reduce")
                await c.add_cookies([{"name": "vdi_sesion", "value": sesiones[rol], "url": url}])
                p = await c.new_page()
                p.on("pageerror", lambda x: ERRORES.append(str(x)))
                p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text + " " + str(m.location.get("url"))))
                await p.goto(url + "/#" + ruta)
                return c, p

            for ancho in (1280, 390):
                c, p = await pagina("docente", ancho, "practicas/r")
                await p.get_by_role("link", name="Atascados en este paso").click()
                await p.get_by_text("En el mismo punto (2)").wait_for()
                l = await p.locator(".atascados-pp li").all_inner_texts()
                assert "Alumno" in l[0] and "25 min sin avanzar" in l[0] and "Puede haber cambiado." in l[0] and "Libre" in l[1] and "Pide ayuda" in l[1], l
                await p.get_by_text("Sin escritorio en marcha (").wait_for()
                ancho_, ventana = await p.evaluate("[document.documentElement.scrollWidth,innerWidth]")
                assert ancho_ <= ventana, (ancho_, ventana)
                await p.screenshot(path=OUT / f"docente-{ancho}.png", full_page=True)
                await p.get_by_role("link", name="Volver a la práctica").click()
                await p.get_by_text("Enunciado y criterios").wait_for()
                await c.close()

            # El alumnado no la tiene, ni escribiendo la dirección
            c, p = await pagina("alumno", 390, "practicas/r/atascados")
            await p.get_by_text("Lo que tienes que hacer y cómo vas").wait_for()
            await p.wait_for_timeout(1000)
            assert await p.locator(".atascados-pp").count() == 0
            assert await p.evaluate("async()=>(await fetch('/api/repartos/r/atascados')).status") == 403
            await c.close()
            ERRORES[:] = [x for x in ERRORES if "/api/repartos/r/atascados" not in x]
            await nav.close()
    assert not ERRORES, ERRORES
    print("Atascados en el navegador: bien")

asyncio.run(main())
