"""Datos distintos para cada persona, con navegador y máquinas reales: cada alumno recibe su puerto, su carpeta, su código y su usuario;
Ana lo hace bien con los suyos, José deja en su archivo el código de Ana, y se corrige, se reinicia un escritorio y se vuelve a corregir.
Antes: cargo build en rust/ y VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva datos 8147
Las claves se generan aquí y no se muestran."""
import json, os, pathlib, secrets, shlex, sqlite3, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "datos"), os.environ.get("PUERTO", "8147")
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


def vm(uuid, orden, s=30):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, a)]


def resolver(uuid, datos, codigo):
    """Lo que haría la persona: un usuario, el archivo con un código y algo escuchando en su puerto."""
    carpeta = "/srv/" + datos["carpeta"]
    return vm(uuid, f"useradd -m {shlex.quote(datos['usuario'])}; mkdir -p {shlex.quote(carpeta)}; echo {shlex.quote(codigo)} > {shlex.quote(carpeta)}/clave.txt; "
                    f"systemd-run --unit=mio python3 -m http.server {int(datos['puerto'])} --directory {shlex.quote(carpeta)}; sleep 2; systemctl is-active mio")


HUECOS = [{"nombre": "puerto", "tipo": "puerto"}, {"nombre": "carpeta", "tipo": "palabra", "lista": "arboles"},
          {"nombre": "codigo", "tipo": "codigo"}, {"nombre": "usuario", "tipo": "usuario"}]


def crit(i, texto, **comprobacion):
    return {"id": f"crit{i:04}", "texto": texto, "puntos": 1, "comprobacion": comprobacion}


PRACTICA = {"titulo": "La tuya", "plantilla": "debian13xfce", "huecos": HUECOS,
            "enunciado": "Crea el usuario {{usuario}}, guarda {{codigo}} en /srv/{{carpeta}}/clave.txt y sirve algo en el puerto {{puerto}}.",
            "criterios": [crit(1, "Algo escucha en {{puerto}}", tipo="puerto", puerto="{{puerto}}", protocolo="tcp"),
                          crit(2, "Tu código está en /srv/{{carpeta}}", tipo="archivo", ruta="/srv/{{carpeta}}/clave.txt", contiene="{{codigo}}"),
                          crit(3, "Existe {{usuario}}", tipo="orden", orden="id -un {{usuario}}", como="admin", codigo=0, salida="{{usuario}}", compara="igual")]}


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    todos = []

    def persona(ancho=1360, oscuro=False):
        p = nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES", color_scheme="dark" if oscuro else "light").new_page(); p.set_default_timeout(20000); p.errores = []; todos.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e))); p.on("console", lambda x: p.errores.append(x.text) if x.type == "error" and "Failed to load resource" not in x.text else None)
        return p

    def foto(p, n, **k): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", **k)

    def pide(p, ruta, d=None): return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def espera(f, s=60):
        fin = time.time() + s
        while time.time() < fin:
            if v := f(): return v
            time.sleep(1)
        return f()

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c = {}
    for n, u, rol, g in (("Marta Soler", "marta", "docente", ""), ("Ana Gil", "ana", "alumno", "SMX 1A"), ("José Núñez", "jose", "alumno", "SMX 1A")):
        s, c[u] = pide(a, "personas", {"nombre": n, "usuario": u, "rol": rol, "grupo": g}); assert s < 300, c[u]
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.execute("INSERT INTO docencia VALUES(?,?)", (c["marta"]["id"], "SMX 1A"))
    d = entra("marta", c["marta"]["clave"])

    s, r = pide(d, "practicas", PRACTICA); assert s == 201, r
    pid = r["id"]
    d.get_by_role("link", name="Prácticas", exact=True).click()
    d.locator("tr", has_text="La tuya").get_by_role("button", name="Repartir").click(); q = d.get_by_role("dialog")
    q.locator("fieldset .casilla").first.click(); q.locator("select[name=ram]").select_option("1024"); q.get_by_label("Iniciar los escritorios al terminar").check()
    q.get_by_label("Puede pulsar «Comprobar»").check(); q.get_by_role("button", name="Ver qué se creará").click(); q.get_by_role("button", name="Crear 2 escritorios").click(); expect(d.locator("tbody tr")).to_have_count(2)
    rid = d.url.split("/")[-1]; foto(d, "01-clase")
    ok("los dos arrancan", espera(lambda: len(filas("SELECT 1 FROM escritorios WHERE estado='listo'")) == 2, 180))
    esc = {f["usuario"]: f for f in filas("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno")}
    for u in esc:
        ok(f"el agente de {u} contesta", espera(lambda: vm(esc[u]["uuid"], "echo si") == "si", 300))
    de = {p["usuario"]: p["datos"] for p in pide(d, f"repartos/{rid}")[1]["personas"]}
    ana, jose = de["ana"], de["jose"]
    ok("a cada uno le toca lo suyo", all(ana[k] != jose[k] for k in ana), (ana, jose))

    A, J = entra("ana", c["ana"]["clave"]), entra("jose", c["jose"]["clave"])
    t = json.dumps(pide(A, "repartos/mios")) + json.dumps(pide(A, "estado"))
    ok("la alumna lee sus datos, sin huecos a la vista", ana["codigo"] in t and "{{" not in t)
    ok("y no le llegan los de su compañero", jose["codigo"] not in t)
    ok("no puede abrir lo del docente", [pide(A, x)[0] for x in (f"practicas/{pid}", f"repartos/{rid}", f"repartos/{rid}/personas/{c['jose']['id']}")] == [403] * 3)

    ok("Ana lo resuelve con sus datos", (resolver(esc["ana"]["uuid"], ana, ana["codigo"]) or "").endswith("active"))
    ok("José, con el código de Ana", (resolver(esc["jose"]["uuid"], jose, ana["codigo"]) or "").endswith("active"))

    def corregir():
        pide(d, f"repartos/{rid}/corregir", {})
        espera(lambda: all(p["estado"] == "hecha" for p in pide(d, f"repartos/{rid}")[1]["personas"]), 180)
        return {p["usuario"]: p for p in pide(d, f"repartos/{rid}")[1]["personas"]}

    r = corregir()
    ok("Ana saca un 10 y José no", r["ana"]["propuesta"] == 10 and 0 < r["jose"]["propuesta"] < 10, {u: (p["propuesta"], p["pasa"]) for u, p in r.items()})
    s, x = pide(d, f"repartos/{rid}/personas/{c['jose']['id']}")
    ok("se avisa de que tiene el código de Ana", x["coincidencias"] == [{"criterio": 2, "de": "Ana Gil"}], x.get("coincidencias"))
    d.get_by_role("button", name="Revisar a José Núñez").click(); q = d.get_by_role("dialog"); q.get_by_text("Como la ve José Núñez").click(); foto(d, "02-persona"); q.get_by_role("button", name="Cancelar").click()

    def arranque():
        try: return vm(esc["ana"]["uuid"], "cat /proc/sys/kernel/random/boot_id")
        except Exception: return None                                   # mientras reinicia no hay agente

    antes = arranque(); vm(esc["ana"]["uuid"], "systemd-run --on-active=2 systemctl reboot")
    ok("tras reiniciar vuelve a contestar", espera(lambda: arranque() not in (None, antes), 300))
    resolver(esc["ana"]["uuid"], ana, ana["codigo"])
    r = corregir()
    ok("los datos no cambian y la nota tampoco", r["ana"]["datos"] == ana and r["jose"]["datos"] == jose and r["ana"]["propuesta"] == 10, r["ana"])

    J2 = persona(390, True); J2.context.add_cookies(J.context.cookies()); J2.goto(URL + "/#practicas"); expect(J2.locator(".practica")).to_contain_text(jose["puerto"]); foto(J2, "03-alumno-movil", full_page=True)
    ok("a 390 px nada se sale", J2.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"))
    ok("sin errores de JavaScript", not any(p.errores for p in todos), [p.errores[:3] for p in todos if p.errores]); nav.close()
print("FALLOS", malos); sys.exit(bool(malos))
