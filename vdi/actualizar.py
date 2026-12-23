"""Cambio de versión con vuelta atrás. Lo llama actualizar.sh con el Python del sistema: aquí solo hay biblioteca estándar.

1. Se prepara la versión nueva aparte y se ensaya con una copia de la base de datos. Hasta aquí el portal sigue funcionando.
2. Se para el portal, se copia la base, se cambia una carpeta por otra de golpe y se arranca.
3. Se comprueba que contesta y que los escritorios que estaban en marcha siguen. Si no, se deshace todo, también la base.
Los escritorios los mueve libvirt, no el portal: pararlo no los apaga.

En ~/vdi/versiones quedan las tres últimas, cada una con la base que tenía al dejarla, y «historial.json», que se ve en «Servidor»."""
import contextlib, ctypes, datetime, fcntl, json, os, pathlib, re, shutil, signal, sqlite3, ssl, subprocess, sys, tarfile, time, urllib.request, zipfile

AYUDA = """Uso: bash actualizar.sh [<carpeta o archivo .tar.gz / .zip>]   pone esa versión (sin nada, la de esta carpeta)
     bash actualizar.sh --volver                               vuelve a la guardada más reciente
     bash actualizar.sh --lista                                qué hay instalado y guardado
Opciones:
  --si                 no preguntar (se niega si hay alguien usando un escritorio)
  --con-gente          con --si, seguir aunque haya alguien usando un escritorio
  --perder-lo-nuevo    con --si y --volver, aceptar que se pierda lo hecho desde entonces si hace falta la base antigua
  --carpeta <ruta>     dónde está instalado (normalmente ~/vdi)
  --servicio <nombre>  servicio de systemd (normalmente vdi-portal)"""
CONSERVAR, MIB, SIN_NUMERO = 3, 2**20, "sin número"
NO_COPIAR = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "fotos", "datos", "*.qcow2", "*.iso")


PIERDE = ("Vuelven las cuentas y los ajustes de ese día. Se pierde lo hecho en el portal desde entonces: cuentas, plantillas y tareas nuevas, archivos entregados y grabaciones de examen. "
          "Los escritorios que ya existían siguen como están ahora, con su disco, sus puntos y lo que haya en la papelera.")


class Alto(Exception):
    """No se sigue. El texto se enseña tal cual."""


class NoVa(Exception):
    """La versión recién puesta no funciona: hay que volver."""


def di(x):
    with contextlib.suppress(OSError):      # si se cierra la terminal a mitad, el cambio termina igual
        print(x, flush=True)


def orden(*x, plazo=120, entorno=None, donde=None):
    try:
        return subprocess.run(x, capture_output=True, text=True, errors="replace", timeout=plazo, env=entorno, cwd=donde, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(x, 124, "", f"{x[0]} no ha terminado en {plazo} segundos")


def escribir(ruta, dato):
    tmp = ruta.with_name(ruta.name + ".nuevo")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dato, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def leer(ruta, vacio=None):
    try:
        return json.loads(ruta.read_text("utf-8"))
    except (OSError, ValueError):
        return vacio


def cola(t, n=12):
    return "\n".join("    " + l[:300] for l in t.strip().splitlines()[-n:])


def fecha(t):
    return datetime.datetime.fromtimestamp(t).strftime("%d/%m/%Y a las %H:%M")


def canjear(a, b):
    """a pasa a llamarse b y b pasa a llamarse a, en un solo paso: si se va la luz, está la carpeta de antes o la de después, nunca ninguna."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(a), -100, os.fsencode(b), 2):
        raise OSError(ctypes.get_errno(), f"no se han podido cambiar {a} y {b}")


def version_de(carpeta):
    """(versión, número de esquema) sin ejecutar nada suyo. Las anteriores a la 0.9.0 no lo decían."""
    try:
        t = (carpeta / "vdi/version.py").read_text("utf-8")
        return re.search(r'^VERSION = "([\w.+-]{1,30})"', t, re.M)[1], int(re.search(r"^ESQUEMA = (\d+)", t, re.M)[1])
    except (OSError, TypeError):
        return SIN_NUMERO, 2


def partes_de(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)) if v != SIN_NUMERO else (0,)


def tamano(d):
    return sum(x.lstat().st_size for x in d.rglob("*") if not x.is_dir())


def requisitos(d):
    with contextlib.suppress(OSError):
        return sorted(l for x in (d / "requisitos.txt").read_text("utf-8").splitlines() if (l := x.split("#")[0].strip()))


def novnc(d):
    with contextlib.suppress(OSError, TypeError):
        return re.search(r"novnc-([\d.]+)\.tgz", (d / "instalar.sh").read_text("utf-8"))[1]


def solo_leer(base):
    return contextlib.closing(sqlite3.connect(f"file:{urllib.request.pathname2url(str(base))}?mode=ro", uri=True, timeout=10))


def consulta(base, sql, *args):
    with solo_leer(base) as db:
        db.row_factory = sqlite3.Row
        return [dict(f) for f in db.execute(sql, args)]


def copiar_base(origen, destino):
    """Copia entera de un solo instante, también con el portal en marcha."""
    destino.unlink(missing_ok=True)
    os.close(os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with solo_leer(origen) as o, contextlib.closing(sqlite3.connect(destino)) as d:
        o.backup(d)
        d.execute("PRAGMA journal_mode=DELETE")
        if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Alto("La base de datos del portal está dañada. Antes de actualizar, recupera una copia de seguridad.")
    with open(destino, "rb") as f:
        os.fsync(f.fileno())


# Al volver con la base antigua, los discos son los de ahora: lo que los describe se toma de la base de ahora.
AL_DIA = ("plantillas", "escritorios", "medios", "maquinas_pedidas")        # cada fila que siga existiendo
ENTERAS = {"sobrantes": "1", "tpm_sobrantes": "1", "bajas": "1", "puntos": "escritorio IN(SELECT id FROM main.escritorios)",
           "papelera": "tipo='escritorio' AND objeto IN(SELECT id FROM main.escritorios) OR tipo='plantilla' AND objeto IN(SELECT id FROM main.plantillas)",
           "maquinas_entregadas": "pedida IN(SELECT id FROM main.maquinas_pedidas)", "maquinas_turno": "pedida IN(SELECT id FROM main.maquinas_pedidas)",
           "escritorio_medios": "escritorio IN(SELECT id FROM main.escritorios) AND medio IN(SELECT id FROM main.medios)",
           **dict.fromkeys(("tarjetas", "enchufes"), "escritorio IN(SELECT id FROM main.escritorios) AND red IN(SELECT id FROM main.redes)")}
DE_QUIEN = {"dueno": "personas", "autor": "personas", "creador": "personas", "plantilla": "plantillas", "despliegue": "despliegues", "pieza": "despliegue_piezas"}
DISCOS = {"id", "uuid", "volumen", "generacion", "estado", "disco", "disco2", "nvram", "objeto", "caduca", "escritorio", "borrada"}


def casar(vieja, ahora, destino):
    """Copia de la base «vieja» que cuadra con los discos de «ahora». Tal cual, la limpieza del portal borraría discos en uso: lo que entonces estaba en la papelera
    o sobraba puede ser hoy el trabajo de alguien. Devuelve los nombres de los escritorios «nuevos» (ella no los conoce) y «sin_disco» (borrados desde entonces)."""
    copiar_base(vieja, destino)
    with contextlib.closing(sqlite3.connect(destino, uri=True, isolation_level=None)) as db:
        db.execute("ATTACH ? AS ahora", (f"file:{urllib.request.pathname2url(str(ahora))}?mode=ro",))
        db.execute("BEGIN")

        def columnas(tabla, de="main"):
            return [c[1] for c in db.execute(f"PRAGMA {de}.table_info({tabla})")]

        def nombres(sql):
            return [f"«{x}»" for (x,) in db.execute(sql)]
        tablas = [t for t in (*AL_DIA, *ENTERAS) if columnas(t)]
        if raras := [t for t in tablas if DISCOS & set(columnas(t)) - set(columnas(t, "ahora"))]:
            raise Alto(f"La versión de ahora guarda de otra forma lo que dice de quién es cada disco ({', '.join(raras)}). Volver podría borrar trabajo. No se ha cambiado nada.")
        if "papelera" not in tablas and columnas("papelera", "ahora") and (l := nombres("SELECT nombre FROM ahora.papelera ORDER BY nombre")):
            raise Alto(f"La versión anterior no tiene papelera. Recupera o borra antes lo que hay en ella: {', '.join(l)}. No se ha cambiado nada.")
        rotas = set(db.execute("PRAGMA main.foreign_key_check"))
        try:
            for t in tablas:
                suyas = set(columnas(t, "ahora"))
                son = [c for c in columnas(t) if c in suyas]
                if t in AL_DIA:
                    # Si el dueño de ahora no existía entonces, sigue el de entonces. De un despliegue, ninguno: el de entonces se podía estar borrando con todo lo suyo.
                    valen = [f"CASE WHEN h.{c} IN(SELECT id FROM main.{DE_QUIEN[c]}) THEN h.{c} ELSE {'NULL' if c in ('despliegue', 'pieza') else f'{t}.{c}'} END" if c in DE_QUIEN else f"h.{c}" for c in son]
                    db.execute(f"UPDATE main.{t} SET ({','.join(son)})=(SELECT {','.join(valen)} FROM ahora.{t} h WHERE h.id={t}.id) WHERE id IN(SELECT id FROM ahora.{t})")
                else:
                    db.execute(f"DELETE FROM main.{t}")
                    db.execute(f"INSERT INTO main.{t}({','.join(son)}) SELECT {','.join(son)} FROM ahora.{t} WHERE {ENTERAS[t]}")
            res = {"nuevos": nombres("SELECT nombre FROM ahora.escritorios WHERE id NOT IN(SELECT id FROM main.escritorios) ORDER BY nombre"),
                   "sin_disco": nombres("SELECT nombre FROM main.escritorios WHERE id NOT IN(SELECT id FROM ahora.escritorios) ORDER BY nombre")}
            # Aquí no se borra nada: lo que ya no existe se queda a la vista, sin poder usarse, para que alguien decida.
            db.execute("UPDATE main.escritorios SET estado='error', aviso='Se borró del todo antes de volver a esta versión: su disco ya no existe. Restáuralo para empezar de cero, o elimínalo.' "
                       "WHERE id NOT IN(SELECT id FROM ahora.escritorios)")
            if "activa" in columnas("plantillas"):
                db.execute("UPDATE main.plantillas SET estado='lista', activa=0 WHERE id NOT IN(SELECT id FROM ahora.plantillas)")
            if "medios" in tablas:
                db.execute("DELETE FROM main.medios WHERE id NOT IN(SELECT id FROM ahora.medios)")
            if "papelera" in tablas:
                for tipo, t in (("escritorio", "escritorios"), ("plantilla", "plantillas")):
                    db.execute(f"UPDATE main.papelera SET dueno=(SELECT dueno FROM main.{t} WHERE id=objeto) WHERE tipo=?", (tipo,))
            if columnas("ajustes") and columnas("personas"):        # el número de una cuenta de después no se da a otra: heredaría lo que aún lo nombra
                db.execute("INSERT OR REPLACE INTO main.ajustes(clave,valor) SELECT 'ultima_persona', MAX(n) FROM (SELECT MAX(id) n FROM main.personas UNION ALL SELECT MAX(id) FROM ahora.personas "
                           "UNION ALL SELECT CAST(valor AS INTEGER) FROM ahora.ajustes WHERE clave='ultima_persona') HAVING MAX(n) IS NOT NULL")
        except sqlite3.Error as err:
            raise Alto(f"Los datos de entonces no cuadran con los discos de ahora ({err}). Volver podría borrar trabajo. No se ha cambiado nada.") from err
        if mal := set(db.execute("PRAGMA main.foreign_key_check")) - rotas:
            raise Alto(f"Los datos de entonces no cuadran con los discos de ahora ({', '.join(sorted({f[0] for f in mal}))}). Volver podría borrar trabajo. No se ha cambiado nada.")
        db.execute("COMMIT")
    return res


class Cambio:
    def __init__(self, raiz, servicio, si=False, con_gente=False, perder=False):
        self.raiz, self.servicio, self.si, self.con_gente, self.perder = raiz, servicio, si, con_gente, perder
        self.portal, self.venv, self.versiones, self.obra = raiz / "portal", raiz / "venv", raiz / "versiones", raiz / "versiones/.nueva"
        self.unidad = pathlib.Path(os.environ.get("UNIDADES") or pathlib.Path.home() / ".config/systemd/user") / (servicio + ".service")
        self.calma = float(os.environ.get("PUPITRE_CALMA", 10))         # cuánto tiene que aguantar en pie para darla por buena
        self.leer_entorno()

    # Lo que hay
    def sc(self, *x):
        return orden("systemctl", "--user", *x, plazo=150)

    def situacion(self):
        r = dict(l.split("=", 1) for l in self.sc("show", self.servicio, "-p", "MainPID,ActiveState,SubState").stdout.splitlines() if "=" in l)
        return int(r.get("MainPID") or 0), r.get("ActiveState", ""), r.get("SubState", "")

    def leer_entorno(self):
        """El de verdad, si el portal está en marcha: ahí ya están los cambios hechos con «systemctl edit»."""
        pid, res = self.situacion()[0], {}
        with contextlib.suppress(OSError):
            res.update(l.split("=", 1) for l in (self.raiz / "portal.conf").read_text("utf-8").splitlines() if re.match(r"VDI_\w+=", l))
        with contextlib.suppress(OSError):
            res.update(l.decode("utf-8", "replace").split("=", 1) for l in (pathlib.Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if pid else ()) if re.match(rb"VDI_\w+=", l))
        self.entorno, self.datos = res, pathlib.Path(res.get("VDI_DATOS") or self.raiz / "datos")
        self.base = self.datos / "portal.db"

    def contesta(self):
        """Lo que dice /api/yo, o None."""
        a, p = self.entorno.get("VDI_ESCUCHA", "127.0.0.1"), self.entorno.get("VDI_PUERTO", "8088")
        a = "127.0.0.1" if a in ("0.0.0.0", "::", "") else f"[{a}]" if ":" in a else a
        va = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))    # es este mismo equipo
        for x in ("http", "https"):
            with contextlib.suppress(OSError, ValueError):
                with va.open(f"{x}://{a}:{p}/api/yo", timeout=5) as r:
                    d = json.loads(r.read(100000))
                    if isinstance(d, dict) and "configurado" in d:
                        return d
        return None

    def estado(self, pid):
        """Lo que el propio portal apunta cada pocos segundos. None si es de otra ejecución o de una versión que no lo hace."""
        e = leer(self.datos / ".estado.json")
        return e if isinstance(e, dict) and e.get("pid") == pid and time.time() - e.get("cuando", 0) < 45 else None

    def encendidos(self):
        """Máquinas en marcha ahora mismo, según libvirt."""
        r = orden("virsh", "-c", "qemu:///system", "list", "--uuid", plazo=30)
        if r.returncode:
            raise Alto("No se puede preguntar a libvirt qué máquinas están en marcha. Reinicia el servidor si sigue así, y vuelve a intentarlo.")
        return set(r.stdout.split())

    def en_marcha(self):
        """{uuid: (id, nombre)} de los escritorios del portal que están encendidos."""
        vivos = self.encendidos()
        return {e["uuid"]: (e["id"], e["nombre"]) for e in consulta(self.base, "SELECT id, uuid, nombre FROM escritorios") if e["uuid"] in vivos} if self.base.exists() else {}

    def numero(self):
        return consulta(self.base, "PRAGMA user_version")[0]["user_version"] if self.base.exists() else 0

    # Preguntas
    def pregunta(self, texto):
        if self.si:
            return
        if not sys.stdin.isatty():
            raise Alto("Hace falta confirmar. Ejecútalo en una terminal o añade --si.")
        if input(texto + " Escribe «si» para seguir: ").strip().lower() not in ("si", "sí", "s"):
            raise Alto("No se ha cambiado nada.")

    def sin_molestar(self):
        """Mira si hay alguien dentro o algo a medias. Cambiar el portal corta unos segundos la pantalla de quien esté mirando."""
        pid = self.situacion()[0]
        if not pid:
            return di("El portal está parado: no hay nadie dentro.")
        e = self.estado(pid)
        if not e:
            texto = "La versión instalada no dice si hay alguien usando un escritorio. Si lo hay, verá un corte de unos segundos."
        elif e.get("trabajos"):
            texto = f"El portal tiene {e['trabajos']} {'tarea' if e['trabajos'] == 1 else 'tareas'} a medias (crear, copiar o guardar algo). Es mejor esperar unos minutos."
        elif e.get("pantallas"):
            texto = f"Hay {e['pantallas']} {'pantalla abierta' if e['pantallas'] == 1 else 'pantallas abiertas'}. Los escritorios seguirán en marcha, pero quien esté mirando verá un corte de unos segundos."
        else:
            return di("No hay nadie usando un escritorio.")
        if self.si and not self.con_gente:
            raise Alto(texto + " No se ha cambiado nada. Para seguir igualmente, añade --con-gente.")
        di(texto)
        self.pregunta("¿Seguir de todos modos?")

    # Preparar la nueva
    def traer(self, origen):
        """Deja la versión nueva en versiones/.nueva/portal. No toca el original."""
        shutil.rmtree(self.obra, ignore_errors=True)
        self.obra.mkdir(mode=0o700)
        nueva, suelto = self.obra / "portal", self.obra / "suelto"
        if origen.is_dir():
            if not (origen / "vdi/__main__.py").is_file():
                raise Alto(f"En {origen} no hay una versión de Pupitre.")
            shutil.copytree(origen, nueva, ignore=NO_COPIAR)
            return nueva
        if not origen.is_file():
            raise Alto(f"No existe {origen}.")
        try:
            es_zip = zipfile.is_zipfile(origen)
            with zipfile.ZipFile(origen) if es_zip else tarfile.open(origen) as t:
                if sum(i.file_size if es_zip else i.size for i in (t.infolist() if es_zip else t.getmembers())) > 1024 * MIB:
                    raise Alto("Ese archivo es demasiado grande para ser una versión de Pupitre.")
                t.extractall(suelto, **({} if es_zip else {"filter": "data"}))      # ninguno de los dos deja salir de la carpeta
        except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as err:
            raise Alto(f"No se puede abrir {origen.name}: está dañado o no es un archivo .tar.gz ni .zip. No se ha cambiado nada.") from err
        for d in (suelto, *sorted(x for x in suelto.iterdir() if x.is_dir())):       # a veces todo viene dentro de otra carpeta
            if (d / "vdi/__main__.py").is_file():
                d.rename(nueva)
                shutil.rmtree(suelto, ignore_errors=True)
                return nueva
        raise Alto(f"En {origen.name} no hay una versión de Pupitre.")

    def revisar(self, nueva):
        """Antes de parar nada: que no sea más vieja y que esté entera."""
        de, (a, n) = version_de(self.portal)[0], version_de(nueva)
        di(f"Instalada: {de}. Nueva: {a}.")
        if a == SIN_NUMERO or n < self.numero() or partes_de(a) < partes_de(de):
            raise Alto(f"La {a} es anterior a la que tienes ({de}) y no entendería tus datos. No se ha cambiado nada. Para volver a una guardada: bash actualizar.sh --volver")
        if a == de:
            di("Es el mismo número de versión que ya tienes.")
        for f in sorted(nueva.rglob("*.py")):
            try:
                compile(f.read_bytes(), str(f.relative_to(nueva)), "exec")
            except (SyntaxError, ValueError) as err:
                raise Alto(f"La versión nueva está incompleta o dañada ({f.relative_to(nueva)}). No se ha cambiado nada.") from err
        return de, a

    def cabe(self, nueva, venv):
        falta = tamano(nueva) + 3 * (self.base.stat().st_size if self.base.exists() else 0) + (400 * MIB if venv else 0) + 200 * MIB
        libre = shutil.disk_usage(self.raiz).free
        if libre < falta:
            raise Alto(f"No hay sitio: hacen falta {falta // MIB} MB en {self.raiz} y quedan {libre // MIB} MB. No se ha cambiado nada.")

    def mismas_bibliotecas(self, nueva):
        return (self.venv / "bin/python").exists() and requisitos(nueva) is not None and requisitos(self.portal) == requisitos(nueva)

    def piezas(self, nueva):
        """noVNC y, si la versión pide otras bibliotecas, un entorno de Python nuevo. El que está en uso no se toca. Devuelve su carpeta o None."""
        venv = None if self.mismas_bibliotecas(nueva) else self.obra / "venv"
        if not (nueva / "web/novnc/core/rfb.js").is_file() and (self.portal / "web/novnc/core/rfb.js").is_file() and novnc(self.portal) == novnc(nueva):
            shutil.copytree(self.portal / "web/novnc", nueva / "web/novnc", dirs_exist_ok=True)
        if venv:
            di("Descargando las bibliotecas que pide la versión nueva…")
        r = orden("bash", str(nueva / "instalar.sh"), "--preparar" if venv else "--solo-novnc", plazo=1200, entorno={**os.environ, "PUPITRE": str(self.raiz), "VENV": str(venv or self.venv)})
        if r.returncode:
            raise Alto("No se han podido descargar las piezas de la versión nueva. ¿Tiene internet el servidor? No se ha cambiado nada.\n" + cola(r.stdout + r.stderr))
        return venv

    def ensayar(self, nueva, venv):
        """La versión nueva abre una copia de la base y prepara la página principal, sin tocar libvirt ni los datos de verdad."""
        if not self.base.exists():
            return
        di("Ensayando con una copia de tus datos…")
        d = self.obra / "ensayo"
        d.mkdir(mode=0o700)
        copiar_base(self.base, d / "portal.db")
        r = orden(str((venv or self.venv) / "bin/python"), "-m", "vdi.actualizar", "--ensayo", str(d), plazo=300, donde=nueva,
                  entorno={**os.environ, **self.entorno, "VDI_DATOS": str(d), "PYTHONDONTWRITEBYTECODE": "1"})
        shutil.rmtree(d, ignore_errors=True)
        if r.returncode:
            (self.versiones / "ultimo-fallo.txt").write_text(f"{fecha(time.time())}. Ensayo de la {version_de(nueva)[0]}.\n\n{r.stdout}{r.stderr}", "utf-8")
            raise Alto(f"La versión nueva no funciona con tus datos: ha fallado el ensayo. No se ha cambiado nada y el portal sigue como estaba.\n{cola(r.stdout + r.stderr, 1)}\nEl resto está en {self.versiones / 'ultimo-fallo.txt'}")

    # El cambio
    def cambiar(self, nueva, venv, de, a, base=None, unidad=None):
        """Pone «nueva». venv, base y unidad (texto del servicio): None si vale lo que hay. Devuelve si ha salido bien."""
        antes, estaba, activo = self.en_marcha(), self.contesta(), self.situacion()[0] > 0
        previo = self.unidad.read_text("utf-8") if self.unidad.exists() else None
        guarda = self.versiones / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^A-Za-z0-9.]+', '-', de)}"
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):       # dejarlo a mitad sería dejar el portal parado
            signal.signal(s, signal.SIG_IGN)
        di("Parando el portal. Los escritorios siguen en marcha…")
        parado = time.monotonic()
        self.sc("stop", self.servicio)
        try:
            if self.situacion()[0]:
                raise Alto("El portal no se ha dejado parar. No se ha cambiado nada.")
            guarda.mkdir(mode=0o700)
            if self.base.exists():
                copiar_base(self.base, guarda / "portal.db")
                if base:            # con el portal ya parado: desde la pregunta ha podido cambiar algo
                    casar(base, guarda / "portal.db", self.obra / "portal.db")
                    base = self.obra / "portal.db"
            if (self.datos / "secretos.json").exists():
                shutil.copy2(self.datos / "secretos.json", guarda / "secretos.json")
            if previo is not None:
                (guarda / "servicio").write_text(previo, "utf-8")
            escribir(guarda / "ficha.json", {"version": de, "esquema": version_de(self.portal)[1], "hasta": time.time()})
            # Desde aquí hay algo que deshacer. Las carpetas se reconocen por su número de inodo, que no cambia al moverlas.
            m = {"de": de, "a": a, "guarda": guarda.name, "cuando": time.time(), "portal": self.portal.lstat().st_ino, "venv": self.venv.lstat().st_ino if venv else None}
            escribir(self.versiones / ".en-curso.json", m)
        except BaseException:
            shutil.rmtree(guarda, ignore_errors=True)
            if activo:
                self.sc("start", self.servicio)
            raise
        try:
            if base:
                self.poner_base(base)
            canjear(nueva, self.portal)
            nueva.rename(guarda / "portal")
            if venv:
                canjear(venv, self.venv)
                venv.rename(guarda / "venv")
            if unidad:
                self.unidad.write_text(unidad, "utf-8")
                self.sc("daemon-reload")
            else:
                r = orden("bash", str(self.portal / "instalar.sh"), "--configurar", entorno={**os.environ, "PUPITRE": str(self.raiz), "SERVICIO": self.servicio, "UNIDADES": str(self.unidad.parent)})
                if r.returncode:
                    raise NoVa("No se ha podido preparar el servicio. " + cola(r.stderr, 3))
            di("Arrancando y comprobando…")
            self.sc("start", self.servicio)
            self.comprobar(a, estaba, antes)
        except BaseException as err:
            motivo = str(err) if isinstance(err, NoVa) else f"Ha fallado el cambio de versión ({type(err).__name__})."
            registro = orden("journalctl", "--user", "-u", self.servicio, "-n", "60", "--no-pager", "-o", "cat", plazo=30).stdout
            (self.versiones / "ultimo-fallo.txt").write_text(f"{fecha(time.time())}. De {de} a {a}. {motivo}\n{'' if isinstance(err, NoVa) else err}\n\n{registro}", "utf-8")
            di(f"ALGO NO VA. {motivo}\nVolviendo a la {de}…")
            bien = self.deshacer(m)
            self.historial(de, a, False, motivo)
            if not bien:
                raise Alto(f"Se ha puesto otra vez la {de} con sus datos, pero el portal no contesta. Mira: journalctl --user -u {self.servicio}") from err
            di(f"El portal funciona otra vez con la {de} y los datos de antes. Ha estado parado {time.monotonic() - parado:.0f} segundos.\nLos detalles del fallo están en {self.versiones / 'ultimo-fallo.txt'}")
            return False
        (self.versiones / ".en-curso.json").unlink()
        self.historial(de, a, True, "")
        shutil.rmtree(self.obra, ignore_errors=True)
        for d in self.guardadas()[CONSERVAR:]:
            shutil.rmtree(d, ignore_errors=True)
        sigue = f" {len(antes)} {'escritorio sigue' if len(antes) == 1 else 'escritorios siguen'} en marcha." if antes else ""
        di(f"Hecho: Pupitre {a}.{sigue}\nSi algo no te convence: bash {self.portal / 'actualizar.sh'} --volver")
        return True

    def poner_base(self, copia):
        """Cambia la base de datos de golpe. Los restos de la otra (-wal, -shm) se quitan antes: SQLite los aplicaría encima."""
        tmp = self.datos / ".portal.db.vuelve"
        tmp.unlink(missing_ok=True)
        shutil.copyfile(copia, tmp)
        os.chmod(tmp, 0o600)
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        for x in ("-wal", "-shm"):
            self.base.with_name("portal.db" + x).unlink(missing_ok=True)
        os.replace(tmp, self.base)

    def deshacer(self, m, tarde=False):
        """Devuelve a su sitio lo que haya llegado a cambiar. Se puede repetir: si se va la luz aquí, la próxima vez se termina.
        tarde: ha podido haber gente trabajando desde entonces, y la base de antes se casa con los discos de ahora."""
        guarda = self.versiones / m["guarda"]
        base = guarda / "portal.db"
        self.sc("stop", self.servicio)
        if tarde and base.exists() and self.numero() >= consulta(base, "PRAGMA user_version")[0]["user_version"]:
            self.obra.mkdir(mode=0o700, exist_ok=True)
            try:
                casar(base, self.base, self.obra / "portal.db")
            except Alto:
                self.sc("start", self.servicio)
                raise
            base = self.obra / "portal.db"
        for sitio, n in ((self.portal, "portal"), (self.venv, "venv")):
            if m[n] and sitio.lstat().st_ino != m[n]:
                canjear(next(d for d in (guarda / n, self.obra / n) if d.exists() and d.lstat().st_ino == m[n]), sitio)
        if (guarda / "servicio").exists():
            self.unidad.write_text((guarda / "servicio").read_text("utf-8"), "utf-8")
            self.sc("daemon-reload")
        if base.exists():
            self.poner_base(base)
        if (guarda / "secretos.json").exists():
            shutil.copy2(guarda / "secretos.json", self.datos / "secretos.json")
        self.sc("start", self.servicio)
        fin, bien = time.monotonic() + 60, False
        while not bien and time.monotonic() < fin:
            time.sleep(0.5)
            bien = bool(self.contesta())
        (self.versiones / ".en-curso.json").unlink(missing_ok=True)
        shutil.rmtree(self.obra, ignore_errors=True)
        if bien:
            shutil.rmtree(guarda, ignore_errors=True)
        return bien

    def comprobar(self, version, estaba, antes):
        """Lanza NoVa si el portal no contesta, se cae, no está como estaba o ha perdido algún escritorio."""
        fin, desde, visto, habla = time.monotonic() + 90, None, 0, version != SIN_NUMERO        # las de antes no apuntan su estado: basta con que contesten
        while True:
            time.sleep(0.5)
            pid, activo, sub = self.situacion()
            if activo == "failed" or sub == "auto-restart" or visto and pid != visto:
                raise NoVa("La versión nueva se cierra sola al arrancar.")
            visto = pid or visto
            e = self.estado(pid) if habla else {"listo": True, "version": version}
            if e and e.get("fallo"):
                raise NoVa("La versión nueva arranca, pero no puede enseñar su página principal.")
            d = self.contesta() if e and e.get("listo") and e.get("version") == version else None
            if d:
                desde = desde or time.monotonic()
                if time.monotonic() - desde >= self.calma:
                    break
            elif desde:
                raise NoVa("La versión nueva ha dejado de contestar.")
            elif time.monotonic() > fin:
                raise NoVa("La versión nueva no contesta.")
        if estaba and d["configurado"] != estaba["configurado"]:
            raise NoVa("La versión nueva no encuentra las cuentas.")
        vivos = self.encendidos()
        perdidos = [x for u, x in antes.items() if u not in vivos and not self.a_proposito(*x)]
        if perdidos:
            raise NoVa(f"{'Se ha parado un escritorio que estaba' if len(perdidos) == 1 else f'Se han parado {len(perdidos)} escritorios que estaban'} en marcha.")
        if any(u in vivos and consulta(self.base, "SELECT 1 FROM escritorios WHERE id=? AND estado='error'", i) for u, (i, _) in antes.items()):
            raise NoVa("La versión nueva no reconoce los escritorios que estaban en marcha.")

    def a_proposito(self, i, nombre):
        """¿Lo ha parado alguien mientras se comprobaba? Entonces no es culpa de la versión."""
        e = consulta(self.base, "SELECT aviso FROM escritorios WHERE id=?", i)
        return not e or bool(e[0]["aviso"]) or bool(consulta(self.base, "SELECT 1 FROM registro WHERE cuando>? AND instr(que,?)", time.time() - 180, f"«{nombre}»"))

    def historial(self, de, a, bien, motivo):
        h = leer(self.versiones / "historial.json", [])
        escribir(self.versiones / "historial.json", [*h, {"cuando": time.time(), "de": de, "a": a, "bien": bien, "motivo": motivo}][-30:])

    def guardadas(self):
        return sorted((d for d in self.versiones.glob("[!.]*") if leer(d / "ficha.json") and (d / "portal/vdi/__main__.py").is_file()), reverse=True)

    # Lo que se pide
    def terminar_lo_de_antes(self):
        """Un corte de luz a mitad de otra actualización."""
        m = leer(self.versiones / ".en-curso.json")
        if not m:
            return
        pid = self.situacion()[0]
        e = pid and self.estado(pid)
        if e and e.get("listo") and e.get("version") == m["a"] and self.portal.lstat().st_ino != m["portal"] and self.contesta():
            di(f"La actualización anterior se cortó al final, pero la {m['a']} funciona. Se queda puesta.")
            (self.versiones / ".en-curso.json").unlink()
            return self.historial(m["de"], m["a"], True, "")
        di(f"La actualización de la {m['de']} a la {m['a']} se quedó a medias el {fecha(m['cuando'])}. Hay que volver a la {m['de']} y a los datos de ese momento.")
        tarde = time.time() - m["cuando"] > 1800       # puede haber trabajo hecho desde entonces
        if tarde and not self.perder:
            if self.si:
                raise Alto(f"{PIERDE} Para aceptarlo, añade --perder-lo-nuevo.")
            self.pregunta(PIERDE)
        bien = self.deshacer(m, tarde)
        self.historial(m["de"], m["a"], False, "Se cortó a la mitad.")
        if not bien:
            raise Alto(f"Se ha puesto otra vez la {m['de']}, pero el portal no contesta. Mira: journalctl --user -u {self.servicio}")
        self.leer_entorno()

    def actualizar(self, origen):
        if origen.resolve() == self.portal.resolve():
            raise Alto("Di dónde está la versión nueva: bash actualizar.sh <carpeta o archivo>")
        nueva = self.traer(origen)
        de, a = self.revisar(nueva)
        self.cabe(nueva, not self.mismas_bibliotecas(nueva))
        self.sin_molestar()
        self.pregunta(f"Se va a pasar de la {de} a la {a}. El portal estará parado unos segundos y los escritorios no se apagan.")
        venv = self.piezas(nueva)
        self.ensayar(nueva, venv)
        return self.cambiar(nueva, venv, de, a)

    def volver(self):
        g = self.guardadas()
        if not g:
            raise Alto("No hay ninguna versión guardada a la que volver.")
        d, de = g[0], version_de(self.portal)[0]
        f = leer(d / "ficha.json")
        a, vieja = f["version"], self.numero() > f["esquema"]           # si entiende los datos de ahora, no hace falta perder nada
        di(f"Instalada: {de}. Se volvería a la {a}, que estuvo puesta hasta el {fecha(f['hasta'])}.")
        self.cabe(d / "portal", False)
        if vieja:
            self.obra.mkdir(mode=0o700, exist_ok=True)
            x = casar(d / "portal.db", self.base, self.obra / "portal.db")
            di(f"OJO: la {a} no entiende los datos de ahora. {PIERDE}")
            if x["nuevos"]:
                di(f"Creados después, dejan de verse: {', '.join(x['nuevos'])}. Sus discos no se borran y quedan en «Discos sueltos». Páralos antes: el portal ya no podrá.")
            if x["sin_disco"]:
                di(f"Borrados del todo después, vuelven a la lista pero ya no tienen disco: {', '.join(x['sin_disco'])}.")
            di(f"Una copia de los datos de ahora queda en {self.versiones}. Volver a actualizar no los recupera solos.")
            if self.si and not self.perder:
                raise Alto("Para aceptarlo sin preguntar, añade --perder-lo-nuevo. No se ha cambiado nada.")
        else:
            di("Se conservan las cuentas, los escritorios y los ajustes de ahora.")
        self.sin_molestar()
        self.pregunta("¿Volver?")
        shutil.rmtree(self.obra, ignore_errors=True)
        self.obra.mkdir(mode=0o700)
        nueva, venv = self.obra / "portal", None
        shutil.copytree(d / "portal", nueva, symlinks=True)             # la guardada no se toca hasta que haya salido bien
        if not self.mismas_bibliotecas(nueva):
            if suyo := next((x / "venv" for x in g if (x / "venv/bin/python").exists() and requisitos(x / "portal") == requisitos(nueva)), None):
                venv = self.obra / "venv"
                shutil.copytree(suyo, venv, symlinks=True)
            else:
                venv = self.piezas(nueva)
        unidad = (d / "servicio").read_text("utf-8") if (d / "servicio").is_file() else None
        if not self.cambiar(nueva, venv, de, a, d / "portal.db" if vieja else None, unidad):
            return False
        shutil.rmtree(d, ignore_errors=True)
        return True

    def lista(self):
        di(f"Instalada: {version_de(self.portal)[0]}")
        for f in (leer(d / "ficha.json") for d in self.guardadas()):
            di(f"Guardada:  {f['version']}, puesta hasta el {fecha(f['hasta'])}")
        for h in leer(self.versiones / "historial.json", [])[-5:]:
            di(f"{fecha(h['cuando'])}: de la {h['de']} a la {h['a']}, " + ("bien." if h["bien"] else "se volvió atrás. " + h["motivo"]))


def ensayo(carpeta):
    """Lo ejecuta la versión nueva, con su entorno, en una carpeta que solo tiene una copia de la base."""
    import asyncio
    from vdi import web
    from vdi.motor import Motor

    async def probar():
        p = web.montar(carpeta, Motor(os.environ.get("VDI_PREFIJO", "vdi")), ram_max=int(os.environ.get("VDI_RAM_MAX", "16384")))[web.PORTAL]
        if p.a.uno("PRAGMA integrity_check")["integrity_check"] != "ok" or p.a.uno("PRAGMA foreign_key_check"):
            raise RuntimeError("la base de datos no queda coherente")
        await p.por_nombre["cuidado"].salud()
    asyncio.run(probar())


def main(args):
    x, sueltos, marcas, args = {"--carpeta": os.environ.get("PUPITRE") or str(pathlib.Path.home() / "vdi"), "--servicio": os.environ.get("SERVICIO") or "vdi-portal"}, [], set(), list(args)
    while args:
        k = args.pop(0)
        if k == "--ensayo" and args:
            return ensayo(args[0])
        if k in x and args:
            x[k] = args.pop(0)
        elif k in ("--si", "--con-gente", "--perder-lo-nuevo", "--volver", "--lista"):
            marcas.add(k)
        elif k.startswith("-") or sueltos:
            raise Alto(AYUDA)
        else:
            sueltos.append(k)
    if os.geteuid() == 0:
        raise Alto("No lo ejecutes como root: usa la cuenta que instaló Pupitre.")
    raiz = pathlib.Path(x["--carpeta"]).expanduser().resolve()
    if not (raiz / "portal").is_dir() or (raiz / "portal").is_symlink() or not re.fullmatch(r"[\w.@-]{1,60}", x["--servicio"]):
        raise Alto(f"En {raiz} no hay un Pupitre instalado. Para la primera vez, usa instalar.sh.")
    c = Cambio(raiz, x["--servicio"], "--si" in marcas, "--con-gente" in marcas, "--perder-lo-nuevo" in marcas)
    if "--lista" in marcas:
        return c.lista()
    c.versiones.mkdir(mode=0o700, exist_ok=True)
    with open(c.versiones / ".cerrojo", "w") as llave:
        try:
            fcntl.flock(llave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Alto("Ya hay otra actualización en marcha.") from None
        c.terminar_lo_de_antes()
        origen = pathlib.Path(sueltos[0]).expanduser() if sueltos else pathlib.Path(__file__).resolve().parents[1]
        try:
            return 0 if (c.volver() if "--volver" in marcas else c.actualizar(origen)) else 1
        finally:
            if not (c.versiones / ".en-curso.json").exists():
                shutil.rmtree(c.obra, ignore_errors=True)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main(sys.argv[1:]))
    except Alto as err:
        sys.exit(str(err))
    except KeyboardInterrupt:
        sys.exit("\nNo se ha cambiado nada.")
