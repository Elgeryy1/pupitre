"""Actualizar desde una versión anterior hecha de verdad, y volver. El programa de antes crea cuentas, plantilla, escritorios con
archivos, despliegue, práctica, tarea, entrega, reserva y copia; el de hoy se pone sobre los mismos datos y se comprueba que no falta
nada; se vuelve (con lo de ahora y con los datos de antes), se deshace y se restaura la copia antigua en limpio.
Solo en una máquina desechable: instancia «comun» propia.

    VDI_PRUEBA_PORTAL=…/pupitre-de-hoy VIEJO=…/pupitre-de-antes VIEJO_WEB=…/web-de-antes python pruebas/real_base_comun.py"""
import hashlib, http.cookiejar, json, os, pathlib, secrets, shutil, signal, sqlite3, subprocess, sys, time, urllib.parse, urllib.request
import real_almacenaje as real

ok, CASA, AQUI = real.ok, real.CASA, real.AQUI
NUEVO, VIEJO, VIEJO_WEB = os.environ["VDI_PRUEBA_PORTAL"], os.environ["VIEJO"], os.environ["VIEJO_WEB"]
PUERTO, CLAVE = int(os.environ.get("PUERTO", "8172")), secrets.token_hex(10)
MARCA = {k: f"marca-{k}-{secrets.token_hex(6)}" for k in ("ana", "luis", "tarea", "molde", "despues", "nuevo", "hijo")}


def paso(t): print(f"\n— {t}  [{time.strftime('%H:%M:%S')}]", flush=True)
def quitar(): subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), "quitar", "comun"], check=False)


class Persona:
    def __init__(self, P, usuario, clave): self.P, self.usuario, self.clave, self.abridor = P, usuario, clave, None
    def __call__(self, *a, **k):
        antes, self.P.abridor = self.P.abridor, self.abridor
        try: return self.P(*a, **k)
        finally: self.P.abridor = antes
    def entrar(self):
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        return self("POST", "entrar", dict(usuario=self.usuario, clave=self.clave))
    def bajar(self, ruta):
        with self.abridor.open(f"{self.P.url}/api/{ruta}", timeout=60) as x: return x.read()
    def subir(self, ruta, datos):
        r = urllib.request.Request(f"{self.P.url}/api/{ruta}", method="PUT", headers={"Origin": self.P.url, "Content-Type": "application/octet-stream"}, data=datos)
        with self.abridor.open(r, timeout=60) as x: return json.loads(x.read() or b"null")


P = real.Portal("comun", PUERTO)
GENTE = {}


def arrancar(programa):
    viejo = programa == VIEJO
    P.env["VDI_PRUEBA_PORTAL"] = programa
    if viejo: P.env["PUPITRE_WEB"] = VIEJO_WEB
    else: P.env.pop("PUPITRE_WEB", None)
    P.arrancar()
    for x in GENTE.values(): x.entrar()


def parar():
    P.matar(signal.SIGTERM)


def apagados():
    for e in P.filas("SELECT id FROM escritorios WHERE estado='listo'"): P("POST", f"escritorios/{e['id']}/apagar")
    for e in P.filas("SELECT id FROM escritorios WHERE estado IN('listo','apagando')"): P.hasta(e["id"], "apagado", "papelera", limite=240)


def quieto():
    """Nada a medias: ni escritorios preparándose ni trabajos de copia."""
    assert real.cuando(lambda: not P.filas("SELECT 1 FROM escritorios WHERE estado NOT IN('apagado','papelera','error')"), 300), P.filas("SELECT nombre,estado,aviso FROM escritorios")


def volver(*a):
    r = subprocess.run([NUEVO, "volver", *a], env={k: v for k, v in P.env.items() if k != "PUPITRE_WEB"}, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    print(f"     $ pupitre volver {' '.join(a)} → {r.returncode}: " + (r.stdout + r.stderr).strip().replace("\n", "\n       "), flush=True)
    return r.returncode


def rutas():
    r = subprocess.run(["virsh", "-c", "qemu:///system", "vol-list", "vdi"], capture_output=True, text=True, check=True).stdout
    return {x.split()[0] for x in r.splitlines()[2:] if x.strip()}


def huella(volumen):
    h = hashlib.sha256()
    p = subprocess.Popen(["virsh", "-c", "qemu:///system", "vol-download", "--pool", "vdi", volumen, "/dev/stdout"], stdout=subprocess.PIPE)
    while t := p.stdout.read(1 << 20): h.update(t)
    assert p.wait() == 0, volumen
    return h.hexdigest()


def discos():
    subprocess.run(["virsh", "-c", "qemu:///system", "pool-refresh", "vdi"], capture_output=True)
    return {v: huella(v) for v in sorted(rutas()) if v.startswith("vdicomun-") or v.startswith("base-")}


def archivos():
    fuera = ("portal.db", ".estado.json", "volver")
    return {str(p.relative_to(P.datos)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(P.datos.rglob("*"))
            if p.is_file() and not p.is_symlink() and not any(x.startswith(fuera) for x in p.relative_to(P.datos).parts)}


def tablas():
    db = sqlite3.connect(P.datos / "portal.db"); db.row_factory = sqlite3.Row
    try: return {t: [dict(f) for f in db.execute(f'SELECT * FROM "{t}"')] for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")}
    finally: db.close()


def faltan(antes, ahora):
    """Filas de «antes» que ya no están tal cual, mirando las columnas que tenían entonces."""
    res = {}
    for t, filas in antes.items():
        if not filas: continue
        if t not in ahora: res[t] = f"no está la tabla ({len(filas)} filas)"; continue
        cols = list(filas[0])
        hay = [tuple(repr(f.get(c)) for c in cols) for f in ahora[t]]
        for f in filas:
            x = tuple(repr(f[c]) for c in cols)
            if x in hay: hay.remove(x); continue
            res.setdefault(t, []).append({c: f[c] for c in cols})
    return res


def cuenta(que, antes, ahora, da_igual=()):
    d = faltan(antes, ahora)
    for t, x in d.items():
        print(f"       cambia en {t}: {str(x)[:600]}", flush=True)
    mal = [t for t in d if t not in da_igual]
    ok(f"{que}: no falta ni cambia ninguna fila" + (f" (fuera de {', '.join(da_igual)})" if da_igual else ""), not mal, f"{mal}")


def con_disco():
    """Los discos que hoy usa alguien según la base."""
    return {v for t, cols in (("escritorios", ("volumen", "disco2", "nvram")), ("plantillas", ("volumen",)), ("puntos", ("volumen",)), ("maquinas_entregadas", ("disco", "disco2", "nvram")))
            for f in P.filas(f"SELECT * FROM {t}") for c in cols if (v := f.get(c)) and v != "ninguno"}


def ide(nombre):
    return (P.filas("SELECT id FROM escritorios WHERE nombre=?", nombre) or [{"id": None}])[0]["id"]


def mira(nombre, orden, que, se_espera):
    i = ide(nombre)
    try:
        P.encender(i)
        sale = P.vm(i, orden)
        ok(f"{que}: «{nombre}» arranca con lo suyo dentro", sale == se_espera, f"{sale!r}")
        P.apagar(i)
    except AssertionError as err:
        ok(f"{que}: «{nombre}» arranca con lo suyo dentro", False, str(err))


def los_de_antes(que, ana=None):
    for n, f, m in (("Ana PC", "nota", ana or MARCA["ana"]), ("Luis PC", "nota", MARCA["luis"]), ("Del molde", "molde", MARCA["molde"])):
        mira(n, f"cat /home/alumno/{f}", que, m)


def main():
    CASA.mkdir(parents=True, exist_ok=True); quitar(); shutil.rmtree(CASA / "comun-copias", ignore_errors=True)

    paso("La versión de antes crea los datos")
    arrancar(VIEJO)
    jefa = GENTE["jefa"] = Persona(P, "jefa", CLAVE)
    jefa.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    jefa("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE)); jefa.entrar()
    P.abridor = jefa.abridor
    ids = {}
    for u, rol, g in (("gestora", "gestor", ""), ("doc", "docente", ""), ("ana", "alumno", "G"), ("luis", "alumno", "G")):
        x = P("POST", "personas", dict(usuario=u, nombre=u.title(), grupo=g, rol=rol))
        s = GENTE[u] = Persona(P, u, x["clave"]); s.entrar(); s("POST", "clave", dict(actual=x["clave"], nueva=CLAVE)); s.clave = CLAVE; ids[u] = x["id"]
    db = sqlite3.connect(P.datos / "portal.db", timeout=20)
    with db: db.execute("INSERT INTO docencia VALUES(?,?)", (ids["doc"], "G"))
    db.close()
    doc, ana = GENTE["doc"], GENTE["ana"]
    a = P.crear(dueno=ids["ana"], nombre="Ana PC"); P.vm(a, f"echo {MARCA['ana']} > /home/alumno/nota; sync")
    l = P.crear(dueno=ids["luis"], nombre="Luis PC"); P.vm(l, f"echo {MARCA['luis']} > /home/alumno/nota; sync"); P.apagar(l)
    p = P.crear(dueno=ids["doc"], nombre="Preparar molde"); P.vm(p, f"echo {MARCA['molde']} > /home/alumno/molde; sync")
    doc("POST", "plantillas", dict(escritorio=p, nombre="Molde", detalle="Con un archivo"))
    ok("plantilla lista", real.cuando(lambda: P.filas("SELECT 1 FROM plantillas WHERE nombre='Molde' AND estado='lista'"), 300), f"{P.filas('SELECT nombre,estado FROM plantillas')}")
    molde = P.filas("SELECT id FROM plantillas WHERE nombre='Molde'")[0]["id"]
    real.cuando(lambda: not P.e(p) or P.e(p)["estado"] == "apagado", 120)
    P.apagar(a)
    m = P.crear(molde, dueno=ids["ana"], nombre="Del molde", encender=False)
    print("     despliegue", flush=True)
    r = doc("POST", "despliegues", dict(nombre="Prácticas de G", detalle="", para=[dict(con="grupo", valor="general/G")], piezas=[dict(nombre="Equipo", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")]))
    despliegue = r["id"]; ok("despliegue hecho", r["hechos"] == 2 and not r["fallos"], f"{r}")
    quieto()
    print("     práctica, tarea, entrega, reserva, horario, red y punto", flush=True)
    criterio = dict(texto="Existe el archivo", puntos=10, comprobacion=dict(tipo="archivo", ruta="/etc/hostname"))
    practica = doc("POST", "practicas", dict(titulo="Práctica uno", enunciado="Haz algo", plantilla="debian13xfce", criterios=[criterio]))["id"]
    doc("POST", f"practicas/{practica}/repartir", dict(despliegue=despliegue, ver_criterios=True, comprobar=True, por_minuto=3))
    suyo = P.filas("SELECT id FROM escritorios WHERE dueno=? AND despliegue=?", ids["ana"], despliegue)[0]["id"]
    tarea = doc("POST", "tareas", dict(titulo="Tarea uno", recoge=True, escritorios=[a]))["id"]
    doc.subir(f"tareas/{tarea}/archivos?nombre=enunciado.txt", MARCA["tarea"].encode())
    P.encender(a); doc("POST", f"tareas/{tarea}/repartir")
    reparto = lambda: P.filas("SELECT reparto,entrega,reparto_aviso,entrega_aviso FROM tarea_para WHERE tarea=?", tarea)[0]
    ok("la tarea llega", real.cuando(lambda: reparto()["reparto"] == "hecho", 180), f"{reparto()}")
    carpeta = P.filas("SELECT carpeta FROM tareas WHERE id=?", tarea)[0]["carpeta"]
    hay = P.vm(a, f"f=$(find /home/alumno -name enunciado.txt | head -1); cat \"$f\"; echo; d=\"$(dirname \"$f\")/Entregar\"; mkdir -p \"$d\"; echo {MARCA['tarea']}-resuelta > \"$d/respuesta.txt\"; chown -R alumno: \"$d\"; echo \"$f\"; sync")
    ok("con su archivo dentro", hay and MARCA["tarea"] in hay, f"{hay!r} {carpeta}")
    ana("POST", f"tareas/{tarea}/entregar", dict(escritorio=a))
    ok("la tarea se entrega", real.cuando(lambda: reparto()["entrega"] == "hecho", 180), f"{reparto()}")
    pedida = doc("POST", "entregas", dict(titulo="La máquina", ambito=dict(tipo="grupo", valor="general/G"), limite=time.time() + 30 * 86400))["id"]
    ana("POST", f"entregas/{pedida}/entregar", dict(escritorio=a))
    ok("la máquina queda entregada", real.cuando(lambda: P.filas("SELECT 1 FROM maquinas_entregadas WHERE pedida=?", pedida), 300))
    P.hasta(a, "listo")
    lunes = time.strftime("%Y-%m-%d", time.localtime(time.time() + 7 * 86400))
    jefa("POST", "reservas", dict(recurso="memoria", ambito="escritorio", objeto=a, titulo="Examen", fecha=lunes, desde="10:00", hasta="11:00"))
    doc("POST", "horarios", dict(nombre="Mañanas", ambito="despliegue", objeto=despliegue, dias=[0, 1], encender="03:00", apagar="03:30", activo=True))
    doc("POST", "redes", dict(nombre="Aula", grupo="G"))
    P.apagar(a)
    ana("POST", f"discos/{a}/puntos", dict(nombre="antes de actualizar"))
    ok("punto de recuperación", real.cuando(lambda: P.filas("SELECT 1 FROM puntos WHERE escritorio=?", a), 120))
    quieto()
    jefa("POST", "copias", espera=202)
    ok("copia de seguridad hecha con la versión de antes", real.cuando(lambda: not jefa("GET", "copias")["trabajo"], 900), f"{jefa('GET', 'copias')['aviso']}")
    copia = sorted((CASA / "comun-copias").glob("copia-*"))[-1]
    quieto(); time.sleep(3)
    parar()
    antes, d_antes, a_antes = tablas(), discos(), archivos()
    print(f"     {len(antes)} tablas, {sum(map(len, antes.values()))} filas, {len(d_antes)} discos, {len(a_antes)} archivos", flush=True)

    paso("Se guarda la base y se pone el programa de hoy sobre los mismos datos")
    ok("volver guardar", volver("guardar") == 0)
    t = time.time(); arrancar(NUEVO); P.abridor = jefa.abridor
    ok("arranca y entran las cinco cuentas", True, f"{time.time() - t:.1f} s")
    time.sleep(45)   # deja pasar las limpiezas del arranque
    cuenta("actualizado", antes, tablas(), da_igual=("sesiones", "problemas"))
    d, f = discos(), archivos()
    ok("actualizado: los mismos discos, byte a byte", d == d_antes, f"{ {k for k in d_antes | d if d_antes.get(k) != d.get(k)} }")
    ok("actualizado: los mismos archivos", all(f.get(k) == v for k, v in a_antes.items()), f"{[k for k, v in a_antes.items() if f.get(k) != v]}")
    ok("no ofrece borrar ningún disco como suelto", jefa("GET", "almacenaje/huerfanos") == [], f"{jefa('GET', 'almacenaje/huerfanos')}")
    z = doc.bajar(f"tareas/{tarea}/entregas.zip")
    import io, zipfile
    with zipfile.ZipFile(io.BytesIO(z)) as x: dentro = {n: x.read(n) for n in x.namelist()}
    ok("la entrega de la tarea se descarga con su contenido", any(f"{MARCA['tarea']}-resuelta".encode() in v for v in dentro.values()), f"{list(dentro)}")
    ok("práctica y reparto siguen", [x["id"] for x in doc("GET", "practicas")["practicas"]] == [practica])
    entrega = P.filas("SELECT id FROM maquinas_entregadas WHERE pedida=?", pedida)[0]["id"]
    ok("la máquina entregada coincide con su recibo", doc("POST", f"entregas/maquinas/{entrega}/comprobar")["igual"])
    c = doc("POST", f"entregas/maquinas/{entrega}/abrir")["id"]; P.hasta(c, "listo", limite=240)
    ok("y la copia se abre con lo entregado", P.vm(c, "cat /home/alumno/nota") == MARCA["ana"])
    doc("DELETE", f"escritorios/{c}"); real.cuando(lambda: not P.e(c), 90)
    los_de_antes("actualizado")
    mira("Ana PC", "find /home/alumno -name respuesta.txt -exec cat {} +", "actualizado", f"{MARCA['tarea']}-resuelta")

    paso("Se trabaja con la versión de hoy: escritorios, plantilla y puntos nuevos; uno de antes se elimina")
    P.encender(a); P.vm(a, f"echo {MARCA['despues']} > /home/alumno/nota; sync"); P.apagar(a)
    n = P.crear(dueno=ids["ana"], nombre="Nuevo"); P.vm(n, f"echo {MARCA['nuevo']} > /home/alumno/nota; sync"); P.apagar(n)
    q = P.crear(dueno=ids["doc"], nombre="Preparar otro"); P.vm(q, f"echo {MARCA['hijo']} > /home/alumno/hijo; sync")
    doc("POST", "plantillas", dict(escritorio=q, nombre="Molde nuevo", detalle=""))
    ok("plantilla nueva lista", real.cuando(lambda: P.filas("SELECT 1 FROM plantillas WHERE nombre='Molde nuevo' AND estado='lista'"), 300))
    nuevo_molde = P.filas("SELECT id FROM plantillas WHERE nombre='Molde nuevo'")[0]["id"]
    quieto()
    h = P.crear(nuevo_molde, dueno=ids["luis"], nombre="Hijo nuevo", encender=False)
    ana("POST", f"discos/{a}/puntos", dict(nombre="después de actualizar"))
    real.cuando(lambda: len(P.filas("SELECT 1 FROM puntos WHERE escritorio=?", a)) == 2, 120)
    P("DELETE", f"escritorios/{l}"); real.cuando(lambda: P.e(l)["estado"] == "papelera", 90)
    quieto(); time.sleep(3); parar()
    hoy, d_hoy, en_uso = tablas(), discos(), con_disco()
    posteriores = {v for v in d_hoy if v not in d_antes}
    print(f"     discos nuevos desde que se actualizó: {sorted(posteriores)}", flush=True)

    def con_la_de_antes(que):
        arrancar(VIEJO); P.abridor = jefa.abridor
        ok(f"{que}: la versión de antes arranca y deja entrar", True)
        time.sleep(100)
        parar(); arrancar(VIEJO); P.abridor = jefa.abridor   # otra pasada de las limpiezas del arranque
        time.sleep(80)
        sueltos = [x["volumen"] for x in jefa("GET", "almacenaje/huerfanos")]
        ok(f"{que}: no ofrece como sueltos discos en uso hoy", not set(sueltos) & en_uso, f"{sorted(set(sueltos) & en_uso)}")
        ok(f"{que}: ni ninguno posterior a la actualización", not set(sueltos) & posteriores, f"{sorted(set(sueltos) & posteriores)}")
        if posteriores:
            r = jefa("POST", "almacenaje/huerfanos", dict(volumenes=sorted(en_uso | posteriores)))
            ok(f"{que}: y aunque se pidan, no borra ninguno", r["hechos"] == 0, f"{r}")
        subprocess.run(["virsh", "-c", "qemu:///system", "pool-refresh", "vdi"], capture_output=True)
        ok(f"{que}: tras sus limpiezas están todos los discos en uso", (en_uso | posteriores) <= rutas(), f"faltan {sorted((en_uso | posteriores) - rutas())}")

    paso("Volver conservando lo de ahora")
    ok("volver mirar", volver("mirar") == 0)
    ok("volver", volver("volver", "--si") == 0)
    con_la_de_antes("vuelta")
    los_de_antes_menos = (("Ana PC", MARCA["despues"]), ("Nuevo", MARCA["nuevo"]))
    for nombre, marca in los_de_antes_menos: mira(nombre, "cat /home/alumno/nota", "vuelta", marca)
    mira("Del molde", "cat /home/alumno/molde", "vuelta", MARCA["molde"])
    mira("Hijo nuevo", "cat /home/alumno/hijo", "vuelta", MARCA["hijo"])
    ok("vuelta: el eliminado sigue en la papelera", P.e(l)["estado"] == "papelera", P.e(l)["estado"])
    quieto(); parar()

    paso("Deshacer la vuelta")
    ok("deshacer", volver("deshacer", "--si") == 0)
    arrancar(NUEVO); P.abridor = jefa.abridor; time.sleep(30)
    subprocess.run(["virsh", "-c", "qemu:///system", "pool-refresh", "vdi"], capture_output=True)
    ok("deshecho: están todos los discos", (en_uso | posteriores) <= rutas(), f"faltan {sorted((en_uso | posteriores) - rutas())}")
    cuenta("deshecho (frente a antes de volver)", {t: x for t, x in hoy.items()}, tablas(), da_igual=("sesiones", "registro", "ajustes", "escritorios", "comprobacion"))
    ok("deshecho: los mismos escritorios", {e["id"] for e in hoy["escritorios"]} == {e["id"] for e in P.filas("SELECT id FROM escritorios")})
    for nombre, marca in los_de_antes_menos: mira(nombre, "cat /home/alumno/nota", "deshecho", marca)
    mira("Hijo nuevo", "cat /home/alumno/hijo", "deshecho", MARCA["hijo"])
    quieto(); parar()
    d_hoy, en_uso = discos(), con_disco()

    paso("Volver con los datos de antes")
    ok("volver mirar", volver("mirar", "--datos-de-antes") == 0)
    ok("volver", volver("volver", "--si", "--datos-de-antes") == 0)
    con_la_de_antes("con los datos de antes")
    ok("con los datos de antes: no conoce los escritorios nuevos", not ide("Nuevo") and not ide("Hijo nuevo"))
    mira("Ana PC", "cat /home/alumno/nota", "con los datos de antes", MARCA["despues"])
    mira("Del molde", "cat /home/alumno/molde", "con los datos de antes", MARCA["molde"])
    print("     «Luis PC», eliminado después:", P.e(l) and (P.e(l)["estado"], P.e(l)["aviso"]), flush=True)
    quieto(); parar()
    d = discos()
    ok("con los datos de antes: los discos posteriores siguen intactos", all(d.get(v) == d_hoy[v] for v in posteriores if v in d_hoy), f"{[v for v in posteriores if d.get(v) != d_hoy.get(v)]}")

    paso("Deshacer y comprobar lo nuevo")
    ok("deshacer", volver("deshacer", "--si") == 0)
    arrancar(NUEVO); P.abridor = jefa.abridor; time.sleep(30)
    ok("vuelven los escritorios nuevos", ide("Nuevo") and ide("Hijo nuevo"))
    mira("Nuevo", "cat /home/alumno/nota", "deshecho otra vez", MARCA["nuevo"])
    mira("Hijo nuevo", "cat /home/alumno/hijo", "deshecho otra vez", MARCA["hijo"])
    quieto(); parar()

    paso("Restaurar en limpio, con el programa de hoy, la copia hecha con la versión de antes")
    aparte = CASA / "comun-aparte"; shutil.rmtree(aparte, ignore_errors=True)
    (CASA / "comun-copias").rename(aparte); quitar()
    ok("no queda nada", not P.datos.exists() and not [v for v in discos() if v.startswith("vdicomun-")])
    env = {k: v for k, v in P.env.items() if k != "PUPITRE_WEB"}
    t = time.time()
    r = subprocess.run([NUEVO, "copias", "restaurar", str(aparte / copia.name)], env=env, capture_output=True, text=True, timeout=1500, stdin=subprocess.DEVNULL)
    print("     " + (r.stdout + r.stderr).strip().replace("\n", "\n     "), flush=True)
    ok("restaura la copia antigua", r.returncode == 0, f"{time.time() - t:.1f} s")
    arrancar(NUEVO); P.abridor = jefa.abridor; time.sleep(20)
    quieto()
    cuenta("restaurado", antes, tablas(), da_igual=("sesiones", "accesos", "plazos", "muestras", "problemas", "registro", "ajustes", "escritorios", "plantillas", "comprobacion"))   # la copia no lleva las sesiones y, al faltar, se cierran sus accesos
    ok("restaurado: los mismos escritorios", {e["id"] for e in antes["escritorios"]} == {e["id"] for e in P.filas("SELECT id FROM escritorios")})
    los_de_antes("restaurado")
    mira("Ana PC", "find /home/alumno -name respuesta.txt -exec cat {} +", "restaurado", f"{MARCA['tarea']}-resuelta")
    parar()


if __name__ == "__main__":
    try:
        main()
    except BaseException as err:
        real.malos += 1
        import traceback; traceback.print_exc()
        print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for x in real.Portal.todos:
            if x.p and x.p.poll() is None: x.p.kill(); x.p.wait()
        if not os.environ.get("DEJAR"):
            quitar(); shutil.rmtree(CASA / "comun-aparte", ignore_errors=True); shutil.rmtree(CASA / "comun-copias", ignore_errors=True)
        print("TODO BIEN" if not real.malos else f"{real.malos} FALLOS")
        sys.exit(bool(real.malos))
