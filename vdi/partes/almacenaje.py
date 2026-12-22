"""Papelera, puntos de recuperación, plantillas con versiones, espacio en disco y copias de seguridad.

Cómo se guarda un punto: una copia exacta de la capa del escritorio, con la máquina parada, en un disco aparte. No se usan
instantáneas internas de qcow2 porque escriben dentro del disco vivo (un corte de luz a mitad lo puede dañar), libvirt solo las hace
sobre máquinas definidas, y aquí son de paso, y engordan cada copia. Tampoco cadenas de capas: borrar un punto intermedio
obligaría a fundir discos en uso. Con copias, ningún paso modifica un disco que ya exista: se crea otro y la base de datos cambia
de uno a otro de una vez. Restaurar o volver a un punto no copia lo anterior: el disco que se deja de usar pasa a ser un punto."""
import asyncio, contextlib, io, logging, os, time, uuid
from aiohttp import web
from .. import permisos
from ..almacen import Problema, texto
from ..copias import Copias, apuntados
from ..servicio import CPUS, FABRICA, RAMS
from ..web import PERSONA, cuerpo, solo
from . import Parte

log = logging.getLogger("vdi")
GIB = 2**30
MARGEN = 5 * GIB                # por debajo de esto no se copia nada: sin sitio, las máquinas encendidas se quedan congeladas
AUTOS, REDES = 3, 2             # cuántos automáticos y cuántos «antes de…» se guardan por escritorio
PLAZOS = {"dia": 20 * 3600, "semana": 6.5 * 86400}
FUERA = ("papelera", "desechando")
QUIETO = ("apagado", "error")


def entero(v, minimo, maximo, queja):
    if type(v) is not int or not minimo <= v <= maximo:
        raise Problema(queja)
    return v


class Modulo(Parte):
    esquema = """
CREATE TABLE IF NOT EXISTS papelera(
  id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, objeto TEXT NOT NULL, nombre TEXT NOT NULL, dueno INTEGER, quien INTEGER,
  quien_nombre TEXT NOT NULL DEFAULT '', cuando REAL NOT NULL, caduca REAL NOT NULL, lote TEXT NOT NULL DEFAULT '', UNIQUE(tipo,objeto));
CREATE TABLE IF NOT EXISTS puntos(
  id TEXT PRIMARY KEY, escritorio TEXT NOT NULL, nombre TEXT NOT NULL, volumen TEXT UNIQUE NOT NULL, creado REAL NOT NULL,
  tipo TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, disco INTEGER NOT NULL DEFAULT 0, quien INTEGER, caduca REAL);
CREATE INDEX IF NOT EXISTS puntos_de ON puntos(escritorio);
CREATE TRIGGER IF NOT EXISTS papelera_escritorio AFTER UPDATE OF dueno ON escritorios BEGIN UPDATE papelera SET dueno=NEW.dueno WHERE tipo='escritorio' AND objeto=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS papelera_plantilla AFTER UPDATE OF dueno ON plantillas BEGIN UPDATE papelera SET dueno=NEW.dueno WHERE tipo='plantilla' AND objeto=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS papelera_quien AFTER DELETE ON personas BEGIN UPDATE papelera SET quien=NULL WHERE quien=OLD.id; UPDATE puntos SET quien=NULL WHERE quien=OLD.id; END;
"""
    columnas = {"escritorios": {"version": "INTEGER NOT NULL DEFAULT 1", "disco": "INTEGER NOT NULL DEFAULT 0", "edita": "TEXT NOT NULL DEFAULT ''",
                                # Lo que ya existía se da por usado: si no, restaurarlo tiraría su disco creyéndolo vacío.
                                "tocado": ("REAL", "UPDATE escritorios SET tocado=creado"), "puntos_auto": "TEXT"},
                "plantillas": {"version": "INTEGER NOT NULL DEFAULT 1", "portada": "INTEGER"}}
    cada = 30

    def __init__(self, portal):
        super().__init__(portal)
        self.s.desechar, self.s.conservar, self.s.hueco, self.prometido = self.desechar, self.conservar, self.hueco, 0
        self.portadas = portal.datos / "portadas"
        self.portadas.mkdir(mode=0o700, exist_ok=True)
        self.escoba, self.vistos, self.fallidos, self.libre = asyncio.Lock(), (0, {}), {}, None
        self.copias = Copias(self)

    def rutas(self):
        a, d, g, ad = "alumno", "docente", "gestor", "admin"
        t, i = "/api/plantillas/{id}", "/api/discos/{id}"
        lista = [("GET", "/api/papelera", a, self.ver_papelera), ("POST", "/api/papelera/vaciar", a, self.vaciar),
                 ("POST", r"/api/papelera/{pid:\d{1,12}}/restaurar", a, self.rescatar), ("DELETE", r"/api/papelera/{pid:\d{1,12}}", a, self.eliminar),
                 ("GET", i, a, self.ver_disco), ("POST", i + "/puntos", a, self.punto_nuevo), ("POST", i + "/automaticos", a, self.automaticos),
                 ("POST", i + "/puntos/{punto}/volver", a, self.punto_volver), ("DELETE", i + "/puntos/{punto}", a, self.punto_borrar),
                 ("POST", i + "/ampliar", d, self.ampliar), ("POST", i + "/liberar", a, self.liberar), ("POST", i + "/publicar", d, self.publicar),
                 ("DELETE", t, d, self.plantilla_borrar), ("POST", t + "/borrar", d, self.plantilla_borrar), ("GET", t + "/detalle", d, self.plantilla_detalle),
                 ("POST", t + "/compartir", d, self.plantilla_compartir), ("POST", t + "/editar", d, self.plantilla_editar),
                 ("POST", t + "/duplicar", d, self.plantilla_duplicar), ("POST", t + "/convertir", d, self.plantilla_convertir),
                 ("POST", t + "/abrir", d, self.plantilla_abrir), ("POST", t + "/dueno", g, self.plantilla_dueno),
                 ("GET", t + "/portada", a, self.portada_ver), ("PUT", t + "/portada", d, self.portada_poner), ("DELETE", t + "/portada", d, self.portada_quitar),
                 ("GET", "/api/almacenaje", d, self.espacio), ("GET", "/api/almacenaje/huerfanos", ad, self.ver_huerfanos),
                 ("POST", "/api/almacenaje/huerfanos", ad, self.borrar_huerfanos),
                 ("GET", "/api/almacenaje/ajustes", g, self.ver_ajustes), ("POST", "/api/almacenaje/ajustes", g, self.poner_ajustes)] + self.copias.rutas()
        return [web.route(m, ruta, solo(rol, f)) for m, ruta, rol, f in lista]

    # Enganches
    def estado(self, persona, res):
        donde, args = self.mias(persona)
        res["papelera"] = {"n": self.a.uno(f"SELECT COUNT(*) n FROM papelera x LEFT JOIN personas p ON p.id=x.dueno WHERE {donde}", *args)["n"],
                           "horas": self.horas(persona["categoria"])}
        if permisos.al_menos(persona, "docente"):
            res["papelera"]["categorias"] = {c["id"]: self.horas(c["id"]) for c in res.get("categorias", [])}
            if obras := [e for e in res["escritorios"] if e["edita"]]:
                usados = {x["id"] for x in self.a.todos("SELECT id FROM escritorios WHERE edita IS NOT NULL AND tocado IS NOT NULL")}
                for e in obras:
                    e["sin_publicar"] = e["id"] in usados
        if persona["rol"] == "admin":
            res["copias"] = self.copias.resumen()

    def al_cambiar(self, e, antes):
        if e["estado"] == "arrancando":
            self.a.hacer("UPDATE escritorios SET tocado=? WHERE id=?", time.time(), e["id"])
        elif e["estado"] == "apagado" and antes == "restaurando":
            self.a.hacer("UPDATE escritorios SET tocado=NULL WHERE id=?", e["id"])
        elif e["estado"] == "error" and antes == "borrando" and self.a.uno("SELECT 1 FROM papelera WHERE tipo='escritorio' AND objeto=?", e["id"]):
            self.a.marcar(e["id"], "papelera")      # no se ha podido borrar: sigue en la papelera y se vuelve a intentar

    def al_borrar(self, e):
        self.a.a_la_vez(("INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos WHERE escritorio=?", e["id"]),
                        ("DELETE FROM puntos WHERE escritorio=?", e["id"]), ("DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?", e["id"]))

    def al_borrar_categoria(self, categoria):
        aj = self.a.ajuste("papelera", {})
        if aj.get("categorias", {}).pop(categoria, None) is not None:
            self.a.ajustar("papelera", aj)

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE papelera SET quien=? WHERE quien=?", a["id"], de["id"])

    async def abrir(self):
        # Escritorios que se estaban tirando, solos o con su plantilla. Se termina lo empezado y se olvida lo que no llegó a empezar.
        for e in self.a.todos("SELECT e.id FROM escritorios e LEFT JOIN papelera x ON x.tipo='escritorio' AND x.objeto=e.id WHERE e.estado='desechando' OR "
                              "e.estado NOT IN('papelera','borrando') AND x.lote IN(SELECT id FROM plantillas WHERE estado='papelera')"):
            self.a.marcar(e["id"], "desechando")
            self.s.lanzar(e["id"], self._desechar(e["id"]))
        self.a.hacer("DELETE FROM papelera WHERE tipo='escritorio' AND objeto NOT IN(SELECT id FROM escritorios WHERE estado IN('papelera','desechando','borrando')) "
                     "OR tipo='plantilla' AND objeto NOT IN(SELECT id FROM plantillas WHERE estado='papelera')")
        await self.copias.abrir()

    async def cerrar(self):
        await self.copias.cerrar()

    def con_sitio(self):
        """Los discos crecen al usarse. Sin sitio, todas las máquinas encendidas se congelan a la vez: antes de llegar ahí no se enciende ni se crea nada."""
        if self.libre is not None and self.libre < MARGEN:
            raise Problema("El servidor se ha quedado sin sitio en el disco. Avisa a quien lo administra: hay que vaciar la papelera o borrar algo.", 507)

    def antes_de_crear(self, persona, tipo, datos):
        if tipo in ("escritorio", "plantilla"):
            self.con_sitio()

    def antes_de_encender(self, e):
        self.con_sitio()

    async def tarea(self):
        self.libre = (await asyncio.to_thread(self.m.espacio))["libre"]
        self.copias.a_su_hora()
        await self.barrer()

    # Papelera
    def horas(self, categoria):
        aj = self.a.ajuste("papelera", {})
        return aj.get("categorias", {}).get(categoria, aj.get("horas", 168))

    def tirar(self, tipo, objeto, nombre, dueno, persona, lote="", siempre=False):
        """Orden SQL que apunta algo en la papelera. Si en su categoría no se conserva nada: None, o ya caducado si «siempre»."""
        p = self.a.uno("SELECT categoria FROM personas WHERE id=?", dueno) or persona or {"categoria": "general"}
        h = self.horas(p["categoria"])
        if not h and not siempre:
            return None
        return ("INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca,lote) VALUES(?,?,?,?,?,?,?,?,?)", tipo, objeto, nombre, dueno,
                persona and persona["id"], persona["nombre"] if persona else "El portal", time.time(), h and time.time() + h * 3600, lote)

    def desechar(self, e, persona):
        orden = self.tirar("escritorio", e["id"], e["nombre"], e["dueno"], persona)
        if not orden:
            return False
        self.a.a_la_vez(orden)
        self.llevar(e["id"])
        return True

    def llevar(self, i):
        self.s.marcar(i, "desechando")
        self.s.lanzar(i, self._desechar(i))

    async def _desechar(self, i):
        try:
            await self.s.parar(self.s.pedir(i), 20, forzar=True)
        except Exception:
            self.a.hacer("DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?", i)
            raise
        self.s.marcar(i, "papelera")

    def mias(self, persona):
        """Lo que cada quien ve: lo de su alcance y lo que ha tirado de otras personas de su categoría (sus despliegues llegan más allá
        de sus grupos). El alumnado, solo lo que ha tirado por su cuenta."""
        donde, args = permisos.alcance(persona)
        if persona["rol"] == "alumno":
            return f"({donde}) AND x.quien=?", [*args, persona["id"]]
        return f"({donde} OR x.quien=? AND p.categoria=?)", [*args, persona["id"], persona["categoria"]]

    def en_papelera(self, persona, *una):
        donde, args = self.mias(persona)
        return self.a.todos("SELECT x.*, p.nombre dueno_nombre, p.grupo, p.categoria FROM papelera x LEFT JOIN personas p ON p.id=x.dueno "
                            f"WHERE {donde}{' AND x.id=?' if una else ''} ORDER BY x.cuando DESC, x.id DESC", *args, *una)

    def pieza(self, r):
        x = self.en_papelera(r[PERSONA], int(r.match_info["pid"]))
        if not x:
            raise Problema("Eso ya no está en la papelera.", 404)
        return x[0]

    async def ver_papelera(self, r):
        """Lo que hay en la papelera y cuándo se borra."""
        discos, res = await self.discos(), []
        for x in self.en_papelera(r[PERSONA]):
            if x["tipo"] == "escritorio":
                vols = self.a.todos("SELECT volumen FROM escritorios WHERE id=? UNION SELECT disco2 FROM escritorios WHERE id=? UNION SELECT volumen FROM puntos WHERE escritorio=?", *[x["objeto"]] * 3)
            else:
                vols = self.a.todos("SELECT volumen FROM plantillas WHERE id=? AND volumen NOT IN(SELECT volumen FROM plantillas WHERE id<>?)", x["objeto"], x["objeto"])
            res.append({**{k: x[k] for k in ("id", "tipo", "nombre", "dueno_nombre", "grupo", "categoria", "quien_nombre", "cuando", "caduca")},
                        "ocupado": sum(discos.get(v["volumen"], {}).get("ocupado", 0) for v in vols), "borrando": x["caduca"] <= time.time(),
                        "arrastra": self.a.uno("SELECT COUNT(*) n FROM escritorios WHERE plantilla=?", x["objeto"])["n"] if x["tipo"] == "plantilla" else 0,
                        "con": (self.a.uno("SELECT nombre FROM plantillas WHERE id=? AND estado='papelera'", x["lote"]) or {}).get("nombre", "") if x["lote"] else ""})
        return web.json_response(res)

    async def rescatar(self, r):
        """Recupera algo de la papelera."""
        x = self.pieza(r)
        if x["caduca"] <= time.time():
            raise Problema("Ya se está borrando.", 409)
        if x["tipo"] == "escritorio":
            e = self.a.escritorio(x["objeto"])
            if e["estado"] != "papelera":
                raise Problema("Todavía se está parando. Espera unos segundos.", 409)
            if self.a.uno("SELECT estado FROM plantillas WHERE id=?", e["plantilla"])["estado"] == "papelera":
                raise Problema("Su plantilla también está en la papelera. Restaura antes la plantilla.", 409)
            self.sacar(e["id"])
            n = 1
        else:
            suyos = self.a.todos("SELECT e.id, e.estado FROM papelera x JOIN escritorios e ON e.id=x.objeto WHERE x.tipo='escritorio' AND x.lote=?", x["objeto"])
            if any(e["estado"] != "papelera" for e in suyos):
                raise Problema("Todavía se está parando algún escritorio. Espera unos segundos.", 409)
            self.a.a_la_vez(("UPDATE plantillas SET estado='lista' WHERE id=?", x["objeto"]), ("DELETE FROM papelera WHERE id=?", x["id"]))
            for e in suyos:
                self.sacar(e["id"])
            n = len(suyos)
        self.p.anotar(r, f"Recupera «{x['nombre']}» de la papelera")
        return web.json_response({"ok": True, "escritorios": n})

    def sacar(self, i):
        self.a.hacer("DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?", i)
        self.s.marcar(i, "apagado")

    def condenar(self, persona, x):
        """Caducado = borrado pendiente: si el portal se cae, la siguiente limpieza lo termina."""
        if x["tipo"] == "plantilla":
            if any(not permisos.alcanza(self.a, persona, e["dueno"]) for e in self.a.todos("SELECT dueno FROM escritorios WHERE plantilla=?", x["objeto"])):
                raise Problema(f"«{x['nombre']}» arrastra escritorios de personas que no gestionas.", 409)
        self.a.hacer("UPDATE papelera SET caduca=0 WHERE id=?", x["id"])

    async def eliminar(self, r):
        """Borra algo de la papelera para siempre."""
        x = self.pieza(r)
        self.condenar(r[PERSONA], x)
        self.p.anotar(r, f"Borra del todo «{x['nombre']}»")
        self.pronto()
        return web.json_response({"ok": True})

    async def vaciar(self, r):
        """Borra para siempre varias cosas de la papelera: ids."""
        ids = (await cuerpo(r)).get("ids")
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise Problema("Petición no válida.")
        ids, n, fallos = set(ids), 0, []        # solo lo que la persona tenía delante, no lo que haya llegado después
        for x in self.en_papelera(r[PERSONA]):
            if x["id"] in ids:
                try:
                    self.condenar(r[PERSONA], x)
                    n += 1
                except Problema as err:
                    fallos.append(str(err))
        self.p.anotar(r, f"Vacía la papelera, {n} elementos")
        self.pronto()
        return web.json_response({"n": n, "fallos": fallos})

    def pronto(self):
        async def ya():
            try:
                await self.barrer()
            except Exception:
                log.exception("papelera")
        t = asyncio.create_task(ya())
        self.s.tareas.add(t)
        t.add_done_callback(self.s.tareas.discard)

    async def barrer(self):
        async with self.escoba:
            ahora = time.time()
            for t in self.a.todos("SELECT objeto FROM papelera WHERE tipo='plantilla' AND caduca<=?", ahora):
                # Solo los que se eliminaron con ella. Los que cada cual tiró por su cuenta esperan su plazo, y la plantilla con ellos.
                self.a.hacer("UPDATE papelera SET caduca=0 WHERE tipo='escritorio' AND lote=?", t["objeto"])
            tareas = [self.s.borrar_del_todo(e["id"]) for e in self.a.todos(
                "SELECT e.id FROM papelera x JOIN escritorios e ON e.id=x.objeto WHERE x.tipo='escritorio' AND e.estado='papelera' AND x.caduca<=?", ahora) if e["id"] not in self.s.ocupados]
            if tareas:
                await asyncio.wait(tareas)
            # Una plantilla se va cuando ya no queda ningún escritorio hecho con ella.
            for t in self.a.todos("SELECT * FROM plantillas t WHERE NOT EXISTS(SELECT 1 FROM escritorios WHERE plantilla=t.id) AND (estado='convertida' OR "
                                  "estado='papelera' AND EXISTS(SELECT 1 FROM papelera WHERE tipo='plantilla' AND objeto=t.id AND caduca<=?))", ahora):
                if t["volumen"] in self.s.en_obra:      # se está recuperando de una copia: su escritorio llega después
                    continue
                self.ruta_portada(t).unlink(missing_ok=True)
                await self.s._quitar_plantilla(t)
                self.a.hacer("DELETE FROM papelera WHERE tipo='plantilla' AND objeto=?", t["id"])
            for tipo, tope in (("auto", AUTOS), ("red", REDES)):
                for p in self.a.todos("SELECT id, volumen FROM (SELECT id, volumen, caduca, ROW_NUMBER() OVER(PARTITION BY escritorio ORDER BY creado DESC) n "
                                      "FROM puntos WHERE tipo=?) WHERE n>? OR caduca<=?", tipo, tope, ahora):
                    self.soltar_punto(p)
            await self.s.recoger()
            for e in self.a.todos("SELECT id FROM escritorios WHERE estado='apagado' AND tocado IS NOT NULL ORDER BY tocado"):
                if e["id"] not in self.s.ocupados and self.fallidos.get(e["id"], 0) < ahora and self.toca_punto(e["id"]):
                    self.fallidos[e["id"]] = ahora + 6 * 3600       # si no sale, que no deje sin puntos a los demás
                    try:
                        await self.guardar_punto(e["id"], "Automático", None, "auto")
                    except Problema:
                        continue
                    except Exception:
                        log.exception("punto automático de %s", e["id"])
                        continue
                    break           # de uno en uno: el siguiente, en la próxima vuelta

    # Puntos de recuperación. Tipos: «mano», «auto» (cada cierto tiempo) y «red» (lo que había antes de restaurar)
    def ajuste_puntos(self):
        return {"maximo": 5, "auto": "", **self.a.ajuste("puntos", {})}

    def toca_punto(self, i):
        e = self.a.escritorio(i)
        cada = e["puntos_auto"] if e["puntos_auto"] is not None else self.ajuste_puntos()["auto"]
        u = self.a.uno("SELECT MAX(creado) c FROM puntos WHERE escritorio=? AND tipo<>'red'", i)["c"] or 0
        return cada in PLAZOS and e["tocado"] > u and time.time() - u > PLAZOS[cada]

    def soltar_punto(self, p):
        self.a.a_la_vez(("INSERT OR IGNORE INTO sobrantes VALUES(?)", p["volumen"]), ("DELETE FROM puntos WHERE id=?", p["id"]))

    def conservar(self, e, motivo):
        """El disco que se deja de usar pasa a ser un punto, sin copiar nada. Si nunca se encendió, no hay nada que guardar."""
        h = self.horas((self.a.uno("SELECT categoria FROM personas WHERE id=?", e["dueno"]) or {}).get("categoria"))
        if not h or not e["tocado"]:
            return None
        return ("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca) VALUES(?,?,?,?,?,'red',?,?,?)", uuid.uuid4().hex[:12], e["id"], motivo[:80],
                e["volumen"], time.time(), e["version"], e["disco"], time.time() + h * 3600)

    @contextlib.asynccontextmanager
    async def obra(self, volumen):
        """Disco a medio hacer. Si algo falla, o el portal se cae, se borra solo; quien termina lo saca de «sobrantes» al apuntarlo."""
        self.s.en_obra.add(volumen)
        self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", volumen)
        try:
            yield
        except BaseException:
            self.s.en_obra.discard(volumen)
            await self.s.recoger()
            raise
        finally:
            self.s.en_obra.discard(volumen)
            self.vistos = (0, {})

    @contextlib.asynccontextmanager
    async def hueco(self, volumen, entero=False):
        """Sitio para copiar un disco, descontando lo que ya están copiando otros. «entero»: con la plantilla que lleva debajo; la de fábrica va comprimida."""
        v = await asyncio.to_thread(self.m.volumen, volumen)
        falta, base = v["ocupado"], os.path.basename(v["base"] or "") if entero else ""
        if base:
            falta += (await asyncio.to_thread(self.m.volumen, base))["ocupado"] * (4 if base.startswith("base-") else 1)
        if (await asyncio.to_thread(self.m.espacio))["libre"] - self.prometido - falta < MARGEN:
            raise Problema("No queda sitio en el servidor. Borra puntos o vacía la papelera.", 409)
        self.prometido += falta
        try:
            yield
        finally:
            self.prometido -= falta

    async def cabe(self, volumen):
        async with self.hueco(volumen):
            pass

    async def ver_disco(self, r):
        """Disco de un escritorio y sus puntos de recuperación."""
        e = self.p.suyo(r)
        discos = await self.discos()
        v = discos.get(e["volumen"], {})
        puntos = [{**{k: p[k] for k in ("id", "nombre", "creado", "tipo", "caduca")}, "ocupado": discos.get(p["volumen"], {}).get("ocupado", 0), "mio": self.manda_en_punto(r[PERSONA], p)}
                  for p in self.a.todos("SELECT * FROM puntos WHERE escritorio=? ORDER BY creado DESC", e["id"])]
        aj = self.ajuste_puntos()
        return web.json_response({"ocupado": v.get("ocupado", 0), "capacidad": v.get("capacidad", 0), "puntos": puntos, "maximo": aj["maximo"], "estado": e["estado"], "aviso": e["aviso"],
                                  "auto": e["puntos_auto"], "auto_general": aj["auto"], "disco_maximo": self.a.ajuste("disco_maximo", 200)})

    def manda_en_punto(self, persona, p):
        return persona["rol"] != "alumno" or p["quien"] in (None, persona["id"])

    async def punto_nuevo(self, r):
        """Guarda un punto de recuperación: nombre, parar (si está en marcha)."""
        d, e = await cuerpo(r), self.p.suyo(r)
        nombre = texto(d.get("nombre"), "el nombre del punto")
        await self.guardar_punto(e["id"], nombre, r[PERSONA], "mano", d.get("parar") is True)
        self.p.anotar(r, f"Guarda el punto «{nombre}» de «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True}, status=202)

    async def guardar_punto(self, i, nombre, persona, tipo, parar=False):
        def mirar():
            e = self.s.libre(i)
            if e["estado"] not in QUIETO and not parar:
                raise Problema("Para el escritorio antes de guardar un punto.", 409)
            tope = self.ajuste_puntos()["maximo"]
            if tipo == "mano" and self.a.uno("SELECT COUNT(*) n FROM puntos WHERE escritorio=? AND tipo='mano'", i)["n"] >= tope:
                raise Problema(f"Ya hay {tope} puntos guardados. Borra uno antes." if tope else "Los puntos de recuperación están desactivados.", 409)
            return e
        await self.cabe(mirar()["volumen"])
        e = mirar()                     # mientras se miraba el espacio ha podido empezar otra cosa
        p = uuid.uuid4().hex[:12]
        vol = f"{self.m.prefijo}-{i}-p{p}.qcow2"

        async def copiar():
            async with self.hueco(e["volumen"]), self.obra(vol):
                await asyncio.to_thread(self.m.copiar_capa, e["volumen"], vol)
                self.a.a_la_vez(("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,quien) VALUES(?,?,?,?,?,?,?,?,?)", p, i, nombre, vol, time.time(), tipo,
                                 e["version"], e["disco"], persona and persona["id"]), ("DELETE FROM sobrantes WHERE volumen=?", vol))
            self.fallidos.pop(i, None)
        self.con_disco(e, copiar, "No se ha podido guardar el punto. El escritorio está como estaba.")

    def con_disco(self, e, hacer, queja):
        """Para la máquina si hace falta, trabaja con su disco y la deja como estaba. Un fallo aquí no estropea el escritorio."""
        i, encendido = e["id"], e["estado"] not in QUIETO
        self.s.marcar(i, "copiando")

        async def todo():
            aviso = ""
            try:
                if encendido and not await self.s.parar(e, self.s.paciencia(e)):
                    raise Problema("El escritorio no se ha parado a tiempo. No se ha tocado nada.")
                await hacer()
            except Exception as err:
                log.exception("disco de %s", i)
                aviso = str(err) if isinstance(err, Problema) else queja
            self.s.marcar(i, "apagado", aviso)
            if encendido and not aviso:
                await self.s._encender(i)
        return self.s.lanzar(i, todo(), disco=True)

    def punto(self, e, cual):
        p = self.a.uno("SELECT * FROM puntos WHERE id=? AND escritorio=?", cual, e["id"])
        if not p:
            raise Problema("Ese punto ya no existe.", 404)
        return p

    async def punto_volver(self, r):
        """Vuelve a un punto de recuperación."""
        self.p.anotar(r, await self.volver(r[PERSONA], self.p.suyo(r), r.match_info["punto"]))
        return web.json_response({"ok": True}, status=202)

    async def volver(self, persona, e, punto):
        """Devuelve lo que hay que apuntar en Actividad."""
        self.p.puede(persona, e, "restaurar")           # si su docente no deja restaurar, tampoco volver atrás
        p = self.punto(e, punto)
        self.s.libre(e["id"])
        await self.cabe(p["volumen"])
        e, p = self.s.libre(e["id"]), self.punto(e, punto)
        self.poner_disco(e, lambda nuevo: self.m.copiar_capa(p["volumen"], nuevo), p["version"], p["disco"], f"Antes de volver a «{p['nombre']}»",
                         "No se ha podido volver al punto. El escritorio está como estaba.", p["volumen"])
        return f"Devuelve «{e['nombre']}» de {self.p.dueno(e)} al punto «{p['nombre']}»"

    def poner_disco(self, e, traer, version, disco, motivo, queja, de=None):
        """Cambia el disco de un escritorio por otro que trae «traer(nombre)» en otro hilo, copia de «de» si está en el almacén. El de antes queda como punto."""
        i, nuevo = e["id"], self.s.siguiente_disco(e)

        async def cambiar():
            async with self.hueco(de) if de else contextlib.nullcontext(), self.obra(nuevo):
                await asyncio.to_thread(traer, nuevo)
                self.a.cambiar_disco(i, e["volumen"], nuevo, e["generacion"] + 1, ("UPDATE escritorios SET version=?, disco=?, tocado=creado WHERE id=?", version, disco, i),
                                     guardar=self.conservar(self.a.escritorio(i), motivo))
            self.s.olvidar(i)
            await self.s.recoger()
        return self.con_disco(e, cambiar, queja)

    async def punto_borrar(self, r):
        """Borra un punto de recuperación."""
        e = self.p.suyo(r)
        p = self.punto(e, r.match_info["punto"])
        if not self.manda_en_punto(r[PERSONA], p):
            raise Problema("Ese punto lo guardó tu docente. Solo se puede borrar desde su cuenta.", 403)
        if e["id"] in self.s.ocupados:
            raise Problema("El escritorio está ocupado. Espera a que termine.", 409)
        self.soltar_punto(p)
        await self.s.recoger()
        self.vistos = (0, {})
        self.p.anotar(r, f"Borra el punto «{p['nombre']}» de «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True})

    async def automaticos(self, r):
        """Cada cuánto se guarda un punto solo: cada (dia, semana o vacío)."""
        e, cada = self.p.suyo(r), (await cuerpo(r)).get("cada")
        if cada not in (None, "", *PLAZOS):
            raise Problema("Elige cada cuánto se guardan.")
        self.a.hacer("UPDATE escritorios SET puntos_auto=? WHERE id=?", cada, e["id"])
        return web.json_response({"ok": True})

    # Tamaño
    async def ampliar(self, r):
        """Amplía el disco: gib."""
        e, gib = self.p.suyo(r), (await cuerpo(r)).get("gib")
        tope = self.a.ajuste("disco_maximo", 200)
        entero(gib, 1, tope, f"El disco puede llegar hasta {tope} GB.")
        e = self.s.libre(e["id"])
        if e["estado"] not in QUIETO:
            raise Problema("Para el escritorio antes de ampliar su disco.", 409)
        self.s.ocupados.add(e["id"])
        try:
            v = await asyncio.to_thread(self.m.volumen, e["volumen"])
            if gib * GIB <= v["capacidad"]:
                raise Problema(f"El disco ya tiene {v['capacidad'] // GIB} GB. Solo se puede hacer más grande.")
            if (await asyncio.to_thread(self.m.espacio))["libre"] < MARGEN:
                raise Problema("No queda sitio en el servidor.", 409)
            for x in self.s.partes:
                x.antes_de_editar(r[PERSONA], e, {"disco": gib})
            await asyncio.to_thread(self.m.ampliar_disco, e["volumen"], gib)
            self.a.hacer("UPDATE escritorios SET disco=?, disco_gb=CASE disco_gb WHEN 0 THEN 0 ELSE ? END WHERE id=?", gib, gib, e["id"])
        finally:
            self.s.ocupados.discard(e["id"])
        self.vistos = (0, {})
        self.p.anotar(r, f"Amplía el disco de «{e['nombre']}» de {self.p.dueno(e)} a {gib} GB")
        return web.json_response({"ok": True})

    async def liberar(self, r):
        """Devuelve al servidor el espacio que el escritorio ya no usa."""
        e = self.p.suyo(r)
        if e["estado"] != "listo":
            raise Problema("Inicia el escritorio: es él quien dice qué espacio ya no usa.", 409)
        antes = (await asyncio.to_thread(self.m.volumen, e["volumen"]))["ocupado"]
        try:
            bien = await asyncio.to_thread(self.m.vaciar_huecos, e["uuid"])
        except Exception as err:
            log.info("liberar %s: %s", e["id"], err)
            bien = False
        if not bien:
            raise Problema("El escritorio no ha respondido. Inténtalo de nuevo en un momento.", 409)
        self.vistos = (0, {})
        return web.json_response({"liberado": max(0, antes - (await asyncio.to_thread(self.m.volumen, e["volumen"]))["ocupado"])})

    # Plantillas
    def mandada(self, r, lista=True):
        t = self.a.uno("SELECT * FROM plantillas WHERE id=?", r.match_info["id"])
        if not t or t["estado"] in ("papelera", "convertida") or not self.p.gobierna_plantilla(r[PERSONA], t):
            raise Problema("Esa plantilla no está disponible.", 404)
        if lista and t["estado"] != "lista":
            raise Problema("La plantilla se está guardando. Espera a que termine.", 409)
        return t

    def usos(self, persona, t):
        """Escritorios hechos con ella: los que esa persona puede ver, cuántos más hay y cuántos están en la papelera."""
        todos = self.a.todos("SELECT e.id, e.nombre, e.dueno, e.estado, e.version, p.nombre dueno_nombre, p.grupo FROM escritorios e JOIN personas p ON p.id=e.dueno "
                             "WHERE e.plantilla=? ORDER BY p.grupo, p.nombre", t["id"])
        vivos = [e for e in todos if e["estado"] not in FUERA]
        donde, args = permisos.alcance(persona)
        mios = {x["id"] for x in self.a.todos(f"SELECT p.id FROM personas p WHERE {donde}", *args)}
        ve = [e for e in vivos if e["dueno"] in mios]
        return ve, len(vivos) - len(ve), len(todos) - len(vivos)

    def despliegues_con(self, persona, t):
        c = self.p.por_nombre.get("clase")
        return c.con_plantilla(persona, t["id"]) if c else ([], 0)

    async def plantilla_detalle(self, r):
        """Quién usa una plantilla, con quién se comparte y sus versiones."""
        t, p = self.mandada(r, False), r[PERSONA]
        ve, mas, tirados = self.usos(p, t)
        v, (despliegues, ajenos) = (await self.discos()).get(t["volumen"], {}), self.despliegues_con(p, t)
        dueno = self.a.uno("SELECT nombre, categoria FROM personas WHERE id=?", t["dueno"]) if t["dueno"] else None
        return web.json_response({"compartido": permisos.compartido_con(self.a, "plantilla", t["id"]), "escritorios": ve, "otros": mas, "papelera": tirados, "despliegues": despliegues, "despliegues_otros": ajenos,
                                  "iguales": [x["nombre"] for x in self.a.todos("SELECT nombre FROM plantillas WHERE volumen=? AND id<>? AND estado='lista'", t["volumen"], t["id"])],
                                  "ocupado": v.get("ocupado", 0), "capacidad": v.get("capacidad", 0),
                                  "dueno_nombre": dueno and dueno["nombre"], "horas": self.horas((dueno or p)["categoria"])})

    async def plantilla_compartir(self, r):
        """Con quién se comparte una plantilla: lista [{con, valor}]."""
        t, d = self.mandada(r), await cuerpo(r)
        permisos.compartir(self.a, r[PERSONA], "plantilla", t["id"], d.get("lista"))
        self.p.anotar(r, f"Cambia con quién se comparte la plantilla «{t['nombre']}»")
        return web.json_response({"ok": True})

    async def plantilla_editar(self, r):
        """Cambia una plantilla: nombre, detalle, activa."""
        t, d = self.mandada(r), await cuerpo(r)
        nombre = texto(d.get("nombre", t["nombre"]), "el nombre de la plantilla", 40)
        detalle = texto(d.get("detalle", t["detalle"]), "la descripción", 140, vacio=True)
        activa = d.get("activa", bool(t["activa"]))
        if type(activa) is not bool:
            raise Problema("Petición no válida.")
        self.a.hacer("UPDATE plantillas SET nombre=?, detalle=?, activa=? WHERE id=?", nombre, detalle, int(activa), t["id"])
        self.p.anotar(r, f"{'Cambia' if activa == bool(t['activa']) else 'Muestra' if activa else 'Oculta'} la plantilla «{nombre}»")
        return web.json_response({"ok": True})

    async def plantilla_duplicar(self, r):
        """Copia una plantilla: nombre."""
        d, p = await cuerpo(r), r[PERSONA]
        t = self.p.usable(p, r.match_info["id"])
        nombre = texto(d.get("nombre"), "el nombre de la plantilla", 40)
        for x in self.p.partes:
            x.antes_de_crear(p, "plantilla", {"plantilla": t["id"]})
        i = uuid.uuid4().hex[:12]
        # Comparten el disco, que no cambia nunca: publicar una versión en una de las dos crea otro.
        self.a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES(?,?,?,?,'lista',?,?)", i, nombre, t["detalle"], t["volumen"], time.time(), p["id"])
        for x in self.p.partes:
            x.plantilla_copiada(t, i)
        self.p.anotar(r, f"Duplica la plantilla «{t['nombre']}» como «{nombre}»")
        return web.json_response({"id": i}, status=201)

    def equipo(self, d):
        ram, cpu = d.get("ram", 2048), d.get("cpu", 2)
        if type(ram) is not int or ram not in RAMS or type(cpu) is not int or cpu not in CPUS:
            raise Problema("Revisa la memoria y los procesadores.")
        return ram, cpu

    def sin_despliegues(self, persona, t, vistos=None):
        """Un despliegue sin su plantilla no puede dar escritorios a quien llegue después. vistos: de cuántos se ha avisado ya; None, no vale con avisar."""
        suyos, otros = self.despliegues_con(persona, t)
        if otros:
            raise Problema(f"La necesita{'n' if otros > 1 else ''} {otros} {'despliegues de otras personas' if otros > 1 else 'despliegue de otra persona'}. Puedes ocultarla.", 409)
        if len(suyos) != (vistos or 0):
            raise Problema(f"La usa{'n' if len(suyos) > 1 else ''} {'los despliegues' if len(suyos) > 1 else 'el despliegue'} {', '.join(f'«{x}»' for x in suyos[:5])}: sin ella no podrán dar más escritorios. "
                           + ("Quítala antes de ahí." if vistos is None else "Revisa cuáles y vuelve a intentarlo.") if suyos else "Ya no la usa ningún despliegue. Vuelve a intentarlo.", 409)

    async def plantilla_convertir(self, r):
        """Convierte una plantilla en escritorio: ram (MB), cpu."""
        d, t, p = await cuerpo(r), self.mandada(r), r[PERSONA]
        ram, cpu = self.equipo(d)
        if t["id"] == FABRICA:
            raise Problema("La plantilla de fábrica no se puede convertir.", 409)
        if self.a.uno("SELECT 1 FROM escritorios WHERE plantilla=?", t["id"]):
            raise Problema("Hay escritorios que usan esta plantilla, quizá en la papelera. No se puede convertir.", 409)
        self.sin_despliegues(p, t)
        # El disco de la plantilla sigue debajo, escondido: así el escritorio nuevo también se puede restaurar.
        e = self.s.crear(t["nombre"], p["id"], t["id"], ram, cpu, "internet", False, p, d)
        self.a.hacer("UPDATE plantillas SET estado='convertida' WHERE id=?", t["id"])
        self.p.anotar(r, f"Convierte la plantilla «{t['nombre']}» en escritorio")
        return web.json_response({"id": e["id"]}, status=201)

    async def plantilla_abrir(self, r):
        """Crea un escritorio para preparar otra versión de la plantilla: ram (MB), cpu."""
        d, t, p = await cuerpo(r), self.mandada(r), r[PERSONA]
        ram, cpu = self.equipo(d)
        if self.a.uno("SELECT id FROM escritorios WHERE edita=? AND dueno=? AND estado NOT IN(?,?)", t["id"], p["id"], *FUERA):
            raise Problema("Ya tienes un escritorio para cambiar esta plantilla. Está en «Escritorios».", 409)
        e = self.s.crear(("Cambios: " + t["nombre"])[:40], p["id"], t["id"], ram, cpu, "internet", True, p, d)
        self.a.hacer("UPDATE escritorios SET edita=? WHERE id=?", t["id"], e["id"])
        self.p.anotar(r, f"Abre la plantilla «{t['nombre']}» para cambiarla")
        return web.json_response({"id": e["id"]}, status=201)

    async def publicar(self, r):
        """Publica los cambios como versión nueva de la plantilla."""
        e, p = self.p.suyo(r), r[PERSONA]
        t = self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista'", e["edita"])
        if not t or not self.p.gobierna_plantilla(p, t):
            raise Problema("La plantilla que se iba a cambiar ya no está disponible.", 404)
        async with self.hueco(e["volumen"], True):      # la versión nueva es un disco completo
            pass
        e = self.s.libre(e["id"])
        if e["estado"] != "listo":
            raise Problema("Inicia el escritorio antes de publicar los cambios.", 409)
        self.s.marcar(e["id"], "guardando")
        self.s.lanzar(e["id"], self._publicar(e, t["id"]), disco=True)
        self.p.anotar(r, f"Publica una versión nueva de la plantilla «{t['nombre']}»")
        return web.json_response({"ok": True}, status=202)

    async def _publicar(self, e, tid):
        vol = f"{self.m.prefijo}-plantilla-{tid}-{uuid.uuid4().hex[:8]}.qcow2"
        async with self.hueco(e["volumen"], True), self.obra(vol):
            if not e["so"]:
                await asyncio.to_thread(self.m.limpiar_identidad, e["uuid"])
            if not await self.s.parar(e, self.s.paciencia(e)):
                raise Problema("El escritorio no se ha apagado a tiempo. La versión no se ha publicado.")
            await asyncio.to_thread(self.m.copiar_disco, e["volumen"], vol)
            t = self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista'", tid)
            if not t:
                raise Problema("La plantilla se ha eliminado mientras tanto. La versión no se ha publicado.")
            for x in self.p.partes:
                await x.plantilla_guardada(e, t)
            # La versión anterior queda apuntada para borrarse cuando no quede ningún escritorio ni punto encima.
            viejo = [("INSERT OR IGNORE INTO sobrantes VALUES(?)", t["volumen"])] if t["volumen"].startswith(self.m.prefijo + "-") else []
            self.a.a_la_vez(*viejo, ("DELETE FROM sobrantes WHERE volumen=?", vol), ("UPDATE plantillas SET volumen=?, version=version+1 WHERE id=?", vol, tid),
                            ("UPDATE escritorios SET tocado=NULL WHERE id=?", e["id"]))         # lo suyo ya está en la plantilla
        self.s.marcar(e["id"], "apagado")
        await self.s.recoger()

    async def plantilla_dueno(self, r):
        """Pasa una plantilla a otra persona: dueno."""
        t, d, p = self.mandada(r), await cuerpo(r), r[PERSONA]
        q = self.a.uno("SELECT * FROM personas WHERE id=?", d.get("dueno")) if type(d.get("dueno")) is int else None
        if not q or not permisos.alcanza(self.a, p, q["id"]) or not permisos.al_menos(q, "docente"):
            raise Problema("Elige a alguien que pueda tener plantillas.")
        antes = self.a.uno("SELECT categoria FROM personas WHERE id=?", t["dueno"]) if t["dueno"] else None
        self.a.a_la_vez(("UPDATE plantillas SET dueno=? WHERE id=?", q["id"], t["id"]),
                        *([("DELETE FROM compartido WHERE tipo='plantilla' AND objeto=?", t["id"])] if antes and antes["categoria"] != q["categoria"] else []))
        self.p.anotar(r, f"Pasa la plantilla «{t['nombre']}» a {q['usuario']}")
        return web.json_response({"ok": True})

    async def plantilla_borrar(self, r):
        """Sin «arrastrar», solo si no la usa nadie. Con él van también sus escritorios, y tienen que ser tantos como se enseñaron. Igual con «despliegues»."""
        d, p = await cuerpo(r) if r.method == "POST" else {}, r[PERSONA]
        t = self.mandada(r)
        if t["id"] == FABRICA:
            raise Problema("La plantilla de fábrica no se puede eliminar. Puedes ocultarla.", 409)
        ve, otros, _ = self.usos(p, t)
        if otros:
            raise Problema(f"La usan {otros} escritorios de personas que no gestionas.", 409)
        if len(ve) != d.get("arrastrar", 0):
            raise Problema("Hay escritorios que usan esta plantilla. Revisa cuáles y vuelve a intentarlo.", 409)
        self.sin_despliegues(p, t, d.get("despliegues", 0))
        for e in ve:
            self.s.libre(e["id"])
        # Todo queda apuntado de una vez. Si no se conserva nada, entra ya caducado y la limpieza lo borra.
        self.a.a_la_vez(self.tirar("plantilla", t["id"], t["nombre"], t["dueno"], p, siempre=True), ("UPDATE plantillas SET estado='papelera' WHERE id=?", t["id"]),
                        *(self.tirar("escritorio", e["id"], e["nombre"], e["dueno"], p, t["id"], siempre=True) for e in ve))
        for e in ve:
            self.llevar(e["id"])
        self.p.anotar(r, f"Elimina la plantilla «{t['nombre']}»" + (f" y {len(ve)} escritorios" if ve else ""))
        self.pronto()
        return web.json_response({"ok": True})

    def ruta_portada(self, t):
        return self.portadas / (t["id"] + ".jpg")

    async def portada_ver(self, r):
        """Imagen de una plantilla, en JPEG."""
        t = self.a.uno("SELECT * FROM plantillas WHERE id=?", r.match_info["id"])
        if not t or not t["portada"] or not permisos.accesible(self.a, r[PERSONA], "plantilla", t["id"], t["dueno"]) or not self.ruta_portada(t).exists():
            raise Problema("No tiene portada.", 404)
        return web.Response(body=self.ruta_portada(t).read_bytes(), content_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    async def portada_poner(self, r):
        """Cambia la imagen de una plantilla: el archivo, hasta 5 MB."""
        t, buf = self.mandada(r), bytearray()
        async for trozo in r.content.iter_chunked(65536):
            buf += trozo
            if len(buf) > 5 * 2**20:
                raise Problema("La imagen puede ocupar hasta 5 MB.", 413)

        def preparar():
            from PIL import Image
            img = Image.open(io.BytesIO(bytes(buf)), formats=("PNG", "JPEG", "WEBP", "GIF"))
            if img.width * img.height > 40_000_000:
                raise ValueError("demasiado grande")
            img = img.convert("RGB")
            ancho, alto = min(img.width, img.height * 16 // 9), min(img.height, img.width * 9 // 16)
            x, y, out = (img.width - ancho) // 2, (img.height - alto) // 2, io.BytesIO()
            img.crop((x, y, x + ancho, y + alto)).resize((640, 360)).save(out, "JPEG", quality=84)      # se vuelve a dibujar: no se guarda nada de lo recibido
            return out.getvalue()
        try:
            foto = await asyncio.to_thread(preparar)
        except Exception:
            raise Problema("No se puede leer la imagen. Usa PNG, JPG, WEBP o GIF.")
        self.ruta_portada(t).write_bytes(foto)
        self.a.hacer("UPDATE plantillas SET portada=? WHERE id=?", int(time.time() * 1000), t["id"])
        return web.json_response({"ok": True})

    async def portada_quitar(self, r):
        """Quita la imagen de una plantilla."""
        t = self.mandada(r)
        self.a.hacer("UPDATE plantillas SET portada=NULL WHERE id=?", t["id"])
        self.ruta_portada(t).unlink(missing_ok=True)
        return web.json_response({"ok": True})

    # Espacio
    async def discos(self):
        hora, res = self.vistos
        if not res or time.monotonic() - hora > 10:
            res = await asyncio.to_thread(self.m.volumenes)
            self.vistos = (time.monotonic(), res)
        return res

    async def espacio(self, r):
        """Espacio que ocupa cada cosa."""
        p, discos = r[PERSONA], await self.discos()
        mide = lambda v: discos.get(v, {}).get("ocupado", 0)
        donde, args = permisos.alcance(p)
        puntos = {}
        for x in self.a.todos("SELECT escritorio, volumen FROM puntos"):
            puntos.setdefault(x["escritorio"], []).append(mide(x["volumen"]))
        es = [{**{k: e[k] for k in ("id", "nombre", "dueno", "dueno_nombre", "grupo", "categoria")}, "papelera": e["estado"] in FUERA, "ocupado": mide(e["volumen"]) + mide(e["disco2"]),
               "capacidad": discos.get(e["volumen"], {}).get("capacidad", 0), "puntos": len(puntos.get(e["id"], [])), "en_puntos": sum(puntos.get(e["id"], []))}
              for e in self.a.todos(f"SELECT e.*, p.nombre dueno_nombre, p.grupo, p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}", *args)]
        ts, contados = [], set()
        for t in self.a.todos("SELECT * FROM plantillas ORDER BY creado"):
            if self.p.gobierna_plantilla(p, t):
                ya = t["volumen"] in contados       # un duplicado no ocupa nada
                ts.append({"id": t["id"], "nombre": t["nombre"], "estado": t["estado"], "comparte": ya, "ocupado": 0 if ya else mide(t["volumen"])})
                contados.add(t["volumen"])
        res = {"escritorios": es, "plantillas": ts, "disco": await asyncio.to_thread(self.m.espacio)}
        for x in self.s.partes:
            x.al_medir(p, res, mide)
        if p["rol"] == "admin":
            res["versiones"] = sum(mide(x["volumen"]) for x in self.a.todos("SELECT volumen FROM sobrantes WHERE volumen NOT IN(SELECT volumen FROM plantillas)"))
            res["pupitre"] = sum(v["ocupado"] for n, v in discos.items() if n.startswith(self.m.prefijo + "-") or n in contados)
        return web.json_response(res)

    async def huerfanos(self):
        """Discos con nuestro prefijo que no nombra nadie: ninguna tabla, ninguna máquina en marcha y ningún trabajo a medias."""
        discos, en_marcha = await asyncio.to_thread(self.m.volumenes), await asyncio.to_thread(self.m.discos_en_marcha)
        with self.a.cerrojo:
            usados = apuntados(self.a.db, self.m.prefijo) | self.s.en_obra
        return {n: v for n, v in discos.items() if n.startswith(self.m.prefijo + "-") and n not in usados and n not in en_marcha}

    async def ver_huerfanos(self, r):
        """Discos que no usa nada."""
        return web.json_response([{"volumen": n, "ocupado": v["ocupado"], "base": v["base"] and os.path.basename(v["base"])} for n, v in sorted((await self.huerfanos()).items())])

    async def borrar_huerfanos(self, r):
        """Borra discos que no usa nada: volumenes."""
        pedidos = (await cuerpo(r)).get("volumenes")
        if not isinstance(pedidos, list) or not all(isinstance(v, str) for v in pedidos):
            raise Problema("Petición no válida.")
        hay = await self.huerfanos()
        quedan, hechos = [v for v in dict.fromkeys(pedidos) if v in hay], 0
        for _ in range(len(quedan)):            # primero caen los de encima; luego, sus bases
            for v in list(quedan):
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.m.borrar_disco, v)
                    quedan.remove(v)
                    hechos += 1
        self.vistos = (0, {})
        self.p.anotar(r, f"Borra {hechos} discos sin dueño")
        return web.json_response({"hechos": hechos, "quedan": quedan})

    # Ajustes
    async def ver_ajustes(self, r):
        """Ajustes de papelera, puntos y discos."""
        p, aj = r[PERSONA], self.a.ajuste("papelera", {})
        res = {"horas": aj.get("horas", 168), "categorias": {k: v for k, v in aj.get("categorias", {}).items() if p["rol"] == "admin" or k == p["categoria"]}}
        if p["rol"] == "admin":
            res.update(puntos=self.ajuste_puntos(), disco_maximo=self.a.ajuste("disco_maximo", 200))
        return web.json_response(res)

    async def poner_ajustes(self, r):
        """Cambia los ajustes: horas, categorias, puntos {maximo, auto}, disco_maximo."""
        d, p = await cuerpo(r), r[PERSONA]
        aj, queja = self.a.ajuste("papelera", {}), "La papelera puede guardar las cosas entre nada y un año."
        horas, cats, nuevas = aj.get("horas", 168), dict(aj.get("categorias", {})), d.get("categorias", {})
        if not isinstance(nuevas, dict):
            raise Problema("Petición no válida.")
        for c, h in nuevas.items():
            if p["rol"] != "admin" and c != p["categoria"] or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", c):
                raise Problema("Esa categoría no existe.", 404)
            if h is None:
                cats.pop(c, None)
            else:
                cats[c] = entero(h, 0, 8760, queja)
        otros = {}
        if p["rol"] == "admin":
            horas = entero(d.get("horas", horas), 0, 8760, queja)
            if "puntos" in d:
                x = d["puntos"]
                if not isinstance(x, dict) or x.get("auto") not in ("", *PLAZOS):
                    raise Problema("Revisa los puntos automáticos.")
                otros["puntos"] = {"maximo": entero(x.get("maximo"), 0, 20, "Se pueden guardar entre 0 y 20 puntos por escritorio."), "auto": x["auto"]}
            if "disco_maximo" in d:
                otros["disco_maximo"] = entero(d["disco_maximo"], 20, 2048, "El disco máximo va de 20 a 2048 GB.")
        for clave, valor in {**otros, "papelera": {"horas": horas, "categorias": cats}}.items():
            self.a.ajustar(clave, valor)
        self.p.anotar(r, "Cambia los ajustes de almacenamiento")
        return web.json_response({"ok": True})
