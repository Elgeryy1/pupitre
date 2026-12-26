"""Repite solo «enviar desde el panel y pegar con Ctrl+V» por RDP y cuenta fallos (VM + Chromium). Instancia como la de real_entradas.py.
Uso: INSTANCIA=entradas PUERTO=8153 [VECES=40] python pruebas/medir_pegar_rdp.py"""
import os, pathlib, secrets, sys, time
import real_entradas as E
from comun_visores import admin, ok, vm

VECES = int(os.environ.get("VECES", "40"))
MARCAS = [("async function deAqui(t) {", "console.log('PG deAqui', JSON.stringify(t), JSON.stringify(aqui));"),
          ("function aEsteEquipo(t) {", "console.log('PG aEsteEquipo', JSON.stringify(t));"),
          ("async function pega(texto) {", "console.log('PG pega', JSON.stringify(texto));"),
          ("function copiado(c) {", "console.log('PG copiado', JSON.stringify([...c.items()].map((x) => [x.mimeType(), x.value()])));")]


def marcado(ruta):
    r = ruta.fetch()
    t = r.text()
    for donde, que in MARCAS:
        assert donde in t, donde
        t = t.replace(donde, donde + " " + que)
    t = t.replace('motor.init("warn")', 'motor.init("debug")')
    ruta.fulfill(response=r, body=t)


def main():
    from playwright.sync_api import sync_playwright
    a = admin()
    ana = E.cuenta(a, "ana", "Ana Pérez")
    a("ajustes/entradas", {"ssh": True, "web": True, "quien": {q: [{"con": "grupo", "valor": "general/SMX 1A"}] for q in ("ssh", "web")}})
    i = E.de(a, ana, "Mi Debian")
    clave = "prueba" + secrets.token_hex(6)
    vm(i, f"echo 'alumno:{clave}' | chpasswd")
    if not vm(i, "which xrdp"):
        vm(i, "apt-get update >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends xrdp xorgxrdp xauth >/dev/null 2>&1", 300)
    print(vm(i, "which xclip || DEBIAN_FRONTEND=noninteractive apt-get install -y xclip 2>&1 | tail -1; dpkg -l xrdp | tail -1", 300))
    vm(i, "echo exec dbus-run-session startxfce4 > /home/alumno/.xsession; chown alumno: /home/alumno/.xsession; sed -i 's/^#\\?LogLevel=.*/LogLevel=DEBUG/' /etc/xrdp/sesman.ini; systemctl restart xrdp-sesman xrdp; sleep 1")
    a("ajustes/visores", {"rdp": True})
    a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": True, "rdp_usuario": "alumno"})
    fallos = 0
    with sync_playwright() as pw:
        nav = E.navegador(pw)
        p, dicho, t0 = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800}).new_page(), [], time.time()
        p.on("console", lambda m: dicho.append(f"{time.time() - t0:8.2f} {m.text[:400]}"))
        p.on("pageerror", lambda e: dicho.append("ERROR " + str(e)))
        p.route("**/web/rdp.js*", marcado)
        E.entrar_en(p, "ana")
        E.entrar_rdp(p, i, clave)
        fin = time.time() + 40
        while time.time() < fin and not (p.is_visible("#pantalla") and E.colores(p) > 40):
            p.wait_for_timeout(500)
        p.wait_for_timeout(5000)
        E.dentro_rdp(i, "rm -f ~/r.txt; touch ~/r.txt; setsid mousepad ~/r.txt >/dev/null 2>&1 &")
        p.wait_for_timeout(5000)
        leer = lambda: (E.dentro_rdp(i, "cat ~/r.txt") or "").replace("\r", "").strip()
        duenyo = lambda: (E.dentro_rdp(i, "timeout 5 xclip -selection clipboard -o -t TARGETS 2>&1 | tr '\\n' ' '; echo; timeout 5 xclip -selection clipboard -o 2>&1"),)
        for n in range(VECES):
            p.focus("#pantalla")
            p.keyboard.press("Control+KeyA")
            for k in ("KeyH", "KeyO", "KeyL", "KeyA"):
                p.keyboard.press(k)
            p.keyboard.press("Control+KeyS")
            p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyC")
            p.wait_for_timeout(1500)
            desde = len(dicho)
            p.click("#portapapeles")
            panel = p.input_value("dialog textarea").strip()
            texto = f"del equipo {n}: ñ € 1\nsegunda"
            p.fill("dialog textarea", texto)
            p.get_by_role("button", name="Enviar al escritorio").click()
            p.wait_for_timeout(800)
            p.focus("#pantalla")
            p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyV")
            p.wait_for_timeout(1500)
            p.keyboard.press("Control+KeyS")
            p.wait_for_timeout(1500)
            r = leer()
            if r == texto and panel == "hola":
                print(f"vuelta {n}: bien", flush=True)
                continue
            fallos += 1
            print(f"vuelta {n}: FALLO panel={panel!r} fichero={r!r}", flush=True)
            p.screenshot(path=str(E.FOTOS / f"pegar-{n}.png")) if E.FOTOS.is_dir() else None
            p.wait_for_timeout(4000); p.keyboard.press("Control+KeyS"); p.wait_for_timeout(1000)
            print("   más tarde, sin tocar:", repr(leer()))
            print("   portapapeles de la sesión:", repr(duenyo()))
            p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyV"), p.wait_for_timeout(2000), p.keyboard.press("Control+KeyS"), p.wait_for_timeout(1000)
            print("   segundo Ctrl+V:", repr(leer()))
            for x in [x for x in dicho[desde:] if "PG " in x or any(y in x.lower() for y in ("clip", "format", "error", "warn"))][-60:]:
                print("   nav", x)
            print("   chansrv:", E.vm(i, "tail -n 40 /home/alumno/.local/share/xrdp/xrdp-chansrv*.log | grep -iE 'clip|selection|error|warn' | tail -25"), flush=True)
        print("    primeras líneas del navegador:", *[x for x in dicho if "PG " in x or "clip" in x.lower()][:30], sep="\n   ")
        nav.close()
    ok(f"{VECES - fallos} de {VECES} pegados bien ({fallos} fallos)", not fallos)
    sys.exit(bool(fallos))


if __name__ == "__main__":
    main()
