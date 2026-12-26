"""El taller de averías con una máquina de verdad: la avería queda siempre igual, solo la nota de lo arreglado es completa y al quitarla no queda nada.
Son dos máquinas a la vez y tarda unos dos minutos. El taller solo está en el portal en Rust. Antes: VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva taller 8143. Las claves se generan aquí y no se muestran."""
import concurrent.futures, http.cookiejar, json, os, pathlib, re, secrets, sqlite3, sys, time, urllib.error, urllib.request
import libvirt
INST, PUERTO = os.environ.get("INSTANCIA", "taller"), os.environ.get("PUERTO", "8143")
URL, DATOS = f"http://127.0.0.1:{PUERTO}", pathlib.Path.home() / "vdi/instancias" / INST
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.motor import Motor
# Los guiones son los que lleva el portal. «arreglar» es la solución y solo la conocen las pruebas.
BASE = re.search(r'macro_rules! base \{.*?r##"(.*?)"##', (pathlib.Path(__file__).parents[1] / "rust/src/bin/pupitre/solo/taller.rs").read_text(encoding="utf-8"), re.S).group(1)
ARREGLAR = r"""puesta || exit 3
sed -i 's|^CARPETA=.*|CARPETA=/srv/tablon|' /etc/tablon.conf; systemctl enable --now tablon >/dev/null 2>&1 || exit 1
n=0; until curl -sf -o /dev/null http://127.0.0.1:8085/; do n=$((n + 1)); [ $n -lt 50 ] || exit 5; sleep .1; done"""
m, malos, CLAVE = Motor("vdi" + INST), 0, secrets.token_urlsafe(14)


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato if not v else "", flush=True)


class Persona:
    def __init__(self): self.o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, metodo, ruta, d=None):
        q = urllib.request.Request(f"{URL}/api/{ruta}", json.dumps(d or {}).encode() if metodo == "POST" else None, {"Content-Type": "application/json", "Origin": URL}, method=metodo)
        try:
            with self.o.open(q, timeout=120) as r: return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

    def bien(self, *a):
        s, d = self(*a); assert s < 300, (a[:2], s, d); return d


def espera(f, s=60):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.3)
    return f()


admin = Persona(); admin.bien("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text().strip(), usuario="admin", nombre="Administración", clave=CLAVE))


def alumno(u):
    d = admin.bien("POST", "personas", dict(nombre=u.title(), usuario=u, rol="alumno", grupo="G")); p = Persona()
    p.bien("POST", "entrar", dict(usuario=u, clave=d["clave"])); p.bien("POST", "clave", dict(actual=d["clave"], nueva=CLAVE)); return p, d["id"]


ana, ida = alumno("ana"); luis, _ = alumno("luis")
# Todo lo que hay en los sitios donde se instala o configura algo, con permisos, dueño y contenido. Se queda dentro: es largo y al agente no le cabe.
# Fuera de la foto, lo que el escritorio XFCE escribe solo al abrir la sesión.
TODO = r"""cd /; { find /etc /srv /opt /root /home /usr/local /run/systemd/system /run/systemd/system.control /run/systemd/transient /var/lib/pupitre-taller /var/lib/private /var/spool/cron -printf '%p %y %m %u:%g %l\n' 2>/dev/null
find /etc /srv /opt /usr/local -type f -print0 | xargs -0 sha256sum; systemctl list-unit-files --no-legend --no-pager; systemctl list-units --all --no-legend --no-pager 'tablon*'; ss -Hltn | awk '{print $4}'; } | grep -v -e '^/home/alumno/\.config/pulse[/ ]' -e '^/home/alumno/\.\(cache\|local/state\|config/xfce4\)/' | sort"""
# La avería, además con sus fechas: la misma cada vez
HUELLA = r"""for f in /etc/systemd/system/tablon.service /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /srv/tablon/index.html; do stat -c '%n %a %U:%G %s %Y' $f; [ ! -f $f ] || sha256sum <$f; done
systemctl show tablon -p ActiveState,SubState,UnitFileState,Result,ExecMainStatus,LoadState,DropInPaths; ls /srv /etc/systemd/system; ss -Hltn sport = :8085"""
CONF = "sed -i 's|^CARPETA=.*|CARPETA=/srv/tablon|' /etc/tablon.conf; "
SE_VE = "for n in $(seq 30); do curl -sf http://localhost:8085/ | grep -c 'Tablón del aula</h1>' && break; sleep .2; done"
pasan = lambda r: [x["pasa"] for x in r["criterios"]]


class Equipo:
    def __init__(self, nombre):
        self.i = admin.bien("POST", "escritorios", dict(nombre=nombre, dueno=ida, plantilla="debian13xfce", ram=2048, cpu=2, red="aislada", encender=True))["id"]; self.r = "taller/servicio-parado/" + self.i
        with sqlite3.connect(DATOS / "portal.db") as db: self.uuid = db.execute("SELECT uuid FROM escritorios WHERE id=?", (self.i,)).fetchone()[0]
        assert espera(lambda: self.estado() == "listo", 240), self.estado()
        espera(lambda: self.vm("systemctl is-system-running") in ("running", "degraded"), 90)

    def estado(self): return next(e for e in ana.bien("GET", "estado")["escritorios"] if e["id"] == self.i)["estado"]

    def vm(self, orden, s=40):
        try: r = m.orden(self.uuid, "/bin/bash", ["-c", orden], s)
        except libvirt.libvirtError: return None
        return r[1].decode(errors="replace").strip() if r else None

    def foto(self, n): return int(self.vm(f"{{ {TODO}; }} >/var/tmp/{n}; wc -l </var/tmp/{n}") or 0)

    def cambios(self, de="antes"):
        """Lo que ha cambiado desde esa foto. «igual» si nada."""
        self.foto("ahora"); return self.vm(f"cmp /var/tmp/{de} /var/tmp/ahora >/dev/null && echo igual || diff /var/tmp/{de} /var/tmp/ahora | head -c 900")

    def huella(self): return self.vm(HUELLA)
    def crear(self): return ana("POST", self.r + "/empezar")
    def quitar(self): return ana("DELETE", self.r)
    def mirar(self): return ana.bien("POST", self.r + "/comprobar")


def arreglar(e):
    vm, crear, mirar = e.vm, e.crear, e.mirar
    s, d = crear(); ok("se crea", s == 200, d); primera = e.huella(); r = mirar(); ok("la huella dice algo", "failed" in primera and "CARPETA" not in primera and len(primera.splitlines()) > 20, primera)
    ok("el guion no queda en el diario", vm("journalctl --no-pager | grep -c 'libre[(][)]'") == "0"); ok("recién creada no se cumple nada", (r["arreglada"], pasan(r), r["propuesta"]) == (False, [False] * 3, 0), r); ok("comprobar no cambia nada", e.huella() == primera)
    ok("el registro dice la causa", "no existe /srv/tablon-2024/index.html" in (vm("journalctl -u tablon --no-pager | tail -20") or ""))
    crear(); ok("al empezar de nuevo queda igual", e.huella() == primera, e.huella()); e.quitar(); crear(); ok("y también tras quitarla", e.huella() == primera)
    # Arreglos a medias
    vm("systemctl start tablon; systemctl enable tablon"); r = mirar(); ok("iniciarlo sin buscar la causa no vale", (r["arreglada"], pasan(r)) == (False, [False] * 3), r)
    crear(); vm(CONF); r = mirar(); ok("corregir el archivo y no iniciarlo no vale", (r["arreglada"], pasan(r)) == (False, [False] * 3), r)
    vm("systemctl start tablon; " + SE_VE); r = mirar(); ok("si no se inicia solo, falta algo", (r["arreglada"], pasan(r), r["propuesta"]) == (False, [True, True, False], 8), r)
    crear(); vm("(cd /srv/tablon && setsid python3 -m http.server 8085 >/dev/null 2>&1 &); " + SE_VE); r = mirar(); ok("servir la página por fuera no vale", (r["arreglada"], pasan(r)) == (False, [False, True, False]), r)
    crear(); ok("y al empezar de nuevo se cierra", e.huella() == primera, e.huella())
    vm("mkdir -p /srv/tablon-2024; echo vacía >/srv/tablon-2024/index.html; systemctl enable --now tablon; sleep 1"); r = mirar(); ok("otra página en su lugar no vale", (r["arreglada"], pasan(r)) == (False, [True, False, True]), r)
    # Arreglada, como lo haría la persona: con sudo
    crear(); vm(f"runuser -u alumno -- sudo -n sh -c \"{CONF}systemctl enable --now tablon\"; " + SE_VE); r = mirar(); ok("arreglada pasa todo", (r["arreglada"], pasan(r), r["propuesta"], r["dudas"]) == (True, [True] * 3, 10, 0), r)
    antes = vm("cat /proc/sys/kernel/random/boot_id"); ana.bien("POST", f"escritorios/{e.i}/reiniciar")
    ok("el equipo se reinicia", espera(lambda: (vm("cat /proc/sys/kernel/random/boot_id", 5) or antes) != antes, 120)); espera(lambda: e.estado() == "listo", 60); vm(SE_VE)
    s, r = espera(lambda: (x := ana("POST", e.r + "/comprobar"))[0] == 200 and x, 40) or (0, {}); ok("y sigue arreglada", r.get("arreglada") is True, r)
    crear(); ok("después de arreglarla, la avería vuelve igual", e.huella() == primera, e.huella())
    ana.bien("POST", f"escritorios/{e.i}/forzar"); espera(lambda: e.estado() == "apagado"); s, d = crear(); ok("parado, pide iniciarlo", s == 409 and "Inicia" in d["error"], (s, d))


REVUELTO = {"arreglada": BASE + ARREGLAR, "enmascarado": "systemctl disable tablon; rm /etc/systemd/system/tablon.service; systemctl mask tablon",
            "con añadidos": CONF + "mkdir -p /etc/systemd/system/tablon.service.d; printf '[Service]\\nRestart=always\\nRestartSec=0\\n' >/etc/systemd/system/tablon.service.d/override.conf; systemctl daemon-reload; systemctl set-property tablon CPUWeight=50; systemctl enable --now tablon",
            "con archivos borrados": "rm -rf /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /etc/systemd/system/tablon.service", "otro programa en el puerto": "(setsid python3 -m http.server 8085 --directory /tmp >/dev/null 2>&1 &); sleep 1",
            "un enlace en su carpeta": "mkdir -p /opt/ajena; echo sigo >/opt/ajena/f; rm -r /srv/tablon; ln -s /opt/ajena /srv/tablon"}
AJENO = (("un archivo con ese nombre", "echo mio >/etc/tablon.conf", "rm /etc/tablon.conf"),
         ("su propio servicio tablon", "printf '[Service]\\nExecStart=/bin/sleep 9999\\n' >/etc/systemd/system/tablon.service; systemctl daemon-reload; systemctl start tablon", "systemctl stop tablon; rm /etc/systemd/system/tablon.service; systemctl daemon-reload"),
         ("un programa en el puerto", "(setsid python3 -m http.server 8085 --directory /tmp >/dev/null 2>&1 &); sleep 1", "pkill -f '[h]ttp.server 8085'; sleep .5"))


def limpiar(e):
    vm, crear, quitar = e.vm, e.crear, e.quitar
    n = e.foto("antes"); ok("la foto del escritorio está entera", n > 2000, n); ok("sin hacer nada, no cambia", e.cambios() == "igual", e.cambios())
    ok("sin avería no se comprueba", (ana("GET", e.r)[1], ana("POST", e.r + "/comprobar")[0]) == ({"puesta": False}, 409))
    ok("otra persona no ve el escritorio", [luis(x, e.r + y)[0] for x, y in (("GET", ""), ("POST", "/empezar"), ("POST", "/comprobar"), ("DELETE", ""))] == [404] * 4); ok("y no ha tocado nada", e.cambios() == "igual")
    crear(); primera = e.huella(); ok("la foto nota la avería", "tablon" in e.cambios()); s, d = quitar(); ok("quitar, recién creada: no queda nada", s == 200 and e.cambios() == "igual", (d, e.cambios()))
    for n, orden in REVUELTO.items():
        crear(); vm(orden); s, d = crear(); ok(f"empezar de nuevo, {n}: igual que siempre", s == 200 and e.huella() == primera, (s, d, e.huella()))
        vm(orden); s, d = quitar(); fuera = vm("cat /opt/ajena/f; rm -rf /opt/ajena"); c = e.cambios(); ok(f"quitar, {n}: no queda nada", s == 200 and c == "igual", (d, c))
        if "enlace" in n: ok("lo que hay detrás del enlace sigue", fuera == "sigo", fuera)
    ok("quitarla dos veces no hace daño", quitar()[0] == 200 and e.cambios() == "igual")
    for n, pone, sale in AJENO:
        vm(pone); e.foto("suyo"); s, d = crear(); s2, _ = quitar(); c = e.cambios("suyo"); ok(f"{n}: se avisa y no se toca", (s, s2, c) == (409, 200, "igual") and "No se ha tocado nada" in d["error"], (s, d, c)); vm(sale)
    ok("el escritorio acaba como empezó", e.cambios() == "igual", e.cambios())


with concurrent.futures.ThreadPoolExecutor(2) as x:
    for f in [x.submit(lambda f, n: f(Equipo(n)), f, n) for f, n in ((arreglar, "Arreglar"), (limpiar, "Limpiar"))]: f.result()
print("FALLOS:", malos); sys.exit(bool(malos))
