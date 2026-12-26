"""La clase entera con máquinas de verdad: un despliegue a un grupo, arranque por tandas y el aula en vivo con sus filtros.
Mide cuántas llegan a «En marcha» y en cuánto. En el aula: buscar, filtrar por estado, flechas en grande y mensaje solo a los filtrados,
mirando en la pantalla de cada persona quién lo ha recibido. La última línea son los números en JSON.
Antes: RAM=5120 VDI_TANDA=2 bash pruebas/instancia.sh nueva entera 8098. GENTE=5 y MEGAS=1024 por defecto."""
import os
os.environ.setdefault("INSTANCIA", "entera"); os.environ.setdefault("PUERTO", "8098")
import datetime, json, sys, time
import comun_visores as cv
from comun_visores import *
from playwright.sync_api import sync_playwright, expect

GENTE = [("alvaro", "Álvaro Núñez"), ("lucia", "Lucía Pérez"), ("marta", "Marta Gil"), ("ivan", "Iván Soto"), ("nora", "Nora Vidal")][:int(os.environ.get("GENTE", "5"))]
MEGAS, TANDA = int(os.environ.get("MEGAS", "1024")), int(os.environ.get("VDI_TANDA", "2"))
NUEVA, claves = secrets.token_urlsafe(14), {}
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


def consola(p, i):
    p.goto(f"{URL}/consola?id={i}")
    expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000)


def espera(f, segundos, paso=.5):
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if v := f():
            return v
        time.sleep(paso)
    return None


a = admin()
for usuario, nombre in GENTE:
    c, r = a("personas", {"usuario": usuario, "nombre": nombre, "rol": "alumno", "grupo": "A"}); assert c < 300, r
    claves[usuario] = r["clave"]
c, r = a("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": "general/A"}], "piezas": [{"plantilla": "debian13xfce", "ram": MEGAS, "cpu": 1, "red": "aislada"}]}); assert c < 300, r
escritorios = lambda: a("estado")[1]["escritorios"]
assert espera(lambda: [e["estado"] for e in escritorios()] == ["apagado"] * len(GENTE), 180), escritorios()
de = {e["dueno_nombre"]: e["id"] for e in escritorios()}

# Por tandas: un horario del grupo dentro de ocho minutos que empiece a iniciar diez antes.
hora = datetime.datetime.now() + datetime.timedelta(minutes=8)
t0 = time.monotonic()
c, r = a("horarios", {"nombre": "Primera", "ambito": "grupo", "objeto": "general/A", "dias": list(range(7)), "encender": hora.strftime("%H:%M"), "apagar": "", "antes": 10, "activo": True}); assert c < 300, r
llegadas, a_la_vez, vistas = {}, 0, False
fin = t0 + 420
while time.monotonic() < fin and len(llegadas) < len(GENTE):
    s = a("estado")[1]
    for e in s["escritorios"]:
        if e["estado"] == "listo":
            llegadas.setdefault(e["dueno_nombre"], round(time.monotonic() - t0, 1))
    a_la_vez = max(a_la_vez, sum(e["estado"] == "arrancando" for e in s["escritorios"]))
    tanda = next(iter(s.get("tandas", [])), None)
    vistas = vistas or bool(tanda)
    if tanda and not tanda["esperan"] and not any(e["estado"] == "arrancando" for e in s["escritorios"]):
        break
    time.sleep(1)
horario = a("horarios")[1]["horarios"][0]["resultado"]
print("     llegadas (s):", llegadas, "| horario:", horario, flush=True)
for e in escritorios():
    if e["estado"] != "listo":
        print("     no ha llegado:", e["dueno_nombre"], e["estado"], e["aviso"], flush=True)
ok("todas llegan a en marcha", len(llegadas) == len(GENTE), f"{len(llegadas)} de {len(GENTE)}")
ok("por tandas", vistas and 0 < a_la_vez <= TANDA, f"como mucho {a_la_vez} iniciándose a la vez")
ok("el horario lo cuenta", f"de {len(GENTE)} iniciados por tandas" in horario, horario)
ok("cada máquina contesta por dentro", all(espera(lambda: (vm(de[n], "hostname") or "").strip(), 60, 1) for n in llegadas))
vivas = [n for _, n in GENTE if n in llegadas]
assert len(vivas) >= 3, "hacen falta tres en marcha para probar el aula"
parada, ayuda, dentro_, sola = vivas[0], vivas[1], vivas[2], vivas[-1]

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    usuarios = {n: u for u, n in GENTE}

    def entra(nombre):
        q = pagina(nav); q.set_default_timeout(30000)
        q.goto(URL); q.get_by_label("Usuario").fill(usuarios[nombre]); q.get_by_label("Contraseña").fill(claves[usuarios[nombre]]); q.get_by_role("button", name="Entrar").click()
        temporal = q.get_by_label("Contraseña temporal")
        inicio = q.get_by_role("heading", name="Escritorios", exact=True)
        expect(temporal.or_(inicio).first).to_be_visible(timeout=30000)      # cifrar la clave tarda con el equipo cargado
        if temporal.count():
            temporal.fill(claves[usuarios[nombre]]); q.get_by_label("Contraseña nueva", exact=True).fill(NUEVA); q.get_by_label("Repite la contraseña nueva").fill(NUEVA); q.get_by_role("button", name="Guardar y continuar").click()
            expect(inicio).to_be_visible()
        return q

    # Estados distintos: una parada, una pide ayuda, una está dentro de su escritorio y el resto, sin abrir.
    de_ella = {n: entra(n) for _, n in GENTE}
    c, r = a(f"escritorios/{de[parada]}/apagar", {}); assert c < 300, r
    assert espera(lambda: next(e for e in escritorios() if e["id"] == de[parada])["estado"] == "apagado", 120), "no se para"
    q = de_ella[ayuda]; consola(q, de[ayuda])
    q.get_by_role("button", name="Pedir ayuda").click()
    expect(q.get_by_role("button", name="Ayuda pedida")).to_be_visible()
    q.goto(URL)          # vuelve a la lista: ya no está dentro
    assert espera(lambda: not next(e for e in escritorios() if e["id"] == de[ayuda]).get("en_uso"), 60), "sigue dentro"
    consola(de_ella[dentro_], de[dentro_])

    d = pagina(nav, a, viewport={"width": 1360, "height": 850}); d.set_default_timeout(20000)
    d.goto(URL + "/#aula")
    quienes = lambda: sorted(d.eval_on_selector_all("main .puesto .quien", "l=>l.map(x=>x.textContent)"))

    def ven(que, nombres_):
        v = espera(lambda: quienes() == sorted(nombres_), 20, .3)
        ok(que, v, f"se ve {quienes()}, se esperaba {sorted(nombres_)}")

    todos = [n for _, n in GENTE]
    ven("el aula enseña a toda la clase", todos)
    enmarcha = [n for n in vivas if n != parada]
    d.locator("[data-k=busca]").press_sequentially(dentro_.split()[0].lower().replace("á", "a").replace("í", "i"), delay=30)
    ven("buscar sin tildes ni mayúsculas", [dentro_])
    d.locator("[data-k=busca]").fill("")
    chip = lambda t: d.locator(".estados button", has_text=t)
    for texto_, quien in (("En marcha", enmarcha), ("Parados", [n for n in todos if n not in enmarcha]), ("Piden ayuda", [ayuda]), ("Dentro", [dentro_]),
                          ("Sin abrir", [n for n in enmarcha if n != dentro_])):
        chip(texto_).click(); ven(f"filtro «{texto_}»", quien)
        ok(f"la cuenta de «{texto_}»", chip(texto_).locator("small").inner_text() == str(len(quien)), chip(texto_).inner_text())
    d.screenshot(path=FOTOS / "aula-filtrado.png", full_page=True)

    # En grande, con las flechas, solo por las que están en marcha; la pantalla es la de verdad.
    chip("En marcha").click(); ven("otra vez las que están en marcha", enmarcha)
    orden = d.eval_on_selector_all("main .puesto .quien", "l=>l.map(x=>x.textContent)")
    d.get_by_role("button", name="Mirar la pantalla de " + orden[0]).click()
    barra = d.locator(".recorrido")
    for paso, tecla in enumerate([None] + ["ArrowRight"] * len(orden) + ["ArrowLeft"]):
        n = [0, *range(1, len(orden)), 0, len(orden) - 1][paso]
        if tecla:
            d.keyboard.press(tecla)
        t = time.monotonic()
        try:
            expect(barra).to_contain_text(f"{orden[n]} · {n + 1} de {len(orden)}")
            d.wait_for_url(f"**id={de[orden[n]]}*"); expect(d.locator("#estado")).to_have_text("Conectado", timeout=30000)
            d.wait_for_function(PINTADO, timeout=30000, polling=100)
            ok(f"en grande: {tecla or 'abrir'} enseña la pantalla de {orden[n]}", True, f"{time.monotonic() - t:.1f} s")
        except Exception as x:
            ok(f"en grande: {tecla or 'abrir'} enseña la pantalla de {orden[n]}", False, str(x).splitlines()[0]); break
    d.screenshot(path=FOTOS / "aula-grande.png")

    # Mensaje solo a los filtrados: primero quien pide ayuda, después una búsqueda.
    d.goto(URL + "/#aula"); d.locator("select").first.wait_for()
    d.locator("select").first.select_option("grupo:general/A")

    def mensaje(texto_, solo):
        d.locator(".util").get_by_role("button", name="Mensaje", exact=True).click()
        d.get_by_label("Mensaje", exact=True).fill(texto_)
        if solo:
            d.get_by_label("Enviarlo solo a la persona del filtro").check()
        d.get_by_role("button", name="Enviar", exact=True).click()
        expect(d.locator("dialog[open]")).to_have_count(0)

    chip("Piden ayuda").click(); ven("filtro antes del mensaje", [ayuda]); mensaje("solo para quien pide ayuda", True)
    chip("Todos").click(); d.locator("[data-k=busca]").fill(sola); ven("búsqueda antes del mensaje", [sola]); mensaje("solo para la buscada", True)
    d.locator("[data-k=busca]").fill(""); ven("sin filtro", todos); mensaje("para toda la clase", False)

    for nombre in todos:
        q = de_ella[nombre]
        if nombre in enmarcha:
            consola(q, de[nombre])
        else:
            q.goto(URL)
        quiero = {"para toda la clase"} | ({"solo para quien pide ayuda"} if nombre == ayuda else set()) | ({"solo para la buscada"} if nombre == sola else set())
        # En la consola van en «.notas»; en la lista de escritorios, dentro de la página.
        notas = q.locator(".notas" if nombre in enmarcha else "main")
        expect(notas).to_contain_text("para toda la clase")
        q.wait_for_timeout(2500)
        visto = {m for m in ("para toda la clase", "solo para quien pide ayuda", "solo para la buscada") if m in notas.inner_text()}
        ok(f"{nombre} ({'en su escritorio' if nombre in enmarcha else 'en el portal'}) ve lo suyo y nada más", visto == quiero, f"ve {sorted(visto)}")
        if nombre == ayuda:
            q.screenshot(path=FOTOS / "aula-mensaje.png")
    ok("sin errores de JavaScript", not errores, str(errores[:4]))
    nav.close()
print(json.dumps({"gente": len(GENTE), "megas": MEGAS, "tanda": TANDA, "llegan": len(llegadas), "primera_s": min(llegadas.values()), "ultima_s": max(llegadas.values()), "a_la_vez": a_la_vez}), flush=True)
print("FALLOS", cv.malos)
sys.exit(bool(cv.malos))
