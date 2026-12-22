"""Despliegues: los mismos escritorios para un grupo o para personas concretas, manejados a la vez.
A quién va dirigido se guarda como regla (grupo, persona, excepciones): quien llega después aparece como «falta»."""
import json, logging, time, uuid
from aiohttp import web
from . import permisos
from .archivos import plural
from .almacen import Problema, texto
from .servicio import CPUS, RAMS

log = logging.getLogger("vdi")
MAX_PIEZAS, MAX_ESCRITORIOS = 6, 200
ESQUEMA = """
CREATE TABLE IF NOT EXISTS despliegues(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '',
  dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, categoria TEXT NOT NULL, visible INTEGER NOT NULL DEFAULT 1,
  restaurable INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, borrando INTEGER NOT NULL DEFAULT 0, clase TEXT);
CREATE TABLE IF NOT EXISTS despliegue_piezas(id TEXT PRIMARY KEY, despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  nombre TEXT NOT NULL, plantilla TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL, datos TEXT NOT NULL DEFAULT '{}', creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS despliegue_para(despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  con TEXT NOT NULL CHECK(con IN('grupo','persona','sin')), valor TEXT NOT NULL, PRIMARY KEY(despliegue,con,valor));
CREATE TABLE IF NOT EXISTS codocentes(despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, PRIMARY KEY(despliegue,persona));
CREATE TABLE IF NOT EXISTS despliegue_ocultos(pieza TEXT NOT NULL REFERENCES despliegue_piezas(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL, PRIMARY KEY(pieza,persona));
"""
COLUMNAS = {"escritorios": {"despliegue": "TEXT", "pieza": "TEXT"}, "despliegues": {"borra": "INTEGER"}}      # borra: quién ha pedido eliminarlo
GENTE = f"""SELECT DISTINCT x.despliegue, p.id, p.nombre, p.usuario, p.grupo FROM despliegue_para x JOIN personas p ON p.activa=1 AND
 (x.con='persona' AND CAST(p.id AS TEXT)=x.valor OR x.con='grupo' AND p.rol='alumno' AND {permisos.en_grupo("x.valor")})
 WHERE NOT EXISTS(SELECT 1 FROM despliegue_para s WHERE s.despliegue=x.despliegue AND s.con='sin' AND s.valor=CAST(p.id AS TEXT)) AND """
OCULTO = ("(EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND d.visible=0) "
          "OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno))")


class Despliegues:
    _encargo = None         # (despliegue, pieza) mientras dura una llamada a Servicio.crear

    def rutas_despliegues(self, d):
        return [web.post("/api/despliegues", d(self.despliegue_nuevo)), web.delete("/api/despliegues/{id}", d(self.despliegue_borrar)),
                web.post("/api/despliegues/{id}/{accion}", d(self.despliegue_accion)), web.get("/api/docentes", d(self.docentes))]

    # Quién gobierna qué
    def gobierna(self, p, d, principal=False):
        """principal: borrar, cambiar de dueño y elegir codocentes. Los codocentes no pueden."""
        if p["rol"] == "admin":
            return True
        if p["rol"] == "gestor" and d["categoria"] == p["categoria"] and not self.a.uno(       # si hay gente de otra, solo administración
                "SELECT 1 FROM escritorios e JOIN personas q ON q.id=e.dueno WHERE e.despliegue=? AND q.categoria<>?", d["id"], p["categoria"]):
            return True
        if not permisos.al_menos(p, "docente"):
            return False
        return d["dueno"] == p["id"] or not principal and bool(self.a.uno("SELECT 1 FROM codocentes WHERE despliegue=? AND persona=?", d["id"], p["id"]))

    def el_despliegue(self, p, i, principal=False):
        d = self.a.uno("SELECT * FROM despliegues WHERE id=?", i if isinstance(i, str) else "")
        if not d or not self.gobierna(p, d):
            raise Problema("Ese despliegue no existe.", 404)
        if principal and not self.gobierna(p, d, True):
            raise Problema("Solo puede hacerlo quien lo ha creado.", 403)
        if d["borrando"]:
            raise Problema("Ese despliegue se está eliminando.", 409)
        return d

    def ademas(self, p):
        """Quien crea un despliegue y sus codocentes llegan a esos escritorios aunque no sean de sus grupos."""
        if p["rol"] != "docente":
            return None
        return ("e.despliegue IN (SELECT id FROM despliegues WHERE dueno=? UNION SELECT despliegue FROM codocentes WHERE persona=?)", [p["id"], p["id"]])

    def alcanza_grupo(self, p, valor):
        return permisos.lleva_grupo(self.a, p, valor)

    def _para(self, p, lista):
        if not isinstance(lista, list) or not 1 <= len(lista) <= 200:
            raise Problema("Elige al menos un grupo o una persona.")
        filas = set()
        for x in lista:
            con, valor = (x.get("con"), str(x.get("valor", ""))) if isinstance(x, dict) else (None, "")
            if not (con == "grupo" and not valor.endswith("/") and self.alcanza_grupo(p, valor)
                    or con == "persona" and valor.isdecimal() and len(valor) < 12 and permisos.alcanza(self.a, p, int(valor))):
                raise Problema("Revisa a quién va dirigido.")
            filas.add((con, valor))
        return filas

    def _pieza(self, p, x, nombre=None):
        if not isinstance(x, dict) or x.get("ram") not in RAMS or x.get("cpu") not in CPUS or x.get("red") not in ("internet", "aislada"):
            raise Problema("Revisa la memoria, los procesadores y la red.")
        t = self.p.usable(p, x.get("plantilla"))
        extra = {k: v for k, v in x.items() if k not in ("id", "nombre", "plantilla", "ram", "cpu", "red", "dueno", "nombres", "grupo", "encender")}
        datos = json.dumps(extra)
        if len(datos) > 20000:
            raise Problema("Petición no válida.")
        return dict(id=uuid.uuid4().hex[:12], nombre=texto(x.get("nombre") or nombre or t["nombre"], "el nombre del escritorio", 40),
                    plantilla=t["id"], ram=x["ram"], cpu=x["cpu"], red=x["red"], datos=datos)

    def gente(self, i):
        return self.a.todos(GENTE + "x.despliegue=? ORDER BY p.grupo, p.nombre", i)

    def _apuntar(self, p, nombre, detalle, visible, restaurable, para, piezas, clase=None):
        i = uuid.uuid4().hex[:12]
        # Es de la categoría de quienes lo reciben, no de la de quien lo crea.
        suyas = {v.partition("/")[0] if con == "grupo" else self.a.uno("SELECT categoria FROM personas WHERE id=?", int(v))["categoria"] for con, v in para}
        categoria = suyas.pop() if len(suyas) == 1 else p["categoria"]
        with self.a.cerrojo:
            self.a.hacer("INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,visible,restaurable,creado,clase) VALUES(?,?,?,?,?,?,?,?,?)",
                         i, nombre, detalle, p["id"], categoria, int(visible), int(restaurable), time.time(), clase)
            for con, valor in para:
                self.a.hacer("INSERT OR IGNORE INTO despliegue_para VALUES(?,?,?)", i, con, valor)
            for x in piezas:
                self._apuntar_pieza(i, x)
        return i

    def con_plantilla(self, p, t):
        """Despliegues que la necesitan: los nombres de los que lleva quien pregunta y cuántos más hay."""
        l = self.a.todos("SELECT * FROM despliegues d WHERE borrando=0 AND EXISTS(SELECT 1 FROM despliegue_piezas WHERE despliegue=d.id AND plantilla=?) ORDER BY nombre", t)
        suyos = [d["nombre"] for d in l if self.gobierna(p, d)]
        return suyos, len(l) - len(suyos)

    def _apuntar_pieza(self, i, x):
        self.a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES(?,?,?,?,?,?,?,?,?)",
                     x["id"], i, x["nombre"], x["plantilla"], x["ram"], x["cpu"], x["red"], x["datos"], time.time())

    def faltan(self, i):
        """[(persona, pieza)] sin escritorio."""
        hay = {(e["dueno"], e["pieza"]) for e in self.a.todos("SELECT dueno, pieza FROM escritorios WHERE despliegue=? AND estado NOT IN('papelera','desechando')", i)}
        piezas = self.a.todos("SELECT * FROM despliegue_piezas WHERE despliegue=? ORDER BY creado", i)
        return [(q, x) for q in self.gente(i) for x in piezas if (q["id"], x["id"]) not in hay]

    def puede_dar(self, p, i, q, grupo=None):
        """grupo: el de un curso enlazado, que cuenta aunque el despliegue no sea para todo él. ¿Puede darle hoy un escritorio a esa persona? Quien hizo el despliegue puede haber dejado de llevar el grupo. Un codocente actúa con lo que lleva él o quien le invitó."""
        dueno = self.a.uno("SELECT p.* FROM personas p JOIN despliegues d ON d.dueno=p.id WHERE d.id=?", i)
        suyos = permisos.grupos_de(self.a, q["id"])
        grupos = [x["valor"] for x in self.a.todos("SELECT valor FROM despliegue_para WHERE despliegue=? AND con='grupo'", i) if x["valor"] in suyos] + [g for g in (grupo,) if g in suyos]
        return any(permisos.alcanza(self.a, y, q["id"]) or any(permisos.lleva_grupo(self.a, y, g) for g in grupos) for y in ([p, dueno] if dueno else [p]))

    def crear_faltan(self, p, i, encender=False, lista=None, grupo=None):
        """Los que faltan, o de ellos solo los de la lista."""
        lista, hechos, fallos = self.faltan(i) if lista is None else lista, 0, []
        ajenas = {q["id"]: q["nombre"] for q, _ in lista if not self.puede_dar(p, i, q, grupo)}
        fallos += [f"{n}: ya no llevas su grupo. Pide a gestión que te lo asigne o que pase el despliegue a otro docente." for n in ajenas.values()]
        lista = [(q, x) for q, x in lista if q["id"] not in ajenas]
        hay = self.a.uno("SELECT COUNT(*) n FROM escritorios WHERE despliegue=? AND estado NOT IN('papelera','desechando')", i)["n"]
        if hay + len(lista) > MAX_ESCRITORIOS:
            raise Problema(f"Serían {hay + len(lista)} escritorios y el máximo por despliegue es {MAX_ESCRITORIOS}.")
        if lista:
            ya = {e["dueno"] for e in self.a.todos("SELECT dueno FROM escritorios WHERE despliegue=? AND estado NOT IN('papelera','desechando')", i)}
            self.p.por_nombre["personas"].cuotas.reparto(p, hay + len(lista), len(ya | {q["id"] for q, _ in lista}))
        for q, x in lista:
            self._encargo = (i, x["id"])
            try:
                if not self.a.uno("SELECT 1 FROM plantillas WHERE id=? AND estado='lista' AND activa=1", x["plantilla"]):      # quién podía elegirla ya se miró al ponerla en el despliegue
                    raise Problema(f"la plantilla de «{x['nombre']}» está oculta o eliminada.")
                self.s.crear(x["nombre"], q["id"], x["plantilla"], x["ram"], x["cpu"], x["red"], encender, p, json.loads(x["datos"]))
                hechos += 1
            except Problema as err:
                fallos.append(f"{q['nombre']}: {err}")
            finally:
                self._encargo = None
        return {"hechos": hechos, "fallos": fallos}

    def al_crear_en_despliegue(self, persona, e, datos):
        if not self._encargo:
            q = self.a.uno("SELECT * FROM personas WHERE id=?", e["dueno"])
            # «Preparar una clase» deja lo que crea en un despliegue del grupo: así se maneja igual que los demás.
            if not (isinstance(datos.get("nombres"), list) and permisos.al_menos(persona, "docente") and q["rol"] == "alumno" and q["grupo"]):
                return
            clave = f"{q['categoria']}/{q['grupo']}/{e['plantilla']}"
            d = self.a.uno("SELECT * FROM despliegues WHERE clase=? AND dueno=? AND borrando=0", clave, persona["id"])
            if d:
                i = d["id"]
                self.a.hacer("DELETE FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?", i, str(q["id"]))
            else:
                x = dict(id=uuid.uuid4().hex[:12], nombre=e["nombre"], plantilla=e["plantilla"], ram=e["ram"], cpu=e["cpu"], red=e["red"],
                         datos=json.dumps({k: v for k, v in datos.items() if k not in ("nombres", "lista", "grupo", "nombre", "plantilla", "ram", "cpu", "red", "encender", "dueno")}))
                i = self._apuntar(persona, q["grupo"], "", True, True, {("grupo", f"{q['categoria']}/{q['grupo']}")}, [x], clave)
            self._encargo = (i, self.a.uno("SELECT id FROM despliegue_piezas WHERE despliegue=? ORDER BY creado", i)["id"])
            encargo, self._encargo = self._encargo, None
        else:
            encargo = self._encargo
        self.a.hacer("UPDATE escritorios SET despliegue=?, pieza=? WHERE id=?", *encargo, e["id"])

    # Visible u oculto
    def oculto(self, e):
        return bool(e.get("despliegue")) and bool(self.a.uno(f"SELECT 1 FROM escritorios e WHERE e.id=? AND {OCULTO}", e["id"]))

    def uso_despliegue(self, persona, e, que):
        if not e.get("despliegue") or persona["id"] != e["dueno"]:
            return
        d = self.a.uno("SELECT * FROM despliegues WHERE id=?", e["despliegue"])
        if not d or self.gobierna(persona, d):
            return
        if self.oculto(e):
            raise Problema("Ese escritorio no existe.", 404)
        if que == "restaurar" and not d["restaurable"]:
            raise Problema("Tu docente no permite restaurar este escritorio.", 403)
        if que == "borrar":
            raise Problema("Este escritorio te lo ha dado tu docente: solo se puede eliminar desde su cuenta.", 403)

    # Peticiones
    async def despliegue_nuevo(self, r):
        """Reparte escritorios: nombre, detalle, para [{con, valor}], piezas [{nombre, plantilla, ram, cpu, red}], visible, restaurable, encender."""
        d = await self.cuerpo(r)
        i, res = self.desplegar(self.quien(r), d)
        self.anotar(r, f"Crea el despliegue «{d['nombre']}», {plural(res['hechos'])}")
        return web.json_response({"id": i, **res}, status=201)

    def desplegar(self, p, d):
        """(despliegue, {hechos, fallos}). También lo usan otras partes."""
        nombre, detalle = texto(d.get("nombre"), "el nombre", 50), texto(d.get("detalle") or "", "la descripción", 200, vacio=True)
        para = self._para(p, d.get("para"))
        piezas = d.get("piezas")
        if not isinstance(piezas, list) or not 1 <= len(piezas) <= MAX_PIEZAS:
            raise Problema(f"Añade entre 1 y {MAX_PIEZAS} escritorios.")
        piezas = [self._pieza(p, x) for x in piezas]
        for x in self.p.partes:
            x.antes_de_crear(p, "despliegue", d)
        i = self._apuntar(p, nombre, detalle, d.get("visible") is not False, d.get("restaurable") is not False, para, piezas)
        try:
            res = self.crear_faltan(p, i, d.get("encender") is True)
        except Problema:
            self.a.hacer("DELETE FROM despliegues WHERE id=?", i)
            raise
        return i, res

    async def despliegue_borrar(self, r):
        """Elimina un despliegue con sus escritorios."""
        p = self.quien(r)
        d = self.el_despliegue(p, r.match_info["id"], True)
        self.a.hacer("UPDATE despliegues SET borrando=1, borra=? WHERE id=?", p["id"], d["id"])
        self.anotar(r, f"Elimina el despliegue «{d['nombre']}» con sus escritorios")
        self.seguir_borrando()
        return web.json_response({"ok": True}, status=202)

    def seguir_borrando(self):
        """Lo ocupado se reintenta en la siguiente vuelta: también tras una caída del portal."""
        for d in self.a.todos("SELECT id, borra FROM despliegues WHERE borrando=1"):
            quien = self.a.uno("SELECT * FROM personas WHERE id=?", d["borra"])
            es = self.a.todos("SELECT id, estado FROM escritorios WHERE despliegue=? AND estado<>'papelera'", d["id"])
            for e in es:
                if e["estado"] not in ("borrando", "desechando"):
                    try:
                        self.s.borrar(e["id"], quien)
                    except Problema:
                        pass
            if not es:
                self.a.hacer("UPDATE escritorios SET despliegue=NULL, pieza=NULL WHERE despliegue=?", d["id"])      # lo que quede en la papelera ya no es de ninguno
                self.a.hacer("DELETE FROM despliegues WHERE id=?", d["id"])

    def al_cambiar_despliegues(self, e, antes):
        """Lo que vuelve de la papelera recupera su sitio en el despliegue, salvo que ya haya otro en él."""
        if antes == "papelera" and e.get("despliegue") and (
                not self.a.uno("SELECT 1 FROM despliegue_piezas z JOIN despliegues d ON d.id=z.despliegue WHERE z.id=? AND d.borrando=0", e["pieza"])
                or self.a.uno("SELECT 1 FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?", e["despliegue"], str(e["dueno"]))
                or self.a.uno("SELECT 1 FROM escritorios WHERE dueno=? AND pieza=? AND id<>? AND estado NOT IN('papelera','desechando')", e["dueno"], e["pieza"], e["id"])):
            self.a.hacer("UPDATE escritorios SET despliegue=NULL, pieza=NULL WHERE id=?", e["id"])

    # Cuando cambian las cuentas
    def al_borrar_persona(self, p, heredero):
        for t, c in (("despliegues", "dueno"), ("tareas", "autor")):
            self.a.hacer(f"UPDATE {t} SET {c}=? WHERE {c}=?", heredero, p["id"])
        self.a.hacer("DELETE FROM despliegue_para WHERE con IN('persona','sin') AND valor=?", str(p["id"]))
        self.a.hacer("DELETE FROM despliegue_ocultos WHERE persona=?", p["id"])

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        antes = f"{categoria}/{viejo}"
        if nuevo:
            self.a.hacer("UPDATE OR REPLACE despliegue_para SET valor=? WHERE con='grupo' AND valor=?", f"{categoria}/{nuevo}", antes)
            self.a.hacer("UPDATE despliegues SET clase=?||substr(clase,?) WHERE substr(clase,1,?)=?", f"{categoria}/{nuevo}/", len(antes) + 2, len(antes) + 1, antes + "/")
        else:
            self.a.hacer("DELETE FROM despliegue_para WHERE con='grupo' AND valor=?", antes)
            self.a.hacer("UPDATE despliegues SET clase=NULL WHERE substr(clase,1,?)=?", len(antes) + 1, antes + "/")

    def al_cambiar_categoria(self, p, nueva):
        """Nada de la categoría anterior la sigue: ni los despliegues que llevaba ni los que recibió. Los escritorios se los queda."""
        self.a.hacer("UPDATE escritorios SET despliegue=NULL, pieza=NULL WHERE dueno=? AND despliegue IN(SELECT id FROM despliegues WHERE categoria=?)", p["id"], p["categoria"])
        self.a.hacer("DELETE FROM despliegue_para WHERE con IN('persona','sin') AND valor=? AND despliegue IN(SELECT id FROM despliegues WHERE categoria=?)", str(p["id"]), p["categoria"])
        self.a.hacer("DELETE FROM codocentes WHERE persona=?", p["id"])
        if p["rol"] != "admin":
            self.a.hacer("UPDATE despliegues SET dueno=NULL WHERE dueno=? AND categoria<>?", p["id"], nueva)
            self.a.hacer("UPDATE tareas SET autor=NULL WHERE autor=?", p["id"])

    def al_borrar_categoria(self, categoria):
        # Si queda alguien con un escritorio de ese despliegue es que se le cambió de categoría: lo suyo no se toca.
        self.a.hacer("UPDATE despliegues SET categoria=COALESCE((SELECT categoria FROM personas WHERE id=despliegues.dueno),'general') "
                     "WHERE categoria=? AND EXISTS(SELECT 1 FROM escritorios WHERE despliegue=despliegues.id)", categoria)
        self.a.hacer("UPDATE despliegues SET borrando=1 WHERE categoria=?", categoria)

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE tarea_para SET persona=?, nombre=?, usuario=?, grupo=? WHERE persona=? AND escritorio IN(SELECT id FROM escritorios WHERE dueno=?)", a["id"], a["nombre"], a["usuario"], a["grupo"], de["id"], a["id"])
        self.a.hacer("INSERT OR IGNORE INTO despliegue_ocultos SELECT pieza, ? FROM despliegue_ocultos WHERE persona=?", a["id"], de["id"])
        # Su sitio en cada despliegue pasa con el escritorio: si no, a la cuenta de antes le faltaría uno.
        for con, quien in (("persona", a["id"]), ("sin", de["id"])):
            self.a.hacer("INSERT OR IGNORE INTO despliegue_para SELECT DISTINCT e.despliegue, ?, ? FROM escritorios e WHERE e.dueno=? AND e.despliegue IS NOT NULL", con, str(quien), a["id"])
        if permisos.al_menos(a, "docente"):
            for t, c in (("despliegues", "dueno"), ("tareas", "autor")):
                self.a.hacer(f"UPDATE {t} SET {c}=? WHERE {c}=?", a["id"], de["id"])

    async def docentes(self, r):
        """Docentes con quienes compartir un despliegue."""
        p = self.quien(r)
        return web.json_response(self.a.todos("SELECT id, nombre, grupo FROM personas WHERE rol<>'alumno' AND activa=1 AND id<>? AND (? OR categoria=?) ORDER BY nombre",
                                              p["id"], int(p["rol"] == "admin"), p["categoria"]))

    async def despliegue_accion(self, r):
        """encender, apagar, forzar, restaurar, faltan, ver, editar, anadir, quitar, codocentes, dueno, pieza, quitar-pieza o enlaces."""
        que, p, d = r.match_info["accion"], self.quien(r), await self.cuerpo(r)
        f = {"faltan": self._ac_faltan, "encender": self._ac_bloque, "apagar": self._ac_bloque, "forzar": self._ac_bloque, "restaurar": self._ac_bloque,
             "ver": self._ac_ver, "editar": self._ac_editar, "anadir": self._ac_anadir, "quitar": self._ac_quitar, "codocentes": self._ac_codocentes,
             "dueno": self._ac_dueno, "pieza": self._ac_pieza, "quitar-pieza": self._ac_quitar_pieza, "enlaces": self._ac_enlaces}.get(que)
        if not f:
            raise Problema("Acción desconocida.", 404)
        x = self.el_despliegue(p, r.match_info["id"], que in ("codocentes", "dueno"))
        nota, res = f(p, x, d, que)
        if nota:
            self.anotar(r, f"Despliegue «{x['nombre']}»: {nota}")
        self.cambio()
        return web.json_response(res or {"ok": True})

    def _ac_faltan(self, p, x, d, que):
        if d.get("ver") is True:
            return None, {"faltan": [{"nombre": q["nombre"], "escritorio": z["nombre"]} for q, z in self.faltan(x["id"])]}
        res = self.crear_faltan(p, x["id"], d.get("encender") is True)
        return f"crea {plural(res['hechos'])} de los que faltaban", res

    def _ac_bloque(self, p, x, d, que):
        """A todo el despliegue o a los escritorios de una persona (persona)."""
        hechos, fallos, q = 0, [], self._persona_de(x, d["persona"]) if "persona" in d else None
        for e in self.a.todos("SELECT e.id, e.estado, p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.despliegue=? AND (? IS NULL OR e.dueno=?) AND e.estado NOT IN('papelera','desechando') ORDER BY p.nombre", x["id"], *[q and q["id"]] * 2):
            if que == "encender" and e["estado"] in ("listo", "arrancando") or que in ("apagar", "forzar") and e["estado"] in ("apagado", "error") \
                    or que == "apagar" and e["estado"] == "apagando":
                continue
            try:
                if que == "forzar":
                    self.s.apagar(e["id"], True)
                else:
                    getattr(self.s, que)(e["id"])
                hechos += 1
            except Problema as err:
                fallos.append(f"{e['nombre']}: {err}")
        return f"orden de {que} a {plural(hechos)}" + (f" de {q['usuario']}" if q else ""), {"hechos": hechos, "fallos": fallos}

    def _ac_ver(self, p, x, d, que):
        """Todo el despliegue, o de una persona (persona) en todos sus escritorios o en uno (pieza)."""
        visible, persona, pieza = d.get("visible") is True, d.get("persona"), d.get("pieza")
        piezas = [z["id"] for z in self.a.todos("SELECT id FROM despliegue_piezas WHERE despliegue=?", x["id"]) if pieza in (None, z["id"])]
        if persona is None:
            self.a.hacer("UPDATE despliegues SET visible=? WHERE id=?", int(visible), x["id"])
            if visible:                         # «mostrar todo» también quita lo oculto persona a persona
                for z in piezas:
                    self.a.hacer("DELETE FROM despliegue_ocultos WHERE pieza=?", z)
            a_quien = ""
        else:
            q = self._persona_de(x, persona)
            if visible and not x["visible"]:    # al enseñar a alguien algo que estaba oculto para todos, el resto sigue sin verlo
                self.a.hacer("UPDATE despliegues SET visible=1 WHERE id=?", x["id"])
                for otra in self.gente(x["id"]):
                    for z in self.a.todos("SELECT id FROM despliegue_piezas WHERE despliegue=?", x["id"]):
                        self.a.hacer("INSERT OR IGNORE INTO despliegue_ocultos VALUES(?,?)", z["id"], otra["id"])
            for z in piezas:
                self.a.hacer("DELETE FROM despliegue_ocultos WHERE pieza=? AND persona=?" if visible else "INSERT OR IGNORE INTO despliegue_ocultos VALUES(?,?)", z, persona)
            a_quien = f" a {q['usuario']}"
        fallos, hechos = [], 0
        if not visible and d.get("parar") is True:
            for e in self.a.todos("SELECT id, pieza, dueno, estado FROM escritorios WHERE despliegue=?", x["id"]):
                if e["pieza"] in piezas and persona in (None, e["dueno"]) and e["estado"] in ("listo", "arrancando"):
                    try:
                        self.s.apagar(e["id"])
                        hechos += 1
                    except Problema as err:
                        fallos.append(str(err))
        return ("se muestra" if visible else "se oculta") + a_quien + (f" y se paran {hechos}" if hechos else ""), {"hechos": hechos, "fallos": fallos}

    def _persona_de(self, x, persona):
        q = self.a.uno("SELECT * FROM personas WHERE id=?", persona if type(persona) is int else 0)
        if not q or not (any(g["id"] == persona for g in self.gente(x["id"])) or self.a.uno("SELECT 1 FROM escritorios WHERE despliegue=? AND dueno=?", x["id"], persona)):
            raise Problema("Esa persona no está en el despliegue.", 404)
        return q

    def _ac_editar(self, p, x, d, que):
        nombre, detalle = texto(d.get("nombre"), "el nombre", 50), texto(d.get("detalle") or "", "la descripción", 200, vacio=True)
        self.a.hacer("UPDATE despliegues SET nombre=?, detalle=?, restaurable=? WHERE id=?", nombre, detalle, int(d.get("restaurable") is True), x["id"])
        return "cambia sus datos", None

    def _ac_anadir(self, p, x, d, que):
        para, estaban = self._para(p, d.get("para")), {q["id"] for q in self.gente(x["id"])}
        estaban -= {int(valor) for con, valor in para if con == "persona"}      # nombrar a alguien sí es pedirlo para esa persona
        antes = self.a.todos("SELECT con, valor FROM despliegue_para WHERE despliegue=?", x["id"])
        for con, valor in para:
            self.a.hacer("INSERT OR IGNORE INTO despliegue_para VALUES(?,?,?)", x["id"], con, valor)
            if con == "persona":
                self.a.hacer("DELETE FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?", x["id"], valor)
        # Lo que se borró a los demás se borró a propósito: para eso está «crear los que faltan».
        try:
            res = self.crear_faltan(p, x["id"], d.get("encender") is True, [(q, z) for q, z in self.faltan(x["id"]) if q["id"] not in estaban])
        except Problema:            # no caben: se queda como estaba
            with self.a.cerrojo:
                self.a.hacer("DELETE FROM despliegue_para WHERE despliegue=?", x["id"])
                for y in antes:
                    self.a.hacer("INSERT INTO despliegue_para VALUES(?,?,?)", x["id"], y["con"], y["valor"])
            raise
        return f"añade personas, {plural(res['hechos'])}", res

    def _ac_quitar(self, p, x, d, que):
        q = self._persona_de(x, d.get("persona"))
        es = self.a.todos("SELECT id FROM escritorios WHERE despliegue=? AND dueno=? AND estado NOT IN('papelera','desechando')", x["id"], q["id"])
        for e in es:
            self.s.libre(e["id"])
        self.a.hacer("DELETE FROM despliegue_para WHERE despliegue=? AND con='persona' AND valor=?", x["id"], str(q["id"]))
        self.a.hacer("INSERT OR IGNORE INTO despliegue_para VALUES(?,'sin',?)", x["id"], str(q["id"]))
        for e in es:
            self.s.borrar(e["id"], p)
        return f"quita a {q['usuario']} con {plural(len(es))}", None

    def _ac_codocentes(self, p, x, d, que):
        l = d.get("personas")
        if not isinstance(l, list) or len(l) > 30 or not all(type(i) is int for i in l):
            raise Problema("Revisa los codocentes.")
        for i in l:
            if not self.a.uno("SELECT 1 FROM personas WHERE id=? AND rol<>'alumno' AND (? OR categoria=?)", i, int(p["rol"] == "admin"), x["categoria"]):
                raise Problema("Solo puede ser codocente quien tiene cuenta de docente en tu categoría.")
        with self.a.cerrojo:
            self.a.hacer("DELETE FROM codocentes WHERE despliegue=?", x["id"])
            for i in set(l) - {x["dueno"]}:
                self.a.hacer("INSERT INTO codocentes VALUES(?,?)", x["id"], i)
        nombres = [q["usuario"] for q in self.a.todos("SELECT usuario FROM personas p JOIN codocentes c ON c.persona=p.id WHERE c.despliegue=?", x["id"])]
        return "codocentes: " + (", ".join(nombres) or "ninguno"), None

    def _ac_dueno(self, p, x, d, que):
        q = self.a.uno("SELECT * FROM personas WHERE id=? AND rol<>'alumno' AND activa=1", d.get("persona") if type(d.get("persona")) is int else 0)
        if not q or p["rol"] != "admin" and q["categoria"] != x["categoria"]:
            raise Problema("Elige a una persona docente de tu categoría.")
        self.a.hacer("UPDATE despliegues SET dueno=?, categoria=? WHERE id=?", q["id"], q["categoria"], x["id"])
        self.a.hacer("DELETE FROM codocentes WHERE despliegue=? AND persona=?", x["id"], q["id"])
        if rec := self.p.por_nombre.get("recursos"):
            rec.horarios.heredar("despliegue", x["id"], x["dueno"], q["id"])
        return f"pasa a {q['usuario']}", None

    def _ac_pieza(self, p, x, d, que):
        """Con «id», cambia el equipo de una ya creada (con todo parado). Sin él, añade otro escritorio por persona."""
        if not d.get("id"):
            if self.a.uno("SELECT COUNT(*) n FROM despliegue_piezas WHERE despliegue=?", x["id"])["n"] >= MAX_PIEZAS:
                raise Problema(f"El máximo es {MAX_PIEZAS} escritorios por persona.")
            z = self._pieza(p, d)
            self._apuntar_pieza(x["id"], z)
            try:
                res = self.crear_faltan(p, x["id"], d.get("encender") is True, [(q, y) for q, y in self.faltan(x["id"]) if y["id"] == z["id"]])
            except Problema:
                self.a.hacer("DELETE FROM despliegue_piezas WHERE id=?", z["id"])
                raise
            return f"añade «{z['nombre']}» a cada persona", res
        z = self.a.uno("SELECT * FROM despliegue_piezas WHERE despliegue=? AND id=?", x["id"], str(d["id"]))
        if not z:
            raise Problema("Ese escritorio no existe.", 404)
        if self.a.uno("SELECT 1 FROM escritorios WHERE pieza=? AND estado NOT IN('apagado','error','papelera','desechando')", z["id"]):
            raise Problema("Para antes todos esos escritorios.", 409)
        if d.get("ram") not in RAMS or d.get("cpu") not in CPUS or d.get("red") not in ("internet", "aislada"):
            raise Problema("Revisa la memoria, los procesadores y la red.")
        nombre = texto(d.get("nombre"), "el nombre del escritorio", 40)
        for tabla, donde in (("despliegue_piezas", "id"), ("escritorios", "pieza")):
            self.a.hacer(f"UPDATE {tabla} SET nombre=?, ram=?, cpu=?, red=? WHERE {donde}=?", nombre, d["ram"], d["cpu"], d["red"], z["id"])
        return f"cambia el equipo de «{nombre}»", None

    def _ac_quitar_pieza(self, p, x, d, que):
        z = self.a.uno("SELECT * FROM despliegue_piezas WHERE despliegue=? AND id=?", x["id"], str(d.get("pieza")))
        if not z:
            raise Problema("Ese escritorio no existe.", 404)
        if self.a.uno("SELECT COUNT(*) n FROM despliegue_piezas WHERE despliegue=?", x["id"])["n"] < 2:
            raise Problema("Es el único que tiene cada persona. Elimina el despliegue entero.", 409)
        es = self.a.todos("SELECT id FROM escritorios WHERE pieza=? AND estado NOT IN('papelera','desechando')", z["id"])
        for e in es:
            self.s.libre(e["id"])
        for e in es:
            self.s.borrar(e["id"], p)
        self.a.hacer("DELETE FROM despliegue_piezas WHERE id=?", z["id"])
        return f"quita «{z['nombre']}» a cada persona", None

    # Enlaces directos: los hace la parte «visores». Basta con que ofrezca enlace_directo(persona, e, dias) -> dirección. Guarda solo la huella, así que cada vez es uno nuevo.
    def _enlazador(self):
        v = self.p.por_nombre.get("visores")
        return v.enlace_directo if v and v.general()["enlaces"] else None

    def _ac_enlaces(self, p, x, d, que):
        """Un enlace nuevo por escritorio. Con «nuevos», solo a los que no tienen uno en vigor: los ya repartidos siguen valiendo."""
        f = self._enlazador()
        if not f:
            raise Problema("Este portal no tiene enlaces directos.", 501)
        filas = [{"nombre": e["duena"], "usuario": e["usuario"], "escritorio": e["nombre"], "enlace": f(p, e, d.get("dias"))}
                 for e in self.a.todos("SELECT e.*, p.nombre duena, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.despliegue=? AND e.estado NOT IN('papelera','desechando') "
                                          "AND NOT(? AND EXISTS(SELECT 1 FROM enlaces l WHERE l.escritorio=e.id AND (l.caduca IS NULL OR l.caduca>unixepoch()))) ORDER BY p.nombre", x["id"], int(d.get("nuevos") is True))]
        return "crea enlaces directos nuevos", {"filas": filas}

    # Estado
    def estado_despliegues(self, p, res):
        docente = permisos.al_menos(p, "docente")
        campos = {e["id"]: e for e in self.a.todos(f"SELECT e.id, e.despliegue, e.pieza, d.nombre, d.restaurable, {OCULTO} oculto FROM escritorios e "
                                                   "JOIN despliegues d ON d.id=e.despliegue" + ("" if docente else " WHERE e.dueno=?"), *([] if docente else [p["id"]]))}
        quedan = []
        for e in res["escritorios"]:
            x = campos.get(e["id"])
            if x:
                e.update(despliegue=x["despliegue"], pieza=x["pieza"], despliegue_nombre=x["nombre"], oculto=bool(x["oculto"]))
                if not docente:
                    if x["oculto"]:
                        continue
                    del e["oculto"]
                    e["sin_restaurar"] = not x["restaurable"]
            quedan.append(e)
        res["escritorios"] = quedan
        if not docente:
            return
        donde, args = ("1", []) if p["rol"] == "admin" else ("d.categoria=?", [p["categoria"]]) if p["rol"] == "gestor" else (
            "(d.dueno=? OR d.id IN (SELECT despliegue FROM codocentes WHERE persona=?))", [p["id"], p["id"]])
        l = self.a.todos(f"SELECT d.*, p.nombre dueno_nombre FROM despliegues d LEFT JOIN personas p ON p.id=d.dueno WHERE {donde} ORDER BY d.creado DESC", *args)
        por = {d["id"]: d for d in l}
        for d in l:
            d.update(piezas=[], para=[], gente=[], codocentes=[], mio=self.gobierna(p, d, True))
            del d["clase"], d["borra"]
        cuales = f"IN (SELECT d.id FROM despliegues d WHERE {donde})"
        for x in self.a.todos(f"SELECT z.id, z.despliegue, z.nombre, z.plantilla, z.ram, z.cpu, z.red, t.nombre plantilla_nombre FROM despliegue_piezas z LEFT JOIN plantillas t ON t.id=z.plantilla WHERE z.despliegue {cuales} ORDER BY z.creado", *args):
            por[x.pop("despliegue")]["piezas"].append(x)
        for x in self.a.todos(f"SELECT * FROM despliegue_para WHERE con<>'sin' AND despliegue {cuales}", *args):
            por[x.pop("despliegue")]["para"].append(x)
        for x in self.a.todos(f"SELECT c.despliegue, p.id, p.nombre FROM codocentes c JOIN personas p ON p.id=c.persona WHERE c.despliegue {cuales}", *args):
            por[x.pop("despliegue")]["codocentes"].append(x)
        for x in self.a.todos(f"{GENTE} x.despliegue {cuales} ORDER BY p.grupo, p.nombre", *args):
            por[x.pop("despliegue")]["gente"].append(x)
        duenos = {d["dueno"]: self.a.uno("SELECT * FROM personas WHERE id=?", d["dueno"]) for d in l}
        for d in l:         # grupos que su responsable ya no lleva
            d["sin_docente"] = sorted(x["valor"].partition("/")[2] for x in d["para"] if x["con"] == "grupo" and not permisos.lleva_grupo(self.a, duenos[d["dueno"]], x["valor"]))
        res["despliegues"], res["enlaces"] = l, self._enlazador() is not None
