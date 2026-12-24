"""Retos con máquinas reales: que de verdad no haya salida, que el código llegue a cada máquina y que parar las apague.
Antes, con el portal de Rust ya compilado:
  VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva retos 8142
Las claves se generan aquí y no se muestran."""
import os, pathlib, re, secrets, socket, sqlite3, subprocess, sys, time
from playwright.sync_api import expect, sync_playwright
INST, PUERTO = os.environ.get("INSTANCIA", "retos"), os.environ.get("PUERTO", "8142")
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)
CODIGO = re.compile(r"PUPITRE(-[A-Z2-9]{4}){4}")


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def vm(uuid, orden, s=30):
    """Código de salida y lo que escribe, como root."""
    r = m.orden(uuid, "/bin/bash", ["-c", orden], s)
    return (r[0], r[1].decode(errors="replace").strip()) if r else (None, "")


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db"); db.row_factory = sqlite3.Row
    return [dict(f) for f in db.execute(sql, a)]


def direcciones():
    """Las del servidor: desde un escritorio de un reto no se tiene que llegar a ninguna."""
    r = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, check=True).stdout
    return [x.split()[3].split("/")[0] for x in r.splitlines() if not x.split()[3].startswith("127.")]


def sin_salida(quien, uuid):
    xml = subprocess.run(["virsh", "-c", "qemu:///system", "dumpxml", uuid], capture_output=True, text=True, check=True).stdout
    ok(f"{quien}: la máquina no tiene ninguna interfaz de red", "<interface" not in xml)
    ok(f"{quien}: dentro solo está el bucle local", vm(uuid, "ip -o link | grep -vc ': lo:'")[1] == "0", vm(uuid, "ip -br addr")[1])
    ok(f"{quien}: sin ruta a ninguna parte", vm(uuid, "ip -4 route; ip -6 route show default")[1] == "")
    ok(f"{quien}: no resuelve nombres de fuera", vm(uuid, "timeout 8 getent hosts debian.org")[0] != 0)
    for d in ["1.1.1.1", "192.168.122.1", *direcciones()]:
        for puerto in (53, 80, 443, 22, int(PUERTO)):
            c = vm(uuid, f"timeout 3 bash -c 'exec 3<>/dev/tcp/{d}/{puerto}'", 10)[0]
            if c == 0:
                ok(f"{quien}: NO debería llegar a {d}:{puerto}", False)
                break
        else:
            ok(f"{quien}: no llega a {d}", vm(uuid, f"ping -c1 -W2 {d}", 10)[0] != 0)


with sync_playwright() as pw:
    nav = pw.chromium.launch(executable_path=str(pathlib.Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])

    def persona():
        p = nav.new_context(locale="es-ES").new_page(); p.set_default_timeout(20000); return p

    def pide(p, ruta, d=None, metodo=None):
        metodo = metodo or ("POST" if d is not None else "GET")
        return p.evaluate("([r, m, d]) => fetch('/api/' + r, { method: m, headers: m === 'GET' ? {} : { 'Content-Type': 'application/json' }, body: m === 'POST' ? JSON.stringify(d || {}) : undefined }).then(async (x) => [x.status, await x.json().catch(() => null)])", [ruta, metodo, d])

    def entra(usuario, temporal):
        p = persona(); p.goto(URL); p.get_by_label("Usuario").fill(usuario); p.get_by_label("Contraseña").fill(temporal); p.get_by_role("button", name="Entrar").click()
        p.get_by_label("Contraseña temporal").fill(temporal); p.get_by_label("Contraseña nueva", exact=True).fill(CLAVE); p.get_by_label("Repite la contraseña nueva").fill(CLAVE); p.get_by_role("button", name="Guardar y continuar").click()
        expect(p.get_by_role("heading", name="Escritorios", exact=True)).to_be_visible(); return p

    def espera(f, s=120):
        fin = time.time() + s
        while time.time() < fin:
            if v := f(): return v
            time.sleep(1)
        return f()

    def estado(i): return filas("SELECT estado FROM escritorios WHERE id=?", i)[0]["estado"]

    a = persona(); a.goto(URL)
    a.get_by_label("Código de instalación").fill((DATOS / "codigo-instalacion").read_text().strip()); a.get_by_label("Tu nombre").fill("Administración"); a.get_by_label("Usuario").fill("admin")
    a.get_by_label("Contraseña", exact=True).fill(CLAVE); a.get_by_label("Repite la contraseña").fill(CLAVE); a.get_by_role("button", name="Crear cuenta y entrar").click(); expect(a.locator(".lado")).to_be_visible()
    c = {}
    for n, u, rol, g in (("Marta Soler", "marta", "docente", ""), ("Ana Gil", "ana", "alumno", "SMX 1A"), ("José Núñez", "jose", "alumno", "SMX 1A")):
        s, c[u] = pide(a, "personas", {"nombre": n, "usuario": u, "rol": rol, "grupo": g}); assert s < 300, c[u]
    db = sqlite3.connect(DATOS / "portal.db", timeout=20); db.execute("INSERT INTO docencia VALUES(?,?)", (c["marta"]["id"], "SMX 1A")); db.commit(); db.close()
    d, A, J = entra("marta", c["marta"]["clave"]), entra("ana", c["ana"]["clave"]), entra("jose", c["jose"]["clave"])

    s, r = pide(d, "despliegues", {"nombre": "Seguridad", "para": [{"con": "grupo", "valor": "general/SMX 1A"}], "piezas": [{"nombre": "Servidor", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}], "encender": False})
    assert s < 300, r
    esc = espera(lambda: (x := filas("SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.despliegue IS NOT NULL AND e.estado='apagado'")) and len(x) == 2 and {f["usuario"]: f for f in x}, 300)
    assert esc, "No se han creado los escritorios"
    despliegue = esc["ana"]["despliegue"]

    ok("apagados de fábrica", pide(d, "retos/ejemplos", {})[0] == 409)
    ok("los activa administración", pide(a, "retos/ajustes/activar", {"activo": True, "permiso": True})[0] == 200)
    pide(d, "retos/ejemplos", {}); reto = next(x["id"] for x in pide(d, "retos")[1] if x["titulo"] == "Cierra lo que está abierto")
    s, r = pide(d, f"equipos/{esc['jose']['id']}", {"red": "internet"}); assert s == 200, r
    s, r = pide(d, f"retos/{reto}/abrir", {"despliegue": despliegue}); ok("con una máquina con internet no se abre, y dice cuál", s == 409 and "José" in r["error"], r)
    pide(d, f"equipos/{esc['jose']['id']}", {"red": "aislada"})
    s, r = pide(d, f"retos/{reto}/abrir", {"despliegue": despliegue}); ok("con todo cerrado se abre", s == 201, r); partida = r["id"]
    ruta = "retos/partidas/" + partida

    for p, u in ((A, "ana"), (J, "jose")):
        ok(f"{u}: sin normas no arranca", pide(p, f"escritorios/{esc[u]['id']}/encender", {})[0] == 409)
        pide(p, ruta + "/normas", {}); s, r = pide(p, f"escritorios/{esc[u]['id']}/encender", {}); ok(f"{u}: arranca", s < 300, r)
    ok("se preparan las dos", espera(lambda: all(x["preparado"] for x in pide(d, ruta)[1]["personas"]), 240), pide(d, ruta)[1]["personas"])

    for u in ("ana", "jose"):
        sin_salida(u, esc[u]["uuid"])
    for que, camino, cuerpo in (("internet", "equipos/{}", {"red": "internet"}), ("sus tarjetas", "recursos/escritorio/{}/redes", {"redes": [0]})):
        s, r = pide(a, camino.format(esc["ana"]["id"]), cuerpo); ok(f"abierto, no se cambia {que}", s == 409, r)

    codigos = {u: vm(esc[u]["uuid"], "cat /var/lib/reto/codigo")[1] for u in esc}
    ok("cada máquina tiene su código, y son distintos", all(CODIGO.fullmatch(x) for x in codigos.values()) and len(set(codigos.values())) == 2)
    u = esc["ana"]["uuid"]
    c_, t = vm(u, "revisar-reto"); ok("sin arreglar no da el código", c_ != 0 and "Quedan 7 " in t and codigos["ana"] not in t, t)
    vm(u, "chmod 750 /srv/reto/datos; chmod 640 /srv/reto/datos/notas.csv /etc/reto/servicio.conf; chmod 700 /srv/reto/copia.sh; printf 'escucha = 127.0.0.1\\nclave = unaclavebastantelarga\\ndepurar = no\\n' >/etc/reto/servicio.conf")
    c_, t = vm(u, "revisar-reto"); ok("arreglado, lo da", c_ == 0 and codigos["ana"] in t)
    ok("el código de otra persona no puntúa", pide(A, ruta + "/entregar", {"codigo": codigos["jose"]})[1]["acertado"] is False)
    ok("el suyo sí", pide(A, ruta + "/entregar", {"codigo": codigos["ana"]})[1]["acertado"] is True)

    s, r = pide(d, ruta + "/parar", {}); ok("parar", s == 200 and r["apagadas"] == 2, r)
    ok("las dos quedan apagadas", espera(lambda: all(estado(esc[x]["id"]) == "apagado" for x in esc), 60))
    ok("y ninguna sigue en libvirt", not any(esc[x]["uuid"] in subprocess.run(["virsh", "-c", "qemu:///system", "list", "--uuid"], capture_output=True, text=True).stdout for x in esc))
    ok("parado, la red se vuelve a poder cambiar", pide(d, f"equipos/{esc['ana']['id']}", {"red": "internet"})[0] == 200)
    nav.close()
print("FALLOS", malos); sys.exit(bool(malos))
