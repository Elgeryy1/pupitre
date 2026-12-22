"""La consola en un Chromium de verdad contra un portal de mentira: cortes, rechazos y portapapeles. No necesita instancia ni enciende nada.
Uso: ~/vdi/venv-pruebas/bin/python pruebas/real_consola.py   (la carpeta web/novnc tiene que estar instalada)"""
import json, mimetypes, os, pathlib, struct, sys
from playwright.sync_api import sync_playwright
RAIZ, URL, malos = pathlib.Path(__file__).parents[1], "http://localhost:1", 0      # localhost: el navegador solo da el portapapeles a sitios de fiar


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


class Portal:
    """estado: el del escritorio. deja: si la pantalla se abre o se rechaza. error: (código, texto) para /api/estado."""
    def __init__(self, nav, antes="", **e):
        self.e = {"id": "a", "nombre": "Escritorio", "dueno": 1, "estado": "listo", "aviso": "", "mirando": 1, "visores": ["navegador"], **e}
        self.deja, self.error, self.abiertas, self.recibido, self.lento = True, None, [], [], 0
        self.p = nav.new_context(viewport={"width": 1200, "height": 800}, locale="es-ES").new_page()
        self.p.set_default_timeout(5000)
        if antes: self.p.add_init_script(antes)
        self.p.route("**/*", self.web); self.p.route_web_socket("**/pantalla", self.pantalla); self.p.route_web_socket("**/aula", lambda ws: None)

    def abrir(self):
        self.p.goto(URL + "/consola?id=a"); return self

    def web(self, r):
        ruta = r.request.url.removeprefix(URL).split("?")[0]
        if ruta == "/api/estado":
            if self.lento: self.p.wait_for_timeout(self.lento)
            if self.error: return r.fulfill(status=self.error[0], json={"error": self.error[1]})
            return r.fulfill(json={"escritorios": [self.e]})
        if ruta == "/api/yo": return r.fulfill(json={"persona": {"id": 1, "nombre": "Ana"}})
        if ruta.startswith("/api/"): return r.fulfill(json=[] if "mios" in ruta else {})
        f = RAIZ / ("web/consola.html" if ruta == "/consola" else ruta[1:])
        if ruta.endswith("/websock.js"):         # el WebSocket simulado de Playwright no pasa el examen que noVNC hace al suyo
            return r.fulfill(body=f.read_text().replace("throw new Error('Raw channel", "void ('Raw channel"), content_type="text/javascript")
        return r.fulfill(body=f.read_bytes(), content_type=mimetypes.guess_type(f.name)[0] or "text/plain") if f.is_file() else r.fulfill(status=404, body="")

    def pantalla(self, ws):
        """El saludo de QEMU y nada más: 4×2 píxeles que no llegan a pintarse."""
        self.abiertas.append(ws)
        if not self.deja: return ws.close()
        fase = [0]

        def llega(d):
            fase[0] += 1
            if fase[0] == 1: ws.send(b"\x01\x01")
            elif fase[0] == 2: ws.send(bytes(4))
            elif fase[0] == 3: ws.send(struct.pack(">HHBBBBHHHBBB3xI", 4, 2, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0, 1) + b"q")
            else: self.recibido.append(d if isinstance(d, bytes) else d.encode())
        ws.on_message(llega); ws.send(b"RFB 003.008\n")

    def dice(self): return self.p.locator("#red-texto").text_content() if self.p.locator("#red").is_visible() else ""


SIN_LEER = "Object.defineProperty(navigator, 'permissions', { value: { query: async () => { throw new TypeError('clipboard-read'); } } });"
CUENTA = "window.leidas = 0; const l = navigator.clipboard.readText.bind(navigator.clipboard); navigator.clipboard.readText = async () => { window.leidas++; return window.copiado ?? ''; };"

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    conectada = lambda x: x.p.wait_for_function("document.querySelector('#estado').textContent === 'Conectado'")

    x = Portal(nav).abrir(); conectada(x); ok("se abre", len(x.abiertas) == 1)
    x.deja = False; x.abiertas[-1].close(); x.p.wait_for_timeout(700)
    ok("un corte se dice", x.dice().startswith("Se ha cortado la conexión"), x.dice())
    x.deja = True; conectada(x); ok("y vuelve sola", not x.dice())

    # El motivo del rechazo se tiene que ver
    x = Portal(nav, mirando=6); x.deja = False; x.abrir(); x.p.wait_for_timeout(700)
    ok("demasiadas conexiones: lo dice", "demasiadas conexiones" in x.dice(), x.dice())
    x = Portal(nav); x.deja = False; x.abrir(); x.p.wait_for_timeout(700)
    ok("no ha llegado a abrirse: no habla de un corte", x.dice() and "cortado" not in x.dice(), x.dice())
    x = Portal(nav); x.error = 403, "Hay algo que debes aceptar en el portal antes de seguir."; x.abrir(); x.p.wait_for_timeout(700)
    ok("el portal contesta que no: se lee por qué", "debes aceptar" in x.dice() and ".." not in x.dice(), x.dice())

    # Pulsar dos veces no deja una conexión olvidada, que contaría para el tope de seis
    x = Portal(nav); x.deja = False; x.abrir(); x.p.wait_for_timeout(700); x.deja, antes, x.lento = True, len(x.abiertas), 300
    x.p.evaluate("() => { const b = document.getElementById('red-ya'); b.click(); b.click(); b.click(); }"); conectada(x); x.p.wait_for_timeout(1500)
    ok("tres pulsaciones, una conexión", len(x.abiertas) - antes == 1, f"{len(x.abiertas) - antes}")

    # Al pararse, el sistema puede preguntar si se guarda lo que hay a medias
    x = Portal(nav, estado="apagando"); x.abrir(); x.p.wait_for_timeout(1500)
    ok("mientras se para se puede ver", len(x.abiertas) == 1 and not x.p.locator("#corte").is_visible() and x.p.locator("#estado").text_content() == "Apagando…")

    # Portapapeles
    x = Portal(nav, CUENTA).abrir(); conectada(x); x.p.evaluate("() => { copiado = 'hola'; dispatchEvent(new Event('focus')); }"); x.p.wait_for_timeout(300)
    ok("lo copiado fuera entra solo", any(b"hola" in d for d in x.recibido))
    x.recibido.clear(); x.p.evaluate("() => { copiado = Array.from({ length: 3e6 }, () => String.fromCharCode(33 + Math.random() * 90)).join(''); dispatchEvent(new Event('focus')); }"); x.p.wait_for_timeout(1500)
    ok("un texto enorme no se envía: el servidor cortaría la pantalla", sum(map(len, x.recibido)) < 2**20, str(sum(map(len, x.recibido))))
    x.p.click("#portapapeles"); x.p.evaluate("() => { document.getElementById('texto').value = copiado; }"); x.p.click("#enviar"); x.p.wait_for_timeout(1500)
    ok("y a mano se dice", sum(map(len, x.recibido)) < 2**20 and "largo" in x.p.locator("#estado").text_content(), x.p.locator("#estado").text_content())
    x = Portal(nav, SIN_LEER + CUENTA).abrir(); conectada(x)
    x.p.evaluate("() => { copiado = 'hola'; dispatchEvent(new Event('focus')); document.getElementById('pantalla').dispatchEvent(new Event('pointerenter')); }"); x.p.wait_for_timeout(300)
    ok("donde el navegador pregunta cada vez (Firefox, Safari) no se lee solo", x.p.evaluate("leidas") == 0, str(x.p.evaluate("leidas")))

    # Abrir uno con otro programa no cambia cómo se abren los demás
    x = Portal(nav, visores=["navegador", "rdp"]).abrir(); conectada(x); x.p.click("#opciones"); x.p.click("#otros-botones button"); x.p.wait_for_timeout(400)
    claves = x.p.evaluate("Object.keys(localStorage).filter((k) => k.startsWith('visor-'))"); ok("la forma de abrir se recuerda por escritorio", claves == ["visor-1-a"], str(claves))

    # iPhone: no hay pantalla completa para una página
    x = Portal(nav, "Object.defineProperty(document, 'fullscreenEnabled', { value: false });").abrir(); conectada(x)
    ok("sin pantalla completa no se enseña el botón", not x.p.locator("#completa").is_visible())
    nav.close()
print("Todo bien" if not malos else f"{malos} fallos"); sys.exit(bool(malos))
