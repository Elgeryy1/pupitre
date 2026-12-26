"""Papelera, puntos, tamaño, versiones y copias con máquinas y discos reales, matando el portal a mitad de cada operación.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdialmacenaje y lo borra todo al acabar. Uso: python pruebas/real_almacenaje.py"""
import http.cookiejar, json, os, pathlib, secrets, shutil, signal, sqlite3, subprocess, sys, tempfile, time, urllib.error, urllib.request
AQUI = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from vdi import copias
from vdi.motor import Motor
PUERTO, CASA = int(os.environ.get("PUERTO", "8094")), pathlib.Path.home() / "vdi/instancias"
CLAVE, malos = secrets.token_urlsafe(14), 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


class Portal:
    todos = []

    def __init__(self, nombre, puerto):
        self.todos.append(self)
        self.nombre, self.puerto, self.url = nombre, puerto, f"http://127.0.0.1:{puerto}"
        self.datos, self.m, self.p = CASA / nombre, Motor("vdi" + nombre), None
        self.env = {**os.environ, "VDI_DATOS": str(self.datos), "VDI_PREFIJO": "vdi" + nombre, "VDI_FILTRO": f"vdi{nombre}-alumno", "VDI_PUERTO": str(puerto), "VDI_RAM_MAX": "3072",
                    "PYTHONDONTWRITEBYTECODE": "1"}
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def arrancar(self):
        self.registro = open(CASA / f"{self.nombre}.log", "a")
        self.p = subprocess.Popen(["bash", str(AQUI / "pruebas/portal.sh"), sys.executable], cwd=AQUI, env=self.env, stdout=self.registro, stderr=self.registro)
        for _ in range(100):
            try: return self("GET", "yo")
            except OSError: time.sleep(0.2)
        raise SystemExit("el portal no arranca")

    def matar(self, señal=signal.SIGKILL):
        self.p.send_signal(señal); self.p.wait(60)

    def caer(self):
        self.matar(); self.arrancar()

    def __call__(self, metodo, ruta, cuerpo=None, espera=None):
        r = urllib.request.Request(f"{self.url}/api/{ruta}", method=metodo, headers={"Origin": self.url, "Content-Type": "application/json"},
                                   data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with self.abridor.open(r, timeout=60) as x: s, d = x.status, json.loads(x.read() or b"null")
        except urllib.error.HTTPError as err: s, d = err.code, json.loads(err.read() or b"null")
        if espera is None and s >= 400 or espera and s != espera: raise AssertionError(f"{metodo} {ruta}: {s} {d}")
        return d

    def filas(self, sql, *args):
        db = sqlite3.connect(self.datos / "portal.db"); db.row_factory = sqlite3.Row
        try: return [dict(f) for f in db.execute(sql, args)]
        finally: db.close()

    def e(self, i): return (self.filas("SELECT * FROM escritorios WHERE id=?", i) or [None])[0]

    def hasta(self, i, *estados, limite=120):
        fin = time.time() + limite
        while time.time() < fin:
            e = self.e(i)
            if (e and e["estado"]) in estados: return e
            time.sleep(0.2)
        raise AssertionError(f"{i} sigue {e and (e['estado'], e['aviso'])}, se esperaba {estados}")

    def vm(self, i, orden, espera=60):
        r = self.m.orden(self.e(i)["uuid"], "/bin/bash", ["-c", orden], espera)
        return r[1].decode(errors="replace").strip() if r else None

    def crear(self, plantilla="debian13xfce", dueno=1, encender=True, nombre="E"):
        i = self("POST", "escritorios", dict(nombre=nombre, dueno=dueno, plantilla=plantilla, ram=1024, cpu=2, red="internet", encender=encender))["id"]
        self.hasta(i, "listo" if encender else "apagado"); return i

    def encender(self, i): self("POST", f"escritorios/{i}/encender"); return self.hasta(i, "listo")
    def apagar(self, i): self("POST", f"escritorios/{i}/apagar"); return self.hasta(i, "apagado")

    def mios(self): return {n: v for n, v in self.m.volumenes().items() if n.startswith(self.m.prefijo + "-")}

    def coherente(self, que):
        """Todo disco apuntado está, todo disco que está tiene dueño, y ninguno se ha quedado sin su base."""
        for _ in range(100):
            hay, de = self.mios(), {x["volumen"] for t in ("escritorios", "plantillas", "puntos") for x in self.filas(f"SELECT volumen FROM {t}")}
            de |= {v for x in self.filas("SELECT disco, disco2, nvram FROM maquinas_entregadas") for v in x.values() if v}
            sobra = {x["volumen"] for x in self.filas("SELECT volumen FROM sobrantes")}
            faltan, huerfanos = {d for d in de if not d.startswith("base-") and d != "ninguno"} - set(hay), set(hay) - de - sobra
            if not faltan and not huerfanos: break
            time.sleep(0.3)
        todos = set(self.m.volumenes())
        cojos = [n for n, v in hay.items() if v["base"] and os.path.basename(v["base"]) not in todos]
        ok(f"discos y base de datos coherentes {que}", not faltan and not huerfanos and not cojos, f"{faltan or ''} {huerfanos or ''} {cojos or ''}".strip())

    def copia(self, espera=True):
        self("POST", "copias", espera=202)
        while espera and self("GET", "copias")["trabajo"]: time.sleep(0.3)
        return copias.todas(CASA / f"{self.nombre}-copias")


def limpiar():
    for n in ("almacenaje", "almacenajeb"):
        subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), "quitar", n], check=False)
        shutil.rmtree(CASA / f"{n}-copias", ignore_errors=True)


def cuando(f, limite=60):
    fin = time.time() + limite
    while time.time() < fin:
        if f(): return True
        time.sleep(0.02)
    return False


def main():
    CASA.mkdir(exist_ok=True); limpiar()
    P = Portal("almacenaje", PUERTO); P.arrancar(); G = 2**30
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
    ana = P("POST", "personas", dict(usuario="ana", nombre="Ana", grupo="G", rol="alumno"))["id"]

    print("— Puntos de recuperación")
    a = P.crear(dueno=ana, nombre="Mates"); P.vm(a, "echo uno > /home/alumno/nota; sync")
    t = time.time(); P("POST", f"discos/{a}/puntos", dict(nombre="Práctica 1", parar=True), espera=202); time.sleep(0.5); P.hasta(a, "listo")
    ok("guardar un punto con la máquina en marcha la para, copia y la vuelve a encender", P.vm(a, "cat /home/alumno/nota") == "uno", f"{time.time()-t:.1f} s")
    p, = P("GET", f"discos/{a}")["puntos"]; ok("el punto ocupa lo que la capa, no la plantilla entera", p["ocupado"] < G, f"{p['ocupado']/2**20:.0f} MB")
    P.vm(a, "echo dos > /home/alumno/nota; rm -rf /usr/bin/python3; sync"); t = time.time()
    P("POST", f"discos/{a}/puntos/{p['id']}/volver", espera=202); time.sleep(0.5); P.hasta(a, "listo")
    ok("volver al punto deja el disco como estaba", P.vm(a, "cat /home/alumno/nota; ls /usr/bin/python3") == "uno\n/usr/bin/python3", f"{time.time()-t:.1f} s")
    red = next(x for x in P("GET", f"discos/{a}")["puntos"] if x["tipo"] == "red")
    P("POST", f"discos/{a}/puntos/{red['id']}/volver", espera=202); time.sleep(0.5); P.hasta(a, "listo"); ok("y se puede deshacer", P.vm(a, "cat /home/alumno/nota") == "dos")
    P("POST", f"escritorios/{a}/restaurar"); time.sleep(0.5); P.hasta(a, "listo"); ok("restaurar vacía el escritorio", P.vm(a, "ls /home/alumno/nota 2>/dev/null") == "")
    red = P("GET", f"discos/{a}")["puntos"][0]; P("POST", f"discos/{a}/puntos/{red['id']}/volver", espera=202); time.sleep(0.5); P.hasta(a, "listo")
    ok("restaurar se puede deshacer", red["nombre"] == "Antes de restaurar" and P.vm(a, "cat /home/alumno/nota") == "dos"); P.coherente("tras los puntos")

    print("— Tamaño")
    ocupa = lambda: P.m.volumen(P.e(a)["volumen"])["ocupado"] / 2**20
    escribe = lambda: P.vm(a, "dd if=/dev/urandom of=/home/alumno/azar bs=1M count=400 status=none; sync", 60)
    escribe(); lleno = ocupa(); P.vm(a, "rm /home/alumno/azar; sync"); time.sleep(2); ok("Debian devuelve solo el espacio de lo que se borra", lleno - ocupa() > 350, f"de {lleno:.0f} a {ocupa():.0f} MB")
    P.vm(a, "mount -o remount,nodiscard /"); escribe(); P.vm(a, "rm /home/alumno/azar; sync"); time.sleep(2); sucio = ocupa()       # un sistema que no lo hace
    lib = P("POST", f"discos/{a}/liberar")["liberado"] / 2**20; ok("en un sistema que no lo devuelve, «liberar» sí", sucio > 400 and lib > 350, f"{sucio:.0f} MB, recupera {lib:.0f}")
    P("POST", f"discos/{a}/ampliar", dict(gib=30), espera=409); P.apagar(a); P("POST", f"discos/{a}/ampliar", dict(gib=30)); P.encender(a)
    ok("Debian usa el disco ampliado al arrancar", 28 <= int(P.vm(a, "df -BG --output=size / | tail -1").strip(" G")) <= 30, P.vm(a, "df -h / | tail -1"))
    ok("y sigue teniendo lo suyo", P.vm(a, "cat /home/alumno/nota") == "dos")

    print("— Papelera")
    v = P.e(a)["volumen"]; u = P.e(a)["uuid"]; P("DELETE", f"escritorios/{a}"); P.hasta(a, "papelera")
    fin = time.time() + 30      # sale de la lista al momento; la máquina se para por detrás
    while P.m.dominio(u) is not None and time.time() < fin: time.sleep(0.3)
    ok("eliminar uno en marcha lo para y conserva su disco", P.m.dominio(u) is None and P.m.existe_disco(v))
    ok("no aparece ni se puede encender", not P("GET", "estado")["escritorios"] and "no existe" in P("POST", f"escritorios/{a}/encender", espera=404)["error"])
    x, = P("GET", "papelera"); P("POST", f"papelera/{x['id']}/restaurar"); P.encender(a); ok("recuperado, con sus archivos", P.vm(a, "cat /home/alumno/nota") == "dos")
    b = P.crear(nombre="Fuera"); v = P.e(b)["volumen"]; P("DELETE", f"escritorios/{b}"); P.caer(); P.hasta(b, "papelera"); ok("caída mientras se tiraba: acaba en la papelera", P.m.existe_disco(v))
    x, = P("GET", "papelera"); P("DELETE", f"papelera/{x['id']}"); P.caer(); ok("caída mientras se borraba del todo: se termina", cuando(lambda: not P.e(b) and not P.m.existe_disco(v), 60)); P.coherente("tras la papelera")

    print("— Caídas copiando discos")
    P.vm(a, "dd if=/dev/urandom of=/home/alumno/gordo bs=1M count=1500 status=none; sync", 120); P.apagar(a); antes = P.e(a)["volumen"]
    P("POST", f"discos/{a}/puntos", dict(nombre="A medias"), espera=202)
    visto = cuando(lambda: any("-p" in n and v["largo"] > 50 * 2**20 for n, v in P.mios().items() if n not in {q["volumen"] for q in P.filas("SELECT volumen FROM puntos")}))
    P.caer(); e = P.hasta(a, "apagado"); ok("caída copiando un punto", visto and "interrumpió" in e["aviso"] and e["volumen"] == antes, e["aviso"]); P.coherente("tras caer copiando un punto")
    p = next(q for q in P("GET", f"discos/{a}")["puntos"] if q["nombre"] == "Práctica 1"); g2 = P.m.prefijo + f"-{a}-g{P.e(a)['generacion'] + 1}.qcow2"
    P("POST", f"discos/{a}/puntos/{p['id']}/volver", espera=202); cuando(lambda: P.m.existe_disco(g2), 10); P.caer(); P.hasta(a, "apagado"); P.coherente("tras caer volviendo a un punto")
    P.encender(a); ok("el escritorio arranca después de las dos caídas", P.vm(a, "cat /home/alumno/nota") in ("dos", "uno"), "nota: " + P.vm(a, "cat /home/alumno/nota"))
    P.vm(a, "rm -f /home/alumno/gordo; echo dos > /home/alumno/nota; sync"); P("POST", f"discos/{a}/liberar"); P.apagar(a)

    print("— Plantillas con versiones")
    k = P.crear(nombre="Modelo"); P.vm(k, "echo v1 > /opt/version; sync"); P("POST", "plantillas", dict(escritorio=k, nombre="Taller", detalle="")); P.hasta(k, "apagado", limite=240)
    T = next(t for t in P("GET", "estado")["plantillas"] if t["nombre"] == "Taller")["id"]; v1 = P.filas("SELECT volumen FROM plantillas WHERE id=?", T)[0]["volumen"]
    c = P.crear(T, ana, nombre="Alumna"); ok("escritorio desde la versión 1", P.vm(c, "cat /opt/version") == "v1"); P.vm(c, "echo mio > /home/alumno/nota; sync"); P.apagar(c)
    P("DELETE", f"plantillas/{T}", espera=409); w = P("POST", f"plantillas/{T}/abrir", dict(ram=1024, cpu=2))["id"]; P.hasta(w, "listo"); P.vm(w, "echo v2 > /opt/version; sync")
    P("POST", f"discos/{w}/publicar", espera=202); nueva = lambda: [n for n in P.mios() if n.startswith(f"{P.m.prefijo}-plantilla-{T}-")]
    visto = cuando(nueva, 60); P.caer(); P.hasta(w, "apagado", "listo"); ok("caída publicando: la plantilla sigue en la versión 1", visto and P.filas("SELECT volumen, version FROM plantillas WHERE id=?", T) == [dict(volumen=v1, version=1)])
    ok("y la copia a medias desaparece", cuando(lambda: not nueva(), 90)); P.coherente("tras caer publicando")
    if P.e(w)["estado"] != "listo": P.encender(w)
    t = time.time(); P("POST", f"discos/{w}/publicar", espera=202); P.hasta(w, "apagado", limite=240); ok("versión 2 publicada", P.filas("SELECT version FROM plantillas WHERE id=?", T)[0]["version"] == 2, f"{time.time()-t:.1f} s")
    n = P.crear(T, nombre="Nuevo"); ok("los escritorios nuevos usan la 2", P.vm(n, "cat /opt/version") == "v2"); P.apagar(n)
    P.encender(c); ok("los que había siguen con la 1 y con lo suyo", P.vm(c, "cat /opt/version /home/alumno/nota") == "v1\nmio")
    P("POST", f"escritorios/{c}/restaurar"); time.sleep(0.5); P.hasta(c, "listo"); ok("al restaurar pasan a la 2", P.vm(c, "cat /opt/version") == "v2")
    ok("la versión 1 se conserva mientras algo dependa de ella", P.m.existe_disco(v1))
    try: P.m.borrar_disco(v1); ok("el motor se niega a borrar una base en uso", False)
    except Exception as err: ok("el motor se niega a borrar una base en uso", type(err).__name__ == "EnUso")
    d = P("POST", f"plantillas/{T}/duplicar", dict(nombre="Gemela"))["id"]; g = P.crear(d, nombre="De la gemela"); ok("un duplicado sirve para crear escritorios", P.vm(g, "cat /opt/version") == "v2")
    P("DELETE", f"escritorios/{g}"); P.hasta(g, "papelera"); P.coherente("con versiones y duplicados")

    print("— Copia de seguridad con una máquina escribiendo sin parar")
    P.vm(c, "nohup bash -c 'n=0; while :; do n=$((n+1)); echo $n > /home/alumno/n.tmp; mv /home/alumno/n.tmp /home/alumno/cuenta; echo $n >> /home/alumno/diario; sync; done' >/dev/null 2>&1 & echo mio > /home/alumno/nota; sync"); time.sleep(3)
    t = time.time(); d1 = P.copia()[0]; m1 = copias.manifiesto(d1); como = {x["volumen"]: x["como"] for x in m1["discos"]}; ok("copia hecha, sin saltarse nada", not m1["saltados"], f"{time.time()-t:.1f} s, {len(como)} discos, {copias.tamano(d1, m1)[0]/G:.2f} GB")
    vivo = next(x for x in m1["discos"] if x["volumen"] == P.e(c)["volumen"]); ok("la encendida se copió en marcha y con sus archivos congelados", vivo["como"] == "en marcha" and vivo["congelado"] is True)
    ok("la máquina no se ha enterado", P.vm(c, "echo sigue") == "sigue" and P.e(c)["estado"] == "listo"); P.coherente("tras la copia")
    with tempfile.TemporaryDirectory(dir=CASA) as tmp:
        mal = []
        for x in m1["discos"]:
            f = pathlib.Path(tmp) / x["volumen"]
            with open(f, "wb") as s:
                for dato in copias.leer(d1 / x["archivo"], x): s.write(dato)
            sin_base = "json:" + json.dumps({"driver": "qcow2", "file": {"driver": "file", "filename": str(f)}, "backing": None})     # solo se mira su estructura
            r = subprocess.run(["qemu-img", "check", sin_base], capture_output=True, text=True)
            if r.returncode not in (0, 3): mal.append((x["volumen"], r.stdout[-200:] + r.stderr[-200:]))
            f.unlink()
        ok("qemu-img da por buenos todos los discos copiados", not mal, mal or "")
    time.sleep(1.1); t = time.time(); d2 = P.copia()[0]; m2 = copias.manifiesto(d2); ig = sum(x["como"] == "igual" for x in m2["discos"])
    ok("la segunda copia enlaza lo que no ha cambiado", ig == len(m2["discos"]) - 1, f"{ig} de {len(m2['discos'])}, {time.time()-t:.1f} s, ocupa {copias.tamano(d2, m2)[1]/G:.2f} GB más")
    time.sleep(1.1); P.copia(False); enc = cuando(lambda: any("-copia-" in n for n in P.mios()), 60); P.matar(); quedan = [n for n in P.mios() if "-copia-" in n]; P.arrancar()
    limpio = cuando(lambda: not any("-copia-" in n for n in P.mios()), 60)
    ok("caída con una copia en marcha: no quedan ni el disco temporal ni la copia a medias", enc and quedan and limpio and len(copias.todas(d1.parent)) == 2 and not list(d1.parent.glob(".copia*")),
       f"empezó {enc}, temporales al caer {quedan}, limpiados {limpio}, copias {len(copias.todas(d1.parent))}")
    P.hasta(c, "listo"); ok("y la máquina sigue viva y escribiendo", int(P.vm(c, "a=$(cat ~alumno/cuenta); sleep 1; echo $(( $(cat ~alumno/cuenta) - a ))")) > 0); P.coherente("tras caer copiando")
    # Encender un escritorio mientras se está leyendo
    j = P.crear(encender=False, nombre="Inquieto"); P.encender(j); P.vm(j, "dd if=/dev/urandom of=/home/alumno/gordo bs=1M count=1200 status=none; sync", 120); P.apagar(j)
    P.copia(False); visto = cuando(lambda: "Inquieto" in ((P("GET", "copias")["trabajo"] or {}).get("texto") or ""), 120); t = time.time(); P.encender(j); tarda = time.time() - t
    while P("GET", "copias")["trabajo"]: time.sleep(0.3)
    d3 = copias.todas(d1.parent)[0]; m3 = copias.manifiesto(d3); x = next(x for x in m3["discos"] if x["volumen"] == P.e(j)["volumen"])
    ok("encender durante la copia no espera, y la copia se repite en marcha", visto and x["como"] == "en marcha" and not m3["saltados"], f"arranca en {tarda:.1f} s"); P.vm(j, "rm ~alumno/gordo; sync"); P.apagar(j)

    print("— Recuperar un escritorio suelto")
    P("DELETE", f"escritorios/{a}"); P.hasta(a, "papelera"); x = next(x for x in P("GET", "papelera") if x["nombre"] == "Mates"); P("DELETE", f"papelera/{x['id']}"); cuando(lambda: not P.e(a))
    P("POST", f"copias/{d1.name}/recuperar", dict(escritorio=a), espera=202)
    while P("GET", "copias")["trabajo"]: time.sleep(0.3)
    ok("uno borrado del todo vuelve desde la copia", bool(P.e(a)), P("GET", "copias")["aviso"]["texto"]); P.apagar(c); P.encender(a); ok("con sus archivos", P.vm(a, "cat ~alumno/nota") == "dos"); P.apagar(a); P.coherente("tras recuperar uno")

    print("— Restauración completa junto al portal original, con otro prefijo")
    Q = Portal("almacenajeb", PUERTO + 100); orden = [sys.executable, "-m", "vdi.copias", "restaurar", str(d1)]
    r = subprocess.run(orden, cwd=AQUI, env=P.env, capture_output=True, text=True); ok("se niega a escribir sobre un portal en uso", r.returncode and "en marcha" in r.stderr, r.stderr.strip())
    h = subprocess.Popen(orden, cwd=AQUI, env=Q.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True); cuando(lambda: len(Q.mios()) >= 2, 60); h.kill(); h.wait()
    ok("cortada a la mitad no deja un portal a medias", not (Q.datos / "portal.db").exists() and len(Q.mios()) >= 1)
    t = time.time(); r = subprocess.run(orden, cwd=AQUI, env=Q.env, capture_output=True, text=True); ok("repetida, termina", r.returncode == 0, f"{time.time()-t:.1f} s {r.stderr[-300:]}"); print(r.stdout)
    P.matar(signal.SIGTERM); Q.arrancar(); Q("POST", "entrar", dict(usuario="jefa", clave=CLAVE)); Q.coherente("en el portal restaurado")
    ok("los mismos escritorios, con otras identidades", {e["id"] for e in Q.filas("SELECT id FROM escritorios")} == {e["id"] for e in m1["escritorios"]} and not {e["uuid"] for e in Q.filas("SELECT uuid FROM escritorios")} & {e["uuid"] for e in P.filas("SELECT uuid FROM escritorios")})
    cuando(lambda: Q.e(c)["estado"] == "apagado"); Q.encender(a); ok("arranca el que se copió parado", Q.vm(a, "cat ~alumno/nota; df -BG --output=size / | tail -1").split() == ["dos", "30G"], Q.vm(a, "cat ~alumno/nota")); Q.apagar(a)
    Q.encender(c); r = Q.vm(c, "cat ~alumno/nota /opt/version; [ $(tail -1 ~alumno/diario) -ge $(cat ~alumno/cuenta) ] && echo cuadra; awk 'NR!=$1{m=1} END{print m?\"mal\":\"seguido\"}' ~alumno/diario; dmesg | grep -ciE 'ext4.*(error|corrupt)'")
    ok("arranca el que se copió en marcha, sin nada roto", r.split() == ["mio", "v2", "cuadra", "seguido", "0"], r.replace("\n", " ")); Q.apagar(c)
    Q("POST", f"escritorios/{c}/restaurar"); time.sleep(0.5); Q.hasta(c, "apagado"); Q.encender(c); ok("y se puede restaurar desde su plantilla", Q.vm(c, "cat /opt/version; ls ~alumno/nota 2>&1 | wc -l").split()[0] == "v2"); Q.apagar(c)
    x = next(x for x in Q("GET", "papelera") if x["nombre"] == "De la gemela"); Q("POST", f"papelera/{x['id']}/restaurar"); Q.encender(g); ok("lo que estaba en la papelera también ha vuelto", Q.vm(g, "cat /opt/version") == "v2"); Q.apagar(g); Q.matar(signal.SIGTERM)

    print("— Desastre: el servidor se queda sin nada y se restaura con el mismo prefijo")
    copia = CASA / "almacenaje-copias"; aparte = CASA / "almacenajeb-copias"; copia.rename(aparte)
    subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), "quitar", "almacenaje"], check=True); ok("todo borrado", not P.mios() and not P.datos.exists())
    r = subprocess.run([*orden[:-1], str(aparte / d3.name)], cwd=AQUI, env=P.env, capture_output=True, text=True); ok("restaurado", r.returncode == 0, r.stderr[-300:])
    P.arrancar(); P("POST", "entrar", dict(usuario="jefa", clave=CLAVE)); P.coherente("tras el desastre"); cuando(lambda: P.e(j)["estado"] == "apagado"); P.encender(a); P.encender(j)
    ok("los escritorios arrancan con lo suyo", P.vm(a, "cat ~alumno/nota") == "dos" and P.vm(j, "stat -c %s ~alumno/gordo") == str(1200 * 2**20)); P.apagar(a); P.apagar(j)

    print("— Borrar una plantilla con lo que arrastra")
    det = P("GET", f"plantillas/{T}/detalle"); P("POST", f"plantillas/{T}/borrar", dict(arrastrar=len(det["escritorios"]))); x = next(x for x in P("GET", "papelera") if x["tipo"] == "plantilla")
    for e in det["escritorios"]: P.hasta(e["id"], "papelera")
    P("DELETE", f"papelera/{x['id']}"); P.caer(); ok("plantilla y escritorios borrados, aun con una caída", cuando(lambda: not P.filas("SELECT 1 FROM plantillas WHERE id=?", T), 90)); P.coherente("al final"); P.matar(signal.SIGTERM)


if __name__ == "__main__":
    try: main()
    except BaseException as err: malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for x in Portal.todos:
            if x.p and x.p.poll() is None: x.p.kill()
            (CASA / f"{x.nombre}.log").replace(CASA.parent / "agentes" / f"{x.nombre}.log") if malos and (CASA.parent / "agentes").is_dir() else (CASA / f"{x.nombre}.log").unlink(missing_ok=True)
        limpiar()
        print("discos que quedan:", [n for n in Motor("vdialmacenaje").volumenes() if n.startswith("vdialmacenaje")])
        print("TODO BIEN" if not malos else f"{malos} FALLOS"); sys.exit(bool(malos))
