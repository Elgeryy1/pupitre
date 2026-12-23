"""Personas: categorías, grupos, cuentas (una a una, en bloque y por CSV), cuotas, contraseñas, actividad y horas de uso."""
import asyncio, contextlib, logging, re, time, unicodedata
from aiohttp import web
from . import Parte
from .. import csvs, cuotas, historial, permisos
from ..almacen import EXTERNA, Problema, clave_temporal, coincide, texto

log = logging.getLogger("vdi")
POLITICA = {"largo": 10, "minuscula": 0, "mayuscula": 0, "numero": 0, "simbolo": 0, "sin_usuario": True, "dias": 0, "ultimas": 0}
CLASES = (("minuscula", "una minúscula", "minúsculas", str.islower), ("mayuscula", "una mayúscula", "mayúsculas", str.isupper), ("numero", "un número", "números", str.isdigit),
          ("simbolo", "un símbolo", "símbolos", lambda c: not c.isalnum() and not c.isspace()))
ULTIMAS = 10            # cuántas se recuerdan como mucho, y solo si alguna categoría lo pide
PID, CID = r"/api/personas/{pid:\d{1,12}}", r"/api/categorias/{cid:[a-z0-9-]{1,40}}"
VER_COMO = 3600         # segundos
ENTRE = "SELECT id FROM personas WHERE categoria=?"


def lista(x, maximo=500):
    if not isinstance(x, list) or len(x) > maximo:
        raise Problema("Revisa la lista.")
    return x


class Modulo(Parte):
    cada = 2
    columnas = {"personas": {"clave_desde": "REAL", "motivo_clave": "TEXT NOT NULL DEFAULT ''"}, "registro": {"persona": "INTEGER", "rol": "TEXT", "categoria": "TEXT", "llave": "TEXT"}}
    esquema = historial.ESQUEMA + cuotas.ESQUEMA + """
CREATE TABLE IF NOT EXISTS grupos(categoria TEXT NOT NULL REFERENCES categorias(id) ON DELETE CASCADE, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', PRIMARY KEY(categoria,nombre));
CREATE TABLE IF NOT EXISTS bajas(tipo TEXT NOT NULL, clave TEXT NOT NULL, quien INTEGER, aviso TEXT NOT NULL DEFAULT '', PRIMARY KEY(tipo,clave));
CREATE TABLE IF NOT EXISTS claves_antes(n INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, clave TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claves_antes_persona ON claves_antes(persona);
CREATE TRIGGER IF NOT EXISTS clave_cambia AFTER UPDATE OF clave ON personas WHEN OLD.clave<>NEW.clave BEGIN
  UPDATE personas SET motivo_clave='' WHERE id=NEW.id;
  INSERT INTO claves_antes(persona,clave) SELECT NEW.id, OLD.clave WHERE OLD.clave<>'externa$$' AND EXISTS(SELECT 1 FROM ajustes WHERE clave LIKE 'politica:%' AND json_extract(valor,'$.ultimas')>0);
  DELETE FROM claves_antes WHERE persona=NEW.id AND n NOT IN(SELECT n FROM claves_antes WHERE persona=NEW.id ORDER BY n DESC LIMIT 10); END;
"""

    def __init__(self, portal):
        super().__init__(portal)
        self.cuotas, self.historial = cuotas.Cuotas(self.a), historial.Historial(self.a)
        self.s.grupos_de = self.nombres_de_grupo
        self.a.exigir = self.exigir
        self.reintento, self.minuto, self.hora = {}, 0, 0

    # Utilidades
    @contextlib.contextmanager
    def junto(self):
        """Varios cambios o ninguno."""
        with self.a.cerrojo:
            self.a.hacer("BEGIN IMMEDIATE")
            try:
                yield
                self.a.hacer("COMMIT")
            except BaseException:
                self.a.hacer("ROLLBACK")
                raise

    @property
    def w(self):
        from .. import web as w         # web.py importa las partes: se resuelve al usarlo
        return w

    def yo(self, r):
        return r[self.w.PERSONA]

    def de_baja(self, tipo, clave):
        return self.a.uno("SELECT aviso FROM bajas WHERE tipo=? AND clave=?", tipo, str(clave))

    def categoria(self, yo, cid):
        c = self.a.uno("SELECT * FROM categorias WHERE id=?", cid if isinstance(cid, str) else "")
        if not c or yo["rol"] != "admin" and c["id"] != yo["categoria"]:
            raise Problema("Esa categoría no existe.", 404)
        if self.de_baja("categoria", c["id"]):
            raise Problema("Esa categoría se está eliminando.", 409)
        return c

    def nombres_de_grupo(self, categoria):
        return [x["g"] for x in self.a.todos("SELECT nombre g FROM grupos WHERE categoria=? UNION SELECT grupo FROM personas WHERE categoria=? AND grupo<>'' "
                                             f"UNION SELECT grupo FROM docencia WHERE persona IN ({ENTRE}) UNION SELECT grupo FROM secundarios WHERE persona IN ({ENTRE}) ORDER BY 1", *[categoria] * 4)]

    def grupo(self, categoria, nombre, vacio=True):
        return self.s.nombre_grupo(categoria, nombre, vacio)

    def grupo_mio(self, yo, d):
        c = self.categoria(yo, d.get("categoria") or yo["categoria"])
        if d.get("nombre") not in self.nombres_de_grupo(c["id"]):
            raise Problema("Ese grupo no existe.", 404)
        return c["id"], d["nombre"]

    # Enganches
    def estado(self, persona, res):
        if "personas" in res:
            res["bajas"] = self.a.uno("SELECT COUNT(*) n FROM bajas")["n"]
            sec = {}
            for x in self.a.todos("SELECT * FROM secundarios ORDER BY grupo"):
                sec.setdefault(x["persona"], []).append(x["grupo"])
            for x in res["personas"]:
                x["secundarios"] = sec.get(x["id"], [])

    def al_presentar(self, persona, res):
        if persona:
            res["persona"]["suplente"] = persona["suplente"]
            x = self.politica(persona["categoria"], persona["rol"])
            res["politica"] = self.explicar(x)
            res["persona"]["motivo"] = {"pedida": "Te han pedido que elijas una contraseña nueva.", "caducada": f"En tu centro la contraseña se cambia cada {x['dias']} días."}.get(persona["motivo_clave"], "") if persona["cambiar"] else ""

    def antes_de_crear(self, persona, tipo, datos):
        if tipo == "escritorio":
            dueno = self.a.uno("SELECT * FROM personas WHERE id=?", datos["dueno"])
            if self.de_baja("persona", dueno["id"]):
                raise Problema(f"La cuenta de {dueno['nombre']} se está eliminando. Espera un momento.", 409)
            self.cuotas.crear("escritorios", persona or dueno, dueno, datos.get("temporal") is True)
            if persona and persona["id"] != dueno["id"] and isinstance(datos.get("nombres"), list) and dueno["grupo"]:       # «Preparar una clase» va a parar a un despliegue del grupo
                f = self.a.uno("SELECT COUNT(*) n, COUNT(DISTINCT e.dueno) g, COALESCE(SUM(e.dueno=?),0) ya FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE d.clase=? AND d.dueno=? AND d.borrando=0 AND e.estado NOT IN('papelera','desechando')",
                               dueno["id"], f"{dueno['categoria']}/{dueno['grupo']}/{datos.get('plantilla')}", persona["id"])
                self.cuotas.reparto(persona, f["n"] + 1, f["g"] + (not f["ya"]))
            gigas = datos.get("disco_gb") if datos.get("so") else 0
            self.cuotas.disco(dueno, gigas if type(gigas) is int else 0, (persona or dueno)["id"] == dueno["id"])
        elif tipo == "persona":
            if self.de_baja("categoria", datos["categoria"]):
                raise Problema("Esa categoría se está eliminando.", 409)
            self.cuotas.personas(datos["categoria"], " ".join(str(datos.get("grupo") or "").split()))
        elif tipo in cuotas.TABLAS and persona and not (tipo == "medio" and datos.get("medio")):     # con «medio» es uno ya apuntado del que se acaba de saber el tamaño
            self.cuotas.crear(cuotas.TABLAS[tipo], persona)

    def antes_de_recibir(self, nuevo, es, propios):
        if self.de_baja("persona", nuevo["id"]):
            raise Problema(f"La cuenta de {nuevo['nombre']} se está eliminando. Espera un momento.", 409)
        if es:
            self.cuotas.recibir(nuevo, es, propios, self.fila(es[0]["dueno"]))

    def fila(self, pid):
        return self.a.uno("SELECT * FROM personas WHERE id=?", pid)

    def antes_de_editar(self, persona, e, cambios):
        mas = cambios["disco"] - max(e["disco"], e["disco_gb"]) if "disco" in cambios else cambios.get("disco2_gb", 0)
        dueno = self.fila(e["dueno"])
        self.cuotas.disco(dueno, mas, e["creador"] == e["dueno"])
        if cambios.get("temporal", e["temporal"]) != e["temporal"] and e["creador"] == e["dueno"]:
            self.cuotas.pasar(dueno, bool(cambios["temporal"]))

    def antes_de_encender(self, e):
        if not (p := self.a.uno("SELECT nombre, activa FROM personas WHERE id=?", e["dueno"]))["activa"]:      # tampoco con una orden al grupo, un despliegue o un horario
            raise Problema(f"La cuenta de {p['nombre']} está desactivada. Actívala para iniciar sus escritorios.", 409)
        self.cuotas.encender(e)

    def al_cambiar(self, e, antes):
        self.historial.cambio(e)

    def al_entrar(self, r, persona, ficha):
        self.a.hacer("UPDATE accesos SET direccion=? WHERE huella=?", self.p.direccion(r)[:64], historial.huella(ficha))
        p = self.a.uno("SELECT * FROM personas WHERE id=?", persona)
        if p["clave"] == EXTERNA or r.get(self.w.ENTRA) or p["cambiar"]:        # a quien entra por otra web no se le pide una contraseña que quizá ni recuerda
            return
        dias = self.politica(p["categoria"], p["rol"])["dias"]
        if p["motivo_clave"] == "pedida":
            self.a.hacer("UPDATE personas SET cambiar=1 WHERE id=?", persona)
        elif dias and (p["clave_desde"] or p["creado"]) < time.time() - dias * 86400:
            self.a.hacer("UPDATE personas SET cambiar=1, motivo_clave='caducada' WHERE id=?", persona)

    def al_borrar_persona(self, p, heredero):
        self.a.hacer("DELETE FROM cuotas WHERE ambito='persona' AND clave=?", str(p["id"]))

    async def abrir(self):
        self.historial.retomar(await asyncio.to_thread(self.m.en_marcha))

    async def cerrar(self):
        self.historial.latido()

    async def tarea(self):
        await self.despedir()
        self.parar_inactivas()
        if time.monotonic() - self.minuto > 60 or not self.minuto:
            self.minuto = time.monotonic()
            self.historial.latido()
        if time.monotonic() - self.hora > 3600 or not self.hora:
            self.hora = time.monotonic()
            self.historial.limpiar()

    # Bajas: se apuntan y se cumplen poco a poco. Si el portal cae a medias, al volver siguen.
    def dar_de_baja(self, ids, quien):
        with self.junto():
            self._de_baja(ids, quien)

    def _de_baja(self, ids, quien):
        for i in ids:
            self.a.hacer("INSERT OR IGNORE INTO bajas(tipo,clave,quien) VALUES('persona',?,?)", str(i), quien)
            self.a.hacer("UPDATE personas SET activa=0 WHERE id=?", i)
            self.a.hacer("DELETE FROM sesiones WHERE persona=?", i)

    def toca(self, clave, cada=30):
        """Lo que falla se reintenta, pero no a cada vuelta."""
        if self.reintento.get(clave, 0) > time.monotonic():
            return False
        self.reintento[clave] = time.monotonic() + cada
        return True

    def parar_inactivas(self):
        """Lo que tenga en marcha una cuenta desactivada. Lo que ahora esté ocupado, en la siguiente vuelta; las bajas las lleva «despedir»."""
        for e in self.a.todos("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.activa=0 AND e.estado IN('listo','arrancando') "
                              "AND NOT EXISTS(SELECT 1 FROM bajas WHERE tipo='persona' AND clave=CAST(p.id AS TEXT))"):
            with contextlib.suppress(Problema):
                self.s.apagar(e["id"])

    async def despedir(self):
        for b in self.a.todos("SELECT * FROM bajas WHERE tipo='persona'"):
            p = self.a.uno("SELECT * FROM personas WHERE id=?", int(b["clave"]))
            if p:
                es = self.a.todos("SELECT id, estado FROM escritorios WHERE dueno=?", p["id"])
                for e in es:
                    if e["estado"] != "borrando" and e["id"] not in self.s.ocupados and self.toca(e["id"]):
                        with contextlib.suppress(Problema):     # del todo, sin pasar por la papelera: es lo que se ha avisado al eliminar la cuenta
                            if e["estado"] != "papelera":
                                self.s.libre(e["id"])
                            self.s.borrar_del_todo(e["id"])
                if es or not self.toca("p" + b["clave"]):
                    continue
                try:
                    self.p.quitar_persona(p, b["quien"] if self.a.uno("SELECT 1 FROM personas WHERE id=?", b["quien"]) else None)
                except Exception as err:
                    log.exception("baja de %s", b["clave"])
                    self.a.hacer("UPDATE bajas SET aviso=? WHERE tipo='persona' AND clave=?", str(err)[:200] if isinstance(err, Problema) else "No se ha podido eliminar.", b["clave"])
                    continue
            self.reintento.pop("p" + b["clave"], None)
            self.a.hacer("DELETE FROM bajas WHERE tipo='persona' AND clave=?", b["clave"])
        for b in self.a.todos("SELECT * FROM bajas WHERE tipo='categoria'"):
            c = b["clave"]
            if self.a.uno("SELECT 1 FROM personas WHERE categoria=?", c):
                continue
            with self.junto():
                for x in self.p.partes:
                    x.al_borrar_categoria(c)
                self.a.hacer("DELETE FROM compartido WHERE con='categoria' AND valor=? OR con='grupo' AND substr(valor,1,?)=?", c, len(c) + 1, c + "/")
                self.a.hacer("DELETE FROM cuotas WHERE ambito IN('categoria','limite-categoria') AND clave=? OR ambito IN('grupo','limite-grupo') AND substr(clave,1,?)=?", c, len(c) + 1, c + "/")
                self.a.hacer("DELETE FROM ajustes WHERE clave=? OR substr(clave,1,?)=?", "politica:" + c, len(c) + 10, f"politica:{c}:")
                self.a.hacer("DELETE FROM categorias WHERE id=?", c)
                self.a.hacer("DELETE FROM bajas WHERE tipo='categoria' AND clave=?", c)

    # Categorías
    async def categorias(self, r):
        """Categorías con sus grupos y su política de contraseñas."""
        yo = self.yo(r)
        res = self.a.todos("SELECT c.*, (SELECT COUNT(*) FROM personas WHERE categoria=c.id) personas, (SELECT COUNT(*) FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.categoria=c.id AND e.estado NOT IN('papelera','desechando')) escritorios, "
                           "EXISTS(SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=c.id) baja FROM categorias c WHERE ? OR c.id=? ORDER BY c.nombre", int(yo["rol"] == "admin"), yo["categoria"])
        for c in res:
            c["grupos"], c["politica"] = len(self.nombres_de_grupo(c["id"])), self.explicar(self.politica(c["id"]))
            c["politica_propia"] = [x for x in permisos.ROLES if self.a.ajuste(f"politica:{c['id']}:{x}")]
        return web.json_response(res)

    def _nombre_categoria(self, nombre, menos=""):
        nombre = texto(nombre, "el nombre de la categoría", 50)
        if any(csvs.llano(c["nombre"]) == csvs.llano(nombre) and c["id"] != menos for c in self.a.todos("SELECT * FROM categorias")):
            raise Problema("Ya existe una categoría con ese nombre.", 409)
        return nombre

    async def categoria_nueva(self, r):
        """Crea una categoría: nombre, detalle."""
        d = await self.w.cuerpo(r)
        nombre, detalle = self._nombre_categoria(d.get("nombre")), texto(d.get("detalle") or "", "la descripción", 255, vacio=True)
        base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode().lower())[:30].strip("-") or "categoria"
        cid, n = base, 1
        while self.a.uno("SELECT 1 FROM categorias WHERE id=?", cid):
            n += 1
            cid = f"{base}-{n}"
        self.a.hacer("INSERT INTO categorias(id,nombre,detalle) VALUES(?,?,?)", cid, nombre, detalle)
        self.p.anotar(r, f"Crea la categoría «{nombre}»")
        return web.json_response({"id": cid}, status=201)

    async def categoria_editar(self, r):
        """Cambia una categoría: nombre, detalle."""
        d, c = await self.w.cuerpo(r), self.categoria(self.yo(r), r.match_info["cid"])
        nombre, detalle = self._nombre_categoria(d.get("nombre"), c["id"]), texto(d.get("detalle") or "", "la descripción", 255, vacio=True)
        self.a.hacer("UPDATE categorias SET nombre=?, detalle=? WHERE id=?", nombre, detalle, c["id"])
        self.p.anotar(r, f"Edita la categoría «{nombre}»")
        return web.json_response({"ok": True})

    def arrastre(self, c):
        """Lo que se va con una categoría. Las cuentas de administración no: pasan a la inicial."""
        def n(sql):
            return self.a.uno("SELECT COUNT(*) n FROM " + sql, c)["n"]
        de = "p.categoria=? AND p.rol<>'admin'"
        return {"personas": n("personas p WHERE " + de), "administradores": n("personas WHERE categoria=? AND rol='admin'"), "grupos": len(self.nombres_de_grupo(c)),
                "escritorios": n("escritorios e JOIN personas p ON p.id=e.dueno WHERE " + de), **{t: self.cuotas.contar(t, de, [c]) for t in cuotas.TABLAS.values()}}

    async def categoria_arrastre(self, r):
        """Lo que se borraría con una categoría."""
        return web.json_response(self.arrastre(self.categoria(self.yo(r), r.match_info["cid"])["id"]))

    async def categoria_borrar(self, r):
        """Elimina una categoría con todo lo suyo: confirma (su nombre)."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        c = self.categoria(yo, r.match_info["cid"])
        if c["id"] == "general":
            raise Problema("La categoría inicial no se puede eliminar.", 409)
        if yo["categoria"] == c["id"]:
            raise Problema("Tu propia cuenta está en esa categoría. Pide a otra persona de administración que la elimine.", 409)
        if d.get("confirma") != c["nombre"]:
            raise Problema("Escribe el nombre de la categoría para confirmar.")
        van = self.arrastre(c["id"])
        self.a.hacer("INSERT OR IGNORE INTO bajas(tipo,clave,quien) VALUES('categoria',?,?)", c["id"], yo["id"])
        with self.junto():
            for p in self.a.todos("SELECT * FROM personas WHERE categoria=? AND rol='admin'", c["id"]):
                self.a.hacer("UPDATE personas SET categoria='general', grupo='' WHERE id=?", p["id"])
                self.p.trasladar(p, "general")
        self.dar_de_baja([p["id"] for p in self.a.todos(ENTRE, c["id"])], yo["id"])
        self.p.anotar(r, f"Elimina la categoría «{c['nombre']}» con {cuotas.plural(van['personas'], 'cuenta', 'cuentas')} y {cuotas.plural(van['escritorios'], 'escritorio', 'escritorios')}")
        return web.json_response(van, status=202)

    # Contraseñas
    def politica(self, categoria, rol=None):
        """La de ese tipo de cuenta, si tiene la suya, o la de la categoría."""
        x = {**POLITICA, **(rol and self.a.ajuste(f"politica:{categoria}:{rol}") or self.a.ajuste("politica:" + categoria, {}))}
        return {k: type(v)(x[k]) for k, v in POLITICA.items()}      # las clases de caracteres eran antes un sí o un no

    def explicar(self, x):
        piden = [uno if x[k] == 1 else f"{x[k]} {varios}" for k, uno, varios, _ in CLASES if x[k]]
        return (f"Al menos {x['largo']} caracteres" + (", con " + (", ".join(piden[:-1]) + " y " if piden[1:] else "") + piden[-1] if piden else "") + "."
                + (" No puede contener tu usuario." if x["sin_usuario"] else "")
                + (" No puede ser la que ya tienes." if x["ultimas"] == 1 else f" No puede ser ninguna de las {x['ultimas']} últimas." if x["ultimas"] else "") + (f" Se cambia cada {x['dias']} días." if x["dias"] else ""))

    def exigir(self, persona, clave):
        p = self.a.uno("SELECT * FROM personas WHERE id=?", persona)
        self.exigir_a(p["categoria"], p["rol"], p["usuario"], clave)
        if n := self.politica(p["categoria"], p["rol"])["ultimas"]:
            antes = self.a.todos("SELECT clave FROM claves_antes WHERE persona=? ORDER BY n DESC LIMIT ?", persona, n - 1)
            if any(coincide(clave, x) for x in (p["clave"], *(y["clave"] for y in antes))):
                raise Problema("Esa contraseña ya la has usado. Elige una distinta.")

    def exigir_a(self, categoria, rol, usuario, clave):
        """Las normas que se pueden mirar antes de que exista la cuenta."""
        x = self.politica(categoria, rol)
        if (len(clave) < x["largo"] or any(sum(map(f, clave)) < x[k] for k, _, _, f in CLASES) or x["sin_usuario"] and usuario.lower() in clave.lower()):
            raise Problema("Esa contraseña no vale. " + self.explicar(x))

    def de_que_rol(self, r):
        rol = r.match_info.get("rol")
        if rol and rol not in permisos.ROLES:
            raise Problema("Ese tipo de cuenta no existe.", 404)
        return rol

    async def politica_ver(self, r):
        """Normas de contraseña de una categoría o, si se dice, de un tipo de cuenta en ella."""
        c, rol = self.categoria(self.yo(r), r.match_info["cid"])["id"], self.de_que_rol(r)
        return web.json_response({**self.politica(c, rol), **({"propia": bool(self.a.ajuste(f"politica:{c}:{rol}"))} if rol else {})})

    async def politica_poner(self, r):
        """Cambia las normas: largo, minuscula, mayuscula, numero, simbolo (cuántos de cada), sin_usuario, dias, ultimas. Para un tipo de cuenta, propia=false la deja con las de la categoría."""
        d, yo, rol = await self.w.cuerpo(r), self.yo(r), self.de_que_rol(r)
        c, clases = self.categoria(yo, r.match_info["cid"]), [k for k, *_ in CLASES]
        if rol and permisos.nivel(rol) > permisos.nivel(yo["rol"]):
            raise Problema("Esas normas las pone administración.", 403)
        clave = "politica:" + c["id"] + (":" + rol if rol else "")
        if rol and d.pop("propia", True) is False:
            self.a.hacer("DELETE FROM ajustes WHERE clave=?", clave)
        else:
            d = {"ultimas": 0, **{k: int(v) if k in clases and type(v) is bool else v for k, v in d.items()}}
            if (set(d) != set(POLITICA) or any(type(d[k]) is not type(v) for k, v in POLITICA.items()) or not 10 <= d["largo"] <= 64 or d["dias"] and not 30 <= d["dias"] <= 1000
                    or not all(0 <= d[k] <= 10 for k in clases) or sum(d[k] for k in clases) > d["largo"] or not 0 <= d["ultimas"] <= ULTIMAS):
                raise Problema("Revisa los datos: entre 10 y 64 caracteres, hasta 10 de cada clase sin pasar de la longitud, y una caducidad de 30 a 1000 días o ninguna.")
            self.a.ajustar(clave, d)
        if not self.a.uno("SELECT 1 FROM ajustes WHERE clave LIKE 'politica:%' AND json_extract(valor,'$.ultimas')>0"):
            self.a.hacer("DELETE FROM claves_antes")        # si ya no hace falta, no se guardan
        self.p.anotar(r, f"Cambia las normas de contraseña de «{c['nombre']}»" + (f" para {rol}" if rol else ""))
        return web.json_response({"ok": True})

    # Grupos
    async def grupos(self, r):
        """Grupos, con sus docentes y cuántas personas tienen."""
        yo, res = self.yo(r), []
        for c in self.a.todos("SELECT * FROM categorias WHERE ? OR id=? ORDER BY nombre", int(yo["rol"] == "admin"), yo["categoria"]):
            cuentas = {x["grupo"]: x for x in self.a.todos(
                "SELECT p.grupo, SUM(p.rol='alumno') alumnado, COUNT(*) personas, SUM((SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado NOT IN('papelera','desechando'))) escritorios FROM personas p WHERE p.categoria=? GROUP BY 1", c["id"])}
            fichas = {x["nombre"]: x["detalle"] for x in self.a.todos("SELECT * FROM grupos WHERE categoria=?", c["id"])}
            sec = {x["grupo"]: x["n"] for x in self.a.todos(f"SELECT grupo, COUNT(*) n FROM secundarios WHERE persona IN ({ENTRE}) GROUP BY 1", c["id"])}
            doc = {}
            for x in self.a.todos("SELECT d.grupo, p.id, p.nombre FROM docencia d JOIN personas p ON p.id=d.persona WHERE p.categoria=? AND p.rol='docente' ORDER BY p.nombre", c["id"]):
                doc.setdefault(x["grupo"], []).append({"id": x["id"], "nombre": x["nombre"]})
            todos = self.nombres_de_grupo(c["id"])
            for g in todos:
                x = cuentas.get(g, {})
                res.append({"categoria": c["id"], "categoria_nombre": c["nombre"], "nombre": g, "detalle": fichas.get(g, ""), "docentes": doc.get(g, []), "secundarios": sec.get(g, 0),
                            "repetido": [o for o in todos if o != g and csvs.llano(o) == csvs.llano(g)],        # de antes: solo cambian en cómo se escriben
                            **{k: x.get(k) or 0 for k in ("alumnado", "personas", "escritorios")}})
        return web.json_response(res)

    async def grupo_nuevo(self, r):
        """Crea un grupo: categoria, nombre, detalle."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        c = self.categoria(yo, d.get("categoria") or yo["categoria"])["id"]
        nombre, detalle = self.grupo(c, d.get("nombre"), vacio=False), texto(d.get("detalle") or "", "la descripción", 255, vacio=True)
        if nombre in self.nombres_de_grupo(c):
            raise Problema(f"El grupo «{nombre}» ya existe.", 409)
        self.a.hacer("INSERT INTO grupos VALUES(?,?,?)", c, nombre, detalle)
        self.p.anotar(r, f"Crea el grupo «{nombre}»")
        return web.json_response({"nombre": nombre}, status=201)

    def renombrar(self, c, viejo, nuevo):
        """nuevo = None: el grupo desaparece y quien quede en él se queda sin grupo."""
        with self.junto():
            self.a.hacer("UPDATE personas SET grupo=? WHERE categoria=? AND grupo=?", nuevo or "", c, viejo)
            for t in ("docencia", "secundarios"):
                if nuevo:
                    self.a.hacer(f"UPDATE OR REPLACE {t} SET grupo=? WHERE grupo=? AND persona IN ({ENTRE})", nuevo, viejo, c)
                else:
                    self.a.hacer(f"DELETE FROM {t} WHERE grupo=? AND persona IN ({ENTRE})", viejo, c)
            for t, donde, campo in (("compartido", "con='grupo'", "valor"), ("cuotas", "ambito IN('grupo','limite-grupo')", "clave")):
                if nuevo:
                    self.a.hacer(f"UPDATE OR REPLACE {t} SET {campo}=? WHERE {donde} AND {campo}=?", f"{c}/{nuevo}", f"{c}/{viejo}")
                else:
                    self.a.hacer(f"DELETE FROM {t} WHERE {donde} AND {campo}=?", f"{c}/{viejo}")
            if nuevo:
                self.a.hacer("UPDATE OR REPLACE grupos SET nombre=? WHERE categoria=? AND nombre=?", nuevo, c, viejo)
                for t in ("usos", "accesos"):       # para que su docente siga viendo las horas de uso
                    self.a.hacer(f"UPDATE {t} SET grupo=? WHERE categoria=? AND grupo=?", nuevo, c, viejo)
            else:
                self.a.hacer("DELETE FROM grupos WHERE categoria=? AND nombre=?", c, viejo)
            for x in self.p.partes:
                x.al_cambiar_grupo(c, viejo, nuevo)

    async def grupo_editar(self, r):
        """Cambia un grupo: categoria, nombre, nuevo (el nombre que tendrá), detalle."""
        d = await self.w.cuerpo(r)
        c, viejo = self.grupo_mio(self.yo(r), d)
        nuevo, detalle = texto(d.get("nuevo"), "el nombre del grupo", 30), texto(d.get("detalle") or "", "la descripción", 255, vacio=True)
        if nuevo != viejo and any(csvs.llano(g) == csvs.llano(nuevo) for g in self.nombres_de_grupo(c) if g != viejo):
            raise Problema(f"Ya hay otro grupo «{nuevo}». Para juntarlos, mueve el alumnado de uno a otro.", 409)
        if nuevo != viejo:
            self.renombrar(c, viejo, nuevo)
        self.a.hacer("INSERT INTO grupos VALUES(?,?,?) ON CONFLICT DO UPDATE SET detalle=excluded.detalle", c, nuevo, detalle)
        self.p.anotar(r, f"Edita el grupo «{nuevo}»" + (f" (antes «{viejo}»)" if nuevo != viejo else ""))
        return web.json_response({"nombre": nuevo})

    async def grupo_docentes(self, r):
        """Quién da clase a un grupo: categoria, nombre, personas."""
        d = await self.w.cuerpo(r)
        c, g = self.grupo_mio(self.yo(r), d)
        ids = lista(d.get("personas"))
        buenos = {x["id"] for x in self.a.todos(ENTRE + " AND rol='docente'", c)}
        if any(type(i) is not int or i not in buenos for i in ids):
            raise Problema("Elige docentes de la misma categoría.")
        with self.junto():
            self.a.hacer("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", c, g)
            self.a.hacer(f"DELETE FROM docencia WHERE grupo=? AND persona IN ({ENTRE})", g, c)
            for i in set(ids):
                self.a.hacer("INSERT INTO docencia VALUES(?,?)", i, g)
        self.p.anotar(r, f"Asigna {cuotas.plural(len(set(ids)), 'docente', 'docentes')} al grupo «{g}»")
        return web.json_response({"ok": True})

    async def grupo_mover(self, r):
        """Mueve a todo un grupo: categoria, nombre, destino."""
        d = await self.w.cuerpo(r)
        c, g = self.grupo_mio(self.yo(r), d)
        destino = self.grupo(c, d.get("destino"), vacio=False)
        if destino == g:
            raise Problema("Elige otro grupo.")
        de = ENTRE + " AND grupo=? AND rol='alumno'"
        n = len(self.a.todos(de, c, g))
        self.cuotas.personas(c, destino, n, solo_grupo=True)
        with self.junto():
            self.a.hacer("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", c, g)          # el de origen sigue existiendo, vacío
            self.a.hacer(f"DELETE FROM secundarios WHERE grupo=? AND persona IN ({de})", destino, c, g)
            self.a.hacer("UPDATE personas SET grupo=? WHERE categoria=? AND grupo=? AND rol='alumno'", destino, c, g)
        self.p.anotar(r, f"Mueve {cuotas.plural(n, 'cuenta', 'cuentas')} de «{g}» a «{destino}»")
        return web.json_response({"hechos": n})

    async def grupo_vaciar(self, r):
        """Vaciar borra las cuentas de alumnado del grupo; borrar quita además el grupo, con o sin esas cuentas."""
        d, yo, quitar = await self.w.cuerpo(r), self.yo(r), r.path.endswith("/borrar")
        c, g = self.grupo_mio(yo, d)
        cuentas = not quitar or d.get("cuentas") is True
        ids = [x["id"] for x in self.a.todos(ENTRE + " AND grupo=? AND rol='alumno'", c, g)] if cuentas else []
        if ids and d.get("confirma") != g:
            raise Problema("Escribe el nombre del grupo para confirmar.")
        self.dar_de_baja(ids, yo["id"])
        if quitar:
            self.renombrar(c, g, None)
        else:
            self.a.hacer("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", c, g)
        self.p.anotar(r, f"{'Elimina' if quitar else 'Vacía'} el grupo «{g}»" + (f" con {cuotas.plural(len(ids), 'cuenta', 'cuentas')}" if ids else ""))
        return web.json_response({"hechos": len(ids)}, status=202)

    # Cuentas
    async def cuentas(self, r):
        """Cuentas que alcanzas."""
        return web.json_response(self.listar(self.yo(r)))

    def listar(self, yo):
        donde, args = permisos.alcance(yo)
        filas = self.a.todos("SELECT p.*, (SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado NOT IN('papelera','desechando')) escritorios, (SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado IN('papelera','desechando')) papelera, (SELECT COUNT(*) FROM sesiones WHERE persona=p.id AND caduca>unixepoch()) sesiones, "
                             "(SELECT MAX(desde) FROM accesos WHERE persona=p.id AND suplente IS NULL) entrada, b.clave IS NOT NULL baja, COALESCE(b.aviso,'') baja_aviso "
                             f"FROM personas p LEFT JOIN bajas b ON b.tipo='persona' AND b.clave=CAST(p.id AS TEXT) WHERE {donde} ORDER BY p.categoria, p.grupo, p.nombre", *args)
        mas = {"secundarios": {}, "docencia": {}}
        for t, m in mas.items():
            for x in self.a.todos(f"SELECT * FROM {t} ORDER BY grupo"):
                m.setdefault(x["persona"], []).append(x["grupo"])
        return [{**self.w.publica(p), **{k: p[k] for k in ("escritorios", "papelera", "sesiones", "entrada", "creado", "baja", "baja_aviso", "motivo_clave")},
                 **{t: m.get(p["id"], []) for t, m in mas.items()}, "mando": permisos.manda_sobre(self.a, yo, p)} for p in filas]

    def poner_grupos(self, tabla, pid, categoria, nombres, modo="poner", menos=""):
        gs = {self.grupo(categoria, g, vacio=False) for g in lista(nombres, 30)} - {menos}
        if modo == "poner":
            self.a.hacer(f"DELETE FROM {tabla} WHERE persona=?", pid)
        for g in gs:
            self.a.hacer(f"DELETE FROM {tabla} WHERE persona=? AND grupo=?" if modo == "quitar" else f"INSERT OR IGNORE INTO {tabla} VALUES(?,?)", pid, g)

    def rol_permitido(self, yo, rol):
        if rol not in permisos.ROLES or yo["rol"] != "admin" and permisos.nivel(rol) >= permisos.nivel(yo["rol"]):
            raise Problema("No puedes dar ese tipo de cuenta.", 403)
        return rol

    def cambiar(self, yo, p, d, api=False):
        """Solo cambia lo que viene en «d». Quien llama ya ha comprobado que manda sobre esa cuenta. «api»: lo pide una clave de API."""
        n = dict(p)
        if self.de_baja("persona", p["id"]):
            raise Problema("Esa cuenta se está eliminando.", 409)
        if "nombre" in d:
            n["nombre"] = texto(d["nombre"], "el nombre")
        if "rol" in d and d["rol"] != p["rol"]:
            n["rol"] = self.rol_permitido(yo, d["rol"])
            if api:
                self.w.sin_mando(n["rol"])
        if "categoria" in d and d["categoria"] != p["categoria"]:
            if yo["rol"] != "admin":
                raise Problema("Solo administración puede cambiar a alguien de categoría.", 403)
            n["categoria"], n["grupo"] = self.categoria(yo, d["categoria"])["id"], ""
        if "grupo" in d:
            n["grupo"] = self.grupo(n["categoria"], d["grupo"])
        if "activa" in d:
            if type(d["activa"]) is not bool:
                raise Problema("Revisa si la cuenta está activa.")
            n["activa"] = int(d["activa"])
        otra = n["categoria"] != p["categoria"]
        suyos = lambda t: [x["grupo"] for x in self.a.todos(f"SELECT grupo FROM {t} WHERE persona=? ORDER BY grupo", p["id"])]
        antes = {t: suyos(t) for t in ("secundarios", "docencia")}
        if otra or n["grupo"] != p["grupo"]:
            self.cuotas.personas(n["categoria"], n["grupo"], solo_grupo=not otra)
        with self.junto():
            self.a.hacer("UPDATE personas SET nombre=?, rol=?, categoria=?, grupo=?, activa=? WHERE id=?", *(n[k] for k in ("nombre", "rol", "categoria", "grupo", "activa")), p["id"])
            if otra:
                self.p.trasladar(p, n["categoria"])
            if "secundarios" in d:
                self.poner_grupos("secundarios", p["id"], n["categoria"], d["secundarios"], menos=n["grupo"])
            else:
                self.a.hacer("DELETE FROM secundarios WHERE persona=? AND grupo=?", p["id"], n["grupo"])
            if n["rol"] != "docente":
                self.a.hacer("DELETE FROM docencia WHERE persona=?", p["id"])
            elif "docencia" in d:
                self.poner_grupos("docencia", p["id"], n["categoria"], d["docencia"])
            if not n["activa"]:
                self.a.hacer("DELETE FROM sesiones WHERE persona=?", p["id"])
        nombres = {"nombre": "nombre", "rol": "tipo de cuenta", "categoria": "categoría", "grupo": "grupo"}
        return [t for k, t in nombres.items() if n[k] != p[k]] + (["activa" if n["activa"] else "desactivada"] if n["activa"] != p["activa"] else []) + [
            f"{que} {', '.join(l) or 'ninguno'}" for t, que in (("secundarios", "otros grupos"), ("docencia", "grupos que lleva")) if (l := suyos(t)) != antes[t]]

    async def persona_editar(self, r):
        """Cambia una cuenta: nombre, grupo, categoria, rol, activa, secundarios, docencia."""
        d, p = await self.w.cuerpo(r), self.p.otra(r)
        if set(d) - {"nombre", "grupo", "categoria", "rol", "activa", "secundarios", "docencia"}:
            raise Problema("Petición no válida.")
        que = self.cambiar(self.yo(r), p, d, r[self.w.API])
        self.p.anotar(r, f"Edita la cuenta {p['usuario']}" + (f": {', '.join(que)}" if que else ""))
        return web.json_response({"ok": True})

    async def persona_suyo(self, r):
        """Lo que tiene una cuenta, para verlo antes de eliminarla: escritorios, papelera, y lo que pasará a ser tuyo (plantillas, despliegues, medios, redes y prácticas)."""
        p = self.p.otra(r)
        nombres = lambda t, mas="": [x["nombre"] for x in self.a.todos(f"SELECT nombre FROM {t} WHERE {mas or 'dueno=?'} ORDER BY nombre COLLATE NOCASE", p["id"])]
        n = self.a.uno("SELECT COUNT(*) n, COALESCE(SUM(estado IN('papelera','desechando')),0) t FROM escritorios WHERE dueno=?", p["id"])
        return web.json_response({"escritorios": n["n"] - n["t"], "papelera": n["t"], "pasan": {"plantillas": nombres("plantillas"), "despliegues": nombres("despliegues", "dueno=? AND borrando=0"), "medios": nombres("medios"),
                                         "redes": nombres("redes", "dueno=? AND clase='grupo'"), "prácticas": [x["titulo"] for x in self.a.todos("SELECT titulo FROM practicas WHERE autor=? ORDER BY titulo COLLATE NOCASE", p["id"])]}})

    async def persona_borrar(self, r):
        """Elimina una cuenta: destino (quién se queda sus escritorios) o escritorios."""
        d, p, yo = await self.w.cuerpo(r), self.p.otra(r), self.yo(r)
        es, t = self.a.todos("SELECT * FROM escritorios WHERE dueno=?", p["id"]), d.get("destino")
        if t is not None:                   # sus escritorios pasan a otra cuenta
            if type(t) is not int or t == p["id"] or not permisos.alcanza(self.a, yo, t) or self.de_baja("persona", t):
                raise Problema("Elige a quién pasan sus escritorios.")
            for x in self.p.partes:         # antes de mover ninguno: o caben todos o no se toca nada
                x.antes_de_recibir(self.fila(t), es, es if t == yo["id"] else [])
        elif any(e["estado"] not in ("papelera", "desechando") for e in es) and d.get("escritorios") is not True:
            raise Problema("Tiene escritorios. Elige qué hacer con ellos.", 409)
        with self.junto():                  # todo o nada: un corte a mitad no deja unos escritorios movidos y otros no
            for e in es if t is not None else ():
                self.p.cambiar_dueno(e, t, yo["id"])
                self.historial.otro_dueno({**e, "dueno": t})
            self._de_baja([p["id"]], yo["id"])
        self.p.anotar(r, f"Elimina la cuenta {p['usuario']}" + (f" y {'borra' if t is None else 'conserva'} {cuotas.plural(len(es), 'escritorio', 'escritorios')}" if es else ""))
        await self.despedir()
        return web.json_response({"ok": True}, status=202)

    async def persona_sesiones(self, r):
        """Cierra las sesiones de una cuenta."""
        p = self.p.otra(r)
        n = self.a.hacer("DELETE FROM sesiones WHERE persona=?", p["id"]).rowcount
        self.p.anotar(r, f"Cierra las sesiones de {p['usuario']}")
        return web.json_response({"hechos": n})

    async def claves_pedir(self, r):
        """Pide elegir contraseña la próxima vez que entren, sin repartir temporales: a (todos, categoria, grupo o personas), categoria, nombre, ids; ya=true cierra además sus sesiones, no=true lo deja sin efecto."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        a, (donde, args) = d.get("a"), permisos.alcance(yo)
        if a == "personas":
            ids, quien = {i for i in lista(d.get("ids")) if type(i) is int}, "a {}"
        elif a == "grupo":
            c, g = self.grupo_mio(yo, d)
            donde, args, ids, quien = donde + " AND p.categoria=? AND p.grupo=?", args + [c, g], None, f"al grupo «{g}», {{}}"
        elif a == "categoria":
            c = self.categoria(yo, d.get("categoria"))
            donde, args, ids, quien = donde + " AND p.categoria=?", args + [c["id"]], None, f"a la categoría «{c['nombre']}», {{}}"
        elif a == "todos":
            ids, quien = None, "a todo el mundo, {}"
        else:
            raise Problema("Elige a quién se lo pides.")
        # Nunca a quien lo pide: siempre queda dentro alguien que manda sobre los demás.
        van = [p for p in self.a.todos(f"SELECT p.* FROM personas p WHERE {donde}", *args) if (ids is None or p["id"] in ids) and permisos.manda_sobre(self.a, yo, p)]
        suyas, no = [p for p in van if p["clave"] != EXTERNA], d.get("no") is True
        with self.junto():
            for p in suyas:
                self.a.hacer("UPDATE personas SET motivo_clave=? WHERE id=? AND cambiar=0", "" if no else "pedida", p["id"])
                if d.get("ya") is True and not no:
                    self.a.hacer("DELETE FROM sesiones WHERE persona=?", p["id"])
        if suyas:
            self.p.anotar(r, ("Deja de pedir" if no else "Pide") + " una contraseña nueva " + quien.format(cuotas.plural(len(suyas), "cuenta", "cuentas")))
        return web.json_response({"hechos": len(suyas), "externas": len(van) - len(suyas)})

    async def bloque(self, r):
        """Lo mismo a varias cuentas: ids, accion (activar, desactivar, grupo, anadir, quitar, sesiones, claves o borrar), valor."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        ids, que, valor = lista(d.get("ids")), d.get("accion"), d.get("valor")
        textos = {"activar": "Activa", "desactivar": "Desactiva", "grupo": f"Pasa al grupo «{valor}» a", "anadir": f"Añade el grupo secundario «{valor}» a", "quitar": f"Quita el grupo secundario «{valor}» a",
                  "sesiones": "Cierra las sesiones de", "claves": "Renueva la contraseña de", "borrar": "Elimina, con sus escritorios,"}
        if not isinstance(que, str) or que not in textos:
            raise Problema("Acción desconocida.")
        if que == "claves" and r[self.w.API]:
            raise Problema("Las contraseñas solo se renuevan desde el portal, no con una clave de API.", 403)
        if yo["rol"] == "docente" and que not in ("sesiones", "claves"):
            raise Problema("No tienes permiso.", 403)
        hechos, fallos, claves, bajas = 0, [], [], []
        for i in dict.fromkeys(i for i in ids if type(i) is int):
            p = self.a.uno("SELECT * FROM personas WHERE id=?", i)
            if not p or not permisos.manda_sobre(self.a, yo, p):
                fallos.append({"nombre": p["nombre"] if p and permisos.alcanza(self.a, yo, i) else "Una cuenta", "error": "No puedes cambiar esta cuenta."})
                continue
            try:
                if que in ("activar", "desactivar"):
                    self.cambiar(yo, p, {"activa": que == "activar"})
                elif que == "grupo":
                    self.cambiar(yo, p, {"grupo": valor})
                elif que in ("anadir", "quitar"):
                    self.poner_grupos("secundarios", i, p["categoria"], [valor], que, p["grupo"])
                elif que == "sesiones":
                    self.a.hacer("DELETE FROM sesiones WHERE persona=?", i)
                elif que == "claves":
                    self.p.con_clave_propia(p)
                    temporal = clave_temporal()
                    await self.p.con_cifrado(self.a.poner_clave, i, temporal, True)
                    claves.append({"nombre": p["nombre"], "usuario": p["usuario"], "grupo": p["grupo"], "clave": temporal})
                else:
                    bajas.append(i)
                hechos += 1
            except Problema as err:
                fallos.append({"nombre": p["nombre"], "error": str(err)})
        self.dar_de_baja(bajas, yo["id"])
        if hechos:
            self.p.anotar(r, f"{textos[que]} {cuotas.plural(hechos, 'cuenta', 'cuentas')}")
        return web.json_response({"hechos": hechos, "fallos": fallos, "claves": claves})

    # CSV
    def csv(self, nombre, cabecera, filas):
        return web.Response(text=csvs.escribir(cabecera, filas), content_type="text/csv", charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{nombre}-{time.strftime("%Y-%m-%d")}.csv"'})

    async def csv_bajar(self, r):
        """Cuentas en CSV. En la dirección: categoria, grupo y rol."""
        q, cats = r.query, {c["id"]: c["nombre"] for c in self.a.todos("SELECT * FROM categorias")}
        filas = [p for p in self.listar(self.yo(r)) if all(q.get(k, p[k]) == p[k] for k in ("categoria", "grupo", "rol"))]
        self.p.anotar(r, f"Exporta {cuotas.plural(len(filas), 'cuenta', 'cuentas')}")
        return self.csv("personas", ("usuario", "nombre", "grupo", "secundarios", "categoria", "rol", "activa", "ultimo_acceso", "creada"),
                        ((p["usuario"], p["nombre"], p["grupo"], "|".join(p["secundarios"]), cats[p["categoria"]], p["rol"], "sí" if p["activa"] else "no",
                          historial.fecha(p["entrada"]), historial.fecha(p["creado"])) for p in filas))

    def _grupos_csv(self, categoria, celda):
        return [self.grupo(categoria, x, vacio=False) for x in celda.split("|") if x.strip()]

    def _rol_csv(self, celda):
        rol = csvs.cual(csvs.ROL, celda)
        if not rol:
            raise Problema("El tipo de cuenta debe ser alumno, docente o gestor.")
        return rol

    def revisar_altas(self, yo, crudo, defecto=None, api=False):
        cats, res, vistos, suma, nuevos = self.a.todos("SELECT * FROM categorias"), [], set(), {}, {}      # nuevos: grupos que nacen en este archivo, para que no se repitan entre filas
        for linea, d in csvs.leer(crudo, ("nombre",)):
            f = {"linea": linea, "usuario": d.get("usuario", "").lower(), "nombre": d.get("nombre", ""), "grupo": d.get("grupo", ""), "categoria": "", "rol": "", "secundarios": [], "error": "", "ya": False, "de": ""}
            res.append(f)
            try:
                c = next((c["id"] for c in cats if csvs.llano(d["categoria"]) in (c["id"], csvs.llano(c["nombre"]))), None) if d.get("categoria") else defecto or yo["categoria"]
                f["categoria"] = self.categoria(yo, c)["id"]
                f["rol"] = self.rol_permitido(yo, self._rol_csv(d.get("rol") or "alumno"))
                if f["rol"] == "admin":
                    raise Problema("Las cuentas de administración se crean una a una.")
                f["nombre"], f["grupo"] = texto(f["nombre"], "el nombre"), self.grupo(f["categoria"], f["grupo"])
                f["grupo"], *f["secundarios"] = [nuevos.setdefault((f["categoria"], csvs.llano(g)), g) if g not in self.nombres_de_grupo(f["categoria"]) else g
                                                 for g in (f["grupo"], *self._grupos_csv(f["categoria"], d.get("secundarios", "")))]
                if f["usuario"]:
                    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", f["usuario"]):
                        raise Problema("El usuario solo admite letras sin tilde, números, punto, guion y guion bajo (2 a 32).")
                    if f["usuario"] in vistos:
                        raise Problema("Ese usuario está repetido en el archivo.")
                    if ya := self.a.uno("SELECT * FROM personas WHERE usuario=?", f["usuario"]):
                        if ya["categoria"] != f["categoria"] or not permisos.alcanza(self.a, yo, ya["id"]):
                            raise Problema("Ese usuario ya es de otra cuenta. Escribe otro o déjalo vacío.")
                        f["ya"], f["de"] = True, ya["nombre"] if csvs.llano(ya["nombre"]) != csvs.llano(f["nombre"]) else ""      # puede ser otra persona: que se vea
                elif ya := self.s.en_el_grupo(f["nombre"], f["grupo"], f["categoria"]):
                    f["usuario"], f["ya"] = ya["usuario"], True
                else:
                    base, n = self.s.usuario_para(f["nombre"]), 1
                    f["usuario"] = base
                    while f["usuario"] in vistos or self.a.uno("SELECT 1 FROM personas WHERE usuario=?", f["usuario"]):
                        n += 1
                        f["usuario"] = f"{base}.{n}"
                vistos.add(f["usuario"])
                if not f["ya"]:
                    c, g = f["categoria"], f["grupo"]
                    suma[c, g], suma[c] = suma.get((c, g), 0) + 1, suma.get(c, 0) + 1
                    self.cuotas.personas(c, g, suma[c, g], solo_grupo=True)
                    self.cuotas.personas(c, "", suma[c])
                    if api:
                        self.w.sin_mando(f["rol"])
            except Problema as err:
                f["error"] = str(err)
        return res

    async def csv_altas(self, r):
        """Altas desde un CSV: texto, categoria, crear (sin él, solo revisa)."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        filas = self.revisar_altas(yo, d.get("texto"), d.get("categoria") or None, r[self.w.API])
        if d.get("crear") is not True:
            return web.json_response({"filas": filas, "ignoradas": csvs.ignoradas(d["texto"])})
        creadas, fallos = [], [{"linea": f["linea"], "error": f["error"]} for f in filas if f["error"]]
        for f in filas:
            if f["error"] or f["ya"]:
                continue
            try:
                for x in self.p.partes:
                    x.antes_de_crear(yo, "persona", {k: f[k] for k in ("usuario", "nombre", "grupo", "rol", "categoria")})
                pid, temporal = await self.p.con_cifrado(self.a.crear_persona, f["usuario"], f["nombre"], f["grupo"], f["rol"], None, f["categoria"])
                self.poner_grupos("secundarios", pid, f["categoria"], f["secundarios"], menos=f["grupo"])
                creadas.append({"nombre": f["nombre"], "usuario": f["usuario"], "grupo": f["grupo"], "clave": temporal})
            except Problema as err:
                fallos.append({"linea": f["linea"], "error": str(err)})
        if creadas:
            self.p.anotar(r, f"Crea {cuotas.plural(len(creadas), 'cuenta', 'cuentas')} con un CSV")
        return web.json_response({"creadas": creadas, "ya": sum(f["ya"] and not f["error"] for f in filas), "fallos": fallos}, status=201)

    def revisar_cambios(self, yo, crudo, api=False):
        res, vistos = [], set()
        for linea, d in csvs.leer(crudo, ("usuario",)):
            f = {"linea": linea, "usuario": d.get("usuario", "").lower(), "nombre": d.get("nombre", ""), "cambios": [], "pone": {}, "error": ""}
            res.append(f)
            try:
                p = self.a.uno("SELECT p.*, c.nombre categoria_nombre FROM personas p JOIN categorias c ON c.id=p.categoria WHERE usuario=?", f["usuario"])
                if not p or not permisos.alcanza(self.a, yo, p["id"]):
                    raise Problema("Esa cuenta no existe.")
                f["nombre"] = f["nombre"] or p["nombre"]
                if p["id"] in vistos:
                    raise Problema("Está repetida en el archivo.")
                vistos.add(p["id"])
                pone, c = {}, p["categoria"]
                if d.get("categoria") and csvs.llano(d["categoria"]) not in (c, csvs.llano(p["categoria_nombre"])):
                    raise Problema("La categoría no se cambia con un CSV: edita la cuenta.")
                if d.get("nombre"):
                    pone["nombre"] = texto(d["nombre"], "el nombre")
                if d.get("grupo"):
                    pone["grupo"] = self.grupo(c, d["grupo"])
                if d.get("rol"):
                    pone["rol"] = self._rol_csv(d["rol"])
                    if pone["rol"] == "admin" and p["rol"] != "admin":
                        raise Problema("El tipo administración se da editando la cuenta.")
                if d.get("activa"):
                    v = csvs.llano(d["activa"])
                    if v not in csvs.SI + csvs.NO:
                        raise Problema("En «activa» escribe sí o no.")
                    pone["activa"] = v in csvs.SI
                if d.get("secundarios"):
                    pone["secundarios"] = sorted(set(self._grupos_csv(c, d["secundarios"])))
                antes = {**p, "activa": bool(p["activa"]), "secundarios": [x["grupo"] for x in self.a.todos("SELECT grupo FROM secundarios WHERE persona=? ORDER BY grupo", p["id"])]}
                f["pone"] = {k: v for k, v in pone.items() if v != antes[k]}
                f["cambios"] = [[k, antes[k], v] for k, v in f["pone"].items()]
                if f["cambios"]:
                    if not permisos.manda_sobre(self.a, yo, p):
                        raise Problema("Es tu propia cuenta." if p["id"] == yo["id"] else "No puedes cambiar esta cuenta.")
                    if "rol" in f["pone"]:
                        self.rol_permitido(yo, pone["rol"])
                        if api:
                            self.w.sin_mando(pone["rol"])
            except Problema as err:
                f["error"] = str(err)
        return res

    async def csv_cambios(self, r):
        """Cambios desde un CSV: texto, aplicar (sin él, solo revisa)."""
        d, yo = await self.w.cuerpo(r), self.yo(r)
        filas = self.revisar_cambios(yo, d.get("texto"), r[self.w.API])
        if d.get("aplicar") is not True:
            return web.json_response({"filas": [{k: v for k, v in f.items() if k != "pone"} for f in filas], "ignoradas": csvs.ignoradas(d["texto"])})
        hechos, fallos = 0, [{"linea": f["linea"], "error": f["error"]} for f in filas if f["error"]]
        for f in filas:
            if f["pone"] and not f["error"]:
                try:
                    self.cambiar(yo, self.a.uno("SELECT * FROM personas WHERE usuario=?", f["usuario"]), f["pone"], r[self.w.API])
                    hechos += 1
                except Problema as err:
                    fallos.append({"linea": f["linea"], "error": str(err)})
        if hechos:
            self.p.anotar(r, f"Actualiza {cuotas.plural(hechos, 'cuenta', 'cuentas')} con un CSV")
        return web.json_response({"hechos": hechos, "fallos": fallos})

    # Cuotas
    def ambito(self, yo, ambito, clave):
        """Comprueba el permiso y devuelve (clave, de quién hereda, datos de esa persona o grupo)."""
        clave = clave if isinstance(clave, str) else str(clave)
        if ambito == "persona":
            p = self.a.uno("SELECT * FROM personas WHERE id=?", int(clave) if clave.isdecimal() and len(clave) < 13 else 0)
            if not p or not permisos.manda_sobre(self.a, yo, p):
                raise Problema("Esa cuenta no existe.", 404)
            if p["rol"] == "admin":
                raise Problema("Las cuentas de administración no tienen cuota.", 409)
            return str(p["id"]), self.cuotas.cadena(p)[1:], p
        if ambito == "grupo":
            c, _, g = clave.partition("/")
            c, g = self.grupo_mio(yo, {"categoria": c, "nombre": g})
            return clave, [("categoria", c)], {"categoria": c, "grupo": g}
        if yo["rol"] != "admin":
            raise Problema("No tienes permiso.", 403)
        if ambito == "categoria":
            return self.categoria(yo, clave)["id"], [], {"categoria": clave, "grupo": ""}
        if ambito == "rol" and clave in permisos.ROLES[:-1]:
            return clave, [], None
        raise Problema("Revisa la cuota.")

    async def cuota_ver(self, r):
        """Cuota de alguien o de un grupo. En la dirección: ambito y clave."""
        ambito = r.query.get("ambito")
        clave, cadena, x = self.ambito(self.yo(r), ambito, r.query.get("clave", ""))
        res = {"cuota": self.cuotas.leer(ambito, clave), "heredada": self.cuotas.heredada(cadena)}
        if ambito == "persona":
            res["uso"] = self.cuotas.uso(x)
        elif ambito != "rol":
            res["limite"], res["uso"] = self.cuotas.leer("limite-" + ambito, clave), self.cuotas.uso_conjunto(ambito, x["categoria"], x["grupo"])
        return web.json_response(res)

    async def cuota_poner(self, r):
        """Cambia una cuota: ambito (persona, grupo, categoria o rol), clave, cuota, limite."""
        d = await self.w.cuerpo(r)
        ambito = d.get("ambito")
        clave, _, x = self.ambito(self.yo(r), ambito, d.get("clave", ""))
        if "limite" in d and ambito not in ("grupo", "categoria"):
            raise Problema("Revisa la cuota.")
        with self.junto():
            self.cuotas.guardar(ambito, clave, d.get("cuota"))
            if "limite" in d:
                self.cuotas.guardar(ambito, clave, d["limite"], limites=True)
        de = {"persona": x and x.get("usuario"), "grupo": f"«{x and x.get('grupo')}»", "categoria": f"la categoría {clave}", "rol": f"todo el tipo {clave}"}[ambito]
        self.p.anotar(r, f"Cambia la cuota de {de}")
        return web.json_response({"ok": True})

    async def cuota_mia(self, r):
        """Tu cuota y lo que llevas usado."""
        p = self.yo(r)
        return web.json_response({"cuota": {k: v for k, (v, _) in self.cuotas.de(p).items()}, "uso": self.cuotas.uso(p), "aparte": self.cuotas.aparte(self.cuotas.de(p)), "conservar": self.historial.conservar(),
                                  "secundarios": [x["grupo"] for x in self.a.todos("SELECT grupo FROM secundarios WHERE persona=? ORDER BY grupo", p["id"])]})

    # Actividad
    async def registro(self, r):
        """Quién ha hecho qué. Con csv=1, en CSV."""
        yo = self.yo(r)
        if r.query.get("csv"):
            return self.csv("actividad", ("cuando", "quien", "que", "clave_de_api"), ((historial.fecha(x["cuando"]), x["quien"], x["que"], x["llave"] or "") for x in self.historial.acciones(yo, r.query, 20000)))
        return web.json_response({"filas": self.historial.acciones(yo, r.query), "verbos": self.historial.verbos(yo), "conservar": self.historial.conservar()})

    async def entradas(self, r):
        """Entradas y salidas. Con csv=1, en CSV."""
        yo = self.yo(r)
        if r.query.get("csv"):
            return self.csv("entradas", ("usuario", "nombre", "grupo", "categoria", "entra", "sale", "direccion", "administracion_viendo_como"),
                            ((x["usuario"], x["nombre"], x["grupo"], x["categoria"], historial.fecha(x["desde"]), historial.fecha(x["hasta"]), x["direccion"], x["suplente"])
                             for x in self.historial.entradas(yo, r.query, 20000)))
        return web.json_response({"filas": self.historial.entradas(yo, r.query), "conservar": self.historial.conservar()})

    async def uso(self, r):
        """Horas de uso. En la dirección: desde, hasta, por, grupo y csv."""
        q, por = r.query, r.query.get("por", "persona")
        desde, hasta = historial.fechas(q, maximo=370)
        res = await asyncio.to_thread(self.historial.uso, self.yo(r), desde, hasta, por, q.get("grupo") or None)
        if q.get("csv"):
            return self.csv("uso", (por, "detalle", "horas", "arranques", "personas", "ultimo_uso"),
                            ((x["nombre"], x["detalle"], f"{x['segundos'] / 3600:.2f}".replace(".", ","), x["veces"], x["personas"], historial.fecha(x["ultimo"])) for x in res["filas"]))
        return web.json_response({**res, "conservar": self.historial.conservar()})

    async def conservar(self, r):
        """Días que se guarda cada historial: acciones, entradas, uso."""
        d = await self.w.cuerpo(r)
        self.historial.poner_conservar(d)
        self.p.anotar(r, f"Conserva las acciones {d['acciones']} días, las entradas {d['entradas']} y el uso {d['uso']}")
        return web.json_response({"ok": True})

    # Ver como otra persona
    def galleta(self, r, ficha, dura):
        self.a.hacer("UPDATE sesiones SET caduca=? WHERE huella=?", time.time() + dura, historial.huella(ficha))
        self.a.hacer("UPDATE accesos SET direccion=? WHERE huella=?", self.p.direccion(r)[:64], historial.huella(ficha))
        res = web.json_response({"ok": True, "marca": self.w.marca(ficha)})
        res.set_cookie(self.w.GALLETA, ficha, max_age=int(dura), httponly=True, samesite="Strict", path="/", secure=self.w.segura(r))
        return res

    async def ver_como(self, r):
        """Ve el portal como otra persona (navegador)."""
        p, yo = self.p.otra(r), self.yo(r)
        if r[self.w.API]:
            raise Problema("Esto solo se puede hacer desde el portal, no con una clave de API.", 403)
        if p["rol"] == "admin":
            raise Problema("No se puede ver el portal como otra cuenta de administración.", 403)
        if not p["activa"]:
            raise Problema("Esa cuenta está desactivada.", 409)
        ficha = self.a.abrir_sesion(p["id"])
        self.a.hacer("INSERT INTO suplencias VALUES(?,?,?)", historial.huella(ficha), yo["id"], historial.huella(self.w.ficha_de(r)))
        self.a.hacer("UPDATE accesos SET suplente=? WHERE huella=?", yo["usuario"], historial.huella(ficha))
        self.p.anotar(r, f"Ve el portal como {p['usuario']}")
        return self.galleta(r, ficha, VER_COMO)

    async def volver(self, r):
        """Deja de ver el portal como otra persona (navegador)."""
        x = self.a.uno("SELECT x.*, s.caduca, z.fin, a.rol, a.activa, a.usuario FROM suplencias x JOIN personas a ON a.id=x.admin LEFT JOIN sesiones s ON s.huella=x.volver AND s.persona=x.admin AND s.caduca>? LEFT JOIN plazos z ON z.huella=s.huella "
                       "WHERE x.huella=?", time.time(), historial.huella(self.w.ficha_de(r)))
        if not x:
            raise Problema("No estás viendo el portal como otra persona.", 409)
        self.a.anotar(x["usuario"], f"Deja de ver el portal como {self.yo(r)['usuario']}")
        self.a.hacer("DELETE FROM sesiones WHERE huella=?", x["huella"])        # y, por el disparador, la de administración: su ficha ya no la tiene nadie
        if not x["caduca"] or x["rol"] != "admin" or not x["activa"]:
            res = web.json_response({"ok": True})
            res.del_cookie(self.w.GALLETA, path="/")
            return res
        ficha, fin = self.a.abrir_sesion(x["admin"]), x["fin"] or x["caduca"]
        res = self.galleta(r, ficha, fin - time.time())
        self.p.por_nombre["acceso"].estrenar(historial.huella(ficha), fin)
        return res

    def rutas(self):
        s, g, p = self.w.solo, web.get, web.post
        return [
            g("/api/categorias", s("gestor", self.categorias)), p("/api/categorias", s("admin", self.categoria_nueva)), p(CID, s("admin", self.categoria_editar)),
            g(CID + "/arrastre", s("admin", self.categoria_arrastre)), p(CID + "/borrar", s("admin", self.categoria_borrar)),
            g(CID + "/politica", s("gestor", self.politica_ver)), p(CID + "/politica", s("gestor", self.politica_poner)),
            g(CID + "/politica/{rol}", s("gestor", self.politica_ver)), p(CID + "/politica/{rol}", s("gestor", self.politica_poner)),
            g("/api/grupos", s("gestor", self.grupos)), p("/api/grupos", s("gestor", self.grupo_nuevo)), p("/api/grupos/editar", s("gestor", self.grupo_editar)),
            p("/api/grupos/docentes", s("gestor", self.grupo_docentes)), p("/api/grupos/mover", s("gestor", self.grupo_mover)),
            p("/api/grupos/vaciar", s("gestor", self.grupo_vaciar)), p("/api/grupos/borrar", s("gestor", self.grupo_vaciar)),
            g("/api/personas", s("docente", self.cuentas)), p("/api/personas/bloque", s("docente", self.bloque)), p("/api/personas/claves", s("docente", self.w.en_persona(self.claves_pedir))), g("/api/personas/csv", s("gestor", self.csv_bajar)),
            p("/api/personas/csv", s("gestor", self.csv_altas)), p("/api/personas/csv/cambios", s("gestor", self.csv_cambios)),
            p(PID, s("gestor", self.persona_editar)), p(PID + "/borrar", s("gestor", self.persona_borrar)), g(PID + "/borrar", s("gestor", self.persona_suyo)), p(PID + "/sesiones", s("docente", self.persona_sesiones)),
            p(PID + "/ver-como", s("admin", self.ver_como)), p("/api/volver", s("alumno", self.volver)),
            g("/api/cuotas", s("gestor", self.cuota_ver)), p("/api/cuotas", s("gestor", self.cuota_poner)), g("/api/cuota", s("alumno", self.cuota_mia)),
            g("/api/registro", s("gestor", self.registro)), g("/api/entradas", s("gestor", self.entradas)), g("/api/uso", s("docente", self.uso)),
            p("/api/conservacion", s("admin", self.conservar))]
