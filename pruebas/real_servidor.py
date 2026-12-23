"""Avisos por correo, comprobación diaria con una máquina de verdad y con un fallo provocado, y el asistente de copias, en el navegador.
Uso: RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva servidor 8151; VENV=<entorno del portal> ~/vdi/venv-pruebas/bin/python pruebas/real_servidor.py"""
import json, os, pathlib, secrets, shutil, sqlite3, subprocess, sys, time
from playwright.sync_api import expect, sync_playwright

N = os.environ.get("INSTANCIA", "servidor"); URL = os.environ.get("URL", "http://127.0.0.1:8151"); DATOS = pathlib.Path.home() / "vdi/instancias" / N; X = "vdi" + N; AQUI = pathlib.Path(__file__).resolve().parents[1]
FOTOS = pathlib.Path(os.environ.get("FOTOS", pathlib.Path.home() / "vdi/fotos" / N)); FOTOS.mkdir(parents=True, exist_ok=True); CLAVE = secrets.token_urlsafe(12); fallos = 0
NAS = pathlib.Path(os.environ.get("NAS", DATOS.with_name(N + "-nas"))); VENV = os.environ["VENV"]


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, "" if bien else nota, flush=True)
def sh(*a): return subprocess.run(a, capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "LIBVIRT_DEFAULT_URI": "qemu:///system"}).stdout
def sql(q, *a):
    d = sqlite3.connect(DATOS / "portal.db", timeout=10); r = d.execute(q, a).fetchall(); d.commit(); d.close(); return r
def discos(): return {l.split()[0] for l in sh("virsh", "vol-list", "vdi").splitlines() if l.strip().startswith(X + "-")}
def maquinas(): return [d for d in sh("virsh", "list", "--name").split() if d.startswith(X + "-")]
def espera(f, plazo=60, cada=0.5):
    fin = time.time() + plazo
    while time.time() < fin:
        if x := f(): return x
        time.sleep(cada)


smtp = subprocess.Popen([VENV + "/bin/python", "-u", "-c", "import asyncio, json\nfrom pruebas.servicios import Smtp\nasync def f():\n    s = await Smtp().abrir(); print(s.puerto, flush=True); n = 0\n    while True:\n        await asyncio.sleep(.2)\n        for c in s.cartas[n:]: print(json.dumps(c), flush=True)\n        n = len(s.cartas)\nasyncio.run(f())"],
                        cwd=AQUI, stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
puerto = int(smtp.stdout.readline()); cartas = []
__import__("threading").Thread(target=lambda: [cartas.append(json.loads(l)) for l in smtp.stdout], daemon=True).start()
try:
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        p = nav.new_context(viewport={"width": 1360, "height": 900}, locale="es-ES").new_page(); p.set_default_timeout(20000); errores = []
        p.on("pageerror", lambda e: errores.append(str(e))); p.on("console", lambda x: errores.append(x.text) if x.type == "error" else None)
        p.goto(URL); p.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip())
        p.get_by_label("Tu nombre").fill("Marta Jefa"); p.get_by_label("Usuario").fill("jefa"); p.get_by_label("Contraseña", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña").fill(CLAVE)
        p.get_by_role("button", name="Crear cuenta y entrar").click(); expect(p.get_by_role("heading", name="Crea tu primer escritorio")).to_be_visible(); errores.clear()
        api = lambda ruta, m="GET", d=None: p.evaluate("async ([r, m, d]) => { const x = await fetch('/api/' + r, { method: m, headers: d ? { 'Content-Type': 'application/json' } : {}, body: d ? JSON.stringify(d) : undefined }); return { s: x.status, d: await x.json() }; }", [ruta, m, d])
        ir = lambda s: (p.evaluate("s => { location.hash = s; }", s), p.wait_for_timeout(900))
        def foto(n, *pantallas):
            for tema, ancho, alto in pantallas or (("claro", 1360, 900), ("oscuro", 1360, 900), ("claro", 390, 844)):
                p.set_viewport_size({"width": ancho, "height": alto}); p.evaluate("t => { document.documentElement.dataset.tema = t; }", tema); p.wait_for_timeout(250)
                ok(f"{n} {tema} {ancho}: nada se sale", not p.evaluate("() => document.documentElement.scrollWidth > innerWidth + 1")); p.screenshot(path=FOTOS / f"{n}-{tema}-{ancho}.png", full_page=not p.locator("dialog").count())
            p.set_viewport_size({"width": 1360, "height": 900}); p.evaluate("() => { document.documentElement.dataset.tema = 'claro'; }")

        print("Sin correo")
        expect(p.get_by_text("falta configurar el correo")).to_be_visible(); ok("aviso visible al entrar", True); foto("1-sin-correo")
        api("acceso/ajustes/correo", "POST", {"servidor": "127.0.0.1", "puerto": puerto, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test"}); sql("UPDATE personas SET correo='jefa@centro.test' WHERE usuario='jefa'")
        ok("correo configurado", sql("SELECT valor FROM ajustes WHERE clave='correo'")); ir("servidor"); p.get_by_role("button", name="Enviar una prueba").click()
        ok("la prueba llega", espera(lambda: cartas and cartas[0]["para"] == ["jefa@centro.test"] and "aviso de prueba" in cartas[0]["asunto"]), cartas); expect(p.get_by_text("Enviado. Mira el buzón.")).to_be_visible()

        print("Comprobación con una máquina de verdad"); antes = discos()
        for _ in range(40):
            if (r := api("cuidado/comprobar", "POST", {}))["s"] == 202: break
            print("  se deja para luego:", r["d"], flush=True); time.sleep(20)
        ok("empieza", r["s"] == 202); ok("se crea una máquina aparte", espera(lambda: any("-prueba-" in m for m in maquinas())), maquinas()); p.wait_for_timeout(2500); foto("2-comprobando", ("claro", 1360, 900))
        ok("no aparece como escritorio de nadie ni en el uso", not api("estado")["d"]["escritorios"] and api("estado")["d"]["recursos"]["ram_uso"] == 0 and not any("rueba" in m["nombre"] for m in api("servidor")["d"]["maquinas"]))
        espera(lambda: api("cuidado")["d"]["comprobando"] is None, 420, 2); h = api("cuidado")["d"]["historial"][0]; ok("sale bien", h["resultado"] == "bien", h); print("    ", h["texto"], round(h["segundos"]), "s")
        ok("no deja nada", discos() == antes and not maquinas() and not sql("SELECT * FROM sobrantes"), (discos(), maquinas()))

        print("Un encendido la retira"); r = api("cuidado/comprobar", "POST", {}); ok("empieza", r["s"] == 202, r); espera(maquinas)
        r = api("escritorios", "POST", {"nombre": "Clase", "plantilla": "debian13xfce", "ram": 4096, "cpu": 1, "red": "internet", "encender": True}); ok("el escritorio se crea", r["s"] == 201, r); i = r["d"].get("id")
        espera(lambda: api("cuidado")["d"]["comprobando"] is None, 60, 1); h = api("cuidado")["d"]["historial"][0]; ok("la comprobación se aparta", h["resultado"] == "luego", h); ok("solo queda el escritorio", len(maquinas()) == 1 and "-prueba-" not in maquinas()[0], maquinas())
        ok("y arranca", espera(lambda: api("estado")["d"]["escritorios"][0]["estado"] == "listo", 180, 2), api("estado")["d"]["escritorios"]); r = api("cuidado/comprobar", "POST", {}); ok("con la memoria ocupada no se comprueba", r["s"] == 409, r); print("    ", r["d"])
        api("escritorios/" + i, "DELETE"); espera(lambda: not api("estado")["d"]["escritorios"], 60, 1)

        print("Asistente de copias"); shutil.rmtree(NAS, ignore_errors=True); NAS.mkdir(mode=0o700); ir("copias"); p.get_by_role("button", name="Guardarlas en otro equipo").click(); foto("3-copias-donde"); p.get_by_role("button", name="Un NAS o un equipo con Windows").click()
        p.get_by_label("Nombre o dirección del NAS").fill("nas; reboot"); p.get_by_label("Carpeta compartida").fill("Copias del aula"); p.get_by_role("button", name="Ver los pasos").click(); expect(p.get_by_text("Escribe el nombre del NAS en la red")).to_be_visible()
        p.get_by_label("Nombre o dirección del NAS").fill("nas.centro.test"); p.get_by_role("button", name="Ver los pasos").click(); expect(p.get_by_text("Conecta la carpeta.")).to_be_visible(); foto("4-copias-pasos")
        p.get_by_role("button", name="Ya está, probar la carpeta").click(); p.get_by_role("button", name="Probar", exact=True).click(); expect(p.get_by_text("Esa carpeta no existe en el servidor")).to_be_visible()
        p.get_by_label("Carpeta en este servidor").fill(str(NAS)); p.get_by_role("button", name="Probar", exact=True).click(); usar = p.get_by_role("button", name="Guardar aquí las copias").or_(p.get_by_role("button", name="Usarla de todos modos")); expect(usar).to_be_visible(); foto("5-copias-probada"); usar.click()
        expect(p.get_by_text("Listo. Las copias se harán")).to_be_visible(); p.get_by_role("button", name="Hacer una copia ahora").last.click(); espera(lambda: api("copias")["d"]["trabajo"] is None and api("copias")["d"]["copias"], 600, 2); u = api("copias")["d"]; ok("la copia se hace en la carpeta elegida", u["ultima"]["ok"] and u["ruta"] == str(NAS) and len(list(NAS.glob("copia-*"))) == 1, u["ultima"]); print("    ", u["sitio"]); p.wait_for_timeout(3000); foto("6-copias-hecha")

        print("La copia se prueba de verdad"); r = api("escritorios", "POST", {"nombre": "Con apuntes", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet", "encender": True}); i = r["d"].get("id"); ok("escritorio", r["s"] == 201, r)
        ok("listo", espera(lambda: api("estado")["d"]["escritorios"][0]["estado"] == "listo", 200, 2)); api(f"escritorios/{i}/apagar", "POST", {}); ok("parado, para que la copia guarde su disco y su base por separado", espera(lambda: api("estado")["d"]["escritorios"][0]["estado"] == "apagado", 90, 1)); api("copias", "POST", {}); espera(lambda: api("copias")["d"]["trabajo"] is None and len(api("copias")["d"]["copias"]) == 2, 600, 2)
        suyos, suya = discos(), maquinas(); ir("servidor"); p.get_by_role("button", name="Probar la última copia").click(); n = espera(lambda: next((m for m in maquinas() if "-prueba-" in m), None), 300)
        ok("arranca en una máquina aparte, con su base sacada de la copia", n and any("-g0" in d for d in discos()), discos()); x = sh("virsh", "dumpxml", n or "nada"); ok("sin red", x and "network='" not in x and "type='udp'" not in x)
        p.wait_for_timeout(1500); foto("10-probando-copia", ("claro", 1360, 900)); espera(lambda: api("cuidado")["d"]["comprobando"] is None, 420, 2); h = api("cuidado")["d"]["historial"][0]; ok("la copia sirve", h["resultado"] == "bien" and h["que"] == "copia", h); print("    ", h["texto"], round(h["segundos"]), "s")
        ok("no deja nada y el escritorio de verdad sigue igual", discos() == suyos and maquinas() == suya, (discos(), maquinas())); f = max(NAS.glob("copia-*")); m = json.loads((f / "manifiesto.json").read_text()); f = f / next(q["archivo"] for q in m["discos"] if q["volumen"].startswith(X)); bueno = f.read_bytes(); f.unlink(); f.write_bytes(bueno[:len(bueno) // 2] + b"roto" + bueno[len(bueno) // 2 + 4:])
        api("cuidado/comprobar", "POST", {"copia": True}); espera(lambda: api("cuidado")["d"]["comprobando"] is None, 420, 2); h = api("cuidado")["d"]["historial"][0]; ok("una copia dañada se nota", h["resultado"] == "mal" and "no se ha podido recuperar" in h["texto"], h); print("    ", h["texto"]); ok("tampoco deja nada", discos() == suyos, discos())
        f.write_bytes(bueno); api("escritorios/" + i, "DELETE"); espera(lambda: not api("estado")["d"]["escritorios"], 60, 1)

        print("La carpeta se desmonta"); NAS.rename(fuera := NAS.with_name(NAS.name + "-fuera")); NAS.mkdir(); n = len(cartas); api("copias", "POST", {}); espera(lambda: api("copias")["d"]["trabajo"] is None and not api("copias")["d"]["ultima"]["ok"], 30)
        ok("no escribe nada en el disco local", list(NAS.iterdir()) == [], list(NAS.iterdir())); ok("lo dice", "no está conectada" in api("copias")["d"]["mal"], api("copias")["d"])
        ok("llega un correo solo, sin abrir «Servidor»", espera(lambda: len(cartas) > n, 100), cartas[n:]); print("    ", cartas[n:]); ok("sin rutas ni nombres", str(NAS) not in json.dumps(cartas) and "Marta" not in json.dumps(cartas)); p.wait_for_timeout(1500); ir("copias"); foto("7-copias-desconectada", ("claro", 1360, 900))
        NAS.rmdir(); fuera.rename(NAS)

        print("Fallo provocado: la plantilla no arranca (tarda unos minutos)"); vacia = f"{X}-vacia.qcow2"; sh("virsh", "vol-create-as", "vdi", vacia, "1G", "--format", "qcow2"); buena = sql("SELECT volumen FROM plantillas WHERE id='debian13xfce'")[0][0]; sql("UPDATE plantillas SET volumen=? WHERE id='debian13xfce'", vacia); n = len(cartas)
        for _ in range(40):
            if (r := api("cuidado/comprobar", "POST", {}))["s"] == 202: break
            time.sleep(20)
        ir("servidor"); espera(lambda: api("cuidado")["d"]["comprobando"] is None, 600, 3); h = api("cuidado")["d"]["historial"][0]; ok("se da cuenta", h["resultado"] == "mal" and "no contesta" in h["texto"], h); print("    ", h["texto"], round(h["segundos"]), "s"); ok("no deja máquinas ni discos", discos() == {vacia} and not maquinas(), discos())
        ok("llega el aviso", espera(lambda: any("comprobación diaria ha fallado" in c["texto"] for c in cartas[n:]), 100), cartas[n:]); p.wait_for_timeout(21000); foto("8-servidor"); ir(""); foto("9-aviso-arriba"); sql("UPDATE plantillas SET volumen=? WHERE id='debian13xfce'", buena); sh("virsh", "vol-delete", "--pool", "vdi", vacia)
        ok("un correo por problema, sin repetir", len([c for c in cartas if "comprobación diaria ha fallado" in c["texto"]]) == 1 and len([c for c in cartas if "copia de seguridad ha fallado" in c["texto"]]) == 1, [c["asunto"] for c in cartas])
        ok("sin errores de JavaScript", not [e for e in errores if "status of 4" not in e], errores[:5]); nav.close()
finally:
    smtp.kill(); shutil.rmtree(NAS, ignore_errors=True); shutil.rmtree(NAS.with_name(NAS.name + "-fuera"), ignore_errors=True)
print("FALLOS", fallos); sys.exit(bool(fallos))
