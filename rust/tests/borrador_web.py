"""Lo escrito no se pierde, en un navegador de verdad contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/borrador_web.py target/debug/pupitre"""
import asyncio
import json
import os
from pathlib import Path

from aula_solo import gente
from solo_base import portales, rust
from playwright.async_api import async_playwright, expect

FOTOS = Path(os.environ.get("FOTOS") or "target/fotos-borrador")
ERRORES, SESIONES = [], {}
# Lo que no puede aparecer nunca en el almacenamiento del navegador.
SECRETOS = ["S3creta-actual-99", "S3creta-nueva-99", "S3creta-directorio-99", "ssh-ed25519 AAAAsecretaCLAVE", "CODIGO-SECRETO-99", "csv-con-clave-99", "clave-rellena-99"]


def preparar(a):
    gente(a)
    a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado) VALUES('otra','Otra','Segunda','vdi-base','lista',0)")
    ids = {f["usuario"]: f["id"] for f in a.db.execute("SELECT id,usuario FROM personas")}
    for rol in ("admin", "docente"):
        SESIONES[rol] = [a.abrir_sesion(ids[rol]) for _ in range(6)]


async def nueva(navegador, url, sesion, ancho=1280, guion=None):
    c = await navegador.new_context(viewport={"width": ancho, "height": 800}, reduced_motion="reduce")
    if guion:
        await c.add_init_script(guion)
    await entrar(c, url, sesion)
    p = await c.new_page()
    p.set_default_timeout(8000)
    p.on("pageerror", lambda x: ERRORES.append(str(x)))
    p.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and ERRORES.append(m.text))
    return c, p


async def entrar(c, url, sesion):
    await c.clear_cookies()
    await c.add_cookies([{"name": "vdi_sesion", "value": sesion, "url": url}])


async def cambiar_a(c, p, url, sesion):
    """Como si otra cuenta entrara: su galleta, y sin la señal de la sesión anterior."""
    await entrar(c, url, sesion)
    await p.evaluate("localStorage.removeItem('marca')")
    await p.goto("about:blank")          # la siguiente dirección se carga entera


async def guardado(p):
    return await p.evaluate("() => Object.fromEntries([...Array(localStorage.length)].map((_, i) => [localStorage.key(i), localStorage.getItem(localStorage.key(i))]).concat([['sesion', JSON.stringify({ ...sessionStorage })]]))")


async def borradores(p):
    return {k: json.loads(v) for k, v in (await guardado(p)).items() if k.startswith("borrador:")}


async def sin_secretos(p):
    todo = json.dumps(await guardado(p), ensure_ascii=False)
    for s in SECRETOS:
        assert s not in todo, ("secreto guardado", s, todo)


async def ir(p, url, ruta):
    await p.goto(url + "/" + ruta)
    try:
        await p.wait_for_selector("nav a")
    except Exception:
        print(url, ruta, (await p.inner_text("body"))[:600], ERRORES, flush=True)
        await p.screenshot(path=FOTOS / "fallo.png")
        raise


def dialogo(p):
    return p.locator("dialog[open]").last


aviso = ".nota.borrador"


async def nombre_plantilla(p, i):
    await p.locator(f"article[data-id={i}] summary[aria-label='Más opciones']").click()
    await p.get_by_role("button", name="Nombre y descripción").click()
    return dialogo(p)


async def cerrar(p):
    await dialogo(p).get_by_role("button", name="Cancelar").click()
    await expect(p.locator("dialog[open]")).to_have_count(0)


async def cambios(navegador, url, ancho):
    """Cerrar sin querer, recargar, Escape, otro elemento, cambio en el servidor, fallo al enviar y envío bueno."""
    c, p = await nueva(navegador, url, SESIONES["admin"][0], ancho)
    await ir(p, url, "#plantillas")
    await p.evaluate("localStorage.clear()")
    d = await nombre_plantilla(p, "base")
    await expect(d.locator(aviso)).to_have_count(0)
    original = await d.locator("[name=detalle]").input_value()
    await d.locator("[name=detalle]").fill("A medio escribir")
    await cerrar(p)
    # Cerrado sin querer: vuelve, avisando.
    d = await nombre_plantilla(p, "base")
    assert await d.locator("[name=detalle]").input_value() == "A medio escribir"
    await expect(d.locator(aviso)).to_contain_text("Borrador")
    await expect(d.locator(aviso)).not_to_contain_text("Ha cambiado")
    await p.screenshot(path=FOTOS / f"borrador-{ancho}.png")
    await cerrar(p)
    # Otro elemento, el mismo formulario: nada.
    d = await nombre_plantilla(p, "otra")
    assert await d.locator("[name=detalle]").input_value() == "Segunda"
    await expect(d.locator(aviso)).to_have_count(0)
    await cerrar(p)
    # Recargar.
    await p.reload()
    await p.wait_for_selector("article.tarjeta")
    d = await nombre_plantilla(p, "base")
    assert await d.locator("[name=detalle]").input_value() == "A medio escribir"
    # «Descartar» devuelve lo que había y lo olvida.
    await d.get_by_role("button", name="Descartar").click()
    assert await d.locator("[name=detalle]").input_value() == original
    await expect(d.locator(aviso)).to_have_count(0)
    assert not await borradores(p)
    # Escape y «Descartar» en la pregunta: tampoco queda.
    await d.locator("[name=detalle]").fill("Para tirar")
    await p.keyboard.press("Escape")
    await p.get_by_role("button", name="Descartar").click()
    assert not await borradores(p)

    # El elemento cambia en el servidor mientras tanto: se dice y no se pisa.
    d = await nombre_plantilla(p, "base")
    await d.locator("[name=nombre]").fill("Mi nombre")
    await d.locator("[name=detalle]").fill("Mi descripción")
    await cerrar(p)
    r = await c.request.post(url + "/api/plantillas/base/editar", headers={"Origin": url}, data={"detalle": "Cambiada por otra persona", "nombre": "Base"})
    assert r.ok, await r.text()
    await p.reload()
    await p.wait_for_selector("article.tarjeta")
    d = await nombre_plantilla(p, "base")
    assert await d.locator("[name=detalle]").input_value() == "Cambiada por otra persona"
    assert await d.locator("[name=nombre]").input_value() == "Mi nombre"
    await expect(d.locator(aviso)).to_contain_text("Ha cambiado")
    await expect(d.locator(aviso)).to_contain_text("Mi descripción")
    assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('dialog[open]')].every((d) => d.scrollWidth <= d.clientWidth)"), "se sale a lo ancho"
    await p.screenshot(path=FOTOS / f"cambiado-{ancho}.png")
    await d.get_by_role("button", name="Poner lo mío").click()
    assert await d.locator("[name=detalle]").input_value() == "Mi descripción"

    # El envío falla (no hay conexión): no se repite solo, y lo escrito sigue.
    envios = []

    async def cortar(ruta):
        envios.append(1)
        await ruta.abort()
    await p.route("**/api/plantillas/base/editar", cortar)
    await d.get_by_role("button", name="Guardar").click()
    await expect(d.get_by_role("alert")).to_contain_text("No hay conexión")
    await p.reload()
    await p.wait_for_selector("article.tarjeta")
    d = await nombre_plantilla(p, "base")
    await expect(d.locator(aviso)).to_contain_text("no se llegó a confirmar")
    assert await d.locator("[name=nombre]").input_value() == "Mi nombre"
    await p.wait_for_timeout(1500)
    assert len(envios) == 1, ("se ha mandado solo", envios)
    await p.unroute("**/api/plantillas/base/editar")
    # Un «no» del servidor no es un envío dudoso.
    await p.route("**/api/plantillas/base/editar", lambda ruta: ruta.fulfill(status=409, json={"error": "Ahora no."}))
    await d.get_by_role("button", name="Guardar").click()
    await expect(d.get_by_role("alert")).to_contain_text("Ahora no.")
    assert [b["n"] for b in (await borradores(p)).values()] == [False]
    await p.unroute("**/api/plantillas/base/editar")
    # Ahora sí entra, y el borrador se borra.
    await d.get_by_role("button", name="Guardar").click()
    await expect(p.locator("dialog[open]")).to_have_count(0)
    assert not await borradores(p)
    d = await nombre_plantilla(p, "base")
    await expect(d.locator(aviso)).to_have_count(0)
    await c.close()


async def personas(navegador, url, ancho):
    """Caduca la sesión, otra cuenta en el mismo navegador, salir a propósito y las horas."""
    c, p = await nueva(navegador, url, SESIONES["admin"][1], ancho)
    otro, admin = SESIONES["admin"][2], SESIONES["docente"][0]
    await ir(p, url, "#personas")
    await p.evaluate("localStorage.clear()")
    await p.get_by_role("button", name="Nueva cuenta").click()
    await dialogo(p).locator("[name=nombre]").fill("Persona a medias")
    # La sesión se cae sola (se cierra desde fuera) con el diálogo abierto.
    fuera = await navegador.new_context()
    await entrar(fuera, url, SESIONES["admin"][1])
    r = await fuera.request.post(url + "/api/salir", headers={"Origin": url}, data={})
    assert r.ok
    await p.wait_for_selector(".puerta", timeout=15000)
    assert len(await borradores(p)) == 1
    # Entra otra cuenta en el mismo navegador: no lo ve.
    await cambiar_a(c, p, url, admin)
    await ir(p, url, "#personas")
    assert len(await borradores(p)) == 1
    boton = p.get_by_role("button", name="Nueva cuenta")
    if await boton.count():
        await boton.click()
        assert await dialogo(p).locator("[name=nombre]").input_value() == ""
        await expect(dialogo(p).locator(aviso)).to_have_count(0)
    # La misma persona, sí.
    await cambiar_a(c, p, url, otro)
    await ir(p, url, "#personas")
    await p.get_by_role("button", name="Nueva cuenta").click()
    assert await dialogo(p).locator("[name=nombre]").input_value() == "Persona a medias"
    await cerrar(p)
    # A las pocas horas ya no.
    await p.evaluate("""() => { for (const k of Object.keys(localStorage)) if (k.startsWith('borrador:')) { const d = JSON.parse(localStorage[k]); d.t -= 7 * 3600e3; localStorage[k] = JSON.stringify(d); } }""")
    await p.get_by_role("button", name="Nueva cuenta").click()
    await expect(dialogo(p).locator(aviso)).to_have_count(0)
    assert await dialogo(p).locator("[name=nombre]").input_value() == ""
    # Salir a propósito se lleva todo lo de esta persona, y solo lo suyo.
    await dialogo(p).locator("[name=nombre]").fill("Otra a medias")
    await cerrar(p)
    await p.evaluate("localStorage.setItem('borrador:999.ajena:x', JSON.stringify({ t: Date.now(), v: [] }))")
    await p.get_by_role("button", name="Salir").click()
    await p.wait_for_selector(".puerta")
    assert list(await borradores(p)) == ["borrador:999.ajena:x"]
    await fuera.close()
    await c.close()


async def secretos(navegador, url, ancho):
    c, p = await nueva(navegador, url, SESIONES["admin"][3], ancho)
    await ir(p, url, "#plantillas")
    await p.evaluate("localStorage.clear()")
    # Cambiar la contraseña.
    await p.get_by_role("button", name="Admin Administración").click() if await p.get_by_role("button", name="Admin Administración").count() else await p.locator(".cuenta-yo").click()
    await p.get_by_role("button", name="Cambiar contraseña").click()
    await dialogo(p).locator("[name=actual]").fill("S3creta-actual-99")
    await dialogo(p).locator("[name=nueva]").fill("S3creta-nueva-99")
    await dialogo(p).locator("[name=otra]").fill("S3creta-nueva-99")
    await sin_secretos(p)
    await cerrar(p)
    # Un proveedor de acceso: lo normal se guarda; la contraseña de la cuenta de servicio, no.
    await ir(p, url, "#acceso")
    await p.get_by_role("button", name="Añadir").first.click()
    await p.get_by_role("button", name="Usuario y contraseña del directorio").click() if await p.get_by_role("button", name="Usuario y contraseña del directorio").count() else await p.locator(".elige-forma button").first.click()
    d = dialogo(p)
    await d.locator("[name=servidor]").fill("ldap.ejemplo.invalid")
    await d.locator("[name=secreto]").fill("S3creta-directorio-99")
    await d.get_by_role("button", name="Añadir regla").click() if await d.get_by_role("button", name="Añadir regla").is_visible() else None
    await sin_secretos(p)
    assert "ldap.ejemplo.invalid" in json.dumps(await borradores(p))
    await cerrar(p)
    # Claves que no son de tipo contraseña, marcadas a mano o por su nombre; archivos y un CSV de cuentas.
    await p.evaluate("""async () => { const { dialogo, formulario } = await import('/web/nucleo.js');
      dialogo('Prueba de claves', formulario([['clave', 'Clave pública', { filas: 2 }], ['pegado', 'Pegado', { secreto: true }], ['codigo', 'Código'], ['x', 'Contraseña temporal'], ['y', 'Token'],
        ['archivo', 'Archivo', { type: 'file', required: false }], ['libre', 'Libre']], 'Enviar', async () => {})); }""")
    d = dialogo(p)
    for n, v in (("clave", SECRETOS[3]), ("pegado", SECRETOS[6]), ("codigo", SECRETOS[4]), ("x", SECRETOS[1]), ("y", SECRETOS[6])):
        await d.locator(f"[name={n}]").fill(v)
    await d.locator("[name=archivo]").set_input_files({"name": "secreto.txt", "mimeType": "text/plain", "buffer": b"nada"})
    await d.locator("[name=libre]").fill("esto sí")
    await sin_secretos(p)
    assert "esto sí" in json.dumps(await borradores(p), ensure_ascii=False) and "secreto.txt" not in json.dumps(await guardado(p))
    await cerrar(p) if await d.get_by_role("button", name="Cancelar").count() else await p.evaluate("document.querySelector('dialog[open]').close()")
    await ir(p, url, "#personas")
    await p.locator("details[data-k=csv] summary").click()
    await p.get_by_role("button", name="Crear cuentas desde un CSV").click()
    await dialogo(p).locator("textarea").fill("usuario;nombre;clave\nuno;Uno;csv-con-clave-99")
    await sin_secretos(p)
    await c.close()


async def formas(navegador, url, ancho):
    """Filas que se añaden, casillas de compartir y un formulario escrito a mano."""
    c, p = await nueva(navegador, url, SESIONES["admin"][4], ancho)
    await ir(p, url, "#despliegues")
    await p.evaluate("localStorage.clear()")

    async def nuevo():
        await p.get_by_role("button", name="Nuevo despliegue").first.click()
        return dialogo(p)
    d = await nuevo()
    await d.locator("[name=nombre]").first.fill("Redes de a dos")
    await d.get_by_role("button", name="Añadir otro escritorio por persona").click()
    await d.locator(".caja.pieza").nth(1).locator("[name=nombre]").fill("El servidor")
    await d.locator(".caja.pieza").nth(1).locator("[name=ram]").select_option("4096")
    await d.locator("[name=restaurable]").uncheck()
    await p.reload()
    await p.wait_for_selector("nav a")
    d = await nuevo()
    await expect(d.locator(".caja.pieza")).to_have_count(2)
    assert await d.locator(".caja.pieza").nth(1).locator("[name=nombre]").input_value() == "El servidor"
    assert await d.locator(".caja.pieza").nth(1).locator("[name=ram]").input_value() == "4096"
    assert not await d.locator("[name=restaurable]").is_checked()
    await p.screenshot(path=FOTOS / f"despliegue-{ancho}.png")
    await d.get_by_role("button", name="Descartar").click()
    await expect(d.locator(".caja.pieza")).to_have_count(1)
    assert await d.locator("[name=restaurable]").is_checked() and not await borradores(p)
    await cerrar(p)
    # El editor de prácticas: criterios añadidos, con campos que dependen de lo que se elige.
    await ir(p, url, "#practicas")

    async def practica():
        await p.get_by_role("button", name="Nueva práctica").first.click()
        return dialogo(p)
    d = await practica()
    await d.locator("[name=titulo]").fill("Una web")
    await d.locator("[name=enunciado]").fill("Primera línea\nSegunda línea")
    antes = await d.locator(".caja.criterio").count()
    await d.get_by_role("button", name="Añadir criterio").click()
    uno = d.locator(".caja.criterio").last
    await uno.locator("[name=tipo]").select_option("orden")
    await uno.locator("[name=orden]").fill("systemctl is-active nginx")
    await uno.locator("[name=texto]").fill("Nginx en marcha")
    await p.reload()
    await p.wait_for_selector("nav a")
    d = await practica()
    await expect(d.locator(".caja.criterio")).to_have_count(antes + 1)
    uno = d.locator(".caja.criterio").last
    assert [await d.locator("[name=enunciado]").input_value(), await uno.locator("[name=orden]").input_value(), await uno.locator("[name=texto]").input_value()] == [
        "Primera línea\nSegunda línea", "systemctl is-active nginx", "Nginx en marcha"]
    await d.get_by_role("button", name="Descartar").click()
    await expect(d.locator(".caja.criterio")).to_have_count(antes)
    assert not await borradores(p)
    await cerrar(p)
    # Una tarea con un archivo: lo de texto vuelve; el archivo, no.
    await ir(p, url, "#tareas")

    async def tarea():
        await p.get_by_role("button", name="Repartir").first.click()
        return dialogo(p)
    d = await tarea()
    await d.locator("[name=titulo]").fill("Práctica 3")
    await d.locator("[data-que=archivos]").set_input_files({"name": "enunciado.pdf", "mimeType": "application/pdf", "buffer": b"nada"})
    await d.locator("[name=recoge]").check()
    await cerrar(p)
    d = await tarea()
    assert await d.locator("[name=titulo]").input_value() == "Práctica 3" and await d.locator("[name=recoge]").is_checked()
    await expect(d.locator("[name=limite]")).to_be_visible()
    await expect(d.locator(".archivos li")).to_have_count(0)
    assert "enunciado.pdf" not in json.dumps(await guardado(p))
    await d.get_by_role("button", name="Repartir", exact=True).click()
    await expect(p.locator("dialog[open]")).to_have_count(0)
    assert not await borradores(p), await borradores(p)

    # Compartir, que no es un formulario.
    await ir(p, url, "#plantillas")

    async def compartir():
        await p.locator("[data-k=cbase]").click()
        return dialogo(p)
    d = await compartir()
    casilla = d.get_by_role("checkbox", name="Todo el mundo")
    antes = await casilla.is_checked()
    await casilla.set_checked(not antes)
    await cerrar(p)
    d = await compartir()
    await expect(d.locator(aviso)).to_be_visible()
    assert await d.get_by_role("checkbox", name="Todo el mundo").is_checked() != antes
    await d.get_by_role("button", name="Guardar").click()
    await expect(p.locator("dialog[open]")).to_have_count(0)
    assert not await borradores(p)
    await c.close()


BLOQUEADO = """for (const n of ['localStorage', 'sessionStorage']) Object.defineProperty(window, n, { configurable: true, get() { throw new DOMException('bloqueado', 'SecurityError'); } });"""


async def sin_sitio(navegador, url, ancho):
    """Con el almacenamiento bloqueado o lleno, todo sigue funcionando."""
    for caso, guion in (("bloqueado", BLOQUEADO), ("lleno", None)):
        c, p = await nueva(navegador, url, SESIONES["admin"][5], ancho, guion)
        await ir(p, url, "#plantillas")
        if caso == "lleno":
            await p.evaluate("""() => { localStorage.clear(); let t = 'x'.repeat(1 << 20), i = 0; while (t.length) { localStorage.setItem('relleno' + i, t); if (localStorage.getItem('relleno' + i) === null) t = t.slice(t.length / 2 + 1); else i++; } }""")
        d = await nombre_plantilla(p, "otra")
        await d.locator("[name=detalle]").fill("Escrito con el almacenamiento " + caso)
        await cerrar(p)
        d = await nombre_plantilla(p, "otra")
        if caso == "bloqueado":     # en memoria: aguanta mientras no se recargue
            assert await d.locator("[name=detalle]").input_value() == "Escrito con el almacenamiento bloqueado"
        await d.locator("[name=detalle]").fill("Enviado " + caso)
        await d.get_by_role("button", name="Guardar").click()
        await expect(p.locator("dialog[open]")).to_have_count(0)
        await expect(p.locator("article[data-id=otra]")).to_contain_text("Enviado " + caso)
        # Los botones que apuntan ajustes tampoco se rompen.
        await p.locator("[data-k=tema]").click()
        await ir(p, url, "")
        await p.locator("[data-k=vista]").click()
        await p.wait_for_selector("main table, main .rejilla")
        if caso == "lleno":
            await p.evaluate("localStorage.clear()")
        await c.close()


async def main():
    FOTOS.mkdir(parents=True, exist_ok=True)
    for ancho in (1280, 390):
        async with portales(preparar) as (_, _, datos, _), async_playwright() as pw:
            async with rust(datos) as url:
                navegador = await pw.chromium.launch(executable_path=os.environ.get("NAV"))
                for f in (cambios, personas, secretos, formas, sin_sitio):
                    await f(navegador, url, ancho)
                    print("bien", f.__name__, ancho, flush=True)
                await navegador.close()
    assert not ERRORES, ERRORES
    print("Borradores: bien")

asyncio.run(main())
