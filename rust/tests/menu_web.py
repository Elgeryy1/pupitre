"""El menú corto en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/menu_web.py target/debug/pupitre

Con ANTES=carpeta/web (una web anterior, con su «ayuda» al lado) solo saca las capturas de cómo estaba y dice qué entradas había."""
import asyncio
import os
from pathlib import Path

from solo_base import portales, rust
from playwright.async_api import async_playwright, expect

ANTES = os.environ.get("ANTES")
if ANTES:
    os.environ["PUPITRE_WEB"] = ANTES
FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-menu")
ERRORES = []
# Todas las vistas que la interfaz tiene registradas y que esta persona puede abrir ahora.
VISTAS = """async () => { const n = await import('/web/nucleo.js');
  return n.ganchos.vistas.filter((v) => n.alMenos(v.rol) && (!v.si || v.si())).map((v) => v.id); }"""
ENLACES = "l => l.map(a => a.getAttribute('href').slice(1))"


def vacio(a):
    """Recién instalado: solo la cuenta de administración."""
    a.db.execute("PRAGMA foreign_keys=OFF")
    a.hacer("DELETE FROM personas WHERE rol<>'admin'")


def con_clase(a):
    """Ya hay alumnado, un docente que lo lleva y una clase con su escritorio."""
    a.hacer("UPDATE personas SET grupo='1A' WHERE rol='alumno'")
    al, = [x["id"] for x in a.todos("SELECT id FROM personas WHERE rol='alumno'")]
    do, = [x["id"] for x in a.todos("SELECT id FROM personas WHERE rol='docente'")]
    a.hacer("INSERT INTO docencia VALUES(?,?)", do, "1A")
    modelo = a.todos("SELECT id FROM plantillas")[0]["id"]
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('declase','Redes',?,?,'declase','vdi-declase',1024,1,'internet','apagado',1)", al, modelo)


async def abrir(navegador, url, sesion, ancho, hash_=""):
    c = await navegador.new_context(viewport={"width": ancho, "height": 900 if ancho > 800 else 844}, locale="es-ES", reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    p = await c.new_page()
    p.set_default_timeout(15000)
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and ERRORES.append(m.text))
    await p.goto(url + "/" + hash_)
    try:
        await p.locator(".lado nav a").first.wait_for()
    except Exception:
        print("NO CARGA", p.url, ERRORES, (await p.locator("body").inner_text())[:600])
        raise
    await p.wait_for_timeout(900)
    return p


async def foto(p, nombre):
    ancho = p.viewport_size["width"]
    await p.screenshot(path=str(FOTOS / f"{nombre}-{ancho}.png"), full_page=True)
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", nombre, ancho, p.url)


async def ir(p, v):
    await p.evaluate("v => { location.hash = v; }", v)
    await p.wait_for_timeout(350)


async def antes(navegador, url, sesiones):
    for rol in ("admin", "docente", "alumno", "gestor"):
        for ancho in (1280, 390):
            p = await abrir(navegador, url, sesiones[rol], ancho)
            await foto(p, f"antes-{rol}")
            if ancho == 1280:
                l = await p.locator(".lado nav a").all_inner_texts()
                print("antes", rol, len(l), l)
            await p.context.close()


async def puertas(p):
    """A dónde se llega sin escribir ninguna dirección: la barra, la ayuda, las portadas y las pestañas de «Reservas»."""
    llega = set(await p.locator(".lado a").evaluate_all(ENLACES))
    for v in ("clases", "administracion", "reservas"):
        if v in llega:
            await ir(p, v)
            llega |= set(await p.locator(".puertas a, .migas a").evaluate_all(ENLACES))
    return llega


async def recorre(p, rol, ancho):
    """Cada dirección de siempre sigue llevando a su pantalla, con la puerta marcada y sin salirse."""
    todas = await p.evaluate(VISTAS)
    llega = await puertas(p)
    assert set(todas) <= llega, (rol, "no se llega a", set(todas) - llega)
    for v in todas:
        await ir(p, v)
        titulo = await p.locator("main h1").first.inner_text()
        assert titulo, (rol, v)
        if v:
            assert not titulo.startswith("Escritorios"), (rol, v, "ha caído en la portada")
        if rol != "alumno":
            marcada = p.locator(".lado [aria-current]")
            assert await marcada.count() == 1, (rol, v, await marcada.count())
            migas = p.locator(".migas [aria-current]")
            if await migas.count():
                assert await migas.get_attribute("href") == "#" + v, (rol, v)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), ("se sale", rol, v, ancho)
    return len(todas)


async def despues(navegador, url, sesiones, clase):
    for ancho in (1280, 390):
        p = await abrir(navegador, url, sesiones["admin"], ancho)
        assert p.url.endswith("#portada"), p.url
        l = await p.locator(".lado nav a").all_inner_texts()
        assert l == ["Inicio", "Escritorios", "Clases", "Reservas", "Administración"], l
        await expect(p.locator(".ayuda-lado")).to_be_visible()
        pasos = p.locator(".pendientes li:visible strong")
        await pasos.first.wait_for()
        hay = await pasos.all_inner_texts()
        primeros = [x for x in ("Preparar una plantilla", "Cuentas del alumnado", "Crear una clase") if x in hay]
        assert len(primeros) == (0 if clase else 3), hay
        await foto(p, f"despues-admin-inicio-{'con-clase' if clase else 'vacio'}")
        if clase:
            for v, nombre in (("clases", "clases"), ("administracion", "administracion"), ("personas", "personas"), ("horarios", "horarios"), ("", "escritorios")):
                await ir(p, v)
                await foto(p, f"despues-admin-{nombre}")
        else:
            await p.locator(".pendientes").get_by_role("button", name="Hacerlo").click()
            d = p.get_by_role("dialog", name="Mi primera clase")
            await d.wait_for()
            await foto(p, "despues-admin-primera-clase")
            await d.get_by_role("button", name="Cancelar").click()
            await ir(p, "")
            await p.get_by_role("link", name="Ir a Inicio").click()
            await p.get_by_role("heading", name="Inicio", exact=True).wait_for()
        print("admin", ancho, "clase" if clase else "vacío", await recorre(p, "admin", ancho), "vistas")
        # Una dirección antigua o desconocida: a «Escritorios», como siempre. Y abrirla de cero no pasa por «Inicio».
        await ir(p, "escritorios")
        assert (await p.locator("main h1").inner_text()).startswith("Escritorios")
        await p.context.close()
        p = await abrir(navegador, url, sesiones["admin"], ancho, "#servidor")
        await p.get_by_role("heading", name="Servidor", exact=True).wait_for()
        await p.context.close()
    if not clase:
        return
    # Con el teclado: a una puerta, a una tarjeta, y el foco aguanta el repintado.
    p = await abrir(navegador, url, sesiones["admin"], 1280)
    await p.locator(".lado").get_by_role("link", name="Administración").focus()
    await p.keyboard.press("Enter")
    await p.get_by_role("heading", name="Administración", exact=True).wait_for()
    await p.locator(".puertas").get_by_role("link", name="Servidor").focus()
    await p.evaluate("async () => (await import('/web/nucleo.js')).pintar(true)")
    assert await p.evaluate("document.activeElement.getAttribute('href')") == "#servidor"
    await p.keyboard.press("Enter")
    await p.get_by_role("heading", name="Servidor", exact=True).wait_for()
    print(await p.locator(".lado nav").aria_snapshot())
    print(await p.locator(".migas").aria_snapshot())
    await p.locator(".migas").get_by_role("link", name="Administración").click()
    await p.get_by_role("heading", name="Administración", exact=True).wait_for()
    await p.context.close()
    esperado = {"gestor": ["Escritorios", "Clases", "Reservas", "Administración"], "docente": ["Escritorios", "Clases", "Reservas"]}
    for rol in ("docente", "gestor", "alumno"):
        for ancho in (1280, 390):
            p = await abrir(navegador, url, sesiones[rol], ancho)
            assert "#" not in p.url, (rol, p.url)
            l = await p.locator(".lado nav a").all_inner_texts()
            await foto(p, f"despues-{rol}-escritorios")
            if rol == "alumno":
                print("alumno", l)
                assert "Clases" not in l and "Ayuda" in l and await p.locator(".ayuda-lado").count() == 0
            else:
                assert l == esperado[rol], (rol, l)
                await ir(p, "clases")
                await foto(p, f"despues-{rol}-clases")
            # Lo que no le toca sigue sin verse ni escribiendo la dirección: el menú no da permisos.
            for v in ("portada", "servidor", "acceso", "copias") + (("administracion",) if rol in ("docente", "alumno") else ()) + (("clases",) if rol == "alumno" else ()):
                await ir(p, v)
                assert (await p.locator("main h1").inner_text()).startswith("Escritorios"), (rol, v)
            print(rol, ancho, await recorre(p, rol, ancho), "vistas")
            await p.context.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        for preparar in (con_clase,) if ANTES else (vacio, con_clase):
            async with portales(preparar) as (_, _, datos, sesiones), rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                if ANTES:
                    await antes(navegador, url, sesiones)
                else:
                    await despues(navegador, url, sesiones, preparar is con_clase)
                await navegador.close()
    assert not ERRORES, ERRORES
    print("Menú en el navegador: bien")

asyncio.run(main())
