"""La grabación de la pantalla durante un examen: cuándo se graba, quién la ve, cuánto dura guardada y cuánto ocupa. Quien graba es vdi/grabacion.py.

Los archivos van en datos/videos (carpeta 0700, archivos 0600, nombres al azar) y nunca salen con su nombre: quien puede verlos recibe un pase para
esa vez. No entran en las copias de seguridad (vdi/copias.py, FUERA)."""
import asyncio, json, logging, os, re, secrets, shutil, sqlite3, time
from urllib.parse import quote
from aiohttp import web
from .. import grabacion, motor, permisos
from ..almacen import Problema, texto
from ..web import PERSONA, cuerpo

log = logging.getLogger("vdi")
ESQUEMA = """
CREATE TABLE IF NOT EXISTS examen_videos(id INTEGER PRIMARY KEY, examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  archivo TEXT NOT NULL UNIQUE, desde REAL NOT NULL, hasta REAL NOT NULL, bytes INTEGER NOT NULL DEFAULT 0, fps REAL NOT NULL, activo TEXT NOT NULL DEFAULT '[]', cerrado INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS examen_videos_de ON examen_videos(examen,escritorio,desde);
CREATE TABLE IF NOT EXISTS examen_marcas(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, cuando REAL NOT NULL, tipo TEXT NOT NULL, texto TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS examen_marcas_de ON examen_marcas(examen,escritorio,cuando);
"""
GIB, LIBRE = 2**30, 5 * 2**30
NORMAL, MAX_DIAS, MAX_TOPE = {"dias": 30, "tope": 20, "fps": 1, "juntas": 32}, 90, 500         # tope, en GB entre todas las grabaciones; juntas, pantallas a la vez
MAX_JUNTAS, RAM_LIBRE = 200, 1024   # MB que se dejan libres: cada grabación gasta memoria, y sin ella se caen los escritorios
MB_HORA = {1: 40, 2: 55}            # medido con alguien que trabaja sin parar; con pausas es bastante menos
MARCAS, PASE = 500, 4 * 3600        # por persona y examen; s que vale abrir una grabación
CORTADA = "Se cortó la grabación"
AVISO = "Este examen graba tu pantalla. Antes de entrar, lee el aviso y confírmalo."


class Guarda:
    """Apunta los trozos de una grabación. La fila va antes que el archivo: así no queda ninguno sin dueño."""
    def __init__(self, videos, x):
        self.v, self.x = videos, x

    def empieza(self, t):
        nombre = secrets.token_hex(20) + ".webm"
        t.id = self.v.a.hacer("INSERT INTO examen_videos(examen,escritorio,persona,archivo,desde,hasta,fps) VALUES(?,?,?,?,?,?,?)",
                              self.x["examen"], self.x["escritorio"], self.x["persona"], nombre, t.desde, t.desde, t.fps).lastrowid
        t.ruta = self.v.carpeta / nombre
        try:
            grabacion.reservar(t.ruta)
        except OSError:
            self.v.a.hacer("DELETE FROM examen_videos WHERE id=?", t.id)
            raise
        self.v.va((self.x["examen"], self.x["escritorio"]))

    def acaba(self, t):
        bien = t.proc.returncode == 0
        n = t.ruta.stat().st_size if t.ruta.exists() else 0
        if not self.v.a.hacer("UPDATE examen_videos SET hasta=?, bytes=?, fps=?, activo=?, cerrado=? WHERE id=?", t.hasta, n, t.fps, json.dumps(t.activo), int(bien), t.id).rowcount:
            t.ruta.unlink(missing_ok=True)          # se ha borrado el examen o la cuenta mientras se grababa
        elif not bien:
            self.v.parte.lanzar(self.v.rehacer([t.id]))


class Videos:
    def __init__(self, parte):
        self.parte, self.a, self.p, self.m = parte, parte.a, parte.p, parte.m
        self.carpeta, self.puede = self.p.datos / "videos", False
        self.activas, self.caidas, self.espera, self.pases, self.temporales = {}, {}, {}, {}, set()
        self.vuelta_, self.lleno, self.descargando = 0, "", asyncio.Lock()

    def ajustes(self):
        return {**NORMAL, **self.a.ajuste("examen_video", {})}

    # Al arrancar y al cerrar
    async def abrir(self):
        self.carpeta.mkdir(mode=0o700, exist_ok=True)
        self.carpeta.chmod(0o700)
        self.puede = await asyncio.to_thread(grabacion.disponible)
        sueltos = [f["id"] for f in self.a.todos("SELECT id FROM examen_videos WHERE cerrado=0")]
        self.parte.lanzar(self.rehacer(sueltos))

    async def cerrar(self):
        for g in self.activas.values():
            g.parar()
        if self.activas:
            gs = list(self.activas.values())
            await asyncio.wait([g.tarea for g in gs], timeout=3)
            for g in gs:                            # el que no acabe se corta: su trozo se rehace al volver
                g.matar()

    async def rehacer(self, ids):
        """Los trozos a medias (cayó el portal, se paró ffmpeg) se recuperan hasta donde llegaron. Si no se puede, queda el hueco."""
        for i in ids:
            f = self.a.uno("SELECT * FROM examen_videos WHERE id=?", i)
            if not f:
                continue
            ruta = self.carpeta / f["archivo"]
            r = await asyncio.to_thread(grabacion.reparar, ruta)
            if r:
                self.a.hacer("UPDATE examen_videos SET hasta=desde+?, activo=?, bytes=?, cerrado=1 WHERE id=?", r[0], json.dumps(r[1]), ruta.stat().st_size, i)
            else:
                self.quitar([f])

    # Grabar
    def limite(self, clave):
        x = self.parte.dentro.get(clave[1])
        return x["fin"] if x and x["examen"] == clave[0] and x["fase"] == "dentro" else 0

    def vuelta(self):
        """Cada dos segundos: se graba a quien está haciendo el examen, ha leído el aviso y tiene el escritorio en marcha."""
        self.vuelta_ += 1
        ahora = time.monotonic()
        quieren = {(x["examen"], x["escritorio"]): x for x in self.parte.dentro.values() if x["grabar"] and x["visto"] and x["fase"] == "dentro"}
        if quieren and self.vuelta_ % 5 == 1:
            self.lleno = self.sin_sitio()
        for k, g in self.activas.items():
            if k not in quieren or self.lleno:
                g.parar()
                if k in quieren:
                    self.cae(k, self.lleno)
        for k in [k for k in self.caidas if k not in quieren]:
            del self.caidas[k]
        for k, x in quieren.items():
            if k in self.activas or ahora < self.espera.get(k, 0) and not self.lleno:
                continue
            e = self.a.escritorio(x["escritorio"])
            if not e or e["estado"] not in ("listo", "arrancando"):
                self.caidas.pop(k, None)            # apagado no es un fallo: se ve en el panel y queda la marca
            elif self.lleno:
                self.cae(k, self.lleno)
            elif not self.puede:
                self.cae(k, "Falta ffmpeg en el servidor.")
            elif por := self.sin_hueco():
                self.cae(k, por)                    # el examen sigue; en cuanto acabe otra, empieza esta
            else:
                self.arrancar(k, x, e)
        if self.vuelta_ % 1800 == 5:
            self.podar()

    def arrancar(self, k, x, e):
        g = grabacion.Grabadora(lambda: self.m.pantalla(e["uuid"]), Guarda(self, x), self.ajustes()["fps"], lambda: self.limite(k))

        async def corre():
            try:
                await g.correr()
            except (OSError, sqlite3.Error):
                log.exception("grabación")
                g.fallo = "No se ha podido escribir en el disco."
            finally:
                self.activas.pop(k, None)
                self.espera[k] = time.monotonic() + 4
                f = self.a.escritorio(k[1])
                if g.fallo and f and f["estado"] == "listo" and self.limite(k) > time.time():
                    self.cae(k, g.fallo)
        self.activas[k] = g
        g.tarea = self.parte.lanzar(corre())

    def cae(self, k, por):
        if k not in self.caidas:
            self.caidas[k] = {"desde": time.time(), "por": por}
            self.marca({"examen": k[0], "escritorio": k[1], "grabar": 1}, "video", CORTADA)

    def va(self, k):
        if self.caidas.pop(k, None):
            self.marca({"examen": k[0], "escritorio": k[1], "grabar": 1}, "video", "Vuelve la grabación")

    def para(self, x):
        if g := self.activas.get((x["examen"], x["escritorio"])):
            g.parar()

    def marca(self, x, tipo, texto):
        """Un momento que buscar luego en la grabación. Sin grabación no se apunta."""
        if x["grabar"] and (tipo != "corte" or x["visto"]):      # el corte del principio lo hace el propio examen
            self.a.hacer("INSERT INTO examen_marcas SELECT ?,?,?,?,? WHERE (SELECT COUNT(*) FROM examen_marcas WHERE examen=? AND escritorio=?)<?",
                         x["examen"], x["escritorio"], time.time(), tipo, texto, x["examen"], x["escritorio"], MARCAS)

    # Sitio
    def usado(self):
        n = self.a.uno("SELECT COALESCE(SUM(bytes),0) n FROM examen_videos")["n"]
        for f in self.a.todos("SELECT archivo FROM examen_videos WHERE cerrado=0"):
            try:
                n += (self.carpeta / f["archivo"]).stat().st_size
            except OSError:
                pass
        return n

    def sin_sitio(self, hacen_falta=0):
        tope = self.ajustes()["tope"]
        if self.usado() + hacen_falta > tope * GIB:
            return f"Se ha llegado al límite de {tope} GB para grabaciones."
        if shutil.disk_usage(self.p.datos).free - hacen_falta < LIBRE:
            return "Queda poco disco en el servidor."
        return ""

    def sin_hueco(self):
        """Por qué no se puede empezar otra grabación ahora. Las que ya están en marcha no se cortan."""
        juntas = self.ajustes()["juntas"]
        if len(self.activas) >= juntas:
            return f"Ya se {'graba 1 pantalla' if juntas == 1 else f'graban {juntas} pantallas'} a la vez, que es el límite."
        if motor.memoria_libre() < RAM_LIBRE:
            return "Queda poca memoria en el servidor."
        return ""

    def previsto(self, x, extra, n):
        return (n * x["minutos"] + sum(extra.values())) / 60 * MB_HORA[self.ajustes()["fps"]] * 1e6

    def no_cabra(self, x, extra, n):
        if n > (juntas := self.ajustes()["juntas"]):
            return f"Solo se {'grabará 1 persona' if juntas == 1 else f'grabarán {juntas} personas'} de {n}: es el límite de pantallas a la vez. Las demás harán el examen igual. Pide a quien administra el portal que lo suba."
        b = self.previsto(x, extra, n)
        if por := self.sin_sitio(b):
            return f"La grabación puede cortarse: necesita unos {b / 1e9:.1f} GB. {por} Borra grabaciones antiguas o pide más sitio a quien administra el portal."
        return ""

    # Borrar
    def quitar(self, filas):
        for f in filas:
            self.a.hacer("DELETE FROM examen_videos WHERE id=?", f["id"])
            try:
                (self.carpeta / f["archivo"]).unlink(missing_ok=True)
            except OSError as x:
                log.error("no se ha podido borrar una grabación, se reintenta en la próxima limpieza: %s", type(x).__name__)

    def podar(self):
        """Lo que ha cumplido sus días y nadie conserva, y los archivos cuyo examen o cuenta ya no está."""
        self.quitar(self.a.todos("SELECT v.id, v.archivo FROM examen_videos v JOIN examen_puestos u ON u.examen=v.examen AND u.escritorio=v.escritorio WHERE u.conservar='' AND v.cerrado=1 AND v.hasta<?",
                                 time.time() - self.ajustes()["dias"] * 86400))
        de = {f["archivo"] for f in self.a.todos("SELECT archivo FROM examen_videos")} | self.temporales
        for f in self.carpeta.glob("*") if self.carpeta.is_dir() else ():
            if f.name.split(".")[0] not in {n.split(".")[0] for n in de}:
                f.unlink(missing_ok=True)
        self.pases = {k: v for k, v in self.pases.items() if v["hasta"] > time.time()}

    def de_persona(self, i):
        self.quitar(self.a.todos("SELECT id, archivo FROM examen_videos WHERE persona=?", i))
        self.a.hacer("DELETE FROM examen_marcas WHERE EXISTS(SELECT 1 FROM examen_puestos u WHERE u.examen=examen_marcas.examen AND u.escritorio=examen_marcas.escritorio AND u.persona=?)", i)

    # Quién la ve: quien puso el examen y quien está por encima. Otro docente del mismo grupo lleva el examen, pero no ve las pantallas grabadas.
    def ve(self, p, x):
        return x["autor"] == p["id"] or permisos.al_menos(p, "gestor") and self.parte.gobierna(p, x)

    def panel(self, x):
        """{escritorio: cómo va su grabación} para el panel."""
        if not x["grabar"]:
            return {}
        hay = {f["escritorio"]: f for f in self.a.todos("SELECT escritorio, COUNT(*) n, MIN(fps) fps, MAX(hasta) hasta FROM examen_videos WHERE examen=? AND cerrado=1 GROUP BY escritorio", x["id"])}
        cortes = {f["escritorio"]: f["n"] for f in self.a.todos("SELECT escritorio, COUNT(*) n FROM examen_marcas WHERE examen=? AND tipo='video' AND texto=? GROUP BY escritorio", x["id"], CORTADA)}
        res, quiere, dias = {}, self.ajustes()["fps"], self.ajustes()["dias"]
        for u in self.a.todos("SELECT u.*, e.estado FROM examen_puestos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=?", x["id"]):
            k = (x["id"], u["escritorio"])
            g, h = self.activas.get(k), hay.get(u["escritorio"])
            v = res[u["escritorio"]] = {"hay": bool(h), "cortes": cortes.get(u["escritorio"], 0), "conservar": u["conservar"], "conserva": u["conserva"], "borra": 0 if u["conservar"] or not h else round(h["hasta"] / 3600) * 3600 + dias * 86400}
            if u["fase"] == "dentro":
                v["va"] = "cortada" if k in self.caidas else "espera" if not u["visto"] else "graba" if g and g.trozo_ else "apagado" if u["estado"] not in ("listo", "arrancando") else "empieza"
                v.update(self.caidas.get(k, {}))
                if g and g.fps < quiere:
                    v["lento"] = g.fps
        return res

    def pedir(self, r):
        x = self.parte.el_examen(r)
        if not self.ve(r[PERSONA], x):
            raise Problema("Las grabaciones solo las ve quien puso el examen o quien administra el portal.", 403)
        u = self.a.uno("SELECT * FROM examen_puestos WHERE examen=? AND escritorio=?", x["id"], r.match_info["escritorio"])
        if not u:
            raise Problema("Esa persona no está en el examen.", 404)
        return x, u

    def trozos(self, x, u):
        return [f for f in self.a.todos("SELECT * FROM examen_videos WHERE examen=? AND escritorio=? AND cerrado=1 ORDER BY desde", x["id"], u["escritorio"]) if (self.carpeta / f["archivo"]).is_file()]

    async def ficha(self, r):
        """La grabación de una persona: trozos, momentos con cambios y marcas. Cada vez que se pide queda en Actividad."""
        x, u = self.pedir(r)
        l = self.trozos(x, u)
        if not l:
            raise Problema("No hay grabación de esta persona.", 404)
        pase, p = secrets.token_urlsafe(24), r[PERSONA]
        self.pases[pase] = {"persona": p["id"], "examen": x["id"], "escritorio": u["escritorio"], "hasta": time.time() + PASE}
        self.p.anotar(r, f"Ve la grabación de {u['nombre']} en el examen «{x['titulo']}»")
        fin = max(l[-1]["hasta"], min(u["cerrado"] or time.time(), time.time()) if u["fase"] != "dentro" else l[-1]["hasta"])
        return web.json_response({"pase": pase, "titulo": x["titulo"], "nombre": u["nombre"], "desde": min(u["visto"] or l[0]["desde"], l[0]["desde"]), "hasta": fin, "en_marcha": u["fase"] == "dentro",
                                  "conservar": u["conservar"], "conserva": u["conserva"], "dias": self.ajustes()["dias"], "bytes": sum(f["bytes"] for f in l),
                                  "trozos": [{"n": f["id"], "desde": f["desde"], "hasta": f["hasta"], "fps": f["fps"], "activo": json.loads(f["activo"])} for f in l],
                                  "marcas": self.a.todos("SELECT cuando, tipo, texto FROM examen_marcas WHERE examen=? AND escritorio=? ORDER BY cuando", x["id"], u["escritorio"])})

    async def trozo(self, r):
        """Un trozo de vídeo, con el pase que da la ficha."""
        k = self.pases.get(r.match_info["pase"])
        if not k or k["persona"] != r[PERSONA]["id"] or k["hasta"] < time.time():
            raise Problema("Vuelve a abrir la grabación.", 404)
        x = self.a.uno("SELECT * FROM examenes WHERE id=?", k["examen"])
        f = self.a.uno("SELECT * FROM examen_videos WHERE id=? AND examen=? AND escritorio=? AND cerrado=1", int(r.match_info["n"]), k["examen"], k["escritorio"])
        if not x or not f or not self.ve(r[PERSONA], x) or not (self.carpeta / f["archivo"]).is_file():
            raise Problema("Ese trozo ya no está.", 404)
        return web.FileResponse(self.carpeta / f["archivo"], headers={"Content-Type": "video/webm", "Cache-Control": "no-store"})

    async def descarga(self, r):
        """Todo en un solo vídeo. Los huecos se quedan con la última imagen."""
        x, u = self.pedir(r)
        l = self.trozos(x, u)
        if not l:
            raise Problema("No hay grabación de esta persona.", 404)
        if self.sin_sitio(sum(f["bytes"] for f in l)):
            raise Problema("No hay sitio en el servidor para preparar la descarga.", 409)
        self.p.anotar(r, f"Descarga la grabación de {u['nombre']} en el examen «{x['titulo']}»")
        nombre = secrets.token_hex(20) + ".webm"
        ruta = self.carpeta / nombre
        self.temporales.add(nombre)
        try:
            async with self.descargando:            # de una en una
                await asyncio.to_thread(grabacion.reservar, ruta)
                await asyncio.to_thread(grabacion.unir, [(self.carpeta / f["archivo"], max(.1, (l[n + 1]["desde"] if n + 1 < len(l) else f["hasta"]) - f["desde"])) for n, f in enumerate(l)], ruta)
            como = re.sub(r"[^\w .-]+", "", f"{x['titulo']} - {u['nombre']}").strip() or "examen"
            res = web.StreamResponse(headers={"Content-Type": "video/webm", "Content-Length": str(ruta.stat().st_size), "Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=UTF-8''{quote(como)}.webm"})
            await res.prepare(r)
            with open(ruta, "rb") as f:
                while dato := await asyncio.to_thread(f.read, 2**18):
                    await res.write(dato)
            await res.write_eof()
            return res
        except (OSError, grabacion.subprocess.SubprocessError) as err:
            if isinstance(err, ConnectionError):
                raise
            log.warning("descarga de grabación: %s", type(err).__name__)
            raise Problema("No se ha podido preparar el vídeo. Prueba otra vez.", 500) from err
        finally:
            ruta.unlink(missing_ok=True)
            self.temporales.discard(nombre)

    async def cambiar(self, r):
        """conservar: el motivo (vacío para dejar de conservarla), o borrar: true."""
        d, (x, u) = await cuerpo(r), self.pedir(r)
        if d.get("borrar") is True:
            if u["fase"] == "dentro":
                raise Problema("Todavía se está grabando. Espera a que acabe.", 409)
            self.quitar(self.a.todos("SELECT id, archivo FROM examen_videos WHERE examen=? AND escritorio=?", x["id"], u["escritorio"]))
            self.a.hacer("UPDATE examen_puestos SET conservar='', conserva='' WHERE examen=? AND escritorio=?", x["id"], u["escritorio"])
            self.p.anotar(r, f"Borra la grabación de {u['nombre']} en el examen «{x['titulo']}»")
        elif isinstance(d.get("conservar"), str):
            motivo = texto(d["conservar"], "el motivo", 200, vacio=True)
            quien = f"{r[PERSONA]['nombre']}, {time.strftime('%d/%m/%Y')}" if motivo else ""
            self.a.hacer("UPDATE examen_puestos SET conservar=?, conserva=? WHERE examen=? AND escritorio=?", motivo, quien, x["id"], u["escritorio"])
            self.p.anotar(r, f"{'Conserva' if motivo else 'Deja de conservar'} la grabación de {u['nombre']} en el examen «{x['titulo']}»" + (f": {motivo}" if motivo else ""))
        else:
            raise Problema("Falta qué hacer.")
        return web.json_response({"ok": True})

    async def ver_ajustes(self, r):
        """Cuánto se guardan las grabaciones de exámenes y cuánto pueden ocupar."""
        return web.json_response({**self.ajustes(), "usado": self.usado(), "libre": shutil.disk_usage(self.p.datos).free, "max_dias": MAX_DIAS, "max_juntas": MAX_JUNTAS, "puede": self.puede})

    async def poner_ajustes(self, r):
        d = await cuerpo(r)
        x = {k: d.get(k, v) for k, v in self.ajustes().items()}
        if any(type(v) is not int for v in x.values()) or not 1 <= x["dias"] <= MAX_DIAS or not 1 <= x["tope"] <= MAX_TOPE or not 1 <= x["juntas"] <= MAX_JUNTAS or x["fps"] not in MB_HORA:
            raise Problema(f"Revisa los datos: de 1 a {MAX_DIAS} días, de 1 a {MAX_TOPE} GB, de 1 a {MAX_JUNTAS} pantallas a la vez, y 1 o 2 imágenes por segundo.")
        self.a.ajustar("examen_video", x)
        self.p.anotar(r, f"Grabaciones de exámenes: {x['dias']} días, {x['tope']} GB, {x['juntas']} pantallas a la vez, {x['fps']} por segundo")
        self.podar()
        return web.json_response({"ok": True})
