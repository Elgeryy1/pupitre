"""Lo que pide el plugin «Pupitre» de Moodle, de servidor a servidor. El trato entre los dos está en moodle/PUPITRE.md.
Cada petición va firmada con un secreto compartido, vale un minuto y una sola vez, y nunca sale de la categoría de su conexión. Las personas son las mismas
que entran por LTI: el número de Moodle es el «sub» de las entradas. Lo que toca a otras partes se les ofrece antes con Parte.desde_moodle."""
import asyncio, contextlib, hashlib, hmac, json, re, secrets, time
from aiohttp import web
from . import lti, permisos
from .acceso_cuentas import huella
from .almacen import Problema
from .hardware import SIN
from .web import PERSONA, cuerpo

PROTOCOLO, MARGEN, PASE = "PUPITRE-MOODLE-1", 60, 120
OPERACIONES = ("estado", "plantillas", "escritorios", "preparar", "entrada", "entregar", "entrega", "soltar")
SIN_ENTREGAS = "Este Pupitre todavía no guarda máquinas entregadas."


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
        """La cuenta de quien dice el plugin. Moodle solo puede hablar de alumnado y docentes, y con el techo de su conexión."""
        x = d.get("persona")
        if not isinstance(x, dict) or not isinstance(x.get("id"), str) or not re.fullmatch(r"[0-9]{1,18}", x["id"]) or x.get("rol") != rol or rol == "docente" and not v["docentes"]:
            raise Problema("Esta conexión no puede hacer eso.", 403)
        q = self._persona(v, x["id"])
        if q and not q["activa"]:
            raise Problema("Esa cuenta de Pupitre está desactivada.", 403)
        return q or crear and await self._crear(v, {"sub": x["id"], "rol": rol, "nombre": lti.linea(x.get("nombre"), 60)}) or None

    def _plantillas(self, v):
        """Las que podría usar cualquier docente de la categoría."""
        nadie = {"id": 0, "rol": "docente", "categoria": v["categoria"], "grupo": ""}
        return [t for t in self.a.todos("SELECT * FROM plantillas WHERE estado='lista' AND activa=1 AND id<>? ORDER BY nombre", SIN) if permisos.accesible(self.a, nadie, "plantilla", t["id"])]

    async def _atender(self, que, v, d):
        rol = {"escritorios": "alumno", "preparar": "alumno", "entregar": "alumno", "entrada": "docente" if "peticion" in d else "alumno"}.get(que)
        q = await self._gente(v, d, rol, que == "preparar" or rol == "docente") if rol else None
        for y in self.p.partes:
            if (res := await y.desde_moodle(que, q, v, d)) is not None:
                break
        else:
            res = await getattr(self, "_p_" + que, self._p_nada)(q, v, d)
        if que == "entrada":                    # las otras partes también dicen solo a qué escritorio se va
            res = {"pase": self.acceso.ficha_nueva("moodle_pase", {"plat": v["id"], "id": res["escritorio"]}, PASE, persona=q["id"])}
        return res

    async def _p_nada(self, q, v, d): raise Problema(SIN_ENTREGAS, 409)
    async def _p_soltar(self, q, v, d): return {}

    async def _p_estado(self, q, v, d):
        return {"nombre": "Pupitre", "categoria": self.a.uno("SELECT nombre FROM categorias WHERE id=?", v["categoria"])["nombre"], "version": "1"}

    async def _p_plantillas(self, q, v, d):
        return {"plantillas": [{"id": t["id"], "nombre": t["nombre"]} for t in self._plantillas(v)][:200]}

    def _suyos(self, q, plantilla=""):
        return [e for e in self.a.todos("SELECT * FROM escritorios WHERE dueno=? AND estado NOT IN('papelera','desechando','borrando') ORDER BY creado", q["id"]) if plantilla in ("", e["plantilla"]) and not self.clase.oculto(e)] if q else []

    async def _p_escritorios(self, q, v, d):
        l, res = self._suyos(q, d.get("plantilla") or ""), []
        for e in l[:200]:
            ocupa = 0
            with contextlib.suppress(Exception):    # sin medir también vale
                ocupa = (await asyncio.to_thread(self.m.volumen, e["volumen"]))["ocupado"]
            res.append({"id": e["id"], "nombre": e["nombre"], "encendido": e["estado"] in ("listo", "arrancando"), "bytes": ocupa, "pega": SIN_ENTREGAS, "aviso": ""})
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
        if "peticion" in d:
            raise Problema(SIN_ENTREGAS, 409)
        if d.get("escritorio") not in [e["id"] for e in self._suyos(q)]:
            raise Problema("Ese escritorio no existe.", 404)
        return {"escritorio": d["escritorio"]}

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
        return self.p.con_sesion(r, q["id"], web.json_response({"ir": "/consola?id=" + f["datos"]["id"]}))
