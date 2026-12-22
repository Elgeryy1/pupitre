"""El aula mientras ocurre: mirar o controlar, parar la clase, enseñar una pantalla, ayuda, mensajes y asistencia.
Lo que dura una clase vive en memoria: si el portal se reinicia, nadie se queda bloqueado."""
import asyncio, contextlib, json, logging, time, uuid
from urllib.parse import urlsplit
from aiohttp import WSMsgType, web
from . import permisos
from .almacen import Problema, texto
from .emision import Emisiones

log = logging.getLogger("vdi")
AUSENTE = 100           # s sin noticias del docente para soltar la clase. Un navegador oculto pregunta cada minuto
MANDO = 20              # s que se recuerda el modo «controlar» tras cortarse la conexión
ESQUEMA = """
CREATE TABLE IF NOT EXISTS conexiones(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, inicio REAL NOT NULL, fin REAL NOT NULL);
CREATE INDEX IF NOT EXISTS conexiones_fin ON conexiones(fin);
CREATE TABLE IF NOT EXISTS ayudas(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, cuando REAL NOT NULL, atendida REAL, por TEXT);
CREATE TABLE IF NOT EXISTS mensajes(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  de TEXT NOT NULL, texto TEXT NOT NULL, cuando REAL NOT NULL, leido REAL);
"""


class Aula:
    def abrir_aula(self):
        self.vistos, self.bloqueos, self.muestras = {}, [], []      # {id, persona, de, ambito, nombre, desde[, escritorio, titular]}
        self.modos, self.abiertas = {}, {}                          # (persona, escritorio): última vez que mandaba; conexión: fila de asistencia
        self.emisiones, self.mirones = Emisiones(), {}              # escritorio: [persona] que lo sigue en directo
        self.pulso, self.minutos = asyncio.Event(), 0

    def rutas_aula(self, g, d):
        return [web.get("/api/escritorios/{id}/aula", g(self.canal)), web.get("/api/escritorios/{id}/emision/pantalla", g(self.emision)),
                web.post("/api/aula/modo", d(self.modo)), web.post("/api/aula/bloquear", d(self.bloquear)), web.post("/api/aula/soltar", d(self.soltar)),
                web.post("/api/aula/mostrar", d(self.mostrar)), web.post("/api/aula/no-mostrar", d(self.no_mostrar)),
                web.post("/api/ayuda", g(self.pedir_ayuda)), web.post(r"/api/ayuda/{n:\d{1,15}}/atendida", d(self.atendida)),
                web.post("/api/mensajes", d(self.mensaje)), web.post("/api/mensajes/leidos", g(self.leidos)), web.get("/api/asistencia", d(self.asistencia))]

    def cambio(self):
        """Algo ha cambiado: se recalcula quién manda y se avisa a las consolas abiertas."""
        self.p.repasar()
        self.pulso.set()
        self.pulso = asyncio.Event()

    # Ámbito: un grupo («categoría/grupo») o un despliegue
    def ambito(self, p, x):
        tipo, valor = (x.get("tipo"), str(x.get("valor", ""))) if isinstance(x, dict) else (None, "")
        if tipo == "despliegue":
            return {"tipo": tipo, "valor": valor, "nombre": self.el_despliegue(p, valor)["nombre"]}
        if tipo == "grupo" and not valor.endswith("/") and self.alcanza_grupo(p, valor):
            return {"tipo": tipo, "valor": valor, "nombre": valor.partition("/")[2], "de": p["id"]}
        raise Problema("Elige un grupo o un despliegue.")

    def dentro_de(self, amb):
        """Condición SQL sobre «e» y «p» (la persona dueña). De un grupo, también quien lo tiene como adicional, si quien lo pide («de») llega a esa persona."""
        if amb["tipo"] == "despliegue":
            return "e.despliegue=?", [amb["valor"]]
        quien = self.a.uno("SELECT * FROM personas WHERE id=?", amb["de"])
        donde, args = permisos.alcance(quien) if quien else ("0", [])
        return f"p.rol='alumno' AND (p.categoria||'/'||p.grupo=? AND p.grupo<>'' OR {permisos.en_grupo()} AND {donde})", [amb["valor"], amb["valor"], *args]

    def esta_en(self, amb, escritorio):
        donde, args = self.dentro_de(amb)
        return bool(self.a.uno(f"SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND {donde}", escritorio, *args))

    # Quién manda en cada pantalla
    def bloqueo_de(self, persona, escritorio):
        if persona["rol"] != "alumno":
            return None
        return next((b for b in self.bloqueos if self.esta_en(b["ambito"], escritorio)), None)

    def manda(self, c):
        if c.propia:
            return not self.bloqueos or self.bloqueo_de(c.persona, c.e["id"]) is None
        clave = (c.persona["id"], c.e["id"])
        if clave in self.modos:
            self.modos[clave] = time.monotonic()
            return True
        return False

    async def modo(self, r):
        """Mira o controla un escritorio de tu clase: escritorio, modo (mirar o controlar)."""
        d, p = await self.cuerpo(r), self.quien(r)
        e = self.a.escritorio(str(d.get("escritorio", "")))
        self.p.puede(p, e)
        clave, controla = (p["id"], e["id"]), d.get("modo") == "controlar"
        if controla != (clave in self.modos):
            if controla:
                self.modos[clave] = time.monotonic()
                self.anotar(r, f"Toma el control de la pantalla de {self.p.dueno(e)}")
            else:
                del self.modos[clave]
            self.cambio()
        return web.json_response({"ok": True})

    async def bloquear(self, r):
        """Bloquea las pantallas de una clase: ambito {tipo, valor}."""
        d, p = await self.cuerpo(r), self.quien(r)
        amb = self.ambito(p, d.get("ambito"))
        if not any(b["persona"] == p["id"] and b["ambito"]["valor"] == amb["valor"] for b in self.bloqueos):
            self.bloqueos.append(dict(id=uuid.uuid4().hex[:8], persona=p["id"], de=p["nombre"], ambito=amb, desde=time.time()))
            self.vistos[p["id"]] = time.monotonic()
            self.anotar(r, f"Para la clase «{amb['nombre']}»: teclado y ratón bloqueados")
            self.cambio()
        return web.json_response({"ok": True})

    def _mio(self, p, lista, i):
        """Lo quita quien lo puso o cualquiera que gobierne ese ámbito."""
        x = next((x for x in lista if x["id"] == i), None)
        if x and x["persona"] != p["id"]:
            self.ambito(p, x["ambito"])
        return x

    async def soltar(self, r):
        """Quita un bloqueo: id."""
        d, p = await self.cuerpo(r), self.quien(r)
        if b := self._mio(p, self.bloqueos, d.get("id")):
            self.bloqueos.remove(b)
            self.anotar(r, f"Suelta la clase «{b['ambito']['nombre']}»")
            self.cambio()
        return web.json_response({"ok": True})

    async def mostrar(self, r):
        """Enseña un escritorio a una clase: ambito {tipo, valor}, escritorio."""
        d, p = await self.cuerpo(r), self.quien(r)
        amb, e = self.ambito(p, d.get("ambito")), self.a.escritorio(str(d.get("escritorio", "")))
        self.p.puede(p, e)
        if e["estado"] != "listo":
            raise Problema("Enciende antes ese escritorio.", 409)
        q = self.a.uno("SELECT id, nombre, usuario FROM personas WHERE id=?", e["dueno"])
        self.muestras = [m for m in self.muestras if m["ambito"]["valor"] != amb["valor"]]
        self.muestras.append(dict(id=uuid.uuid4().hex[:8], persona=p["id"], de=p["nombre"], ambito=amb, desde=time.time(), escritorio=e["id"],
                                  titular=q["nombre"], ajena=q["id"] != p["id"]))
        self.vistos[p["id"]] = time.monotonic()
        self.anotar(r, f"Muestra la pantalla de {q['usuario']} a «{amb['nombre']}»")
        self.cambio()
        return web.json_response({"ok": True})

    async def no_mostrar(self, r):
        """Deja de enseñar un escritorio: id."""
        d, p = await self.cuerpo(r), self.quien(r)
        if m := self._mio(p, self.muestras, d.get("id")):
            self.muestras.remove(m)
            self.anotar(r, f"Deja de mostrar una pantalla a «{m['ambito']['nombre']}»")
            self.cambio()
        return web.json_response({"ok": True})

    def muestra_de(self, persona):
        """La pantalla que se está enseñando a esa persona, si alguna."""
        if not self.muestras or persona["rol"] != "alumno":
            return None
        for m in reversed(self.muestras):
            donde, args = self.dentro_de(m["ambito"])
            if self.a.uno(f"SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.id=? AND {donde}", persona["id"], *args):
                return m
        return None

    # Emisión en directo, solo de ida: fijadas del docente y pantalla mostrada a la clase
    async def emision(self, r):
        """Pantalla que está mostrando el docente, por WebSocket (navegador)."""
        p, i = self.quien(r), r.match_info["id"]
        e = self.a.escritorio(i)

        def mostrada(q):
            m = self.muestra_de(q)
            return bool(m) and m["escritorio"] == i
        publico = mostrada(p)
        if not publico:
            self.p.puede(p, e)
        if not e or e["estado"] != "listo":
            raise Problema("El escritorio está parado.", 409)
        if len([x for x in self.mirones.get(i, ()) if x["id"] == p["id"]]) >= 4:
            raise Problema("Ya tienes esta pantalla abierta varias veces.", 429)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024, compress=False)
        await ws.prepare(r)
        ultima, vale = time.monotonic(), True

        def sigue():
            nonlocal ultima, vale
            if time.monotonic() - ultima > 3:
                ultima, q = time.monotonic(), self.p.persona_de(r)
                try:
                    vale = bool(q) and (mostrada(q) if publico else self.p.puede(q, self.a.escritorio(i)) is None)
                except Problema:
                    vale = False
            return vale

        async def escucha():                # solo para enterarse de que se va
            async for _ in ws:
                pass
        oye = asyncio.create_task(escucha())
        if not publico and (p["id"] != e["dueno"] or p.get("suplente")):
            self.mirones.setdefault(i, []).append(p)
            self.anotar(r, f"Fija la pantalla de {self.p.dueno(e)}")
            self.cambio()
        try:
            await self.emisiones.ver(i, lambda: self.m.pantalla(e["uuid"]), lambda: self.cursor(i), ws, sigue)
        except (ConnectionError, RuntimeError):
            pass
        finally:
            oye.cancel()
            if p in self.mirones.get(i, ()):
                self.mirones[i].remove(p)
                self.cambio()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws

    def cursor(self, i):
        """La imagen de la máquina no trae el puntero: se saca de lo que mueve quien manda en ella."""
        c = next((c for c in self.p.abiertas if c.e["id"] == i and c.filtro.manda and (c.filtro.x or c.filtro.y)), None)
        return (c.filtro.x, c.filtro.y) if c else None

    # Consolas abiertas: un canal por el que el servidor cuenta lo que pasa
    async def canal(self, r):
        """Avisos del aula para la pantalla abierta, por WebSocket (navegador)."""
        if urlsplit(r.headers.get("Origin") or "").netloc != r.host:
            raise Problema("Origen no permitido.", 403)
        e = self.p.suyo(r)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024)
        await ws.prepare(r)

        async def escucha():
            async for m in ws:
                if m.type != WSMsgType.TEXT:
                    break
        oye, ultimo = asyncio.create_task(escucha()), None
        try:
            while not ws.closed and not oye.done():
                pulso, p = self.pulso, self.p.persona_de(r)
                try:
                    e = self.a.escritorio(e["id"])
                    if not p:
                        break
                    self.p.puede(p, e)
                except Problema:
                    break
                self.vistos[p["id"]] = time.monotonic()
                dato = json.dumps(self.situacion(p, e), ensure_ascii=False)
                if dato != ultimo:
                    ultimo = dato
                    await ws.send_str(dato)
                espera = asyncio.create_task(pulso.wait())
                await asyncio.wait({oye, espera}, timeout=2, return_when=asyncio.FIRST_COMPLETED)
                espera.cancel()
        except ConnectionError:
            pass
        finally:
            oye.cancel()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws

    def situacion(self, p, e):
        """Lo que la consola necesita saber ahora mismo."""
        propia, i = p["id"] == e["dueno"], e["id"]
        ayuda = self.a.uno("SELECT id, cuando FROM ayudas WHERE persona=? AND atendida IS NULL", e["dueno"])
        res = {"propia": propia, "vigilada": propia and p["rol"] == "alumno", "mostrada": next((m["ambito"]["nombre"] for m in self.muestras if m["escritorio"] == i), None),
               "dentro": self.quien_mira(i, p["id"]), "ayuda": ayuda and {"id": ayuda["id"], "cuando": ayuda["cuando"]}}
        if not propia:
            q = self.a.uno("SELECT nombre FROM personas WHERE id=?", e["dueno"])
            return {**res, "de": q["nombre"], "modo": "controlar" if (p["id"], i) in self.modos else "mirar", "parada": any(self.esta_en(b["ambito"], i) for b in self.bloqueos)}
        b, m = self.bloqueo_de(p, i), self.muestra_de(p)
        if ayuda:
            res["ayuda"]["puesto"] = 1 + self.a.uno("SELECT COUNT(*) n FROM ayudas a JOIN personas q ON q.id=a.persona WHERE a.atendida IS NULL AND a.cuando<? AND q.categoria=? AND q.grupo=?",
                                                     ayuda["cuando"], p["categoria"], p["grupo"])["n"]
        return {**res, "bloqueo": b and {"de": b["de"]}, "mensajes": self.mensajes_de(p),
                "muestra": m and m["escritorio"] != i and {"escritorio": m["escritorio"], "de": m["de"], "titular": m["titular"], "ajena": m["ajena"]} or None,
                "tareas": self.tareas_de(p, i), "recogiendo": self.recogiendo(i)}

    def quien_mira(self, i, menos):
        """[{nombre, modo}] de quienes están dentro, sin repetir personas."""
        l = {}
        for c in self.p.abiertas:
            if c.e["id"] == i and not c.propia and (c.persona["id"] != menos or c.persona.get("suplente")):
                l[c.persona["id"]] = {"nombre": "Administración" if c.persona.get("suplente") else c.persona["nombre"], "modo": "controlar" if c.filtro.manda else l.get(c.persona["id"], {}).get("modo", "mirar")}
            elif c.e["id"] == i and c.enlace:       # sin cuenta no se sabe quién es, pero sí que hay alguien
                l["enlace"] = {"nombre": "Alguien con el enlace directo", "modo": "controlar"}
        for q in self.mirones.get(i, ()):
            if q["id"] != menos or q.get("suplente"):
                l.setdefault(q["id"], {"nombre": "Administración" if q.get("suplente") else q["nombre"], "modo": "mirar"})
        for q, nombre, modo in self.otros_dentro(i):
            if q != menos:
                l[q, modo] = {"nombre": nombre, "modo": modo}
        return sorted(l.values(), key=lambda x: x["nombre"])

    def otros_dentro(self, i):
        return [y for x in self.p.partes for y in x.tambien_dentro(i)]

    # Ayuda
    async def pedir_ayuda(self, r):
        """Pide ayuda desde un escritorio o la retira: escritorio, pedir."""
        d, p = await self.cuerpo(r), self.quien(r)
        e = self.a.escritorio(str(d.get("escritorio", "")))
        if not e or e["dueno"] != p["id"]:
            raise Problema("Ese escritorio no existe.", 404)
        self.p.puede(p, e)
        abierta = self.a.uno("SELECT id FROM ayudas WHERE persona=? AND atendida IS NULL", p["id"])
        if d.get("pedir") is False:
            self.a.hacer("DELETE FROM ayudas WHERE persona=? AND atendida IS NULL", p["id"])
        elif abierta:
            self.a.hacer("UPDATE ayudas SET escritorio=? WHERE id=?", e["id"], abierta["id"])
        else:
            self.a.hacer("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(?,?,?)", p["id"], e["id"], time.time())
            self.anotar(r, "Pide ayuda")
        self.cambio()
        return web.json_response({"ok": True})

    async def atendida(self, r):
        """Da por atendida una petición de ayuda."""
        p = self.quien(r)
        x = self.a.uno("SELECT * FROM ayudas WHERE id=?", int(r.match_info["n"]))
        if not x:
            raise Problema("Esa petición ya no está.", 404)
        self.p.puede(p, self.a.escritorio(x["escritorio"]))
        if not x["atendida"]:
            self.a.hacer("UPDATE ayudas SET atendida=?, por=? WHERE id=?", time.time(), p["usuario"], x["id"])
            self.anotar(r, f"Atiende a {self.a.uno('SELECT usuario FROM personas WHERE id=?', x['persona'])['usuario']}")
            self.cambio()
        return web.json_response({"ok": True})

    # Mensajes
    def decir(self, persona, de, que):
        self.a.hacer("INSERT INTO mensajes(persona,de,texto,cuando) VALUES(?,?,?,?)", persona, de, que, time.time())

    async def mensaje(self, r):
        """Envía un mensaje a un escritorio o a una clase: texto y escritorio, o ambito {tipo, valor}."""
        d, p = await self.cuerpo(r), self.quien(r)
        que = texto(d.get("texto"), "el mensaje", 300)
        if d.get("escritorio"):
            e = self.a.escritorio(str(d["escritorio"]))
            self.p.puede(p, e)
            para, nombre = [e["dueno"]], self.p.dueno(e)
        else:
            amb = self.ambito(p, d.get("ambito"))
            donde, args = self.dentro_de(amb)
            para = [x["id"] for x in self.a.todos(f"SELECT DISTINCT p.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}", *args)]
            nombre = f"«{amb['nombre']}»"
        for i in para:
            if i != p["id"]:
                self.decir(i, p["nombre"], que)
        self.anotar(r, f"Envía un mensaje a {nombre}")
        self.cambio()
        return web.json_response({"hechos": len(para)})

    def mensajes_de(self, p):
        return self.a.todos("SELECT id, de, texto, cuando FROM mensajes WHERE persona=? AND leido IS NULL ORDER BY id DESC LIMIT 10", p["id"])

    async def leidos(self, r):
        """Marca tus mensajes como leídos: ids."""
        d, p = await self.cuerpo(r), self.quien(r)
        l = d.get("ids")
        if not isinstance(l, list) or len(l) > 100 or not all(type(i) is int and 0 < i < 2**53 for i in l):
            raise Problema("Petición no válida.")
        for i in l:
            self.a.hacer("UPDATE mensajes SET leido=? WHERE id=? AND persona=? AND leido IS NULL", time.time(), i, p["id"])
        self.cambio()
        return web.json_response({"ok": True})

    # Asistencia: cuenta estar con la pantalla propia abierta. Con un enlace directo no se sabe quién es
    def al_abrir_pantalla(self, c):
        if c.propia and not c.enlace:
            t = time.time()
            self.abiertas[c] = self.a.hacer("INSERT INTO conexiones(persona,escritorio,inicio,fin) VALUES(?,?,?,?)", c.persona["id"], c.e["id"], t, t).lastrowid
        self.cambio()

    def al_cerrar_pantalla(self, c):
        if n := self.abiertas.pop(c, None):
            self.a.hacer("UPDATE conexiones SET fin=? WHERE id=?", time.time(), n)
        self.cambio()

    async def asistencia(self, r):
        """Quién usó su escritorio y cuánto rato. En la dirección: desde y hasta (hora Unix), tipo y valor del ámbito."""
        p = self.quien(r)
        try:
            desde, hasta = float(r.query.get("desde", "")), float(r.query.get("hasta", ""))
        except ValueError:
            raise Problema("Revisa la fecha y las horas.")
        if not 0 < desde < hasta <= desde + 366 * 86400:
            raise Problema("La hora de fin tiene que ser posterior a la de inicio.")
        amb = self.ambito(p, {"tipo": r.query.get("tipo"), "valor": r.query.get("valor")})
        donde, args = self.dentro_de(amb)
        gente = self.gente(amb["valor"]) if amb["tipo"] == "despliegue" else self.a.todos(
            f"SELECT p.id, p.nombre, p.usuario, p.grupo FROM personas p WHERE p.activa=1 AND {donde} ORDER BY p.nombre", *args)
        tramos, ahora = {}, time.time()
        vivas = set(self.abiertas.values())
        for x in self.a.todos("SELECT id, persona, inicio, fin FROM conexiones WHERE fin>=? AND inicio<=? ORDER BY inicio", desde, hasta):
            tramos.setdefault(x["persona"], []).append((max(desde, x["inicio"]), min(hasta, ahora if x["id"] in vivas else x["fin"])))
        filas = []
        for q in gente:
            total, final, l = 0, 0, tramos.get(q["id"], [])
            for a, b in l:                      # dos pestañas a la vez no cuentan doble
                total += max(0, b - max(a, final))
                final = max(final, b)
            filas.append({"id": q["id"], "nombre": q["nombre"], "usuario": q["usuario"], "grupo": q["grupo"], "entrada": l[0][0] if l else None, "salida": final or None, "segundos": round(total)})
        return web.json_response({"nombre": amb["nombre"], "filas": filas})

    # Estado y mantenimiento
    def estado_aula(self, p, res):
        self.vistos[p["id"]] = time.monotonic()
        if not permisos.al_menos(p, "docente"):
            res["mensajes"] = self.mensajes_de(p)
            m = self.muestra_de(p)
            res["muestra"] = m and {"escritorio": m["escritorio"], "de": m["de"], "titular": m["titular"], "ajena": m["ajena"]}
            return
        donde, args = self.p.alcance(p)
        res["ayudas"] = self.a.todos("SELECT a.id, a.cuando, a.escritorio, p.nombre, p.grupo, e.estado FROM ayudas a JOIN escritorios e ON e.id=a.escritorio "
                                     f"JOIN personas p ON p.id=a.persona WHERE a.atendida IS NULL AND a.persona<>? AND {donde} ORDER BY a.cuando", p["id"], *args)

        def ve(x):
            try:
                return x["persona"] == p["id"] or bool(self.ambito(p, x["ambito"]))
            except Problema:
                return False
        res["bloqueos"], res["muestras"] = [b for b in self.bloqueos if ve(b)], [m for m in self.muestras if ve(m)]
        for e in res["escritorios"]:
            if e["mirando"] or e["id"] in self.mirones or self.otros_dentro(e["id"]):
                e["dentro"] = self.quien_mira(e["id"], None)
                e["en_uso"] = any(c.e["id"] == e["id"] and c.propia for c in self.p.abiertas)

    def al_cambiar_aula(self, e, antes):
        if any(m["escritorio"] == e["id"] for m in self.muestras) and e["estado"] not in ("listo", "arrancando"):
            self.muestras = [m for m in self.muestras if m["escritorio"] != e["id"]]
            self.cambio()

    def tarea_aula(self):
        ahora = time.monotonic()
        fuera = lambda x: ahora - self.vistos.get(x["persona"], 0) > AUSENTE
        if any(map(fuera, self.bloqueos)) or any(map(fuera, self.muestras)):
            for x in filter(fuera, self.bloqueos):
                self.a.anotar("portal", f"Suelta la clase «{x['ambito']['nombre']}»: {x['de']} ya no está")
            self.bloqueos, self.muestras = [x for x in self.bloqueos if not fuera(x)], [x for x in self.muestras if not fuera(x)]
            self.cambio()
        for clave in [k for k, t in self.modos.items() if ahora - t > MANDO]:
            del self.modos[clave]
        if ahora - self.minutos > 30:           # si el portal cae, se pierde como mucho medio minuto de asistencia
            self.minutos = ahora
            for n in self.abiertas.values():
                self.a.hacer("UPDATE conexiones SET fin=? WHERE id=?", time.time(), n)
            self.a.hacer("DELETE FROM conexiones WHERE fin<?", time.time() - 365 * 86400)
            self.a.hacer("DELETE FROM mensajes WHERE cuando<?", time.time() - 30 * 86400)
            self.a.hacer("UPDATE ayudas SET atendida=?, por='portal' WHERE atendida IS NULL AND cuando<?", time.time(), time.time() - 6 * 3600)
