"""Prueba real del modo examen: dos alumnos con máquinas de verdad, navegador, programa de escritorio, escritorio remoto y enlace directo.
Instancia: VDI_PUERTO_SPICE=… VDI_PUERTO_RDP=… RAM=3072 PAPELERA=no pruebas/instancia.sh nueva examen 8144.
Uso, con un Python que tenga Playwright: INSTANCIA=examen PUERTO=8144 SIN_CAJA=1 python pruebas/real_examen.py"""
import contextlib, datetime, json, os, secrets, socket, sqlite3, struct, subprocess, sys, threading, time
from playwright.sync_api import expect, sync_playwright
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comun_visores as comun
from comun_visores import DATOS, FOTOS, INST, URL, Api, Canal, Principal, admin, alumno, leer_vv, ok, vm

RED = "curl -s -m 5 -o /dev/null -w '%{http_code}' https://deb.debian.org/"
NADA = dict(red="nada", portapapeles=False, archivos=False, sonido=False, usb=False, programa=False, rdp=False, enlace=False, otros=False)
errores = []


def bd(sql, *a):
    with contextlib.closing(sqlite3.connect(DATOS / "portal.db", timeout=20)) as db:
        db.row_factory = sqlite3.Row; r = [dict(f) for f in db.execute(sql, a)]; db.commit(); return r


def bien(c, ruta, cuerpo=None, metodo=None):
    s, d = c(ruta, cuerpo, metodo)
    assert s < 300, (ruta, s, d)
    return d


def hasta(f, s=60, cada=.3):
    t = time.time()
    while time.time() - t < s:
        try:
            if f(): return round(time.time() - t, 1)
        except Exception: pass
        time.sleep(cada)
    return None


def entrar(usuario, temporal):
    c, nueva = Api(), secrets.token_urlsafe(12)
    bien(c, "entrar", dict(usuario=usuario, clave=temporal)); bien(c, "clave", dict(actual=temporal, nueva=nueva)); return c


def pagina(nav, api, **mas):
    c = nav.new_context(**{"locale": "es-ES", "viewport": {"width": 1280, "height": 800}, **mas})
    if api:
        k, v = api.galleta.split("=", 1); c.add_cookies([{"name": k, "value": v, "url": URL}])
    p = c.new_page(); p.on("pageerror", lambda e: errores.append(str(e))); return p


def foto(p, n): p.wait_for_timeout(500); p.screenshot(path=FOTOS / f"{n}.png")
def copia_dentro(i, t): alumno(i, f"printf '{t}' | setsid xclip -selection clipboard -i >/dev/null 2>&1 &"); time.sleep(1.5)
def pega_dentro(i): return alumno(i, "timeout 6 xclip -selection clipboard -o")
def desde_fuera(p, t): p.evaluate("t=>{document.getElementById('texto').value=t;document.getElementById('enviar').click()}", t); p.wait_for_timeout(1500)


def rdp(contenido):
    """Primer mensaje de un cliente de escritorio remoto. Dentro contesta un eco, así que la conexión sirve de túnel de prueba."""
    ls = contenido.split("\r\n"); ficha = next(l for l in ls if l.startswith("loadbalanceinfo")).split(":s:")[1].encode()
    s, cuerpo = socket.create_connection(("127.0.0.1", int(ls[0].rsplit(":", 1)[1])), 10), ficha + b"\r\n" + struct.pack("<BBHI", 1, 0, 8, 1)
    s.sendall(struct.pack(">BBHBBHHB", 3, 0, 11 + len(cuerpo), 6 + len(cuerpo), 0xE0, 0, 0, 0) + cuerpo)
    return s, s.recv(200)


def cortada(s):
    s.settimeout(1)
    try:
        while s.recv(65536): pass
        return True
    except TimeoutError: return False
    except OSError: return True


adm = admin()
P = dict(plantilla="debian13xfce", ram=1024, cpu=2, red="internet", encender=False)
if not bd("SELECT 1 FROM personas WHERE rol='alumno'"):
    claves = {p["usuario"]: p["clave"] for p in bien(adm, "clase", dict(P, grupo="SMR 2", nombres=["Ana Gil", "Eva Paz"]))["personas"]}
    for u, n in (("marta", "Marta Roca"), ("luis", "Luis Vera")):
        d = bien(adm, "personas", dict(usuario=u, nombre=n, grupo="", rol="docente")); claves[u] = d["clave"]; bd("INSERT INTO docencia VALUES(?,'SMR 2')", d["id"])
    ANA, EVA, DOC, DOS = (entrar(u, claves[u]) for u in ("ana.gil", "eva.paz", "marta", "luis"))
    f = DATOS / "galletas-prueba"; f.write_text(json.dumps([c.galleta for c in (ANA, EVA, DOC, DOS)])); f.chmod(0o600)
else:
    ANA, EVA, DOC, DOS = (Api(g) for g in json.loads((DATOS / "galletas-prueba").read_text()))
(A, a), (E, e) = ((x["id"], x["dueno"]) for x in bd("SELECT e.id, e.dueno FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.rol='alumno' ORDER BY p.nombre"))
G = dict(tipo="grupo", valor="general/SMR 2")
examen = lambda **x: {**dict(titulo="Redes, tema 4", detalle="Configura el servidor web.\nPuedes usar los apuntes que hay en el escritorio.", ambito=G, minutos=3, permite=NADA, al_acabar="bloquear", encender=True), **x}
estado = lambda i: bd("SELECT estado FROM escritorios WHERE id=?", i)[0]["estado"]
puesto = lambda x, i: bd("SELECT * FROM examen_puestos WHERE examen=? AND escritorio=?", x, i)[0]
tarjetas = lambda i: subprocess.run(f"virsh -c qemu:///system domiflist vdi{INST}-{i}-g1 | tail -n +3; for m in $(virsh -c qemu:///system domiflist vdi{INST}-{i}-g1 | awk '/:/{{print $5}}'); do virsh -c qemu:///system domif-getlink vdi{INST}-{i}-g1 $m; done", shell=True, capture_output=True, text=True).stdout


def principal(nav):
    bien(adm, f"visores/{A}", {"rdp": True, "rdp_usuario": "alumno"})
    for i in (A, E): bien(adm, f"escritorios/{i}/encender", {}) if estado(i) == "apagado" else None
    ok("dos escritorios en marcha", all(hasta(lambda: estado(i) == "listo", 120) is not None for i in (A, E)))
    if not vm(A, "which xclip"): print("    ", vm(A, "apt-get update >/dev/null 2>&1; apt-get install -y --no-install-recommends xclip 2>&1 | tail -1", 250))
    ok("antes: con internet", [vm(i, RED) for i in (A, E)] == ["200", "200"])

    # Todo lo que puede estar abierto cuando empieza
    pa, pe = pagina(nav, ANA), pagina(nav, EVA)
    for p, i in ((pa, A), (pe, E)): p.goto(f"{URL}/consola?id={i}"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000)
    pa.wait_for_timeout(1500); desde_fuera(pa, "desde fuera, antes"); ok("antes: el portapapeles entra", pega_dentro(A) == "desde fuera, antes", pega_dentro(A))
    copia_dentro(A, "desde dentro, antes"); ok("antes: el portapapeles sale", pa.locator("#texto").input_value() == "desde dentro, antes", pa.locator("#texto").input_value())
    ruta = bien(adm, f"visores/{A}/enlace", {"dias": 1})["ruta"]; pl = pagina(nav, None); pl.goto(URL + ruta); expect(pl.locator("#estado")).to_have_text("Conectado", timeout=30000)
    vv = leer_vv(bien(ANA, f"visores/{A}/programa", {})["contenido"]); sp = Principal(vv); im = Canal(vv, comun.IMAGEN, 0, sp.sesion); im.leer_siempre()
    vm(A, "cat > /tmp/eco.py <<'F'\nimport socketserver\nclass H(socketserver.BaseRequestHandler):\n    def handle(self):\n        while d := self.request.recv(4096): self.request.sendall(d)\nsocketserver.ThreadingTCPServer.allow_reuse_address=True\nsocketserver.ThreadingTCPServer(('0.0.0.0',3389),H).serve_forever()\nF\nsetsid python3 /tmp/eco.py >/dev/null 2>&1 &"); time.sleep(1.5)
    sr, r = rdp(bien(ANA, f"visores/{A}/rdp", {})["contenido"]); sr.sendall(b"tunel"); ok("antes: abiertos el programa, el enlace y un túnel por escritorio remoto", b"tunel" in sr.recv(100) and pl.locator("#corte").is_hidden())
    # Y desde dentro, una conexión larga hacia fuera: no basta con impedir las nuevas
    vm(A, "cat > /tmp/larga.py <<'F'\nimport socket,time\nwhile True:\n    try:\n        s=socket.create_connection(('deb.debian.org',80),5); s.settimeout(3)\n        while True:\n            s.sendall(b'HEAD / HTTP/1.1\\r\\nHost: deb.debian.org\\r\\n\\r\\n'); assert s.recv(4096); open('/tmp/larga','w').write(str(time.time())); time.sleep(.5)\n    except Exception: time.sleep(.5)\nF\nsetsid python3 /tmp/larga.py >/dev/null 2>&1 &")
    viva = lambda: float(vm(A, "echo $(( $(date +%s) - $(date +%s -r /tmp/larga) ))"))
    ok("antes: una conexión larga hacia fuera", hasta(lambda: viva() <= 2, 15) is not None)
    bota = {i: vm(i, "cat /proc/sys/kernel/random/boot_id") for i in (A, E)}

    # Empieza
    x = bien(DOC, "examenes", examen(extra=[dict(persona=a, minutos=2)]))["id"]; t0 = time.time()
    n = hasta(lambda: " up" not in tarjetas(E).split("\n\n")[-1] and "down" in tarjetas(E), 20, .2); print("     red cortada a los", n, "s"); print("    ", tarjetas(A).replace("\n", " | "))
    ok("durante: sin internet, desde dentro", [vm(i, RED + " ; true", 30) for i in (A, E)] == ["000", "000"])
    time.sleep(5); ok("durante: la conexión larga también se ha quedado sin salida", viva() >= 5, f"{viva():.0f} s sin respuesta")
    ok("la máquina no se ha reiniciado", bota == {i: vm(i, "cat /proc/sys/kernel/random/boot_id") for i in (A, E)})
    vm(A, "for n in /sys/class/net/en*; do n=$(basename $n); ip link set $n down; ip link set $n up; done; systemctl restart systemd-networkd NetworkManager networking 2>/dev/null; sleep 6", 40)
    ok("ni como administrador de la máquina se recupera", vm(A, RED + " ; true", 30) == "000")
    ok("se cortan el programa, el túnel y el enlace", hasta(lambda: "fin" in im.tipos, 10) is not None and cortada(sr) and hasta(lambda: pl.locator("#corte").is_visible(), 15) is not None)
    expect(pl.locator("#corte-texto")).to_contain_text("enlace directo", timeout=15000)
    ok("la pantalla del navegador sigue", pa.locator("#estado").text_content() == "Conectado" and pa.locator("#red").is_hidden())
    for v in ("programa", "rdp"):
        s, d = ANA(f"visores/{A}/{v}", {}); ok(f"no se puede volver a abrir por {v}", s == 409, d.get("error"))
    try: Principal(vv); ok("el archivo ya descargado no sirve", False)
    except (ConnectionError, PermissionError, AssertionError) as err: ok("el archivo ya descargado no sirve", True, err)

    # Portapapeles, saltándose los botones de la página
    copia_dentro(A, "secreto de dentro"); desde_fuera(pa, "chuleta de fuera")
    ok("portapapeles: no entra", pega_dentro(A) == "secreto de dentro", pega_dentro(A)); copia_dentro(A, "otro secreto")
    ok("portapapeles: no sale", "secreto" not in pa.locator("#texto").input_value(), pa.locator("#texto").input_value())
    ok("los botones no están", pa.locator("#portapapeles").is_hidden() and pa.locator("#sonido").is_hidden())
    pa.locator(".reloj-examen").wait_for(); foto(pa, "01-consola-alumno")
    ok("sonido: no", ANA(f"escritorios/{A}/sonido")[0] in (400, 409), ANA(f"escritorios/{A}/sonido"))
    for m, r in (("POST", f"escritorios/{A}/restaurar"), ("DELETE", f"escritorios/{A}"), ("POST", f"equipos/{A}")): ok(f"no se puede {m} {r.split('/')[0]}", ANA(r, {} if m == "POST" else None, m)[0] in (403, 409))

    # Dos docentes
    s1, d1 = DOS(f"examenes/{x}/tiempo", dict(minutos=1, tenia=3)); s2, d2 = DOC(f"examenes/{x}/tiempo", dict(minutos=1, tenia=3)); ok("dos docentes a la vez no suman dos veces", (s1, s2) == (200, 409), d2)
    s, d = DOS("examenes", examen(titulo="Encima", empieza=time.time() + 60)); ok("no deja poner otro encima", s == 409, d.get("error"))
    pd = pagina(nav, DOC); pd.goto(f"{URL}/#examenes"); pd.get_by_role("heading", name="Redes, tema 4").wait_for(); foto(pd, "02-panel-docente")

    # Eva apaga y vuelve a encender: arranca sin red y no se queda esperándola
    bd("UPDATE escritorios SET apagar_tras=1, encendido=? WHERE id=?", time.time() - 3600, A); n = datetime.datetime.now() + datetime.timedelta(minutes=1)
    bien(DOC, "horarios", dict(nombre="Corta", ambito="escritorio", objeto=A, dias=[n.weekday()], encender=None, apagar=f"{n:%H:%M}"))
    bien(EVA, f"escritorios/{E}/apagar", {}); hasta(lambda: estado(E) == "apagado", 60); bien(EVA, f"escritorios/{E}/encender", {}); n = hasta(lambda: estado(E) == "listo", 90)
    ok("apagar y encender a mitad: arranca", n is not None, f"{n} s"); ok("  y sigue sin red", " up" not in tarjetas(E) and vm(E, RED + " ; true", 30) == "000", tarjetas(E).replace("\n", " | "))

    # El portal se reinicia
    antes = {i: puesto(x, i)["fin"] for i in (A, E)}; subprocess.run(["systemctl", "--user", "restart", f"vdi-{INST}"], check=True)
    n = hasta(lambda: DOC("estado")[0] == 200, 30); ok("el portal se reinicia a mitad", n is not None, f"{n} s"); ok("  con la misma hora de acabar", antes == {i: puesto(x, i)["fin"] for i in (A, E)})
    ok("  sin internet", vm(A, RED + " ; true", 30) == "000"); ok("  los límites siguen", ANA(f"visores/{A}/programa", {})[0] == 409)
    expect(pa.locator("#estado")).to_have_text("Conectado", timeout=40000); pa.wait_for_timeout(1500); desde_fuera(pa, "chuleta tras reiniciar"); ok("  el portapapeles sigue cerrado", "chuleta" not in (pega_dentro(A) or ""))
    ok("  la pantalla vuelve sola", True); pa.wait_for_timeout(500)
    alumno(A, "echo respuesta de Ana > /home/alumno/examen.txt; sync"); alumno(E, "echo respuesta de Eva > /home/alumno/examen.txt; sync")
    pe.locator(".aviso-fin:visible").wait_for(timeout=60000); foto(pe, "03-aviso-final")
    ok("ni el horario ni el apagado automático lo han parado", hasta(lambda: time.time() > antes[E] - 8, 200) is not None and estado(A) == "listo")

    # Acaba Eva; Ana, con su tiempo extra, sigue
    n = hasta(lambda: puesto(x, E)["fase"] == "hecho", 120); u = puesto(x, E); ok("Eva acaba a su hora", n is not None and 0 <= u["cerrado"] - u["fin"] < 5, f"{u['cerrado'] - u['fin']:.1f} s")
    ok("  con su punto guardado y bloqueada", (u["guardado"], u["bloqueado"], estado(E)) == (1, 1, "apagado"), [p["nombre"] for p in bd("SELECT nombre FROM puntos WHERE escritorio=?", E)])
    ok("  y su pantalla cerrada", hasta(lambda: pe.locator("#corte").is_visible(), 20) is not None); pe.wait_for_timeout(6000); foto(pe, "04-consola-acabado")
    ok("Ana sigue, con sus 2 minutos más y sin red", puesto(x, A)["fase"] == "dentro" and abs(antes[A] - antes[E] - 120) < 1 and vm(A, RED + " ; true", 30) == "000")
    s, d = EVA(f"escritorios/{E}/encender", {}); ok("Eva no puede volver a entrar", s == 409, d.get("error"))
    pi = pagina(nav, ANA); pi.goto(URL); pi.locator(".mi-examen").wait_for(); foto(pi, "05-inicio-alumno"); foto(pd, "06-panel-a-medias")
    n = hasta(lambda: puesto(x, A)["fase"] == "hecho", 200); u = puesto(x, A); ok("Ana acaba a la suya", n is not None and u["guardado"] == 1 and 0 <= u["cerrado"] - u["fin"] < 5, f"{(u['fin'] - puesto(x, E)['fin']) / 60:.1f} min después")
    ok("duración total", abs(antes[E] - t0 - 240) < 5, f"{antes[E] - t0:.0f} s para Eva: 3 min y 1 más para todos")
    hasta(lambda: bd("SELECT estado FROM examenes WHERE id=?", x)[0]["estado"] == "acabado", 20); foto(pd, "07-panel-acabado")

    # Después
    bien(DOC, f"escritorios/{E}/encender", {}); ok("el docente entra a corregir sin desbloquear", hasta(lambda: estado(E) == "listo", 90) is not None); ok("  está lo que hizo", vm(E, "cat /home/alumno/examen.txt") == "respuesta de Eva")
    ok("  Eva no", EVA(f"escritorios/{E}/apagar", {})[0] == 409); bien(DOC, f"examenes/{x}/desbloquear", {}); bd("UPDATE escritorios SET apagar_tras=0")
    bien(ANA, f"escritorios/{A}/encender", {}); ok("desbloqueado, Ana entra", hasta(lambda: estado(A) == "listo", 90) is not None)
    ok("después: con internet", all(hasta(lambda: vm(i, RED) == "200", 40) is not None for i in (A, E)), tarjetas(A).replace("\n", " | "))
    pt = bd("SELECT id FROM puntos WHERE escritorio=? AND tipo='examen'", A)[0]["id"]; alumno(A, "echo borrado > /home/alumno/examen.txt; sync")

    # Anular con la máquina en marcha: vuelve la red sin reiniciar y también el portapapeles
    y = bien(DOS, "examenes", examen(titulo="Otro", minutos=5, encender=False))["id"]; time.sleep(4); b = vm(E, "cat /proc/sys/kernel/random/boot_id"); ok("segundo examen: sin red", vm(E, RED + " ; true", 30) == "000")
    bien(DOC, f"examenes/{y}/anular", {}); n = hasta(lambda: vm(E, RED) == "200", 40); ok("al anularlo vuelve internet en marcha", n is not None and b == vm(E, "cat /proc/sys/kernel/random/boot_id"), f"{n} s")
    pa.goto(f"{URL}/consola?id={A}"); expect(pa.locator("#estado")).to_have_text("Conectado", timeout=30000); pa.wait_for_timeout(1500); desde_fuera(pa, "otra vez abierto"); ok("y el portapapeles", pega_dentro(A) == "otra vez abierto", pega_dentro(A))


def vistas(nav):
    """Lo demás: preparar desde la página, portapapeles con el programa, horas que chocan, empezar tarde, móvil y oscuro."""
    for i in (A, E): bien(adm, f"escritorios/{i}/encender", {}) if estado(i) == "apagado" else None; hasta(lambda: estado(i) == "listo", 90)
    # Se deja el programa pero no el portapapeles: lo corta el portal, no el programa
    x = bien(DOC, "examenes", examen(titulo="Con el programa", permite={**NADA, "programa": True, "red": "todo"}))["id"]; time.sleep(4)
    ok("con internet permitido, sigue", vm(A, RED) == "200"); sp = Principal(leer_vv(bien(ANA, f"visores/{A}/programa", {})["contenido"])); time.sleep(1.5)
    copia_dentro(A, "secreto por el programa")
    try: sale = sp.pegar(4)
    except Exception as err: sale = type(err).__name__
    try: sp.copiar("chuleta por el programa"); time.sleep(.5); h = threading.Thread(target=lambda: sp.entregar(4), daemon=True); h.start()
    except Exception: pass
    dentro = pega_dentro(A); ok("programa: no sale", "secreto" not in str(sale), sale); ok("programa: no entra", "chuleta" not in (dentro or ""), dentro)
    time.sleep(5); bien(DOC, f"examenes/{x}/anular", {}); time.sleep(3); bien(DOC, f"examenes/{x}", None, "DELETE")

    p = pagina(nav, DOC); p.goto(f"{URL}/#examenes"); p.get_by_role("button", name="Preparar un examen").first.click(); d = p.locator("dialog[open]")
    d.get_by_label("Título").fill("Examen de Linux"); d.get_by_label("Instrucciones").fill("Crea los usuarios de la hoja.\nDeja la contraseña que indica."); d.get_by_label("Duración en minutos").fill("55")
    d.get_by_label("Dar tiempo extra a").select_option(label="Eva Paz"); foto(p, "10-preparar"); d.evaluate("x=>x.scrollTop=9999"); foto(p, "11-preparar-abajo")
    d.get_by_label("Abrirlo con escritorio remoto").check(); ok("el escritorio remoto arrastra lo que no se puede quitar", d.get_by_label("Copiar y pegar con el equipo de fuera").is_checked()); d.get_by_label("Copiar y pegar con el equipo de fuera").uncheck(); ok("  y al revés", not d.get_by_label("Abrirlo con escritorio remoto").is_checked())
    d.get_by_label("Recibir y entregar archivos desde Pupitre").uncheck(); d.get_by_label("Sonido").uncheck(); d.get_by_label("Aparatos USB").uncheck()
    d.get_by_role("button", name="Empezar el examen").click(); p.get_by_role("heading", name="Examen de Linux").wait_for(); x = bd("SELECT id FROM examenes WHERE titulo='Examen de Linux'")[0]["id"]
    s, r = DOS("examenes", examen(titulo="Recuperación", empieza=time.time() + 86400, minutos=60)); ok("mañana sí cabe otro", s == 201, r)
    s, r = DOS("examenes", examen(titulo="Choca", empieza=time.time() + 3000)); ok("dentro de 50 minutos no", s == 409, r.get("error"))
    s, r = EVA("examenes"); ok("un alumno no ve el panel", s in (403, 404), s); s, r = EVA("estado"); ok("ni el tiempo extra ni los intentos de otros", "Ana" not in json.dumps(r.get("examen")), json.dumps(r.get("examen"), ensure_ascii=False)[:300])
    p.wait_for_timeout(2500); foto(p, "12-panel"); o = pagina(nav, DOC, color_scheme="dark"); o.goto(f"{URL}/#examenes"); o.get_by_role("heading", name="Examen de Linux").wait_for(); foto(o, "13-panel-oscuro")
    m = pagina(nav, DOC, viewport={"width": 390, "height": 844}); m.goto(f"{URL}/#examenes"); m.get_by_role("heading", name="Examen de Linux").wait_for(); foto(m, "14-panel-movil"); ok("en el móvil no se sale de ancho", m.evaluate("document.documentElement.scrollWidth<=innerWidth"))
    p.locator("details.menu summary").nth(1).click(); p.get_by_text("Dar más tiempo", exact=True).first.click(); foto(p, "15-mas-tiempo"); p.locator("dialog[open]").get_by_role("button", name="Dar más tiempo").click(); p.wait_for_timeout(1500); ok("más tiempo desde la página", len(bd("SELECT 1 FROM examen_extra WHERE examen=?", x)) == 2)
    n = pagina(nav, EVA, viewport={"width": 390, "height": 844}); n.goto(URL); n.locator(".mi-examen").wait_for(); foto(n, "16-alumno-movil"); n.goto(f"{URL}/consola?id={E}"); n.locator(".reloj-examen").wait_for(timeout=30000); foto(n, "17-consola-movil"); ok("  la consola tampoco", n.evaluate("document.documentElement.scrollWidth<=innerWidth"))
    q = pagina(nav, EVA, color_scheme="dark"); q.goto(URL); q.locator(".mi-examen").wait_for(); foto(q, "18-alumno-oscuro")
    bd("UPDATE examen_puestos SET fin=? WHERE examen=?", time.time() + 45, x); q.goto(f"{URL}/consola?id={E}"); q.locator(".aviso-fin:visible").wait_for(timeout=30000); foto(q, "19-ultimo-minuto"); bien(DOC, f"examenes/{x}/anular", {})


if __name__ == "__main__":
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        try:
            if "vistas" not in sys.argv: principal(nav)
            vistas(nav); ok("sin errores en las páginas", not errores, errores)
        finally: nav.close()
    print("FALLOS:", comun.malos); sys.exit(comun.malos > 0)
