"""La página de escritorios y el aula, en un navegador de verdad y con el motor simulado. No necesita KVM ni toca nada instalado.
Uso: ~/vdi/venv-pruebas/bin/python -m unittest pruebas.navegador_web. Con FOTOS=carpeta deja capturas. Necesita Playwright y Chromium."""
import os, pathlib, re, unittest
from playwright.async_api import async_playwright, expect
from pruebas.test_clase import Clase

FOTOS = os.environ.get("FOTOS")
expect.set_options(timeout=10000)


class Navegador(Clase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar(); self.doc, self.d = await self.docente("doc", "G"); self.gente = [await self.alum(x) for x in ("ana", "luis", "marta", "noe", "pau")]
        self.p.a.hacer("UPDATE personas SET nombre=upper(substr(nombre,1,1))||substr(nombre,2)")
        self.pw = await async_playwright().start(); self.nav = await self.pw.chromium.launch(); self.errores = []

    async def asyncTearDown(self):
        await self.nav.close(); await self.pw.stop(); await super().asyncTearDown()

    async def pagina(self, usuario, ancho=1360, alto=800, **x):
        p = await (await self.nav.new_context(viewport=dict(width=ancho, height=alto), locale="es-ES", **x)).new_page()
        p.on("pageerror", lambda e: self.errores.append(str(e)))
        await p.route(re.compile("/consola"), lambda r: r.fulfill(body="<title>consola</title>", content_type="text/html"))      # aquí solo importa llegar
        await p.goto(str(self.srv.make_url("/"))); await p.get_by_label("Usuario").fill(usuario); await p.get_by_label("Contraseña").fill("una clave larga")
        await p.get_by_role("button", name="Entrar", exact=True).click(); await expect(p.locator("nav")).to_be_visible()
        return p

    async def foto(self, p, nombre):
        if FOTOS: await p.screenshot(path=pathlib.Path(FOTOS) / f"{nombre}.png")

    async def cabe(self, p): self.assertFalse(await p.evaluate("document.documentElement.scrollWidth > innerWidth + 1"), "se sale por los lados")

    async def uno(self, dueno, **x):
        i = await self.crear(dueno, **{**dict(ram=1024, encender=False), **x}); await self.hasta(i, "listo" if x.get("encender") else "apagado"); return i

    async def test_iniciar_y_abrir(self):
        i = await self.uno(self.gente[0][1], nombre="Mío"); p = await self.pagina("ana")
        await expect(p.get_by_role("button", name="Iniciar", exact=True)).to_be_visible(); await self.foto(p, "alumno")
        await p.get_by_role("button", name="Iniciar y abrir").click(); await p.wait_for_url(f"**/consola?id={i}"); self.assertIn(self.p.a.escritorio(i)["estado"], ("arrancando", "listo"))
        # El de otra persona no se abre solo: el docente únicamente lo inicia.
        j = await self.uno(self.gente[1][1]); q = await self.pagina("doc"); t = q.locator(".tarjeta", has_text="Luis")
        await expect(t.get_by_role("button", name="Iniciar", exact=True)).to_be_visible(); await expect(t.get_by_role("button", name="Iniciar y abrir")).to_have_count(0); self.assertEqual(self.p.a.escritorio(j)["estado"], "apagado")
        self.assertEqual(self.errores, [])

    async def test_iniciar_y_abrir_sin_memoria(self):
        for _, a in self.gente[1:4]: await self.uno(a, ram=2048, encender=True)
        i = await self.uno(self.gente[0][1], ram=2048); p = await self.pagina("ana"); await p.get_by_role("button", name="Iniciar y abrir").click()
        await expect(p.locator("#avisos .mal")).to_contain_text("memoria"); self.assertNotIn("consola", p.url); self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")

    async def test_marcar_varios(self):
        ids = [await self.uno(a, nombre="Aula", encender=n == 0) for n, (_, a) in enumerate(self.gente)]; p = await self.pagina("doc"); barra = p.get_by_role("group", name="Escritorios marcados")
        await expect(barra).to_have_count(0); await p.get_by_role("button", name="Marcar varios").click(); await expect(barra).to_contain_text("0 marcados"); await expect(barra.get_by_role("button", name=re.compile("Iniciar|Parar|Eliminar"))).to_have_count(0)
        for n in ("Ana", "Luis", "Marta"): await p.get_by_label(f"Marcar Aula de {n}").check()
        await expect(barra).to_contain_text("3 marcados"); await self.foto(p, "marcar")
        # Lo marcado que el buscador esconde no recibe órdenes.
        await p.get_by_label("Buscar escritorios").fill("luis"); await expect(barra).to_contain_text("1 marcado"); await barra.get_by_role("button", name="Iniciar 1").click(); await self.hasta(ids[1], "listo")
        await expect(barra).to_have_count(0); self.assertEqual([self.p.a.escritorio(i)["estado"] for i in ids], ["listo", "listo", "apagado", "apagado", "apagado"])
        await p.get_by_label("Buscar escritorios").fill(""); self.p.a.hacer("UPDATE escritorios SET temporal=1 WHERE id=?", ids[1]); await p.wait_for_timeout(3500)
        await p.get_by_role("button", name="Marcar varios").click(); await barra.get_by_role("button", name="Marcar los 5").click(); await barra.get_by_role("button", name="Parar 2").click(); d = p.get_by_role("dialog")
        await expect(d).to_contain_text("Se borran para siempre, con todo lo que tienen, por ser de usar y tirar: «Aula»"); await self.foto(p, "parar"); await d.get_by_role("button", name="Cancelar").click()
        self.assertEqual(self.p.a.escritorio(ids[0])["estado"], "listo"); self.p.a.hacer("UPDATE escritorios SET temporal=0")
        # Eliminar enseña la lista y dónde van; Cancelar no toca nada.
        for n in ("Ana", "Luis"): await p.get_by_label(f"Marcar Aula de {n}").uncheck()
        await barra.get_by_role("button", name="Eliminar 3").click(); await expect(d.locator("li")).to_have_text([f"«Aula» de {n}" for n in ("Marta", "Noe", "Pau")]); await expect(d).to_contain_text("papelera"); await self.foto(p, "eliminar")
        await d.get_by_role("button", name="Eliminar", exact=True).click(); await expect(p.locator(".tarjeta")).to_have_count(2); await self.cabe(p)
        self.assertEqual({x["estado"] for x in self.p.a.todos("SELECT estado FROM escritorios WHERE id IN (?,?,?)", *ids[2:])}, {"papelera"}); self.assertEqual(self.errores, [])

    async def test_marcar_como_alumno(self):
        """Solo ve lo suyo, y lo que le dio el docente no lo puede eliminar."""
        for n in ("Uno", "Dos"): await self.uno(self.gente[0][1], nombre=n)
        await self.uno(self.gente[1][1], nombre="Ajeno"); p = await self.pagina("ana", 390, 800, has_touch=True); await p.get_by_role("button", name="Marcar varios").click(); barra = p.get_by_role("group", name="Escritorios marcados")
        await barra.get_by_role("button", name="Marcar los 2").click(); await expect(barra.get_by_role("button", name="Iniciar 2")).to_be_visible(); await expect(barra.get_by_role("button", name=re.compile("Eliminar"))).to_have_count(0); await self.foto(p, "marcar-movil"); await self.cabe(p)
        await barra.get_by_role("button", name="Dejar de marcar").click(); await expect(barra).to_have_count(0); await expect(p.locator(".marca-caja")).to_have_count(0); self.assertEqual(self.errores, [])

    async def test_tabla(self):
        for _, a in self.gente[:2]: await self.uno(a, nombre="Aula")
        p = await self.pagina("doc"); await p.get_by_role("button", name="Ver como tabla").click(); await p.get_by_role("button", name="Marcar varios").click(); await p.get_by_label("Marcar Aula de Ana").check()
        await expect(p.get_by_role("group", name="Escritorios marcados")).to_contain_text("1 marcado"); self.assertEqual(await p.evaluate("document.activeElement.getAttribute('aria-label')"), "Marcar Aula de Ana"); await self.foto(p, "tabla"); self.assertEqual(self.errores, [])

    async def test_la_barra_no_se_parte(self):
        """Con todos los botones a la vez, también el de parar los propios."""
        for x in (self.d, self.gente[0][1]): await self.uno(x, nombre="Aula", encender=True)
        p = await self.pagina("doc"); await expect(p.get_by_role("button", name="Parar los míos")).to_be_visible(); await expect(p.get_by_role("button", name="Marcar varios")).to_be_visible(); await self.foto(p, "barra")
        self.assertLess(await p.evaluate("document.querySelector('.util').offsetHeight"), 50); self.assertEqual(self.errores, [])

    async def test_aula(self):
        ids = [await self.uno(a, nombre="Aula", encender=n < 4) for n, (_, a) in enumerate(self.gente)]; await self.ok(self.gente[2][0], "POST", "ayuda", dict(escritorio=ids[2], pedir=True))
        p = await self.pagina("doc"); await p.evaluate("location.hash = 'aula'"); puestos = p.locator(".puesto"); await expect(puestos).to_have_count(5); await expect(p.locator("main")).to_contain_text("4 de 5 en marcha")
        await p.get_by_label("Buscar en el aula").fill("LÚIS"); await expect(puestos).to_have_count(1); await expect(p.locator("main")).to_contain_text("4 de 5 en marcha")
        await p.get_by_label("Buscar en el aula").fill("zzz"); await p.get_by_role("button", name="Ver todas las pantallas").click(); await expect(puestos).to_have_count(5)
        for filtro, quien in (("Piden ayuda", ["Marta"]), ("Parados", ["Pau"]), ("En marcha, sin abrir", ["Ana", "Luis", "Marta", "Noe"])):
            if await p.locator(".filtros[open]").count() == 0: await p.locator(".filtros summary").click()
            await p.get_by_role("radio", name=re.compile("^" + filtro)).check(); await expect(puestos.locator(".quien")).to_have_text(quien)
        await self.foto(p, "aula"); await p.keyboard.press("Escape")
        # Flechas: a los lados de una en una, arriba y abajo por filas; en la última no se mueve.
        await puestos.nth(0).locator(".toca").focus(); foco = lambda: p.evaluate("document.activeElement.getAttribute('aria-label')?.split(' ').at(-1)")
        await p.keyboard.press("ArrowRight"); self.assertEqual(await foco(), "Luis"); await p.keyboard.press("ArrowLeft"); await p.keyboard.press("ArrowLeft"); self.assertEqual(await foco(), "Ana")
        await p.set_viewport_size(dict(width=900, height=800)); await p.keyboard.press("ArrowDown"); lejos = await foco(); self.assertIn(lejos, ("Marta", "Noe")); await p.keyboard.press("ArrowUp"); self.assertEqual(await foco(), "Ana")
        await p.wait_for_timeout(3500); self.assertEqual(await foco(), "Ana"); await p.keyboard.press("Enter"); await p.wait_for_url(f"**/consola?id={ids[0]}"); self.assertEqual(self.errores, [])

    async def test_refrescar_no_molesta(self):
        """La página se repinta cada pocos segundos: no puede quedarse parada, tragarse una pulsación ni mover lo que se está mirando."""
        ids = [await self.uno(a, nombre="Aula de un nombre bastante largo") for _, a in self.gente]; p = await self.pagina("doc", 700, 800); puestos = p.locator(".puesto")
        nombre = lambda n, x: self.p.a.hacer("UPDATE personas SET nombre=? WHERE id=?", x, self.gente[n][1])
        # Elegir grupo en el aula no la congela.
        await p.evaluate("location.hash = 'aula'"); await p.get_by_label("Grupo o despliegue").select_option("grupo:general/G"); await p.get_by_label("Grupo o despliegue").focus(); nombre(0, "Ariadna"); await expect(puestos.locator(".quien", has_text="Ariadna")).to_have_count(1)
        # Mientras se elige en un desplegable no se le quita; al elegir, se pone al día.
        await p.evaluate("window.antes = document.querySelector('[data-k=ambito]')"); await p.keyboard.press("Alt+ArrowDown"); nombre(4, "Paula"); await p.wait_for_timeout(4000); self.assertTrue(await p.evaluate("window.antes.isConnected"))
        await p.keyboard.press("Escape"); await expect(puestos.locator(".quien", has_text="Paula")).to_have_count(1, timeout=20000)        # el navegador no avisa de ese Escape: lo suelta el tope
        # Si no cambia nada, no se repinta.
        await p.wait_for_timeout(3500); await p.evaluate("window.antes = document.querySelector('main')"); await p.wait_for_timeout(4000); self.assertTrue(await p.evaluate("window.antes.isConnected"))
        # Con el botón del ratón apretado no se cambia lo que hay debajo; al soltarlo, se actualiza.
        await p.evaluate("location.hash = ''"); b = p.locator(f'[data-k="e{ids[1]}"]'); await b.scroll_into_view_if_needed(); c = await b.bounding_box(); await p.mouse.move(c["x"] + 20, c["y"] + 15); await p.mouse.down(); nombre(2, "Martina"); await p.wait_for_timeout(4000)
        await p.mouse.up(); await self.hasta(ids[1], "listo"); await expect(p.locator(".tarjeta", has_text="Martina")).to_have_count(1)
        # La tabla se queda donde estaba, y el menú abierto también.
        await p.get_by_role("button", name="Ver como tabla").click(); await p.evaluate("document.querySelector('.tabla').scrollLeft = 120"); await p.locator("tr", has_text="Martina").locator("details.menu summary").evaluate("x => x.click()"); nombre(3, "Noelia"); await expect(p.locator("tr", has_text="Noelia")).to_have_count(1)
        self.assertEqual(await p.evaluate("document.querySelector('.tabla').scrollLeft"), 120); await expect(p.locator("tr", has_text="Martina").locator("details.menu[open]")).to_have_count(1); self.assertEqual(self.errores, [])

    async def test_aviso_de_ayuda(self):
        ids = [await self.uno(x, encender=True) for _, x in self.gente[:3]]; pide = lambda n, si=True: self.ok(self.gente[n][0], "POST", "ayuda", dict(escritorio=ids[n], pedir=si))
        await pide(0); p = await self.pagina("doc", permissions=["notifications"])
        await p.evaluate("""() => { window.salen = []; const F = function (t, o) { salen.push([t, o.body]); window.ultima = this; this.close = () => {}; }; F.permission = 'default'; F.requestPermission = async () => (F.permission = 'granted'); window.Notification = F;
          window.oculta = false; Object.defineProperty(document, 'hidden', { get: () => window.oculta }); window.refresca = (x) => { window.oculta = false; document.dispatchEvent(new Event('visibilitychange')); window.oculta = x; }; }""")
        titulo = lambda t: p.wait_for_function("t => document.title.startsWith(t)", arg=t, timeout=20000); salen = lambda: p.evaluate("salen")
        await titulo("(1) "); await p.evaluate("refresca(true)"); await pide(1); await titulo("(2) "); self.assertEqual(await salen(), [])        # sin activarlo no sale nada
        await p.evaluate("refresca(false)"); await p.get_by_title("Mi cuenta").click(); d = p.get_by_role("dialog"); await d.get_by_label("Avisarme cuando alguien pida ayuda").check(); await self.foto(p, "cuenta"); await d.get_by_role("button", name="Cerrar", exact=True).last.click()
        await pide(1, False); await titulo("(1) "); await pide(1); await titulo("(2) "); self.assertEqual(await salen(), [])                    # con Pupitre a la vista, tampoco
        await p.evaluate("refresca(true)"); await pide(2); await titulo("(3) "); self.assertEqual(await salen(), [["Marta pide ayuda", "Hay 3 en la cola."]])
        await p.evaluate("ultima.onclick()"); await expect(p.get_by_role("heading", name="Aula en vivo")).to_be_visible(); self.assertEqual(self.errores, [])
        q = await self.pagina("ana"); await q.get_by_title("Mi cuenta").click(); await expect(q.get_by_role("dialog")).to_be_visible(); await expect(q.get_by_label("Avisarme cuando alguien pida ayuda")).to_have_count(0); self.assertFalse((await q.title()).startswith("("))

    async def test_aula_movil(self):
        for _, a in self.gente[:2]: await self.uno(a, nombre="Aula")
        p = await self.pagina("doc", 390, 800, has_touch=True); await p.evaluate("location.hash = 'aula'"); await expect(p.locator(".puesto")).to_have_count(2); await p.locator(".filtros summary").click(); await self.foto(p, "aula-movil"); await self.cabe(p); self.assertEqual(self.errores, [])


for n in dir(Clase):        # las de la clase ya se pasan en test_clase
    if n.startswith("test_") and n not in vars(Navegador): setattr(Navegador, n, None)
del Clase
if __name__ == "__main__": unittest.main()
