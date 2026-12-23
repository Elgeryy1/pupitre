"""Escritorio remoto dentro del navegador contra un Windows de verdad: contraseña de la máquina (NLA), teclado español, portapapeles, tamaño y retirada del permiso.
Entorno: el de real_windows.py, más CUENTA (usuario de Windows) y CLAVE_WINDOWS (archivo con su contraseña; no se muestra). El Escritorio remoto tiene que estar activado dentro."""
import contextlib, os, pathlib, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from playwright.sync_api import sync_playwright
import real_windows as w
from real_windows import DATOS, E, FOTOS, INST, PUERTO, bien, espera, ok, ps

URL, CUENTA, RUTA = f"http://127.0.0.1:{PUERTO}", os.environ.get("CUENTA", "docente"), r"C:\Users\Public\rdp.txt"
CLAVE, PORTAL = (pathlib.Path(os.environ[k]).read_text().strip() for k in ("CLAVE_WINDOWS", "CLAVE"))
USUARIO = os.environ.get("USUARIO", "docente")


def teclea(p, texto):
    """Por posición de la tecla, como en un teclado español."""
    raras = {" ": "Space", "ñ": "Semicolon", ".": "Period"}
    for c in texto:
        if c in "@\\":
            p.keyboard.down("AltRight"), p.keyboard.press("Digit2" if c == "@" else "Backquote", delay=20), p.keyboard.up("AltRight")
        elif c == ":":
            p.keyboard.down("ShiftLeft"), p.keyboard.press("Period", delay=20), p.keyboard.up("ShiftLeft")
        else:
            p.keyboard.press(raras.get(c) or "Key" + c.upper(), delay=20)


def colores(p):
    return p.evaluate("() => { const c = document.getElementById('pantalla'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = new Set(); for (let k = 0; k < d.length; k += 4 * 97) s.add(d[k] << 16 | d[k + 1] << 8 | d[k + 2]); return s.size; }")


# En el Bloc de notas en español, guardar es Ctrl+G y seleccionar todo, Ctrl+E.
def leido(): return ps(f"Get-Content -Raw -Encoding UTF8 -LiteralPath '{RUTA}'")["salida"].replace("\r", "").strip()
def foto(p, n): p.screenshot(path=str(FOTOS / f"rdp-{n}.png"))
def visor(si): bien("POST", f"visores/{E}", {"navegador": True, "programa": False, "rdp": si, "rdp_usuario": CUENTA})


def main():
    bien("POST", "entrar", {"usuario": USUARIO, "clave": PORTAL}); bien("POST", "ajustes/visores", {"rdp": True}); visor(True)
    ps(f"Stop-Process -Name notepad -Force -EA SilentlyContinue; Start-Sleep 1; Remove-Item C:\\Users\\*\\AppData\\Local\\Packages\\Microsoft.WindowsNotepad_*\\LocalState\\TabState\\* -Force -EA SilentlyContinue; Set-Content -LiteralPath '{RUTA}' -Value '' -Encoding UTF8; icacls '{RUTA}' /grant '*S-1-1-0:F' | Out-Null")
    with sync_playwright() as pw:
        chrome = str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome")))
        nav = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox"]); p, dicho = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800}).new_page(), []
        p.on("console", lambda m: dicho.append(m.text)); p.on("pageerror", lambda e: dicho.append("ERROR " + str(e)))
        p.goto(URL); p.fill("[name=usuario]", USUARIO); p.fill("[name=clave]", PORTAL); p.click("button[type=submit]"); p.wait_for_selector("nav"); p.goto(f"{URL}/rdp?id={E}")
        for clave in ("mala", CLAVE):
            p.wait_for_selector("[name=clave]", timeout=30000); p.fill("[name=usuario]", CUENTA); p.fill("[name=clave]", clave); t = time.time(); p.click("button[type=submit]")
            if clave == "mala":
                with contextlib.suppress(Exception): p.get_by_text("no son correctos").first.wait_for(timeout=20000)
                ok("contraseña mala: no entra y lo dice", "no son correctos" in p.inner_text("#app"), p.inner_text("#app")[:200]); foto(p, "mala")
        fin = time.time() + 60
        while time.time() < fin and not (p.is_visible("#pantalla") and colores(p) > 100): p.wait_for_timeout(500)
        ok("con la buena se ve el escritorio de Windows", p.is_visible("#pantalla") and colores(p) > 100, (f"{time.time() - t:.1f} s", dicho[-4:]))
        p.wait_for_timeout(5000); foto(p, "escritorio"); p.focus("#pantalla")
        p.keyboard.press("Meta+KeyR"); p.wait_for_timeout(2500); teclea(p, f"notepad {RUTA.lower()}"); p.wait_for_timeout(500); foto(p, "ejecutar"); p.keyboard.press("Enter"); p.wait_for_timeout(7000)
        teclea(p, "hola ña @"); p.keyboard.press("Control+KeyG"); p.wait_for_timeout(2500); foto(p, "escribiendo"); r = leido(); ok("se teclea con la distribución española", r == "hola ña @", repr(r))
        p.keyboard.press("Control+KeyE"); p.keyboard.press("Control+KeyC"); p.wait_for_timeout(2000); p.click("#portapapeles"); r = p.input_value("dialog textarea"); ok("lo copiado en Windows sale en el panel", r.strip() == "hola ña @", repr(r))
        p.fill("dialog textarea", "del equipo: ñ € 1\nsegunda"); p.get_by_role("button", name="Enviar al escritorio").click(); p.wait_for_timeout(1000); p.focus("#pantalla")
        p.keyboard.press("Control+KeyE"); p.keyboard.press("Control+KeyV"); p.wait_for_timeout(1500); p.keyboard.press("Control+KeyG"); p.wait_for_timeout(2500); r = leido(); ok("lo enviado desde el panel se pega", r == "del equipo: ñ € 1\nsegunda", repr(r)); foto(p, "pegado")
        p.set_viewport_size({"width": 1000, "height": 700}); p.wait_for_timeout(6000); r = p.evaluate("(() => { const c = document.getElementById('pantalla'); return [c.width, c.height]; })()"); ok("cambia de tamaño con la ventana", 960 <= r[0] <= 1000, r); foto(p, "pequeno")
        p.wait_for_timeout(1000); visor(False)
        with contextlib.suppress(Exception): p.wait_for_selector("[name=clave]", timeout=15000)
        ok("retirar el permiso corta", p.is_visible("[name=clave]") and "Se ha cortado" in p.inner_text("#app"), p.inner_text("#app")[:160]); ok("sin avisos de la CSP ni errores de la página", not any("Content Security Policy" in x or x.startswith("ERROR") for x in dicho), dicho[-6:])
        nav.close()
    d = subprocess.run(["journalctl", "--user", "-u", "vdi-" + INST, "-o", "cat", "--no-pager"], capture_output=True, text=True).stdout
    ok("la contraseña no queda en el registro ni en la base de datos", CLAVE not in d and all(CLAVE.encode() not in f.read_bytes() for f in DATOS.glob("portal.db*")))
    ps(f"quser 2>$null | Select-String 'rdp-tcp' | % {{ logoff (($_ -replace '^>?\\s*\\S+\\s+\\S+\\s+(\\d+).*','$1')) }}; Remove-Item -LiteralPath '{RUTA}'")
    print("FALLOS", w.malos); sys.exit(bool(w.malos))


if __name__ == "__main__":
    main()
