"""Recursos: redes de prácticas, límites de velocidad, reservas, horarios, aceleración 3D y estado del servidor.
Las reglas viven en redes.py, limites.py, reservas.py, horarios.py y servidor.py; aquí solo se enganchan al portal."""
import asyncio, logging, time
from xml.etree import ElementTree
from aiohttp import web
from . import Parte
from .. import permisos
from ..almacen import Problema
from ..horarios import ESQUEMA as E_HORARIOS, Horarios
from ..limites import CAMPOS, FABRICA, Limites
from ..redes import COLUMNAS as C_REDES, ESQUEMA as E_REDES, MAX_TARJETAS, Redes
from ..reservas import ESQUEMA as E_RESERVAS, Reservas
from ..servidor import ESQUEMA as E_SERVIDOR, Servidor, tarjeta_grafica
from ..web import PERSONA, cuerpo, solo

log = logging.getLogger("vdi")
bien = lambda **x: web.json_response({"ok": True, **x})


class Modulo(Parte):
    esquema = E_REDES + E_RESERVAS + E_HORARIOS + E_SERVIDOR
    columnas = {"escritorios": {"red_sitio": "INTEGER NOT NULL DEFAULT 0", "limites": "TEXT NOT NULL DEFAULT ''"}, **C_REDES}
    cada = 5

    def __init__(self, portal):
        super().__init__(portal)
        self.redes, self.limites = Redes(self.a), Limites(self.a, self.m)
        self.redes.mbps = self.limites.practicas
        self.reservas = Reservas(self.a, self.s)
        self.horarios, self.servidor = Horarios(self.a, self.s, self.reservas), Servidor(self.a, self.m, self.s)
        self.horarios.alcance = self.p.alcance
        self.finales, self.vuelta = {}, 0         # finales: {escritorio: (hora, por qué, horario)}

    def rutas(self):
        g, d, a = (lambda f, r=r: solo(r, f) for r in ("alumno", "docente", "admin"))
        n = r"{id:\d{1,12}}"
        return [web.get("/api/redes", d(self.redes_lista)), web.post("/api/redes", d(self.red_nueva)), web.post(f"/api/redes/{n}", g(self.red_cambia)),
                web.delete(f"/api/redes/{n}", d(self.red_borra)), web.post(f"/api/redes/{n}/conectar", d(self.red_conecta)), web.post(f"/api/redes/{n}/compartir", d(self.red_comparte)),
                web.post("/api/redes-personales", d(self.red_personales)),
                web.get("/api/recursos/escritorio/{id}", g(self.uno)), web.post("/api/recursos/escritorio/{id}/{que:redes|usos|limites}", g(self.uno_cambia)),
                web.get("/api/recursos", g(self.recursos_lista)), web.post("/api/recursos", a(self.recurso_pone)), web.post(r"/api/recursos/{id:[a-z0-9]{1,20}}", a(self.recurso_pone)),
                web.delete(r"/api/recursos/{id:[a-z0-9]{1,20}}", a(self.recurso_borra)),
                web.get("/api/reservas", g(self.reservas_lista)), web.post("/api/reservas", g(self.reserva_nueva)), web.delete(f"/api/reservas/{n}", g(self.reserva_borra)),
                web.delete(f"/api/recados/{n}", g(self.recado_borra)),
                web.get("/api/reglas", a(self.reglas_lista)), web.post("/api/reglas", a(self.regla_pone)), web.post(f"/api/reglas/{n}", a(self.regla_pone)), web.delete(f"/api/reglas/{n}", a(self.regla_borra)),
                web.get("/api/horarios", d(self.horarios_lista)), web.post("/api/horarios", d(self.horario_pone)), web.post(f"/api/horarios/{n}", d(self.horario_pone)),
                web.delete(f"/api/horarios/{n}", d(self.horario_borra)), web.post(f"/api/horarios/{n}/saltar", d(self.horario_salta)), web.post(f"/api/horarios/{n}/dueno", solo("gestor", self.horario_dueno)), web.post("/api/festivos", a(self.festivos)),
                web.get("/api/servidor", a(self.ver_servidor)), web.get("/api/limites", a(self.limites_lee)), web.post("/api/limites", a(self.limites_pone))]

    # Ciclo del portal
    async def abrir(self):
        self.reservas.sembrar()
        await asyncio.to_thread(self.redes.abrir)

    async def cerrar(self):
        await asyncio.to_thread(self.redes.cerrar)

    async def tarea(self):
        self.vuelta += 1
        await asyncio.to_thread(self.redes.vigilar)
        self.horarios.pasar()
        self.terminar()
        if self.vuelta % 12 == 2:
            await asyncio.to_thread(self.servidor.anotar)
        if self.vuelta % 120 == 1:
            self.redes.limpiar()
            self.reservas.limpiar()
            self.horarios.limpiar()

    def terminar(self):
        """Para lo que se ha quedado sin reserva o estorba a una clase, y apunta lo que se parará pronto para avisar."""
        ahora, finales = time.time(), {}
        for i, (t, h) in self.horarios.por_parar().items():
            finales[i] = (t, "horario", h)
        for x in self.reservas.vencidos():
            self.parar(x["id"], f"Ha terminado la reserva de «{x['nombre']}».")
        for x in self.a.todos("SELECT u.escritorio, u.hasta FROM usa u JOIN recursos r ON r.id=u.recurso AND r.obligatoria=1 WHERE u.hasta>? AND u.hasta<?", ahora, ahora + 900):
            if "paradas" not in self.s.sin(x["escritorio"]) and (x["escritorio"] not in finales or finales[x["escritorio"]][0] > x["hasta"]):
                finales[x["escritorio"]] = (x["hasta"], "reserva", 0)
        for x in self.reservas.estorban():
            if x["cuando"] <= ahora:
                self.parar(x["id"], "Se ha parado para dejar memoria a una clase con reserva.")
            elif x["id"] not in finales:
                finales[x["id"]] = (x["cuando"], "sitio", 0)
        self.finales = finales

    def parar(self, i, motivo):
        self.s.motivos[i] = motivo
        try:
            self.s.exige(i, "paradas")
            self.s.apagar(i)
        except Problema:
            self.s.motivos.pop(i, None)     # ocupado: se intenta en la próxima vuelta

    # Enganches
    def antes_de_encender(self, e):
        self.reservas.permitir(e)

    def al_cambiar(self, e, antes):
        if e["estado"] in ("apagado", "error"):
            self.redes.apagado(e["id"])
        elif e["estado"] == "papelera":
            self.reservas.soltar("el escritorio se ha eliminado", "ambito='escritorio' AND objeto=?", e["id"])

    def al_borrar(self, e):
        self.reservas.soltar("el escritorio se ha eliminado", "ambito='escritorio' AND objeto=?", e["id"])
        self.redes.olvidar_escritorio(e["id"])
        self.a.hacer("DELETE FROM usa WHERE escritorio=?", e["id"])

    def al_borrar_persona(self, p, heredero):
        """Lo que sirve a un grupo sigue con quien hereda; lo suyo se va."""
        for x in self.a.todos("SELECT id FROM redes WHERE dueno=?" + (" AND clase='personal'" if heredero else ""), p["id"]):
            self.redes.borrar(x)
        self.a.hacer("DELETE FROM reservas WHERE persona=? AND (ambito='escritorio' OR ? IS NULL)", p["id"], heredero)
        self.a.hacer("DELETE FROM recados WHERE persona=?", p["id"])
        if heredero:
            for t, c in (("redes", "dueno"), ("reservas", "persona"), ("horarios", "persona")):
                self.a.hacer(f"UPDATE {t} SET {c}=? WHERE {c}=?", heredero, p["id"])
        else:
            self.a.hacer("DELETE FROM horarios WHERE persona=?", p["id"])

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        antes, ahora = f"{categoria}/{viejo}", nuevo and f"{categoria}/{nuevo}"
        self.a.hacer("UPDATE redes SET grupo=? WHERE categoria=? AND grupo=?", nuevo or "", categoria, viejo)
        if not nuevo:
            self.reservas.soltar(f"el grupo {viejo} se ha eliminado", "ambito='grupo' AND objeto=?", antes)
        for t in ("reservas", "horarios"):
            if ahora:
                self.a.hacer(f"UPDATE {t} SET objeto=? WHERE ambito='grupo' AND objeto=?", ahora, antes)
            else:
                self.a.hacer(f"DELETE FROM {t} WHERE ambito='grupo' AND objeto=?", antes)

    def al_cambiar_categoria(self, p, nueva):
        """Lo que servía a los grupos de antes sigue, con gestión de esa categoría o, si no hay, con administración: como al eliminar su cuenta."""
        self.a.hacer("UPDATE reservas SET categoria=? WHERE persona=? AND ambito='escritorio'", nueva, p["id"])
        q = p["rol"] != "admin" and self.a.uno("SELECT id FROM personas WHERE id<>? AND activa=1 AND (rol='admin' OR rol='gestor' AND categoria=?) ORDER BY rol='admin', id", p["id"], p["categoria"])
        if q:
            self.a.hacer("UPDATE redes SET dueno=? WHERE dueno=? AND clase='grupo' AND categoria=?", q["id"], p["id"], p["categoria"])
            for t in ("reservas", "horarios"):
                self.a.hacer(f"UPDATE {t} SET persona=? WHERE persona=? AND ambito='grupo' AND substr(objeto,1,?)=?", q["id"], p["id"], len(p["categoria"]) + 1, p["categoria"] + "/")

    def al_borrar_categoria(self, categoria):
        for x in self.a.todos("SELECT id FROM redes WHERE categoria=?", categoria):
            self.redes.borrar(x)
        for t in ("reservas", "horarios"):
            self.a.hacer(f"DELETE FROM {t} WHERE ambito='grupo' AND substr(objeto,1,?)=?", len(categoria) + 1, categoria + "/")

    def al_mudar(self, de, a):
        vieja, mia = (self.a.uno("SELECT * FROM redes WHERE clase='personal' AND dueno=?", x["id"]) for x in (de, a))
        if vieja and mia:               # las dos tenían red personal: los escritorios que llegan pasan a la de quien los recibe
            for x in self.a.todos("SELECT e.* FROM escritorios e JOIN tarjetas t ON t.escritorio=e.id WHERE t.red=? AND e.dueno=?", vieja["id"], a["id"]):
                self.redes.desconectar(x, vieja["id"])
                self.redes.conectar(x, mia)
        self.a.hacer("UPDATE redes SET dueno=? WHERE dueno=? AND (clase='grupo' OR ?)", a["id"], de["id"], int(not mia))
        for t in ("reservas", "horarios", "recados"):
            self.a.hacer(f"UPDATE {t} SET persona=? WHERE persona=?", a["id"], de["id"])

    def al_cambiar_dueno(self, e, nuevo):
        self.a.hacer("DELETE FROM reservas WHERE ambito='escritorio' AND objeto=? AND persona=?", e["id"], e["dueno"])
        for x in self.a.todos("SELECT r.id FROM tarjetas t JOIN redes r ON r.id=t.red WHERE t.escritorio=? AND r.clase='personal'", e["id"]):
            self.redes.desconectar(e, x["id"])

    def al_crear(self, persona, e, datos):
        quien, r = persona or self.a.uno("SELECT * FROM personas WHERE id=?", e["dueno"]), datos.get("red_practicas")
        if r == "personal":
            self.redes.conectar(e, self.redes.propia(e["dueno"]))
        elif r:
            self.redes.conectar(e, self.redes.ver(quien, int(r) if str(r).isdigit() else -1))
        if datos.get("recurso"):
            self.reservas.poner_usos(quien, e, [datos["recurso"]])

    def dominio(self, e, raiz):
        self.redes.dominio(e, raiz)
        self.limites.dominio(e, raiz)
        if self.a.uno("SELECT 1 FROM usa WHERE escritorio=? AND recurso='grafica'", e["id"]):
            nodo, video = tarjeta_grafica(), raiz.find("devices/video/model")
            if not nodo:
                raise Problema("Este servidor no tiene una gráfica que se pueda compartir. Quita la aceleración 3D del escritorio.")
            if video is None or video.get("type") != "virtio":
                raise Problema("La aceleración 3D necesita la pantalla de tipo Virtio.")
            ElementTree.SubElement(video, "acceleration", accel3d="yes")
            ElementTree.SubElement(ElementTree.SubElement(raiz.find("devices"), "graphics", type="egl-headless"), "gl", rendernode=nodo)

    def estado(self, persona, res):
        redes, usos = {}, {}
        for x in self.a.todos("SELECT t.escritorio, r.id, r.nombre, r.clase FROM tarjetas t JOIN redes r ON r.id=t.red ORDER BY t.orden"):
            redes.setdefault(x["escritorio"], []).append({"id": x["id"], "nombre": x["nombre"], "clase": x["clase"]})
        for x in self.a.todos("SELECT u.escritorio, r.id, r.nombre FROM usa u JOIN recursos r ON r.id=u.recurso"):
            usos.setdefault(x["escritorio"], []).append({"id": x["id"], "nombre": x["nombre"]})
        for e in res["escritorios"]:
            e["redes"], e["recursos"], f = redes.get(e["id"], []), usos.get(e["id"], []), self.finales.get(e["id"])
            e["fin"] = {"hora": f[0], "por": f[1], "horario": f[2] if permisos.al_menos(persona, "docente") else 0} if f else None
        res["reservables"] = [{"id": r["id"], "nombre": r["nombre"]} for r in self.a.todos("SELECT id, nombre FROM recursos WHERE activo=1 ORDER BY creado")
                              if permisos.accesible(self.a, persona, "recurso", r["id"])]
        res["recados"] = self.a.todos("SELECT id, texto FROM recados WHERE persona=? ORDER BY id DESC LIMIT 5", persona["id"])
        res["redes_usables"] = [{"id": r["id"], "nombre": r["nombre"]} for r in self.a.todos("SELECT * FROM redes WHERE clase='grupo' ORDER BY nombre") if self.redes.puede_usar(persona, r)]

    # Redes
    def red_publica(self, persona, r):
        x = {k: r[k] for k in ("id", "nombre", "clase", "categoria", "grupo", "rango")}
        en = self.a.todos("SELECT e.id, e.nombre, e.estado, e.dueno, p.nombre dueno_nombre, t.numero, n.puerto FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio JOIN personas p ON p.id=e.dueno "
                          "LEFT JOIN enchufes n ON n.escritorio=e.id AND n.red=t.red WHERE t.red=? AND e.estado NOT IN('papelera','desechando') ORDER BY p.nombre, e.nombre", r["id"])
        cuenta = self.redes.cuenta
        x.update(dhcp=bool(r["dhcp"]), falsear=bool(r["falsear"]), proteger=bool(r["proteger"]), mia=self.redes.gobierna(persona, r), de=(self.a.uno("SELECT nombre FROM personas WHERE id=?", r["dueno"]) or {"nombre": ""})["nombre"],
                 escritorios=[{"id": e["id"], "nombre": e["nombre"], "dueno": e["dueno_nombre"], "estado": e["estado"], "ip": self.redes.ip({**r, "numero": e["numero"]}),
                               "unido": e["puerto"] is not None, "octetos": cuenta.get(e["puerto"], (0, 0, 0))[1]} for e in en if permisos.alcanza(self.a, persona, e["dueno"])],
                 total=len(en))
        return x

    async def redes_lista(self, r):
        """Redes de prácticas que puedes usar."""
        p = r[PERSONA]
        self.redes.mandar('{"cuenta": 1}')
        await asyncio.sleep(0.05)
        l = [x for x in self.a.todos("SELECT * FROM redes ORDER BY clase, nombre, id") if self.redes.puede_usar(p, x)]
        res = [self.red_publica(p, x) for x in l]
        for x, y in zip(l, res):
            if y["mia"] and x["clase"] == "grupo":
                y["compartida"] = permisos.compartido_con(self.a, "red", x["id"])
        return web.json_response([x for x in res if x["clase"] == "grupo" or x["total"]])

    async def red_nueva(self, r):
        """Crea una red de prácticas: nombre, grupo, rango, dhcp, falsear, proteger."""
        d = await cuerpo(r)
        x = self.redes.crear(r[PERSONA], d)
        self.p.anotar(r, f"Crea la red de prácticas «{x['nombre']}» para {x['grupo']}")
        return bien(id=x["id"])

    async def red_cambia(self, r):
        """Cambia una red de prácticas: nombre, rango, dhcp, falsear, proteger."""
        x = self.redes.suya(r[PERSONA], int(r.match_info["id"]))
        await asyncio.to_thread(self.redes.cambiar, x, await cuerpo(r))
        self.p.anotar(r, f"Cambia la red «{x['nombre']}»")
        return bien(aviso=self.redes.chocan([e["id"] for e in self.a.todos("SELECT e.id, e.dueno FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=?", x["id"])
                                              if permisos.alcanza(self.a, r[PERSONA], e["dueno"])]))

    async def red_borra(self, r):
        """Elimina una red de prácticas."""
        x = self.redes.suya(r[PERSONA], int(r.match_info["id"]))
        self.redes.borrar(x)
        self.p.anotar(r, f"Elimina la red «{x['nombre']}»")
        return bien()

    async def red_comparte(self, r):
        """Con quién se comparte una red: con [{con, valor}]."""
        x, d = self.redes.suya(r[PERSONA], int(r.match_info["id"])), await cuerpo(r)
        if x["clase"] == "personal":
            raise Problema("Una red personal no se comparte.")
        permisos.compartir(self.a, r[PERSONA], "red", x["id"], d.get("con"))
        return bien()

    def del_grupo(self, persona, objeto):
        if not self.reservas.lleva(persona, objeto):
            raise Problema("Elige uno de tus grupos.")
        return [e for e in self.horarios.del_grupo(persona, objeto) if e["estado"] != "borrando"]

    async def red_conecta(self, r):
        """Conecta o quita de una vez los escritorios de un grupo, o los de la lista."""
        p, d = r[PERSONA], await cuerpo(r)
        red, quitar = self.redes.ver(p, int(r.match_info["id"])), d.get("quitar") is True
        if quitar and not self.redes.gobierna(p, red):
            raise Problema("Esa red es de otra persona.", 403)
        if d.get("grupo"):
            es = self.del_grupo(p, d["grupo"])
        else:
            l = d.get("escritorios")
            es = [self.a.escritorio(i) for i in l[:500] if isinstance(i, str)] if isinstance(l, list) else []
            if not es:
                raise Problema("Elige los escritorios.", 404)
            for e in es:
                self.p.puede(p, e)
        for e in es:
            self.s.exige(e["id"], "cambios")
        n = 0
        with self.a.cerrojo:
            for e in es:
                if quitar:
                    self.redes.desconectar(e, red["id"])
                    n += 1
                else:
                    n += bool(self.redes.conectar(e, red))
        self.redes.sincronizar()
        self.p.anotar(r, f"{'Quita' if quitar else 'Conecta'} {n} escritorios {'de' if quitar else 'a'} la red «{red['nombre']}»")
        return bien(hechos=n, marcha=sum(e["estado"] in ("listo", "arrancando") for e in es), aviso="" if quitar else self.redes.chocan([e["id"] for e in es]))

    async def red_personales(self, r):
        """Da a cada persona de un grupo su red personal: grupo."""
        d = await cuerpo(r)
        n, es = 0, self.del_grupo(r[PERSONA], d.get("grupo"))
        with self.a.cerrojo:
            for e in es:
                n += bool(self.redes.conectar(e, self.redes.propia(e["dueno"])))
        self.p.anotar(r, f"Da su red personal a {n} escritorios de {d['grupo'].split('/', 1)[1]}")
        return bien(hechos=n, marcha=sum(e["estado"] in ("listo", "arrancando") for e in es), aviso=self.redes.chocan([e["id"] for e in es]))

    # Un escritorio
    async def uno(self, r):
        """Redes, recursos y límites de un escritorio."""
        e, p = self.p.suyo(r), r[PERSONA]
        redes = [{"id": x["id"], "nombre": x["nombre"], "clase": x["clase"]} for x in self.a.todos("SELECT * FROM redes WHERE clase='grupo' OR dueno=? ORDER BY clase DESC, nombre", e["dueno"])
                 if self.redes.puede_usar(p, x)]
        unidas = {x["red"] for x in self.a.todos("SELECT red FROM enchufes WHERE escritorio=?", e["id"])}
        return web.json_response({
            "tarjetas": [{**x, "unida": x["red"] in unidas} for x in self.redes.lista(e)], "redes": redes, "personal": any(x["clase"] == "personal" for x in redes), "maximo": MAX_TARJETAS, "choque": self.redes.choque(e["id"]),
            "fijo": p["rol"] == "alumno" and e["creador"] != p["id"], "marcha": e["estado"] in ("listo", "arrancando"),
            "usos": [x["recurso"] for x in self.a.todos("SELECT recurso FROM usa WHERE escritorio=?", e["id"])], "limites": self.limites.de(e), "heredados": self.limites.de(e, False)})

    async def uno_cambia(self, r):
        """redes (redes: lista de ids, 0 es internet), usos (usos: lista de recursos) o limites."""
        e, p, d, que, aviso = self.p.suyo(r), r[PERSONA], await cuerpo(r), r.match_info["que"], None
        if que == "redes":
            ids = d.get("redes")
            if isinstance(ids, list) and "personal" in ids:
                ids = [self.redes.propia(e["dueno"])["id"] if x == "personal" else x for x in ids]
            self.redes.ordenar(p, e, ids)
            aviso = self.redes.choque(e["id"])
        elif que == "usos":
            self.reservas.poner_usos(p, e, d.get("usos"))
        else:
            if p["rol"] == "alumno":
                raise Problema("No tienes permiso.", 403)
            self.limites.poner_escritorio(p, e, d)
            await self.en_caliente([self.a.escritorio(e["id"])])
        self.p.anotar(r, f"Cambia {dict(redes='las redes', usos='los recursos', limites='los límites')[que]} de «{e['nombre']}» de {self.p.dueno(e)}")
        return bien(aviso=aviso or "")

    # Límites
    async def en_caliente(self, es):
        for e in es:
            if e["estado"] in ("listo", "arrancando"):
                try:
                    await asyncio.to_thread(self.limites.aplicar, e)
                except Exception:
                    log.exception("límites de %s", e["id"])     # quedan para el siguiente encendido
        await asyncio.to_thread(self.redes.sincronizar)

    async def limites_lee(self, r):
        """Límites de velocidad y sus topes."""
        return web.json_response({"fabrica": FABRICA, "topes": CAMPOS, **self.limites.guardados()})

    async def limites_pone(self, r):
        """Cambia los límites de velocidad: general, categorias."""
        self.limites.poner(await cuerpo(r))
        self.p.anotar(r, "Cambia los límites de velocidad")
        await self.en_caliente(self.a.todos("SELECT * FROM escritorios"))
        return bien()

    # Recursos y reglas
    async def recursos_lista(self, r):
        """Recursos que se reservan y cuánto queda."""
        p, res = r[PERSONA], []
        for x in self.a.todos("SELECT * FROM recursos ORDER BY creado"):
            if p["rol"] == "admin" or x["activo"] and permisos.accesible(self.a, p, "recurso", x["id"]):
                y = {**x, "unidades": self.reservas.capacidad(x), "en_uso": sum(e["gasto"] for e in self.reservas.marcha(x["id"])), "se_puede": x["id"] != "grafica" or bool(tarjeta_grafica())}
                if p["rol"] == "admin":
                    y["compartida"] = permisos.compartido_con(self.a, "recurso", x["id"])
                res.append(y)
        return web.json_response({"recursos": res, "regla": self.reservas.regla(p)})

    async def recurso_pone(self, r):
        """Guarda un recurso: nombre, detalle, unidades, obligatoria, activo, con [{con, valor}]."""
        d, i = await cuerpo(r), r.match_info.get("id")
        if i:
            self.reservas.recurso(i)
        if i == "grafica" and d.get("activo") is not False and not tarjeta_grafica():
            raise Problema("Este servidor no tiene una gráfica que se pueda compartir (AMD o Intel).", 409)
        i = self.reservas.poner_recurso(d, i)
        if "con" in d:
            permisos.compartir(self.a, r[PERSONA], "recurso", i, d["con"])
        self.p.anotar(r, f"Guarda el recurso «{d['nombre']}»")
        return bien(id=i)

    async def recurso_borra(self, r):
        """Elimina un recurso."""
        x = self.reservas.recurso(r.match_info["id"])
        self.reservas.borrar_recurso(x["id"])
        self.p.anotar(r, f"Elimina el recurso «{x['nombre']}»")
        return bien()

    async def reglas_lista(self, r):
        """Reglas de reserva."""
        return web.json_response([{**x, "compartida": permisos.compartido_con(self.a, "regla", x["id"])} for x in self.a.todos("SELECT * FROM reglas ORDER BY prioridad, id")])

    async def regla_pone(self, r):
        """Guarda una regla de reserva: nombre, prioridad, antelacion, duracion (minutos), maximo, con [{con, valor}]."""
        d, i = await cuerpo(r), r.match_info.get("id")
        i = self.reservas.poner_regla(d, int(i) if i else None)
        if "con" in d:
            permisos.compartir(self.a, r[PERSONA], "regla", i, d["con"])
        self.p.anotar(r, f"Guarda la regla de reservas «{d['nombre']}»")
        return bien(id=i)

    async def regla_borra(self, r):
        """Elimina una regla de reserva."""
        self.reservas.borrar_regla(int(r.match_info["id"]))
        self.p.anotar(r, "Elimina una regla de reservas")
        return bien()

    # Reservas
    async def reservas_lista(self, r):
        """Reservas de un recurso. En la dirección: recurso, desde, hasta (hora Unix)."""
        p, q = r[PERSONA], r.query
        x = self.reservas.recurso(q.get("recurso"), p)
        try:
            desde, hasta = int(q["desde"]), int(q["hasta"])
        except (KeyError, ValueError):
            raise Problema("Revisa las fechas.")
        if not 0 < hasta - desde <= 45 * 86400:
            raise Problema("Pide como mucho un mes.")
        return web.json_response({"capacidad": self.reservas.capacidad(x), "reservas": self.reservas.calendario(p, x, desde, hasta)})

    async def reserva_nueva(self, r):
        """Reserva: recurso, titulo, ambito, objeto, unidades, fecha, desde, hasta, semanas, sustituir."""
        x = self.reservas.reservar(r[PERSONA], await cuerpo(r))
        if "hechas" in x:
            self.p.anotar(r, f"Reserva «{x['titulo']}» el {x['cuando']}" + (f" y {x['hechas'] - 1} semanas más" if x["hechas"] > 1 else ""))
        return web.json_response(x)

    async def reserva_borra(self, r):
        """Anula una reserva. Con serie=1, todas las semanas."""
        x = self.reservas.anular(r[PERSONA], int(r.match_info["id"]), r.query.get("serie") == "1")
        self.p.anotar(r, f"Anula la reserva «{x['titulo']}»")
        return bien()

    async def recado_borra(self, r):
        """Descarta un aviso de reservas."""
        self.a.hacer("DELETE FROM recados WHERE id=? AND persona=?", int(r.match_info["id"]), r[PERSONA]["id"])
        return bien()

    # Horarios
    async def horarios_lista(self, r):
        """Horarios de encendido y apagado, y festivos."""
        return web.json_response({"horarios": [{**{k: x[k] for k in ("id", "nombre", "ambito", "objeto", "dias", "encender", "apagar", "activo", "saltar", "resultado")},
                                                "cuantos": len(self.horarios.escritorios(x)), "pausa": self.horarios.pausa(x), "de": (self.horarios.responsable(x) or {"nombre": ""})["nombre"]} for x in self.horarios.lista(r[PERSONA])], "festivos": self.horarios.festivos()})

    async def horario_pone(self, r):
        """Guarda un horario: nombre, ambito, objeto, dias (0 es lunes), encender, apagar, activo."""
        d, i = await cuerpo(r), r.match_info.get("id")
        if i:
            self.horarios.ver(r[PERSONA], int(i))
        self.horarios.poner(r[PERSONA], d, int(i) if i else None)
        self.p.anotar(r, f"Guarda el horario «{d['nombre']}»")
        return bien()

    async def horario_borra(self, r):
        """Elimina un horario."""
        x = self.horarios.ver(r[PERSONA], int(r.match_info["id"]))
        self.a.hacer("DELETE FROM horarios WHERE id=?", x["id"])
        self.p.anotar(r, f"Elimina el horario «{x['nombre']}»")
        return bien()

    async def horario_salta(self, r):
        """No aplica hoy un horario, o vuelve a aplicarlo: saltar."""
        d, x = await cuerpo(r), self.horarios.ver(r[PERSONA], int(r.match_info["id"]))
        self.a.hacer("UPDATE horarios SET saltar=? WHERE id=?", "" if d.get("saltar") is False else f"{self.horarios.ahora():%Y-%m-%d}", x["id"])
        self.finales = {i: f for i, f in self.finales.items() if f[2] != x["id"]}
        self.p.anotar(r, f"Horario «{x['nombre']}»: {'hoy sí' if d.get('saltar') is False else 'hoy no'}")
        return bien()

    async def horario_dueno(self, r):
        """Pasa un horario a otro docente: persona."""
        d, x = await cuerpo(r), self.horarios.ver(r[PERSONA], int(r.match_info["id"]))
        q = self.horarios.pasar_a(r[PERSONA], x, d.get("persona"))
        self.p.anotar(r, f"Pasa el horario «{x['nombre']}» a {q['usuario']}")
        return bien()

    async def festivos(self, r):
        """Días sin horarios: fechas."""
        self.horarios.poner_festivos((await cuerpo(r)).get("fechas"))
        self.p.anotar(r, "Cambia los días sin horarios")
        return bien()

    async def ver_servidor(self, r):
        """Procesador, memoria, discos y máquinas del servidor."""
        return web.json_response(await asyncio.to_thread(self.servidor.todo))
