"""Los flujos principales de principio a fin solo con el teclado, y sin dos diálogos si el servidor tarda y se pulsa dos veces.
No entra en «cargo test»: necesita Playwright y la carpeta web/novnc.

    NAV=/ruta/de/chromium python3 tests/teclado_web.py target/debug/pupitre

Con LENTO=2 cada respuesta del portal tarda 2 s en llegar al navegador."""
import asyncio
from contextlib import closing
import os
import sqlite3
import sys
import time

from accesibilidad_web import LENTO, preparar as base, quieto
from aula_filtros_web import FALSA
from solo_base import portales, rust
from vdi.almacen import cifrar
from playwright.async_api import TimeoutError, async_playwright

CLAVE = "Teclado-prueba-2468"
SOLO = os.environ.get("SOLO", "entrar escritorio crear practica reserva cuenta doble timos averias servidores desuso discos").split()
FALLOS = []
LLAMA = r"""const llama = (e) => (e.getAttribute("aria-label") || e.labels?.[0]?.textContent || (e.matches("input,select,textarea") ? e.name : e.textContent) || "").trim().replace(/\s+/g, " ");"""
NOMBRE = """() => { """ + LLAMA + """ const e = document.activeElement; return !e || e === document.body ? "" : llama(e); }"""
# Si ya hay a la vista, en el diálogo abierto o en la página, un control con ese nombre. Que se llegue a él con el tabulador es otra cosa.
HAY = """([nombre]) => { """ + LLAMA + """ const donde = [...document.querySelectorAll("dialog[open]")].at(-1) || document;
  return [...donde.querySelectorAll("a[href],button,input,select,textarea,summary,[tabindex]")].some((e) => { const n = llama(e);
    return e.checkVisibility() && !e.disabled && (n === nombre || nombre.endsWith("…") && n.startsWith(nombre.slice(0, -1))); }); }"""


def preparar(a):
    base(a)
    for u in ("admin", "docente", "alumno"):
        a.hacer("UPDATE personas SET clave=?, cambiar=0 WHERE usuario=?", cifrar(CLAVE), u)
    a.hacer("INSERT INTO recursos(id,nombre,detalle,unidades,activo,creado) VALUES('rr','Carro de portátiles','',3,1,0)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('tt','Mi puesto',4,4,'base','tt','vdi-tt',1024,1,'aislada','listo',0)")


def uno(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchone()[0]


async def a_tab(p, nombre, veces=120, atras=False):
    """Espera a que esté el control que se llama así (o empieza así) y tabula hasta él."""
    try:
        await p.wait_for_function(HAY, arg=[nombre])
    except TimeoutError:
        raise AssertionError(f"no aparece ningún control «{nombre}»") from None
    vistos = []
    for _ in range(veces):
        n = await p.evaluate(NOMBRE)
        if n == nombre or nombre.endswith("…") and n.startswith(nombre[:-1]):
            return
        vistos.append(n)
        await p.keyboard.press("Shift+Tab" if atras else "Tab")
    raise AssertionError(f"con el tabulador no se llega a «{nombre}»; paradas: {list(dict.fromkeys(vistos))}")


async def reposa(p, ms):
    """Un plazo para que se pinte y, con el servidor lento, además hasta que haya contestado."""
    await p.wait_for_timeout(ms)
    if LENTO:
        await quieto(p)


async def pulsa(p, nombre, tecla="Enter"):
    await a_tab(p, nombre)
    await p.keyboard.press(tecla)


async def dialogo(p):
    await p.wait_for_selector("dialog[open]")
    assert await p.evaluate("!!document.activeElement.closest('dialog')"), "el diálogo se abre sin el foco dentro"


async def cerrado(p):
    await p.wait_for_function("!document.querySelector('dialog[open]')")


async def abrir(nav, url, ruta="/", sesion=None):
    c = await nav.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce", bypass_csp=True)
    if sesion:
        await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    await c.add_init_script(FALSA)
    p = await c.new_page()
    p.set_default_timeout(8000 + int(LENTO * 4000))
    p.pendientes = {}                                # petición -> cuándo salió, para «quieto»
    p.on("request", lambda x: "/api/" in x.url and p.pendientes.__setitem__(x, time.monotonic()))
    for fin in ("requestfinished", "requestfailed"):
        p.on(fin, lambda x: p.pendientes.pop(x, None))
    if LENTO:
        async def tarde(r):
            await asyncio.sleep(LENTO)
            await r.fallback()
        await c.route("**/api/**", tarde)
    p.on("pageerror", lambda x: FALLOS.append(f"error de JavaScript: {x}"))
    await p.goto(url + ruta)
    if sesion and ruta.startswith("/#") or sesion and ruta == "/":
        await p.wait_for_selector("nav a")
        await p.wait_for_timeout(500)
    return c, p


async def entrar(nav, url, datos, s):
    c, p = await abrir(nav, url)
    await p.wait_for_selector("input[name=usuario]")
    await p.keyboard.type("alumno")
    await p.keyboard.press("Tab")
    await p.keyboard.type("no-es-esta")
    await p.keyboard.press("Enter")
    await p.wait_for_function("[...document.querySelectorAll('[role=alert]')].some((e) => e.checkVisibility() && e.textContent.trim())")
    await p.keyboard.press("Control+a") if await p.evaluate("document.activeElement.name === 'clave'") else await pulsa(p, "Contraseña", "Control+a")
    await p.keyboard.type(CLAVE)
    await p.keyboard.press("Enter")
    await p.wait_for_selector("nav a")
    await c.close()


async def escritorio(nav, url, datos, s):
    """Abrir un escritorio, escribir dentro, pedir ayuda y salir."""
    c, p = await abrir(nav, url, sesion=s["alumno"])
    await pulsa(p, "Abrir…")
    await reposa(p, 500)
    pag = c.pages[-1]
    await pag.wait_for_selector("#pantalla canvas")
    await pag.wait_for_function("document.getElementById('estado').textContent === 'Conectado'")
    await pag.wait_for_function("document.activeElement.tagName === 'CANVAS'", timeout=4000)
    for t in ("Tab", "Escape"):
        await pag.keyboard.press(t)
        assert await pag.evaluate("document.activeElement.tagName") == "CANVAS", f"{t} saca el foco del escritorio"
    await pag.keyboard.press("Control+Alt+Shift+KeyM")
    assert await pag.evaluate("document.activeElement.id") == "volver", "el atajo no lleva a los botones"
    await pag.keyboard.press("Tab")
    await pag.keyboard.press("Shift+Tab")
    r = await pag.evaluate("""() => { const l = (c) => c.match(/[\\d.]+/g).slice(0, 3).map((x) => x / 255).map((x) => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)
        .reduce((s, x, i) => s + x * [0.2126, 0.7152, 0.0722][i], 0);
      const a = l(getComputedStyle(document.activeElement).outlineColor), b = l(getComputedStyle(document.querySelector('.barra')).backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }""")
    assert r >= 3, f"el anillo del foco casi no se ve en la barra: {r:.1f}:1"
    await pulsa(pag, "Pedir ayuda")
    await pag.wait_for_function("[...document.querySelectorAll('button')].some((b) => b.textContent.startsWith('Ayuda pedida'))")
    assert uno(datos, "SELECT COUNT(*) FROM ayudas") == 1
    await a_tab(pag, "Volver", atras=True)
    await pag.keyboard.press("Enter")
    await reposa(p, 800)
    assert pag.is_closed() or await pag.evaluate("location.pathname") == "/", "Volver no sale del escritorio"
    await c.close()


async def crear(nav, url, datos, s):
    c, p = await abrir(nav, url, sesion=s["docente"])
    await pulsa(p, "Nuevo escritorio")
    await dialogo(p)
    await a_tab(p, "Nombre")
    await p.keyboard.type("Hecho con teclas")
    await pulsa(p, "Crear escritorio")
    await cerrado(p)
    await p.wait_for_function("document.body.textContent.includes('Hecho con teclas')")
    assert uno(datos, "SELECT COUNT(*) FROM escritorios WHERE nombre='Hecho con teclas'") == 1
    await c.close()


async def practica(nav, url, datos, s):
    """Crear una práctica, repartirla y corregirla."""
    c, p = await abrir(nav, url, "/#practicas", s["docente"])
    await pulsa(p, "Nueva práctica")
    await dialogo(p)
    await a_tab(p, "Título")
    await p.keyboard.type("Red con teclas")
    await p.wait_for_timeout(200)
    await pulsa(p, "Añadir criterio")
    await a_tab(p, "Paquete")
    await p.keyboard.type("vim")
    await pulsa(p, "Guardar")
    await cerrado(p)
    await pulsa(p, "Repartir")
    await dialogo(p)
    await pulsa(p, "A5 personas", "Space")
    await pulsa(p, "Ver qué se creará")
    await pulsa(p, "Crear…")
    await cerrado(p)
    await reposa(p, 1500)
    assert uno(datos, "SELECT COUNT(*) FROM despliegues WHERE nombre LIKE '%Red con teclas%'") == 1, "no se ha repartido"
    assert await p.evaluate("document.activeElement !== document.body"), "tras repartir, el foco queda en ningún sitio"
    await pulsa(p, "Corregir a toda la clase")
    await reposa(p, 1500)
    if await p.locator("dialog[open]").count():
        await pulsa(p, "Iniciarlos y corregir")
        await cerrado(p)
    await reposa(p, 2500)
    # Poner la nota a mano y publicarla.
    revisar = await p.locator("button[aria-label^='Revisar a ']").first.get_attribute("aria-label")
    await pulsa(p, revisar)
    await dialogo(p)
    await a_tab(p, "Nota, de 0 a 10")
    await p.keyboard.press("Control+a")
    await p.keyboard.type("7.5")
    await pulsa(p, "Aprobar esta nota")
    await cerrado(p)
    await con_foco(p, "práctica, aprobar la nota")
    await pulsa(p, "Publicar las aprobadas (1)")
    await dialogo(p)
    await pulsa(p, "Publicar")
    await cerrado(p)
    await con_foco(p, "práctica, publicar la nota")
    assert uno(datos, "SELECT COUNT(*) FROM practica_alumnos WHERE nota=7.5") >= 1
    await c.close()


async def recorre(p):
    l = []
    for _ in range(40):
        await p.keyboard.press("Tab")
        n = await p.evaluate(NOMBRE)
        if n in l:
            break
        l.append(n)
    return l


async def reserva(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#reservas", s["docente"])
    await pulsa(p, "Reservar")
    await dialogo(p)
    await a_tab(p, "Escritorios a la vez")
    await p.keyboard.press("Control+a")
    await p.keyboard.type("1")
    await pulsa(p, "Reservar")
    await reposa(p, 1500)
    await cerrado(p)
    assert uno(datos, "SELECT COUNT(*) FROM reservas") == 1
    assert await p.evaluate(NOMBRE) == "Reservar", "al reservar el foco no vuelve"
    await c.close()


async def cuenta(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#personas", s["admin"])
    await pulsa(p, "Nueva cuenta")
    await dialogo(p)
    await a_tab(p, "Nombre")
    await p.keyboard.type("Lucía Teclas")
    await a_tab(p, "Usuario")
    await p.keyboard.type("lucia")
    await a_tab(p, "Grupo")
    await p.keyboard.type("A")
    await pulsa(p, "Crear cuenta")
    await reposa(p, 1500)
    assert uno(datos, "SELECT COUNT(*) FROM personas WHERE nombre='Lucía Teclas'") == 1
    await pulsa(p, "Ya las he guardado")
    await cerrado(p)
    assert await p.evaluate(NOMBRE) == "Nueva cuenta", "al crear la cuenta el foco no vuelve"
    await c.close()


async def doble(nav, url, datos, s):
    """Con el servidor lento, pulsar dos veces no abre dos diálogos; Escape lo cierra y el foco vuelve."""
    for boton, ruta, menu in (("Reglas", "/#reservas", True), ("Recursos", "/#reservas", True), ("Nueva red del centro", "/#redes", False)):
        c, p = await abrir(nav, url, ruta, s["admin"])

        async def lento(r):
            await asyncio.sleep(1)
            await r.continue_()
        for que in ("reglas", "recursos**", "redes-puentes"):
            await p.route("**/api/" + que, lento)
        for _ in range(2):
            if menu:
                await a_tab(p, "Más opciones")
                await p.keyboard.press("Enter")
            await pulsa(p, boton)
            await p.wait_for_timeout(150)
        await reposa(p, 2500)
        n = await p.locator("dialog[open]").count()
        if n != 1:
            FALLOS.append(f"{boton}: al pulsar dos veces hay {n} diálogos")
        for _ in range(n):
            await p.keyboard.press("Escape")
            await p.wait_for_timeout(300)
        nombre = await p.evaluate(NOMBRE)
        if nombre != ("Más opciones" if menu else boton):
            FALLOS.append(f"{boton}: al cerrar, el foco queda en «{nombre}»")
        await c.close()


async def con_foco(p, que):
    await reposa(p, 1200)
    if await p.evaluate("document.activeElement === document.body"):
        FALLOS.append(f"{que}: el foco queda en ningún sitio")


async def timos(nav, url, datos, s):
    """Crear una sesión, responder un correo como alumno y mostrar la solución."""
    c, p = await abrir(nav, url, "/#timos", s["docente"])
    await pulsa(p, "Nueva sesión")
    await dialogo(p)
    await a_tab(p, "Título")
    await p.keyboard.type("Timos con teclas")
    await pulsa(p, "Crear sesión")
    await cerrado(p)
    await con_foco(p, "timos, crear sesión")
    assert uno(datos, "SELECT COUNT(*) FROM personas") > 0
    a, q = await abrir(nav, url, "/#timos", s["alumno"])
    await pulsa(q, "Abrir")
    await con_foco(q, "timos, abrir sesión")
    await pulsa(q, "Es un timo")
    await con_foco(q, "timos, «Es un timo»")
    await pulsa(q, "Guardar respuesta")
    await q.wait_for_function("document.body.textContent.includes('Respuesta guardada')")
    await con_foco(q, "timos, guardar respuesta")
    await a.close()
    await pulsa(p, "Mostrar solución")
    await p.wait_for_function("document.body.textContent.includes('Ocultar solución')")
    await con_foco(p, "timos, mostrar solución")
    await pulsa(p, "Borrar sesión")
    await dialogo(p)
    await pulsa(p, "Borrar sesión")
    await cerrado(p)
    await con_foco(p, "timos, borrar sesión")
    await c.close()


async def averias(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#taller", s["alumno"])
    await reposa(p, 2000)
    if not await p.get_by_role("button", name="Crear la avería").count():      # sin agente dentro, el portal no puede mirar el escritorio
        print("averías:", await p.evaluate("[...document.querySelectorAll('main [role=alert], main .nota')].map((e) => e.textContent.trim())"))
        await pulsa(p, "Volver a mirar")
        await con_foco(p, "averías, volver a mirar")
        await c.close()
        return
    await pulsa(p, "Crear la avería")
    await con_foco(p, "averías, crear")
    print("averías tras crear:", await p.evaluate("[...document.querySelectorAll('main button, [role=alert], main .nota')].map((e) => e.textContent.trim()).filter(Boolean)"))
    if await p.get_by_role("button", name="Comprobar").count():
        await pulsa(p, "Comprobar")
        await con_foco(p, "averías, comprobar")
        await pulsa(p, "Quitar la avería")
        await dialogo(p)
        await pulsa(p, "Quitar la avería")
        await cerrado(p)
        await con_foco(p, "averías, quitar")
    await c.close()


async def servidores(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#servidor", s["admin"])
    await pulsa(p, "Añadir servidor")
    await dialogo(p)
    await a_tab(p, "Nombre")
    await p.keyboard.type("Aula dos")
    await a_tab(p, "Dirección")
    await p.keyboard.type("nadie@127.0.0.1:1")
    await pulsa(p, "Añadir")
    await reposa(p, 3000)
    print("servidores:", await p.evaluate("[...document.querySelectorAll('dialog[open] [role=alert], .servidores li, [role=status]')].map((e) => e.textContent.trim()).filter(Boolean)"))
    if await p.locator("dialog[open]").count():
        await p.keyboard.press("Escape")
        await cerrado(p)
    await con_foco(p, "otros servidores, añadir")
    if await p.get_by_role("button", name="Quitar Aula dos").count():
        await pulsa(p, "Quitar Aula dos")
        await dialogo(p)
        await p.keyboard.press("Escape")
        await cerrado(p)
        await con_foco(p, "otros servidores, quitar y Escape")
    await c.close()


async def desuso(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#desuso", s["admin"])
    await pulsa(p, "Activar")
    await dialogo(p)
    await pulsa(p, "Activar")
    await cerrado(p)
    await con_foco(p, "desuso, activar")
    await pulsa(p, "Desactivar")
    await con_foco(p, "desuso, desactivar")
    await c.close()


async def discos(nav, url, datos, s):
    c, p = await abrir(nav, url, "/#almacenamiento", s["admin"])
    await p.wait_for_function("document.body.textContent.includes('Estado de los discos')")
    await pulsa(p, "Repaso nocturno")
    await dialogo(p)
    await pulsa(p, "Guardar")
    await cerrado(p)
    await con_foco(p, "discos, repaso nocturno")
    await pulsa(p, "Buscar discos sueltos")
    await reposa(p, 1000)
    if await p.locator("dialog[open]").count():
        await p.keyboard.press("Escape")
        await cerrado(p)
    await con_foco(p, "discos, sueltos")
    b = p.locator("button[aria-label^='Comprobar: ']")
    if await b.count():
        nombre = await b.first.get_attribute("aria-label")
        await pulsa(p, nombre)
        await reposa(p, 2500)
        await con_foco(p, "discos, comprobar")
    else:
        print("discos: ningún «Comprobar»")
    await c.close()


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for n in SOLO:
                try:
                    await globals()[n](nav, url, datos, sesiones)
                    print("hecho:", n)
                except Exception as e:
                    FALLOS.append(f"{n}: {str(e).splitlines()[0]}")
            await nav.close()
    for f in FALLOS:
        print("FALLO", f)
    assert not FALLOS, f"{len(FALLOS)} fallos"
    print("Teclado: bien")


if __name__ == "__main__":
    asyncio.run(main())
