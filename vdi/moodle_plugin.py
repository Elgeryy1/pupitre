"""Lo que pide el plugin «Pupitre» de Moodle, de servidor a servidor. El trato entre los dos está en moodle/PUPITRE.md.
Cada petición va firmada con un secreto compartido, vale un minuto y una sola vez, y nunca sale de la categoría de su conexión. Las personas son las mismas
que entran por LTI: el número de Moodle es el «sub» de las entradas."""
import contextlib, hashlib, hmac, json, re, secrets, time
from aiohttp import web
from . import lti, permisos
from .acceso_cuentas import huella
from .almacen import Problema
from .hardware import SIN
from .web import ENTRA, PERSONA, cuerpo

PROTOCOLO, MARGEN, PASE = "PUPITRE-MOODLE-1", 60, 120
OPERACIONES = ("estado", "plantillas", "escritorios", "preparar", "entrada", "entregar", "entrega", "soltar")


def firma(secreto, *lineas):
    return hmac.new(secreto.encode(), "\n".join([PROTOCOLO, *map(str, lineas)]).encode(), "sha256").hexdigest()


class Plugin:
    """Se mezcla con la parte «moodle»."""
    async def plugin_conectar(self, r):
        """Crea la conexión del plugin de Moodle, o cambia su secreto. Solo se enseña esta vez"""
        v, secreto = self._la(r), secrets.token_urlsafe(32)
        conexion = v["conexion"] or "moodle-" + secrets.token_hex(6)
        self.acceso.secretos.poner("plugin:" + v["id"], secreto)
        self.a.hacer("UPDATE lti_plataformas SET conexion=? WHERE id=?", conexion, v["id"])
        self.p.anotar(r, f"Crea el secreto del plugin de «{v['nombre']}»")
        return web.json_response({"conexion": conexion, "secreto": secreto}, status=201)

    async def plugin_quitar(self, r):
        """Quita la conexión del plugin de Moodle"""
        v = self._la(r)
        self._sin_plugin(v["id"])
        self.p.anotar(r, f"Quita el plugin de «{v['nombre']}»")
        return web.json_response({"ok": True})

    def _sin_plugin(self, i):
        self.a.hacer("UPDATE lti_plataformas SET conexion=NULL WHERE id=?", i)
        self.acceso.secretos.poner("plugin:" + i, "")

    async def plugin(self, r):
        """Petición firmada del plugin de Moodle: estado, plantillas, escritorios, preparar, entrada, entregar, entrega o soltar"""
        marca, que, bruto = "ip:plugin:" + str(r.remote), r.match_info["que"], await r.read()
        self.acceso.frenar(marca)
        try:
            v, secreto, unica = self._quien_habla(r, bruto)
        except Problema:
            self.p.freno.fallo(marca)
            raise                               # sin firma buena no se firma la respuesta
        try:
            d = lti.objeto(bruto.decode("utf-8", "replace"))
            if que not in OPERACIONES:
                raise Problema("Eso no existe.", 404)
            codigo, res = 200, await self._atender(que, v, d)
        except Problema as err:
            codigo, res = err.codigo, {"error": str(err)}
        res = json.dumps(res, ensure_ascii=False).encode()
        return web.Response(status=codigo, body=res, content_type="application/json", headers={"X-Pupitre-Firma": firma(secreto, "respuesta", v["conexion"], unica, codigo, hashlib.sha256(res).hexdigest())})
    plugin.de_fuera = True

    def _quien_habla(self, r, bruto):
        """Todo lo que falla responde igual: no se dice cuál de las comprobaciones ha sido."""
        no, h = Problema("Petición no válida.", 401), lambda n: r.headers.get("X-Pupitre-" + n, "")
        v = self.a.uno("SELECT id FROM lti_plataformas WHERE conexion=? AND activa=1", h("Conexion"))
        secreto = v and self.acceso.secretos.leer("plugin:" + v["id"])
        fecha, unica = h("Fecha"), h("Unica")
        buena = firma(secreto or "", "peticion", h("Conexion"), r.method, r.raw_path, fecha, unica, hashlib.sha256(bruto).hexdigest())
        if not secreto or not hmac.compare_digest(h("Firma").encode(), buena.encode()) or not re.fullmatch(r"[0-9]{1,12}", fecha) or abs(time.time() - int(fecha)) > MARGEN or not re.fullmatch(r"[0-9a-f]{32}", unica):
            raise no
        if self.a.hacer("INSERT OR IGNORE INTO lti_usados VALUES(?,?)", huella("plugin:" + v["id"], unica), time.time() + 2 * MARGEN + 1).rowcount != 1:
            raise no
        return self.plataforma(v["id"]), secreto, unica

    async def _gente(self, v, d, rol, crear=False):
        """La cuenta de quien dice el plugin. Moodle solo puede hablar de alumnado y docentes. Corregir por aquí solo da copias de lo entregado:
        si la conexión no admite docentes, su cuenta es de alumno."""
        x = d.get("persona")
        if not isinstance(x, dict) or not isinstance(x.get("id"), str) or not re.fullmatch(r"[0-9]{1,18}", x["id"]) or x.get("rol") != rol:
            raise Problema("Esta conexión no puede hacer eso.", 403)
        q = self._persona(v, x["id"])
        if q and not q["activa"]:
            raise Problema("Esa cuenta de Pupitre está desactivada.", 403)
        return q or crear and await self._crear(v, {"sub": x["id"], "rol": rol if v["docentes"] else "alumno", "nombre": lti.linea(x.get("nombre"), 60)}) or None

    def _plantillas(self, v):
        """Las que podría usar cualquier docente de la categoría."""
        nadie = {"id": 0, "rol": "docente", "categoria": v["categoria"], "grupo": ""}
        return [t for t in self.a.todos("SELECT * FROM plantillas WHERE estado='lista' AND activa=1 AND id<>? ORDER BY nombre", SIN) if permisos.accesible(self.a, nadie, "plantilla", t["id"])]

    async def _atender(self, que, v, d):
        rol = {"escritorios": "alumno", "preparar": "alumno", "entregar": "alumno", "entrada": "docente" if "peticion" in d else "alumno"}.get(que)
        return await getattr(self, "_p_" + que)(await self._gente(v, d, rol, que == "preparar" or rol == "docente") if rol else None, v, d)

    async def _p_estado(self, q, v, d):
        return {"nombre": "Pupitre", "categoria": self.a.uno("SELECT nombre FROM categorias WHERE id=?", v["categoria"])["nombre"], "version": "1"}

    async def _p_plantillas(self, q, v, d):
        return {"plantillas": [{"id": t["id"], "nombre": t["nombre"]} for t in self._plantillas(v)][:200]}

    def _suyos(self, q, plantilla=""):
        return [e for e in self.a.todos("SELECT * FROM escritorios WHERE dueno=? AND entrega='' AND estado NOT IN('papelera','desechando','borrando') ORDER BY creado", q["id"]) if plantilla in ("", e["plantilla"]) and not self.clase.oculto(e)] if q else []

    async def _p_escritorios(self, q, v, d):
        l, discos = self._suyos(q, d.get("plantilla") or ""), await self.entregas.al.discos()
        res = [{"id": e["id"], "nombre": e["nombre"], "encendido": e["estado"] in ("listo", "arrancando"), "bytes": sum(discos.get(x, {}).get("ocupado", 0) for x in (e["volumen"], e["disco2"])),
                "pega": "Todavía se está preparando." if e["estado"] == "creando" else "Ya se está guardando." if self.entregas.guardando(e["id"]) else "", "aviso": "Se apagará un momento para copiarla." if e["estado"] == "listo" else ""} for e in l[:200]]
        return {"escritorios": res}

    async def _p_preparar(self, q, v, d):
        t = next((t for t in self._plantillas(v) if t["id"] == d.get("plantilla")), None)
        if not t:
            raise Problema("Esa plantilla ya no existe. Avisa a tu docente.", 404)
        if not self._suyos(q, t["id"]):
            self.s.crear(t["nombre"][:40], q["id"], t["id"], 2048, 2, "internet", False, self.a.uno("SELECT * FROM personas WHERE rol='admin' AND activa=1 ORDER BY id LIMIT 1"))
            self.a.anotar(q["usuario"], f"Recibe un escritorio de «{t['nombre']}» para una tarea de «{v['nombre']}»")
        return {}

    async def _p_entrada(self, q, v, d):
        if "peticion" in d:                     # quién puede ver esa entrega lo ha decidido Moodle: aquí, que sea de esta conexión
            x = self._entrega(v, d["peticion"])
            x = x and self.entregas.de({"id": x["pedida"]}, x["persona"])
            if not x or x["borrada"]:
                raise Problema("Esa entrega no existe.", 404)
            i = (await self.entregas.abrir_copia(x["id"], q))["id"]
            # Moodle dice cómo se llama: si corrige sin ver nombres, aquí tampoco pueden salir.
            self.a.hacer("UPDATE escritorios SET nombre=? WHERE id=?", ("Entrega de " + (lti.linea(d.get("rotulo"), 60) or "una persona"))[:40], i)
        else:
            i = d.get("escritorio")
            if i not in [e["id"] for e in self._suyos(q)]:
                raise Problema("Ese escritorio no existe.", 404)
        return {"pase": self.acceso.ficha_nueva("moodle_pase", {"plat": v["id"], "id": i}, PASE, persona=q["id"])}

    # Entregas: cada petición del plugin es una entrega suya en «entregas», para que un intento no pise a otro
    def _entrega(self, v, i):
        return self.a.uno("SELECT * FROM lti_entregas WHERE peticion=? AND plataforma=? AND soltada=0", i, v["id"]) if isinstance(i, str) else None

    def _recibo(self, x):
        y = self.entregas.de({"id": x["pedida"]}, x["persona"])
        if y:
            y = self.entregas.ficha(y["id"])
            return {"estado": "borrada" if y["borrada"] else "guardada", "congelada": int(y["congelada"]), "bytes": y["bytes"], "huella": y["huella"], **({"se_borra": int(y["se_borra"])} if y["se_borra"] else {})}
        t = self.a.uno("SELECT aviso FROM maquinas_turno WHERE pedida=? AND persona=?", x["pedida"], x["persona"])
        return {"estado": "guardando"} if t and not t["aviso"] else {"estado": "fallo", "motivo": t["aviso"] if t else "No se ha podido guardar la máquina. Vuelve a entregar."}

    async def _p_entregar(self, q, v, d):
        i, hora, ent = d.get("peticion"), d.get("solicitada"), self.entregas
        if not isinstance(i, str) or not re.fullmatch(r"[0-9a-f-]{36}", i):
            raise Problema("Petición no válida.")
        # Qué sitio ocupa en Moodle: una nueva sustituye a la anterior del mismo, cuando ya está guardada. Sin ese dato no sustituye a nada.
        sitio = "/".join(lti.linea(str(d[k]), 40) for k in ("tarea", "intento")) if all(type(d.get(k)) in (str, int) for k in ("tarea", "intento")) else ""
        x = self._entrega(v, i)
        if not x:
            e = next((e for e in self._suyos(q) if e["id"] == d.get("escritorio")), None)
            if not e:
                raise Problema("Ese escritorio no existe.", 404)
            await ent._cabe(e)
            # Desde aquí, sin esperas
            ent.vencer()
            x = self._entrega(v, i)             # la misma petición dos veces a la vez
        if not x:
            if ent.guardando(e["id"]):
                raise Problema("Ya se está guardando esa máquina.", 409)
            ahora = time.time()
            p = {"id": secrets.token_hex(6), "titulo": lti.linea(d.get("titulo"), 60) or "Tarea de Moodle", "tipo": "moodle", "valor": i, "para": v["nombre"], "categoria": v["categoria"], "creado": ahora, "repetir": 0}
            with self.acceso.transaccion():
                self.a.hacer(f"INSERT INTO maquinas_pedidas({','.join(p)}) VALUES({','.join('?' * len(p))})", *p.values())
                self.a.hacer("INSERT INTO lti_entregas VALUES(?,?,?,?,?,?,0)", i, v["id"], p["id"], q["id"], sitio, ahora)
                t = ent._apuntar(p, q["id"], e, "alumno", hora if type(hora) is int and 0 < hora < ahora else ahora)
            self.a.anotar(q["usuario"], f"Entrega su máquina «{e['nombre']}» en «{p['titulo']}», desde «{v['nombre']}»")
            with contextlib.suppress(Problema):         # creándose o a medias de otra cosa: «entregas» lo intenta otra vez cada poco
                ent._lanzar(t)
            x = self._entrega(v, i)
        if not q or x["persona"] != q["id"]:
            raise Problema("Esa entrega no existe.", 404)
        return self._recibo(x)

    async def _p_entrega(self, q, v, d):
        x = self._entrega(v, d.get("peticion"))
        if not x:
            raise Problema("Esa entrega no existe.", 404)
        return self._recibo(x)

    async def _p_soltar(self, q, v, d):
        """Moodle ya no las necesita."""
        l = d.get("peticiones")
        l = [i for i in l if isinstance(i, str)][:200] if isinstance(l, list) else []
        n = self.a.hacer("UPDATE lti_entregas SET soltada=1 WHERE plataforma=? AND soltada=0 AND peticion IN(SELECT value FROM json_each(?))", v["id"], json.dumps(l)).rowcount
        if n:
            self.a.anotar("portal", f"«{v['nombre']}» suelta {n} máquinas entregadas")
            await self.barrer_entregas()
        return {}

    async def barrer_entregas(self):
        """Borra las soltadas y las sustituidas. Las que se están guardando, cuando acaben: así la copia nunca se corta a medias."""
        self.a.hacer("UPDATE lti_entregas AS x SET soltada=1 WHERE soltada=0 AND sitio<>'' AND EXISTS(SELECT 1 FROM lti_entregas y JOIN maquinas_entregadas m ON m.pedida=y.pedida "
                     "WHERE y.plataforma=x.plataforma AND y.persona=x.persona AND y.sitio=x.sitio AND y.creada>x.creada)")
        l = [x for x in self.a.todos("SELECT * FROM lti_entregas WHERE soltada=1") if self._recibo(x)["estado"] != "guardando"]
        if l:
            self.a.a_la_vez(*(o for x in l if (y := self.entregas.de({"id": x["pedida"]}, x["persona"])) for o in self.entregas._soltar(y)),
                            *(o for x in l for o in (("DELETE FROM maquinas_entregadas WHERE pedida=?", x["pedida"]), ("DELETE FROM maquinas_pedidas WHERE id=?", x["pedida"]))))
            await self.entregas._limpiar()

    # El navegador llega con un pase de un solo uso
    async def pase_llega(self, r):
        """Llega alguien desde una tarea de Moodle (navegador)"""
        f = r.query.get("pase", "")
        return web.Response(status=303, headers={"Location": "/#moodle-pase/" + (f if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", f) else "x")})       # detrás de «#» no queda en registros ni viaja a otras webs

    def _pase(self, f):
        q, v = f and self.a.uno("SELECT * FROM personas WHERE id=?", f["persona"]), f and self.plataforma(f["datos"]["plat"])
        if not q or not v or not q["activa"]:
            raise Problema("Este enlace ya no vale. Vuelve a la tarea y pulsa «Abrir» otra vez.", 403)
        self._admite(v, q)
        return q, v

    async def pase_ver(self, r):
        """De quién es un pase y si ya ha entrado (navegador)"""
        q, v = self._pase(self.acceso.ficha_ver("moodle_pase", (await cuerpo(r)).get("pase")))
        return web.json_response({"nombre": q["nombre"], "plataforma": v["nombre"], "dentro": bool(r[PERSONA]) and r[PERSONA]["id"] == q["id"]})

    async def pase_usar(self, r):
        """Entra con un pase (navegador)"""
        f = self.acceso.ficha_usar("moodle_pase", (await cuerpo(r)).get("pase"))
        q, v = self._pase(f)
        if self.p.bloqueo(q):
            raise Problema(self.p.bloqueo(q), 503)
        self.a.anotar(q["usuario"], f"Entra desde una tarea de «{v['nombre']}»")
        r[ENTRA] = {"proveedor": "moodle:" + str(v["id"])}
        return self.p.con_sesion(r, q["id"], web.json_response({"ir": "/consola?id=" + f["datos"]["id"]}))
