"""Prácticas: enunciado, plantilla y criterios que se comprueban dentro del escritorio. Se reparten con un despliegue.
Un reparto se queda con una copia de los criterios: cambiar la práctica no cambia lo ya repartido hasta que el docente lo pide.
La nota siempre es propuesta: la aprueba una persona, de una en una, y el alumnado solo ve la copia que se publicó."""
import asyncio, collections, concurrent.futures, functools, hashlib, json, logging, time, uuid
from urllib.parse import quote
from aiohttp import web
from . import Parte
from .. import csvs, permisos, windows
from ..almacen import Problema, texto
from ..archivos import limpio, plural
from ..comprobaciones import TIPOS, ejecutar, parrafo, puntuar, revisar
from ..despliegues import OCULTO
from ..web import API, PERSONA, cuerpo, en_persona, solo

log = logging.getLogger("vdi")
FORMATO, VERSION = "pupitre-practica", 1
A_LA_VEZ, ESPERA_ARRANQUE, MAX_PROPUESTAS = 4, 240, 20
# estado: '' (sin corregir), encender (espera turno), encendiendo, espera, corrigiendo, hecha, apagado, error
# encendido: lo hemos iniciado nosotros para corregir, así que después se para
ESQUEMA = """
CREATE TABLE IF NOT EXISTS practicas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, enunciado TEXT NOT NULL DEFAULT '', plantilla TEXT, criterios TEXT NOT NULL DEFAULT '[]',
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL, cambiado REAL NOT NULL, revisar INTEGER NOT NULL DEFAULT 0, pasadas TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS practica_repartos(id TEXT PRIMARY KEY, practica TEXT REFERENCES practicas(id) ON DELETE SET NULL, titulo TEXT NOT NULL, enunciado TEXT NOT NULL, criterios TEXT NOT NULL,
  despliegue TEXT NOT NULL, pieza TEXT NOT NULL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL,
  ver_criterios INTEGER NOT NULL DEFAULT 1, comprobar INTEGER NOT NULL DEFAULT 0, por_minuto INTEGER NOT NULL DEFAULT 3);
CREATE INDEX IF NOT EXISTS practica_repartos_de ON practica_repartos(despliegue, pieza);
CREATE TABLE IF NOT EXISTS practica_alumnos(reparto TEXT NOT NULL REFERENCES practica_repartos(id) ON DELETE CASCADE, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL, escritorio TEXT, estado TEXT NOT NULL DEFAULT '', aviso TEXT NOT NULL DEFAULT '', encendido INTEGER NOT NULL DEFAULT 0,
  cuando REAL, resultados TEXT, nota REAL, comentario TEXT NOT NULL DEFAULT '', aprobada REAL, publicado TEXT, propia TEXT, intentos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(reparto,persona));
CREATE INDEX IF NOT EXISTS practica_alumnos_de ON practica_alumnos(persona);
CREATE TABLE IF NOT EXISTS practica_propuestas(id TEXT PRIMARY KEY, practica TEXT REFERENCES practicas(id) ON DELETE CASCADE, reparto TEXT REFERENCES practica_repartos(id) ON DELETE CASCADE,
  persona INTEGER, de TEXT NOT NULL, usuario TEXT NOT NULL, motivo TEXT NOT NULL DEFAULT '', datos TEXT NOT NULL, creado REAL NOT NULL);
"""
EN_MARCHA = ("encender", "encendiendo", "espera", "corrigiendo")
SQL_EN_MARCHA = "('encender','encendiendo','espera','corrigiendo')"


def huella(x):
    """Cambia si cambia lo que se comprueba: una prueba hecha con otra orden ya no dice nada."""
    return hashlib.sha256(json.dumps(x["comprobacion"], sort_keys=True).encode()).hexdigest()[:16]


def lleva_ordenes(criterios):
    return any(x["comprobacion"]["tipo"] == "orden" for x in criterios)


class Modulo(Parte):
    esquema, cada = ESQUEMA, 2

    def __init__(self, portal):
        super().__init__(portal)
        self.hilos = concurrent.futures.ThreadPoolExecutor(2 * A_LA_VEZ, "practicas")      # propios: una clase lenta no deja sin hilos al portal
        self.turnos = {"docente": asyncio.Semaphore(A_LA_VEZ), "alumno": asyncio.Semaphore(A_LA_VEZ)}      # el alumnado no hace esperar a quien corrige
        self.cerrando, self.curso, self.desde = False, set(), {}
        self.pruebas, self.propias, self.veces = {}, set(), {}

    @property
    def clase(self):
        return self.p.por_nombre["clase"]

    def rutas(self):
        g, d = functools.partial(solo, "alumno"), functools.partial(solo, "docente")
        return [web.get("/api/practicas", d(self.lista)), web.post("/api/practicas", d(self.nueva)), web.get("/api/practicas/tipos", d(self.tipos)), web.post("/api/practicas/importar", d(self.importar)),
                web.get("/api/practicas/{id}", d(self.ver)), web.post("/api/practicas/{id}", d(self.editar)), web.delete("/api/practicas/{id}", d(self.borrar)),
                web.get("/api/practicas/{id}/exportar", d(self.exportar)), web.post("/api/practicas/{id}/duplicar", d(self.duplicar)), web.post("/api/practicas/{id}/revisada", d(en_persona(self.revisada))),
                web.get("/api/practicas/{id}/prueba", d(self.prueba_ver)), web.post("/api/practicas/{id}/probar", d(self.probar)), web.post("/api/practicas/{id}/repartir", d(self.repartir)),
                web.post("/api/practicas/{id}/propuestas", d(self.proponer_criterios)),
                web.get("/api/repartos/mios", g(self.mios)), web.post("/api/repartos/{id}/comprobar", g(self.comprobar)),
                web.get("/api/repartos/{id}", d(self.reparto_ver)), web.delete("/api/repartos/{id}", d(self.reparto_borrar)), web.get("/api/repartos/{id}/notas.csv", d(self.notas)),
                web.get(r"/api/repartos/{id}/personas/{persona:\d{1,12}}", d(self.persona_ver)),
                web.post("/api/repartos/{id}/corregir", d(self.corregir_clase)), web.post("/api/repartos/{id}/parar", d(self.parar)), web.post("/api/repartos/{id}/opciones", d(self.opciones)),
                web.post("/api/repartos/{id}/actualizar", d(self.actualizar)), web.post("/api/repartos/{id}/propuestas", d(self.proponer_comentario)),
                web.post("/api/repartos/{id}/aprobar", d(en_persona(self.aprobar))), web.post("/api/repartos/{id}/publicar", d(en_persona(self.publicar))), web.post("/api/repartos/{id}/retirar", d(en_persona(self.retirar))),
                web.post("/api/propuestas/{id}/aceptar", d(en_persona(self.aceptar))), web.post("/api/propuestas/{id}/descartar", d(self.descartar))]

    # ---- Para otras partes
    def invitado(self, uuid_):
        return windows.invitado(self.a, self.m, uuid_, lambda: not self.cerrando)

    async def corregir(self, escritorio, practica, turno="docente"):
        """Ejecuta los criterios en un escritorio encendido y devuelve {criterios, puntos, maximo, propuesta, dudas}. No guarda nada.
        escritorio y practica: su fila o su identificador; o una lista de criterios ya revisada. Los permisos los mira quien llama."""
        e = self.a.escritorio(escritorio) if isinstance(escritorio, str) else escritorio
        if isinstance(practica, str):
            practica = self.a.uno("SELECT * FROM practicas WHERE id=?", practica)
        if not e or practica is None:
            raise Problema("Esa práctica o ese escritorio ya no existen.", 404)
        l = practica if isinstance(practica, list) else practica["criterios"]
        l = json.loads(l) if isinstance(l, str) else l
        if e["estado"] != "listo":
            raise Problema("El escritorio está parado. Inícialo para poder comprobarlo.", 409)
        if windows.es(e) and e["windows"] != "preparado":
            raise Problema("Para comprobar un Windows hay que prepararlo antes con su CD.", 409)
        async with self.turnos[turno]:
            r = await asyncio.get_running_loop().run_in_executor(self.hilos, ejecutar, lambda: self.invitado(e["uuid"]), l)
        return {"criterios": r, **puntuar(l, r)}

    def tarea_suelta(self, corutina):
        t = asyncio.create_task(corutina)
        self.s.tareas.add(t)
        t.add_done_callback(self.s.tareas.discard)

    # ---- Prácticas
    def la_practica(self, p, i):
        x = self.a.uno("SELECT * FROM practicas WHERE id=?", i if isinstance(i, str) else "")
        if not x or not (p["rol"] == "admin" or x["autor"] is not None and permisos.alcanza(self.a, p, x["autor"])):
            raise Problema("Esa práctica no existe.", 404)
        return {**x, "criterios": json.loads(x["criterios"])}

    def _leer(self, p, d, antes=None):
        titulo, enunciado, criterios = texto(d.get("titulo"), "el título", 60), parrafo(d.get("enunciado") or "", "el enunciado", 20000), revisar(d.get("criterios") or [])
        t = d.get("plantilla") or None
        if t and t != (antes or {}).get("plantilla"):
            t = self.p.usable(p, t)["id"]
        if len(json.dumps(criterios)) > 120000:
            raise Problema("Los criterios ocupan demasiado. Acorta las órdenes.")
        return titulo, enunciado, t, criterios

    def _guardar(self, p, titulo, enunciado, t, criterios, dudoso):
        i = uuid.uuid4().hex[:12]
        self.a.hacer("INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado,revisar) VALUES(?,?,?,?,?,?,?,?,?)",
                     i, titulo, enunciado, t, json.dumps(criterios), p["id"], time.time(), time.time(), int(bool(dudoso) and lleva_ordenes(criterios)))
        return i

    async def tipos(self, r):
        """Qué se puede comprobar y qué campos lleva cada comprobación"""
        return web.json_response([{"tipo": k, "titulo": t, "campos": c} for k, (t, c) in TIPOS.items()])

    async def lista(self, r):
        """Tus prácticas y lo que tienes repartido"""
        p = r[PERSONA]
        donde, args = permisos.alcance(p, "q")
        l = self.a.todos("SELECT x.id, x.titulo, x.plantilla, x.criterios, x.creado, x.cambiado, x.revisar, x.autor, q.nombre autor_nombre, t.nombre plantilla_nombre, (SELECT COUNT(*) FROM practica_propuestas s WHERE s.practica=x.id) propuestas "
                         f"FROM practicas x LEFT JOIN personas q ON q.id=x.autor LEFT JOIN plantillas t ON t.id=x.plantilla WHERE {donde} ORDER BY x.cambiado DESC LIMIT 300", *args)
        for x in l:
            c = json.loads(x.pop("criterios"))
            x.update(n=len(c), maximo=round(sum(y["puntos"] for y in c), 2))
        res = []
        for x in self.a.todos("SELECT * FROM practica_repartos ORDER BY creado DESC LIMIT 1000"):
            d = self._gobernado(p, x)
            if d is None:
                continue
            n = self.a.uno(f"SELECT COUNT(cuando) corregidas, SUM(aprobada IS NOT NULL) aprobadas, SUM(publicado IS NOT NULL) publicadas, SUM(estado IN {SQL_EN_MARCHA}) en_marcha FROM practica_alumnos WHERE reparto=?", x["id"])
            res.append({**{k: x[k] for k in ("id", "titulo", "creado", "practica")}, "despliegue": d.get("id"), "para": d.get("nombre", ""), "personas": len(self.personas(x)), **{k: v or 0 for k, v in n.items()}})
        return web.json_response({"practicas": l, "repartos": res})

    async def nueva(self, r):
        """Crea una práctica: titulo, enunciado, plantilla y criterios [{texto, puntos, oculto, pista, tiempo, comprobacion: {tipo, …}}]"""
        p = r[PERSONA]
        x = self._leer(p, await cuerpo(r))
        i = self._guardar(p, *x, r[API])
        self.p.anotar(r, f"Crea la práctica «{x[0]}»")
        return web.json_response({"id": i}, status=201)

    async def ver(self, r):
        """Una práctica con sus criterios, lo que dieron sus pruebas y las propuestas pendientes"""
        x = self.la_practica(r[PERSONA], r.match_info["id"])
        return web.json_response({**{k: x[k] for k in ("id", "titulo", "enunciado", "plantilla", "criterios", "revisar", "cambiado")}, "pasadas": self._pasadas(x), "propuestas": self._propuestas("practica=?", x["id"])})

    async def editar(self, r):
        """Cambia una práctica entera. Lo ya repartido sigue igual hasta que se actualice"""
        p, d = r[PERSONA], await cuerpo(r)
        antes = self.la_practica(p, r.match_info["id"])
        titulo, enunciado, t, criterios = self._leer(p, d, antes)
        if type(d.get("cambiado")) in (int, float) and d["cambiado"] != antes["cambiado"]:
            raise Problema("Esta práctica ha cambiado mientras la editabas. Ciérrala y vuelve a abrirla.", 409)
        # Con una clave de API nadie ha leído las órdenes: queda pendiente si trae alguna que no estaba.
        ya = {huella(x) for x in antes["criterios"]}
        dudoso = antes["revisar"] or r[API] and any(huella(x) not in ya for x in criterios if x["comprobacion"]["tipo"] == "orden")
        self.a.hacer("UPDATE practicas SET titulo=?, enunciado=?, plantilla=?, criterios=?, cambiado=?, revisar=? WHERE id=?",
                     titulo, enunciado, t, json.dumps(criterios), time.time(), int(bool(dudoso) and lleva_ordenes(criterios)), antes["id"])
        self.p.anotar(r, f"Cambia la práctica «{titulo}»")
        return web.json_response({"ok": True})

    async def borrar(self, r):
        """Elimina una práctica. Lo que ya está repartido se queda"""
        x = self.la_practica(r[PERSONA], r.match_info["id"])
        self.a.hacer("DELETE FROM practicas WHERE id=?", x["id"])
        self.p.anotar(r, f"Elimina la práctica «{x['titulo']}»")
        return web.json_response({"ok": True})

    async def duplicar(self, r):
        """Copia una práctica para cambiarla sin tocar la primera"""
        p, x = r[PERSONA], self.la_practica(r[PERSONA], r.match_info["id"])
        titulo = x["titulo"][:52] + " (copia)"
        i = self._guardar(p, titulo, x["enunciado"], x["plantilla"], x["criterios"], x["revisar"])
        self.p.anotar(r, f"Crea la práctica «{titulo}»")
        return web.json_response({"id": i}, status=201)

    async def revisada(self, r):
        x = self.la_practica(r[PERSONA], r.match_info["id"])
        self.a.hacer("UPDATE practicas SET revisar=0 WHERE id=?", x["id"])
        self.p.anotar(r, f"Da por revisadas las órdenes de «{x['titulo']}»")
        return web.json_response({"ok": True})

    async def exportar(self, r):
        """La práctica en un archivo JSON para compartirla. Lleva las órdenes: no es para el alumnado"""
        x = self.la_practica(r[PERSONA], r.match_info["id"])
        t = self.a.uno("SELECT nombre FROM plantillas WHERE id=?", x["plantilla"])
        d = {"formato": FORMATO, "version": VERSION, "titulo": x["titulo"], "enunciado": x["enunciado"], "plantilla": t and t["nombre"],
             "criterios": [{k: v for k, v in c.items() if k != "id"} for c in x["criterios"]]}
        return web.Response(text=json.dumps(d, ensure_ascii=False, indent=2), content_type="application/json",
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(limpio(x['titulo'].replace('/', '-')) or 'practica')}.pupitre.json"})

    async def importar(self, r):
        """Crea una práctica a partir de un archivo exportado"""
        p, d = r[PERSONA], await cuerpo(r)
        if d.get("formato") != FORMATO:
            raise Problema("Ese archivo no es una práctica de Pupitre.")
        if type(d.get("version")) is not int or d["version"] < 1:
            raise Problema("Ese archivo está dañado: no dice su versión.")
        if d["version"] > VERSION:
            raise Problema("Esa práctica es de una versión más nueva de Pupitre. Actualiza Pupitre para importarla.")
        nombre = d.get("plantilla") if isinstance(d.get("plantilla"), str) else None
        t = nombre and next((t for t in self.a.todos("SELECT * FROM plantillas WHERE nombre=? AND estado='lista' AND activa=1 ORDER BY creado DESC", nombre)
                             if permisos.accesible(self.a, p, "plantilla", t["id"], t["dueno"])), None)
        x = self._leer(p, {**d, "plantilla": t and t["id"]})
        i = self._guardar(p, *x, True)
        self.p.anotar(r, f"Importa la práctica «{x[0]}»")
        return web.json_response({"id": i, "aviso": f"No tienes la plantilla «{nombre[:60]}»: elige otra." if nombre and not t else ""}, status=201)

    # ---- Probar antes de repartir: recién creado el escritorio no debería cumplirse nada; resuelto, todo
    def _pasadas(self, x):
        """{vacia|resuelta: {cuando, criterios: {id: pasa}}}, sin lo que se probó con otra comprobación."""
        ahora = {c["id"]: huella(c) for c in x["criterios"]}
        return {k: {"cuando": v["cuando"], "criterios": {i: pasa for i, (h, pasa) in v["criterios"].items() if ahora.get(i) == h}} for k, v in json.loads(x["pasadas"]).items()}

    async def probar(self, r):
        """Comprueba la práctica en un escritorio tuyo encendido: escritorio y pasada (vacia o resuelta)"""
        p, d = r[PERSONA], await cuerpo(r)
        x, e, pasada = self.la_practica(p, r.match_info["id"]), self.a.escritorio(str(d.get("escritorio", ""))), d.get("pasada", "resuelta")
        if not e or e["dueno"] != p["id"]:
            raise Problema("Elige un escritorio tuyo.", 404)
        self.p.puede(p, e)
        if pasada not in ("vacia", "resuelta"):
            raise Problema("Elige cómo está el escritorio: recién creado o resuelto.")
        if not x["criterios"]:
            raise Problema("Añade antes algún criterio.", 409)
        if e["estado"] != "listo":
            raise Problema("Inicia ese escritorio y espera a que esté listo.", 409)
        clave = (x["id"], p["id"])
        if (self.pruebas.get(clave) or {}).get("estado") == "probando":
            raise Problema("Ya se está probando.", 409)
        base = {"pasada": pasada, "escritorio": e["id"], "cuando": time.time()}
        self.pruebas[clave] = {**base, "estado": "probando"}

        async def prueba():
            try:
                res = {**base, "estado": "hecha", **await self.corregir(e, x)}
                y = self.a.uno("SELECT pasadas FROM practicas WHERE id=?", x["id"])
                if y:
                    pasa = {c["id"]: c["pasa"] for c in res["criterios"]}
                    guardar = {**json.loads(y["pasadas"]), pasada: {"cuando": base["cuando"], "criterios": {c["id"]: [huella(c), pasa[c["id"]]] for c in x["criterios"]}}}
                    self.a.hacer("UPDATE practicas SET pasadas=? WHERE id=?", json.dumps(guardar), x["id"])
            except Problema as err:
                res = {**base, "estado": "error", "aviso": str(err)}
            except Exception:
                log.exception("prueba de %s", x["id"])
                res = {**base, "estado": "error", "aviso": "No se ha podido probar."}
            self.pruebas[clave] = res
        self.tarea_suelta(prueba())
        self.p.anotar(r, f"Prueba la práctica «{x['titulo']}» en «{e['nombre']}»")
        return web.json_response({"ok": True}, status=202)

    async def prueba_ver(self, r):
        """Cómo va tu última prueba de esta práctica"""
        x = self.la_practica(r[PERSONA], r.match_info["id"])
        return web.json_response({**(self.pruebas.get((x["id"], r[PERSONA]["id"])) or {"estado": ""}), "pasadas": self._pasadas(x)})

    # ---- Repartos
    def _gobernado(self, p, x):
        """El despliegue, {} si ya no existe y la práctica es suya, o None si no puede ver nada."""
        d = self.a.uno("SELECT * FROM despliegues WHERE id=?", x["despliegue"])
        if d:
            return d if self.clase.gobierna(p, d) else None
        return {} if p["rol"] == "admin" or x["autor"] is not None and permisos.alcanza(self.a, p, x["autor"]) else None

    def el_reparto(self, p, i, manda=False):
        """manda: hace falta seguir mandando sobre sus escritorios, no solo haberlo repartido."""
        x = self.a.uno("SELECT * FROM practica_repartos WHERE id=?", i)
        d = self._gobernado(p, x) if x else None
        if d is None:
            raise Problema("Esa práctica no existe.", 404)
        if manda and (not d or d["borrando"]):
            raise Problema("Los escritorios de esta práctica ya no existen.", 409)
        return {**x, "criterios": json.loads(x["criterios"]), "d": d}

    def destinos(self, x):
        return self.a.todos("SELECT e.*, p.nombre duena, p.usuario, p.grupo FROM escritorios e JOIN personas p ON p.id=e.dueno "
                            "WHERE e.despliegue=? AND e.pieza=? AND e.estado NOT IN('papelera','desechando') ORDER BY p.grupo, p.nombre", x["despliegue"], x["pieza"])

    def personas(self, x):
        """Todo el mundo: con escritorio, sin él todavía, o con resultados de uno que ya no está."""
        nadie = {"estado": "", "aviso": "", "cuando": None, "resultados": None, "nota": None, "comentario": "", "aprobada": None, "publicado": None, "propia": None, "intentos": 0, "escritorio": None}
        filas = {f["persona"]: f for f in self.a.todos("SELECT * FROM practica_alumnos WHERE reparto=?", x["id"])}
        for q in self.clase.gente(x["despliegue"]):
            filas.setdefault(q["id"], {**nadie, "persona": q["id"], "nombre": q["nombre"], "usuario": q["usuario"], "grupo": q["grupo"]})
        for e in self.destinos(x):
            f = filas.setdefault(e["dueno"], {**nadie, "persona": e["dueno"], "nombre": e["duena"], "usuario": e["usuario"], "grupo": e["grupo"]})
            f["maquina"], f["maquina_estado"] = e["id"], e["estado"]
        return sorted(filas.values(), key=lambda f: (f["grupo"], f["nombre"]))

    async def repartir(self, r):
        """Reparte la práctica: a un despliegue que ya existe (despliegue) o creando uno (para, ram, cpu, red, encender). Además ver_criterios, comprobar y por_minuto"""
        p, d = r[PERSONA], await cuerpo(r)
        x = self.la_practica(p, r.match_info["id"])
        if not x["criterios"]:
            raise Problema("Añade antes algún criterio.", 409)
        self._sin_revisar(x)
        op, res = self._opciones(d), {"hechos": 0, "fallos": []}
        if d.get("despliegue"):
            i = self.clase.el_despliegue(p, d["despliegue"])["id"]
            piezas = [z["id"] for z in self.a.todos("SELECT id FROM despliegue_piezas WHERE despliegue=? ORDER BY creado", i)]
            pieza = d.get("pieza") or piezas[0]
            if pieza not in piezas:
                raise Problema("Elige uno de los escritorios de ese despliegue.")
            if self.a.uno("SELECT 1 FROM practica_repartos WHERE practica=? AND pieza=?", x["id"], pieza):
                raise Problema("Esta práctica ya está repartida ahí.", 409)
        else:
            if not x["plantilla"]:
                raise Problema("Elige antes la plantilla de la práctica.", 409)
            i, res = self.clase.desplegar(p, {"nombre": x["titulo"][:50], "para": d.get("para"), "piezas": [{"nombre": x["titulo"][:40], "plantilla": x["plantilla"], **{k: d.get(k) for k in ("ram", "cpu", "red")}}],
                                              "restaurable": d.get("restaurable") is not False, "encender": d.get("encender") is True})
            pieza = self.a.uno("SELECT id FROM despliegue_piezas WHERE despliegue=?", i)["id"]
        n = self._repartida(p, x, i, pieza, op)
        self.p.anotar(r, f"Reparte la práctica «{x['titulo']}»" + (f", {plural(res['hechos'])}" if res["hechos"] else ""))
        return web.json_response({"id": n, **res}, status=201)

    def _repartida(self, p, x, despliegue, pieza, op):
        n = uuid.uuid4().hex[:12]
        self.a.hacer("INSERT INTO practica_repartos(id,practica,titulo,enunciado,criterios,despliegue,pieza,autor,creado,ver_criterios,comprobar,por_minuto) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     n, x["id"], x["titulo"], x["enunciado"], json.dumps(x["criterios"]), despliegue, pieza, p["id"], time.time(), *op)
        return n

    # Enlazarla en Moodle: se reparte sola a quien vaya entrando
    def enlazables(self, p):
        donde, args = permisos.alcance(p, "q")
        return [{"tipo": "practica", "clase": "Una práctica, con su corrección", "id": x["id"], "titulo": x["titulo"], "detalle": "Con " + x["t"]} for x in self.a.todos(
            f"SELECT x.id, x.titulo, t.nombre t FROM practicas x JOIN personas q ON q.id=x.autor JOIN plantillas t ON t.id=x.plantilla AND t.estado='lista' WHERE x.revisar=0 AND x.criterios<>'[]' AND {donde} ORDER BY x.cambiado DESC LIMIT 300", *args)]

    def para_enlazar(self, p, i):
        """La práctica, si se puede repartir ahora."""
        x = self.la_practica(p, i)
        if not x["criterios"] or not x["plantilla"]:
            raise Problema("A esta práctica le falta la plantilla o algún criterio.", 409)
        self._sin_revisar(x)
        return x

    def enlazar(self, p, x, despliegue, pieza):
        return self._repartida(p, x, despliegue, pieza, self._opciones({"comprobar": True}))

    @staticmethod
    def _sin_revisar(x):
        if x["revisar"]:
            raise Problema("Esta práctica trae órdenes que nadie ha revisado. Ábrela en el portal, léelas y confírmalo antes de usarla con la clase.", 409)

    @staticmethod
    def _opciones(d):
        n = d.get("por_minuto", 3)
        if type(n) is not int or not 1 <= n <= 10:
            raise Problema("Los intentos por minuto van de 1 a 10.")
        ver = d.get("ver_criterios") is not False
        return int(ver), int(ver and d.get("comprobar") is True), n

    async def reparto_ver(self, r):
        """La tabla de la clase: cada persona, sus criterios, la nota propuesta y la aprobada"""
        x = self.el_reparto(r[PERSONA], r.match_info["id"])
        practica = self.a.uno("SELECT criterios, enunciado, titulo FROM practicas WHERE id=?", x["practica"])
        pend, gente = collections.Counter(s["persona"] for s in self.a.todos("SELECT persona FROM practica_propuestas WHERE reparto=?", x["id"])), []
        for f in self.personas(x):
            res = json.loads(f["resultados"] or "[]")
            gente.append({**{k: f[k] for k in ("persona", "nombre", "usuario", "grupo", "estado", "aviso", "cuando", "nota", "aprobada", "intentos")}, "escritorio": f.get("maquina"), "escritorio_estado": f.get("maquina_estado"),
                          "pasa": {c["id"]: c["pasa"] for c in res}, **(puntuar(x["criterios"], res) if f["cuando"] else {"puntos": None, "propuesta": None, "dudas": 0}),
                          "publicada": bool(f["publicado"]), "sin_publicar": self._por_publicar(x, f), "propuestas": pend[f["persona"]]})
        return web.json_response({**{k: x[k] for k in ("id", "titulo", "enunciado", "criterios", "creado", "ver_criterios", "comprobar", "por_minuto", "practica")}, "despliegue": x["d"].get("id"), "para": x["d"].get("nombre", ""),
                                  "atrasada": bool(practica) and (json.loads(practica["criterios"]), practica["enunciado"], practica["titulo"]) != (x["criterios"], x["enunciado"], x["titulo"]),
                                  "maximo": puntuar(x["criterios"], [])["maximo"], "personas": gente})

    def _de(self, x, persona):
        f = next((f for f in self.personas(x) if type(persona) is int and f["persona"] == persona), None)
        if not f:
            raise Problema("Esa persona no tiene esta práctica.", 404)
        return f

    async def persona_ver(self, r):
        """Los resultados de una persona, con sus pruebas. «salida» la escribe su escritorio: no es de fiar"""
        x = self.el_reparto(r[PERSONA], r.match_info["id"])
        f = self._de(x, int(r.match_info["persona"]))
        res = json.loads(f["resultados"] or "[]")
        return web.json_response({**{k: f[k] for k in ("persona", "nombre", "usuario", "grupo", "estado", "aviso", "cuando", "nota", "comentario", "aprobada", "intentos")}, "escritorio": f.get("maquina"), "escritorio_estado": f.get("maquina_estado"),
                                  "resultados": res, **(puntuar(x["criterios"], res) if f["cuando"] else {}), "propia": json.loads(f["propia"] or "null"), "publicado": json.loads(f["publicado"] or "null"),
                                  "sin_publicar": self._por_publicar(x, f), "propuestas": self._propuestas("reparto=? AND persona=?", x["id"], f["persona"])})

    async def reparto_borrar(self, r):
        """Quita una práctica repartida con sus resultados y notas. Los escritorios se quedan"""
        x = self.el_reparto(r[PERSONA], r.match_info["id"])
        for f in self.a.todos("SELECT * FROM practica_alumnos WHERE reparto=? AND encendido=1", x["id"]):
            self._soltar(f)
        self.a.hacer("DELETE FROM practica_repartos WHERE id=?", x["id"])
        self.p.anotar(r, f"Elimina la práctica repartida «{x['titulo']}» y sus notas")
        return web.json_response({"ok": True})

    async def opciones(self, r):
        """Qué ve y qué puede hacer el alumnado: ver_criterios, comprobar y por_minuto"""
        x = self.el_reparto(r[PERSONA], r.match_info["id"])
        self.a.hacer("UPDATE practica_repartos SET ver_criterios=?, comprobar=?, por_minuto=? WHERE id=?", *self._opciones(await cuerpo(r)), x["id"])
        self.p.anotar(r, f"Cambia las opciones de «{x['titulo']}»")
        return web.json_response({"ok": True})

    async def actualizar(self, r):
        """Lleva al reparto el enunciado y los criterios que tiene ahora la práctica. Hay que volver a corregir"""
        p = r[PERSONA]
        x = self.el_reparto(p, r.match_info["id"], True)
        y = self.la_practica(p, x["practica"])
        self._sin_revisar(y)
        if not y["criterios"]:
            raise Problema("La práctica se ha quedado sin criterios.", 409)
        if self.a.uno(f"SELECT 1 FROM practica_alumnos WHERE reparto=? AND estado IN {SQL_EN_MARCHA}", x["id"]):
            raise Problema("Se está corrigiendo. Espera a que termine o párala.", 409)
        self.a.a_la_vez(("UPDATE practica_repartos SET titulo=?, enunciado=?, criterios=? WHERE id=?", y["titulo"], y["enunciado"], json.dumps(y["criterios"]), x["id"]),
                        ("UPDATE practica_alumnos SET estado='', aviso='', cuando=NULL, resultados=NULL, propia=NULL, aprobada=NULL WHERE reparto=?", x["id"]))
        self.p.anotar(r, f"Actualiza la práctica repartida «{y['titulo']}»")
        return web.json_response({"ok": True})

    # ---- Corregir a la clase
    def _apuntar(self, i, persona, nombre, usuario, grupo):
        self.a.hacer("INSERT OR IGNORE INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) VALUES(?,?,?,?,?)", i, persona, nombre, usuario, grupo)

    async def corregir_clase(self, r):
        """Corrige a toda la clase, o solo a personas [números]. encender: inicia los parados por turnos y los vuelve a parar"""
        p, d = r[PERSONA], await cuerpo(r)
        x, estas = self.el_reparto(p, r.match_info["id"], True), d.get("personas")
        if estas is not None:
            self._elegidas(d)
        hechos, parados = 0, 0
        for e in self.destinos(x):
            if estas is not None and e["dueno"] not in estas:
                continue
            self._apuntar(x["id"], e["dueno"], e["duena"], e["usuario"], e["grupo"])
            if self.a.uno("SELECT estado FROM practica_alumnos WHERE reparto=? AND persona=?", x["id"], e["dueno"])["estado"] in EN_MARCHA:
                continue
            estado, aviso = {"listo": ("espera", ""), "arrancando": ("encendiendo", "")}.get(e["estado"], ("error", "Su escritorio está ocupado. Corrígelo dentro de un momento."))
            if e["estado"] in ("apagado", "error"):
                estado, aviso = ("encender", "") if d.get("encender") is True else ("apagado", "Su escritorio está parado: no se ha corregido.")
            hechos, parados = hechos + (estado in EN_MARCHA), parados + (estado == "apagado")
            self.desde.pop((x["id"], e["dueno"]), None)
            self.a.hacer("UPDATE practica_alumnos SET estado=?, aviso=?, escritorio=?, nombre=?, grupo=? WHERE reparto=? AND persona=?", estado, aviso, e["id"], e["duena"], e["grupo"], x["id"], e["dueno"])
        self.p.anotar(r, f"Corrige la práctica «{x['titulo']}», {plural(hechos)}")
        self.despachar()
        return web.json_response({"hechos": hechos, "parados": parados}, status=202)

    async def parar(self, r):
        """Deja de corregir lo que aún no ha empezado"""
        x = self.el_reparto(r[PERSONA], r.match_info["id"])
        l = self.a.todos("SELECT * FROM practica_alumnos WHERE reparto=? AND estado IN('encender','encendiendo','espera')", x["id"])
        for f in l:
            self._poner(f, "hecha" if f["cuando"] else "")
            self._soltar(f)
        return web.json_response({"hechos": len(l)})

    def _poner(self, f, estado, aviso=""):
        self.a.hacer("UPDATE practica_alumnos SET estado=?, aviso=? WHERE reparto=? AND persona=?", estado, aviso, f["reparto"], f["persona"])

    def _soltar(self, f):
        """Lo que se encendió para corregir se para, salvo que alguien lo haya abierto entretanto."""
        self.a.hacer("UPDATE practica_alumnos SET encendido=0 WHERE reparto=? AND persona=?", f["reparto"], f["persona"])
        e = f["encendido"] and self.a.escritorio(f["escritorio"])
        if e and e["estado"] in ("listo", "arrancando") and not self.s.mirando.get(e["id"]):
            try:
                self.s.apagar(e["id"])
            except Problema as err:
                log.info("parar %s tras corregir: %s", e["id"], err)

    def despachar(self):
        """Un paso de cada corrección pendiente. Se llama cada dos segundos y cuando algo cambia."""
        if self.cerrando:
            return
        ahora = time.monotonic()
        filas = self.a.todos("SELECT f.*, x.criterios, x.despliegue, x.pieza FROM practica_alumnos f JOIN practica_repartos x ON x.id=f.reparto "
                             f"WHERE f.estado IN {SQL_EN_MARCHA} ORDER BY x.creado, f.nombre")
        for f in filas:
            clave = (f["reparto"], f["persona"])
            if clave in self.curso:
                continue
            e = self.a.escritorio(f["escritorio"])
            if not e or (e["dueno"], e["despliegue"], e["pieza"]) != (f["persona"], f["despliegue"], f["pieza"]) or e["estado"] in ("papelera", "desechando"):
                self._poner(f, "error", "Su escritorio ya no está.")
                self.a.hacer("UPDATE practica_alumnos SET encendido=0 WHERE reparto=? AND persona=?", *clave)
            elif e["estado"] == "listo":
                if len(self.curso) < A_LA_VEZ:
                    self.curso.add(clave)
                    self._poner(f, "corrigiendo")
                    self.tarea_suelta(self._corregir_a(f, e))
                elif f["estado"] != "espera":
                    self._poner(f, "espera")
            elif f["estado"] == "encender":
                if e["estado"] == "arrancando":
                    self._poner(f, "encendiendo")
                elif e["estado"] in ("apagado", "error"):
                    nuestros = self.a.uno(f"SELECT COUNT(*) n FROM practica_alumnos WHERE encendido=1 AND estado IN {SQL_EN_MARCHA}")["n"]
                    if nuestros >= A_LA_VEZ:        # por turnos: el resto del centro también necesita la memoria
                        continue
                    try:
                        self.s.encender(e["id"])
                        self.a.hacer("UPDATE practica_alumnos SET estado='encendiendo', encendido=1 WHERE reparto=? AND persona=?", *clave)
                        self.desde[clave] = ahora
                    except Problema as err:         # si hay otros nuestros en marcha o parándose, dejarán sitio
                        if not nuestros and not self.a.uno("SELECT 1 FROM practica_alumnos f JOIN escritorios e ON e.id=f.escritorio WHERE e.estado='apagando'"):
                            self._poner(f, "apagado", str(err))
            elif f["estado"] == "encendiendo":
                if e["estado"] not in ("arrancando", "creando", "restaurando"):
                    self._poner(f, "error", e["aviso"] or "Su escritorio no ha arrancado.")
                    self._soltar(f)
                elif ahora - self.desde.setdefault(clave, ahora) > ESPERA_ARRANQUE:
                    self._poner(f, "error", "Su escritorio tarda demasiado en arrancar.")
                    self._soltar(f)
            else:
                self._poner(f, "apagado", "Su escritorio se ha parado antes de corregirlo.")
                self._soltar(f)

    async def _corregir_a(self, f, e):
        clave = (f["reparto"], f["persona"])
        try:
            res = await self.corregir(e, json.loads(f["criterios"]))
            ahora = self.a.escritorio(e["id"])
            if not ahora or any(ahora[k] != e[k] for k in ("generacion", "dueno", "despliegue")):
                raise Problema("Su escritorio ha cambiado mientras se corregía. Vuelve a corregirlo.")
            if all(c["pasa"] is None for c in res["criterios"]):        # no tapa un resultado anterior que sí valía
                raise Problema("No se ha podido comprobar nada. " + res["criterios"][0]["dice"])
            if self.cerrando:
                raise Problema("El portal se está cerrando.")
            antes = self.a.uno("SELECT resultados FROM practica_alumnos WHERE reparto=? AND persona=?", *clave)
            # Si el resultado es otro, lo que se aprobó mirando el anterior ya no vale.
            igual = antes and {c["id"]: c["pasa"] for c in json.loads(antes["resultados"] or "[]")} == {c["id"]: c["pasa"] for c in res["criterios"]}
            self.a.hacer("UPDATE practica_alumnos SET estado='hecha', aviso='', cuando=?, resultados=?" + ("" if igual else ", aprobada=NULL") + " WHERE reparto=? AND persona=?",
                         time.time(), json.dumps(res["criterios"]), *clave)
        except Exception as err:
            if self.cerrando:                       # se retoma al volver
                return self._poner(f, "espera")
            if not isinstance(err, Problema):
                log.exception("corrección de %s en %s", *clave)
            self._poner(f, "error", str(err) if isinstance(err, Problema) else "No se ha podido corregir. Inténtalo de nuevo.")
        finally:
            self.curso.discard(clave)
            if not self.cerrando:
                self._soltar(f)
                self.despachar()

    # ---- Notas
    def _publicable(self, x, f):
        """Lo que verá el alumnado: sin órdenes, sin salidas y sin contar qué miran los criterios ocultos."""
        res = {c["id"]: c["pasa"] for c in json.loads(f["resultados"] or "[]")}
        ver = [c for c in x["criterios"] if not c["oculto"]] if x["ver_criterios"] and res else []
        otros = [c for c in x["criterios"] if c["oculto"]] if ver else []
        return {"nota": f["nota"], "comentario": f["comentario"], "criterios": [{"texto": c["texto"], "puntos": c["puntos"], "pasa": res.get(c["id"])} for c in ver],
                "otros": {"puntos": round(sum(c["puntos"] for c in otros if res.get(c["id"])), 2), "maximo": round(sum(c["puntos"] for c in otros), 2)} if otros else None}

    def _por_publicar(self, x, f):
        """Aprobada y distinta de lo que ya ve el alumnado."""
        if f["aprobada"] is None:
            return False
        ya = json.loads(f["publicado"] or "null")
        return not ya or {k: v for k, v in ya.items() if k != "cuando"} != self._publicable(x, f)

    async def aprobar(self, r):
        """Aprueba la nota de una persona: persona, nota y comentario. Sigue sin verla nadie hasta publicarla"""
        x, d = self.el_reparto(r[PERSONA], r.match_info["id"]), await cuerpo(r)
        nota, comentario = d.get("nota"), parrafo(d.get("comentario") or "", "el comentario", 2000)
        if type(nota) not in (int, float) or not 0 <= nota <= 10:
            raise Problema("La nota va de 0 a 10.")
        f = self._de(x, d.get("persona"))
        if f["estado"] in EN_MARCHA:
            raise Problema("Se está corrigiendo. Espera a ver el resultado.", 409)
        if d.get("cuando", f["cuando"]) != f["cuando"]:
            raise Problema("Se ha vuelto a corregir mientras lo mirabas. Ciérralo y revisa el resultado nuevo.", 409)
        self._apuntar(x["id"], f["persona"], f["nombre"], f["usuario"], f["grupo"])
        self.a.hacer("UPDATE practica_alumnos SET nota=?, comentario=?, aprobada=? WHERE reparto=? AND persona=?", round(nota, 2), comentario, time.time(), x["id"], f["persona"])
        self.p.anotar(r, f"Aprueba la nota de {f['usuario']} en «{x['titulo']}»")
        return web.json_response({"ok": True})

    @staticmethod
    def _elegidas(d):
        l = d.get("personas")
        if not isinstance(l, list) or not 1 <= len(l) <= 500 or not all(type(i) is int for i in l):
            raise Problema("Di de qué personas.")
        return l

    async def publicar(self, r):
        """Enseña su nota a personas [números]. Solo las que ya están aprobadas una a una"""
        p, d = r[PERSONA], await cuerpo(r)
        x, l, hechos = self.el_reparto(p, r.match_info["id"]), self._elegidas(d), 0
        for f in self.a.todos("SELECT * FROM practica_alumnos WHERE reparto=?", x["id"]):
            if f["persona"] not in l or not self._por_publicar(x, f):
                continue
            self.a.hacer("UPDATE practica_alumnos SET publicado=? WHERE reparto=? AND persona=?", json.dumps({**self._publicable(x, f), "cuando": time.time()}), x["id"], f["persona"])
            self._decir_nota(x, f["persona"], f["nota"], f["comentario"], p)
            self.clase.decir(f["persona"], p["nombre"], f"Ya puedes ver tu nota de «{x['titulo']}» en «Prácticas».")
            hechos += 1
        if not hechos:
            raise Problema("No hay ninguna nota aprobada por publicar.", 409)
        self.p.anotar(r, f"Publica {hechos} {'nota' if hechos == 1 else 'notas'} de «{x['titulo']}»")
        return web.json_response({"hechos": hechos})

    def _decir_nota(self, x, *a):
        for y in self.p.partes:
            try:
                y.al_publicar(x, *a)
            except Exception:
                log.exception("al_publicar de %s", type(y).__module__)

    async def retirar(self, r):
        """Deja de enseñar la nota a personas [números]"""
        x, l = self.el_reparto(r[PERSONA], r.match_info["id"]), self._elegidas(await cuerpo(r))
        tenian = [f["persona"] for f in self.a.todos("SELECT persona FROM practica_alumnos WHERE reparto=? AND publicado IS NOT NULL", x["id"]) if f["persona"] in l]
        n = self.a.hacer("UPDATE practica_alumnos SET publicado=NULL WHERE reparto=? AND publicado IS NOT NULL AND persona IN(SELECT value FROM json_each(?))", x["id"], json.dumps(l)).rowcount
        for i in tenian:
            self._decir_nota(x, i, None, "", r[PERSONA])
        self.p.anotar(r, f"Retira {n} {'nota' if n == 1 else 'notas'} de «{x['titulo']}»")
        return web.json_response({"hechos": n})

    async def notas(self, r):
        """La tabla de la clase en CSV"""
        x, filas = self.el_reparto(r[PERSONA], r.match_info["id"]), []

        def coma(v):
            return "" if v is None else f"{v:g}".replace(".", ",")
        for f in self.personas(x):
            res = json.loads(f["resultados"] or "[]")
            q, por = puntuar(x["criterios"], res) if f["cuando"] else {}, {c["id"]: c["pasa"] for c in res}
            filas.append([f["nombre"], f["usuario"], f["grupo"], time.strftime("%d/%m/%Y %H:%M", time.localtime(f["cuando"])) if f["cuando"] else "", coma(q.get("puntos")), coma(puntuar(x["criterios"], [])["maximo"]),
                          coma(q.get("propuesta")), coma(f["nota"]) if f["aprobada"] else "", "Sí" if f["publicado"] else "No", " ".join(f["comentario"].split()),
                          *({True: "Sí", False: "No", None: "Sin comprobar"}[por.get(c["id"])] if f["cuando"] else "" for c in x["criterios"])])
        t = csvs.escribir(["Nombre", "Usuario", "Grupo", "Corregida", "Puntos", "Máximo", "Nota propuesta", "Nota aprobada", "Publicada", "Comentario", *(f"{n}. {c['texto']}" for n, c in enumerate(x["criterios"], 1))], filas)
        self.p.anotar(r, f"Descarga las notas de «{x['titulo']}»")
        return web.Response(body=t.encode(), content_type="text/csv", charset="utf-8", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('Notas de ' + (limpio(x['titulo'].replace('/', '-')) or 'la práctica'))}.csv"})

    # ---- Hueco para un agente externo: propone y nunca decide. Aceptar y aprobar piden la sesión del portal: no vale una clave de API
    def _propuestas(self, donde, *args):
        return [{**s, "datos": json.loads(s["datos"])} for s in self.a.todos(f"SELECT id, persona, de, usuario, motivo, datos, creado FROM practica_propuestas WHERE {donde} ORDER BY creado", *args)]

    def _proponer(self, p, d, datos, practica=None, reparto=None, persona=None):
        de, motivo = texto(d.get("de"), "quién lo propone («de»)", 40), parrafo(d.get("motivo") or "", "el motivo", 1000)
        if self.a.uno("SELECT COUNT(*) n FROM practica_propuestas WHERE practica IS ? AND reparto IS ? AND persona IS ?", practica, reparto, persona)["n"] >= MAX_PROPUESTAS:
            raise Problema("Hay demasiadas propuestas sin mirar. Acepta o descarta alguna.", 409)
        i = uuid.uuid4().hex[:12]
        self.a.hacer("INSERT INTO practica_propuestas VALUES(?,?,?,?,?,?,?,?,?)", i, practica, reparto, persona, de, p["usuario"], motivo, json.dumps(datos), time.time())
        return web.json_response({"id": i}, status=201)

    async def proponer_criterios(self, r):
        """Propone criterios para una práctica: de, motivo y criterios. No cambian nada hasta que el docente los acepta en el portal"""
        p, d = r[PERSONA], await cuerpo(r)
        x, l = self.la_practica(p, r.match_info["id"]), revisar(d.get("criterios"))
        if not l:
            raise Problema("Propón al menos un criterio.")
        return self._proponer(p, d, {"criterios": l}, practica=x["id"])

    async def proponer_comentario(self, r):
        """Propone el comentario y, si quieres, la nota de una persona: de, motivo, persona, comentario y nota"""
        p, d = r[PERSONA], await cuerpo(r)
        x, nota = self.el_reparto(p, r.match_info["id"]), d.get("nota")
        f = self._de(x, d.get("persona"))
        if nota is not None and (type(nota) not in (int, float) or not 0 <= nota <= 10):
            raise Problema("La nota va de 0 a 10.")
        return self._proponer(p, d, {"comentario": parrafo(d.get("comentario"), "el comentario", 2000, False), "nota": nota}, reparto=x["id"], persona=f["persona"])

    def _la_propuesta(self, p, i):
        s = self.a.uno("SELECT * FROM practica_propuestas WHERE id=?", i)
        try:
            return s, self.la_practica(p, s["practica"]) if s["practica"] else self.el_reparto(p, s["reparto"])
        except (Problema, TypeError):
            raise Problema("Esa propuesta no existe.", 404)

    async def aceptar(self, r):
        """Añade a la práctica los criterios propuestos"""
        s, x = self._la_propuesta(r[PERSONA], r.match_info["id"])
        if not s["practica"]:
            raise Problema("Un comentario propuesto se usa al aprobar la nota de esa persona.", 409)
        nuevos = [{**c, "id": None} for c in json.loads(s["datos"])["criterios"]]
        self.a.a_la_vez(("UPDATE practicas SET criterios=?, cambiado=? WHERE id=?", json.dumps(revisar(x["criterios"] + nuevos)), time.time(), x["id"]), ("DELETE FROM practica_propuestas WHERE id=?", s["id"]))
        self.p.anotar(r, f"Acepta {len(nuevos)} criterios propuestos por «{s['de']}» en «{x['titulo']}»")
        return web.json_response({"ok": True})

    async def descartar(self, r):
        """Descarta una propuesta"""
        s, _ = self._la_propuesta(r[PERSONA], r.match_info["id"])
        self.a.hacer("DELETE FROM practica_propuestas WHERE id=?", s["id"])
        return web.json_response({"ok": True})

    # ---- Alumnado
    def _suyos(self, p, i=None):
        """Lo repartido en escritorios que esa persona tiene y puede ver ahora."""
        return self.a.todos("SELECT x.*, e.id escritorio, e.estado escritorio_estado, q.nombre de FROM practica_repartos x JOIN escritorios e ON e.despliegue=x.despliegue AND e.pieza=x.pieza LEFT JOIN personas q ON q.id=x.autor "
                            f"WHERE e.dueno=? AND e.estado NOT IN('papelera','desechando') AND NOT {OCULTO} AND (? IS NULL OR x.id=?) ORDER BY x.creado DESC LIMIT 100", p["id"], i, i)

    async def mios(self, r):
        """Tus prácticas: enunciado, criterios que tu docente deja ver, tus comprobaciones y tu nota si está publicada"""
        p, res = r[PERSONA], {}
        filas = {f["reparto"]: f for f in self.a.todos("SELECT f.reparto, f.propia, f.publicado, x.titulo, q.nombre de FROM practica_alumnos f JOIN practica_repartos x ON x.id=f.reparto LEFT JOIN personas q ON q.id=x.autor WHERE f.persona=?", p["id"])}
        for x in self._suyos(p):
            ver = [c for c in json.loads(x["criterios"]) if not c["oculto"]] if x["ver_criterios"] else []
            propia = json.loads((filas.get(x["id"]) or {}).get("propia") or "null") if x["comprobar"] else None
            criterios = [{"id": c["id"], "texto": c["texto"], "puntos": c["puntos"], "pasa": propia and propia["pasa"].get(c["id"])} for c in ver]
            for c, y in zip(criterios, ver):        # la pista, solo a quien lo ha intentado y no le sale
                if y["pista"] and c["pasa"] is False:
                    c["pista"] = y["pista"]
            res[x["id"]] = {"id": x["id"], "titulo": x["titulo"], "de": x["de"], "enunciado": x["enunciado"], "escritorio": x["escritorio"], "escritorio_estado": x["escritorio_estado"], "creado": x["creado"], "criterios": criterios,
                            "comprobar": bool(x["comprobar"] and ver), "comprobando": (x["id"], p["id"]) in self.propias, "comprobada": propia and propia["cuando"], "aviso": propia and propia.get("aviso") or ""}
        for i, f in filas.items():              # la nota publicada se sigue viendo aunque el escritorio ya no esté
            if f["publicado"]:
                res.setdefault(i, {"id": i, "titulo": f["titulo"], "de": f["de"], "criterios": []})["publicado"] = json.loads(f["publicado"])
        return web.json_response(list(res.values()))

    async def comprobar(self, r):
        """Comprueba tu propio escritorio con los criterios que puedes ver"""
        p = r[PERSONA]
        if p["suplente"]:
            raise Problema("Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.", 403)
        x = next(iter(self._suyos(p, r.match_info["id"])), None)
        if not x:
            raise Problema("Esa práctica no existe.", 404)
        criterios = [c for c in json.loads(x["criterios"]) if not c["oculto"]]
        if not x["comprobar"] or not criterios:
            raise Problema("Tu docente no ha activado «Comprobar» en esta práctica.", 403)
        if x["escritorio_estado"] != "listo":
            raise Problema("Inicia tu escritorio para poder comprobarlo.", 409)
        clave, ahora = (x["id"], p["id"]), time.monotonic()
        if clave in self.propias:
            raise Problema("Ya se está comprobando.", 409)
        veces = self.veces[clave] = [t for t in self.veces.get(clave, []) if ahora - t < 60]
        if len(veces) >= x["por_minuto"]:
            raise Problema(f"Espera {int(60 - (ahora - veces[0])) + 1} segundos antes de volver a comprobar.", 429)
        veces.append(ahora)
        self.propias.add(clave)
        self._apuntar(x["id"], p["id"], p["nombre"], p["usuario"], p["grupo"])

        async def propia():
            res = {"cuando": time.time(), "pasa": {}}
            try:
                # Los ocultos ni se ejecutan: es administrador de su máquina y vería pasar las órdenes.
                res["pasa"] = {c["id"]: c["pasa"] for c in (await self.corregir(self.a.escritorio(x["escritorio"]), criterios, "alumno"))["criterios"]}
                if all(v is None for v in res["pasa"].values()):
                    res["aviso"] = "Tu escritorio no ha respondido. Inténtalo de nuevo."
            except Problema as err:
                res["aviso"] = str(err)
            except Exception:
                log.exception("comprobar %s de %s", *clave)
                res["aviso"] = "No se ha podido comprobar. Inténtalo de nuevo."
            finally:
                self.propias.discard(clave)
            if not self.cerrando:
                self.a.hacer("UPDATE practica_alumnos SET propia=?, intentos=intentos+1 WHERE reparto=? AND persona=?", json.dumps(res), *clave)
        self.tarea_suelta(propia())
        return web.json_response({"ok": True}, status=202)

    # ---- Cuando cambia lo demás
    def al_cambiar(self, e, antes):
        if e["estado"] == "listo":
            self.despachar()

    def al_borrar_persona(self, p, heredero):
        for t in ("practicas", "practica_repartos"):
            self.a.hacer(f"UPDATE {t} SET autor=? WHERE autor=?", heredero, p["id"])

    def al_cambiar_categoria(self, p, nueva):
        if p["rol"] != "admin":                 # lo repartido es de la gente de su categoría anterior
            self.a.hacer("UPDATE practica_repartos SET autor=NULL WHERE autor=?", p["id"])

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE OR IGNORE practica_alumnos SET persona=?, nombre=?, usuario=?, grupo=? WHERE persona=?", a["id"], a["nombre"], a["usuario"], a["grupo"], de["id"])
        if permisos.al_menos(a, "docente"):
            for t in ("practicas", "practica_repartos"):
                self.a.hacer(f"UPDATE {t} SET autor=? WHERE autor=?", a["id"], de["id"])

    async def abrir(self):
        self.a.hacer("UPDATE practica_alumnos SET estado='espera' WHERE estado='corrigiendo'")

    async def cerrar(self):
        self.cerrando = True
        self.hilos.shutdown(wait=False)

    async def tarea(self):
        self.despachar()
        ahora = time.monotonic()
        for k in [k for k, l in self.veces.items() if not l or ahora - l[-1] > 60]:
            del self.veces[k]
