"""Las ideas sueltas que tocan la máquina, con libvirt real y tres escritorios Debian de 1 GB: por qué se paró, última copia
buena, cuaderno, nube de clase, editar varios, árbol de plantillas, permisos del alumnado, «No abrir solo», «¿Por qué no me
va?», carrera y atascados. Solo en un servidor desechable. Tarda más de media hora (hay una parada por norma, con su aviso).

    VDI_PRUEBA_PORTAL=/ruta/de/pupitre ~/vdi/venv/bin/python pruebas/real_ideas_sueltas.py [sección ...]

Arranca su propio portal (el de Rust, de depuración) como la instancia «sueltas» y al acabar la quita entera.
Con SIMULADO=1 no toca libvirt: ensaya las llamadas con el motor simulado y dice qué deja sin mirar.
El tiempo que llevan encendidos se finge cambiando la base."""
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi.almacen import Almacen

SIMULADO = bool(os.environ.get("SIMULADO"))
N, PUERTO = "sueltas", int(os.environ.get("PUERTO", "8099"))
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / N
COPIAS = pathlib.Path.home() / f"vdi/instancias/{N}-copias"
ENTORNO = {**os.environ, "VDI_DATOS": str(DATOS), "VDI_PREFIJO": "vdi" + N, "VDI_FILTRO": f"vdi{N}-alumno",
           "VDI_PUERTO": str(PUERTO), "VDI_RAM_MAX": os.environ.get("VDI_RAM_MAX", "4608"),
           "VDI_PRUEBA_MEMORIA": os.environ.get("VDI_PRUEBA_MEMORIA", "8192"), "VDI_PRUEBA_COMPARTIDA": "1",
           "LIBVIRT_DEFAULT_URI": "qemu:///system"}
malos, saltados, portal = 0, [], None
S, ID = {}, {}          # sesiones y números de cada persona
CLASE = "general/A"


def ok(que, vale, dato=""):
    global malos
    malos += not vale
    print("OK   " if vale else "FALLO", que, str(dato)[:300], flush=True)


def salta(que):
    saltados.append(que)
    print("SALTA", que, flush=True)


def quitar():
    if not SIMULADO:
        subprocess.run(["bash", AQUI / "pruebas/instancia.sh", "quitar", N], check=True)
    for d in (DATOS, COPIAS):
        if d.exists():
            os.chmod(d, 0o700)
            shutil.rmtree(d)


def arrancar():
    global portal
    registro = (DATOS.parent / f"{N}.log").open("a")
    if SIMULADO:
        env = {k: v for k, v in ENTORNO.items() if k != "PUPITRE_LIBVIRT"} | {"PUPITRE_MODO": "solo", "PUPITRE_WEB": str(AQUI / "web")}
        portal = subprocess.Popen([os.environ["VDI_PRUEBA_PORTAL"]], env=env, stdout=subprocess.DEVNULL, stderr=registro)
    else:
        portal = subprocess.Popen(["bash", AQUI / "pruebas/portal.sh"], env=ENTORNO, stdout=subprocess.DEVNULL, stderr=registro)
    hasta(lambda: api("yo", como=None, falla=False) is not None, 60, "el portal no arranca")


def matar():
    portal.kill()
    portal.wait()


def pide(metodo, ruta, datos=None, como="admin"):
    """(código, respuesta). Sin respuesta del portal, (0, None)."""
    cab = {"Origin": URL, "Content-Type": "application/json"}
    if como:
        cab["Cookie"] = "vdi_sesion=" + S[como]
    cuerpo = json.dumps(datos or {}).encode() if metodo == "POST" else None
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/{ruta}", cuerpo, cab, method=metodo), timeout=120) as r:
            x = r.read()
            return r.status, json.loads(x) if x[:1] in (b"{", b"[") else x
    except urllib.error.HTTPError as e:
        x = e.read()
        return e.code, json.loads(x) if x[:1] == b"{" else x
    except OSError:
        return 0, None


def api(ruta, datos=None, como="admin", metodo=None, falla=True):
    c, r = pide(metodo or ("GET" if datos is None else "POST"), ruta, datos, como)
    if c >= 300 or c == 0:
        if not falla:
            return None
        raise AssertionError((ruta, como, c, r))
    return r


def filas(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=30)
    try:
        with db:
            return db.execute(sql, a).fetchall()
    finally:
        db.close()


def hasta(f, s, que, cada=1):
    fin = time.time() + s
    while time.time() < fin:
        if v := f():
            return v
        time.sleep(cada)
    raise AssertionError(que)


def ficha(i, como="admin"):
    return next((e for e in api("estado", como=como)["escritorios"] if e["id"] == i), None)


def estado(i):
    f = filas("SELECT estado FROM escritorios WHERE id=?", i)
    return f[0][0] if f else None


def uuid(i):
    return filas("SELECT uuid FROM escritorios WHERE id=?", i)[0][0]


def virsh(*a):
    return subprocess.run(["virsh", *a], env={**ENTORNO, "LC_ALL": "C"}, capture_output=True, text=True)


def dentro(i, orden, s=60):
    """Lo que contesta el invitado. None si no contesta."""
    from vdi.motor import Motor
    try:
        r = Motor("vdi" + N).orden(uuid(i), "/bin/bash", ["-c", orden], s)
    except Exception:          # el agente aún no está
        return None
    return r[1].decode(errors="replace").strip() if r else None


def encender(*cuales):
    for i in cuales:
        if estado(i) != "listo":
            api(f"escritorios/{i}/encender", {}, hasta_dueno(i))
    for i in cuales:
        hasta(lambda: estado(i) == "listo", 500, f"{i} no se inicia")
        if not SIMULADO:
            hasta(lambda: dentro(i, "echo si") == "si", 300, f"{i} no contesta por dentro", 3)


def apagar(*cuales):
    for i in cuales:
        if estado(i) != "apagado":
            pide("POST", f"escritorios/{i}/forzar")
    for i in cuales:
        hasta(lambda: estado(i) == "apagado", 180, f"{i} no se para")


def hasta_dueno(i):
    d = filas("SELECT dueno FROM escritorios WHERE id=?", i)[0][0]
    return next((k for k, v in ID.items() if v == d), "admin")


# ----- por qué se paró -----

def motivo(i, como):
    return ((ficha(i, como) or {}).get("motivo_parada") or {}).get("texto")


def espera_motivo(i, como, texto, s, que):
    try:
        hasta(lambda: motivo(i, como) == texto, s, que, 2)
    except AssertionError:
        pass
    ok(que, motivo(i, como) == texto, motivo(i, como))
    h = api(f"escritorios/{i}/historia", como=como)
    primero = next((a for a in h["apuntes"] if a["tipo"] in ("parado", "parando", "apagado")), None)
    ok(f"{que}: la historia apunta la parada", primero is not None, [a["texto"] for a in h["apuntes"][:4]])
    print("     historia:", [(a["tipo"], a["texto"], a["quien"]) for a in h["apuntes"][:4]], flush=True)


def paradas():
    a, b, c = ESC[:3]
    encender(a, b, c)
    pide("POST", f"escritorios/{b}/forzar")
    espera_motivo(b, "admin", "Lo paraste tú.", 60, "forzado desde el portal, quien lo fuerza")
    ok("su dueña lee quién ha sido", motivo(b, "p1") == "Lo ha parado administración.", motivo(b, "p1"))
    if SIMULADO:
        salta("apagado desde dentro, matado por fuera y norma de apagado (necesitan la máquina)")
        return
    dentro(a, "systemctl poweroff", 5)
    espera_motivo(a, "p0", "Se apagó desde dentro del escritorio.", 180, "apagado desde dentro")
    virsh("destroy", uuid(c))
    espera_motivo(c, "p2", "Se cayó: se cerró de golpe por un fallo.", 180, "matado por fuera")
    encender(a)
    api("apagado/regla", {"categoria": "general", "ambito": "rol", "clave": "alumno", "tras": 10, "inactivo": None, "prorroga": 0, "veces": 0})
    filas("UPDATE escritorios SET encendido=?", time.time() - 3600)
    filas("UPDATE apagado_cambio SET cuando=0")
    espera_motivo(a, "p0", "Se ha parado solo: llevaba encendido el tiempo máximo.", 700, "parado por la norma de apagado")
    api("apagado/regla", {"categoria": "general", "ambito": "rol", "clave": "alumno", "tras": 0, "inactivo": None, "prorroga": 0, "veces": 0}, falla=False)


# ----- última copia buena -----

def copia():
    api("copias/ajustes", {"carpeta": str(COPIAS), "activa": False, "cada": "dia", "dia": 0, "hora": "03:00", "conservar": 7})
    api("copias", {})


def de_copias():
    return {x["id"]: (x["copia"], x["cuando"]) for x in api("copias/escritorios")["escritorios"]}


def fin_de_copia():
    hasta(lambda: not api("copias").get("trabajo"), 900, "la copia no termina", 3)


def ultima_copia():
    apagar(*ESC)
    COPIAS.mkdir(exist_ok=True)
    antes = de_copias()
    ok("sin copias, ninguno consta", all(antes[i] == (None, None) for i in ESC), antes)
    if SIMULADO:
        salta("la última copia buena y su conservación tras un fallo (sin discos reales)")
        return
    copia()
    fin_de_copia()
    buena = de_copias()
    ok("tras la copia buena constan los tres", all(buena[i][0] for i in ESC), buena)
    time.sleep(2)
    os.chmod(COPIAS, 0o500)
    try:
        c, r = pide("POST", "copias")
        if c < 300:
            fin_de_copia()
        x = api("copias")
        ok("la segunda falla y se dice", c >= 300 or (x.get("aviso") or (x.get("ultima") or {}).get("error")), (c, r if c >= 300 else (x.get("aviso"), x.get("ultima"))))
    finally:
        os.chmod(COPIAS, 0o700)
    ok("después de la fallida consta la buena de antes", all(buena[i][0] for i in ESC) and de_copias() == buena, (buena, de_copias()))


# ----- cuaderno -----

def cuaderno():
    a = ESC[0]
    encender(a)
    uno = api(f"cuaderno/{a}", {"nota": "recién encendido"}, "p0")["id"]
    if not SIMULADO:
        dentro(a, "export DISPLAY=:0; su alumno -c 'xfce4-terminal --maximize' >/dev/null 2>&1 &", 10)
        time.sleep(8)
    dos = api(f"cuaderno/{a}", {"nota": "con una ventana abierta"}, "p0")["id"]
    f1, f2 = (api(f"cuaderno/{a}/{x}/imagen", como="p0") for x in (uno, dos))
    ok("las dos capturas son imágenes", f1[:2] == b"\xff\xd8" == f2[:2], (len(f1), len(f2)))
    if SIMULADO:
        salta("que las capturas sean de la pantalla real (el simulado da una de muestra)")
    else:
        ok("son la pantalla de verdad y cambian con lo que se hace", len(f1) > 5000 and f1 != f2, (len(f1), len(f2)))
    m = api(f"cuaderno/{a}/memoria", como="p0")
    m = m if isinstance(m, bytes) else json.dumps(m).encode()
    ok("la memoria sale montada, con las dos imágenes y las notas", m.count(b"data:image/jpeg") == 2 and "con una ventana abierta".encode() in m, len(m))
    ajeno = api(f"cuaderno/{a}", como="p1")
    ok("otra alumna no ve el cuaderno", not ajeno["pruebas"] and ajeno["nombre"] is None and not ajeno["propio"] and pide("GET", f"cuaderno/{a}/{uno}/imagen", como="p1")[0] == 404 and pide("GET", f"cuaderno/{a}/memoria", como="p1")[0] == 404, ajeno)
    apagar(a)


# ----- nube de clase -----

def nube():
    apagar(*ESC)
    api("nube/permiso", {"grupo": CLASE, "plantillas": ["debian13xfce"]}, "profe")
    nombre = next(p["nombre"] for p in api("estado", como="p0")["plantillas"] if p["id"] == "debian13xfce")
    texto = f"maquina web\n  plantilla: {nombre}\n  memoria: 1 GB\n  procesadores: 1\n  red: aislada\n  cuántas: 2\n"
    antes = {x[0] for x in filas("SELECT id FROM escritorios")}
    plan = api("nube/plan", {"archivo": None, "texto": texto}, "p0")
    ok("el plan no crea nada", {x[0] for x in filas("SELECT id FROM escritorios")} == antes, plan.get("errores"))
    r = api("nube/aplicar", {"archivo": None, "nombre": "Mi nube", "texto": texto, "huella": plan["huella"], "confirmo": False}, "p0")
    nuevas = lambda: [x[0] for x in filas("SELECT id FROM escritorios") if x[0] not in antes]
    hasta(lambda: len(nuevas()) == 2 and all(estado(i) in ("apagado", "listo") for i in nuevas()), 400, "no se crean las dos")
    n = nuevas()
    encender(*n)
    ok("las dos máquinas pedidas existen y arrancan", all(estado(i) == "listo" for i in n), [estado(i) for i in n])
    discos = [filas("SELECT volumen FROM escritorios WHERE id=?", i)[0][0] for i in n]
    archivo = r.get("archivo") or api("nube", como="p0")["archivos"][0]["id"]
    apagar(*n)
    api(f"nube/{archivo}", como="p0", metodo="DELETE")
    ok("al quitar el archivo quedan las máquinas", all(estado(i) == "apagado" for i in n), [estado(i) for i in n])
    for i in n:
        api(f"escritorios/{i}", como="p0", metodo="DELETE")
    hasta(lambda: all(estado(i) in (None, "papelera") for i in n), 300, "no se borran")
    api("papelera/vaciar", {"ids": [x["id"] for x in api("papelera", como="p0")]}, "p0", falla=False)
    if SIMULADO:
        salta("que sus discos desaparezcan del almacén")
    else:
        time.sleep(20)
        quedan = [v for v in discos if v in virsh("vol-list", "vdi").stdout]
        ok("y sus discos, tras vaciar la papelera", not quedan, quedan)


# ----- editar varios marcados -----

def marcados():
    a, b, c = ESC[:3]
    apagar(a, b, c)
    r = api("grupo", {"accion": "marcados", "orden": "editar", "ids": [a, b], "ram": 1536, "red": "internet"})
    ok("cambia los dos marcados", r["hechos"] == 2 and not r["fallos"], r)
    encender(a, b, c)
    if SIMULADO:
        salta("que el invitado vea la memoria y la red nuevas")
    else:
        for i, mas in ((a, True), (b, True), (c, False)):
            kb = int(dentro(i, "awk '/MemTotal/{print $2}' /proc/meminfo") or 0)
            ruta = dentro(i, "ip -4 route show default") or ""
            ok(("marcado" if mas else "sin marcar") + ": memoria y red dentro", (kb > 1200000) == mas and bool(ruta) == mas, (kb, ruta))
    r = api("grupo", {"accion": "marcados", "orden": "editar", "ids": [a], "ram": 1024})
    ok("a uno en marcha no se le cambia el equipo y se dice", r["hechos"] == 0 and r["fallos"], r)
    apagar(a, b, c)
    api("grupo", {"accion": "marcados", "orden": "editar", "ids": [a, b], "ram": 1024, "red": "aislada"})


# ----- árbol de plantillas -----

def ocupan(volumenes):
    total = 0
    for v in volumenes:
        r = virsh("vol-info", "--bytes", "--pool", "vdi", v)
        total += next((int(l.split()[1]) for l in r.stdout.splitlines() if l.startswith("Allocation:")), 0)
    return total


def arbol():
    a = ESC[0]
    encender(a)
    if not SIMULADO:
        dentro(a, "head -c 300M /dev/urandom > /var/tmp/relleno; sync", 120)
    antes = {x[0] for x in filas("SELECT id FROM plantillas")}
    api("plantillas", {"nombre": "De la prueba", "detalle": "", "escritorio": a}, "admin")
    nueva = hasta(lambda: next((i for i, e in filas("SELECT id,estado FROM plantillas") if i not in antes and e == "lista"), None), 600, "la plantilla no queda lista", 3)
    x = api(f"plantillas/{nueva}/arbol")
    print("     árbol:", json.dumps(x, ensure_ascii=False)[:600], flush=True)
    dice = x["libera"]["bytes"]
    if SIMULADO:
        salta("lo que se libera de verdad en el disco")
        api(f"plantillas/{nueva}/borrar", {}, falla=False)
        return
    volumen = filas("SELECT volumen FROM plantillas WHERE id=?", nueva)[0][0]
    todos = lambda: set(l.split()[0] for l in virsh("vol-list", "vdi").stdout.splitlines()[2:] if l.startswith(" vdi" + N))
    habia = todos()
    peso = {v: ocupan([v]) for v in habia}
    api(f"plantillas/{nueva}/borrar", {})
    api("papelera/vaciar", {"ids": [e["id"] for e in api("papelera").get("elementos", [])]}, falla=False)
    try:
        hasta(lambda: volumen not in todos(), 180, "el disco sigue")
    except AssertionError:
        pass
    time.sleep(15)
    real = sum(peso[v] for v in habia - todos())
    ok("lo que dice que se libera es lo que se libera", abs(dice - real) <= max(real, dice) * 0.15 + 20 * 2**20, f"dice {dice >> 20} MB, liberado {real >> 20} MB")


# ----- permisos del alumnado -----

def permisos():
    a = ESC[0]
    d = filas("SELECT despliegue FROM escritorios WHERE id=?", a)[0][0]

    def poner(**x):
        api(f"despliegues/{d}/editar", {"nombre": "Redes", "detalle": "", "restaurable": True, **x}, "profe")

    def intenta(que, permitido, c, r):
        ok(("permitido: " if permitido else "negado: ") + que, (c < 300) == permitido and (permitido or c == 403), (c, r))

    apagar(a)
    poner(restaurable=False, puntos=False, enlaces=False)
    intenta("restaurar", False, *pide("POST", f"escritorios/{a}/restaurar", como="p0"))
    intenta("guardar un punto", False, *pide("POST", f"discos/{a}/puntos", {"nombre": "no"}, "p0"))
    intenta("crear un enlace", False, *pide("POST", f"visores/{a}/enlace", {"dias": 7}, "p0"))
    poner(restaurable=True, puntos=True, enlaces=True)
    intenta("guardar un punto", True, *pide("POST", f"discos/{a}/puntos", {"nombre": "si"}, "p0"))
    hasta(lambda: estado(a) == "apagado", 400, "el punto no termina", 3)
    intenta("crear un enlace", True, *pide("POST", f"visores/{a}/enlace", {"dias": 7}, "p0"))
    intenta("restaurar", True, *pide("POST", f"escritorios/{a}/restaurar", como="p0"))
    hasta(lambda: estado(a) == "apagado", 400, "la restauración no termina", 3)


# ----- «No abrir solo» y «¿Por qué no me va?» -----

def abrir():
    a = ESC[0]
    encender(a)
    r = api(f"escritorios/{a}/diagnostico", {}, "p0")
    print("     diagnóstico en marcha:", [(p.get("id"), p.get("como")) for p in r["pasos"]], flush=True)
    if SIMULADO:
        salta("diagnóstico de pantalla real en marcha")
    else:
        ok("en marcha no encuentra ningún fallo", not [p for p in r["pasos"] if p["como"] == "mal"], r["pasos"])
    if not SIMULADO:
        dentro(a, "ip link set $(ls /sys/class/net | grep -v lo | head -1) down; systemctl stop qemu-guest-agent &", 5)
        time.sleep(15)
        r = api(f"escritorios/{a}/diagnostico", {}, "p0")
        ok("con el agente parado lo nota", any(p["como"] in ("mal", "aviso") for p in r["pasos"]), r["pasos"])
    apagar(a)
    r = api(f"escritorios/{a}/diagnostico", {}, "p0")
    ok("parado, lo dice", any(p["como"] == "mal" for p in r["pasos"]), r["pasos"])
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        salta("«No abrir solo» (sin navegador de pruebas)")
        return
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("NAV"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        ctx = nav.new_context(locale="es-ES")
        ctx.add_cookies([{"name": "vdi_sesion", "value": S["p0"], "url": URL}])
        p = ctx.new_page()
        p.set_default_timeout(60000)
        if SIMULADO:
            def arrancando(ruta):
                respuesta = ruta.fetch()
                datos = respuesta.json()
                for e in datos.get("escritorios", []):
                    if e["id"] == a:
                        e["visores"] = ["programa"]
                        if e["estado"] == "listo":
                            e["estado"] = "arrancando"
                ruta.fulfill(response=respuesta, json=datos)
            p.route("**/api/estado*", arrancando)
        else:
            api("ajustes/visores", {"programa": True})
            api(f"visores/{a}", {"navegador": False, "programa": True, "rdp": False, "pantallas": 1})
        p.goto(URL)
        p.get_by_role("button", name="Iniciar y abrir").first.click()
        p.get_by_role("button", name="No abrir solo").click()
        if SIMULADO:
            p.unroute("**/api/estado*", arrancando)
        hasta(lambda: estado(a) == "listo", 500, "no se inicia")
        p.wait_for_timeout(8000)
        ok("con «No abrir solo» no se abre al arrancar", len(ctx.pages) == 1 and "consola" not in p.url, (len(ctx.pages), p.url))
        nav.close()
    apagar(a)


# ----- carrera y atascados -----

def practica():
    apagar(*ESC[:3])
    d = filas("SELECT despliegue FROM escritorios WHERE id=?", ESC[0])[0][0]
    crit = lambda que, ruta: {"texto": que, "puntos": 1, "comprobacion": {"tipo": "archivo", "ruta": ruta}}
    pid = api("practicas", {"titulo": "Dos pasos", "plantilla": "debian13xfce", "criterios": [crit("Paso uno", "/var/tmp/uno"), crit("Paso dos", "/var/tmp/dos")]}, "profe")["id"]
    r = api(f"practicas/{pid}/repartir", {"despliegue": d}, "profe")
    rid = r.get("id") or filas("SELECT id FROM practica_repartos")[0][0]
    encender(*ESC[:3])
    if not SIMULADO:
        dentro(ESC[0], "touch /var/tmp/uno /var/tmp/dos")
        dentro(ESC[1], "touch /var/tmp/uno")
    api(f"repartos/{rid}/corregir", {}, "profe")
    hasta(lambda: all(x["estado"] != "corrigiendo" for x in api(f"repartos/{rid}", como="profe")["personas"]), 300, "no corrige", 3)
    t = api(f"repartos/{rid}/atascados", como="profe")
    c = api(f"repartos/{rid}/carrera", como="profe")
    print("     atascados:", json.dumps(t, ensure_ascii=False)[:600], flush=True)
    print("     carrera:", json.dumps(c, ensure_ascii=False)[:600], flush=True)
    if SIMULADO:
        salta("que atascados señale a quien toca (el simulado no comprueba dentro)")
    else:
        # Lo que se espera exactamente de cada lista se mira a mano en lo impreso: con tres solo se ve que no se inventa nada.
        ok("atascados no señala a quien lo tiene todo", "Persona 0" not in json.dumps(t, ensure_ascii=False), t)
    ok("con tres personas la carrera no cuenta ni da nombres", "Persona" not in json.dumps(c, ensure_ascii=False), c)
    apagar(*ESC[:3])


SECCIONES = {"paradas": paradas, "copia": ultima_copia, "cuaderno": cuaderno, "nube": nube, "marcados": marcados,
             "permisos": permisos, "abrir": abrir, "practica": practica, "arbol": arbol}
ESC = []

quitar()
DATOS.parent.mkdir(parents=True, exist_ok=True)
try:
    DATOS.mkdir()
    arrancar()
    matar()
    a = Almacen(DATOS / "portal.db")
    for clave, nombre, rol, grupo in (("admin", "Jefa", "admin", ""), ("profe", "Profe", "docente", ""),
                                      ("p0", "Persona 0", "alumno", "A"), ("p1", "Persona 1", "alumno", "A"), ("p2", "Persona 2", "alumno", "A")):
        ID[clave] = a.crear_persona(clave, nombre, grupo, rol, cifrada="externa$$")[0]
        S[clave] = a.abrir_sesion(ID[clave])
    a.hacer("INSERT INTO docencia VALUES(?,?)", ID["profe"], "A")
    if SIMULADO:
        a.hacer("INSERT OR IGNORE INTO plantillas(id,nombre,volumen,estado,creado) VALUES('debian13xfce','Debian','base-debian13.qcow2','lista',0)")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    a.db.close()
    arrancar()
    api("despliegues", {"nombre": "Redes", "para": [{"con": "grupo", "valor": CLASE}],
                        "piezas": [{"plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}]}, "profe")
    ESC = [hasta(lambda: (f := filas("SELECT id FROM escritorios WHERE dueno=?", ID[p])) and f[0][0], 300, "no se crea") for p in ("p0", "p1", "p2")]
    hasta(lambda: all(estado(i) == "apagado" for i in ESC), 400, "no quedan listos")
    for nombre in sys.argv[1:] or SECCIONES:
        print(f"== {nombre}", flush=True)
        try:
            SECCIONES[nombre]()
        except Exception as e:
            ok(f"la sección «{nombre}» llega al final", False, repr(e))
            traceback.print_exc()
            try:
                apagar(*ESC)
            except Exception:
                pass
finally:
    if portal:
        matar()
    quitar()
print("Sin mirar:", len(saltados))
print("Ideas sueltas con", "el motor simulado:" if SIMULADO else "máquinas reales:", "bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
