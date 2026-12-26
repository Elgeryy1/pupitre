"""Mide «enviar desde el panel y pegar con Ctrl+V» por RDP, cada vez en una sesión nueva y como lo hace real_entradas.py. Cuenta cuántas fallarían leyendo a una hora fija y cuántas esperando al fichero (VM + Chromium). Instancia como la de real_entradas.py.
Uso: INSTANCIA=entradas PUERTO=8153 [VECES=20] python pruebas/medir_pegar_rdp.py"""
import os, pathlib, secrets, sys, time
import real_entradas as E
from comun_visores import admin, ok, vm

VECES = int(os.environ.get("VECES", "20"))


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
    vm(i, "echo exec dbus-run-session startxfce4 > /home/alumno/.xsession; chown alumno: /home/alumno/.xsession")
    a("ajustes/visores", {"rdp": True})
    a(f"visores/{i}", {"navegador": True, "programa": False, "rdp": True, "rdp_usuario": "alumno"})
    fallos = fijos = 0
    leer = lambda: (E.dentro_rdp(i, "cat ~/r.txt") or "").replace("\r", "").strip()
    with sync_playwright() as pw:
        for n in range(VECES):
            vm(i, "systemctl stop xrdp xrdp-sesman; pkill -9 -u alumno -f 'Xorg :1|xrdp-chansrv|mousepad|dbus-run-session'; rm -f /tmp/.X1?-lock /tmp/.X11-unix/X1?; systemctl start xrdp-sesman xrdp; sleep 2", 60)
            nav = E.navegador(pw)
            p = nav.new_context(locale="es-ES", viewport={"width": 1280, "height": 800}).new_page()
            E.entrar_en(p, "ana")
            E.entrar_rdp(p, i, clave)
            fin = time.time() + 40
            while time.time() < fin and not (p.is_visible("#pantalla") and E.colores(p) > 40):
                p.wait_for_timeout(500)
            p.wait_for_timeout(5000)
            p.screenshot()
            E.dentro_rdp(i, "rm -f ~/r.txt; touch ~/r.txt; setsid mousepad ~/r.txt >/dev/null 2>&1 &")
            p.wait_for_timeout(5000)
            p.focus("#pantalla")
            for k in ("KeyH", "KeyO", "KeyL", "KeyA", "Space", "Semicolon", "KeyA", "Space"):
                p.keyboard.press(k)
            p.keyboard.down("AltRight"), p.keyboard.press("Digit2"), p.keyboard.up("AltRight")
            p.keyboard.press("Control+KeyS")
            p.wait_for_timeout(2000)
            p.screenshot()
            escrito = leer()
            p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyC")
            p.wait_for_timeout(1500)
            p.click("#portapapeles")
            p.screenshot()
            panel = p.input_value("dialog textarea").strip()
            texto = "del equipo: ñ € 1\nsegunda"
            p.fill("dialog textarea", texto)
            p.get_by_role("button", name="Enviar al escritorio").click()
            p.wait_for_timeout(800)
            p.focus("#pantalla")
            p.keyboard.press("Control+KeyA"), p.keyboard.press("Control+KeyV")
            t = time.time()
            p.wait_for_timeout(1500)
            p.keyboard.press("Control+KeyS")
            p.wait_for_timeout(1500)
            fija = leer()
            r = E.guardado(p, i, texto)
            fijos += fija != texto
            fallos += r != texto
            print(f"vuelta {n}: a hora fija {'bien' if fija == texto else 'FALLO'}, esperando {'bien' if r == texto else 'FALLO'} ({time.time() - t:.1f} s) escrito={escrito!r} panel={panel!r} fichero={r!r}", flush=True)
            nav.close()
    print(f"a hora fija: {fijos} fallos de {VECES}")
    ok(f"{VECES - fallos} de {VECES} pegados bien ({fallos} fallos)", not fallos)
    sys.exit(bool(fallos))


if __name__ == "__main__":
    main()
