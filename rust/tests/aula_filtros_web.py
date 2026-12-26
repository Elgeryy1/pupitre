"""El aula en el navegador, contra el portal de Rust: buscar, filtrar, a quién va el mensaje y pasar de pantalla con las flechas.
La pantalla de cada escritorio es de mentira. Necesita Playwright y Chromium:
  NAV=…/chrome OUT=/carpeta/capturas python rust/tests/aula_filtros_web.py rust/target/debug/pupitre"""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playwright.async_api import async_playwright
from solo_base import portales, rust

os.environ["VDI_PRUEBA_SIN_REPASOS"] = "1"
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"          # para mirar la base con el portal en marcha
OUT = Path(os.environ.get("OUT") or "target/fotos-aula_filtros")
OUT.mkdir(parents=True, exist_ok=True)
ERRORES, IDS = [], {}
# La consola no carga sin el visor, que no está en el repositorio: mejor decirlo que agotar plazos.
assert (Path(__file__).resolve().parents[2] / "web/novnc/core/rfb.js").is_file(), "falta web/novnc: ./instalar.sh --solo-novnc"

# Un servidor de pantalla mínimo dentro del navegador. Cuenta las teclas que llegan al escritorio.
FALSA = r"""
(() => {
  const Real = WebSocket, W = 640, H = 400;
  window.__teclas = 0;
  function Falsa() {
    let fase = 0, buf = [], pintado = false;
    const s = { binaryType: "arraybuffer", protocol: "", readyState: 0, onopen: null, onerror: null, onmessage: null, onclose: null };
    const llega = (b) => setTimeout(() => s.onmessage?.({ data: new Uint8Array(b).buffer }), 0);
    s.close = () => { s.readyState = 3; setTimeout(() => s.onclose?.({ code: 1000, wasClean: true, reason: "" }), 0); };
    s.send = (m) => {
      buf.push(...new Uint8Array(m.buffer ? m.buffer.slice(m.byteOffset, m.byteOffset + m.byteLength) : m));
      for (;;) {
        if (fase === 0) { if (buf.length < 12) return; buf.splice(0, 12); fase = 1; llega([1, 1]); }
        else if (fase === 1) { if (!buf.length) return; buf.shift(); fase = 2; llega([0, 0, 0, 0]); }
        else if (fase === 2) { if (!buf.length) return; buf.shift(); fase = 3; llega([W >> 8, W & 255, H >> 8, H & 255, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 0, 8, 16, 0, 0, 0, 0, 0, 0, 1, 112]); }
        else {
          if (!buf.length) return;
          const k = buf[0];
          let largo = { 0: 20, 3: 10, 4: 8, 5: 6, 150: 10 }[k];
          if (k === 2) { if (buf.length < 4) return; largo = 4 + 4 * (buf[2] * 256 + buf[3]); }
          if (!largo) { buf = []; return; }
          if (buf.length < largo) return;
          if (k === 4) window.__teclas++;
          if (k === 3 && !pintado) {
            pintado = true;
            const b = new Uint8Array(16 + W * H * 4), d = new DataView(b.buffer);
            d.setUint16(2, 1); d.setUint16(8, W); d.setUint16(10, H);
            for (let i = 16; i < b.length; i += 4) b.set([40, 90, 130, 0], i);
            llega(b);
          }
          buf.splice(0, largo);
        }
      }
    };
    setTimeout(() => { s.readyState = 1; s.onopen?.({}); llega([..."RFB 003.008\n"].map((c) => c.charCodeAt(0))); }, 30);
    return s;
  }
  window.WebSocket = new Proxy(Real, { construct: (t, a) => String(a[0]).endsWith("/pantalla") ? Falsa() : new t(...a) });
})();
"""


SALIDAS = []


def base(a):
    """Cuatro personas del grupo A (una parada, una pide ayuda) y una del grupo B, que la docente no lleva."""
    docente = a.db.execute("SELECT id FROM personas WHERE usuario='docente'").fetchone()[0]
    a.hacer("INSERT INTO docencia VALUES(?,'A')", docente)
    SALIDAS[:] = [a.abrir_sesion(docente) for _ in range(3)]        # una por cada manera de irse
    a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,memoria,cpus,disco,estado,creada) VALUES('base','Base','','base.qcow2',1024,1,10,'lista',0)") \
        if not a.db.execute("SELECT 1 FROM plantillas").fetchone() else None
    plantilla = a.db.execute("SELECT id FROM plantillas").fetchone()[0]
    for ficha, nombre, grupo, estado in (("e1", "Álvaro Núñez", "A", "listo"), ("e2", "Lucía Pérez", "A", "listo"), ("e3", "Marta Gil", "A", "listo"),
                                         ("e4", "Iván Soto", "A", "apagado"), ("e9", "Ajena Ruiz", "B", "listo")):
        i = a.crear_persona(ficha, nombre, grupo, "alumno", cifrada="externa$$")[0]
        IDS[ficha] = i
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,?,?,?,?,1024,1,'aislada',?,0)",
                ficha, "Práctica " + ficha, i, docente, plantilla, ficha, "vdi-" + ficha, estado)
    a.hacer("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(?,'e2',unixepoch())", IDS["e2"])


async def hasta(p, js):
    # La política de seguridad de la página no deja evaluar texto en un bucle: se pregunta desde fuera.
    for _ in range(100):
        if await p.evaluate(js):
            return
        await p.wait_for_timeout(100)
    raise AssertionError(("no llega", js, ERRORES, await p.inner_text("body")))


async def pagina(navegador, url, sesion, ancho=1280, alto=800):
    c = await navegador.new_context(viewport={"width": ancho, "height": alto}, reduced_motion="reduce")
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])

    async def por_fuera(ruta):
        try:
            if ruta.request.url.endswith("/miniatura"):          # sin máquinas no hay capturas
                await ruta.fulfill(status=204)
            else:
                await ruta.fulfill(response=await ruta.fetch(max_retries=3))
        except Exception:
            pass
    await c.route("**/*", por_fuera)
    await c.add_init_script(FALSA)
    p = await c.new_page()
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    # La consola pregunta por Windows, avisos y exámenes en cualquier escritorio: 404 cuando no toca, ya pasaba
    p.on("console", lambda m: m.type == "error" and not any(x in str(m.location.get("url")) for x in ("/api/windows/", "/api/equipos/", "/api/examenes/escritorio/", "/api/red-viva/escritorio/")) and ERRORES.append(m.text + " " + str(m.location.get("url"))))
    return c, p


async def nombres(p):
    return await p.eval_on_selector_all("main .puesto .quien", "l=>l.map(x=>x.textContent).sort()")


async def ven(p, *quien):
    for _ in range(80):
        if await nombres(p) == sorted(quien):
            return
        await p.wait_for_timeout(100)
    raise AssertionError((await nombres(p), quien))


def filas(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


async def ancho_bien(p):
    ancho, ventana = await p.evaluate("[document.documentElement.scrollWidth,innerWidth]")
    assert ancho <= ventana, (ancho, ventana)


def chip(p, texto):
    return p.locator(".estados button", has_text=texto)


TODOS = ("Álvaro Núñez", "Lucía Pérez", "Marta Gil", "Iván Soto")


async def main():
    async with portales(base) as (_, _, datos, sesiones), async_playwright() as pw:
        async with rust(datos) as url:
            # Chromium corta los WebSocket a la propia máquina si la página se sirve por fuera de él
            nav = await pw.chromium.launch(executable_path=os.environ.get("NAV"), args=["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests"])
            c, p = await pagina(nav, url, sesiones["docente"])
            await p.goto(url + "/#aula")
            await ven(p, *TODOS)
            # Buscar sin tildes ni mayúsculas, escribiendo de verdad: el foco aguanta cada repintado
            await p.locator("[data-k=busca]").press_sequentially("alvaro nun", delay=30)
            await ven(p, "Álvaro Núñez")
            await p.locator("[data-k=busca]").fill("PRÁCTICA E3")
            await ven(p, "Marta Gil")
            await p.locator("[data-k=busca]").fill("ajena")
            await ven(p)
            await p.get_by_role("button", name="Quitar filtro").click()
            await ven(p, *TODOS)
            await chip(p, "Parados").click()
            await ven(p, "Iván Soto")
            await chip(p, "Piden ayuda").click()
            await ven(p, "Lucía Pérez")
            await p.wait_for_timeout(3500)                       # un refresco no lo quita
            await ven(p, "Lucía Pérez")
            await p.reload()
            await ven(p, "Lucía Pérez")
            assert await chip(p, "Piden ayuda").get_attribute("aria-pressed") == "true"
            assert "Se ve 1 de 4" in await p.inner_text(".filtrado")
            await p.screenshot(path=OUT / "1-filtrado.png", full_page=True)

            # El mensaje a la clase va a todos; solo a los filtrados si se marca
            await p.get_by_role("button", name="Mensaje", exact=True).click()
            await p.get_by_label("Mensaje", exact=True).fill("para todos")
            await p.screenshot(path=OUT / "2-mensaje.png")
            await p.get_by_role("button", name="Enviar", exact=True).click()
            await hasta(p, "!document.querySelector('dialog[open]')")
            await p.get_by_role("button", name="Mensaje", exact=True).click()
            await p.get_by_label("Mensaje", exact=True).fill("solo filtro")
            await p.get_by_label("Enviarlo solo a la persona del filtro").check()
            await p.get_by_role("button", name="Enviar", exact=True).click()
            await hasta(p, "!document.querySelector('dialog[open]')")
            assert {f[0] for f in filas(datos, "SELECT persona FROM mensajes WHERE texto='para todos'")} == {IDS[x] for x in ("e1", "e2", "e3", "e4")}
            assert filas(datos, "SELECT persona FROM mensajes WHERE texto='solo filtro'") == [(IDS["e2"],)]
            # Atención sigue siendo para toda la clase, con o sin filtro
            await p.get_by_role("button", name="Atención").click()
            await chip(p, "Bloqueados").wait_for()
            assert (await chip(p, "Bloqueados").inner_text()).split()[-1] == "4"
            await p.get_by_role("button", name="Soltar", exact=True).click()
            await chip(p, "Bloqueados").wait_for(state="detached")

            # En grande: flechas y botones, solo por las que se veían en marcha
            await chip(p, "En marcha").click()
            await ven(p, "Álvaro Núñez", "Lucía Pérez", "Marta Gil")
            orden = await p.eval_on_selector_all("main .puesto .quien", "l=>l.map(x=>x.textContent)")
            await p.get_by_role("button", name="Mirar la pantalla de " + orden[0]).click()
            barra = p.locator(".recorrido")

            async def estoy(n):
                for _ in range(80):
                    if await barra.count() and f"{orden[n]} · {n + 1} de 3" in await barra.inner_text():
                        await p.wait_for_selector("#pantalla canvas")
                        await hasta(p, "document.body.classList.contains('solo-mira')")
                        return
                    await p.wait_for_timeout(100)
                raise AssertionError((n, orden, p.url, ERRORES, await p.inner_text("body")))
            await estoy(0)
            await p.keyboard.press("ArrowRight")
            await estoy(1)
            await p.keyboard.press("ArrowRight")
            await estoy(2)
            await p.keyboard.press("ArrowRight")
            await estoy(0)                                       # da la vuelta
            await p.keyboard.press("ArrowLeft")
            await estoy(2)
            await p.get_by_role("button", name="Pantalla siguiente").click()
            await estoy(0)
            await p.screenshot(path=OUT / "3-grande.png")
            # Controlando, las flechas son del escritorio
            aqui = p.url
            await p.get_by_role("button", name="Controlar").click()
            await hasta(p, "document.body.classList.contains('controlando')")
            await p.locator("#pantalla canvas").click()
            await p.keyboard.press("ArrowRight")
            await hasta(p, "window.__teclas>=2")
            await p.wait_for_timeout(500)
            assert p.url == aqui
            await p.locator("#titulo").click()                   # ni con el foco fuera de la pantalla
            await p.keyboard.press("ArrowLeft")
            await p.wait_for_timeout(500)
            assert p.url == aqui
            await p.get_by_role("button", name="Solo mirar").click()
            await hasta(p, "document.body.classList.contains('solo-mira')")
            # Ni a quien está escribiendo
            await p.get_by_role("button", name="Mensaje", exact=True).click()
            campo = p.get_by_label("Mensaje", exact=True).and_(p.locator("input"))
            await campo.fill("hola")
            await p.keyboard.press("ArrowLeft")
            await p.wait_for_timeout(500)
            assert p.url == aqui and await campo.evaluate("e=>e.selectionStart") == 3
            await p.keyboard.press("Escape")
            await p.get_by_role("button", name="Descartar").click()
            await p.locator("#opciones").click()                  # tampoco en un desplegable
            await p.locator("#calidad").focus()
            await p.keyboard.press("ArrowLeft")
            await p.wait_for_timeout(500)
            assert p.url == aqui
            await p.locator("#opciones").click()
            await p.locator("#volver").click()
            await ven(p, "Álvaro Núñez", "Lucía Pérez", "Marta Gil")      # el filtro sigue
            await c.close()

            # Quien no puede: ni recorrido ni pantalla ajena
            c, p = await pagina(nav, url, sesiones["alumno"])
            await p.goto(url + "/consola?id=e1&aula=1")
            await p.get_by_text("Este escritorio no está disponible").wait_for()
            assert await p.locator(".recorrido").count() == 0
            r = await p.evaluate("async()=>(await fetch('/api/escritorios/e1/aula')).status")
            assert r in (403, 404), r
            await c.close()
            ERRORES[:] = [x for x in ERRORES if "/api/escritorios/e1/aula" not in x]

            # Móvil
            c, p = await pagina(nav, url, sesiones["docente"], 390, 780)
            await p.goto(url + "/#aula")
            await ven(p, *TODOS)
            await ancho_bien(p)
            await p.screenshot(path=OUT / "4-movil.png", full_page=True)
            await chip(p, "Sin abrir").click()
            await ven(p, "Álvaro Núñez", "Lucía Pérez", "Marta Gil")
            await ancho_bien(p)
            await p.screenshot(path=OUT / "5-movil-filtrado.png", full_page=True)
            await p.locator("main .puesto button.toca").first.click()
            await p.wait_for_selector(".recorrido")
            await p.wait_for_selector("#pantalla canvas")
            await p.wait_for_timeout(700)
            await ancho_bien(p)
            await p.screenshot(path=OUT / "6-movil-grande.png")
            await c.close()
            # Al salir, o si la sesión caduca, no queda en la pestaña ningún nombre: ni el filtro ni el recorrido
            quedan = "['aula-filtro','aula-recorrido'].filter(k=>sessionStorage.getItem(k)!==null)"
            for como, ficha in zip(("salir", "caduca", "recarga"), SALIDAS):
                c, p = await pagina(nav, url, ficha)
                await p.goto(url + "/#aula")
                await ven(p, *TODOS)
                await p.locator("[data-k=busca]").fill("alvaro")
                await ven(p, "Álvaro Núñez")
                await p.locator("main .puesto button.toca").click()
                await p.wait_for_selector(".recorrido")
                await p.locator("#volver").click()
                await ven(p, "Álvaro Núñez")
                assert len(await p.evaluate(quedan)) == 2
                if como == "salir":
                    await p.get_by_role("button", name="Salir").click()
                else:
                    await c.clear_cookies()                       # el servidor ya no reconoce a nadie
                    if como == "recarga":
                        await p.reload()
                await p.get_by_role("button", name="Entrar").wait_for()
                assert await p.evaluate(quedan) == [], (como, await p.evaluate(quedan))
                await c.close()
            ERRORES[:] = [x for x in ERRORES if "401" not in x]
            await nav.close()
    assert not ERRORES, ERRORES
    print("Aula con filtros y flechas: bien")

if __name__ == "__main__":
    asyncio.run(main())
