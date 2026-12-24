"""Maleta forense con máquinas reales: comprueba lo que el agente fingido no puede. Que el montaje llega por la entrada del agente y
no queda en el diario del invitado, que las fechas y los dueños están bien, que el caso se resuelve desde dentro, que sellar usa el
sha256sum de la máquina y que cambiar la prueba se nota. Y la web, en claro, oscuro y a 390 px. Las claves se generan aquí.
Antes: cargo build en rust/ y VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva maleta 8147
Entorno: el del portal, más «playwright»."""
import ast, base64, datetime, hashlib, io, os, pathlib, re, secrets, shlex, sqlite3, sys, tarfile, tempfile, time
from collections import Counter
from playwright.sync_api import sync_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "maleta"), os.environ.get("PUERTO", "8147")
PLANTILLA = os.environ.get("PLANTILLA", "debian13xfce")
RAIZ = pathlib.Path(__file__).resolve().parents[1]
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(RAIZ))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)
# Las respuestas se sacan como en la prueba con el agente fingido, sin repetir aquí cómo.
ns = {"re": re, "Counter": Counter, "datetime": datetime}
arbol = ast.parse((RAIZ / "rust/tests/maleta_solo.py").read_text())
exec(compile(ast.Module([n for n in arbol.body if isinstance(n, ast.FunctionDef) and n.name in ("leer", "hhmm", "investigar")], []), "maleta_solo", "exec"), ns)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


def vm(uuid, orden, s=60):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def filas(sql, *a):
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, a)]


def espera(f, s=600):
    fin = time.time() + s
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(2)
    return f()


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
    paginas = []

    def persona():
        p = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES").new_page()
        p.set_default_timeout(30000); p.errores = []; paginas.append(p)
        p.on("pageerror", lambda e: p.errores.append(str(e)))
        return p

    def foto(p, n):
        p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png", full_page=True)

    def pide(p, ruta, d=None):
        return p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, d])

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c = {}
    for n, u, rol, g in (("Marta Soler", "marta", "docente", ""), ("Ana Gil", "ana", "alumno", "SMX 1A"), ("José Núñez", "jose", "alumno", "SMX 1A")):
        s, c[u] = pide(a, "personas", {"nombre": n, "usuario": u, "rol": rol, "grupo": g}); assert s < 300, c[u]
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.execute("INSERT INTO docencia VALUES(?,?)", (c["marta"]["id"], "SMX 1A"))
    d, ana = entra("marta", c["marta"]["clave"]), entra("ana", c["ana"]["clave"])
    para = [{"con": "persona", "valor": str(c[u]["id"])} for u in ("ana", "jose")]

    for caso in ("cuenta", "portada", "borrado"):
        print("==", caso, flush=True)
        s, r = pide(d, "maletas", {"caso": caso, "plantilla": PLANTILLA, "para": para, "ram": 1024, "cpu": 1, "red": "aislada", "encender": True})
        assert s == 201, r
        mid = r["id"]
        montadas = espera(lambda: (x := pide(d, "maletas/" + mid)[1])["personas"] and len(x["personas"]) == 2 and all(p["montaje"] in ("listo", "error") for p in x["personas"]) and x)
        ok("se monta en los dos", montadas and all(p["montaje"] == "listo" for p in montadas["personas"]), montadas and [(p["usuario"], p["montaje"], p["aviso"]) for p in montadas["personas"]])
        uuids = {p["usuario"]: filas("SELECT uuid FROM escritorios WHERE id=?", p["escritorio"])[0]["uuid"] for p in montadas["personas"]}
        respuestas = {}
        for u, uuid in uuids.items():
            zona = vm(uuid, "timedatectl show -p Timezone --value") or "UTC"
            # La ayuda del motor corta cada respuesta a 4 KB: se trae a trozos.
            largo = int(vm(uuid, "tar -cz -C /srv maleta | base64 -w0 > /run/paquete; stat -c %s /run/paquete"))
            paquete = "".join(vm(uuid, f"dd if=/run/paquete bs=4000 skip={i} count=1 2>/dev/null") or "" for i in range(largo // 4000 + 1))
            assert len(paquete) == largo, (len(paquete), largo)
            vm(uuid, "rm -f /run/paquete")
            with tempfile.TemporaryDirectory() as t:
                tarfile.open(fileobj=io.BytesIO(base64.b64decode(paquete)), mode="r:gz").extractall(t, filter="data")
                os.environ["TZ"] = zona; time.tzset()
                try:
                    respuestas[u] = ns["investigar"](caso, pathlib.Path(t) / "maleta")
                except (AssertionError, StopIteration, ValueError, TypeError) as e:
                    ok(f"{u}: el caso se resuelve con lo que hay dentro", False, repr(e))
            ok(f"{u}: ningún archivo es reciente", vm(uuid, "find /srv/maleta -newermt '-1 day' | wc -l") == "0", vm(uuid, "find /srv/maleta -newermt '-1 day' | head"))
            # Las respuestas van partidas para que esta misma orden, que el agente también apunta, no se encuentre a sí misma.
            buscadas = [v for k, v in respuestas.get(u, {}).items() if k in ("usuario", "ip", "telefono", "archivo", "nueva")]
            patron = "|".join(re.escape(v[:2]) + "''" + re.escape(v[2:]) for v in buscadas)
            rastro = vm(uuid, f"journalctl --no-pager | grep -cE '{patron}'; ls /tmp /var/tmp /root | grep -ci maleta") if buscadas else None
            ok(f"{u}: ni el diario ni /tmp llevan las respuestas", (rastro or "").split() == ["0", "0"], rastro)
        ok("cada persona tiene sus datos", len(respuestas) == 2 and respuestas["ana"] != respuestas["jose"], respuestas)
        ok("el acceso del escritorio está y no desentona", (vm(uuids["ana"], "h=$(getent passwd 1000 | cut -d: -f6); ls -d $h/Desktop/Maleta $h/Escritorio/Maleta 2>/dev/null | wc -l") or "0") != "0")

        s, r = pide(ana, f"maletas/{mid}/empezar", {}); ok("Ana empieza", s == 200, r)
        for k, v in respuestas.get("ana", {}).items():
            s, r = pide(ana, f"maletas/{mid}/responder", {"pregunta": k, "respuesta": v}); ok(f"respuesta {k}", s == 200 and r["bien"], (s, r))

        # Cadena de custodia con el sha256sum de la propia máquina
        prueba = {"cuenta": "var/log/auth.log", "portada": "var/log/web/access.log", "borrado": "var/log/auth.log"}[caso]
        sha = (vm(uuids["ana"], f"sha256sum /srv/maleta/{shlex.quote(prueba)}") or "").split(" ")[0]
        s, r = pide(ana, f"maletas/{mid}/sellar", {"ruta": prueba, "sha": sha}); ok("se puede sellar", s == 202, (s, r))
        mio = lambda: next(x for x in pide(ana, "maletas/mias")[1] if x["id"] == mid)
        x = espera(lambda: not (y := mio())["ocupado"] and y, 90); ok("sellada e intacta", x and [(y["original"], y["ahora"]) for y in x["sellos"]] == [(True, "intacta")], x and (x["sellos"], x["aviso_sello"]))
        vm(uuids["ana"], f"echo linea-de-mas >> /srv/maleta/{shlex.quote(prueba)}")
        s, r = pide(ana, f"maletas/{mid}/custodia", {}); ok("se comprueba la custodia", s == 202, (s, r))
        x = espera(lambda: not (y := mio())["ocupado"] and y, 90); ok("cambiada se nota", x and x["sellos"][0]["ahora"] == "cambiada", x and x["sellos"])

        if caso == "cuenta":
            ana.goto(URL + "/#practicas"); expect(ana.get_by_role("heading", name="La cuenta que no era de nadie")).to_be_visible(); foto(ana, "01-alumna")
            ana.set_viewport_size({"width": 390, "height": 844}); foto(ana, "02-alumna-390")
            ok("a 390 px no se sale por los lados", ana.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
            ana.evaluate("document.documentElement.dataset.tema = 'oscuro'"); foto(ana, "03-alumna-oscuro")
            ana.set_viewport_size({"width": 1360, "height": 850})
            d.goto(URL + "/#practicas"); expect(d.get_by_role("heading", name="Maletas forenses")).to_be_visible(); foto(d, "04-lista")
            d.goto(URL + "/#practicas/" + mid); expect(d.get_by_role("button", name="Ver a Ana Gil")).to_be_visible(); foto(d, "05-seguimiento")
            d.get_by_role("button", name="Ver a Ana Gil").click(); expect(d.get_by_role("dialog")).to_be_visible(); foto(d, "06-persona"); d.get_by_role("button", name="Cerrar").last.click()
            d.set_viewport_size({"width": 390, "height": 844}); foto(d, "07-seguimiento-390"); d.set_viewport_size({"width": 1360, "height": 850})

        s, r = pide(d, f"maletas/{mid}/solucion", {"visible": True}); ok("se enseña la solución", s == 200, r)
        ok("Ana la ve", bool(mio()["solucion"]))
        # Libera la memoria antes del caso siguiente
        for p in montadas["personas"]:
            pide(d, f"escritorios/{p['escritorio']}/apagar", {})
        espera(lambda: all(filas("SELECT estado FROM escritorios WHERE id=?", p["escritorio"])[0]["estado"] == "apagado" for p in montadas["personas"]), 180)

    ok("sin errores de JavaScript", not any(p.errores for p in paginas), [p.errores[:3] for p in paginas if p.errores])
    nav.close()
print("FALLOS", malos); sys.exit(bool(malos))
