"""HTTPS de verdad: autoridad propia, navegador, escritorio por WebSocket cifrado, puerto que lleva al cifrado y rescate. Instancia creada con:
RAM=2048 VENV=… VDI_TLS=propio VDI_NOMBRES=127.0.0.1,localhost VDI_PUERTO_HTTP=18092 bash pruebas/instancia.sh nueva acceso 8092"""
import base64, hashlib, json, os, pathlib, secrets, sqlite3, ssl, subprocess, sys, tempfile, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright, expect
INST, PUERTO, HTTP = os.environ.get("INSTANCIA", "acceso"), os.environ.get("PUERTO", "8092"), os.environ.get("VDI_PUERTO_HTTP", "18092")
URL, DATOS, FOTOS = f"https://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
PY, AQUI, malos, CLAVE = os.environ["SERVICIOS"], pathlib.Path(__file__).parents[1], 0, secrets.token_urlsafe(14)
FOTOS.mkdir(parents=True, exist_ok=True)
def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)
def curl(*a): return subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", *a], capture_output=True, text=True)
with tempfile.TemporaryDirectory() as t, sync_playwright() as pw:
    der = pathlib.Path(t) / "raiz.crt"; pem = pathlib.Path(t) / "raiz.pem"
    subprocess.run(["curl", "-sk", "-o", der, URL + "/raiz.crt"], check=True); pem.write_text(ssl.DER_cert_to_PEM_cert(der.read_bytes()))
    ok("sin instalar la autoridad, no se acepta", curl(URL).returncode == 60); r = curl("--cacert", pem, URL); ok("con ella, sí", r.stdout.startswith("200"), r.stdout)
    ok("ningún archivo de claves legible por otros", all(f.stat().st_mode & 0o077 == 0 for f in (DATOS / "tls").iterdir()))
    r = curl(f"http://127.0.0.1:{HTTP}/algo?x=1"); ok("el puerto sin cifrar solo lleva al cifrado", r.stdout.split()[:1] in (["307"], ["308"], ["301"], ["302"]) and r.stdout.split()[1].startswith(URL), r.stdout)
    r = curl("-H", "Host: malo.test", f"http://127.0.0.1:{HTTP}/"); ok("y no a donde diga la cabecera Host", "malo.test" not in r.stdout, r.stdout)
    ok("TLS 1.1 no", subprocess.run(["curl", "-sk", "--tls-max", "1.1", URL], capture_output=True).returncode != 0)
    from cryptography import x509; from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    cert = x509.load_pem_x509_certificates((DATOS / "tls/servidor.pem").read_bytes())[0]; spki = base64.b64encode(hashlib.sha256(cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
    nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR") or str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--ignore-certificate-errors-spki-list=" + spki] + (["--no-sandbox"] if os.environ.get("SIN_CAJA") else []))
    c = nav.new_context(viewport={"width": 1360, "height": 850}, locale="es-ES"); p = c.new_page(); p.set_default_timeout(20000); er = []; p.on("pageerror", lambda e: er.append(str(e))); p.on("console", lambda x: er.append(x.text) if x.type == "error" and "Failed to load" not in x.text else None)
    p.goto(URL); p.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); p.get_by_label("Tu nombre").fill("Marta Vidal"); p.get_by_label("Usuario").fill("marta"); p.get_by_label("Contraseña", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña").fill(CLAVE)
    p.get_by_role("button", name="Crear cuenta y entrar").click(); expect(p.locator(".lado")).to_be_visible(); g = next(x for x in c.cookies() if x["name"] == "vdi_sesion"); ok("la sesión solo viaja cifrada", g["secure"])
    p.goto(URL + "/#acceso"); expect(p.locator("article", has_text="Dirección y cifrado")).to_contain_text("autoridad propia"); p.locator("summary", has_text="Huella").click(); p.wait_for_timeout(300); p.screenshot(path=FOTOS / "50-https.png")
    ok("la huella que enseña es la del archivo", hashlib.sha256(der.read_bytes()).hexdigest().upper() == p.locator("details code.largo").inner_text().replace(":", ""))
    e = p.evaluate("async () => { const s = await (await fetch('/api/estado')).json(); const r = await fetch('/api/escritorios', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nombre: 'Cifrado', plantilla: s.plantillas[0].id, ram: 1024, cpu: 1, red: 'internet', encender: true }) }); return r.json(); }")
    p.goto(URL + "/#escritorios"); expect(p.locator(".chapa.listo")).to_have_count(1, timeout=90000); p.goto(f"{URL}/consola?id={e['id']}"); expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000); p.wait_for_selector("#pantalla canvas"); p.wait_for_timeout(2500); p.screenshot(path=FOTOS / "51-https-consola.png"); ok("escritorio por WebSocket cifrado", True)
    ok("la política de seguridad no estorba", not er, str(er[:3]))
    # Rescate: contraseña temporal desde el servidor, con el portal en marcha
    r = subprocess.run([PY, "-m", "vdi.rescate", "marta"], cwd=AQUI, env={**os.environ, "VDI_DATOS": str(DATOS)}, capture_output=True, text=True); temporal = r.stdout.strip().rpartition(" ")[2]
    q = nav.new_context(locale="es-ES").new_page(); q.goto(URL); q.get_by_label("Usuario").fill("marta"); q.get_by_label("Contraseña").fill(CLAVE); q.get_by_role("button", name="Entrar", exact=True).click(); expect(q.get_by_role("alert").last).to_be_visible(); q.get_by_label("Contraseña").fill(temporal); q.get_by_role("button", name="Entrar", exact=True).click(); expect(q.get_by_role("heading", name="Elige tu contraseña")).to_be_visible(); ok("rescate de administración", True)
    ok("rescate no toca otras cuentas", subprocess.run([PY, "-m", "vdi.rescate", "nadie"], cwd=AQUI, env={**os.environ, "VDI_DATOS": str(DATOS)}, capture_output=True).returncode == 1)
print("FALLOS:", malos); sys.exit(bool(malos))
