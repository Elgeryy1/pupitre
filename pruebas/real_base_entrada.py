"""Con una máquina de verdad: su reloj tras una pausa, ver lo que pregunta al apagarse y volver tras cortar la pantalla.
Antes: RAM=1024 bash pruebas/instancia.sh nueva visores 8095. Uso, con un Python que tenga Playwright: python pruebas/real_base_entrada.py"""
import comun_visores
from comun_visores import *
from playwright.sync_api import sync_playwright, expect
a = admin()
i = escritorio(a)
dom, atraso = m.dominio(fila(i)["uuid"]), lambda: round(time.time() - float(vm(i, "date +%s.%N")), 1)
# Sin quien corrija la hora desde internet, para ver solo lo que hace el portal
vm(i, "systemctl stop systemd-timesyncd chrony ntpsec 2>/dev/null; timedatectl set-ntp false"); print("atraso al empezar:", atraso())
dom.suspend(); time.sleep(40); dom.resume(); time.sleep(1); ok("una pausa atrasa el reloj de dentro", atraso() > 30, atraso())
dom.suspend(); time.sleep(20); m.seguir(fila(i)["uuid"]); time.sleep(2); ok("al seguir, el portal lo pone en hora", abs(atraso()) < 2, atraso())

with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome"))))
    x = nav.new_context(viewport={"width": 1280, "height": 800}, locale="es-ES"); k, v = a.galleta.split("=", 1); x.add_cookies([{"name": k, "value": v, "url": URL}])
    # Un sistema que tarda en apagarse porque espera a que alguien conteste
    vm(i, "systemd-run -q systemd-inhibit --what=shutdown:handle-power-key --mode=block sleep 600; (sleep 2; systemctl stop qemu-guest-agent) >/dev/null 2>&1 & disown")
    time.sleep(5); a(f"escritorios/{i}/apagar", {}); ok("se está parando", fila(i)["estado"] == "apagando", fila(i)["estado"])
    p = x.new_page(); p.goto(f"{URL}/consola?id={i}"); expect(p.locator("#estado")).to_have_text("Apagando…", timeout=15000); p.wait_for_timeout(1500); p.screenshot(path=FOTOS / "apagando.png")
    ok("se ve mientras se para", p.locator("#pantalla canvas").count() == 1 and p.locator("#corte").is_hidden())
    expect(p.locator("#corte-titulo")).to_have_text("El escritorio está parado", timeout=90000); p.screenshot(path=FOTOS / "parado.png"); ok("y al acabar lo dice", True)
    p.locator("#corte-boton").click(); expect(p.locator("#estado")).to_have_text("Conectado", timeout=90000); ok("se vuelve a encender desde ahí", True)
    nav.close()
print("Fallos:", comun_visores.malos); sys.exit(bool(comun_visores.malos))
