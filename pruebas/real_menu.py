"""Recorre todas las secciones como administración, en ordenador y en móvil, claro y oscuro. No enciende máquinas."""
import os, pathlib, secrets, sys, time
from playwright.sync_api import expect, sync_playwright

INST = os.environ.get("INSTANCIA", "rmenu"); URL = os.environ.get("URL", "http://127.0.0.1:8140"); DATOS = pathlib.Path.home() / "vdi/instancias" / INST
FOTOS = pathlib.Path(os.environ.get("FOTOS", pathlib.Path.home() / "vdi/fotos" / INST)); FOTOS.mkdir(parents=True, exist_ok=True); CLAVE = secrets.token_urlsafe(12); fallos = 0


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, nota, flush=True)


VISTO = """() => { const a = document.querySelector('nav [aria-current]'); if (!a) return 'sin marcar'; const r = a.getBoundingClientRect();
  return r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1 ? '' : JSON.stringify(r); }"""
with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    p = nav.new_context(viewport={"width": 1360, "height": 620}, locale="es-ES").new_page(); p.set_default_timeout(20000); errores = []
    p.on("pageerror", lambda e: errores.append(str(e))); p.on("console", lambda x: errores.append(x.text) if x.type == "error" else None)
    p.goto(URL); p.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip())
    p.get_by_label("Tu nombre").fill("Marta Jefa"); p.get_by_label("Usuario").fill("jefa"); p.get_by_label("Contraseña", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña").fill(CLAVE)
    p.get_by_role("button", name="Crear cuenta y entrar").click(); expect(p.get_by_role("heading", name="Crea tu primer escritorio")).to_be_visible(); errores.clear()
    todas = p.locator("nav a").evaluate_all("l => l.map(a => a.getAttribute('href').slice(1))"); ok("hay secciones", len(todas) > 15, len(todas))
    for tema, ancho, alto in (("claro", 1360, 620), ("oscuro", 1360, 620), ("claro", 390, 800), ("oscuro", 390, 800)):
        p.set_viewport_size({"width": ancho, "height": alto}); p.evaluate("t => { document.documentElement.dataset.tema = t; }", tema); escondidas, anchas, vacias = [], [], []
        for s in todas:
            p.evaluate("s => { location.hash = s; }", s); p.wait_for_timeout(450)
            if v := p.evaluate(VISTO): escondidas.append((s, v))
            if p.evaluate("() => document.documentElement.scrollWidth > innerWidth + 1"): anchas.append(s)
            fin = time.time() + 15
            while time.time() < fin and p.locator("main").inner_text().strip() == "Cargando…": p.wait_for_timeout(200)
            if len(p.locator("main").inner_text()) < 15: vacias.append(s)
            p.screenshot(path=FOTOS / f"{tema}-{ancho}-{s.replace('/', '-')}.png")
        ok(f"{tema} {ancho}: la sección abierta se ve en el menú", not escondidas, escondidas[:3]); ok(f"{tema} {ancho}: nada se sale por los lados", not anchas, anchas); ok(f"{tema} {ancho}: todas enseñan algo", not vacias, vacias)
    # Al repintarse, el menú se queda donde estaba.
    p.set_viewport_size({"width": 1360, "height": 620}); p.evaluate("() => { location.hash = 'escritorios'; }"); p.wait_for_timeout(500)
    y = p.evaluate("() => { const l = document.querySelector('.lado'); l.scrollTop = 200; return l.scrollTop; }"); antes = p.evaluate("() => { window.viejo = document.querySelector('.lado'); }")
    p.evaluate("() => fetch('/api/personas', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ usuario: 'pep', nombre: 'Pep Mas', rol: 'docente' }) })")
    # La página conserva el nodo del menú al repintarse (solo cambia lo distinto): se fuerza un repintado y se mira que ni se cambie ni se mueva.
    p.wait_for_timeout(3000); p.evaluate("async () => (await import('/web/nucleo.js')).pintar(true)"); p.wait_for_timeout(300)
    ok("el menú no salta al repintarse", y > 0 and p.evaluate("() => window.viejo === document.querySelector('.lado') && window.viejo.isConnected") and p.evaluate("() => document.querySelector('.lado').scrollTop") == y, (y, p.evaluate("() => document.querySelector('.lado').scrollTop")))
    ok("sin errores de JavaScript", not errores, errores[:4]); nav.close()
print("FALLOS", fallos); sys.exit(bool(fallos))
