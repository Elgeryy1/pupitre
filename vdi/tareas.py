"""Tareas: archivos que el docente reparte y entregas que se recogen. Cada una es una carpeta en el escritorio de cada
persona, con «Entregar» dentro si se recoge. Lo que toca a un escritorio parado espera a que se encienda."""
import asyncio, contextlib, csv, io, json, logging, os, shutil, time, uuid
from urllib.parse import quote
from aiohttp import web
from . import archivos, permisos, windows
from .almacen import Problema, texto
from .archivos import MAX_ARCHIVO, MAX_REPARTIR, Mudo, limpio, mb, plural

log = logging.getLogger("vdi")
A_LA_VEZ, INTENTOS, RESERVA = 4, 6, 5 * 2**30
ENTREGAR = "Entregar"
# reparto: pendiente, copiando, hecho, error, sin (ya no hay escritorio)
# entrega: '' (nada pedido), pendiente, copiando, hecho, vacia, error. pide: alumno, docente o limite
ESQUEMA = """
CREATE TABLE IF NOT EXISTS tareas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', carpeta TEXT NOT NULL,
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, despliegue TEXT, creado REAL NOT NULL, limite REAL, recoge INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'borrador', cerrada INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tarea_archivos(tarea TEXT NOT NULL REFERENCES tareas(id) ON DELETE CASCADE, archivo TEXT NOT NULL, ruta TEXT NOT NULL, tamano INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tarea_para(tarea TEXT NOT NULL REFERENCES tareas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL,
  reparto TEXT NOT NULL DEFAULT 'pendiente', reparto_aviso TEXT NOT NULL DEFAULT '', reparto_cuando REAL,
  entrega TEXT NOT NULL DEFAULT '', entrega_aviso TEXT NOT NULL DEFAULT '', entrega_cuando REAL, entrega_por TEXT, pide TEXT,
  n INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, lote TEXT, PRIMARY KEY(tarea,escritorio));
CREATE INDEX IF NOT EXISTS tarea_para_escritorio ON tarea_para(escritorio);
CREATE TABLE IF NOT EXISTS entregas(tarea TEXT NOT NULL, escritorio TEXT NOT NULL, archivo TEXT NOT NULL, ruta TEXT NOT NULL,
  FOREIGN KEY(tarea,escritorio) REFERENCES tarea_para(tarea,escritorio) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS entregas_de ON entregas(tarea,escritorio);
"""
# pedida: cuándo se pulsó o venció el plazo. La cola de copias no puede convertir en tardía una entrega hecha a tiempo.
COLUMNAS = {"tarea_para": {"pedida": "REAL", "entrega_pedida": "REAL", "entrega_encendido": "REAL",
    # Disco al que llegó la carpeta. Si el escritorio pasa a otro (restaurar, volver a un punto, recuperar una copia), se vuelve a llevar.
    "reparto_generacion": ("INTEGER", "UPDATE tarea_para SET reparto_generacion=(SELECT generacion FROM escritorios WHERE id=escritorio) WHERE reparto='hecho'")}}
COMO = {"": "No", "a_tiempo": "Sí", "al_acabar": "Recogida al acabar el plazo", "tras_plazo": "Recogida después del plazo", "tarde": "Fuera de plazo"}
MARGEN_COLA = 300       # lo que puede tardar en recogerse una clase entera


def celda(x):
    """Una hoja de cálculo ejecutaría lo que empiece por estos signos."""
    x = str(x)
    return "'" + x if x[:1] in ("=", "+", "-", "@", "\t", "\r") else x


def como(x, limite):
    """Cómo cuenta una entrega frente al plazo. Lo mismo para la web y para el resumen, que sirve para poner notas."""
    if not x["lote"]:
        return ""
    cuando, pedida = x["entrega_cuando"], x["entrega_pedida"]
    # Vale la hora en que se pidió solo si se leyó enseguida y sin apagar entre medias. Si no, hubo un rato para cambiar cosas: vale la de la copia.
    fiel = pedida and cuando - pedida <= MARGEN_COLA and (x["entrega_encendido"] or 0) <= pedida
    if x["entrega_por"] == "limite":
        return "al_acabar" if fiel else "tras_plazo"
    if not limite or (pedida if fiel else cuando) <= limite:
        return "a_tiempo"
    return "tarde" if x["entrega_por"] == "alumno" else "tras_plazo"


class Tareas:
    def abrir_tareas(self):
        self.copias, self.espera, self.cerrando = {}, {}, False         # escritorio: (tarea, qué) en curso; (tarea, escritorio): (hora, intentos)
        self.carpeta = self.p.datos / "tareas"
        self.carpeta.mkdir(mode=0o700, exist_ok=True)
        self.a.hacer("UPDATE tarea_para SET reparto='pendiente' WHERE reparto='copiando'")
        self.a.hacer("UPDATE tarea_para SET entrega='pendiente' WHERE entrega='copiando'")
        lotes, ids = {x["lote"] for x in self.a.todos("SELECT lote FROM tarea_para WHERE lote IS NOT NULL")}, {x["id"] for x in self.a.todos("SELECT id FROM tareas")}
        for c in self.carpeta.iterdir():        # restos de una caída a mitad de copia
            if c.name not in ids:
                shutil.rmtree(c, ignore_errors=True)
            elif (c / "entregas").exists():
                for x in (c / "entregas").iterdir():
                    if x.name not in lotes:
                        shutil.rmtree(x, ignore_errors=True)

    def invitado(self, uuid_):
        return windows.invitado(self.a, self.m, uuid_, lambda: not self.cerrando)

    def rutas_tareas(self, g, d):
        return [web.post("/api/tareas", d(self.tarea_nueva)), web.get("/api/tareas/{id}", d(self.tarea_ver)), web.delete("/api/tareas/{id}", d(self.tarea_borrar)),
                web.put("/api/tareas/{id}/archivos", d(self.subir)), web.get("/api/tareas/{id}/entregas.zip", d(self.descargar)),
                web.post("/api/tareas/{id}/entregar", g(self.entregar)), web.post("/api/tareas/{id}/{accion}", d(self.tarea_accion))]

    def la_tarea(self, p, i):
        t = self.a.uno("SELECT * FROM tareas WHERE id=?", i)
        if t and (p["rol"] == "admin" or t["autor"] is not None and permisos.alcanza(self.a, p, t["autor"])):
            return t
        d = t and t["despliegue"] and self.a.uno("SELECT * FROM despliegues WHERE id=?", t["despliegue"])
        if d and self.gobierna(p, d):
            return t
        raise Problema("Esa tarea no existe.", 404)

    def _limite(self, x):
        if x is None:
            return None
        if type(x) not in (int, float) or not time.time() < x < time.time() + 2 * 366 * 86400:
            raise Problema("La fecha límite tiene que ser futura.")
        return float(x)

    def _apuntar_personas(self, p, t, escritorios):
        if not isinstance(escritorios, list) or not 1 <= len(escritorios) <= 200 or not all(isinstance(i, str) for i in escritorios):
            raise Problema("Elige al menos a una persona.")
        filas = []
        for i in dict.fromkeys(escritorios):
            e = self.a.escritorio(i)
            self.p.puede(p, e)
            filas.append((e, self.a.uno("SELECT id, nombre, usuario, grupo FROM personas WHERE id=?", e["dueno"])))
        for e, q in filas:
            self.a.hacer("INSERT OR IGNORE INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES(?,?,?,?,?,?)", t, e["id"], q["id"], q["nombre"], q["usuario"], q["grupo"])
        return len(filas)

    async def tarea_nueva(self, r):
        """Nace en borrador: se suben los archivos y después se reparte."""
        d, p = await self.cuerpo(r), self.quien(r)
        titulo, detalle = texto(d.get("titulo"), "el título", 60), texto(d.get("detalle") or "", "las instrucciones", 500, vacio=True)
        carpeta, limite, recoge = limpio(titulo.replace(": ", " - ").translate({ord(x): "-" for x in "/\\:"})), self._limite(d.get("limite")), d.get("recoge") is True
        if not carpeta:
            raise Problema("Revisa el título.")
        if limite and not recoge:
            raise Problema("La fecha límite solo sirve si se recogen entregas.")
        despliegue = self.el_despliegue(p, d["despliegue"])["id"] if d.get("despliegue") else None
        # Dos tareas con el mismo nombre compartirían carpeta en el escritorio de quien reciba ambas.
        carpeta = archivos.sin_repetir(carpeta, {x["carpeta"].lower() for x in self.a.todos("SELECT carpeta FROM tareas")})
        i = uuid.uuid4().hex[:12]
        self.a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge) VALUES(?,?,?,?,?,?,?,?,?)",
                     i, titulo, detalle, carpeta, p["id"], despliegue, time.time(), limite, int(recoge))
        try:
            self._apuntar_personas(p, i, d.get("escritorios"))
            (self.carpeta / i / "archivos").mkdir(parents=True, mode=0o700)
        except Exception:
            self.a.hacer("DELETE FROM tareas WHERE id=?", i)
            raise
        return web.json_response({"id": i}, status=201)

    async def subir(self, r):
        """Añade un archivo a una tarea sin repartir: el archivo. En la dirección, nombre."""
        t = self.la_tarea(self.quien(r), r.match_info["id"])
        if t["estado"] != "borrador":
            raise Problema("Esta tarea ya se ha repartido. Crea otra para enviar más archivos.", 409)
        nombre = limpio(r.query.get("nombre", "")[:1000])
        if not nombre:
            raise Problema("Revisa el nombre del archivo.")
        ya = self.a.todos("SELECT ruta, tamano FROM tarea_archivos WHERE tarea=?", t["id"])
        hueco, usados = MAX_ARCHIVO - sum(x["tamano"] for x in ya), {x["ruta"].lower() for x in ya}
        if len(ya) >= MAX_REPARTIR:
            raise Problema(f"El máximo es {MAX_REPARTIR} archivos por tarea.", 413)
        if (r.content_length or 0) > hueco:
            raise Problema(f"Entre todos los archivos no se puede pasar de {mb(MAX_ARCHIVO)}.", 413)
        self._sitio(r.content_length or 0)
        carpeta, n = self.carpeta / t["id"] / "archivos", 0
        paso = carpeta / uuid.uuid4().hex
        try:
            with open(paso, "xb") as f:
                async for dato in r.content.iter_chunked(1 << 18):
                    n += len(dato)
                    if n > hueco:
                        raise Problema(f"Entre todos los archivos no se puede pasar de {mb(MAX_ARCHIVO)}.", 413)
                    f.write(dato)
            if r.query.get("abrir") == "1" and nombre.lower().endswith(".zip"):
                nuevos = await asyncio.to_thread(archivos.descomprimir, paso, carpeta, usados, hueco, MAX_REPARTIR - len(ya))
                paso.unlink()
            else:
                nuevos = [(archivos.sin_repetir(nombre, usados), paso, n)]
        except BaseException:
            paso.unlink(missing_ok=True)
            raise
        if (self.a.uno("SELECT estado FROM tareas WHERE id=?", t["id"]) or {}).get("estado") != "borrador":
            for _, sitio, _ in nuevos:
                sitio.unlink(missing_ok=True)
            raise Problema("Esta tarea ya se ha repartido.", 409)
        for ruta, sitio, tam in nuevos:
            self.a.hacer("INSERT INTO tarea_archivos VALUES(?,?,?,?)", t["id"], sitio.name, ruta, tam)
        return web.json_response({"archivos": len(nuevos), "bytes": sum(x[2] for x in nuevos)}, status=201)

    def _sitio(self, n):
        if shutil.disk_usage(self.carpeta).free - n < RESERVA:
            raise Problema("Queda poco disco en el servidor. Elimina tareas antiguas e inténtalo de nuevo.", 507)

    async def tarea_ver(self, r):
        """Una tarea, sus archivos y quién la ha entregado."""
        t = self.la_tarea(self.quien(r), r.match_info["id"])
        gente = self.a.todos("SELECT x.escritorio, x.persona, x.nombre, x.usuario, x.grupo, x.reparto, x.reparto_aviso, x.reparto_cuando, x.entrega, x.entrega_aviso, x.entrega_cuando, x.entrega_por, "
                             "x.entrega_pedida, x.entrega_encendido, x.lote, x.n, x.bytes, e.estado FROM tarea_para x LEFT JOIN escritorios e ON e.id=x.escritorio WHERE x.tarea=? ORDER BY x.grupo, x.nombre", t["id"])
        for x in gente:
            x["como"] = como(x, t["limite"])
            del x["lote"], x["entrega_pedida"], x["entrega_encendido"]
        return web.json_response({**{k: t[k] for k in ("id", "titulo", "detalle", "carpeta", "creado", "limite", "recoge", "estado", "cerrada", "despliegue")},
                                  "archivos": self.a.todos("SELECT ruta, tamano FROM tarea_archivos WHERE tarea=? ORDER BY ruta", t["id"]),
                                  "personas": gente})

    async def tarea_borrar(self, r):
        """Elimina una tarea y sus entregas."""
        t = self.la_tarea(self.quien(r), r.match_info["id"])
        if any(x[0] == t["id"] for x in self.copias.values()):
            raise Problema("Se están copiando archivos de esta tarea. Espera un momento.", 409)
        self.a.hacer("DELETE FROM tareas WHERE id=?", t["id"])
        await asyncio.to_thread(shutil.rmtree, self.carpeta / t["id"], True)
        if t["estado"] != "borrador":
            self.anotar(r, f"Elimina la tarea «{t['titulo']}» y sus entregas del portal")
        self.cambio()
        return web.json_response({"ok": True})

    async def tarea_accion(self, r):
        """repartir, editar, anadir, reintentar o recoger."""
        que, p, d = r.match_info["accion"], self.quien(r), await self.cuerpo(r)
        t, res = self.la_tarea(p, r.match_info["id"]), {"ok": True}
        if que == "repartir":
            if t["estado"] != "borrador":
                raise Problema("Esta tarea ya está repartida.", 409)
            self.anotar(r, self.poner_en_reparto(t))
        elif que == "editar":
            detalle = texto(d.get("detalle") or "", "las instrucciones", 500, vacio=True)
            limite = t["limite"] if d.get("limite") == t["limite"] else self._limite(d.get("limite"))
            if limite and not t["recoge"]:
                raise Problema("La fecha límite solo sirve si se recogen entregas.")
            self.a.hacer("UPDATE tareas SET detalle=?, limite=?, cerrada=? WHERE id=?", detalle, limite, int(bool(limite) and limite < time.time()), t["id"])
            self.anotar(r, f"Cambia la tarea «{t['titulo']}»")
        elif que == "anadir":
            self.anotar(r, f"Reparte «{t['titulo']}» a {self._apuntar_personas(p, t['id'], d.get('escritorios'))} más")
        elif que == "reintentar":
            self.a.hacer("UPDATE tarea_para SET reparto='pendiente', reparto_aviso='' WHERE tarea=? AND reparto='error'", t["id"])
        elif que == "recoger":
            if not t["recoge"] or t["estado"] == "borrador":
                raise Problema("Esta tarea no tiene entregas.")
            solo = d.get("escritorio")
            vencida = bool(t["limite"]) and t["limite"] < time.time()
            ya = solo and self.a.uno("SELECT nombre, entrega_por FROM tarea_para WHERE tarea=? AND escritorio=? AND lote IS NOT NULL", t["id"], str(solo))
            if ya and (vencida or ya["entrega_por"] != "docente") and d.get("sustituir") is not True:
                raise Problema(f"Ya hay una entrega de {ya['nombre']}. Si la vuelves a recoger, se borra y queda la de ahora.", 409)
            # Sin elegir a nadie, no se toca lo que ya hay: ni lo que entregó cada cual, ni lo que se recogió al acabar el plazo.
            # Antes del plazo sí se renueva lo que recogió su docente, que es una copia de trabajo.
            n = self.a.hacer("UPDATE tarea_para SET entrega='pendiente', entrega_aviso='', pide='docente', pedida=? WHERE tarea=? AND escritorio IN(SELECT value FROM json_each(?)) AND entrega NOT IN('pendiente','copiando') AND "
                             + ("escritorio=?" if solo else "(lote IS NULL OR entrega_por='docente' AND ?=0)"), time.time(), t["id"], self._suyas(p, t["id"]), str(solo) if solo else int(vencida)).rowcount
            self.anotar(r, f"Recoge las entregas de «{t['titulo']}», {plural(n)}")
            res = {"hechos": n}
        else:
            raise Problema("Acción desconocida.", 404)
        for clave in [k for k in self.espera if k[0] == t["id"]]:
            del self.espera[clave]
        self.despachar()
        self.cambio()
        return web.json_response(res)

    def poner_en_reparto(self, t):
        """El borrador sale hacia los escritorios. Devuelve lo que hay que apuntar; quien llama, despacha."""
        n = self.a.uno("SELECT COUNT(*) n FROM tarea_archivos WHERE tarea=?", t["id"])["n"]
        if not n and not t["recoge"]:
            raise Problema("Añade algún archivo.")
        self.a.hacer("UPDATE tareas SET estado='activa' WHERE id=?", t["id"])
        return f"Reparte la tarea «{t['titulo']}», {n} archivos"

    def _suyas(self, p, t):
        """De una tarea, los escritorios que esa persona alcanza y siguen siendo de quien la recibió: alguien puede haber cambiado de grupo o de categoría."""
        res = []
        for x in self.a.todos("SELECT escritorio, persona FROM tarea_para WHERE tarea=? AND reparto<>'sin' AND reparto_cuando IS NOT NULL", t):
            e = self.a.escritorio(x["escritorio"])
            with contextlib.suppress(Problema):
                self.p.puede(p, e)
                if e["dueno"] == x["persona"]:
                    res.append(x["escritorio"])
        return json.dumps(res)

    async def entregar(self, r):
        """Lo pulsa el alumnado: se copia ahora mismo su carpeta."""
        d, p = await self.cuerpo(r), self.quien(r)
        e = self.a.escritorio(str(d.get("escritorio", "")))
        if not e or e["dueno"] != p["id"]:
            raise Problema("Esa tarea no existe.", 404)
        self.p.puede(p, e, "entregar")
        x = self.a.uno("SELECT x.*, t.limite, t.titulo FROM tarea_para x JOIN tareas t ON t.id=x.tarea WHERE t.id=? AND x.escritorio=? AND t.estado='activa' AND t.recoge=1", r.match_info["id"], e["id"])
        if not x:
            raise Problema("Esa tarea no existe.", 404)
        if e["estado"] != "listo":
            raise Problema("Enciende tu escritorio para poder entregar.", 409)
        if x["reparto"] != "hecho":
            raise Problema("La tarea aún está llegando a tu escritorio.", 409)
        if x["entrega"] in ("pendiente", "copiando"):
            raise Problema("Ya se está entregando.", 409)
        if x["limite"] and time.time() > x["limite"] and x["lote"]:
            raise Problema("El plazo ha terminado y tu entrega ya está guardada.", 409)
        self.a.hacer("UPDATE tarea_para SET entrega='pendiente', entrega_aviso='', pide='alumno', pedida=? WHERE tarea=? AND escritorio=?", time.time(), x["tarea"], e["id"])
        self.espera.pop((x["tarea"], e["id"]), None)
        self.despachar()
        self.cambio()
        return web.json_response({"ok": True}, status=202)

    # Copias
    def despachar(self):
        """Pone en marcha lo pendiente de los escritorios encendidos. Una copia por escritorio y pocas a la vez."""
        if self.cerrando or len(self.copias) >= A_LA_VEZ:
            return
        ahora = time.monotonic()
        for x in self.a.todos("SELECT x.*, t.carpeta, t.titulo, t.recoge, t.autor, t.limite, e.uuid, e.generacion, e.encendido FROM tarea_para x JOIN tareas t ON t.id=x.tarea JOIN escritorios e ON e.id=x.escritorio "
                              "WHERE t.estado='activa' AND e.estado='listo' AND (x.reparto='pendiente' OR x.reparto='hecho' AND x.entrega='pendiente') ORDER BY t.creado, x.nombre LIMIT 400"):
            clave = (x["tarea"], x["escritorio"])
            if x["escritorio"] in self.copias or "archivos" in self.s.sin(x["escritorio"]) or self.espera.get(clave, (0, 0))[0] > ahora:
                continue
            que = "reparto" if x["reparto"] == "pendiente" else "entrega"
            self.copias[x["escritorio"]] = (x["tarea"], que)
            self.a.hacer(f"UPDATE tarea_para SET {que}='copiando' WHERE tarea=? AND escritorio=?", *clave)
            t = asyncio.create_task(self._copiar(x, que))
            self.s.tareas.add(t)
            t.add_done_callback(self.s.tareas.discard)
            if len(self.copias) >= A_LA_VEZ:
                return

    async def _copiar(self, x, que):
        clave = (x["tarea"], x["escritorio"])

        def poner(estado, aviso=""):
            self.a.hacer(f"UPDATE tarea_para SET {que}=?, {que}_aviso=? WHERE tarea=? AND escritorio=?", estado, aviso, *clave)
        try:
            await (self._repartir if que == "reparto" else self._recoger)(x)
            self.espera.pop(clave, None)
        except Mudo as err:                     # se apagó o no contesta: más tarde
            n = self.espera.get(clave, (0, 0))[1] + 1
            self.espera[clave] = (time.monotonic() + 5 * n, n)
            if n < INTENTOS or self.cerrando:
                poner("pendiente")
            else:
                poner("error", str(err))
                del self.espera[clave]
        except Problema as err:
            poner("error", str(err))
        except Exception:
            log.exception("tarea %s, escritorio %s", *clave)
            poner("error", "No se han podido copiar los archivos.")
        finally:
            self.copias.pop(x["escritorio"], None)
            self.despachar()
            self.cambio()

    async def _repartir(self, x):
        carpeta = self.carpeta / x["tarea"] / "archivos"
        l = [(f["ruta"], carpeta / f["archivo"], f["tamano"]) for f in self.a.todos("SELECT * FROM tarea_archivos WHERE tarea=? ORDER BY ruta", x["tarea"])]
        t = time.monotonic()
        await asyncio.to_thread(lambda: self.invitado(x["uuid"]).repartir(x["carpeta"], l, ENTREGAR if x["recoge"] else ""))
        log.info("reparto a %s: %s en %.1f s", x["escritorio"], mb(sum(f[2] for f in l)), time.monotonic() - t)
        e = self.a.escritorio(x["escritorio"])
        if not e or e["generacion"] != x["generacion"]:
            raise Mudo()                        # se restauró a mitad: hay que volver a llevarlo
        self.a.hacer("UPDATE tarea_para SET reparto='hecho', reparto_aviso='', reparto_cuando=?, reparto_generacion=? WHERE tarea=? AND escritorio=?", time.time(), e["generacion"], x["tarea"], x["escritorio"])
        if x["reparto_cuando"] is None:
            self.decir(x["persona"], self._autor(x), f"Tienes la carpeta «{x['carpeta']}» en tu escritorio." + (f" Deja tu trabajo en «{ENTREGAR}»." if x["recoge"] else ""))

    def _autor(self, x):
        return (self.a.uno("SELECT nombre FROM personas WHERE id=?", x["autor"]) or {"nombre": "Pupitre"})["nombre"]

    async def _recoger(self, x):
        self._sitio(archivos.MAX_ENTREGA)
        self.cambio()                           # la consola avisa de que se está recogiendo
        lote = uuid.uuid4().hex
        destino = self.carpeta / x["tarea"] / "entregas" / lote
        destino.mkdir(parents=True, mode=0o700)
        try:
            t = time.monotonic()
            l, fuera = await asyncio.to_thread(lambda: self.invitado(x["uuid"]).recoger(x["carpeta"], ENTREGAR, destino))
            log.info("recogida de %s: %s en %.1f s", x["escritorio"], mb(sum(f[2] for f in l)), time.monotonic() - t)
            aviso = f"Se han quedado fuera {fuera} con un nombre no válido." if fuera else ""
            if not l:                           # una carpeta vacía no borra lo que ya se había entregado
                await asyncio.to_thread(shutil.rmtree, destino, True)
                self.a.hacer("UPDATE tarea_para SET entrega=CASE WHEN lote IS NULL THEN 'vacia' ELSE 'hecho' END, entrega_aviso=? WHERE tarea=? AND escritorio=?",
                             aviso or (f"La carpeta «{ENTREGAR}» está vacía." if x["lote"] is None else "Ahora está vacía: se conserva la entrega anterior."), x["tarea"], x["escritorio"])
                return
            with self.a.cerrojo:
                self.a.hacer("BEGIN IMMEDIATE")
                try:
                    self.a.hacer("DELETE FROM entregas WHERE tarea=? AND escritorio=?", x["tarea"], x["escritorio"])
                    for ruta, sitio, _ in l:
                        self.a.hacer("INSERT INTO entregas VALUES(?,?,?,?)", x["tarea"], x["escritorio"], sitio.name, ruta)
                    self.a.hacer("UPDATE tarea_para SET entrega='hecho', entrega_aviso=?, entrega_cuando=?, entrega_por=?, entrega_pedida=?, entrega_encendido=?, n=?, bytes=?, lote=? WHERE tarea=? AND escritorio=?",
                                 aviso, time.time(), x["pide"], x["pedida"], x["encendido"], len(l), sum(f[2] for f in l), lote, x["tarea"], x["escritorio"])
                    self.a.hacer("COMMIT")
                except BaseException:
                    self.a.hacer("ROLLBACK")
                    raise
        except BaseException:
            await asyncio.to_thread(shutil.rmtree, destino, True)
            raise
        if x["lote"]:
            await asyncio.to_thread(shutil.rmtree, destino.parent / x["lote"], True)
        cuantos = "1 archivo" if len(l) == 1 else f"{len(l)} archivos"
        if x["pide"] == "alumno":
            self.a.anotar(x["usuario"], f"Entrega «{x['titulo']}», {cuantos}")
        else:
            self.decir(x["persona"], self._autor(x), f"Se ha recogido tu carpeta «{ENTREGAR}» de «{x['titulo']}»: {cuantos}.")

    def recogiendo(self, i):
        t = self.copias.get(i)
        return (self.a.uno("SELECT titulo FROM tareas WHERE id=?", t[0]) or {}).get("titulo") if t and t[1] == "entrega" else None

    # Descarga: un zip al vuelo, con una carpeta por persona
    async def descargar(self, r):
        """Las entregas en ZIP. En la dirección, escritorio para una sola."""
        t = self.la_tarea(self.quien(r), r.match_info["id"])
        solo, dia = r.query.get("escritorio"), time.strftime("%Y-%m-%d")
        raiz, usados, entradas = f"{t['carpeta']} {dia}", set(), []
        tabla = io.StringIO(newline="")
        w = csv.writer(tabla, delimiter=";")
        w.writerow(["Nombre", "Usuario", "Grupo", "Entrega", "Fecha", "Archivos"])
        for x in self.a.todos("SELECT * FROM tarea_para WHERE tarea=? ORDER BY grupo, nombre", t["id"]):
            if solo and x["escritorio"] != solo:
                continue
            w.writerow([celda(x["nombre"]), celda(x["usuario"]), celda(x["grupo"]), COMO[como(x, t["limite"])],
                        time.strftime("%d/%m/%Y %H:%M", time.localtime(x["entrega_cuando"])) if x["lote"] else "", x["n"]])
            if x["lote"]:
                suya = archivos.sin_repetir(limpio(f"{x['nombre']} ({x['usuario']})".replace("/", "-")), usados)
                entradas += [(f"{raiz}/{suya}/{f['ruta']}", self.carpeta / t["id"] / "entregas" / x["lote"] / f["archivo"], x["entrega_cuando"])
                             for f in self.a.todos("SELECT archivo, ruta FROM entregas WHERE tarea=? AND escritorio=? ORDER BY ruta", t["id"], x["escritorio"])]
        if not entradas:
            raise Problema("Aún no hay entregas que descargar.", 409)
        entradas.insert(0, (f"{raiz}/Resumen.csv", b"\xef\xbb\xbf" + tabla.getvalue().encode(), time.time()))
        self.anotar(r, f"Descarga las entregas de «{t['titulo']}»")
        res = web.StreamResponse(headers={"Content-Type": "application/zip", "Content-Disposition": f"attachment; filename*=UTF-8''{quote(raiz)}.zip"})
        await res.prepare(r)
        lee, escribe = os.pipe()

        def comprimir():
            with os.fdopen(escribe, "wb") as f:
                archivos.empaquetar(f, entradas)
        hilo = asyncio.create_task(asyncio.to_thread(comprimir))
        lector = asyncio.StreamReader(limit=1 << 18)
        tubo, _ = await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lector), os.fdopen(lee, "rb", 0))
        try:
            while dato := await lector.read(1 << 16):
                await res.write(dato)
            await hilo                          # si ha fallado, la descarga se corta: mejor eso que un zip que parece bueno
        finally:
            tubo.close()
            await asyncio.gather(hilo, return_exceptions=True)
        await res.write_eof()
        return res

    # Estado y mantenimiento
    def tareas_de(self, p, escritorio=None):
        """Las del alumnado, con lo que falta por entregar primero."""
        l = self.a.todos("SELECT t.id, t.titulo, t.detalle, t.carpeta, t.limite, t.recoge, t.creado, q.nombre de, x.escritorio, x.reparto, x.entrega, x.entrega_aviso, x.entrega_cuando, x.entrega_por, x.n "
                         "FROM tarea_para x JOIN tareas t ON t.id=x.tarea LEFT JOIN personas q ON q.id=t.autor "
                         "WHERE x.persona=? AND t.estado='activa' AND x.reparto<>'sin' AND (? IS NULL OR x.escritorio=?) ORDER BY t.creado DESC LIMIT 50", p["id"], escritorio, escritorio)
        return sorted(l, key=lambda x: (not x["recoge"] or x["entrega"] == "hecho", x["limite"] or 9e12))

    def estado_tareas(self, p, res):
        if not permisos.al_menos(p, "docente"):
            visibles = {e["id"] for e in res["escritorios"]}
            res["tareas"] = [t for t in self.tareas_de(p) if t["escritorio"] in visibles]
            return
        donde, args = permisos.alcance(p, "q")
        if p["rol"] == "docente":
            donde, args = f"({donde} OR t.despliegue IN (SELECT despliegue FROM codocentes WHERE persona=?))", [*args, p["id"]]
        res["tareas"] = self.a.todos(
            "SELECT t.id, t.titulo, t.detalle, t.creado, t.limite, t.recoge, t.despliegue, q.nombre autor, COUNT(x.escritorio) personas, SUM(x.reparto='hecho') repartidas, SUM(x.reparto='error') fallos, "
            "SUM(x.lote IS NOT NULL) entregadas, SUM(x.entrega IN('pendiente','copiando') OR x.reparto='copiando') en_curso, (SELECT COUNT(*) FROM tarea_archivos f WHERE f.tarea=t.id) archivos "
            f"FROM tareas t LEFT JOIN personas q ON q.id=t.autor LEFT JOIN tarea_para x ON x.tarea=t.id WHERE t.estado='activa' AND {donde} GROUP BY t.id ORDER BY t.creado DESC LIMIT 200", *args)

    def al_cambiar_tareas(self, e, antes):
        # Repetir el reparto nunca pisa lo que ya esté en la carpeta: da igual que el disco de ahora la tuviera.
        self.a.hacer("UPDATE tarea_para SET reparto='pendiente' WHERE escritorio=? AND reparto='hecho' AND reparto_generacion<>?", e["id"], e["generacion"])
        if e["estado"] == "listo":
            self.despachar()

    def al_borrar_tareas(self, e):
        self.a.hacer("UPDATE tarea_para SET reparto='sin' WHERE escritorio=? AND reparto<>'hecho'", e["id"])
        self.a.hacer("UPDATE tarea_para SET entrega='' WHERE escritorio=? AND entrega IN('pendiente','copiando')", e["id"])

    async def tarea_tareas(self):
        ahora = time.time()
        for t in self.a.todos("SELECT id, titulo, autor, limite FROM tareas WHERE estado='activa' AND recoge=1 AND cerrada=0 AND limite<=?", ahora):
            self.a.hacer("UPDATE tareas SET cerrada=1 WHERE id=?", t["id"])
            autor = self.a.uno("SELECT * FROM personas WHERE id=?", t["autor"])
            if not autor:
                continue
            n = self.a.hacer("UPDATE tarea_para SET entrega='pendiente', pide='limite', pedida=? WHERE tarea=? AND escritorio IN(SELECT value FROM json_each(?)) AND lote IS NULL AND entrega NOT IN('pendiente','copiando')", t["limite"], t["id"], self._suyas(autor, t["id"])).rowcount
            self.a.anotar("portal", f"Termina el plazo de «{t['titulo']}»: recoge {plural(n)}")
            self.cambio()
        for t in self.a.todos("SELECT id FROM tareas WHERE estado='borrador' AND creado<?", ahora - 86400):
            self.a.hacer("DELETE FROM tareas WHERE id=?", t["id"])
            await asyncio.to_thread(shutil.rmtree, self.carpeta / t["id"], True)
        self.despachar()
