"""Mudanzas: lo de una cuenta pasa a otra de la misma categoría. Con un código, o, si se cambia de forma de entrar, con el usuario y la contraseña de antes."""
import json, time
from aiohttp import web
from . import permisos
from .almacen import Problema
from .web import PERSONA, cuerpo


class Mudanzas:
    preguntando = set()
    esquema_mudanzas = """
CREATE TABLE IF NOT EXISTS mudanzas(
  id INTEGER PRIMARY KEY, ficha TEXT, de TEXT NOT NULL, a TEXT NOT NULL DEFAULT '', estado TEXT NOT NULL, creado REAL NOT NULL, caduca REAL, hecha REAL, cuantos TEXT NOT NULL DEFAULT '');
"""

    async def mudanza_salida(self, r):
        """Código de una hora para pasar lo tuyo a otra cuenta: clave (tu contraseña)"""
        await self.demostrar(r, await cuerpo(r))
        p = r[PERSONA]
        self.a.hacer("UPDATE mudanzas SET estado='anulada' WHERE estado='pedida' AND ficha IN(SELECT huella FROM fichas WHERE tipo='mudanza' AND persona=?)", p["id"])
        f = self.ficha_nueva("mudanza", {}, 3600, p["id"], unica=True)
        self.a.hacer("INSERT INTO mudanzas(ficha,de,estado,creado,caduca) VALUES(?,?,'pedida',?,?)", self.ficha_ver("mudanza", f)["huella"], p["usuario"], time.time(), time.time() + 3600)
        self.p.anotar(r, "Pide un código para pasar sus cosas a otra cuenta")
        return web.json_response({"codigo": f}, status=201)

    def _de_quien(self, de, a):
        """(escritorios, plantillas) que pasarían, si se puede."""
        if de["id"] == a["id"]:
            raise Problema("El código es de esta misma cuenta. Entra con la otra y escríbelo allí.", 409)
        if de["categoria"] != a["categoria"]:
            raise Problema("Las dos cuentas deben ser de la misma categoría.", 409)
        if de["rol"] == "admin" and a["rol"] != "admin":
            raise Problema("Lo de una cuenta de administración solo puede pasar a otra de administración.", 409)
        es, ps = self.a.todos("SELECT * FROM escritorios WHERE dueno=? ORDER BY creado", de["id"]), self.a.todos("SELECT * FROM plantillas WHERE dueno=? ORDER BY creado", de["id"])
        if ps and not permisos.al_menos(a, "docente"):
            raise Problema("La otra cuenta tiene plantillas y esta no puede tenerlas.", 409)
        ocupados = [e["nombre"] for e in es if e["estado"] not in ("apagado", "error", "papelera") or e["id"] in self.s.ocupados]
        if ocupados:
            raise Problema(f"Para antes los escritorios de la otra cuenta: {', '.join(ocupados[:5])}.", 409)
        return es, ps

    def _origen(self, r, d, usar=False):
        a, marca = r[PERSONA], f"mudanza:{r[PERSONA]['id']}"
        self.frenar(marca)
        codigo = d.get("codigo").strip() if isinstance(d.get("codigo"), str) else None
        f = (self.ficha_usar if usar else self.ficha_ver)("mudanza", codigo)
        de = f and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", f["persona"])
        if not de:
            self.p.freno.fallo(marca)
            raise Problema("Ese código no existe o ha caducado. Pide otro desde la otra cuenta.", 404)
        return de, *self._de_quien(de, a), f

    async def mudanza_mirar(self, r):
        """Qué pasaría a tu cuenta con un código: codigo"""
        de, es, ps, _ = self._origen(r, await cuerpo(r))
        return web.json_response({"nombre": de["nombre"], "usuario": de["usuario"], "escritorios": [e["nombre"] + (" (en la papelera)" if e["estado"] == "papelera" else "") for e in es], "plantillas": [p["nombre"] for p in ps]})

    def _mover(self, de, a, es, ps):
        """Va dentro de una transacción."""
        for x in self.p.partes:
            x.antes_de_recibir(a, es, [e for e in es if e["creador"] == de["id"]])
        for e in es:
            self.a.hacer("UPDATE escritorios SET dueno=?, creador=CASE WHEN creador=? THEN ? ELSE creador END WHERE id=?", a["id"], de["id"], a["id"], e["id"])
            self.p.por_nombre["visores"].quitar_enlace(e["id"])
        for p in ps:
            for x in self.p.partes:
                x.antes_de_crear(a, "plantilla", {"escritorio": "", "mudanza": True})
            self.a.hacer("UPDATE plantillas SET dueno=? WHERE id=?", a["id"], p["id"])
        self.a.hacer("INSERT OR IGNORE INTO compartido SELECT tipo, objeto, con, ? FROM compartido WHERE con='persona' AND valor=?", str(a["id"]), str(de["id"]))
        self.a.hacer("DELETE FROM compartido WHERE con='persona' AND valor=?", str(de["id"]))
        for x in self.p.partes:
            x.al_mudar(de, a)

    async def mudanza_entrada(self, r):
        """Trae a tu cuenta lo de otra: codigo"""
        d, a = await cuerpo(r), r[PERSONA]
        with self.transaccion():                # si algo lo impide, el código se conserva y no se mueve nada
            de, es, ps, f = self._origen(r, d, usar=True)
            self._mover(de, a, es, ps)
            self._hecha(a, es, ps, ficha=f["huella"])
        self.p.anotar(r, f"Trae lo de la cuenta {de['usuario']}: {len(es)} escritorios y {len(ps)} plantillas")
        return web.json_response({"escritorios": len(es), "plantillas": len(ps)})

    def _hecha(self, a, es, ps, ficha=None, de=None):
        cuantos = json.dumps({"escritorios": len(es), "plantillas": len(ps)})
        if ficha:
            self.a.hacer("UPDATE mudanzas SET estado='hecha', a=?, hecha=?, cuantos=? WHERE ficha=?", a["usuario"], time.time(), cuantos, ficha)
        else:
            self.a.hacer("INSERT INTO mudanzas(de,a,estado,creado,hecha,cuantos) VALUES(?,?,'hecha',?,?,?)", de["usuario"], a["usuario"], time.time(), time.time(), cuantos)
        self.a.hacer("UPDATE personas SET mudar=0 WHERE id=?", a["id"])

    # Al cambiar de forma de entrar: a la cuenta nueva se le pregunta por la de antes hasta que conteste
    def falta_mudanza(self, p):
        return bool(0 < p["mudar"] < time.time() and p["rol"] != "admin" and not p.get("llave"))

    async def _la_de_antes(self, usuario, clave):
        """La persona de ese usuario y contraseña, sea del portal o de un directorio. Ni crea ni pone al día nada."""
        if p := await self.p.con_cifrado(self.a.comprobar, usuario, clave):
            return p
        for v in self.proveedores(activos=True):
            if v["tipo"] == "ldap" and (ident := await self._ldap(v, usuario, clave)):
                return self._de_identidad(v["id"], ident["externo"])
        return None

    async def mudanza_anterior(self, r):
        """Dice si ya tenías otra cuenta: usuario y clave de entonces, no=true si no tenías, luego=true para otro día (navegador)"""
        d, a = await cuerpo(r), r[PERSONA]
        if not a["mudar"]:
            raise Problema("Tu cuenta ya no espera nada de otra. Para traer algo, usa «Mi cuenta».", 409)
        if d.get("no") is True or d.get("luego") is True:
            self.a.hacer("UPDATE personas SET mudar=? WHERE id=?", 0 if d.get("no") is True else time.time() + 43200, a["id"])
            if d.get("no") is True:
                self.p.anotar(r, "Dice que no tenía otra cuenta")
            return web.json_response({"ok": True})
        usuario = str(d.get("usuario") or "").strip().lower()[:64]
        # Los mismos frenos que en la entrada: por aquí tampoco se prueban contraseñas ajenas.
        marcas = (f"mudanza:{a['id']}", "t:" + usuario, "ip:" + self.p.direccion(r))
        self.frenar(*marcas)
        clave = d.get("clave") if isinstance(d.get("clave"), str) and len(d["clave"]) <= 1024 else ""
        if a["id"] in self.preguntando:             # de una en una: si no, muchas a la vez pasarían antes del primer fallo
            raise Problema("Espera a que acabe el intento anterior.", 429)
        self.preguntando.add(a["id"])
        try:
            de = await self._la_de_antes(usuario, clave) if usuario and clave else None
        except Problema as err:
            if err.codigo == 401:                   # aquí un 401 parecería que ha caducado la sesión de ahora
                raise Problema("Esa cuenta está desactivada. Pregunta a tu docente o a quien gestiona las cuentas.", 409) from err
            raise
        finally:
            self.preguntando.discard(a["id"])
        if not de or not de["activa"]:
            self.p.freno.fallo(*marcas)
            raise Problema("Ese usuario y esa contraseña no son de ninguna cuenta de antes.", 403)
        if de["id"] == a["id"]:
            raise Problema("Esa es la cuenta con la que has entrado ahora.", 409)
        with self.transaccion():
            es, ps = self._de_quien(de, a)
            self._mover(de, a, es, ps)
            if de["rol"] == a["rol"]:
                for x in self.p.partes:
                    x.al_unir(de, a)
            self._hecha(a, es, ps, de=de)
            if de["rol"] != "admin":            # vacía y sin uso: que no quede una segunda puerta. Se puede volver a activar
                self.a.hacer("UPDATE personas SET activa=0 WHERE id=?", de["id"])
                for t in ("sesiones", "claves_api", "fichas"):
                    self.a.hacer(f"DELETE FROM {t} WHERE persona=?", de["id"])
        self.p.anotar(r, f"Trae lo de su cuenta anterior, {de['usuario']}: {len(es)} escritorios y {len(ps)} plantillas")
        return web.json_response({"escritorios": len(es), "plantillas": len(ps)})
    mudanza_anterior.previa = True

    # Administración
    async def mudanzas(self, r):
        """Códigos para pasar lo de una cuenta a otra, los que se han usado y quién falta por contestar"""
        self.a.hacer("UPDATE mudanzas SET estado='caducada' WHERE estado='pedida' AND (caduca<? OR ficha NOT IN(SELECT huella FROM fichas))", time.time())
        l = self.a.todos("SELECT id, de, a, estado, creado, caduca, hecha, cuantos FROM mudanzas ORDER BY id DESC LIMIT 200")
        return web.json_response({"mudanzas": [{**x, "cuantos": json.loads(x["cuantos"] or "null")} for x in l], "esperan": self.a.todos("SELECT id, nombre, usuario FROM personas WHERE mudar>0 AND activa=1 ORDER BY nombre LIMIT 500")})

    async def mudanza_anular(self, r):
        """Anula un código que aún no se ha usado"""
        x = self.a.uno("SELECT * FROM mudanzas WHERE id=? AND estado='pedida'", int(r.match_info["mid"]))
        if not x or not self.a.hacer("DELETE FROM fichas WHERE huella=? AND tipo='mudanza'", x["ficha"]).rowcount:
            raise Problema("Ese código ya no vale: se ha usado o ha caducado.", 409)
        self.a.hacer("UPDATE mudanzas SET estado='anulada' WHERE id=?", x["id"])
        self.p.anotar(r, f"Anula el código para pasar lo de {x['de']} a otra cuenta")
        return web.json_response({"ok": True})
