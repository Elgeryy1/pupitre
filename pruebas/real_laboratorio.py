"""Una práctica preparada por un asistente, con máquinas reales: red sin DHCP. Un cliente MCP de verdad y sin modelo (las decisiones van escritas).
Comprueba lo que el motor simulado no puede: que los guiones estropean y arreglan una red de verdad, que la avería sigue en los clones de la
plantilla, que en ellos no queda rastro y que una alumna que la arregla saca un 10. Las claves se generan aquí y no se muestran.
Antes: cargo build en rust/ y VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva laboratorio 8145
Entorno: el del portal, más «mcp==2.4.0» y «playwright»."""
import asyncio, json, os, pathlib, re, secrets, sqlite3, sys, time
from mcp import Client, StdioServerParameters
from playwright.async_api import async_playwright, expect
INST, PUERTO = os.environ.get("INSTANCIA", "laboratorio"), os.environ.get("PUERTO", "8145")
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


def filas(sql, *a):
    with sqlite3.connect(DATOS / "portal.db", timeout=20) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, a)]


def escritorio(i): return filas("SELECT * FROM escritorios WHERE id=?", i)[0]


async def usa(c, nombre, /, **d):
    """(¿falló?, texto, datos entre marcas)"""
    r = await c.call_tool(nombre, d)
    t = "\n".join(x.text for x in r.content if x.type == "text")
    x = re.search(r"<datos-ajenos-(\w+)>\n(.*)\n</datos-ajenos-\1>", t, re.S)
    try: dentro = json.loads(x[2]) if x else None
    except ValueError: dentro = x[2]
    print("     ", nombre, "->", t[:200].replace("\n", " "), flush=True)
    return r.is_error, t, dentro


async def hasta(f, s=180):
    fin = time.time() + s
    while time.time() < fin:
        if v := await asyncio.to_thread(f): return v
        await asyncio.sleep(2)
    return None


def listo(i, s=180): return hasta(lambda: escritorio(i)["estado"] == "listo" and vm(escritorio(i)["uuid"], "echo si") == "si", s)


# Lo que se ve dentro de una máquina estropeada y sin tocar.
def estropeada(u): return (vm(u, "ip -4 -o addr show scope global") or "")
# El agente apunta en el diario cada orden que recibe, también esta: los patrones van partidos para que no se encuentren a sí mismos.
RASTRO = "grep -rIlE 'Mi primera w''eb|ges''tor\\(\\)|198\\.51\\.100\\.99' /root /home /tmp /var/tmp /var/log /srv /etc/systemd/system 2>/dev/null; journalctl --no-pager | grep -cE 'ges''tor|netplan ap''ply|poner fi''ja'"


async def principal():
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        paginas = []

        async def persona():
            p = await (await nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES")).new_page(); p.set_default_timeout(30000); p.errores = []; paginas.append(p)
            p.on("pageerror", lambda e: p.errores.append(str(e)))
            return p

        async def foto(p, n): await p.wait_for_timeout(500); await p.screenshot(path=FOTOS / f"{n}.png")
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
        await d.get_by_role("link", name="API", exact=True).click(); await d.get_by_role("button", name="Nueva clave").click()
        q = d.get_by_role("dialog"); await q.get_by_label("Para qué es").fill("Claude del portátil"); await q.get_by_label("Tu contraseña").fill(CLAVE); await q.get_by_role("button", name="Crear clave").click()
        k = await d.get_by_role("dialog", name="Clave de API", exact=True).locator("code").inner_text(); await d.get_by_role("button", name="Ya la he guardado").click()

        programa = Client(StdioServerParameters(command=sys.executable, args=[str(RAIZ / "asistente/pupitre_mcp.py")], env={"PUPITRE_URL": URL, "PUPITRE_CLAVE": k, "PATH": os.environ["PATH"]}))
        async with programa as c:
            # Dos escritorios con internet de la misma plantilla: el que se reparte y el de prueba
            ids = []
            for nombre in ("Para repartir", "De prueba"):
                _, t, _ = await usa(c, "crear_escritorio", nombre=nombre, plantilla="debian13xfce", memoria_gb=1, procesadores=1)
                ids.append(re.search(r"identificador (\w+)", t)[1])
            orig, copia = ids
            ok("los dos arrancan", await listo(orig, 600) and await listo(copia, 600))
            mal, t, x = await usa(c, "preparar_practica", escritorio=orig, ejemplo="red-sin-dhcp")
            ok("el borrador se crea", not mal, t)
            pid = re.search(r"identificador (\w+)", t)[1]
            mal, t, x = await usa(c, "validar_practica", borrador=pid, copia=copia, esperar=45)
            while not mal and t.startswith("Sigue"):
                mal, t, x = await usa(c, "validar_practica", borrador=pid, esperar=45)
            ok("la validación sale bien con máquinas de verdad", not mal and t.startswith("Validada"), t)
            for n, f in enumerate(x["pasadas"] if x else []):
                print("     ", f["nombre"], [(y["pasa"], y["dice"][:60]) for y in f["criterios"]], flush=True)
            u = escritorio(orig)["uuid"]
            ok("la que se reparte se queda con IP fija y sin DHCP", "198.51.100." in estropeada(u) and "dynamic" not in estropeada(u), estropeada(u))
            ok("tiene puerta de enlace, para que el arranque no se alargue", "default via 198.51.100.1" in (vm(u, "ip -4 route") or ""))
            ok("sin web hecha", vm(u, "ss -Hltn 'sport = :80' | wc -l; test -e /srv/web; echo $?") == "0\n1")
            mal, t, _ = await usa(c, "ver_borradores", borrador=pid)
            ok("el asistente lo ve", not mal, t)

        # Aprobar en el portal
        await d.get_by_role("link", name="Prácticas", exact=True).click(); await expect(d.get_by_role("heading", name="Borradores de tu asistente")).to_be_visible(); await foto(d, "01-borradores")
        await d.get_by_role("button", name="Revisar", exact=True).click(); q = d.get_by_role("dialog"); await foto(d, "02-revisar")
        await q.get_by_role("button", name="Aprobar").click(); await expect(d.get_by_role("heading", name="Borradores de tu asistente")).to_have_count(0)
        def plantilla(): return filas("SELECT p.* FROM plantillas p JOIN practicas x ON x.plantilla=p.id WHERE x.id=?", pid)
        ok("la plantilla se guarda", await hasta(lambda: plantilla() and plantilla()[0]["estado"] == "lista", 600))

        # Un clon de la plantilla: la avería sigue puesta y no cuenta nada
        s, r = await pide(d, "escritorios", {"nombre": "Clon", "plantilla": plantilla()[0]["id"], "ram": 1024, "cpu": 1, "red": "internet", "encender": True}); assert s < 300, r
        clon = r["id"]; ok("el clon arranca", await listo(clon, 600))
        u = escritorio(clon)["uuid"]; await asyncio.sleep(20)
        ok("el clon sigue con la red estropeada", "198.51.100." in estropeada(u) and "dynamic" not in estropeada(u), estropeada(u))
        r = vm(u, RASTRO); ok("el clon no lleva la solución ni rastro del guion", (r or "").split() == ["0"], r)

        # La solución a mano, como la haría una alumna, y la corrección con los criterios de la práctica
        red = vm(u, "printf '[Match]\\nName=e*\\n[Network]\\nDHCP=ipv4\\nLinkLocalAddressing=no\\n[DHCPv4]\\nClientIdentifier=mac\\n' > /etc/systemd/network/10-vdi.network; networkctl reload; networkctl reconfigure $(ls /sys/class/net | grep -m1 '^e'); sleep 8; ip -4 -o addr show scope global")
        ok("se puede arreglar", "dynamic" in (red or ""), red)
        vm(u, "mkdir -p /srv/web; echo '<h1>Mi primera web</h1>' > /srv/web/index.html; printf '[Unit]\\nDescription=Web\\n[Service]\\nExecStart=/usr/bin/python3 -m http.server 80 --directory /srv/web\\n[Install]\\nWantedBy=multi-user.target\\n' > /etc/systemd/system/web.service; systemctl daemon-reload; systemctl enable --now web; for i in $(seq 30); do curl -sf -o /dev/null 127.0.0.1 && break; sleep 1; done")

        async def probar(pasada):
            s, r = await pide(d, f"practicas/{pid}/probar", {"escritorio": clon, "pasada": pasada}); assert s < 300, r
            for _ in range(90):
                s, r = await pide(d, f"practicas/{pid}/prueba")
                if r["estado"] != "probando": return r
                await asyncio.sleep(2)

        r = await probar("resuelta"); ok("arreglada a mano, se cumplen los cuatro", [x["pasa"] for x in r["criterios"]] == [True] * 4, r)
        await pide(d, f"escritorios/{clon}/apagar", {}); await hasta(lambda: escritorio(clon)["estado"] == "apagado", 120); await pide(d, f"escritorios/{clon}/encender", {}); await listo(clon); await asyncio.sleep(15)
        r = await probar("resuelta"); ok("y sigue bien después de reiniciar", [x["pasa"] for x in r["criterios"]] == [True] * 4, r)
        ok("sin errores de JavaScript", not any(p.errores for p in paginas), [p.errores[:3] for p in paginas if p.errores]); await nav.close()
    print("FALLOS", malos); sys.exit(bool(malos))


asyncio.run(principal())
