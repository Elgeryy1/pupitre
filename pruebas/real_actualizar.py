"""Actualizar de verdad: carpeta, servicio, base y escritorio propios. Uso, en el servidor: VENV=<entorno con las bibliotecas> python pruebas/real_actualizar.py
Monta «~/vdi/agentes/<nombre>/raiz» y el servicio de usuario «vdi-<nombre>» (solo hasta reiniciar). Nunca usa ~/vdi/portal ni vdi-portal. Variables: NOMBRE, PUERTO, IMG (carpeta de otra versión, anterior a los números, para el primer salto)."""
import asyncio, json, os, pathlib, re, shutil, signal, sqlite3, subprocess, sys, time
import aiohttp

N, PUERTO = os.environ.get("NOMBRE", "servidor"), os.environ.get("PUERTO", "8151")
AQUI, CASA = pathlib.Path(__file__).resolve().parents[1], pathlib.Path.home()
VENV = pathlib.Path(os.environ["VENV"]); R = CASA / f"vdi/agentes/{N}/raiz"; NUEVAS = R.parent / "nuevas"; S = f"vdi-{N}"; UNIDADES = pathlib.Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user"
assert re.fullmatch(r"[a-z]{3,12}", N) and S != "vdi-portal"
ENT = {**os.environ, "UNIDADES": str(UNIDADES), "LIBVIRT_DEFAULT_URI": "qemu:///system"}
base = R / "datos/portal.db"; fallos = []


def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, env=ENT, stdin=subprocess.DEVNULL, **k)
def sc(*a): return sh("systemctl", "--user", *a)
def sql(q, *a):
    db = sqlite3.connect(base, timeout=10); r = db.execute(q, a).fetchall(); db.commit(); db.close(); return r
def bien(que, si, mas=""):
    print("  bien " if si else "  MAL  ", que, "" if si else mas, flush=True)
    if not si: fallos.append(que)
def version(n, numero, *cambios, de=AQUI):
    d = NUEVAS / n; shutil.rmtree(d, ignore_errors=True); shutil.copytree(de, d, ignore=shutil.ignore_patterns("novnc", "__pycache__", "fotos"))
    f = d / "vdi/version.py"
    if numero: f.write_text(re.sub(r'VERSION = "[^"]+"', f'VERSION = "{numero}"', f.read_text()))
    for ruta, a, b in cambios:
        t = (d / ruta).read_text(); assert a in t, a; (d / ruta).write_text(t.replace(a, b, 1))
    return d
def actualizar(*a, guion=None):
    t = time.monotonic(); r = sh("bash", str((guion or AQUI) / "actualizar.sh"), "--carpeta", str(R), "--servicio", S, *map(str, a)); print("   |", (r.stdout + r.stderr).strip().replace("\n", "\n   | "), f"\n   | ({time.monotonic() - t:.0f} s, sale con {r.returncode})", flush=True); return r
def puesta():
    try: return re.search(r'VERSION = "([^"]+)"', (R / "portal/vdi/version.py").read_text())[1]
    except OSError: return "sin número"
def marcha(): return set(sh("virsh", "list", "--name").stdout.split())
def quitar():
    sc("stop", S)
    for d in marcha():
        if d.startswith(f"vdi{N}-"): sh("virsh", "destroy", d)
    for l in sh("virsh", "vol-list", "vdi").stdout.splitlines():
        if (v := (l.split() or [""])[0]).startswith(f"vdi{N}-"): sh("virsh", "vol-delete", "--pool", "vdi", v)
    sh("virsh", "nwfilter-undefine", f"vdi{N}-alumno"); (UNIDADES / (S + ".service")).unlink(missing_ok=True); sc("daemon-reload"); shutil.rmtree(R, ignore_errors=True); shutil.rmtree(NUEVAS, ignore_errors=True)


class Web:
    async def __aenter__(self): self.s = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)); return self
    async def __aexit__(self, *_): await self.s.close()
    async def __call__(self, m, r, d=None, espera=None):
        async with self.s.request(m, f"http://127.0.0.1:{PUERTO}/api/{r}", json=d, headers={"Origin": f"http://127.0.0.1:{PUERTO}"}) as x:
            j = await x.json(); assert x.status < 400 or espera == x.status, (r, x.status, j); return j


async def main():
    quitar(); (R / "datos").mkdir(parents=True, mode=0o700); NUEVAS.mkdir(); (R / "venv").symlink_to(VENV); UNIDADES.mkdir(parents=True, exist_ok=True)
    anterior = pathlib.Path(os.environ["IMG"]) if os.environ.get("IMG") else None
    shutil.copytree(anterior or AQUI, R / "portal", ignore=shutil.ignore_patterns("__pycache__", "fotos")); shutil.copytree(AQUI / "web/novnc", R / "portal/web/novnc", dirs_exist_ok=True)
    (R / "portal.conf").write_text(f"VDI_ESCUCHA=127.0.0.1\nVDI_PUERTO={PUERTO}\nVDI_RAM_MAX=2048\nVDI_PREFIJO=vdi{N}\nVDI_FILTRO=vdi{N}-alumno\n")
    (UNIDADES / (S + ".service")).write_text((AQUI / "vdi-portal.service").read_text().replace("%h/vdi", str(R)))
    sc("daemon-reload"); sc("start", S)
    async with Web() as w:
        for _ in range(80):
            try: await w("GET", "yo"); break
            except (OSError, aiohttp.ClientError): await asyncio.sleep(0.25)
        await w("POST", "configurar", dict(codigo=(R / "datos/codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave="una clave larga"))
        for _ in range(60):
            try: i = (await w("POST", "escritorios", dict(nombre="En marcha", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True)))["id"]; break
            except AssertionError as err: print("  esperando memoria:", err); await asyncio.sleep(20)
        async def estado(): return next(e for e in (await w("GET", "estado"))["escritorios"] if e["id"] == i)
        for _ in range(180):
            if (e := await estado())["estado"] == "listo": break
            await asyncio.sleep(1)
        bien("escritorio listo", e["estado"] == "listo", e)
        mio = lambda: next(d for d in marcha() if d.startswith(f"vdi{N}-{i}")); nombre = mio(); pid = lambda: sh("pgrep", "-f", f"guest={nombre},").stdout.split()
        antes = pid(); bien("su proceso se ve", bool(antes))
        async def sigue(que): bien(f"{que}: el escritorio es el mismo proceso y sigue listo", pid() == antes and (await estado())["estado"] == "listo", (pid(), antes))
        async def rota(que, d, *a, dice=""):
            sql("INSERT OR REPLACE INTO ajustes VALUES('seña',?)", json.dumps(que)); v, copia = puesta(), {t: sql(f"SELECT * FROM {t}") for t in ("personas", "escritorios", "ajustes", "plantillas")}; r = actualizar(d, "--si", *a)
            bien(f"{que}: sale con error y lo explica", r.returncode != 0 and dice in r.stdout + r.stderr); bien(f"{que}: sigue la {v}", puesta() == v)
            if v != "sin número":
                for t in ("comprobacion", "problemas"): copia.pop(t, None)
            ahora = {t: sql(f"SELECT * FROM {t}") for t in copia}; bien(f"{que}: los datos son los de antes", ahora == copia, [k for k in copia if ahora[k] != copia[k]])
            bien(f"{que}: no queda nada a medias", not (R / "versiones/.en-curso.json").exists() and not (R / "versiones/.nueva").exists()); await sigue(que)

        print("1. Actualización buena" + (" desde una versión sin número" if anterior else ""))
        if anterior: bien("no sabe si hay gente: con --si se niega", actualizar(AQUI, "--si").returncode != 0 and puesta() == "sin número")
        r = actualizar(AQUI if anterior else version("buena", "0.9.1"), "--si", "--con-gente"); bien("sale bien", r.returncode == 0 and "Hecho" in r.stdout); await sigue("buena")
        v = await w("GET", "version"); bien("la API dice la versión y desde cuándo", v["version"] == puesta() and v["instalada"] and len(v["anteriores"]) == 1, v)

        print("2. Archivo .tar.gz, con noVNC heredado")
        d = version("0.9.2", "0.9.2"); sh("tar", "-czf", str(NUEVAS / "p.tar.gz"), "-C", str(NUEVAS), "0.9.2"); await asyncio.sleep(6)
        r = actualizar(NUEVAS / "p.tar.gz", "--si"); bien("sale bien", r.returncode == 0 and puesta() == "0.9.2" and (R / "portal/web/novnc/core/rfb.js").exists()); await sigue("archivo")

        v = sh(str(VENV / "bin/python"), "-c", "import importlib.metadata as m; print(m.version('attrs'))").stdout.strip(); d = version("bibliotecas", "0.9.2"); (d / "requisitos.txt").write_text((d / "requisitos.txt").read_text() + f"\nattrs=={v}\n")
        await asyncio.sleep(6); r = actualizar(d, "--si"); bien("si pide otras bibliotecas, prepara un entorno nuevo", r.returncode == 0 and not (R / "venv").is_symlink() and (R / "venv/bin/python").exists() and len(list((R / "versiones").glob("2*/venv"))) == 1); await sigue("bibliotecas")

        print("3. Versiones rotas"); await asyncio.sleep(6)
        await rota("no abre los datos", version("r1", "1.0.0", ("vdi/almacen.py", "        self.db.executescript(ESQUEMA)\n", "        self.db.executescript(ESQUEMA)\n        raise RuntimeError('esquema imposible')\n")), dice="ensayo")
        await rota("está incompleta", version("r2", "1.0.0", ("vdi/web.py", "import asyncio,", "import asyncio,,")), dice="incompleta")
        toca = ("vdi/web.py", "    async def vida(_):\n", "    async def vida(_):\n        s.a.hacer('DROP TABLE plantillas'); s.a.hacer(\"UPDATE personas SET nombre='estropeada'\"); s.a.hacer('PRAGMA user_version=77'); open(datos / 'secretos.json', 'w').write('roto')\n")
        await rota("cambia la base y se cae", version("r3", "1.0.0", toca, ("vdi/web.py", "        await asyncio.to_thread(s.m.preparar)\n", "        raise RuntimeError('no arranco')\n")), dice="se cierra sola")
        await rota("arranca y no contesta", version("r4", "1.0.0", ("vdi/web.py", "    async def yo(self, r):\n", "    async def yo(self, r):\n        raise RuntimeError('muda')\n")), dice="no contesta")
        await rota("deja de contestar al rato", version("r5", "1.0.0", ("vdi/web.py", "        p.codigo()\n", "        p.codigo(); asyncio.get_running_loop().call_later(6, os._exit, 1)\n")), dice="")
        bien("el fallo queda en «Servidor» y su registro en un archivo", (await w("GET", "cuidado"))["version"]["ultimo_cambio"]["bien"] is False and "RuntimeError: no arranco" not in (R / "versiones/ultimo-fallo.txt").read_text() and (R / "versiones/ultimo-fallo.txt").stat().st_size > 100)

        print("4. La versión nueva apaga el escritorio")
        # Se comprueba al revés para no perderlo: con una máquina de más en la lista de las que estaban en marcha.
        c = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(AQUI)!r})\nimport pathlib\nfrom vdi import actualizar as a\nc = a.Cambio(pathlib.Path({str(R)!r}), {S!r}, si=True); c.calma = 1; m = c.en_marcha(); assert len(m) == 1, m; c.comprobar({puesta()!r}, None, m); print('siguen')\ntry: c.comprobar({puesta()!r}, None, {{**m, 'x': ({i!r}, 'Otro')}})\nexcept a.NoVa as e: print(e)"], capture_output=True, text=True, env=ENT)
        bien("lo nota", "siguen" in c.stdout and "Se ha parado un escritorio" in c.stdout, c.stdout + c.stderr)

        print("5. Con gente dentro, dos a la vez y una anterior")
        async with w.s.ws_connect(f"http://127.0.0.1:{PUERTO}/api/escritorios/{i}/pantalla", headers={"Origin": f"http://127.0.0.1:{PUERTO}"}, protocols=("binary",)) as ws:
            await ws.receive(); await asyncio.sleep(6); r = actualizar(version("0.9.3", "0.9.3"), "--si"); bien("con una pantalla abierta se niega", r.returncode != 0 and "1 pantalla abierta" in r.stderr and puesta() == "0.9.2")
        r = actualizar(version("vieja", "0.8.0"), "--si"); bien("no baja de versión", r.returncode != 0 and "anterior" in r.stderr)
        x = subprocess.run([str(VENV / "bin/python"), "-m", "vdi"], cwd=R / "portal", env={**ENT, "VDI_DATOS": str(R / "datos"), "VDI_PREFIJO": f"vdi{N}", "VDI_PUERTO": str(int(PUERTO) + 1)}, capture_output=True, text=True, timeout=60)
        bien("un segundo portal con los mismos datos sale con error", x.returncode == 75 and "Ya hay otro portal" in x.stderr, x.stderr); await sigue("segundo portal")

        print("6. Corte a la mitad"); await asyncio.sleep(6)
        p = subprocess.Popen(["bash", str(AQUI / "actualizar.sh"), "--carpeta", str(R), "--servicio", S, str(NUEVAS / "0.9.3"), "--si", "--con-gente"], env=ENT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while not (R / "versiones/.en-curso.json").exists() and p.poll() is None: await asyncio.sleep(0.002)
        while puesta() != "0.9.3" and p.poll() is None: await asyncio.sleep(0.002)
        os.kill(p.pid, signal.SIGKILL); p.wait(); sc("stop", S); bien("se ha quedado a medias", (R / "versiones/.en-curso.json").exists())
        r = actualizar(NUEVAS / "0.9.3", "--si", "--con-gente"); bien("la siguiente vez lo arregla y termina", r.returncode == 0 and puesta() == "0.9.3" and "a medias" in r.stdout); await sigue("corte")

        print("7. Volver a mano y versiones guardadas")
        sql("INSERT OR REPLACE INTO ajustes VALUES('seña','\"nueva\"')"); await asyncio.sleep(6); r = actualizar("--volver", "--si", guion=R / "portal"); bien("vuelve sin perder lo nuevo si la base es la misma", r.returncode == 0 and puesta() == "0.9.2" and sql("SELECT valor FROM ajustes WHERE clave='seña'")[0][0] == '"nueva"'); await sigue("volver")
        for k in ("0.9.4", "0.9.5", "0.9.6"): await asyncio.sleep(6); bien(k, actualizar(version(k, k), "--si").returncode == 0)
        bien("quedan tres guardadas", len(list((R / "versiones").glob("2*"))) == 3); actualizar("--lista"); await sigue("varias")
        sc("stop", S); sql("PRAGMA user_version=99"); antes_b = sql("SELECT * FROM ajustes"); sc("start", S); await asyncio.sleep(6)
        x = sc("show", S, "-p", "ActiveState,ExecMainStatus,NRestarts").stdout; log = sh("journalctl", "--user", "-u", S, "-n", "5", "-o", "cat", "--no-pager").stdout
        bien("con una base más nueva no arranca, lo dice y no insiste", "failed" in x and "=78" in x and "NRestarts=0" in x and "versión más nueva" in log and sql("SELECT * FROM ajustes") == antes_b, x + log); sql("PRAGMA user_version=3"); sc("reset-failed", S); sc("start", S); await asyncio.sleep(3); await sigue("al final")
        if "--dejar" in sys.argv: return print("Se deja en marcha.")

try:
    asyncio.run(main())
finally:
    if "--dejar" not in sys.argv or fallos: quitar()
print("TODO BIEN" if not fallos else f"FALLOS: {fallos}"); sys.exit(bool(fallos))
