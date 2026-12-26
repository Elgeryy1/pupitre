"""Accesibilidad de la web en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] [AXE=/ruta/axe.min.js] python3 tests/accesibilidad_web.py target/debug/pupitre

Con AXE se pasa además axe-core (MPL-2.0), una herramienta aparte que no va en el repositorio.
Junta todos los fallos y al final sale mal si hay alguno.
Con LENTO=2 cada respuesta del portal tarda 2 s en llegar al navegador: lo que la prueba espera tiene que ser lo que pasa, no un plazo."""
import asyncio
import os
import time
from pathlib import Path
import sys

from aula_solo import gente
from solo_base import portales, rust
from playwright.async_api import async_playwright

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-accesibilidad")
AXE = os.environ.get("AXE")
LENTO = float(os.environ.get("LENTO") or 0)
FALLOS = {}                 # (clase, qué) -> primer sitio donde se vio


def mal(clase, que, donde):
    FALLOS.setdefault((clase, str(que)), str(donde))


def preparar(a):
    gente(a)
    for n in range(4):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,3,3,'base',?,?,1024,1,'aislada','apagado',0)",
                f"z{n}", f"Equipo de laboratorio de redes {n}", f"z{n}", f"vdi-z{n}")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('p0','Plantilla de ofimática','vdi-base','lista',0)")
    a.hacer("UPDATE plantillas SET nombre='Debian 13 con escritorio ligero para clase' WHERE id='base'")
    a.crear_persona("largo", "Maximiliano Fernández-Villaverde", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('maxi','Puesto de Maximiliano',(SELECT id FROM personas WHERE usuario='largo'),3,'base','maxi','vdi-maxi',8192,4,'internet','listo',0)")
    a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,creado) VALUES('Red de prácticas','grupo',3,'general','A','10.9.0.0/24',0)")


# Controles sin nombre, según el árbol de accesibilidad de Chromium (lo que recibe un lector de pantalla).
CON_NOMBRE = {"button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "slider", "spinbutton", "listbox", "menuitem", "tab",
              "dialog", "alertdialog", "progressbar", "table", "DisclosureTriangle", "img", "navigation"}


async def sin_nombre(p, cdp, donde):
    arbol = (await cdp.send("Accessibility.getFullAXTree"))["nodes"]
    for n in arbol:
        rol = n.get("role", {}).get("value")
        if n.get("ignored") or rol not in CON_NOMBRE or rol in ("table", "navigation") or (n.get("name", {}).get("value") or "").strip():
            continue
        try:
            o = await cdp.send("DOM.resolveNode", {"backendNodeId": n["backendDOMNodeId"]})
            r = await cdp.send("Runtime.callFunctionOn", {"objectId": o["object"]["objectId"], "returnByValue": True,
                                                          "functionDeclaration": "function(){return this.outerHTML?.slice(0,140) || this.nodeName}"})
            que = r["result"]["value"]
        except Exception:
            que = "?"
        mal("sin nombre", f"{rol}: {que}", donde)


# Contraste WCAG 1.4.3 (texto) sobre el fondo que de verdad queda detrás. Lo que va sobre una foto o un degradado se deja.
CONTRASTE = r"""() => {
  const lienzo = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const color = (c) => { lienzo.clearRect(0, 0, 1, 1); lienzo.fillStyle = "#000"; lienzo.fillStyle = c; lienzo.fillRect(0, 0, 1, 1); const d = lienzo.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const sobre = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => [0.2126, 0.7152, 0.0722].reduce((s, k, i) => { const x = c[i] / 255; return s + k * (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4); }, 0);
  const res = [], andar = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t; (t = andar.nextNode());) {
    const e = t.parentElement;
    if (!t.data.trim() || !e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || e.closest("button:disabled, .visor, option")) continue;
    const d = document.querySelector("dialog[open]"); if (d && !d.contains(e)) continue;
    const r = document.createRange(); r.selectNodeContents(t); const c = r.getBoundingClientRect(); if (c.width < 2 || c.height < 2) continue;
    const capas = []; let foto = false, alfa = 1;
    for (let x = e; x; x = x.parentElement) {
      const s = getComputedStyle(x); if (s.backgroundImage !== "none") foto = true; alfa *= +s.opacity;
      const f = color(s.backgroundColor); if (f[3]) capas.push(f);
      if (f[3] === 1 || x.tagName === "DIALOG") break;
    }
    if (foto) continue;
    let fondo = color(getComputedStyle(document.body).backgroundColor);
    for (const f of capas.reverse()) fondo = sobre(f, fondo);
    const s = getComputedStyle(e), tinta = color(s.color), delante = sobre([tinta[0], tinta[1], tinta[2], tinta[3] * alfa], fondo);
    const [a, b] = [lum(delante), lum(fondo)].sort((x, y) => y - x), razon = (a + 0.05) / (b + 0.05);
    const px = parseFloat(s.fontSize), grande = px >= 24 || px >= 18.66 && +s.fontWeight >= 700;
    if (razon < (grande ? 3 : 4.5)) res.push(`${e.tagName.toLowerCase()}.${e.className} «${t.data.trim().slice(0, 30)}» ${razon.toFixed(2)} (${delante.slice(0, 3).map(Math.round)} sobre ${fondo.slice(0, 3).map(Math.round)})`);
  }
  return res;
}"""

# Nada se sale de la página ni queda fuera sin poder llegar (WCAG 1.4.10). Las tablas y el calendario pueden tener su propio desplazamiento.
DESBORDE = r"""() => {
  const res = [], doc = document.documentElement, d = document.querySelector("dialog[open]");
  if (doc.scrollWidth > innerWidth + 1) res.push("la página se sale " + (doc.scrollWidth - innerWidth) + " px");
  const raiz = d || document.body;
  if (d && d.scrollWidth > d.clientWidth + 1) res.push("el diálogo se sale " + (d.scrollWidth - d.clientWidth) + " px");
  for (const t of raiz.querySelectorAll(".tabla")) if (t.checkVisibility() && t.scrollWidth > t.clientWidth + 1 && getComputedStyle(t).overflowX === "visible") res.push("la tabla se sale de su caja " + (t.scrollWidth - t.clientWidth) + " px");
  for (const e of raiz.querySelectorAll("button, a[href], input, select, textarea, summary, h1, h2, h3, p, th, td, dd, dt, label")) {
    if (!e.checkVisibility({ visibilityProperty: true }) || e.closest("#tactil, .tactil")) continue;
    const c = e.getBoundingClientRect(); if (!c.width) continue;
    let desplaza = false, tapa = null;
    for (let x = e.parentElement; x && x !== document.body; x = x.parentElement) {
      const s = getComputedStyle(x), k = x.getBoundingClientRect();
      if (/auto|scroll/.test(s.overflowX)) { desplaza = true; break; }
      if (/hidden|clip/.test(s.overflowX) && (c.right > k.right + 2 || c.left < k.left - 2) && !/ellipsis/.test(getComputedStyle(e).textOverflow)) tapa = x;
    }
    if (desplaza) continue;
    const nombre = `${e.tagName.toLowerCase()}.${e.className} «${(e.textContent || e.getAttribute("aria-label") || "").trim().slice(0, 30)}»`;
    if (tapa) res.push(nombre + " cortado por " + tapa.tagName.toLowerCase() + "." + tapa.className);
    else if (c.right > innerWidth + 1 || c.left < -1) res.push(nombre + " fuera de la pantalla");
    // Un botón cuyo texto no le cabe.
    if (e.tagName === "BUTTON" && e.scrollWidth > e.clientWidth + 2 && !e.classList.contains("toca")) res.push(nombre + " no le cabe el texto");
  }
  return res;
}"""

# Se puede pulsar con el ratón pero no con el teclado. El hueco del calendario tiene el botón «Reservar».
SOLO_RATON = r"""() => [...document.querySelectorAll("body *")].filter((e) => (e._m?.click || getComputedStyle(e).cursor === "pointer" && getComputedStyle(e.parentElement).cursor !== "pointer")
  && !e.matches(".cal-dia") && !e.matches("button, a[href], input, select, textarea, summary, label, [tabindex]") && !e.closest("button, a[href], summary, label") && !e.querySelector("button, a[href], input") && e.checkVisibility())
  .map((e) => e.tagName.toLowerCase() + "." + e.className)"""

# WCAG 1.4.12: con más separación entre letras, palabras y líneas no se pierde nada.
SEPARADA = "*{line-height:1.5!important;letter-spacing:.12em!important;word-spacing:.16em!important}p{margin-bottom:2em!important}"

# Para nombrar lo que tiene el foco y saber si se ve.
ENFOCADO = r"""() => { const e = document.activeElement; if (!e || e === document.body) return null;
  const c = e.getBoundingClientRect(), s = getComputedStyle(e), mira = (x, y) => { const q = document.elementFromPoint(x, y); return q && (e === q || e.contains(q) || q.contains(e) || e.labels && [...e.labels].some((l) => l.contains(q))); };
  return { que: `${e.tagName.toLowerCase()}.${e.className} «${(e.getAttribute("aria-label") || e.textContent || e.name || "").trim().slice(0, 30)}»`,
    marca: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 || e.matches("h2[tabindex], h3[tabindex]"),
    visible: c.width > 1 && c.height > 1 && c.bottom > 0 && c.top < innerHeight && c.right > 0 && c.left < innerWidth && [[c.left + c.width / 2, c.top + c.height / 2], [c.left + 3, c.top + 3], [c.right - 3, c.bottom - 3]].some(([x, y]) => mira(x, y)) }; }"""


async def nueva(navegador, url, sesion, ancho, alto=800, tema="light", cambios=None):
    c = await navegador.new_context(viewport={"width": ancho, "height": alto}, reduced_motion="reduce", color_scheme=tema, bypass_csp=True)
    if sesion:
        await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])
    if cambios is not None:
        async def estado(ruta):
            r = await ruta.fetch()
            d = await r.json()
            for f in cambios:
                f(d)
            await ruta.fulfill(response=r, json=d)
        await c.route("**/api/estado", estado)
    p = await c.new_page()
    p.on("pageerror", lambda x: mal("error de JavaScript", x, "consola del navegador"))
    p.pendientes = {}                                # petición -> cuándo salió
    p.on("request", lambda x: "/api/" in x.url and p.pendientes.__setitem__(x, time.monotonic()))
    for fin in ("requestfinished", "requestfailed"):
        p.on(fin, lambda x: p.pendientes.pop(x, None))
    if LENTO:
        async def tarde(ruta):
            await asyncio.sleep(LENTO)
            await ruta.fallback()
        await c.route("**/api/**", tarde)
    return c, p


async def foto(p, nombre):
    await p.screenshot(path=str(FOTOS / (nombre.replace("/", "-").replace("#", "") + ".png")))


async def rutas(p):
    await p.wait_for_selector("nav a")
    return await p.evaluate("[...document.querySelectorAll('.lado nav a')].map((a) => a.getAttribute('href'))")


async def ir(p, r):
    await p.evaluate("(r) => { location.hash = r; }", r)
    await p.wait_for_timeout(300)


async def axe(p, donde):
    if not AXE:
        return
    await p.add_script_tag(path=AXE)
    res = await p.evaluate("""async () => (await axe.run(document, { resultTypes: ["violations"], runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"] })).violations
      .flatMap((v) => v.nodes.map((n) => [v.id, v.help, n.html.slice(0, 120)]))""")
    for i, ayuda, html in res:
        if i not in ("color-contrast", "region", "heading-order"):      # el contraste se mide aparte; los saltos de título son consejo, no norma
            mal("axe " + i, f"{ayuda}: {html}", donde)


async def mirar(p, cdp, donde, completo=True):
    await sin_nombre(p, cdp, donde)
    for x in await p.evaluate(CONTRASTE):
        mal("contraste", x, donde)
    for x in await p.evaluate(DESBORDE):
        mal("desborde", x, donde)
    for x in await p.evaluate(SOLO_RATON):
        mal("solo ratón", x, donde)
    if completo:
        await axe(p, donde)


async def paginas(navegador, url, sesiones):
    """Todas las vistas de los cuatro tipos de cuenta: a 1280 y 390 px, al 200 % y al 400 %, en claro y en oscuro."""
    for rol in ("admin", "gestor", "docente", "alumno"):
        for ancho, alto, tema in ((1280, 800, "light"), (1280, 800, "dark"), (390, 800, "light"), (640, 400, "light"), (320, 256, "light")):
            c, p = await nueva(navegador, url, sesiones[rol], ancho, alto, tema)
            await p.goto(url + "/")
            l = await rutas(p)
            cdp = await c.new_cdp_session(p)
            for r in l + ["#ayuda/primera-clase"] + (["#despliegues/d1"] if rol == "docente" else []) + (["#escritorio/e"] if rol in ("alumno", "docente") else []):
                donde = f"{rol} {r} {ancho}px {tema}"
                await ir(p, r)
                await mirar(p, cdp, donde, completo=ancho == 1280)
                await foto(p, f"{rol}-{r.strip('#') or 'escritorios'}-{ancho}-{tema}")
                if r == "#" or ancho == 1280 and tema == "light":
                    # La vista de tabla de escritorios.
                    boton = p.get_by_role("button", name="Ver como tabla")
                    if await boton.count():
                        await boton.click()
                        await mirar(p, cdp, donde + " tabla", completo=ancho == 1280)
                        await foto(p, f"{rol}-tabla-{ancho}-{tema}")
                        await p.get_by_role("button", name="Ver como tarjetas").click()
                if ancho in (1280, 390) and tema == "light":
                    estilo = await p.add_style_tag(content=SEPARADA)
                    for x in await p.evaluate(DESBORDE):
                        mal("letra separada", x, donde)
                    await estilo.evaluate("(e) => e.remove()")
            await c.close()


async def teclado(navegador, url, sesiones):
    """Solo con el tabulador: se llega a todo, se ve dónde se está y no hay trampas."""
    for rol in ("admin", "docente", "alumno"):
        for ancho in (1280, 390):
            c, p = await nueva(navegador, url, sesiones[rol], ancho)
            await p.goto(url + "/")
            for r in await rutas(p):
                donde = f"{rol} {r} {ancho}px teclado"
                await ir(p, r)
                await p.evaluate("document.activeElement?.blur(); scrollTo(0, 0)")
                await p.evaluate("""() => { window.visto = new Set(); }""")
                repetidos, salidas = 0, 0
                for _ in range(250):
                    await p.keyboard.press("Tab")
                    f = await p.evaluate(ENFOCADO)
                    if f is None:               # ha pasado del final: el siguiente tabulador empieza por arriba
                        salidas += 1
                        if salidas > 1:
                            break
                        continue
                    if await p.evaluate("() => { const e = document.activeElement; if (visto.has(e)) return true; visto.add(e); return false; }"):
                        repetidos += 1
                        if repetidos > 12:          # los campos de fecha y hora tienen varias paradas
                            break
                        continue
                    repetidos = 0
                    if not f["marca"]:
                        mal("foco sin marca", f["que"], donde)
                    if not f["visible"]:
                        mal("foco tapado o fuera", f["que"], donde)
                # Lo que se ve y debería alcanzarse pero no se ha visitado.
                for x in await p.evaluate("""() => [...document.querySelectorAll("button, a[href], input, select, textarea, summary")].filter((e) => !visto.has(e) && !e.disabled && e.checkVisibility({ visibilityProperty: true })
                    && !(e.type === "radio") && !e.closest("details:not([open]) > div, [inert]")).map((e) => e.tagName.toLowerCase() + "." + e.className + " «" + (e.getAttribute("aria-label") || e.textContent).trim().slice(0, 30) + "»")"""):
                    mal("no se llega con el tabulador", x, donde)
            await c.close()


async def refresco(p):
    async with p.expect_response("**/api/estado"):
        await p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await p.wait_for_timeout(150)


async def focos(navegador, url, sesiones):
    """El refresco, con los datos cambiados, no mueve el foco ni repite avisos."""
    for rol in ("admin", "docente", "alumno"):
        cambios = []
        c, p = await nueva(navegador, url, sesiones[rol], 1280, cambios=cambios)
        await p.goto(url + "/")
        n = 0
        for r in await rutas(p):
            donde = f"{rol} {r} refresco"
            await ir(p, r)
            await p.wait_for_timeout(400)
            total = await p.evaluate("document.querySelectorAll('#app :is(button, a[href], input, select, textarea, summary)').length")
            await p.evaluate("""() => { window.dicho = []; window.ojo?.disconnect(); const vivas = () => [...document.querySelectorAll("[role=status], [role=alert], [aria-live]")].map((e) => e.textContent.trim()).filter(Boolean);
              let antes = vivas(); window.ojo = new MutationObserver((l) => { const nuevos = l.flatMap((m) => [...m.addedNodes]).filter((x) => x.nodeType === 1);
                for (const x of nuevos) for (const v of [x, ...x.querySelectorAll("*")]) if (v.matches("[role=status], [role=alert], [aria-live]") && v.textContent.trim()) dicho.push(v.textContent.trim().slice(0, 60)); });
              ojo.observe(document.body, { childList: true, subtree: true }); }""")
            for i in range(0, total, max(1, total // 25)):
                antes = await p.evaluate("""(i) => { const e = document.querySelectorAll('#app :is(button, a[href], input, select, textarea, summary)')[i]; if (!e || !e.checkVisibility()) return null; e.focus();
                  return document.activeElement === e ? e.outerHTML.replace(/ (open|value|class|aria-expanded)="[^"]*"/g, "").slice(0, 90) : null; }""", i)
                if antes is None:
                    continue
                n += 1
                cambios.append(lambda d, n=n: d.update(prueba=n))
                await refresco(p)
                ahora = await p.evaluate("""() => { const e = document.activeElement; return e === document.body ? null : e.outerHTML.replace(/ (open|value|class|aria-expanded)="[^"]*"/g, "").slice(0, 90); }""")
                if ahora is None or ahora.split(">")[0] != antes.split(">")[0]:
                    mal("foco perdido al refrescar", antes, donde)
            for x in set(await p.evaluate("dicho")):
                mal("aviso repetido al refrescar", x, donde)
        await c.close()


DIALOGOS = r"""() => [...document.querySelectorAll("main button, .lado .cuenta-yo")].map((b, i) => [i, (b.getAttribute("aria-label") || b.textContent).trim(), !!b.closest("details"), b.disabled, b.checkVisibility() || !!b.closest("details.menu")])"""
# Actúan al momento, sin diálogo, o sacan de la página.
SIN_DIALOGO = ("Iniciar", "Parar", "Iniciar todos", "Reiniciar", "Abrir", "Imprimir", "Salir", "Descargar", "Ver como", "Hoy", "Anterior", "Siguiente", "Semana", "Día", "Ver su página", "Copiar enlace")


async def quieto(p, tras=350):
    """Hasta que el portal ha contestado a todo y la página ha tenido tiempo de pintarlo. Un diálogo que pide datos antes de abrirse
    llega cuando llega: si se sigue sin él, aparece encima del siguiente y parece que Escape no lo cierra."""
    for n in range(4):                                 # un diálogo pide sus datos y después el estado, antes de abrirse
        await p.wait_for_timeout(tras if n == 0 else 100)
        esperadas = set(p.pendientes)                 # solo las de ahora: lo que la página repite sola no se acaba nunca
        for _ in range(int(LENTO * 10) + 80):         # una de una página ya dejada puede no avisar de que ha acabado
            if not esperadas & p.pendientes.keys():
                break
            await p.wait_for_timeout(100)


async def dialogos(navegador, url, sesiones):
    """Cada diálogo al que se llega desde una vista: tiene nombre, se sale con Escape y el foco vuelve a donde estaba."""
    # Administración va la última: entre sus botones hay alguno que cierra sesiones ajenas sin preguntar.
    for rol, anchos in (("alumno", (1280,)), ("docente", (1280,)), ("admin", (1280, 390, 320))):
        for ancho in anchos[:1] if LENTO else anchos:       # con retraso, el ancho no cambia lo que se busca
            c, p = await nueva(navegador, url, sesiones[rol], ancho, 256 if ancho == 320 else 800, "dark" if ancho == 390 else "light")
            await p.goto(url + "/")
            l = await rutas(p)
            cdp = await c.new_cdp_session(p)
            vistos = set()
            for r in l:
                await p.goto(url + "/" + ("" if r == "#" else r))
                await p.wait_for_selector("nav a")
                await quieto(p, 400)
                for i, texto, en_menu, apagado, visible in await p.evaluate(DIALOGOS):
                    if apagado or not visible or texto in vistos or texto.startswith(SIN_DIALOGO):
                        continue
                    vistos.add(texto)
                    if await p.locator("dialog[open]").count():
                        await p.goto("about:blank")          # cambiar solo de ancla no lo quitaría, y fallarían todos los de después
                    if p.url == "about:blank" or await p.evaluate("location.hash") not in (r, "" if r == "#" else r):
                        await p.goto(url + "/" + ("" if r == "#" else r))
                        await p.wait_for_selector("nav a")
                        await quieto(p, 400)
                    abre = await p.evaluate("""(i) => { const b = document.querySelectorAll("main button, .lado .cuenta-yo")[i]; if (!b) return false; const m = b.closest("details"); let f = b;
                      if (m) { m.open = true; f = m.querySelector("summary"); } if (!b.checkVisibility()) return false; f.focus(); window.abridor = f; b.scrollIntoView({ block: "center" }); return true; }""", i)
                    if not abre:
                        continue
                    if not en_menu:
                        await p.keyboard.press("Enter")
                    else:
                        await p.evaluate("(i) => document.querySelectorAll('main button, .lado .cuenta-yo')[i].focus()", i)
                        await p.keyboard.press("Enter")
                    await quieto(p)
                    if not await p.locator("dialog[open]").count():
                        continue
                    donde = f"{rol} {r} «{texto}» {ancho}px"
                    await mirar(p, cdp, donde, completo=ancho == 1280)
                    await foto(p, f"dialogo-{rol}-{len(vistos)}-{ancho}")
                    if not await p.evaluate("!!document.activeElement.closest('dialog')"):
                        mal("diálogo sin el foco dentro", texto, donde)
                    await p.keyboard.press("Escape")
                    await quieto(p, 200)
                    if await p.locator("dialog[open]").count():
                        mal("diálogo sin salida con Escape", texto, donde)
                        continue
                    if not await p.evaluate("!abridor.isConnected || document.activeElement === abridor"):
                        mal("foco perdido al cerrar el diálogo", await p.evaluate("document.activeElement.outerHTML.slice(0, 60)"), donde)
                    elif not await p.evaluate("document.activeElement !== document.body"):
                        mal("foco perdido al cerrar el diálogo", "queda en ningún sitio", donde)
            print(rol, ancho, "botones probados", len(vistos))
            await c.close()


async def fuera(navegador, url, sesiones):
    """La entrada y la consola."""
    for ancho, alto, tema in ((1280, 800, "light"), (1280, 800, "dark"), (390, 800, "light"), (320, 256, "light")):
        for nombre, ruta, sesion in (("entrada", "/", None), ("consola", "/consola?id=m", sesiones["docente"])):
            c, p = await nueva(navegador, url, sesion, ancho, alto, tema)
            await p.goto(url + ruta)
            await p.wait_for_timeout(1500)
            cdp = await c.new_cdp_session(p)
            donde = f"{nombre} {ancho}px {tema}"
            await mirar(p, cdp, donde, completo=ancho == 1280)
            await foto(p, f"{nombre}-{ancho}-{tema}")
            if nombre == "consola":
                for n in range(14):
                    await p.keyboard.press("Tab")
                    f = await p.evaluate(ENFOCADO)
                    if f and not f["marca"]:
                        mal("foco sin marca", f["que"], donde)
                for i in ("portapapeles", "teclado", "opciones", "manual"):
                    b = p.locator("#" + i)
                    if await b.count() and await b.is_visible():
                        await b.focus()
                        await p.keyboard.press("Enter")
                        await p.wait_for_timeout(300)
                        await mirar(p, cdp, f"{donde} {i}", completo=ancho == 1280)
                        await foto(p, f"consola-{i}-{ancho}-{tema}")
                        await p.keyboard.press("Escape")
                        await p.wait_for_timeout(200)
                        abierto = await p.evaluate("(i) => i === 'manual' ? !!document.querySelector('dialog[open]') : document.getElementById(i).getAttribute('aria-expanded') === 'true'", i)
                        if abierto:
                            mal("no se cierra con Escape", i, donde)
                        elif not await p.evaluate("(i) => document.activeElement?.id === i", i):
                            mal("foco perdido al cerrar", i, donde)
            await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    solo = os.environ.get("SOLO", "fuera paginas teclado focos dialogos").split()
    async with portales(preparar) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
            for nombre in solo:
                try:
                    await globals()[nombre](navegador, url, sesiones)
                except Exception as x:
                    mal("la prueba se ha cortado", str(x).split("\n")[0], nombre)
                print("hecho:", nombre, "fallos hasta ahora:", len(FALLOS), flush=True)
            await navegador.close()
    for (clase, que), donde in sorted(FALLOS.items()):
        print(f"[{clase}] {que}  @ {donde}")
    print("Accesibilidad:", f"{len(FALLOS)} fallos" if FALLOS else "bien")
    sys.exit(bool(FALLOS))

if __name__ == "__main__":
    asyncio.run(main())
