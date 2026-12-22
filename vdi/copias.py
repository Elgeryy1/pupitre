"""Copias de seguridad del portal: base de datos, ajustes, plantillas, escritorios y puntos, en una carpeta del servidor.

Cada copia es una carpeta «copia-AAAAMMDD-HHMMSS» con «manifiesto.json». Se prepara con otro nombre y solo lo recibe cuando está entera y
releída, así que una copia a medias nunca parece buena. Coherencia de los discos:
- Parado: se lee tal cual. Si su sello cambia mientras tanto (alguien lo ha encendido), esa lectura se tira y se repite.
- En marcha: libvirt hace una copia del instante (virDomainBackupBegin), con los archivos del invitado congelados si responde.
- Lo que no se pueda copiar bien no se copia: queda en «saltados», con el motivo, y la copia se enseña como incompleta.
Lo que no ha cambiado desde la copia anterior se enlaza en vez de copiarse.

En el servidor, con el portal parado:  python -m vdi.copias listar|comprobar|restaurar …"""
import asyncio, contextlib, datetime, fcntl, hashlib, json, logging, os, pathlib, re, shutil, sqlite3, sys, tarfile, threading, time, uuid
from compression import zstd
from aiohttp import web
from . import sitios
from .almacen import Problema
from .plazos import Plazo
from .motor import CARPETA as ESCRITORIOS

log = logging.getLogger("vdi")
GIB, NOMBRE = 2**30, re.compile(r"copia-\d{8}-\d{6}")
VOLUMEN = re.compile(r"[a-z0-9][A-Za-z0-9._-]{1,120}")
MARCA = ".copias-de-pupitre"
FUERA = ("portal.db", "portal.db-wal", "portal.db-shm", "codigo-instalacion", "capturas", ".en-uso", ".estado.json", "videos")          # videos: las pantallas grabadas en los exámenes
OCUPADO = ("creando", "restaurando", "borrando", "guardando", "copiando", "desechando")
MARGEN = 5 * GIB


def meter(t, ruta, nombre):
    """Como tar.add, pero si alguien borra algo mientras se copia, se sigue con lo demás. Ni enlaces ni archivos especiales."""
    try:
        i = t.gettarinfo(ruta, nombre)
        if i.isdir():
            t.addfile(i)
            for x in sorted(ruta.iterdir()):
                meter(t, x, f"{nombre}/{x.name}")
        elif i.isfile():
            with open(ruta, "rb") as f:
                t.addfile(t.gettarinfo(arcname=nombre, fileobj=f), f)
    except FileNotFoundError:
        pass


class Parada(Exception):
    pass


class Danada(Problema):
    pass


def apuntados(db, prefijo, salvo=("registro",)):
    """Todo disco nombrado en cualquier tabla, sea de la parte que sea: así no hace falta conocerlas."""
    patron, res = re.compile(re.escape(prefijo) + r"-[\w.-]+"), set()
    for tabla, col in columnas(db, salvo):
        for (v,) in db.execute(f"SELECT \"{col}\" FROM \"{tabla}\" WHERE typeof(\"{col}\")='text' AND instr(\"{col}\",?)>0", (prefijo + "-",)).fetchall():
            res.update(patron.findall(v))
    return res


def columnas(db, salvo=()):
    for (tabla,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if tabla not in salvo and not tabla.startswith("sqlite_"):
            for c in db.execute(f'PRAGMA table_info("{tabla}")').fetchall():
                yield tabla, c[1]


# Archivos comprimidos, con la huella del contenido y la del propio archivo
class Escribe:
    def __init__(self, ruta):
        self.f, self.h, self.n = open(ruta, "xb", opener=lambda p, fl: os.open(p, fl, 0o600)), hashlib.sha256(), 0
        self.dentro, self.largo = hashlib.sha256(), 0
        self.z = zstd.ZstdFile(self, "wb", options={zstd.CompressionParameter.compression_level: 3, zstd.CompressionParameter.nb_workers: 4})

    def write(self, dato):          # lo llama ZstdFile con lo ya comprimido
        self.h.update(dato)
        self.n += len(dato)
        return self.f.write(dato)

    def poner(self, dato):
        self.dentro.update(dato)
        self.largo += len(dato)
        self.z.write(dato)

    def cerrar(self):
        self.z.close()
        self.f.flush()
        os.fsync(self.f.fileno())
        # Se suelta de la memoria para que la comprobación lo lea del disco de verdad.
        os.posix_fadvise(self.f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        self.f.close()
        return {"bytes": self.n, "sha256": self.h.hexdigest(), "largo": self.largo, "sha256_dentro": self.dentro.hexdigest()}

    def __enter__(self): return self

    def __exit__(self, *_):
        if not self.f.closed:           # se ha dejado a medias: lo que quede por comprimir ya no se escribe
            self.write = len
            self.z.close()
            self.f.close()


def leer(ruta, ficha, parar=lambda: False):
    """Contenido descomprimido, trozo a trozo. Al final comprueba la huella: quien lo use no debe dar nada por bueno hasta agotarlo."""
    h, n = hashlib.sha256(), 0
    with zstd.open(ruta, "rb") as z:
        while dato := z.read(262120):
            if parar():
                raise Parada()
            h.update(dato)
            n += len(dato)
            yield dato
    if n != ficha["largo"] or h.hexdigest() != ficha["sha256_dentro"]:
        raise Problema(f"El archivo {ruta.name} de la copia está dañado.", 409)


def huella_archivo(ruta, avance=lambda n: None, parar=lambda: False):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        while dato := f.read(2**20):
            if parar():
                raise Parada()
            h.update(dato)
            avance(len(dato))
    return h.hexdigest()


def sano(ruta, ficha, parar):
    try:
        return huella_archivo(ruta, parar=parar) == ficha["sha256"]
    except OSError:
        return False


def firma(m):
    return hashlib.sha256(json.dumps({k: v for k, v in m.items() if k != "firma"}, sort_keys=True).encode()).hexdigest()


def manifiesto(carpeta):
    try:
        m = json.loads((carpeta / "manifiesto.json").read_text("utf-8"))
        if m["formato"] != 1 or m["firma"] != firma(m) or not all(VOLUMEN.fullmatch(d["volumen"]) and (carpeta / d["archivo"]).parent == carpeta for d in m["discos"]):
            raise ValueError
        return m
    except (OSError, ValueError, KeyError, TypeError):
        raise Problema(f"La copia {carpeta.name} está dañada: no se entiende su manifiesto.", 409)


def comprobar(carpeta, avance=lambda n: None, parar=lambda: False, solo=None):
    """Relee la copia y compara huellas. Devuelve los archivos que están mal."""
    m, mal = manifiesto(carpeta), []
    for f in [m["base"], m["datos"], *m["discos"]]:
        if solo is None or f["archivo"] in solo:
            try:
                bien = huella_archivo(carpeta / f["archivo"], avance, parar) == f["sha256"]
            except OSError:
                bien = False
            if not bien:
                mal.append(f["archivo"])
    return mal


def todas(carpeta):
    return sorted((d for d in carpeta.iterdir() if NOMBRE.fullmatch(d.name) and d.is_dir()), reverse=True) if carpeta.is_dir() else []


def tamano(carpeta, m):
    """(lo que hay dentro, lo que se recuperaría al borrarla): lo enlazado con otras copias no se recupera."""
    total = propio = 0
    for f in [m["base"], m["datos"], *m["discos"]]:
        with contextlib.suppress(OSError):
            s = (carpeta / f["archivo"]).stat()
            total += s.st_size
            propio += s.st_size if s.st_nlink == 1 else 0
    return total, propio


class Copias:
    """La parte del portal: hacerlas, programarlas y recuperar escritorios sueltos."""
    def __init__(self, parte):
        self.parte, self.s, self.a, self.m, self.datos = parte, parte.s, parte.a, parte.m, parte.p.datos
        self.trabajo, self.tarea, self.corte = None, None, threading.Event()
        self.plazo = Plazo("La carpeta de copias no contesta. Comprueba que el NAS está encendido y conectado a la red.")

    def rutas(self):
        from .web import en_persona
        c = "/api/copias/{copia}"
        return [("GET", "/api/copias", "admin", self.ver), ("POST", "/api/copias", "admin", self.pedir), ("POST", "/api/copias/parar", "admin", self.parar),
                ("POST", "/api/copias/ajustes", "admin", en_persona(self.ajustar)), ("POST", "/api/copias/mirar", "admin", self.mirar), ("POST", "/api/copias/orden", "admin", self.orden), ("GET", "/api/copias/discos", "admin", self.discos), ("POST", c + "/comprobar", "admin", self.pedir_comprobar),
                ("POST", c + "/recuperar", "admin", en_persona(self.recuperar)), ("DELETE", c, "admin", self.borrar)]

    # Ajustes
    def ajustes(self):
        return {"carpeta": "", "activa": False, "cada": "dia", "dia": 0, "hora": "03:00", "conservar": 7, **self.a.ajuste("copias", {})}

    def por_defecto(self):
        d = self.datos.resolve()
        return pathlib.Path(os.environ.get("VDI_COPIAS") or (d.parent / "copias" if d.name == "datos" else d.with_name(d.name + "-copias")))

    def carpeta(self):
        propia = self.ajustes()["carpeta"]
        if not propia:
            c = self.por_defecto()
            c.mkdir(mode=0o700, parents=True, exist_ok=True)
            return c
        c = pathlib.Path(propia)
        self.plazo(lambda: self.reconocer(c))
        return c

    def reconocer(self, c):
        """Sin montar, la carpeta de un NAS o de un disco externo es una carpeta vacía de este disco. Por eso lleva dentro una señal, y se recuerda si estaba en otro equipo."""
        aj, aqui = self.ajustes(), None
        with contextlib.suppress(OSError):
            aqui = (c / MARCA).read_text("utf-8")
        if aqui is None or aj.get("senal") and aj["senal"] not in aqui or aj.get("red") and sitios.montaje(c.resolve())[2] not in sitios.RED:
            raise Problema("La carpeta de copias no está conectada. Comprueba que el NAS o el disco externo está encendido y conectado. No se ha copiado nada en el disco del servidor.", 409)

    def sitio(self):
        """Dónde están las copias respecto a los escritorios."""
        return sitios.sitio(self.carpeta(), ESCRITORIOS)

    def atrasada(self):
        aj, u = self.ajustes(), self.a.ajuste("copias_ultima")
        return aj["activa"] and time.time() - (u["cuando"] if u else aj.get("desde", 0)) > (2 if aj["cada"] == "dia" else 9) * 86400

    def resumen(self):
        """Para el aviso del panel. Se pide en cada refresco: solo la base de datos."""
        aj, u = self.ajustes(), self.a.ajuste("copias_ultima")
        aviso = ""
        if u and not u["ok"]:
            aviso = "La última copia de seguridad ha fallado: " + u["texto"]
        elif self.atrasada():
            aviso = "Hace días que no se completa ninguna copia de seguridad."
        return {"aviso": aviso, "trabajando": bool(self.trabajo)}

    async def ajustar(self, r):
        """Cuándo y dónde se hacen las copias: activa, cada (dia o semana), dia (0 es lunes), hora, conservar, carpeta. estrenar: vuelve a probar la carpeta de siempre."""
        from .web import cuerpo
        d, aj = await cuerpo(r), self.ajustes()
        if type(d.get("activa")) is not bool or d.get("cada") not in ("dia", "semana") or type(d.get("dia")) is not int or not 0 <= d["dia"] <= 6:
            raise Problema("Revisa cuándo se hacen las copias.")
        if not isinstance(d.get("hora"), str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", d["hora"]):
            raise Problema("Escribe la hora como 03:00.")
        if type(d.get("conservar")) is not int or not 1 <= d["conservar"] <= 60:
            raise Problema("Se pueden conservar entre 1 y 60 copias.")
        ruta = d.get("carpeta", "")
        if not isinstance(ruta, str) or len(ruta) > 300 or not ruta.isprintable():
            raise Problema("Revisa la carpeta.")
        ruta = ruta.strip()
        if ruta == aj["carpeta"] and d.get("estrenar") is not True:       # cambiar la hora con el NAS apagado no debe dar por buena la carpeta vacía que queda debajo
            senal, red = aj.get("senal"), aj.get("red")
        elif ruta:
            ruta, senal, red = await asyncio.to_thread(self.estrenar, ruta)
        else:
            senal = red = None
        # «desde» evita que, al activarlo, se haga en el acto la copia de una hora que ya ha pasado.
        self.a.ajustar("copias", {**aj, **{k: d[k] for k in ("activa", "cada", "dia", "hora", "conservar")}, "carpeta": ruta, "senal": senal, "red": red, "desde": time.time()})
        if (vigia := self.parte.p.por_nombre.get("cuidado")):
            vigia.vigia.hora_lentas = 0
        self.parte.p.anotar(r, "Cambia los ajustes de las copias de seguridad")
        return web.json_response({"ok": True})

    def propia(self, ruta):
        c = pathlib.Path(ruta)
        if not c.is_absolute() or not c.is_dir():
            raise Problema("Esa carpeta no existe en el servidor. Créala antes y escribe la ruta completa.")
        c = c.resolve()
        aqui = pathlib.Path(__file__).resolve().parents[1]
        for mala in (self.datos.resolve(), aqui):
            if c == mala or mala in c.parents or c in mala.parents:
                raise Problema("Elige una carpeta aparte, que no contenga al propio portal.")
        return c

    def estrenar(self, ruta):
        """Prueba la carpeta y le pone la señal. Si ya la tiene (es la de siempre, o la de otro servidor que se está rehaciendo), se respeta."""
        c = self.plazo(lambda: self.propia(ruta))
        x = self.plazo(lambda: sitios.mirar(c, ESCRITORIOS))
        if x["donde"] == "memoria":
            raise Problema("Esa carpeta está en la memoria del servidor y se borra al apagarlo. Elige otra.")

        def poner():
            with contextlib.suppress(OSError):
                if m := re.search(r"Señal: ([0-9a-f]{32})", (c / MARCA).read_text("utf-8")):
                    return m[1]
            senal = uuid.uuid4().hex
            (c / MARCA).write_text(f"Pupitre guarda aquí sus copias de seguridad. No borres este archivo.\nSeñal: {senal}\n", "utf-8")
            return senal
        try:
            if not x["escribe"]:
                raise OSError
            return str(c), self.plazo(poner), x["donde"] == "red"
        except OSError:
            raise Problema("El portal no puede escribir en esa carpeta. Revisa sus permisos.") from None

    # Asistente para guardarlas en otro equipo
    async def mirar(self, r):
        """Prueba una carpeta para las copias: si está en otro equipo o disco, si se puede escribir y cuántas caben. No cambia nada."""
        from .web import cuerpo
        ruta = (await cuerpo(r)).get("carpeta")
        if not isinstance(ruta, str) or not ruta.strip() or len(ruta) > 300 or not ruta.isprintable():
            raise Problema("Escribe la carpeta.")

        def ver():
            c = self.plazo(lambda: self.propia(ruta.strip()))
            return {**self.plazo(lambda: sitios.mirar(c, ESCRITORIOS)), "carpeta": str(c), "ocupa": self.ocupa(), "conservar": self.ajustes()["conservar"]}
        x = await asyncio.to_thread(ver)
        del x["huella"]
        return web.json_response({**x, "vale": x["escribe"] and x["donde"] != "memoria" and x["libre"] > x["ocupa"] + 2 * GIB})

    def ocupa(self):
        """Lo que ocuparía una copia entera: como la última, o lo que ocupan ahora los discos que irían en ella."""
        u = self.a.ajuste("copias_ultima")
        with contextlib.suppress(Problema, OSError, KeyError):
            if u and u["ok"]:
                d = self.carpeta() / u["copia"]
                return tamano(d, manifiesto(d))[0]
        return sum(x["ocupado"] for n, x in self.m.volumenes().items() if n.startswith((self.m.prefijo + "-", "base-")) and "-medio-" not in n)

    async def orden(self, r):
        """Órdenes para conectar un NAS o un disco externo: tipo (smb, nfs o disco), equipo y compartida, o disco. El portal no las ejecuta."""
        from .web import cuerpo
        x = await asyncio.to_thread(sitios.ordenes, await cuerpo(r), os.getuid(), os.getgid())
        del x["linea"]
        return web.json_response(x)

    async def discos(self, r):
        """Discos conectados al servidor, con formato y sin usar, que valen para las copias."""
        return web.json_response(await asyncio.to_thread(sitios.externos))

    # Vida
    async def abrir(self):
        def limpiar():
            cortada = False
            with contextlib.suppress(Problema, OSError):
                for d in self.carpeta().glob(".copia-*.a-medias"):
                    shutil.rmtree(d, ignore_errors=True)
                    cortada = True
            if cortada:
                self.apuntar_fallo("Se cortó al cerrarse el portal.")
            if self.a.uno("SELECT 1 FROM sobrantes WHERE volumen LIKE ?", self.m.prefijo + "-copia-%"):
                self.m.soltar_copias([e["uuid"] for e in self.a.todos("SELECT uuid FROM escritorios")])
        try:
            await asyncio.to_thread(limpiar)
        except Exception:
            log.exception("copias a medias")

    async def cerrar(self):
        self.corte.set()
        if self.tarea:
            await asyncio.wait([self.tarea], timeout=15)

    def a_su_hora(self, ahora=None):
        aj = self.ajustes()
        if not aj["activa"] or self.trabajo:
            return False
        ahora = ahora or datetime.datetime.now()
        h, m = map(int, aj["hora"].split(":"))
        toca = ahora.replace(hour=h, minute=m, second=0, microsecond=0)
        if aj["cada"] == "semana":
            toca -= datetime.timedelta(days=(ahora.weekday() - aj["dia"]) % 7)
        if toca > ahora:
            toca -= datetime.timedelta(days=1 if aj["cada"] == "dia" else 7)
        u, intento = self.a.ajuste("copias_ultima"), self.a.ajuste("copias_intento", 0)
        otra_vez = u and not u["ok"] and u.get("fallos", 9) < 4 and ahora.timestamp() - max(intento, u["cuando"]) > 3600     # tres intentos más, uno por hora
        if toca.timestamp() <= max(aj.get("desde", 0), intento) and not otra_vez:
            return False
        self.empezar("El portal")
        return True

    def lanzar(self, que, corutina, al_fallar=None):
        if self.trabajo:
            corutina.close()
            raise Problema("Ya hay una tarea de copias en marcha. Espera a que termine.", 409)
        self.corte.clear()
        self.trabajo = {"que": que, "texto": "Preparando…", "hecho": 0, "total": 0, "desde": time.time()}

        async def envuelta():
            try:
                await corutina
            except Parada:
                self.a.ajustar("copias_aviso", {"cuando": time.time(), "ok": False, "texto": "Se ha detenido antes de terminar."})
            except Exception as err:
                log.exception(que)
                texto = str(err) if isinstance(err, Problema) else "No queda sitio en el disco de copias." if getattr(err, "errno", 0) == 28 else "Ha fallado. El detalle está en el registro del servicio."
                self.a.ajustar("copias_aviso", {"cuando": time.time(), "ok": False, "texto": texto})
                if al_fallar:
                    al_fallar(texto)
            finally:
                self.trabajo = None
        self.tarea = asyncio.create_task(envuelta())
        return self.tarea

    def sigue(self, n):
        if self.trabajo:
            self.trabajo["hecho"] += n

    # Hacer una copia
    async def pedir(self, r):
        """Empieza una copia de seguridad ahora."""
        from .web import PERSONA
        self.empezar(r[PERSONA]["usuario"])
        self.parte.p.anotar(r, "Pide una copia de seguridad")
        return web.json_response({"ok": True}, status=202)

    def empezar(self, quien):
        t = self.lanzar("Copia de seguridad", self.hacer(quien), self.apuntar_fallo)
        self.a.ajustar("copias_intento", time.time())
        return t

    def apuntar_fallo(self, texto):
        u = self.a.ajuste("copias_ultima")
        self.a.ajustar("copias_ultima", {"cuando": time.time(), "ok": False, "texto": texto, "fallos": 1 if not u or u["ok"] else u.get("fallos", 0) + 1})

    async def parar(self, r):
        """Detiene la copia en marcha."""
        self.corte.set()
        return web.json_response({"ok": True})

    async def hacer(self, quien):
        en_hilo, c = asyncio.to_thread, await asyncio.to_thread(self.carpeta)
        nombre = datetime.datetime.now().strftime("copia-%Y%m%d-%H%M%S")
        obra = c / f".{nombre}.a-medias"
        await en_hilo(obra.mkdir, 0o700)
        try:
            await en_hilo(self.carpeta)             # si se ha desconectado justo ahora, lo recién creado está en el disco local y se quita
            await self._hacer(quien, c, nombre, obra)
        except BaseException:
            await en_hilo(shutil.rmtree, obra, True)
            raise

    async def _hacer(self, quien, c, nombre, obra):
        en_hilo, foto = asyncio.to_thread, obra / "portal.db"
        cuando = time.time()
        await en_hilo(self.fotografiar, foto)
        discos = await en_hilo(self.m.volumenes)
        lista, saltados, es = await en_hilo(self.elegir, foto, discos)
        anterior = await en_hilo(self.reutilizables, c)
        en_marcha = await en_hilo(self.m.discos_en_marcha)

        # ¿Cabe? Se cuenta sin comprimir: mejor negarse que quedarse a medias.
        falta = {v: self.peso(v, discos, en_marcha) for v in lista if (v, discos[v]["sello"]) not in anterior or v in en_marcha}
        libre = (await en_hilo(shutil.disk_usage, c)).free
        if libre < sum(falta.values()) + 2 * GIB:
            raise Problema(f"No cabe: hacen falta unos {sum(falta.values()) // GIB + 2} GB y quedan {libre // GIB} GB en la carpeta de copias.", 409)
        self.trabajo.update(total=sum(falta.values()))

        hechos = []
        for v in lista:
            self.trabajo["texto"] = "Copiando " + self.titulo(v, es)
            res = await self.un_disco(v, es.get(v), obra, anterior, discos)
            (saltados if "motivo" in res else hechos).append({"volumen": v, "nombre": self.titulo(v, es), **res})
        cambios = [(e["volumen_nuevo"], e["generacion_nueva"], e["id"]) for e in es.values() if e.get("volumen_nuevo")]
        m = await en_hilo(self.cerrar_copia, obra, foto, cambios, {
            "formato": 1, "cuando": cuando, "quien": quien, "prefijo": self.m.prefijo, "discos": hechos, "saltados": saltados,
            "escritorios": [{k: e[k] for k in ("id", "nombre", "usuario", "dueno_nombre", "estado")} | {"volumen": e.get("volumen_nuevo") or e["volumen"]} for e in es.values()]})
        self.trabajo.update(texto="Comprobando lo copiado", hecho=0, total=sum(d["bytes"] for d in hechos if d["como"] != "igual"))
        mal = await en_hilo(comprobar, obra, self.sigue, self.corte.is_set, {f["archivo"] for f in (m["base"], m["datos"], *hechos) if f.get("como") != "igual"})
        if mal:
            raise Problema("Lo que se ha escrito no coincide con lo leído. Revisa el disco de la carpeta de copias.", 409)
        await en_hilo(self.estrenar_copia, obra, c / nombre)
        self.a.ajustar("copias_ultima", {"cuando": cuando, "ok": True, "copia": nombre, "saltados": len(saltados), "texto": f"{len(saltados)} discos sin copiar." if saltados else "", "duro": time.time() - cuando})
        await en_hilo(self.podar, c)

    def fotografiar(self, destino):
        os.close(os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with contextlib.closing(sqlite3.connect(self.datos / "portal.db")) as origen, contextlib.closing(sqlite3.connect(destino)) as copia:
            origen.backup(copia)
            copia.execute("PRAGMA journal_mode=DELETE")
            copia.execute("PRAGMA foreign_keys=ON")         # con ellas se van sus plazos y los «ver como»: si quedaran sueltos, la copia no se dejaría restaurar
            copia.execute("DELETE FROM sesiones")
            copia.commit()

    def elegir(self, foto, discos):
        """Qué discos van: los que nombra la base de datos y las bases en las que se apoyan."""
        saltados = []
        with contextlib.closing(sqlite3.connect(foto)) as db:
            db.row_factory = sqlite3.Row
            es = {e["volumen"]: dict(e) for e in db.execute("SELECT e.*, p.usuario, p.nombre dueno_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado NOT IN('creando','borrando')")}
            plantillas = {f[0] for f in db.execute("SELECT volumen FROM plantillas WHERE estado NOT IN('guardando','borrando') AND volumen<>'ninguno'")}
            puntos = {f[0] for f in db.execute("SELECT volumen FROM puntos")}
            nombres = {n for n in apuntados(db, self.m.prefijo, ("registro", "sobrantes")) if n in discos} | plantillas | puntos | set(es)
        for v in sorted(nombres - set(discos)):
            saltados.append({"volumen": v, "nombre": self.titulo(v, es), "motivo": "Su disco no está en el almacén."})
        nombres &= set(discos)
        bases = set()
        for v in nombres:
            while (b := os.path.basename(discos[v]["base"] or "")) in discos and b not in bases:
                bases.add(v := b)
        return sorted(nombres | bases, key=lambda v: (v not in bases, v not in plantillas, v)), saltados, es

    def titulo(self, v, es):
        e = es.get(v)
        if e:
            return f"«{e['nombre']}» de {e['dueno_nombre']}"
        t = self.a.uno("SELECT nombre FROM plantillas WHERE volumen=?", v)
        p = self.a.uno("SELECT p.nombre punto, e.nombre FROM puntos p JOIN escritorios e ON e.id=p.escritorio WHERE p.volumen=?", v)
        return f"la plantilla «{t['nombre']}»" if t else f"el punto «{p['punto']}» de «{p['nombre']}»" if p else v

    def peso(self, v, discos, en_marcha):
        n = discos[v]["ocupado"]
        if v in en_marcha:                  # en marcha sale entero, con lo que pone la plantilla (que va comprimida)
            b = discos[v]["base"]
            vistos = {v}
            while b and (b := os.path.basename(b)) in discos and b not in vistos:
                vistos.add(b)
                n, b = n + 4 * discos[b]["ocupado"], discos[b]["base"]
        return n

    def reutilizables(self, c):
        """{(disco, sello): (archivo, ficha)} de la última copia. El sello cambia con cada escritura o encendido."""
        for d in todas(c)[:1]:
            with contextlib.suppress(Problema):
                return {(x["volumen"], x["sello"]): (d / x["archivo"], x) for x in manifiesto(d)["discos"] if x.get("sello")}
        return {}

    async def un_disco(self, v, e, obra, anterior, discos):
        en_hilo, motivo, actual = asyncio.to_thread, "No se ha dejado copiar.", v
        archivo = obra / (v + ".zst")
        for intento in range(6):
            if self.corte.is_set():
                raise Parada()
            try:
                if e:
                    # Restaurar o volver a un punto cambia el disco: vale el de ahora, y se anota en la base copiada.
                    for _ in range(45):
                        ahora = self.a.escritorio(e["id"])
                        if not ahora or ahora["estado"] not in OCUPADO and e["id"] not in self.s.ocupados:
                            break
                        await asyncio.sleep(2)
                    else:
                        motivo = "Ha estado ocupado todo el rato."
                        break
                    if not ahora:
                        motivo = "Se ha borrado mientras se hacía la copia."
                        break
                    if ahora["volumen"] != actual:
                        actual = ahora["volumen"]
                        e.update(volumen_nuevo=actual, generacion_nueva=ahora["generacion"])
                ficha = await en_hilo(self.m.volumen, actual)
                uso = (await en_hilo(self.m.discos_en_marcha)).get(actual)
                if uso and not uso["lectura"]:
                    return {**await self.en_vivo(actual, uso, obra), "volumen": actual}
                viejo = anterior.get((actual, ficha["sello"]))
                # Antes de enlazarlo se relee: un archivo que se haya estropeado no debe pasar de una copia a la siguiente.
                if viejo and viejo[1]["largo"] == ficha["largo"] and await en_hilo(sano, *viejo, self.corte.is_set):
                    destino = obra / viejo[0].name
                    if not destino.exists():
                        try:
                            await en_hilo(os.link, viejo[0], destino)
                        except OSError:         # carpeta sin enlaces (FAT, algunas de red): se copia el archivo
                            await en_hilo(shutil.copyfile, viejo[0], destino)
                    return {**viejo[1], "volumen": actual, "como": "igual"}
                res = await en_hilo(self.bajar, actual, archivo)
                despues, uso = await en_hilo(self.m.volumen, actual), (await en_hilo(self.m.discos_en_marcha)).get(actual)
                if despues["sello"] == ficha["sello"] and (not uso or uso["lectura"]):
                    return {**res, "volumen": actual, "archivo": archivo.name, "como": "parado", "sello": ficha["sello"], "base": ficha["base"] and os.path.basename(ficha["base"]), "capacidad": ficha["capacidad"]}
                motivo = "Ha cambiado cada vez que se intentaba copiar."
            except (Parada, OSError):
                raise
            except Exception as err:
                log.warning("copia de %s, intento %s: %s", actual, intento + 1, err)
                motivo = str(err) if isinstance(err, Problema) else "No se ha podido leer su disco."
            await en_hilo(archivo.unlink, True)
            await asyncio.sleep(min(intento, 3))
        await en_hilo(archivo.unlink, True)
        return {"motivo": motivo}

    def bajar(self, v, archivo):
        with Escribe(archivo) as f:
            def poner(dato):
                f.poner(dato)
                self.sigue(len(dato))
            self.m.bajar(v, poner, self.cortar)
            return f.cerrar()

    def cortar(self):
        if self.corte.is_set():
            raise Parada()

    async def en_vivo(self, v, uso, obra):
        """Disco de una máquina encendida: una foto entera de ese instante, en un disco temporal del almacén."""
        en_hilo, discos = asyncio.to_thread, await asyncio.to_thread(self.m.volumenes)
        if (await en_hilo(self.m.espacio))["libre"] < self.peso(v, discos, {v}) + MARGEN:
            raise Problema("Está en marcha y no hay sitio en el almacén para su copia temporal.")
        tmp, archivo = f"{self.m.prefijo}-copia-{uuid.uuid4().hex[:10]}.qcow2", obra / (v + ".zst")
        async with self.parte.obra(tmp):
            congelado = await en_hilo(self.m.copia_viva, v, tmp, self.cortar)
            res = await en_hilo(self.bajar, tmp, archivo)
        await self.s.recoger()
        return {**res, "archivo": archivo.name, "como": "en marcha", "congelado": congelado, "sello": None, "base": None, "capacidad": discos[v]["capacidad"]}

    def cerrar_copia(self, obra, foto, cambios, m):
        with contextlib.closing(sqlite3.connect(foto)) as db:
            db.executemany("UPDATE escritorios SET volumen=?, generacion=? WHERE id=?", cambios)
            db.commit()
        with Escribe(obra / "portal.db.zst") as f:
            with open(foto, "rb") as o:
                while dato := o.read(2**20):
                    f.poner(dato)
            m["base"] = {**f.cerrar(), "archivo": "portal.db.zst"}
        foto.unlink()
        with Escribe(obra / "datos.tar.zst") as f:
            class Hacia:
                def write(_, dato):
                    f.poner(bytes(dato))
                    return len(dato)
            with tarfile.open(fileobj=Hacia(), mode="w|") as t:
                for x in sorted(self.datos.iterdir()):
                    if x.name not in FUERA:
                        meter(t, x, x.name)
            m["datos"] = {**f.cerrar(), "archivo": "datos.tar.zst"}
        m["firma"] = firma(m)
        with open(obra / "manifiesto.json", "x", encoding="utf-8", opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
            json.dump(m, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        return m

    def estrenar_copia(self, obra, destino):
        obra.rename(destino)
        for d in (destino, destino.parent):
            fd = os.open(d, os.O_RDONLY)
            try:
                with contextlib.suppress(OSError):          # algunas carpetas de red no lo admiten para carpetas; los archivos ya están escritos
                    os.fsync(fd)
            finally:
                os.close(fd)

    def podar(self, c):
        """Quedan las últimas y, si ninguna de ellas está completa, también la última que lo esté."""
        conservar, completa = self.ajustes()["conservar"], False
        for n, d in enumerate(todas(c)):
            try:
                entera = not manifiesto(d)["saltados"]
            except Problema:
                entera = False
            if n >= conservar and not (entera and not completa):
                self.tirar(d)
            completa = completa or entera

    def tirar(self, d):
        # Primero deja de llamarse copia: borrada a medias no puede parecer una buena.
        fuera = d.with_name(f".{d.name}.a-medias")
        d.rename(fuera)
        shutil.rmtree(fuera, ignore_errors=True)

    # Ver, comprobar y borrar
    async def ver(self, r):
        """Copias guardadas, ajustes y tarea en marcha."""
        def mirar():
            res, c, mal = [], None, ""
            try:
                c = self.carpeta()
                libre = shutil.disk_usage(c).free
            except (Problema, OSError) as err:
                return {"copias": [], "libre": 0, "mal": str(err) if isinstance(err, Problema) else "No se puede usar la carpeta de copias."}
            hechas = self.a.ajuste("copias_comprobadas", {})
            for d in todas(c):
                x = {"id": d.name, "comprobada": hechas.get(d.name)}
                try:
                    m = manifiesto(d)
                    total, propio = tamano(d, m)
                    x.update(cuando=m["cuando"], quien=m["quien"], bytes=total, propios=propio, discos=len(m["discos"]), saltados=m["saltados"],
                             vivos=sum(1 for q in m["discos"] if q["como"] == "en marcha"), sin_congelar=[q["nombre"] for q in m["discos"] if q.get("congelado") is False],
                             escritorios=[e for e in m["escritorios"] if any(q["volumen"] == e["volumen"] for q in m["discos"])] if m["prefijo"] == self.m.prefijo else [])
                except Problema as err:
                    x.update(mal=str(err))
                res.append(x)
            return {"copias": res, "libre": libre, "mal": mal, "ruta": str(c), "sitio": {k: v for k, v in sitios.sitio(c, ESCRITORIOS).items() if k != "huella"}}
        ahora = {e["id"]: e for e in self.a.todos("SELECT e.id, e.estado, p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno")}
        res = await asyncio.to_thread(mirar)
        for c in res["copias"]:
            for e in c.get("escritorios", []):
                x = ahora.get(e["id"], {})
                e.update(ahora=x.get("estado"), categoria=x.get("categoria"))
        return web.json_response({**res, "ajustes": {k: v for k, v in self.ajustes().items() if k not in ("senal", "red")}, "por_defecto": str(self.por_defecto()), "trabajo": self.trabajo, "ultima": self.a.ajuste("copias_ultima"), "aviso": self.a.ajuste("copias_aviso")})

    async def copia(self, r):
        n = r.match_info["copia"]
        c = await asyncio.to_thread(self.carpeta) if NOMBRE.fullmatch(n) else None
        if not c or not (c / n).is_dir():
            raise Problema("Esa copia ya no existe.", 404)
        return c / n

    async def pedir_comprobar(self, r):
        """Relee una copia entera y comprueba que está bien."""
        d = await self.copia(r)

        async def mirar():
            m = await asyncio.to_thread(manifiesto, d)
            self.trabajo.update(texto="Releyendo la copia", total=sum(f["bytes"] for f in (m["base"], m["datos"], *m["discos"])))
            mal = await asyncio.to_thread(comprobar, d, self.sigue, self.corte.is_set)
            hechas = {k: v for k, v in self.a.ajuste("copias_comprobadas", {}).items() if (d.parent / k).is_dir()}
            self.a.ajustar("copias_comprobadas", {**hechas, d.name: {"cuando": time.time(), "mal": len(mal)}})
            self.a.ajustar("copias_aviso", {"cuando": time.time(), "ok": not mal, "texto": f"La copia tiene {len(mal)} archivos dañados. No te fíes de ella y haz otra." if mal else "La copia está bien."})
        self.lanzar("Comprobar copia", mirar())
        return web.json_response({"ok": True}, status=202)

    async def borrar(self, r):
        """Borra una copia de seguridad."""
        d = await self.copia(r)
        if self.trabajo:
            raise Problema("Hay una tarea de copias en marcha. Espera a que termine.", 409)
        await asyncio.to_thread(self.tirar, d)
        self.parte.p.anotar(r, f"Borra la {d.name}")
        return web.json_response({"ok": True})

    # Recuperar un solo escritorio, exista todavía o no
    async def recuperar(self, r):
        """Recupera un escritorio de una copia: escritorio."""
        from .web import PERSONA, cuerpo
        d, i = await self.copia(r), (await cuerpo(r)).get("escritorio")
        m = await asyncio.to_thread(manifiesto, d)
        x = next((e for e in m["escritorios"] if e["id"] == i), None)
        disco = x and next((q for q in m["discos"] if q["volumen"] == x["volumen"]), None)
        if not disco or m["prefijo"] != self.m.prefijo:
            raise Problema("Ese escritorio no está en la copia.", 404)
        e = self.a.escritorio(i)
        if e and e["estado"] == "papelera":
            raise Problema("Ese escritorio está en la papelera. Restáuralo antes desde allí.", 409)
        if e and self.s.libre(i)["estado"] not in ("apagado", "error"):
            raise Problema("Para el escritorio antes de recuperar su copia.", 409)
        if (await asyncio.to_thread(self.m.espacio))["libre"] < 2 * disco["largo"] + MARGEN:
            raise Problema("No queda sitio en el servidor.", 409)
        self.lanzar("Recuperar escritorio", self._recuperar(d, m, x, disco, r[PERSONA]))
        self.parte.p.anotar(r, f"Recupera «{x['nombre']}» de {x['usuario']} desde la {d.name}")
        return web.json_response({"ok": True}, status=202)

    async def _recuperar(self, d, m, x, disco, persona):
        en_hilo = asyncio.to_thread
        foto = self.datos / f".recuperar-{uuid.uuid4().hex}.db"
        self.trabajo.update(texto=f"Recuperando «{x['nombre']}»", total=disco["largo"])
        try:
            await en_hilo(self.sacar_base, d, m, foto)
            with contextlib.closing(sqlite3.connect(foto)) as db:
                db.row_factory = sqlite3.Row
                fila = dict(db.execute("SELECT * FROM escritorios WHERE id=?", (x["id"],)).fetchone())
                plantilla = dict(db.execute("SELECT * FROM plantillas WHERE id=?", (fila["plantilla"],)).fetchone())
        finally:
            foto.unlink(missing_ok=True)
        hay = self.a.uno("SELECT 1 FROM plantillas WHERE id=?", plantilla["id"])
        bases = {v for v in (disco["base"], plantilla["volumen"]) if v} - self.s.en_obra
        async with contextlib.AsyncExitStack() as pila:
            self.s.en_obra |= bases                 # que nadie las recoja mientras tanto
            pila.callback(self.s.en_obra.difference_update, bases)
            # Su base puede haberse borrado ya. Si se trae, queda apuntada para desaparecer cuando no la use nadie.
            for v in dict.fromkeys([disco["base"], None if hay else plantilla["volumen"]]):
                if v and not await en_hilo(self.m.existe_disco, v):
                    b = next((q for q in m["discos"] if q["volumen"] == v), None)
                    if not b or b["base"]:
                        raise Problema("A la copia le falta la plantilla de ese escritorio.", 409)
                    await pila.enter_async_context(self.parte.obra(v))
                    await en_hilo(self.m.subir, v, leer(d / b["archivo"], b, self.corte.is_set), b["capacidad"], True)
            if not hay:
                await self.poner(plantilla | {"estado": "convertida", "dueno": None}, "plantillas", ("DELETE FROM sobrantes WHERE volumen=?", plantilla["volumen"]))

            def traer(nuevo):
                def trozos():
                    for dato in leer(d / disco["archivo"], disco, self.corte.is_set):
                        self.sigue(len(dato))
                        yield dato
                self.m.subir(nuevo, trozos(), disco["capacidad"], False)
                if (self.m.volumen(nuevo)["base"] or "").rsplit("/", 1)[-1] != (disco["base"] or ""):
                    raise RuntimeError("la base del disco recuperado no es la esperada")
            e = self.a.escritorio(x["id"])
            if e:
                if self.s.libre(e["id"])["estado"] not in ("apagado", "error"):
                    raise Problema("El escritorio se ha encendido mientras tanto. No se ha tocado nada.", 409)
                await self.parte.poner_disco(e, traer, fila["version"], fila["disco"], "Antes de recuperar una copia", "No se ha podido recuperar la copia. El escritorio está como estaba.")
                aviso = self.a.escritorio(e["id"])["aviso"]
                if aviso:
                    raise Problema(aviso, 409)
            else:
                nuevo = f"{self.m.prefijo}-{x['id']}-g{fila['generacion'] + 1}.qcow2"
                await pila.enter_async_context(self.parte.obra(nuevo))
                await en_hilo(traer, nuevo)
                dueno = self.a.uno("SELECT id FROM personas WHERE usuario=?", x["usuario"]) or persona
                fila.update(volumen=nuevo, generacion=fila["generacion"] + 1, dueno=dueno["id"], creador=persona["id"], estado="apagado", aviso="Recuperado de una copia de seguridad.", edita="")
                for campo in ("disco2", "nvram"):       # su segundo disco y sus variables de arranque
                    v, q = fila.get(campo), next((q for q in m["discos"] if q["volumen"] == fila.get(campo)), None)
                    if campo == "disco2" and v and not q and not await en_hilo(self.m.existe_disco, v):
                        fila["aviso"] = "Recuperado de una copia de seguridad que no tenía su segundo disco: estará vacío."
                    if v and q and not await en_hilo(self.m.existe_disco, v):
                        await pila.enter_async_context(self.parte.obra(v))
                        await en_hilo(self.m.subir, v, leer(d / q["archivo"], q, self.corte.is_set), q["capacidad"], False)
                if self.a.uno("SELECT 1 FROM escritorios WHERE substr(uuid,1,6)=?", fila["uuid"][:6]):      # el mismo, o uno con la misma MAC
                    fila["uuid"] = self.a.uuid_libre()
                await self.poner(fila, "escritorios", ("DELETE FROM sobrantes WHERE volumen IN(?,?,?)", nuevo, fila.get("disco2") or "", fila.get("nvram") or ""))
                for p in self.s.partes:             # como si volviera de la papelera
                    p.al_cambiar(self.a.escritorio(x["id"]), "papelera")
        self.a.ajustar("copias_aviso", {"cuando": time.time(), "ok": True, "texto": f"«{x['nombre']}» de {x['dueno_nombre']} se ha recuperado."})

    async def poner(self, fila, tabla, *ademas):
        cols = [c[1] for c in self.a.hacer(f"PRAGMA table_info({tabla})") if c[1] in fila]
        self.a.a_la_vez((f"INSERT INTO {tabla}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", *(fila[c] for c in cols)), *ademas)

    def sacar_base(self, d, m, destino):
        with open(destino, "xb", opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
            for dato in leer(d / m["base"]["archivo"], m["base"]):
                f.write(dato)


# Restauración completa, por consola y con el portal parado
def otro_nombre(v, antes, ahora):
    return ahora + v[len(antes):] if v.startswith(antes + "-") else v


def cambiar_base(trozos, nueva):
    """Un qcow2 lleva escrita la ruta de su base en el primer bloque. Con otro prefijo hay que cambiarla antes de subirlo."""
    primero = True
    for t in trozos:
        if primero:
            primero, t = False, bytearray(t)
            sitio, largo, bits = int.from_bytes(t[8:16]), int.from_bytes(t[16:20]), int.from_bytes(t[20:24])
            texto = nueva.encode()
            if t[:4] != b"QFI\xfb" or not sitio or sitio + max(len(texto), largo) > min(len(t), 1 << bits) or any(t[sitio + largo:sitio + len(texto)]):
                raise Problema("No se puede cambiar la base de un disco de la copia.", 409)
            t[sitio:sitio + max(len(texto), largo)] = texto.ljust(largo, b"\0")
            t[16:20] = len(texto).to_bytes(4)
            t = bytes(t)
        yield t


def restaurar(copia, datos, motor, di=print):
    """Rehace un portal entero en una instancia vacía. La base de datos se pone al final: si algo falla, sigue vacía y se puede repetir."""
    m = manifiesto(copia)
    datos.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(datos / ".en-uso", "w") as llave:
        try:
            fcntl.flock(llave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problema("El portal está en marcha con esos datos. Páralo antes.")
        base, a_medias = datos / "portal.db", datos / ".restaurando.json"
        if base.exists():
            with contextlib.closing(sqlite3.connect(base)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='personas'").fetchone() and db.execute("SELECT 1 FROM personas").fetchone():
                    raise Problema(f"En {datos} ya hay un portal con cuentas. Restaura en una instancia vacía.")
        di("Comprobando la copia…")
        if mal := comprobar(copia):
            raise Problema("La copia está dañada: " + ", ".join(mal))
        motor.preparar()
        antes, ahora = m["prefijo"], motor.prefijo
        for v in json.loads(a_medias.read_text()) if a_medias.exists() else []:     # un intento anterior que no terminó; las bases, al final
            motor.borrar_disco(v, ajeno=True)
        hay, mios = motor.volumenes(), []
        nombres = {d["volumen"]: otro_nombre(d["volumen"], antes, ahora) for d in m["discos"]}
        usados = [n for n in nombres.values() if n in hay and n.startswith(ahora + "-")]
        if usados:
            raise Problema(f"El almacén ya tiene discos con esos nombres ({usados[0]}…). Usa otro prefijo o bórralos.")
        nuevos = [d for d in m["discos"] if nombres[d["volumen"]] not in hay]
        if motor.espacio()["libre"] < sum(d["largo"] for d in nuevos) + MARGEN:
            raise Problema("No caben los discos en el almacén.")
        for n, d in enumerate(sorted(m["discos"], key=lambda d: bool(d["base"])), 1):
            v = nombres[d["volumen"]]
            if v in hay:                    # plantilla de fábrica que ya está en el servidor: tiene que ser la misma
                if huella_disco(motor, v) != d["sha256_dentro"]:
                    raise Problema(f"El disco {v} del servidor no es el de la copia.")
                di(f"[{n}/{len(m['discos'])}] {d['nombre']}: ya estaba")
                continue
            mios.insert(0, v)
            a_medias.write_text(json.dumps(mios))
            trozos, h = leer(copia / d["archivo"], d), hashlib.sha256()
            if d["base"] and nombres[d["base"]] != d["base"]:
                trozos = cambiar_base(trozos, motor.ruta_disco(nombres[d["base"]]))

            def contar(trozos=trozos, h=h):
                for t in trozos:
                    h.update(t)
                    yield t
            motor.subir(v, contar(), d["capacidad"], not d["base"] and ("-plantilla-" in v or "-medio-" in v) or not v.startswith(ahora + "-"))
            if huella_disco(motor, v) != h.hexdigest():
                raise Problema(f"El disco {v} no ha quedado bien escrito.")
            di(f"[{n}/{len(m['discos'])}] {d['nombre']}")
        with tarfile.open(fileobj=Tuberia(leer(copia / m["datos"]["archivo"], m["datos"])), mode="r|") as t:
            t.extractall(datos, filter="data")
        tmp = datos / ".portal.db.nueva"
        tmp.unlink(missing_ok=True)
        with open(tmp, "xb", opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
            for dato in leer(copia / m["base"]["archivo"], m["base"]):
                f.write(dato)
        with contextlib.closing(sqlite3.connect(tmp)) as db:
            db.execute("DELETE FROM sobrantes")
            if antes != ahora:
                for tabla, col in list(columnas(db)):
                    db.executemany(f'UPDATE "{tabla}" SET "{col}"=? WHERE "{col}"=?', [(b, a) for a, b in nombres.items() if a != b])
                # Puede convivir con el portal del que viene: otras máquinas y ninguna copia programada sobre su carpeta.
                usadas = set()                      # de las seis primeras cifras salen sus direcciones MAC (Almacen.uuid_libre)
                for (i,) in db.execute("SELECT id FROM escritorios").fetchall():
                    while (u := str(uuid.uuid4()))[:6] in usadas:
                        pass
                    usadas.add(u[:6])
                    db.execute("UPDATE escritorios SET uuid=? WHERE id=?", (u, i))
                db.execute("DELETE FROM ajustes WHERE clave IN('copias','copias_ultima','copias_aviso','copias_intento')")
            # Versiones antiguas que solo sostienen a otros discos: se borrarán solas cuando nadie las necesite.
            de = apuntados(db, ahora, ("registro", "sobrantes"))
            db.executemany("INSERT INTO sobrantes VALUES(?)", [(v,) for v in nombres.values() if v.startswith(ahora + "-") and v not in de])
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                raise Problema("La base de datos de la copia no está bien.")
            db.commit()
        for x in ("portal.db-wal", "portal.db-shm"):
            (datos / x).unlink(missing_ok=True)
        os.replace(tmp, base)
        a_medias.unlink(missing_ok=True)
    return m


def huella_disco(motor, v):
    h = hashlib.sha256()
    motor.bajar(v, h.update, lambda: None)
    return h.hexdigest()


class Tuberia:
    """Lo justo de un archivo para que tarfile lea de un generador."""
    def __init__(self, trozos):
        self.trozos, self.resto = trozos, b""

    def read(self, n):
        while len(self.resto) < n and (t := next(self.trozos, b"")):
            self.resto += t
        res, self.resto = self.resto[:n], self.resto[n:]
        return res


def main(args):
    uso = ("Uso: python -m vdi.copias listar <carpeta>\n     python -m vdi.copias comprobar <copia>\n     python -m vdi.copias restaurar <copia>\n"
           "Restaurar usa VDI_DATOS y VDI_PREFIJO, igual que el portal, y necesita que esté parado y vacío.")
    if len(args) != 2 or args[0] not in ("listar", "comprobar", "restaurar"):
        return uso
    que, ruta = args[0], pathlib.Path(args[1]).resolve()
    if que == "listar":
        for d in todas(ruta):
            m = manifiesto(d)
            print(f"{d.name}  {len(m['discos'])} discos, {tamano(d, m)[0] / GIB:.1f} GB" + (f", {len(m['saltados'])} SIN COPIAR" if m["saltados"] else ""))
    elif que == "comprobar":
        if mal := comprobar(ruta):
            return "Dañada: " + ", ".join(mal)
        print("La copia está bien.")
    else:
        from .motor import Motor
        m = restaurar(ruta, pathlib.Path(os.environ.get("VDI_DATOS", os.path.expanduser("~/vdi/datos"))), Motor(os.environ.get("VDI_PREFIJO", "vdi")))
        print("Hecho. Ya puedes arrancar el portal.")
        for x in m["saltados"]:
            print(f"OJO: la copia no incluye {x['nombre']}. {x['motivo']}")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main(sys.argv[1:]))
    except Problema as err:
        sys.exit(str(err))
