"""Prueba real desde un móvil: escritorio Debian de verdad y Chromium haciendo de teléfono (390×844, con el dedo).
Entra, toca, escribe con el teclado de pantalla, saca el teclado del teléfono, gira, minimiza y vuelve.
Antes: RAM=4096 bash pruebas/instancia.sh nueva movil 8096
Uso, con un Python que tenga Playwright: INSTANCIA=movil PUERTO=8096 python pruebas/real_movil.py
Lo que no puede hacer (un teléfono de verdad, su teclado y sus gestos) está al final."""
import os
import time
os.environ.setdefault("INSTANCIA", "movil")
os.environ.setdefault("PUERTO", "8096")
from comun_visores import *
from playwright.sync_api import sync_playwright

CHROME = str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome")))
TEXTO = "hola ñandú 1+1=2 @#"
TECLADO = """(() => { const v = visualViewport, falso = new EventTarget(); let alto = 0;
  Object.defineProperties(falso, { height: { get: () => alto || v.height }, width: { get: () => v.width }, scale: { value: 1 },
    saca: { value: (h) => { alto = h; falso.dispatchEvent(new Event('resize')); } } });
  Object.defineProperty(window, 'visualViewport', { value: falso, configurable: true }); })();"""

a = admin()
i = escritorio(a)
# Nada de «$» en las órdenes: alumno() las pasa entre comillas dobles y el intérprete de fuera las sustituiría.
alumno(i, "rm -f /tmp/movil.txt; setsid xfce4-terminal --maximize -x sh -c 'head -n1 >/tmp/movil.txt; sleep 600' >/dev/null 2>&1 &")
time.sleep(4)
resolucion = lambda: alumno(i, r"xrandr | grep -m1 '\*' | grep -o '[0-9]*x[0-9]*' | head -n1")
conectado = lambda p, s=30: p.wait_for_function("document.getElementById('estado')?.textContent === 'Conectado'", timeout=s * 1000)

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=CHROME)
    c = nav.new_context(viewport={"width": 390, "height": 844}, screen={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True, bypass_csp=True)
    c.add_init_script(TECLADO)
    p = c.new_page()
    p.goto(URL + "/")
    p.fill("input[name=usuario]", "docente")
    p.fill("input[name=clave]", (DATOS / "clave-prueba").read_text())
    p.tap(".puerta form button")
    p.wait_for_selector("nav a")
    p.screenshot(path=str(FOTOS / "lista.png"))
    p.goto(f"{URL}/consola?id={i}")
    conectado(p, 60)
    time.sleep(3)
    ok("conecta desde el móvil", True)
    p.screenshot(path=str(FOTOS / "consola.png"))

    caja = p.locator("#pantalla canvas").bounding_box()
    p.touchscreen.tap(caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2)
    time.sleep(1)
    p.tap("#teclado")
    ok("el teclado coge el campo", p.evaluate("document.activeElement.id") == "tactil")
    time.sleep(3)
    antes = resolucion()      # con las teclas fuera: abrirlas ya ha hecho sitio
    p.keyboard.type(TEXTO, delay=60)
    p.keyboard.press("Enter")
    time.sleep(3)
    llegado = alumno(i, "cat /tmp/movil.txt")
    ok("lo escrito llega igual", llegado == TEXTO, repr(llegado))

    p.evaluate("visualViewport.saca(464)")
    time.sleep(3)
    ok("con el teclado fuera no cambia la resolución", resolucion() == antes, f"{antes} -> {resolucion()}")
    p.screenshot(path=str(FOTOS / "teclado.png"))
    p.evaluate("visualViewport.saca(0)")
    p.tap("#teclado")

    p.set_viewport_size({"width": 844, "height": 390})
    time.sleep(4)
    girado = resolucion()
    ancho, alto = map(int, girado.split("x"))
    ok("al girar, el escritorio se pone apaisado", ancho > alto, f"{antes} -> {girado}")
    p.screenshot(path=str(FOTOS / "girado.png"))
    p.set_viewport_size({"width": 390, "height": 844})

    # Minimizar: el navegador congela la pestaña, y al volver tiene que seguir o reconectar solo.
    cdp = c.new_cdp_session(p)
    cdp.send("Page.setWebLifecycleState", {"state": "frozen"})
    time.sleep(60)
    cdp.send("Page.setWebLifecycleState", {"state": "active"})
    conectado(p, 40)
    time.sleep(2)
    p.screenshot(path=str(FOTOS / "vuelta.png"))
    ok("al volver sigue conectado", True)
    nav.close()

print("Solo con un teléfono de verdad:",
      "que el teclado del sistema (Android y iOS) no tape nada y corrija tildes y autocorrector como aquí;",
      "arrastrar, mantener pulsado y pellizcar sobre el escritorio; pantalla completa (iOS no la da);",
      "sonido tras el primer toque; volver tras bloquear la pantalla o cambiar de Wi-Fi a datos.", sep="\n  - ")
sys.exit(1 if malos else 0)
