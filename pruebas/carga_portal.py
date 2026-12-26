"""Carga del portal con un centro inventado y el motor simulado: cuántas peticiones aguanta y cuánto gasta.

  cargo build --release --manifest-path rust/Cargo.toml
  python3 pruebas/carga_portal.py rust/target/release/pupitre [--sesiones 100,300,600]

Centro: 600 cuentas, 25 clases y 400 escritorios. Cada nivel arranca un portal nuevo en 127.0.0.1 sobre una copia de los
mismos datos, y lo para al acabar. Tres tramos: entran con su contraseña (repartidos en --entrada segundos), usan el portal
(preguntan el estado cada 3 s como la web, piden las capturas y cambian de pantalla) y al final todos pulsan «Iniciar» en
el mismo minuto y abren los canales en directo del escritorio. No toca libvirt ni nada fuera de su carpeta temporal.

Cada cuenta llega desde su propia dirección (cabecera X-Forwarded-For, con VDI_PROXY=127.0.0.1); con --una-ip salen todas
por la misma. El motor simulado no gasta memoria, así que cada escritorio dice tener --ram MiB, muy poca, para que el freno
de memoria del portal no rechace los inicios; con --ram 2048 se ve el freno. Quien genera la carga está en el mismo equipo y
también gasta procesador: el de las dos partes sale en el resumen.
El portal arranca con el límite de archivos abiertos que tiene como servicio de systemd y en Docker (1024, que puede subir
hasta 524288: --limite para probar otro); quien genera la carga sube el suyo.
Con el motor simulado no hay pantallas: la captura contesta 204 (sin contar como error) y el canal «pantalla», 409.
"""
import argparse, asyncio, collections, contextlib, json, os, pathlib, random, resource, shutil, sqlite3, sys, tempfile, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import aiohttp
from vdi import almacen, web
from pruebas.test_portal import Falso

CLAVE = "Carga-de-centro-26"
CUENTAS, CLASES, ESCRITORIOS = 600, 25, 400
PANTALLAS = {      # lo que pide la web al abrir cada pantalla, además del estado
    "alumno": [["repartos/mios"], ["retos/mios"], ["guardia/mias"], ["taller"], ["maletas/mias"], ["claves-ssh"]],
    "docente": [["practicas/tipos", "practicas", "guias"], ["horarios", "recursos", "docentes"], ["retos"], ["sucesos"], ["timos/escenarios", "timos/sesiones"], ["grupos"]],
    "admin": [["servidor", "limites"], ["cuota", "grupos", "registro"], ["sucesos"], ["desuso"], ["trabajos", "copias"], ["cuidado", "almacenaje/ajustes"], ["nodos", "almacenes"]],
}


def sembrar(carpeta, ram):
    """La base de datos del centro. Devuelve la carpeta que abre el portal y, por cuenta, usuario, rol y escritorio."""
    app = web.montar(carpeta / "python", Falso())
    a = app[web.PORTAL].a
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base',?,'lista',0)", web.BASE)
    cifrada = almacen.cifrar(CLAVE)          # la misma para todas: comprobarla cuesta igual
    clases = [f"{1 + n // 9}{'ABCDEFGHI'[n % 9]}" for n in range(CLASES)]
    cuentas = []
    a.db.execute("BEGIN")
    for n in range(CUENTAS):
        rol = "admin" if n < 3 else "docente" if n < 45 else "alumno"
        grupo = "" if rol != "alumno" else clases[n % CLASES]
        usuario = f"{rol[:2]}{n:03}"
        pid = a.crear_persona(usuario, f"Persona {n:03}", grupo, rol, cifrada=cifrada)[0]
        if rol == "docente":
            for k in range(3):
                a.db.execute("INSERT OR IGNORE INTO docencia VALUES(?,?)", (pid, clases[(n + k * 7) % CLASES]))
        cuentas.append({"usuario": usuario, "rol": rol, "id": pid, "escritorio": None})
    for n, c in enumerate(cuentas[-ESCRITORIOS:]):
        c["escritorio"] = f"e{n:03}"
        a.db.execute("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,'base',?,?,?,1,'internet','apagado',1)",
                     (c["escritorio"], f"Escritorio {n:03}", c["id"], f"00000000-0000-4000-8000-{n:012}", f"vdi-e{n:03}", ram))
    a.db.commit()
    datos = carpeta / "semilla"
    datos.mkdir()
    with contextlib.closing(sqlite3.connect(datos / "portal.db")) as db:
        a.db.backup(db)
        db.execute("PRAGMA application_id=" + str(0x50555054))
        if db.execute("SELECT 1 FROM ajustes WHERE clave='conmutador'").fetchone():
            with db:
                db.execute("UPDATE ajustes SET valor='0' WHERE clave='conmutador'")
    a.db.close()
    return datos, cuentas


class Medidas:
    """Las de un tramo: entrada, uso o inicio."""
    def __init__(self):
        self.rutas = collections.defaultdict(list)
        self.codigos = collections.defaultdict(collections.Counter)
        self.textos = collections.Counter()

    def apunta(self, ruta, segundos, codigo, texto=""):
        self.rutas[ruta].append(segundos)
        self.codigos[ruta][codigo] += 1
        if texto:
            self.textos[f"{codigo} {ruta}: {texto}"] += 1

    def tabla(self, duro):
        print(f"  {'ruta':<38}{'n':>8}{'pet/s':>8}{'mediana':>9}{'p95':>9}{'peor':>9}  errores")
        todo = [x for l in self.rutas.values() for x in l]
        for ruta, l in sorted(self.rutas.items(), key=lambda x: -len(x[1])) + [("TODO", todo)]:
            l = sorted(l)
            codigos = self.codigos[ruta] if ruta != "TODO" else sum(self.codigos.values(), collections.Counter())
            mal = ", ".join(f"{c}×{n}" for c, n in sorted(codigos.items(), key=str) if c not in (101, 200, 204))
            ms = lambda s: f"{s * 1000:.0f} ms"
            print(f"  {ruta:<38}{len(l):>8}{len(l) / duro:>8.1f}{ms(l[len(l) // 2]):>9}{ms(l[int((len(l) - 1) * .95)]):>9}{ms(l[-1]):>9}  {mal}")
        for texto, n in self.textos.most_common(8):
            print(f"    {n}× {texto}")


async def proceso(pid, muestras, ahora_en):
    """Memoria, procesador y archivos abiertos del portal, cada segundo."""
    tic, antes, t = os.sysconf("SC_CLK_TCK"), None, time.monotonic()
    while True:
        try:
            campos = open(f"/proc/{pid}/stat").read().rsplit(") ", 1)[1].split()
            cpu, ahora = (int(campos[11]) + int(campos[12])) / tic, time.monotonic()
            memoria = next(int(x.split()[1]) for x in open(f"/proc/{pid}/status") if x.startswith("VmRSS:")) / 1024
            if antes is not None:
                muestras[ahora_en()].append((memoria, 100 * (cpu - antes) / (ahora - t), len(os.listdir(f"/proc/{pid}/fd"))))
            antes, t = cpu, ahora
        except (OSError, StopIteration):
            return
        await asyncio.sleep(1)


class Sesion:
    def __init__(self, red, url, cuenta, ip, tramos):
        self.red, self.url, self.c, self.tramos = red, url, cuenta, tramos
        self.frenos, self.tardo = [], None               # textos de los 429 al entrar y segundos hasta estar dentro
        self.cabeceras = {"Origin": url, "X-Forwarded-For": ip}
        self.dentro, self.estado, self.fin_estado = False, None, False

    @property
    def m(self):
        return self.tramos["medidas"][self.tramos["ahora"]]

    async def pedir(self, ruta, cuerpo=None, nombre=None, metodo=None):
        metodo = metodo or ("GET" if cuerpo is None else "POST")
        nombre = f"{metodo} {nombre or ruta}"
        t, m = time.monotonic(), self.m                  # se apunta en el tramo en que salió
        try:
            async with self.red.request(metodo, f"{self.url}/api/{ruta}", headers=self.cabeceras, json=cuerpo) as r:
                cuerpo_r = await r.read()
                texto = ""
                if r.status >= 400:
                    with contextlib.suppress(ValueError, AttributeError):
                        texto = json.loads(cuerpo_r).get("error", "")[:90]
                if "vdi_sesion" in r.cookies:
                    self.cabeceras["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
                m.apunta(nombre, time.monotonic() - t, r.status, texto)
                return r.status, cuerpo_r
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            m.apunta(nombre, time.monotonic() - t, type(e).__name__)
            return 0, b""

    async def entrar(self, cuando):
        await asyncio.sleep(cuando)
        await self.pedir("yo")
        t = time.monotonic()
        for _ in range(40):                      # como quien ve «espera un momento» y vuelve a pulsar
            codigo, r = await self.pedir("entrar", {"usuario": self.c["usuario"], "clave": CLAVE})
            if codigo != 429:
                break
            self.frenos.append(json.loads(r).get("error", ""))
            await asyncio.sleep(random.uniform(1, 4))
        self.dentro = codigo == 200
        self.tardo = time.monotonic() - t if self.dentro else None
        if self.dentro:
            for r in ("yo", "centro", "acceso/sesion", "estado"):
                await self.pedir(r)

    async def preguntar(self):
        codigo, r = await self.pedir("estado")
        if codigo == 200:
            self.estado = next((e["estado"] for e in json.loads(r)["escritorios"] if e["id"] == self.c["escritorio"]), None)

    async def usar(self):
        """La web abierta: el estado cada 3 s, la captura si la hay, y de vez en cuando otra pantalla."""
        await asyncio.sleep(random.uniform(0, 3))
        cambio = time.monotonic() + random.uniform(2, 12)
        while not self.fin_estado:
            t = time.monotonic()
            await self.preguntar()
            if t >= cambio:
                cambio = t + random.uniform(8, 20)
                await asyncio.gather(*(self.pedir(r) for r in random.choice(PANTALLAS[self.c["rol"]])))
                if self.c["escritorio"]:
                    await self.pedir(f"escritorios/{self.c['escritorio']}/miniatura", nombre="escritorios/{id}/miniatura")
            await asyncio.sleep(max(0, 3 - (time.monotonic() - t)))

    async def canal(self, nombre, canales):
        t = time.monotonic()
        try:
            ws = await self.red.ws_connect(f"{self.url}/api/escritorios/{self.c['escritorio']}/{nombre}", headers=self.cabeceras, protocols=["binary"] if nombre == "pantalla" else ())
        except aiohttp.WSServerHandshakeError as e:
            self.m.apunta(f"WS escritorios/{{id}}/{nombre}", time.monotonic() - t, e.status)
            return
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            self.m.apunta(f"WS escritorios/{{id}}/{nombre}", time.monotonic() - t, type(e).__name__)
            return
        self.m.apunta(f"WS escritorios/{{id}}/{nombre}", time.monotonic() - t, 101)
        canales.append(ws)
        async for _ in ws:       # hay que leer, para contestar a los latidos
            pass

    async def iniciar(self, cuando, canales, leyendo, esperas):
        await asyncio.sleep(cuando)
        t = time.monotonic()
        codigo, _r = await self.pedir(f"escritorios/{self.c['escritorio']}/encender", {}, nombre="escritorios/{id}/encender")
        if codigo != 200:
            return
        while time.monotonic() - t < 90 and self.estado != "listo":
            await asyncio.sleep(1)
        if self.estado == "listo":
            esperas.append(time.monotonic() - t)
            leyendo.extend(asyncio.create_task(self.canal(n, canales)) for n in ("aula", "pantalla"))


async def nivel(binario, semilla, cuentas, n, a, carpeta):
    datos = carpeta / f"nivel-{n}"
    shutil.copytree(semilla, datos)
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("VDI_", "PUPITRE_"))}
    entorno.update(VDI_DATOS=str(datos), VDI_PUERTO="0", VDI_ESCUCHA="127.0.0.1", VDI_PROXY="127.0.0.1", PUPITRE_MODO="solo",
                   PUPITRE_PUERTO_PYTHON="0", VDI_RAM_MAX="100000000")
    blando, tope = (int(x) for x in a.limite.split(":"))
    tope = min(tope, resource.getrlimit(resource.RLIMIT_NOFILE)[1])
    with open(carpeta / f"portal-{n}.log", "wb") as errores:
        portal = await asyncio.create_subprocess_exec(binario, env=entorno, stdout=asyncio.subprocess.PIPE, stderr=errores,
                                                      preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (min(blando, tope), tope)))
    tramos = {"ahora": "entrada", "medidas": {x: Medidas() for x in ("entrada", "uso", "inicio")}}
    muestras, canales, leyendo, esperas = {x: [] for x in tramos["medidas"]}, [], [], []
    try:
        linea = (await asyncio.wait_for(portal.stdout.readline(), 30)).decode().strip()
        if not linea.startswith("Pupitre en http://127.0.0.1:"):
            raise SystemExit(f"El portal no ha arrancado: {linea or (carpeta / f'portal-{n}.log').read_text()[-500:]}")
        url = linea.removeprefix("Pupitre en ")
        puesto = next(x.split()[3:5] for x in open(f"/proc/{portal.pid}/limits") if x.startswith("Max open files"))
        caben = max(8, min(int(puesto[0]) // 2, int(puesto[0]) - 64, 8192))         # como lo calcula conexiones.rs
        print(f"\nPortal con archivos abiertos {blando}:{tope} al arrancar; él se lo deja en {puesto[0]}:{puesto[1]} y admite {caben} conexiones a la vez.")
        vigia = asyncio.create_task(proceso(portal.pid, muestras, lambda: tramos["ahora"]))
        # Los de administración, algún docente y el resto alumnado, como en el centro entero.
        elegidas = [cuentas[0]] + random.Random(n).sample(cuentas[1:], n - 1)
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0), cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=60)) as red:
            sesiones = [Sesion(red, url, c, "10.9.0.1" if a.una_ip else f"10.{9 + c['id'] // 60000}.{c['id'] // 250}.{c['id'] % 250 + 1}", tramos) for c in elegidas]
            yo0, t0 = resource.getrusage(resource.RUSAGE_SELF), time.monotonic()
            await asyncio.gather(*(s.entrar(random.uniform(0, a.entrada)) for s in sesiones))
            dentro = [s for s in sesiones if s.dentro]
            t1, tramos["ahora"] = time.monotonic(), "uso"
            usando = [asyncio.create_task(s.usar()) for s in dentro]
            await asyncio.sleep(a.uso)
            t2, tramos["ahora"] = time.monotonic(), "inicio"
            con = [s for s in dentro if s.c["escritorio"]]
            await asyncio.gather(*(s.iniciar(random.uniform(0, a.minuto), canales, leyendo, esperas) for s in con))
            await asyncio.sleep(10)                  # con los canales abiertos y el estado preguntándose
            abiertos = sum(not w.closed for w in canales)
            t3 = time.monotonic()
            for s in dentro:
                s.fin_estado = True
            await asyncio.gather(*usando)
            for w in canales:
                await w.close()
            await asyncio.gather(*leyendo, return_exceptions=True)
            yo1 = resource.getrusage(resource.RUSAGE_SELF)
        vivo = portal.returncode is None
    finally:
        if portal.returncode is None:
            portal.terminate()
        await portal.wait()
    vigia.cancel()
    print(f"=== {n} sesiones: entran {len(dentro)} de {n}; portal en pie al final: {'sí' if vivo else 'NO'} ===")
    frenados = [x for x in sesiones if x.frenos]
    tardan = sorted(x.tardo for x in sesiones if x.tardo is not None)
    if tardan:
        print(f"  Entrada: {len(frenados)} ven un 429 ({sum(len(x.frenos) for x in frenados)} en total); desde que pulsan hasta estar dentro, mediana {tardan[len(tardan) // 2]:.1f} s, peor {tardan[-1]:.1f} s; todos dentro a los {t1 - t0:.0f} s")
    for texto, veces in collections.Counter(y for x in frenados for y in x.frenos).most_common():
        print(f"    {veces}× «{texto}»")
    for nombre, segundos in (("entrada", t1 - t0), ("uso", t2 - t1), ("inicio", t3 - t2)):
        print(f"\n  --- Tramo de {'«todos pulsan Iniciar»' if nombre == 'inicio' else nombre}: {segundos:.0f} s ---")
        if tramos["medidas"][nombre].rutas:
            tramos["medidas"][nombre].tabla(segundos)
        if muestras[nombre]:
            mem, cpu, fd = zip(*muestras[nombre])
            print(f"  Portal: memoria máx {max(mem):.0f} MiB; procesador medio {sum(cpu) / len(cpu):.0f} %, máx {max(cpu):.0f} % (100 = un núcleo, hay {os.cpu_count()}); archivos abiertos máx {max(fd)}")
    print()
    duro = t3 - t0
    e = sorted(esperas)
    print(f"  Iniciar: {len(con)} pulsan, {len(e)} llegan a «listo»" + (f", mediana {e[len(e) // 2]:.1f} s, peor {e[-1]:.1f} s" if e else "") + f"; canales abiertos a la vez al final: {abiertos}")
    print(f"  Generador de carga: {100 * (yo1.ru_utime + yo1.ru_stime - yo0.ru_utime - yo0.ru_stime) / duro:.0f} % de un núcleo de media")
    registro = (carpeta / f"portal-{n}.log").read_text(errors="replace")
    if registro.strip():
        print(f"  Registro del portal: {len(registro.splitlines())} líneas; las últimas:\n    " + "\n    ".join(registro.splitlines()[-5:]))


async def main():
    p = argparse.ArgumentParser(description="Carga del portal con motor simulado.")
    p.add_argument("portal")
    p.add_argument("--sesiones", default="100,300,600")
    p.add_argument("--entrada", type=float, default=60, help="segundos en los que van entrando")
    p.add_argument("--uso", type=float, default=120, help="segundos de uso antes de pulsar Iniciar")
    p.add_argument("--minuto", type=float, default=60, help="segundos en los que todos pulsan Iniciar")
    p.add_argument("--ram", type=int, default=16, help="MiB de cada escritorio")
    p.add_argument("--una-ip", action="store_true", help="todo el centro sale por la misma dirección")
    p.add_argument("--limite", default="1024:524288", help="archivos abiertos con los que arranca el portal, blando:duro")
    a = p.parse_args()
    blando, duro = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (duro, duro))      # el de quien genera la carga; el portal lleva el suyo
    print(f"Archivos abiertos de quien genera la carga: {duro} (antes {blando}). Carga del equipo al empezar: {os.getloadavg()[0]:.1f} con {os.cpu_count()} núcleos.")
    with tempfile.TemporaryDirectory() as t:
        carpeta = pathlib.Path(t)
        semilla, cuentas = sembrar(carpeta, a.ram)
        print(f"Centro: {CUENTAS} cuentas, {CLASES} clases, {ESCRITORIOS} escritorios de {a.ram} MiB.")
        for n in map(int, a.sesiones.split(",")):
            if not 1 <= n <= CUENTAS:
                p.error(f"Entre 1 y {CUENTAS} sesiones.")
            await nivel(os.path.abspath(a.portal), semilla, cuentas, n, a, carpeta)


if __name__ == "__main__":
    asyncio.run(main())
