"""«¿Qué ha cambiado?» con máquinas reales. Comprueba lo que el agente fingido no puede: que los guiones funcionan en un Debian de verdad,
cuánto tardan, cuánto ruido sale de un escritorio sin tocar (y después de reiniciarlo) y que lo que se hace dentro aparece.
Los grupos de cada mirada se imprimen enteros: el ruido hay que leerlo, no basta con que no falle.
Antes: cargo build en rust/ y VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva cambiado 8147
El escritorio que se cambia usa internet para instalar nginx. Las claves se generan aquí y no se muestran.
Entorno: el del portal, más «playwright»."""
import asyncio, os, pathlib, secrets, sqlite3, sys, time
from playwright.async_api import async_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "cambiado"), os.environ.get("PUERTO", "8147")
RAIZ = pathlib.Path(__file__).resolve().parents[1]
URL, DATOS, FOTOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(RAIZ))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


def vm(uuid, orden, s=60):
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return r[1].decode(errors="replace").strip() if r else None


def escritorio(i):
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.row_factory = sqlite3.Row
        return dict(db.execute("SELECT * FROM escritorios WHERE id=?", (i,)).fetchone())


async def hasta(f, s=180):
    fin = time.time() + s
    while time.time() < fin:
        if v := await asyncio.to_thread(f): return v
        await asyncio.sleep(2)
    return None


def listo(i, s=600): return hasta(lambda: escritorio(i)["estado"] == "listo" and vm(escritorio(i)["uuid"], "echo si") == "si", s)


async def principal():
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        paginas = []

        async def persona(ancho=1360):
            p = await (await nav.new_context(viewport={"width": ancho, "height": 850}, locale="es-ES")).new_page(); p.set_default_timeout(30000); p.errores = []; paginas.append(p)
            p.on("pageerror", lambda e: p.errores.append(str(e)))
            return p

        async def pide(p, ruta, d=None): return await p.evaluate("([r, d]) => fetch('/api/' + r, d ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) } : {}).then(async (x) => [x.status, await x.json()])", [ruta, d])

        async def entra(usuario, temporal):
            p = await persona(); await p.goto(URL); await p.get_by_label("Usuario").fill(usuario); await p.get_by_label("Contraseña").fill(temporal); await p.get_by_role("button", name="Entrar").click()
            await p.get_by_label("Contraseña temporal").fill(temporal); await p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); await p.get_by_label("Repite la contraseña nueva").fill(CLAVE); await p.get_by_role("button", name="Guardar y continuar").click()
            await expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

        a = await persona(); await a.goto(URL)
        await a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); await a.get_by_label("Tu nombre").fill("Administración"); await a.get_by_label("Usuario").fill("admin")
        await a.get_by_label("Contraseña", exact=True).fill(CLAVE); await a.get_by_label("Repite la contraseña").fill(CLAVE); await a.get_by_role("button", name="Crear cuenta y entrar").click(); await expect(a.locator(".lado")).to_be_visible()
        s, r = await pide(a, "personas", {"nombre": "Marta Soler", "usuario": "marta", "rol": "docente", "grupo": ""}); assert s < 300, r
        d = await entra("marta", r["clave"])

        async def crea(nombre):
            s, r = await pide(d, "escritorios", {"nombre": nombre, "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet", "encender": True}); assert s < 300, r
            assert await listo(r["id"]), f"«{nombre}» no arranca"
            await asyncio.sleep(30)  # que termine de arrancar antes de mirar
            return r["id"]

        async def mira(i, que, foto=False):
            t = time.time()
            if foto:
                s, r = await pide(d, f"escritorios/{i}/cambios/foto", {}); assert s == 202, (s, r)
            while True:
                s, r = await pide(d, f"escritorios/{i}/cambios", {"otra": False}); assert s < 300, (s, r)
                if r["estado"] != "mirando": break
                await asyncio.sleep(2)
            print(f"== {que}: {time.time() - t:.0f} s ==", r.get("resumen") or r.get("error"), "| sin comparar:", r.get("sin_comparar"), flush=True)
            for g in r.get("grupos", []):
                print("   ", g["titulo"], g["total"], [x["nombre"] for x in g["items"]], flush=True)
            return r

        def nombres(r, *ids): return [x["nombre"] for g in r.get("grupos", []) if g["id"] in ids for x in g["items"]]

        ref = await crea("Referencia")
        r = await mira(ref, "sin foto de la plantilla")
        ok("sin foto contesta y lo dice", r["estado"] == "hecho" and r["foto"] is None and r["sin_comparar"], r)
        await asyncio.sleep(6)
        r = await mira(ref, "guardar la referencia", foto=True)
        ok("la foto se guarda", r["estado"] == "hecho" and r["foto"], r)
        ok("la referencia contra sí misma no tiene cambios", r.get("resumen") == "No se ve ningún cambio.", r.get("resumen"))

        cam = await crea("Cambiado")
        r = await mira(cam, "otro escritorio sin tocar")
        ok("un escritorio sin tocar no da ruido", r.get("resumen") == "No se ve ningún cambio.", r.get("resumen"))
        await pide(d, f"escritorios/{cam}/apagar", {}); await hasta(lambda: escritorio(cam)["estado"] == "apagado", 180)
        await pide(d, f"escritorios/{cam}/encender", {}); assert await listo(cam); await asyncio.sleep(60)
        r = await mira(cam, "sin tocar, después de reiniciar")
        ok("ni después de reiniciar", r.get("resumen") == "No se ve ningún cambio.", r.get("resumen"))

        u = escritorio(cam)["uuid"]
        sale = vm(u, "export DEBIAN_FRONTEND=noninteractive; apt-get update >/dev/null && apt-get install -y nginx >/dev/null && echo bien", 600)
        ok("se instala nginx", sale == "bien", sale)
        casa = vm(u, "getent passwd 1000 | cut -d: -f6") or "/root"
        vm(u, "useradd -m pepe; echo '10.0.0.9 servidor' >> /etc/hosts; printf 'usuario = web\\npassword = secreto-de-prueba\\n' > /etc/prueba.conf")
        vm(u, f"mkdir -p {casa}/Practica /srv/web; echo hola > {casa}/Practica/apuntes.txt; echo '<h1>web</h1>' > /srv/web/index.html")
        await asyncio.sleep(6)
        s, r = await pide(d, f"escritorios/{cam}/cambios", {"otra": True}); assert s < 300, (s, r)
        r = await mira(cam, "con cambios")
        ok("sale nginx instalado", "nginx" in nombres(r, "instalados"), nombres(r, "instalados"))
        ok("sale que arranca solo", "nginx.service" in nombres(r, "servicios"), nombres(r, "servicios"))
        ok("sale la cuenta nueva", "pepe" in nombres(r, "cuentas"), nombres(r, "cuentas"))
        config = nombres(r, "config", "config_nueva")
        ok("sale la configuración tocada", "/etc/hosts" in config and "/etc/prueba.conf" in config, config)
        todos = [x["nombre"] for g in r["grupos"] for x in g["items"]]
        ok("salen los archivos de la carpeta personal y de /srv", f"{casa}/Practica/apuntes.txt" in todos and "/srv/web/index.html" in todos, todos)

        async def diff(ruta):
            while True:
                s, r = await pide(d, f"escritorios/{cam}/cambios/archivo", {"ruta": ruta})
                if r.get("estado") != "mirando": return s, r
                await asyncio.sleep(1)

        s, r = await diff("/etc/hosts")
        ok("se ven las líneas cambiadas de /etc/hosts", s == 200 and any("10.0.0.9" in x for x in r.get("lineas", [])), (s, r))
        con = [x["nombre"] for g in (await pide(d, f"escritorios/{cam}/cambios", {"otra": False}))[1]["grupos"] for x in g["items"] if x.get("diff")]
        if "/etc/prueba.conf" in con:
            s, r = await diff("/etc/prueba.conf")
            ok("la contraseña no se enseña", s == 200 and "secreto-de-prueba" not in str(r), "ha salido la contraseña")
        s, r = await diff("/etc/shadow")
        ok("shadow no se puede pedir", s == 404, (s, r))

        # La pantalla, con lo de una máquina de verdad
        await d.reload()
        tarjeta = d.locator(".tarjeta").filter(has_text="Cambiado").first
        await tarjeta.locator(".esquina details.menu summary").click(); await tarjeta.get_by_role("button", name="¿Qué ha cambiado?").click()
        await expect(d.locator(".cambiado-resumen")).to_be_visible(timeout=300000); await d.screenshot(path=FOTOS / "01-cambios.png")

        # Otra persona no lo ve
        s, r = await pide(a, "personas", {"nombre": "Nil", "usuario": "nil", "rol": "alumno", "grupo": "A"}); assert s < 300, r
        n = await entra("nil", r["clave"])
        s, r = await pide(n, f"escritorios/{cam}/cambios", {})
        ok("un alumno no ve lo de otra persona", s in (403, 404), (s, r))
        ok("sin errores de JavaScript", not any(p.errores for p in paginas), [p.errores[:3] for p in paginas if p.errores]); await nav.close()
    print("FALLOS", malos); sys.exit(bool(malos))


asyncio.run(principal())
