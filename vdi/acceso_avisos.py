"""Avisos, condiciones de uso y mantenimiento. Es un trozo de la parte «acceso»."""
import time, urllib.parse
from aiohttp import web
from . import permisos
from .almacen import Problema, texto
from .web import PERSONA, cuerpo

TONOS = ("info", "ojo", "mal")
PARADO = "Pupitre está en mantenimiento. Vuelve a intentarlo más tarde."


def parrafos(v, campo, maximo, vacio=False):
    """Texto de varias líneas. Se guarda tal cual: la interfaz lo pinta siempre como texto."""
    v = v.replace("\r\n", "\n").strip() if isinstance(v, str) else ""
    if (not v and not vacio) or len(v) > maximo or not all(c == "\n" or c.isprintable() for c in v):
        raise Problema(f"Revisa {campo}: entre 1 y {maximo} caracteres.")
    return v


def fecha(v, campo):
    if v in (None, ""):
        return None
    if type(v) not in (int, float) or not 0 < v < 1e11:
        raise Problema(f"Revisa {campo}.")
    return float(v)


class Avisos:
    esquema_avisos = """
CREATE TABLE IF NOT EXISTS avisos(
  id INTEGER PRIMARY KEY, donde TEXT NOT NULL CHECK(donde IN('entrada','portal')), titulo TEXT NOT NULL, texto TEXT NOT NULL DEFAULT '', tono TEXT NOT NULL DEFAULT 'info',
  enlace TEXT NOT NULL DEFAULT '', desde REAL, hasta REAL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS avisos_vistos(aviso INTEGER NOT NULL REFERENCES avisos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, PRIMARY KEY(aviso,persona));
"""

    def vigentes(self, donde):
        t = time.time()
        return self.a.todos("SELECT id, titulo, texto, tono, enlace FROM avisos WHERE donde=? AND (desde IS NULL OR desde<=?) AND (hasta IS NULL OR hasta>?) ORDER BY id DESC LIMIT 50", donde, t, t)

    def avisos_de(self, p):
        # Para administración «accesible» siempre dice que sí: aquí solo cuenta a quién va dirigido.
        quien = {**p, "rol": "-"} if p["rol"] == "admin" else p
        res = [x for x in self.vigentes("portal") if permisos.accesible(self.a, quien, "aviso", x["id"])]
        vistos = {x["aviso"] for x in self.a.todos("SELECT aviso FROM avisos_vistos WHERE persona=?", p["id"])} if res else ()
        return [x for x in res if x["id"] not in vistos]

    def _aviso(self, r):
        p, x = r[PERSONA], self.a.uno("SELECT * FROM avisos WHERE id=?", int(r.match_info["aid"]))
        if not x or not self._mio(p, x):
            raise Problema("Ese aviso no existe.", 404)
        return x

    def _mio(self, p, x):
        return p["rol"] == "admin" or x["donde"] == "portal" and x["autor"] is not None and (x["autor"] == p["id"] or p["rol"] == "gestor" and permisos.alcanza(self.a, p, x["autor"]))

    def _destinos(self, p, l):
        if not isinstance(l, list) or not 1 <= len(l) <= 100:
            raise Problema("Elige a quién va dirigido el aviso.")
        filas = set()
        for x in l:
            con, valor = (x.get("con"), str(x.get("valor", ""))) if isinstance(x, dict) else (None, "")
            cat, _, grupo = valor.partition("/")
            if p["rol"] == "admin":
                vale = con == "todos" and not valor or con == "rol" and valor in permisos.ROLES or con in ("categoria", "grupo") and self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat)
            elif p["rol"] == "gestor":
                vale = con == "categoria" and valor == p["categoria"] or con == "grupo" and cat == p["categoria"]
            else:
                vale = con == "grupo" and cat == p["categoria"] and self.a.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", p["id"], grupo)
            if not vale or con == "grupo" and not grupo:
                raise Problema("No puedes enviar avisos a ese destino.", 403)
            filas.add((con, valor))
        return filas

    async def avisos_lista(self, r):
        """Avisos que puedes gestionar"""
        p = r[PERSONA]
        l = [x for x in self.a.todos("SELECT a.*, p.nombre autor_nombre FROM avisos a LEFT JOIN personas p ON p.id=a.autor ORDER BY a.id DESC LIMIT 300") if self._mio(p, x)]
        return web.json_response([{**x, "destinos": permisos.compartido_con(self.a, "aviso", x["id"])} for x in l])

    async def aviso_guardar(self, r):
        """Publica un aviso o cambia uno: donde, titulo, texto, tono, enlace, desde, hasta, destinos"""
        d, p = await cuerpo(r), r[PERSONA]
        viejo = self._aviso(r) if "aid" in r.match_info else None
        donde = d.get("donde", "portal")
        if donde not in ("entrada", "portal") or donde == "entrada" and p["rol"] != "admin":
            raise Problema("No puedes poner avisos ahí.", 403)
        enlace = d.get("enlace") or ""
        try:
            u = urllib.parse.urlsplit(enlace if isinstance(enlace, str) else "")
        except ValueError:
            u = None
        if enlace and (not u or u.scheme not in ("http", "https") or not u.hostname or len(enlace) > 500 or not enlace.isprintable() or " " in enlace):
            raise Problema("El enlace debe empezar por https://")
        desde, hasta = fecha(d.get("desde"), "la fecha de inicio"), fecha(d.get("hasta"), "la fecha de fin")
        if desde and hasta and hasta <= desde:
            raise Problema("El aviso acaba antes de empezar. Revisa las fechas.")
        if d.get("tono") not in TONOS:
            raise Problema("Elige el tipo de aviso.")
        filas = self._destinos(p, d.get("destinos")) if donde == "portal" else set()
        vals = donde, texto(d.get("titulo"), "el título", 80), parrafos(d.get("texto"), "el texto", 1000, vacio=True), d["tono"], enlace, desde, hasta
        with self.transaccion():
            if viejo:
                aid = viejo["id"]
                self.a.hacer("UPDATE avisos SET donde=?,titulo=?,texto=?,tono=?,enlace=?,desde=?,hasta=? WHERE id=?", *vals, aid)
                self.a.hacer("DELETE FROM avisos_vistos WHERE aviso=?", aid)
            else:
                aid = self.a.hacer("INSERT INTO avisos(donde,titulo,texto,tono,enlace,desde,hasta,autor,creado) VALUES(?,?,?,?,?,?,?,?,?)", *vals, p["id"], time.time()).lastrowid
            self.a.hacer("DELETE FROM compartido WHERE tipo='aviso' AND objeto=?", str(aid))
            for con, valor in filas:
                self.a.hacer("INSERT INTO compartido VALUES('aviso',?,?,?)", str(aid), con, valor)
        self.p.anotar(r, f"{'Cambia' if viejo else 'Publica'} el aviso «{vals[1]}»")
        return web.json_response({"id": aid}, status=200 if viejo else 201)

    async def aviso_borrar(self, r):
        """Elimina un aviso"""
        x = self._aviso(r)
        self.a.hacer("DELETE FROM avisos WHERE id=?", x["id"])
        self.a.hacer("DELETE FROM compartido WHERE tipo='aviso' AND objeto=?", str(x["id"]))
        self.p.anotar(r, f"Elimina el aviso «{x['titulo']}»")
        return web.json_response({"ok": True})

    async def aviso_visto(self, r):
        """No volver a mostrarte un aviso"""
        aid = int(r.match_info["aid"])
        if any(x["id"] == aid for x in self.avisos_de(r[PERSONA])):
            self.a.hacer("INSERT OR IGNORE INTO avisos_vistos VALUES(?,?)", aid, r[PERSONA]["id"])
        return web.json_response({"ok": True})

    # Condiciones de uso: quien no es de administración no pasa hasta aceptar la versión vigente
    def pendiente(self, p):
        if p["rol"] != "admin" and (c := self.a.ajuste("condiciones")) and c["activas"] and p["condiciones"] < c["version"]:
            return "condiciones"
        return "mudanza" if self.falta_mudanza(p) else "correo" if self.falta_correo(p) else None

    async def condiciones_ver(self, r):
        """Condiciones de uso vigentes y si las has aceptado"""
        c = self.a.ajuste("condiciones") or {"activas": False, "texto": "", "version": 0}
        return web.json_response({"texto": c["texto"] if c["activas"] else "", "version": c["version"], "pendiente": bool(self.pendiente(r[PERSONA]))})
    condiciones_ver.previa = True

    async def condiciones_aceptar(self, r):
        """Acepta las condiciones de uso: version"""
        d, c = await cuerpo(r), self.a.ajuste("condiciones")
        if not c or not c["activas"] or d.get("version") != c["version"]:
            raise Problema("Las condiciones han cambiado. Vuelve a leerlas.", 409)
        self.a.hacer("UPDATE personas SET condiciones=?, condiciones_cuando=? WHERE id=?", c["version"], time.time(), r[PERSONA]["id"])
        self.p.anotar(r, f"Acepta las condiciones de uso (versión {c['version']})")
        return web.json_response({"ok": True})
    condiciones_aceptar.previa = True

    def _ajuste_condiciones(self, d):
        antes = self.a.ajuste("condiciones") or {"activas": False, "texto": "", "version": 0}
        activas = d.get("activas") is True
        t = parrafos(d.get("texto"), "las condiciones", 20000, vacio=not activas)
        otra = t != antes["texto"] and (d.get("repetir") is not False or not antes["version"])
        self.a.ajustar("condiciones", {"activas": activas, "texto": t, "version": antes["version"] + otra})
        return "las condiciones de uso"

    # Mantenimiento
    def mantenimiento(self):
        return self.a.ajuste("mantenimiento") or {"global": False, "texto": "", "categorias": []}

    def bloqueo(self, p):
        if p["rol"] == "admin":
            return None
        m = self.mantenimiento()
        return (m["texto"] or PARADO) if m["global"] or p["categoria"] in m["categorias"] else None

    def antes_de_encender(self, e):
        m = self.mantenimiento()
        if m["global"]:
            raise Problema("Pupitre está en mantenimiento: ahora no se pueden iniciar escritorios.", 503)
        if m["categorias"] and self.bloqueo(self.a.uno("SELECT rol, categoria FROM personas WHERE id=?", e["dueno"])):
            raise Problema("Su categoría está en mantenimiento: ahora no se pueden iniciar sus escritorios.", 503)

    def _ajuste_mantenimiento(self, d):
        cats = d.get("categorias", [])
        if not isinstance(cats, list) or not all(isinstance(c, str) and self.a.uno("SELECT 1 FROM categorias WHERE id=?", c) for c in cats):
            raise Problema("Revisa las categorías.")
        self.a.ajustar("mantenimiento", {"global": d.get("global") is True, "texto": parrafos(d.get("texto") or "", "el mensaje", 300, vacio=True), "categorias": sorted(set(cats))})
        return "el modo mantenimiento"
