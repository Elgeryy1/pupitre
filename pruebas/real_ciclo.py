"""El uso de cada día con navegador y un escritorio de verdad: iniciar, abrir, teclear, parar y volver a iniciar, varias veces.
Mide de pulsar «Iniciar» a escritorio listo, y de pulsar «Abrir» a primer fotograma y a teclado que responde.
Antes: RAM=4096 bash pruebas/instancia.sh nueva ciclo 8097. VUELTAS=10 por defecto. La última línea son los números en JSON."""
import os
os.environ.setdefault("INSTANCIA", "ciclo"); os.environ.setdefault("PUERTO", "8097")
import json, statistics, sys, time
from comun_visores import *
from playwright.sync_api import sync_playwright, expect

VUELTAS = int(os.environ.get("VUELTAS", "10"))
ARCHIVO = "/home/alumno/ciclo.txt"
X = "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority "
# Primer fotograma: el lienzo de la pantalla con más de unos pocos colores distintos (antes de llegar, es liso).
PINTADO = """() => { const c = document.querySelector('#pantalla canvas'); if (!c || c.width < 300) return false;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = new Set();
  for (let i = 0; i < d.length && s.size < 12; i += 4 * 997) s.add(d[i] << 16 | d[i + 1] << 8 | d[i + 2]);
  return s.size >= 12; }"""


errores = []


def pagina(nav, api=None, viewport=None):
    c = nav.new_context(locale="es-ES", viewport=viewport or {"width": 1280, "height": 800})
    if api:
        k, v = api.galleta.split("=", 1)
        c.add_cookies([{"name": k, "value": v, "url": URL}])
    p = c.new_page()
    p.on("pageerror", lambda e: errores.append(str(e)))
    return p


def espera(f, segundos, paso=.1):
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if v := f():
            return v
        time.sleep(paso)
    return None


def texto(i, orden):
    return (vm(i, orden) or "").strip()


def terminal(i):
    """Un terminal a pantalla completa que añade a un archivo lo que se teclee. Espera a que la sesión esté en pie."""
    def abrir():
        vm(i, f"pgrep -f '^tee -a {ARCHIVO}' >/dev/null || {X}setsid xfce4-terminal --maximize -e 'bash -c \"stty -echo; exec tee -a {ARCHIVO}\"' >/dev/null 2>&1 &")
        time.sleep(1)
        return texto(i, f"pgrep -f '^tee -a {ARCHIVO}' >/dev/null && {X}xdotool search --onlyvisible --class xfce4-terminal >/dev/null 2>&1 && echo si") == "si"
    return espera(abrir, 60, 1)


a = admin()
medidas = {k: [] for k in ("iniciar_listo", "iniciar_abrible", "abrir_fotograma", "abrir_teclado", "parar")}
with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    p = pagina(nav, a, viewport={"width": 1360, "height": 850}); p.set_default_timeout(30000)
    p.goto(URL)
    p.get_by_role("button", name="Nuevo escritorio").first.click()
    p.get_by_role("button", name="Crear escritorio").click()
    listo, parado = p.locator(".chapa.listo"), p.locator(".chapa", has_text="Parado")
    expect(listo).to_have_count(1, timeout=180000)
    i = a("estado")[1]["escritorios"][0]["id"]
    ok("escritorio creado desde la plantilla y en marcha", True)
    p.get_by_role("button", name="Parar", exact=True).click(); expect(parado).to_be_visible(timeout=180000)
    arranques, escrito = set(), []
    for n in range(1, VUELTAS + 1):
        t = time.monotonic(); p.get_by_role("button", name="Iniciar", exact=True).click()
        expect(listo).to_have_count(1, timeout=180000); medidas["iniciar_listo"].append(time.monotonic() - t)
        boton = p.get_by_role("button", name="Abrir", exact=True); expect(boton).to_be_enabled(timeout=60000); medidas["iniciar_abrible"].append(time.monotonic() - t)
        arranques.add(texto(i, "cat /proc/sys/kernel/random/boot_id"))
        guardado = texto(i, f"cat {ARCHIVO} 2>/dev/null").split()
        ok(f"vuelta {n}: lo tecleado antes sigue ahí", guardado == escrito, repr((guardado, escrito)))
        if not terminal(i):
            ok(f"vuelta {n}: hay sesión gráfica", False, texto(i, "loginctl list-sessions; pgrep -af xfce4 | head")); break
        t = time.monotonic(); boton.click()
        expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000)
        p.wait_for_function(PINTADO, timeout=30000, polling=50); medidas["abrir_fotograma"].append(time.monotonic() - t)
        marca = f"vuelta{n}"
        p.keyboard.type(marca); p.keyboard.press("Enter")
        llego = espera(lambda: marca in texto(i, f"cat {ARCHIVO} 2>/dev/null").split(), 20, .2)
        medidas["abrir_teclado"].append(time.monotonic() - t)
        ok(f"vuelta {n}: el teclado llega al escritorio", llego, repr(texto(i, f"cat {ARCHIVO}")))
        escrito = texto(i, f"cat {ARCHIVO}").split()
        if n == 1:
            p.screenshot(path=FOTOS / "consola.png")
        vm(i, "sync")
        p.goto(URL); t = time.monotonic(); p.get_by_role("button", name="Parar", exact=True).click()
        expect(parado).to_be_visible(timeout=180000); medidas["parar"].append(time.monotonic() - t)
        print("     vuelta", n, " ".join(f"{k}={v[-1]:.1f}" for k, v in medidas.items()), flush=True)
    ok("cada vuelta fue un arranque en frío", len(arranques) == VUELTAS, f"{len(arranques)} arranques distintos")
    ok("sin errores de JavaScript", not errores, str(errores[:4]))
    nav.close()
print(json.dumps({"vueltas": VUELTAS, **{k: {"mediana": round(statistics.median(v), 1), "peor": round(max(v), 1)} for k, v in medidas.items() if v}}), flush=True)
print("FALLOS", sys.modules["comun_visores"].malos)
sys.exit(bool(sys.modules["comun_visores"].malos))
