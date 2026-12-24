"""El refresco fino en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/refresco_web.py target/debug/pupitre

Los datos que cambian se ponen interceptando /api/estado."""
import asyncio
import base64
import os
from pathlib import Path
import sys

from aula_solo import gente
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-refresco")
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFElEQVR4nGNkYPjPwMDAxAAGfAAAHQEBAt0BqOoAAAAASUVORK5CYII=")
ERRORES = []


def preparar(a):
    gente(a)
    for n in range(30):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,3,3,'base',?,?,1024,1,'aislada','apagado',0)",
                f"z{n}", f"Equipo {n:02}", f"z{n}", f"vdi-z{n}")
    # Varias filas de plantillas: el menú de una tarjeta cae sobre las chapas de la de abajo.
    for n in range(9):
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES(?,?,'vdi-base','lista',0)", f"p{n}", f"Plantilla {n}")
    for n in range(3):
        a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,creado) VALUES(?,'grupo',3,'general','A',?,0)", f"Red {n}", f"10.9.{n}.0/24")


async def nueva(navegador, url, sesion, cambios, ancho=1280):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])

    async def estado(ruta):
        r = await ruta.fetch()
        d = await r.json()
        for f in cambios:
            f(d)
        await ruta.fulfill(response=r, json=d)
    await c.route("**/api/estado", estado)
    await c.route("**/miniatura", lambda ruta: ruta.fulfill(body=PNG, content_type="image/png"))
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # 401, 404 y 409 son respuestas previstas; lo demás, no.
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
    return c, p


async def refresco(p):
    """Como al volver a la pestaña: pide el estado y repinta."""
    async with p.expect_response("**/api/estado"):
        await p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await p.wait_for_timeout(250)


async def hasta(p, js):
    for _ in range(100):
        if await p.evaluate(js):
            return
        await p.wait_for_timeout(100)
    raise AssertionError(("no llega", js, ERRORES))


def poner(i, **campos):
    return lambda d: [e.update(campos) for e in d["escritorios"] if e["id"] == i]


async def injerto(p):
    """La función sola: nodos que se conservan, manejadores con los datos nuevos y claves."""
    r = await p.evaluate("""async () => {
      const { h, injertar } = await import("/web/nucleo.js"), dicho = [], fallos = [];
      const vista = (v, ids) => ids.map((i) => h("div", { class: "fila", "data-id": i }, h("button", { onclick: () => dicho.push(i + ":" + v) }, "Abrir"),
        h("details", {}, h("summary", {}, "m"), h("p", {}, v)), h("input", { "aria-label": "n", value: "" }), h("input", { type: "checkbox", checked: v === 2 }),
        h("select", {}, h("option", { value: "a", selected: v === 1 }, "a"), h("option", { value: "b", selected: v === 2 }, "b"))));
      const caja = h("div"); document.body.append(caja); injertar(caja, vista(1, ["x", "y"]));
      const [x, y] = caja.children, boton = y.querySelector("button"), campo = y.querySelector("input"), menu = y.querySelector("details");
      menu.open = true; campo.value = "a medias"; campo.focus(); campo.setSelectionRange(2, 4);
      injertar(caja, vista(2, ["nueva", "x", "y"]));
      const mira = (que, si) => { if (!si) fallos.push(que); };
      mira("mismos nodos", caja.children[1] === x && caja.children[2] === y && y.querySelector("button") === boton);
      mira("menú abierto", menu.open && menu.isConnected && menu.querySelector("p").textContent === "2");
      mira("escrito, foco y selección", campo.value === "a medias" && document.activeElement === campo && campo.selectionStart === 2 && campo.selectionEnd === 4);
      mira("casilla y lista", y.querySelector("[type=checkbox]").checked && y.querySelector("select").value === "b");
      boton.click(); mira("datos nuevos", dicho.join() === "y:2");
      // Un manejador que ya no está deja de hacer nada; y un valor que cambia en los datos sí se pone.
      injertar(caja, [h("div", { class: "fila", "data-id": "y" }, h("button", {}, "Abrir"), h("details"), h("input", { "aria-label": "n", value: "puesto" }))]);
      boton.click(); mira("sin manejador", dicho.length === 1);
      mira("valor nuevo", campo.value === "puesto" && caja.children.length === 1);
      // Otro botón no aprovecha el nodo de este.
      injertar(caja, [h("div", { class: "fila", "data-id": "y" }, h("button", {}, "Parar"))]);
      mira("otro botón", caja.querySelector("button") !== boton);
      // «data-entero»: el mismo mientras no cambie su valor.
      const dibujo = (v) => [h("div", { "data-entero": v }, h("span", {}, v))];
      injertar(caja, dibujo("1")); const d = caja.firstChild; d.firstChild.textContent = "tocado";
      injertar(caja, dibujo("1")); mira("entero igual", caja.firstChild === d && d.textContent === "tocado");
      injertar(caja, dibujo("2")); mira("entero nuevo", caja.firstChild !== d && caja.textContent === "2");
      caja.remove(); return fallos;
    }""")
    assert not r, r


# Las opciones del menú abierto que no se pueden pulsar porque algo se pinta encima.
TAPADAS = """() => { const m = document.querySelector('details.menu[open] > div'); return [...m.querySelectorAll('button')].filter((b) => { b.scrollIntoView({ block: 'nearest' });
  const c = b.getBoundingClientRect(); return [0.1, 0.5, 0.9].some((f) => !m.contains(document.elementFromPoint(c.x + c.width * f, c.y + c.height / 2))); }).map((b) => b.textContent); }"""


async def menus(p, donde):
    """Abre uno a uno los menús de la vista: ninguna opción queda debajo de otra cosa."""
    n = await p.evaluate("document.querySelectorAll('main details.menu').length")
    for i in range(n):
        if not await p.evaluate("(i) => { const d = document.querySelectorAll('main details.menu')[i]; if (!d.checkVisibility()) return false; d.querySelector('summary').scrollIntoView({ block: 'center' }); d.open = true; return true; }", i):
            continue
        tapadas = await p.evaluate(TAPADAS)
        if tapadas:
            await p.screenshot(path=FOTOS / "tapado.png")
        assert not tapadas, (donde, i, "tapadas en el menú", tapadas)
        await p.evaluate("(i) => { document.querySelectorAll('main details.menu')[i].open = false; }", i)
    return n


async def escritorios(navegador, url, sesion, ancho):
    cambios = []
    c, p = await nueva(navegador, url, sesion, cambios, ancho)
    await p.goto(url + "/")
    await p.wait_for_selector("article.tarjeta")
    await injerto(p)
    tarjeta = p.locator("article.tarjeta[data-id=z3]")
    await hasta(p, "!!document.querySelector('.lienzo img')")
    await p.evaluate("window.foto = document.querySelector('.lienzo img'); window.fuente = foto.src")

    # Un menú abierto, con el desplazamiento a medias; delante aparece otro escritorio y cambia el nombre de este.
    await tarjeta.locator("summary[aria-label='Más opciones']").click()
    await p.wait_for_timeout(200)
    # Ninguna opción queda debajo de los botones de la tarjeta siguiente.
    tapadas = await p.evaluate(TAPADAS)
    assert not tapadas, ("tapadas en el menú", tapadas)
    await p.evaluate("""window.menu = document.querySelector('[data-id=z3] details.menu'); window.tarjeta = document.querySelector('[data-id=z3]');
      window.alto = scrollY""")
    antes = await p.evaluate("scrollY")
    cambios += [poner("z3", nombre="Renombrado"), lambda d: d["escritorios"].insert(0, {**d["escritorios"][-1], "id": "n1", "nombre": "Recién llegado"}),
                lambda d: d["recursos"].update(ram_uso=2048)]
    await refresco(p)
    assert await p.evaluate("menu.open && menu.isConnected && tarjeta.isConnected"), "el menú se ha cerrado"
    assert await p.evaluate("tarjeta.querySelector('h3').textContent") == "Renombrado"
    assert abs(await p.evaluate("scrollY") - antes) < 2, (antes, await p.evaluate("scrollY"))
    assert await p.evaluate("foto.isConnected && foto.src === fuente"), "la miniatura se ha vuelto a cargar"
    await p.screenshot(path=FOTOS / f"menu-abierto-{ancho}.png")
    # El botón conservado obedece a los datos nuevos.
    await tarjeta.get_by_role("button", name="Información").click()
    assert await p.locator("dialog[open] h3").inner_text() == "Renombrado"
    await p.screenshot(path=FOTOS / f"informacion-{ancho}.png")
    await p.keyboard.press("Escape")

    # Escribiendo en el buscador, con el cursor en medio.
    buscar = p.get_by_role("searchbox", name="Buscar escritorios")
    await buscar.fill("Equipo 1")
    await p.evaluate("window.busca = document.querySelector('[data-k=busca]'); busca.setSelectionRange(2, 4)")
    cambios.append(lambda d: d["recursos"].update(ram_uso=3072))
    await refresco(p)
    assert await p.evaluate("[busca.isConnected, busca.value, document.activeElement === busca, busca.selectionStart, busca.selectionEnd]") == [True, "Equipo 1", True, 2, 4]
    assert await p.locator("article.tarjeta").count() == 10
    await buscar.fill("")

    # El desplegable de filtros, una casilla marcada, texto seleccionado y un botón con el foco.
    await p.locator("details.filtros summary").click()
    await p.locator("[data-k=fvivo]").check()
    await p.locator("[data-k=fvivo]").uncheck()
    await p.evaluate("""window.filtros = document.querySelector('details.filtros'); document.querySelector('[data-k=fquieto]').focus();
      getSelection().selectAllChildren(document.querySelector('.cinta h1'))""")
    cambios.append(lambda d: d["recursos"].update(ram_uso=4096))
    await refresco(p)
    assert await p.evaluate("[filtros.open, document.activeElement.dataset.k, getSelection().toString()]") == [True, "fquieto", "Escritorios"]
    await p.screenshot(path=FOTOS / f"filtros-{ancho}.png")
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), "se sale a lo ancho"

    # Cambiar de estado cambia los mandos sin reaprovechar el botón anterior.
    await p.locator("details.filtros summary").click()
    await p.evaluate("window.iniciar = document.querySelector('[data-id=z3] .mando button')")
    cambios.append(poner("z3", estado="listo"))
    await refresco(p)
    assert await p.evaluate("!iniciar.isConnected")
    assert await tarjeta.locator(".mando button").all_inner_texts() == ["Parar", "Abrir"]
    # La tabla: el menú de una fila también aguanta.
    await p.locator("[data-k=vista]").click()
    fila = p.locator("tr[data-id=z3]")
    await fila.locator("summary[aria-label='Más opciones']").click()
    await p.evaluate("window.menu = document.querySelector('tr[data-id=z3] details.menu')")
    cambios.append(poner("z3", nombre="En la tabla"))
    await refresco(p)
    assert await p.evaluate("menu.open && menu.isConnected")
    assert "En la tabla" in await fila.inner_text()
    await p.screenshot(path=FOTOS / f"tabla-{ancho}.png")
    await c.close()


async def vistas(navegador, url, sesiones, ancho):
    """Todas las vistas se pintan y se refrescan sin errores; y las dos con manejadores propios siguen respondiendo."""
    for rol in ("admin", "docente", "alumno"):
        cambios = []
        c, p = await nueva(navegador, url, sesiones[rol], cambios, ancho)
        await p.goto(url + "/")
        await p.wait_for_selector("nav a")
        rutas = await p.evaluate("[...document.querySelectorAll('.lado nav a')].map((a) => a.getAttribute('href'))")
        vistos = {}
        for n, r in enumerate(rutas + (["#despliegues/d1"] if rol == "docente" else [])):
            await p.evaluate("(r) => { location.hash = r; }", r)
            await p.wait_for_timeout(350)
            await p.evaluate("window.cinta = document.querySelector('main .cinta')")
            cambios.append(lambda d, n=n: d.update(prueba=n))        # datos distintos: se repinta
            await refresco(p)
            assert await p.evaluate("!cinta || cinta.isConnected"), (rol, r)
            assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"), (rol, r, "se sale a lo ancho")
            await p.screenshot(path=FOTOS / f"vista-{rol}-{r.strip('#').replace('/', '-') or 'escritorios'}-{ancho}.png")
            vistos[r] = await menus(p, (rol, r, ancho))
        print(rol, ancho, "menús", {r: n for r, n in vistos.items() if n})
        if rol == "admin":
            assert vistos.get("#plantillas", 0) >= 9 and vistos.get("#redes", 0) >= 3, vistos
        if "#reservas" in rutas and rol == "docente":
            await p.evaluate("location.hash = 'reservas'")
            await p.wait_for_selector(".cal-dia:not(.pasado)")
            await refresco(p)
            cambios.append(lambda d: d.update(prueba=-1))
            await refresco(p)
            # Un hueco libre del calendario, después de repintarlo: abre el diálogo de reservar.
            dia = p.locator(".cal-dia:not(.pasado)").last
            await dia.scroll_into_view_if_needed()
            caja = await dia.bounding_box()
            await dia.click(position={"x": caja["width"] / 2, "y": caja["height"] - 10})     # lo más tarde del día: más arriba puede haber pasado ya
            await p.wait_for_selector("dialog[open] form")
            await p.keyboard.press("Escape")
        if "#servidor" in rutas:
            await p.evaluate("location.hash = 'servidor'")
            try:
                await p.wait_for_selector(".graficas figure", timeout=4000)
                await p.evaluate("window.dibujo = document.querySelector('.graficas figure')")
                await refresco(p)
                assert await p.evaluate("dibujo.isConnected")
            except Exception as x:
                print("sin gráficas en «Servidor»:", type(x).__name__)
        await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for ancho in (1280, 390):
                await escritorios(navegador, url, sesiones["docente"], ancho)
                await vistas(navegador, url, sesiones, ancho)
                print("bien a", ancho)
            await navegador.close()
    assert not ERRORES, ERRORES
    print("Refresco fino: bien")

asyncio.run(main())
