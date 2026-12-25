"""Moodle y otras aulas virtuales con LTI 1.3: entrada, elegir contenido y notas de vuelta. El protocolo está en vdi/lti.py y lo que pide el plugin de Moodle, en vdi/moodle_plugin.py.
La identidad es siempre plataforma + identificador fijo («sub»), nunca el correo ni el nombre. Nadie entra por aquí como gestión o administración.

Otras partes ofrecen lo suyo con enlazables, abrir_enlace y desde_moodle (vdi/partes/__init__.py) y mandan notas ya publicadas con p.por_nombre["moodle"].publicar_nota(…)."""
import asyncio, contextlib, hashlib, hmac, html, json, logging, secrets, sqlite3, time, unicodedata, urllib.parse
from aiohttp import web
from .. import lti, permisos
from ..acceso_cuentas import huella
from ..almacen import EXTERNA, Problema, texto
from ..externos import en_casa
from ..hardware import SIN
from ..moodle_plugin import Plugin
from ..servicio import CPUS, RAMS
from ..web import CABECERAS, CAMBIA, ENTRA, PERSONA, cuerpo, en_persona, segura, solo
from . import Parte
from .acceso import autoridad, corto, salta

log = logging.getLogger("vdi")
MAXIMO, ALTA = 10, "vdi_lti_alta"
DE_MOODLE = {"entrada": "/mod/lti/auth.php", "permisos": "/mod/lti/token.php", "claves_url": "/mod/lti/certs.php"}
TARDE = "Ha pasado demasiado tiempo, o esta página ya se había usado. Vuelve a abrir la actividad desde tu aula virtual."


class Fallo(Exception):
    """No se puede abrir lo enlazado, pero la persona sí entra. El texto de cada motivo está en web/partes/moodle.js."""


class Modulo(Plugin, Parte):
    esquema = """
CREATE TABLE IF NOT EXISTS lti_plataformas(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, activa INTEGER NOT NULL, emisor TEXT NOT NULL, cliente TEXT NOT NULL, ajustes TEXT NOT NULL,
  categoria TEXT NOT NULL, docentes INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, conexion TEXT UNIQUE, UNIQUE(emisor,cliente));
CREATE TABLE IF NOT EXISTS lti_identidades(plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, sub TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  creada INTEGER NOT NULL, rol_dado INTEGER NOT NULL DEFAULT 0, baja INTEGER NOT NULL DEFAULT 0, cuando REAL NOT NULL, visto REAL, PRIMARY KEY(plataforma,sub), UNIQUE(plataforma,persona));
CREATE TABLE IF NOT EXISTS lti_cursos(id INTEGER PRIMARY KEY, plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, contexto TEXT NOT NULL, nombre TEXT NOT NULL, grupo TEXT NOT NULL,
  lista TEXT, mirado REAL NOT NULL DEFAULT 0, fallo TEXT NOT NULL DEFAULT '', UNIQUE(plataforma,contexto));
CREATE TABLE IF NOT EXISTS lti_miembros(curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, rol TEXT NOT NULL, PRIMARY KEY(curso,persona));
CREATE TABLE IF NOT EXISTS lti_puestos(plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  tabla TEXT NOT NULL, grupo TEXT NOT NULL, PRIMARY KEY(plataforma,persona,tabla,grupo));
CREATE TABLE IF NOT EXISTS lti_recursos(id TEXT PRIMARY KEY, curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, tipo TEXT NOT NULL, objeto TEXT NOT NULL, titulo TEXT NOT NULL,
  datos TEXT NOT NULL DEFAULT '{}', autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS lti_actividades(id INTEGER PRIMARY KEY, curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, enlace TEXT NOT NULL, titulo TEXT NOT NULL,
  recurso TEXT REFERENCES lti_recursos(id) ON DELETE SET NULL, columna TEXT, visto REAL NOT NULL, UNIQUE(curso,enlace));
CREATE TABLE IF NOT EXISTS lti_notas(actividad INTEGER NOT NULL REFERENCES lti_actividades(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  nota REAL, comentario TEXT NOT NULL DEFAULT '', pub_nota REAL, pub_maximo REAL, pub_comentario TEXT, sello INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL DEFAULT '',
  intentos INTEGER NOT NULL DEFAULT 0, proxima REAL NOT NULL DEFAULT 0, enviada REAL, error TEXT NOT NULL DEFAULT '', autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, PRIMARY KEY(actividad,persona));
CREATE INDEX IF NOT EXISTS lti_cola ON lti_notas(estado, proxima);
CREATE TABLE IF NOT EXISTS lti_entregas(peticion TEXT NOT NULL, plataforma TEXT NOT NULL, pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id) ON DELETE CASCADE, persona INTEGER NOT NULL,
  sitio TEXT NOT NULL, creada REAL NOT NULL, soltada INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(plataforma,peticion));
CREATE TABLE IF NOT EXISTS lti_usados(clave TEXT PRIMARY KEY, caduca REAL NOT NULL);
"""
    cada = 10

    def __init__(self, portal):
        super().__init__(portal)
        self.vivas, self._firma, self.mandando, self.envios = {}, None, asyncio.Lock(), set()

    acceso = property(lambda self: self.p.por_nombre["acceso"])
    clase = property(lambda self: self.p.por_nombre["clase"])
    practicas = property(lambda self: self.p.por_nombre["practicas"])
    entregas = property(lambda self: self.p.por_nombre["entregas"])

    def rutas(self):
        n, d, a = (lambda f: solo("alumno", f)), (lambda f: solo("docente", f)), (lambda f: solo("admin", f))
        g, p, b, x, num = web.get, web.post, web.delete, "/api/lti/", r"/{i:\d{1,12}}"
        return [
            g(x + "entrar", self.entrar), p(x + "entrar", self.entrar), p(x + "vuelta", self.vuelta), g(x + "fin", self.fin), g(x + "claves", self.claves), p(x + "hueco/{que}", self.hueco), p("/api/moodle/v1/{que}", self.plugin), g("/moodle/entrar", self.pase_llega), p("/api/moodle/pase/ver", self.pase_ver), p("/api/moodle/pase", self.pase_usar),
            g(x + "alta", self.alta_ver), p(x + "alta", self.alta), p(x + "enlazar", n(en_persona(self.enlazar))),
            g(x + "actividades", d(self.actividades)), g(x + "actividades" + num, d(self.actividad)), p(x + "actividades" + num + "/notas", d(self.poner_notas)), p(x + "actividades" + num + "/reintentar", d(self.reintentar)),
            p(x + "cursos" + num + "/revisar", d(self.curso_revisar)), p(x + "cursos" + num, a(self.curso_grupo)),
            g(x + "plataformas", a(self.plataformas)), p(x + "plataformas", a(en_persona(self.plataforma_guardar))), p(x + "plataformas/{plat}", a(en_persona(self.plataforma_guardar))), b(x + "plataformas/{plat}", a(en_persona(self.plataforma_borrar))),
            p(x + "plataformas/{plat}/probar", a(en_persona(self.plataforma_probar))), p(x + "plataformas/{plat}/plugin", a(en_persona(self.plugin_conectar))), b(x + "plataformas/{plat}/plugin", a(en_persona(self.plugin_quitar))), b(x + "plataformas/{plat}/cuentas" + num, a(en_persona(self.soltar)))]

    # Plataformas
    @property
    def firma(self):
        if not self._firma:
            if not self.acceso.secretos.leer("lti"):
                self.acceso.secretos.poner("lti", lti.par())
            self._firma = lti.Firma(self.acceso.secretos.leer("lti"))
        return self._firma

    def plataforma(self, i, activa=True):
        v = self.a.uno("SELECT * FROM lti_plataformas WHERE id=? AND (activa OR ?)", i, int(not activa))
        return v and {**v, "ajustes": json.loads(v["ajustes"])}

    def cliente(self, v):
        """El objeto que habla con la plataforma. Se conserva porque recuerda sus claves y sus permisos."""
        if v["id"] not in self.vivas:
            self.vivas[v["id"]] = lti.Plataforma({**v["ajustes"], "emisor": v["emisor"], "cliente": v["cliente"]}, self.firma)
        return self.vivas[v["id"]]

    def _seguro(self):
        """LTI exige HTTPS. Sin cifrar solo se admite este mismo equipo, para pruebas."""
        u = urllib.parse.urlsplit(self.acceso._dir("/"))
        if u.scheme != "https" and not en_casa(u.hostname):
            raise Problema("Moodle y Pupitre se pasan identidades por el navegador, así que Pupitre debe ir cifrado (https). Actívalo en el servidor con VDI_TLS=propio, como explica el LEEME, y cambia la dirección del portal en «Acceso».", 409)

    async def claves(self, r):
        """Clave pública con la que firma Pupitre"""
        return web.json_response({"keys": [self.firma.jwk]})

    async def plataformas(self, r):
        """Aulas virtuales conectadas y datos que hay que copiar en ellas"""
        base, l = self.a.ajuste("direccion") or "", []
        for v in self.a.todos("SELECT * FROM lti_plataformas ORDER BY creado"):
            aj = json.loads(v["ajustes"])
            l.append({**{k: v[k] for k in ("id", "nombre", "emisor", "cliente", "categoria", "conexion")}, "activa": bool(v["activa"]), "docentes": bool(v["docentes"]), **{k: aj[k] for k in ("despliegue", "entrada", "permisos", "claves_url", "ca")}, "pegadas": len(aj["claves"]),
                      "cuentas": self.a.todos("SELECT p.id, p.nombre, p.usuario, p.rol, i.visto, i.creada, i.baja FROM lti_identidades i JOIN personas p ON p.id=i.persona WHERE i.plataforma=? ORDER BY p.nombre", v["id"]),
                      "cursos": self.a.todos("SELECT c.id, c.nombre, c.grupo, c.mirado, c.fallo, c.lista IS NOT NULL lista, (SELECT COUNT(*) FROM lti_miembros WHERE curso=c.id) personas FROM lti_cursos c WHERE c.plataforma=? ORDER BY c.nombre", v["id"])})
        u = urllib.parse.urlsplit(base)
        copiar = base and {"herramienta": base + "/", "inicio": base + "/api/lti/entrar", "vuelta": base + "/api/lti/vuelta", "claves": base + "/api/lti/claves", "publica": self.firma.publica.strip()}
        return web.json_response({"plataformas": l, "copiar": copiar or None, "cifrada": u.scheme == "https", "local": bool(base) and en_casa(u.hostname)})

    async def plataforma_guardar(self, r):
        """Conecta o cambia un aula virtual: nombre, activa, emisor, cliente, despliegue, entrada, permisos, claves_url, claves, ca, categoria, docentes"""
        d, i = await cuerpo(r), r.match_info.get("plat")
        v = self.plataforma(i, False) if i else None
        if i and not v:
            raise Problema("Esa conexión no existe.", 404)
        self._seguro()
        emisor = corto(d, "emisor", "el ID de plataforma", 500, vacio=False)
        if not any(d.get(k) for k in DE_MOODLE):
            emisor = emisor.rstrip("/")         # así lo escribe Moodle, aunque al copiarlo del navegador lleve una barra
        lti.destino(emisor, "El ID de plataforma")
        aj = {"despliegue": corto(d, "despliegue", "el ID de despliegue", 255, vacio=False), "ca": autoridad(d)}
        for k, que in (("entrada", "La dirección de autenticación"), ("permisos", "La dirección de los permisos"), ("claves_url", "La dirección de las claves")):
            aj[k] = lti.destino(corto(d, k, que.lower(), 1000) or emisor + DE_MOODLE[k], que)
        aj["claves"] = lti.claves_pegadas(d["claves"]) if d.get("claves") else [] if d.get("quitar_claves") is True or not v else v["ajustes"]["claves"]
        cliente, nombre, cat, docentes = corto(d, "cliente", "el ID de cliente", 255, vacio=False), texto(d.get("nombre"), "el nombre", 40), d.get("categoria") or "general", d.get("docentes") is True
        if not isinstance(cat, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat):
            raise Problema("Revisa la categoría.")
        if v and (emisor, cat) != (v["emisor"], v["categoria"]) and self.a.uno("SELECT 1 FROM lti_identidades WHERE plataforma=?", i):
            raise Problema("Ya hay cuentas de esta conexión: no se puede cambiar de aula virtual ni de categoría. Crea otra conexión.", 409)       # el mismo número sería otra persona
        i = i or secrets.token_hex(5)
        try:
            self.a.hacer("INSERT INTO lti_plataformas(id,nombre,activa,emisor,cliente,ajustes,categoria,docentes,creado) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre, activa=excluded.activa, emisor=excluded.emisor, cliente=excluded.cliente, ajustes=excluded.ajustes, categoria=excluded.categoria, docentes=excluded.docentes",
                         i, nombre, int(d.get("activa") is not False), emisor, cliente, json.dumps(aj), cat, int(docentes), time.time())
        except sqlite3.IntegrityError:
            raise Problema("Ya hay una conexión con ese ID de plataforma y ese ID de cliente.", 409)
        self.vivas.pop(i, None)
        self.p.anotar(r, f"{'Cambia' if v else 'Añade'} la conexión con «{nombre}» ({'docentes y alumnado' if docentes else 'solo alumnado'})")
        return web.json_response({"id": i}, status=200 if v else 201)

    def _la(self, r):
        v = self.plataforma(r.match_info["plat"], False)
        if not v:
            raise Problema("Esa conexión no existe.", 404)
        return v

    async def plataforma_borrar(self, r):
        """Quita un aula virtual y los grupos y papeles que dio. Las cuentas y los escritorios se quedan"""
        v = self._la(r)
        with self.acceso.transaccion():
            for q in self.a.todos("SELECT persona id FROM lti_identidades WHERE plataforma=?", v["id"]):
                self._fuera(v["id"], q)
            self.a.hacer("DELETE FROM lti_plataformas WHERE id=?", v["id"])
        self._sin_plugin(v["id"])
        self.vivas.pop(v["id"], None)
        self.p.anotar(r, f"Quita la conexión con «{v['nombre']}»")
        return web.json_response({"ok": True})

    async def plataforma_probar(self, r):
        """Comprueba las claves del aula virtual y que acepta la firma de Pupitre"""
        v, res = self._la(r), []
        self.vivas.pop(v["id"], None)
        c = self.cliente(v)

        async def prueba(que, f, bien):
            try:
                await f
                res.append({"que": que, "bien": True, "texto": bien})
            except (Problema, lti.Despues) as err:
                t = str(err)
                res.append({"que": que, "bien": False, "texto": t[:1].upper() + t[1:].rstrip(".") + "."})
        if not c.c["claves"]:
            await prueba("Claves del aula virtual", c._json("GET", c.c["claves_url"]), "Pupitre puede leerlas.")
        await prueba("Notas", c.permiso(lti.PONER_NOTAS), "El aula virtual acepta la firma de Pupitre y le deja enviar notas.")
        await prueba("Lista del curso", c.permiso(lti.VER_LISTA), "Pupitre puede ver quién sigue en cada curso.")
        return web.json_response(res)

    async def soltar(self, r):
        """Separa una cuenta de su identidad en el aula virtual"""
        v = self._la(r)
        q = self.a.uno("SELECT p.* FROM lti_identidades i JOIN personas p ON p.id=i.persona WHERE i.plataforma=? AND i.persona=?", v["id"], int(r.match_info["i"]))
        if not q:
            raise Problema("Esa cuenta no está unida.", 404)
        with self.acceso.transaccion():
            self._fuera(v["id"], q)
        self.p.anotar(r, f"Separa {q['usuario']} de «{v['nombre']}»")
        return web.json_response({"ok": True})

    # Páginas que ve el navegador fuera del portal
    def _pagina(self, titulo, parrafo, v=None, ficha=None, enlace=None, codigo=200):
        """Página suelta, sin sesión. Con v, se deja ver dentro de esa plataforma y de ninguna otra web."""
        e, csp = html.escape, CABECERAS["Content-Security-Policy"]
        guion = '<script type="module" src="/web/partes/moodle-elegir.js"></script>' if ficha else ""
        dato = f' data-ficha="{e(ficha)}"' if ficha else ""
        boton = f'<p><a class="boton" href="{e(enlace)}" target="_blank" rel="noopener noreferrer">Abrir en una pestaña nueva</a></p>' if enlace else ""
        res = web.Response(status=codigo, content_type="text/html", charset="utf-8", text=(
            '<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(titulo)} · Pupitre</title><link rel="stylesheet" href="/web/estilo.css"><link rel="stylesheet" href="/web/partes/moodle.css">{guion}</head>'
            f'<body><main class="suelta-lti" id="hueco"{dato}><h1>{e(titulo)}</h1><p>{e(parrafo)}</p>{boton}</main></body></html>'))
        if v:
            de = " ".join(sorted({f"{u.scheme}://{u.netloc}" for u in map(urllib.parse.urlsplit, (v["emisor"], v["ajustes"]["entrada"]))}))
            csp = csp.replace("frame-ancestors 'none'", "frame-ancestors " + de)
            if ficha:
                csp = csp.replace("form-action 'self'", "form-action " + de)
            res[CAMBIA] = {"Content-Security-Policy": csp, "X-Frame-Options": None}
        return res

    def _mal(self, err, v=None):
        return self._pagina("No se ha podido entrar", str(err), v, codigo=err.codigo)

    # Entrada
    async def entrar(self, r):
        """Empieza la entrada desde un aula virtual (navegador)"""
        d = await r.post() if r.method == "POST" else r.query
        d = {k: x for k in ("iss", "login_hint", "target_link_uri", "lti_message_hint", "client_id", "lti_deployment_id") if isinstance(x := d.get(k), str) and len(x) <= 4096}
        l = [v for v in self.a.todos("SELECT id, cliente FROM lti_plataformas WHERE activa=1 AND emisor=?", d.get("iss", "")) if d.get("client_id", v["cliente"]) == v["cliente"]]
        v = self.plataforma(l[0]["id"]) if len(l) == 1 else None
        if not v or not d.get("login_hint") or d.get("lti_deployment_id", v["ajustes"]["despliegue"]) != v["ajustes"]["despliegue"]:
            return self._mal(Problema("Pupitre no conoce esa aula virtual. Quien administra Pupitre tiene que conectarla en «Acceso».", 403))
        try:
            self._seguro()
            if not self._nuestra(d.get("target_link_uri")):
                raise Problema("El aula virtual pide una dirección que no es de Pupitre.", 403)
        except Problema as err:
            return self._mal(err, v)
        state, nonce, galleta = (secrets.token_urlsafe(32) for _ in range(3))
        # Este primer mensaje viene sin firmar: solo sirve para empezar. Lo que vale es lo que llegue firmado.
        self.acceso.ficha_nueva("lti_ida", {"plat": v["id"], "nonce": nonce, "galleta": hashlib.sha256(galleta.encode()).hexdigest(), "pista": d.get("lti_message_hint")}, 600, ficha=state)
        q = {"scope": "openid", "response_type": "id_token", "response_mode": "form_post", "prompt": "none", "client_id": v["cliente"], "redirect_uri": self.acceso._dir("/api/lti/vuelta"), "login_hint": d["login_hint"], "state": state, "nonce": nonce}
        if "lti_message_hint" in d:
            q["lti_message_hint"] = d["lti_message_hint"]
        url = v["ajustes"]["entrada"]
        res = salta(url + ("&" if "?" in url else "?") + urllib.parse.urlencode(q))
        res.set_cookie(self._galleta(state), galleta, max_age=600, httponly=True, samesite="Lax", path="/api/lti", secure=segura(r))
        return res
    entrar.de_fuera = True

    @staticmethod
    def _galleta(state):
        return "vdi_lti_" + huella("lti_galleta", state)[:10]       # una por entrada: abrir dos actividades a la vez no debe estropear ninguna

    def _nuestra(self, url):
        try:
            return isinstance(url, str) and lti.origen(url) == lti.origen(self.acceso._dir("/"))
        except ValueError:
            return False

    async def vuelta(self, r):
        """Mensaje firmado del aula virtual (navegador)"""
        # Llega como formulario desde otra web, así que sin galletas: se comprueba la firma y el navegador sigue a «fin», donde ya trae la suya.
        d = await r.post()
        state, ficha = d.get("state"), d.get("id_token")
        f = self.acceso.ficha_usar("lti_ida", state) if isinstance(state, str) else None
        v = f and self.plataforma(f["datos"]["plat"])
        if not v:
            return self._mal(Problema(TARDE, 403))
        try:
            if not isinstance(ficha, str):
                raise Problema("El aula virtual no te ha dejado entrar. Vuelve a abrir la actividad.", 403)
            x = await self.cliente(v).entrada(ficha, f["datos"]["nonce"])
            if not self._nuestra(x["destino"]):
                raise Problema("El aula virtual pide una dirección que no es de Pupitre.", 403)
            if x["rol"] == "docente" and not v["docentes"]:
                raise Problema("Esta conexión solo deja entrar al alumnado. Quien administra Pupitre puede permitir la entrada de docentes en «Acceso».", 403)
            if x["tipo"] == lti.ELEGIR and x["rol"] != "docente":
                raise Problema("Solo el profesorado del curso elige qué se enlaza.", 403)
        except Problema as err:
            log.warning("entrada desde «%s»: %s", v["nombre"], err)
            return self._mal(err, v)
        if x["tipo"] == lti.ELEGIR:
            return self._pagina("Elige qué abrirá esta actividad", "Cargando…", v, self.acceso.ficha_nueva("lti_hueco", {"plat": v["id"], "x": x}, 3600))
        if r.headers.get("Sec-Fetch-Dest") in ("iframe", "frame", "embed", "object"):
            # Dentro de otra página no hay sesión posible sin aflojar la galleta: se empieza otra vez en su propia pestaña.
            return self._pagina("Pupitre se abre en su propia pestaña", "Así tu sesión está protegida y el escritorio ocupa toda la pantalla. Si ves esto siempre, quien administra Moodle puede evitarlo eligiendo «Nueva ventana» en la herramienta.", v, enlace=self._otra_vez(v, x, f["datos"]["pista"]))
        return salta("/api/lti/fin?f=" + self.acceso.ficha_nueva("lti_llegada", {"plat": v["id"], "galleta": f["datos"]["galleta"], "nombre": self._galleta(state), "x": x}, 120))
    vuelta.de_fuera = True

    @staticmethod
    def _otra_vez(v, x, pista):
        """La actividad en Moodle, para que la entrada empiece de nuevo y quede atada a este navegador."""
        with contextlib.suppress(ValueError, TypeError, KeyError):
            n = int(json.loads(pista)["cmid"]) if x["moodle"] else 0
            return f"{v['emisor']}/mod/lti/launch.php?id={n}" if n > 0 else None

    async def fin(self, r):
        """Último paso de la entrada desde un aula virtual (navegador)"""
        f = self.acceso.ficha_usar("lti_llegada", r.query.get("f"))
        v = f and self.plataforma(f["datos"]["plat"])
        nombre = f["datos"]["nombre"] if f else ""
        if not v or not hmac.compare_digest(hashlib.sha256(r.cookies.get(nombre, "").encode()).hexdigest(), f["datos"]["galleta"]):
            return self._mal(Problema("Esta entrada empezó en otro navegador o ha caducado. Vuelve a abrir la actividad desde tu aula virtual.", 403))
        x = f["datos"]["x"]
        try:
            q = self._persona(v, x["sub"])
            if q:
                res = self._entra(r, v, q, x, salta)
            else:
                res = salta("/#moodle-alta")
                res.set_cookie(ALTA, self.acceso.ficha_nueva("lti_alta", {"plat": v["id"], "x": x}, 900), max_age=900, httponly=True, samesite="Strict", path="/api/lti", secure=segura(r))
        except Problema as err:
            res = self._mal(err)
        res.del_cookie(nombre, path="/api/lti")
        return res

    def _entra(self, r, v, q, x, responde):
        """Pone al día curso y papel, abre la sesión y lleva a lo enlazado."""
        with self.acceso.transaccion():
            act = self._apuntar(v, q, x)
        q = self.a.uno("SELECT * FROM personas WHERE id=?", q["id"])
        if self.p.bloqueo(q):
            raise Problema(self.p.bloqueo(q), 503)
        try:
            donde = self._abrir(q, act, x["rol"])
        except Fallo as err:
            donde = "/#moodle-fallo/" + str(err)
        self.a.anotar(q["usuario"], f"Entra desde «{v['nombre']}»")
        r[ENTRA] = {"proveedor": "moodle:" + str(v["id"])}
        return self.p.con_sesion(r, q["id"], responde(donde))

    # Cuentas
    def _persona(self, v, sub):
        """La cuenta unida a esa identidad, si puede entrar por aquí. None si todavía no hay ninguna."""
        q = self.a.uno("SELECT p.*, i.baja FROM lti_identidades i JOIN personas p ON p.id=i.persona WHERE i.plataforma=? AND i.sub=?", v["id"], sub)
        if q:
            self._admite(v, q)
            if not q["activa"] and not q["baja"]:
                raise Problema("Tu cuenta de Pupitre está desactivada. Habla con tu docente.", 403)
        return q

    @staticmethod
    def _admite(v, q):
        """El techo de la conexión. Se mira en cada entrada: a una cuenta unida pueden haberla ascendido después."""
        if permisos.al_menos(q, "gestor"):
            raise Problema("Las cuentas de gestión y de administración no entran desde un aula virtual. Entra en Pupitre con tu contraseña.", 403)
        if q["rol"] == "docente" and not v["docentes"]:
            raise Problema("Esta conexión solo deja entrar al alumnado.", 403)
        if q["categoria"] != v["categoria"]:
            raise Problema("Tu cuenta de Pupitre es de otra categoría y no puede entrar por esta conexión.", 403)

    async def _crear(self, v, x, nombre=""):
        nombre = x["nombre"] or nombre or f"Persona {hashlib.sha256((v['id'] + x['sub']).encode()).hexdigest()[:5]}"
        jefe = self.a.uno("SELECT * FROM personas WHERE rol='admin' ORDER BY id LIMIT 1")
        for y in self.p.partes:
            y.antes_de_crear(jefe, "persona", {"rol": x["rol"], "grupo": "", "categoria": v["categoria"], "nombre": nombre, "usuario": ""})

        def nueva():
            with self.acceso.transaccion():
                if q := self._persona(v, x["sub"]):             # dos primeras entradas a la vez
                    return q["id"]
                pid, _ = self.a.crear_persona(self.s.usuario_para(nombre), nombre, "", x["rol"], None, v["categoria"], EXTERNA)
                self.a.hacer("INSERT INTO lti_identidades(plataforma,sub,persona,creada,rol_dado,cuando) VALUES(?,?,?,1,?,?)", v["id"], x["sub"], pid, int(x["rol"] == "docente"), time.time())
                return pid
        q = self.a.uno("SELECT * FROM personas WHERE id=?", await asyncio.to_thread(nueva))
        self.a.anotar(q["usuario"], f"Cuenta creada al entrar desde «{v['nombre']}» ({x['rol']})")
        return q

    def _pendiente(self, r, usar=False):
        f = (self.acceso.ficha_usar if usar else self.acceso.ficha_ver)("lti_alta", r.cookies.get(ALTA))
        v = f and self.plataforma(f["datos"]["plat"])
        if not v and r.method == "POST":
            raise Problema(TARDE, 403)
        return (v, f["datos"]["x"]) if v else (None, None)

    async def alta_ver(self, r):
        """Quién viene de un aula virtual y aún no tiene cuenta (navegador)"""
        v, x = self._pendiente(r)
        return web.json_response(v and {"plataforma": v["nombre"], "nombre": x["nombre"], "rol": x["rol"], "curso": x["curso"]["nombre"]})

    async def alta(self, r):
        """Crea la cuenta de quien viene de un aula virtual por primera vez (navegador)"""
        nombre = texto((await cuerpo(r)).get("nombre") or "", "tu nombre", 60, vacio=True)
        v, x = self._pendiente(r, True)
        return self._hecha(self._entra(r, v, await self._crear(v, x, nombre), x, lambda donde: web.json_response({"ir": donde})))

    @staticmethod
    def _hecha(res):
        res.del_cookie(ALTA, path="/api/lti")
        return res

    async def enlazar(self, r):
        """Une la cuenta con la que has entrado con tu identidad del aula virtual: clave (tu contraseña)"""
        d, q = await cuerpo(r), r[PERSONA]
        self._admite(self._pendiente(r)[0], q)
        await self.acceso.demostrar(r, d)       # en un equipo de aula, la sesión abierta puede ser de otra persona
        v, x = self._pendiente(r, True)
        try:
            self.a.hacer("INSERT INTO lti_identidades(plataforma,sub,persona,creada,cuando) VALUES(?,?,?,0,?)", v["id"], x["sub"], q["id"], time.time())
        except sqlite3.IntegrityError:
            raise Problema("Tu cuenta ya está unida a otra persona de esa aula virtual. Pide a administración que la separe.", 409)
        self.p.anotar(r, f"Une su cuenta con «{v['nombre']}»")
        return self._hecha(self._entra(r, v, q, x, lambda donde: web.json_response({"ir": donde})))

    # Cursos, papeles y grupos
    def _grupo_nuevo(self, categoria, nombre):
        """Un grupo que no exista. Si se reutilizara uno con el mismo nombre, bastaría llamar igual a un curso de Moodle para mandar sobre sus alumnos."""
        base = "".join(c for c in unicodedata.normalize("NFC", nombre) if c.isprintable()).strip()[:26].strip() or "Moodle"
        tras = "SELECT substr(valor,instr(valor,'/')+1) FROM {} WHERE con='grupo'"
        usados = {x["g"].casefold() for x in self.a.todos("SELECT grupo g FROM personas WHERE categoria=? UNION " + " UNION ".join([f"SELECT grupo FROM {t}" for t in ("docencia", "secundarios", "lti_cursos", "inscripciones")] + [tras.format(t) for t in ("despliegue_para", "compartido")]), categoria)}
        n, g = 1, base
        while g.casefold() in usados:
            n += 1
            g = f"{base} {n}"
        return g

    def _curso(self, v, x):
        clave, nombre = (v["id"], x["curso"]["id"]), x["curso"]["nombre"]
        c = self.a.uno("SELECT * FROM lti_cursos WHERE plataforma=? AND contexto=?", *clave)
        if not c:
            self.a.hacer("INSERT INTO lti_cursos(plataforma,contexto,nombre,grupo) VALUES(?,?,?,?)", *clave, nombre or "Curso", self._grupo_nuevo(v["categoria"], nombre))
        elif not c["grupo"]:                    # se eliminó el grupo en Pupitre, pero el curso sigue en marcha
            self.a.hacer("UPDATE lti_cursos SET grupo=? WHERE id=?", self._grupo_nuevo(v["categoria"], nombre), c["id"])
        self.a.hacer("UPDATE lti_cursos SET lista=COALESCE(?,lista), nombre=COALESCE(NULLIF(?,''),nombre) WHERE plataforma=? AND contexto=?", x["lista"], x["curso"]["titulo"], *clave)
        return self.a.uno("SELECT * FROM lti_cursos WHERE plataforma=? AND contexto=?", *clave)

    def _miembro(self, v, q, x):
        c = self._curso(v, x)
        self.a.hacer("INSERT INTO lti_miembros VALUES(?,?,?) ON CONFLICT(curso,persona) DO UPDATE SET rol=excluded.rol", c["id"], q["id"], x["rol"])
        if self.a.hacer("UPDATE lti_identidades SET baja=0 WHERE plataforma=? AND persona=? AND baja=1", v["id"], q["id"]).rowcount:
            self.a.hacer("UPDATE personas SET activa=1 WHERE id=?", q["id"])
        self.a.hacer("UPDATE lti_identidades SET visto=? WHERE plataforma=? AND persona=?", time.time(), v["id"], q["id"])
        self._colocar(v["id"], q["id"])
        return c

    def _apuntar(self, v, q, x):
        c = self._miembro(v, q, x)
        # El dato lo puede cambiar quien edita la actividad en Moodle: solo vale lo que se eligió para este mismo curso.
        rec = x["pupitre"] and self.a.uno("SELECT id FROM lti_recursos WHERE id=? AND curso=?", x["pupitre"], c["id"])
        self.a.hacer("INSERT INTO lti_actividades(curso,enlace,titulo,recurso,columna,visto) VALUES(?,?,?,?,?,?) ON CONFLICT(curso,enlace) DO UPDATE SET titulo=excluded.titulo, recurso=excluded.recurso, columna=excluded.columna, visto=excluded.visto",
                     c["id"], x["enlace"], x["titulo"] or "Actividad", rec["id"] if rec else None, x["columna"], time.time())
        return {**self.a.uno("SELECT * FROM lti_actividades WHERE curso=? AND enlace=?", c["id"], x["enlace"]), "ajeno": bool(x["pupitre"] and not rec)}

    def _colocar(self, plat, pid):
        """Rol y grupos según sus cursos. Solo se quita lo que se puso desde aquí; lo puesto a mano en Pupitre no se toca. Dentro de una transacción."""
        i, q = self.a.uno("SELECT * FROM lti_identidades WHERE plataforma=? AND persona=?", plat, pid), self.a.uno("SELECT * FROM personas WHERE id=?", pid)
        l = self.a.todos("SELECT m.rol, c.grupo FROM lti_miembros m JOIN lti_cursos c ON c.id=m.curso WHERE c.plataforma=? AND m.persona=? AND c.grupo<>'' ORDER BY c.id", plat, pid)
        lleva, va = [x["grupo"] for x in l if x["rol"] == "docente"], [x["grupo"] for x in l if x["rol"] == "alumno"]
        rol = "docente" if lleva and q["rol"] == "alumno" else "alumno" if not lleva and i["rol_dado"] and q["rol"] == "docente" else q["rol"]
        if rol != q["rol"]:
            self.a.hacer("UPDATE personas SET rol=? WHERE id=?", rol, pid)
            self.a.hacer("UPDATE lti_identidades SET rol_dado=? WHERE plataforma=? AND persona=?", int(rol == "docente"), plat, pid)
            self.a.anotar(q["usuario"], f"Pasa a {rol} por su papel en los cursos del aula virtual")
            if rol == "alumno":
                self.a.hacer("DELETE FROM docencia WHERE persona=?", pid)
        puestos = {(x["tabla"], x["grupo"]) for x in self.a.todos("SELECT tabla, grupo FROM lti_puestos WHERE plataforma=? AND persona=?", plat, pid)}
        principal = q["grupo"]
        if i["creada"] and principal not in va and (not principal or ("principal", principal) in puestos):
            principal = va[0] if va and rol == "alumno" else ""
            self.a.hacer("UPDATE personas SET grupo=? WHERE id=?", principal, pid)
        quiere = {("docencia", g) for g in lleva if rol == "docente"} | {("secundarios", g) for g in va if g != principal} | ({("principal", principal)} if i["creada"] and principal in va else set())
        for t, g in puestos - quiere:
            if t != "principal":
                self.a.hacer(f"DELETE FROM {t} WHERE persona=? AND grupo=?", pid, g)
            self.a.hacer("DELETE FROM lti_puestos WHERE plataforma=? AND persona=? AND tabla=? AND grupo=?", plat, pid, t, g)
        for t, g in quiere - puestos:
            if t == "principal" or self.a.hacer(f"INSERT OR IGNORE INTO {t} VALUES(?,?)", pid, g).rowcount == 1:
                self.a.hacer("INSERT INTO lti_puestos VALUES(?,?,?,?)", plat, pid, t, g)

    def _fuera(self, plat, q):
        """Deja de estar unida a la plataforma. Dentro de una transacción."""
        self.a.hacer("DELETE FROM lti_miembros WHERE persona=? AND curso IN(SELECT id FROM lti_cursos WHERE plataforma=?)", q["id"], plat)
        self._colocar(plat, q["id"])
        self.a.hacer("DELETE FROM lti_identidades WHERE plataforma=? AND persona=?", plat, q["id"])

    async def revisar(self, c, forzar=False):
        """Bajas y cambios de papel según la lista del curso. No crea cuentas: cada persona llega cuando entra."""
        v = self.plataforma(c["plataforma"])
        if not v or not c["lista"]:
            raise Problema("El aula virtual no comparte la lista de este curso. Actívalo en la herramienta: «Aprovisionamiento de roles y nombres de IMS LTI».", 409)
        self.a.hacer("UPDATE lti_cursos SET mirado=? WHERE id=?", time.time(), c["id"])
        try:
            hay = await self.cliente(v).miembros(c["lista"])
            if not hay:
                raise Problema("El aula virtual ha devuelto una lista vacía. No se ha cambiado nada.", 502)
            l = self.a.todos("SELECT m.persona, m.rol, i.sub, i.creada, p.usuario FROM lti_miembros m JOIN lti_identidades i ON i.persona=m.persona AND i.plataforma=? JOIN personas p ON p.id=m.persona WHERE m.curso=?", v["id"], c["id"])
            toca = {x["persona"]: None if hay.get(x["sub"]) == "docente" and not v["docentes"] else hay.get(x["sub"]) for x in l}
            bajas, cambios = [x for x in l if not toca[x["persona"]]], [x for x in l if toca[x["persona"]] not in (None, x["rol"])]
            if not forzar and len(bajas) >= 5 and len(bajas) * 2 > len(l):
                raise Problema(f"De repente faltan {len(bajas)} de {len(l)} personas. No se ha cambiado nada: pulsa «Revisar» si es correcto.", 409)
        except (Problema, lti.Despues) as err:
            self.a.hacer("UPDATE lti_cursos SET fallo=? WHERE id=?", str(err)[:200], c["id"])
            raise err if isinstance(err, Problema) else Problema("No se puede hablar con el aula virtual. Inténtalo dentro de un momento.", 502)
        with self.acceso.transaccion():
            for x in bajas:
                self.a.hacer("DELETE FROM lti_miembros WHERE curso=? AND persona=?", c["id"], x["persona"])
            for x in cambios:
                self.a.hacer("UPDATE lti_miembros SET rol=? WHERE curso=? AND persona=?", toca[x["persona"]], c["id"], x["persona"])
            for x in bajas + cambios:
                self._colocar(v["id"], x["persona"])
            for x in bajas:                     # solo las cuentas que nacieron aquí y no tienen otra forma de entrar
                if x["creada"] and not self.a.uno("SELECT 1 FROM lti_miembros m JOIN lti_cursos k ON k.id=m.curso WHERE m.persona=? AND k.plataforma=?", x["persona"], v["id"]) \
                        and self.a.hacer("UPDATE personas SET activa=0 WHERE id=? AND activa=1 AND clave=? AND rol IN('alumno','docente') AND NOT EXISTS(SELECT 1 FROM identidades WHERE persona=personas.id)", x["persona"], EXTERNA).rowcount:
                    self.a.hacer("UPDATE lti_identidades SET baja=1 WHERE plataforma=? AND persona=?", v["id"], x["persona"])
                    self.a.anotar(x["usuario"], f"Cuenta desactivada: ya no está en ningún curso de «{v['nombre']}». Sus escritorios se conservan")
            self.a.hacer("UPDATE lti_cursos SET fallo='' WHERE id=?", c["id"])
        return {"bajas": len(bajas), "cambios": len(cambios)}

    async def curso_revisar(self, r):
        """Comprueba ahora quién sigue en el curso"""
        c = self.a.uno("SELECT * FROM lti_cursos WHERE id=?", int(r.match_info["i"]))
        if not c or not self._lleva(r[PERSONA], c):
            raise Problema("Ese curso no existe.", 404)
        res = await self.revisar(c, True)
        self.p.anotar(r, f"Revisa el curso «{c['nombre']}»: {res['bajas']} bajas y {res['cambios']} cambios")
        return web.json_response(res)

    async def curso_grupo(self, r):
        """Cambia el grupo de Pupitre que corresponde a un curso: grupo"""
        grupo, c = texto((await cuerpo(r)).get("grupo"), "el grupo", 30), self.a.uno("SELECT * FROM lti_cursos WHERE id=?", int(r.match_info["i"]))
        if not c:
            raise Problema("Ese curso no existe.", 404)
        with self.acceso.transaccion():
            self.a.hacer("UPDATE lti_cursos SET grupo=? WHERE id=?", grupo, c["id"])
            for x in self.a.todos("SELECT persona FROM lti_miembros WHERE curso=?", c["id"]):
                self._colocar(c["plataforma"], x["persona"])
        self.p.anotar(r, f"El curso «{c['nombre']}» pasa al grupo {grupo}")
        return web.json_response({"ok": True})

    # Elegir contenido
    async def hueco(self, r):
        """Página de elegir contenido, dentro del aula virtual: ver, cuenta, elegir o nada. Vale la ficha, no la sesión (navegador)"""
        que, d = r.match_info["que"], await cuerpo(r)
        f = self.acceso.ficha_ver("lti_hueco", d.get("ficha"))
        v = f and self.plataforma(f["datos"]["plat"])
        if not v or not v["docentes"]:
            raise Problema("Ha pasado demasiado tiempo. Cierra esta ventana y vuelve a pulsar «Seleccionar contenido».", 403)
        x = f["datos"]["x"]
        if que == "nada":
            return self._devolver(d, v, x, [])
        q = self._persona(v, x["sub"])
        if que == "ver" and not q:
            return web.json_response({"falta": True, "plataforma": v["nombre"], "nombre": x["nombre"]})
        if que == "cuenta" and not q:
            q = await self._crear(v, x)
        if not q or que not in ("ver", "cuenta", "elegir"):
            raise Problema("Petición no válida.")
        with self.acceso.transaccion():
            c = self._miembro(v, q, x)
        q = self.a.uno("SELECT * FROM personas WHERE id=?", q["id"])
        if self.p.bloqueo(q):
            raise Problema(self.p.bloqueo(q), 503)
        lista = self.ofrece(q, v)
        if que != "elegir":
            return web.json_response({"nombre": q["nombre"], "curso": c["nombre"], "grupo": c["grupo"], "lista": lista, "con_nota": x["con_nota"], "rams": RAMS, "cpus": CPUS})
        e = next((y for y in lista if (y["tipo"], y["id"]) == (d.get("tipo"), d.get("id"))), None)
        if not e:
            raise Problema("Elige algo de la lista.")
        titulo, datos = texto(d.get("titulo") or e["titulo"], "el título", 100), {}
        if e["tipo"] in ("plantilla", "practica"):          # el despliegue se crea con la primera entrada: si se cancela en Moodle, no queda nada
            datos = {k: d.get(k) for k in ("ram", "cpu", "red")}
            self.clase._pieza(q, {**datos, "plantilla": self.practicas.para_enlazar(q, e["id"])["plantilla"] if e["tipo"] == "practica" else e["id"]})
        i = secrets.token_hex(12)
        nuevo = {"type": "ltiResourceLink", "title": titulo, "custom": {"pupitre": i}, "window": {"targetName": "_blank"}}
        if x["con_nota"] and d.get("con_nota") is True:
            nuevo["lineItem"] = {"scoreMaximum": MAXIMO, "label": titulo, "resourceId": i}
        res = self._devolver(d, v, x, [nuevo])
        self.a.hacer("INSERT INTO lti_recursos VALUES(?,?,?,?,?,?,?,?)", i, c["id"], e["tipo"], e["id"], titulo, json.dumps(datos), q["id"], time.time())
        self.a.anotar(q["usuario"], f"Enlaza «{titulo}» en el curso «{c['nombre']}» de «{v['nombre']}»")
        return res

    def _devolver(self, d, v, x, elementos):
        if not self.acceso.ficha_usar("lti_hueco", d.get("ficha")):
            raise Problema("Esta página ya se ha usado.", 409)
        return web.json_response({"destino": x["volver"], "jwt": self.cliente(v).elegido(x, elementos)})

    def ofrece(self, q, v):
        """Lo que esa persona docente puede enlazar en esta conexión."""
        res = [{"tipo": "plantilla", "clase": "Un escritorio nuevo para cada persona", "id": t["id"], "titulo": t["nombre"], "detalle": t["detalle"]}
               for t in self.a.todos("SELECT * FROM plantillas WHERE estado='lista' AND activa=1 AND id<>? ORDER BY nombre", SIN) if permisos.accesible(self.a, q, "plantilla", t["id"], t["dueno"])]
        res += [{"tipo": "despliegue", "clase": "Un despliegue que ya tienes", "id": x["id"], "titulo": x["nombre"], "detalle": x["detalle"]}
                for x in self.a.todos("SELECT * FROM despliegues WHERE borrando=0 AND categoria=? ORDER BY creado DESC LIMIT 500", v["categoria"]) if self.clase.gobierna(q, x)]
        return res + [x for y in self.p.partes for x in y.enlazables(q)]

    # Abrir lo enlazado
    def _abrir(self, q, act, rol):
        rec = act["recurso"] and self.a.uno("SELECT * FROM lti_recursos WHERE id=?", act["recurso"])
        suya = f"/#moodle/{act['id']}" if rol == "docente" else None
        if not rec:
            if act["ajeno"]:
                raise Fallo("ajeno")
            return suya or "/"
        c = self.a.uno("SELECT v.categoria||'/'||c.grupo g FROM lti_cursos c JOIN lti_plataformas v ON v.id=c.plataforma WHERE c.id=?", act["curso"])
        grupo = c and c["g"]
        try:
            donde = self._escritorio(q, rec, rol, grupo) if rec["tipo"] in ("plantilla", "practica", "despliegue") else next(
                (u for y in self.p.partes if (u := y.abrir_enlace(q, rec["tipo"], rec["objeto"], rec["autor"]))), None)
        except Problema as err:
            log.warning("abrir «%s» desde el aula virtual: %s", rec["titulo"], err)
            donde = None
        if not donde:
            raise Fallo("sin")
        return suya or donde

    def _escritorio(self, q, rec, rol, grupo):
        i, practica = rec["objeto"], None
        if rec["tipo"] in ("plantilla", "practica"):
            autor = self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", rec["autor"])
            if not autor:
                raise Fallo("sin")
            if rec["tipo"] == "practica":
                practica = self.practicas.para_enlazar(autor, i)
            pieza = self.clase._pieza(autor, {**json.loads(rec["datos"]), "plantilla": practica["plantilla"] if practica else i})
            for y in self.p.partes:
                y.antes_de_crear(autor, "despliegue", {"nombre": rec["titulo"], "piezas": [pieza]})
            i = self.clase._apuntar(autor, rec["titulo"][:50], "Enlazado desde el aula virtual", True, True, set(), [pieza])
            if practica:
                self.practicas.enlazar(autor, practica, i, pieza["id"])
            self.a.hacer("UPDATE lti_recursos SET tipo='despliegue', objeto=? WHERE id=?", i, rec["id"])
        x = self.a.uno("SELECT * FROM despliegues WHERE id=? AND borrando=0", i)
        autor = x and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", x["dueno"])
        if not autor:
            raise Fallo("sin")
        if rol == "docente":                    # quien da clase en el mismo curso puede ayudar con sus escritorios, no borrar el despliegue
            if not self.clase.gobierna(q, x):
                self.a.hacer("INSERT OR IGNORE INTO codocentes VALUES(?,?)", i, q["id"])
            return "/"
        if not x["visible"] or self.a.uno("SELECT 1 FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?", i, str(q["id"])):
            raise Fallo("oculto")
        self.a.hacer("INSERT OR IGNORE INTO despliegue_para VALUES(?,'persona',?)", i, str(q["id"]))
        res = self.clase.crear_faltan(autor, i, True, [y for y in self.clase.faltan(i) if y[0]["id"] == q["id"]], grupo)          # la primera vez se inicia solo: viene a usarlo
        l = [e for e in self.a.todos("SELECT * FROM escritorios WHERE despliegue=? AND dueno=? AND estado NOT IN('papelera','desechando') ORDER BY creado", i, q["id"]) if not self.clase.oculto(e)]
        if not l:
            log.warning("abrir «%s»: %s", x["nombre"], "; ".join(res["fallos"]) or "sin escritorios")
            raise Fallo("lleno" if res["fallos"] else "oculto")
        return f"/consola?id={l[0]['id']}" if len(l) == 1 else "/"

    # Notas
    def _lleva(self, q, c):
        """¿Pone notas en ese curso? Quien es docente de él, gestión de su categoría o administración."""
        if q["rol"] in ("gestor", "admin"):
            return q["rol"] == "admin" or bool(self.a.uno("SELECT 1 FROM lti_plataformas WHERE id=? AND categoria=?", c["plataforma"], q["categoria"]))
        return q["rol"] == "docente" and bool(self.a.uno("SELECT 1 FROM lti_miembros WHERE curso=? AND persona=? AND rol='docente'", c["id"], q["id"]))

    def _actividad(self, r):
        act = self.a.uno("SELECT * FROM lti_actividades WHERE id=?", int(r.match_info["i"]))
        c = act and self.a.uno("SELECT * FROM lti_cursos WHERE id=?", act["curso"])
        if not c or not self._lleva(r[PERSONA], c):
            raise Problema("Esa actividad no existe.", 404)
        return act, c

    async def actividades(self, r):
        """Actividades del aula virtual en las que pones notas"""
        res, cuenta = [], "(SELECT COUNT(*) FROM lti_notas WHERE actividad=a.id AND estado='{}') {}"
        for c in self.a.todos("SELECT c.*, v.nombre plataforma_nombre, (SELECT COUNT(*) FROM lti_miembros WHERE curso=c.id AND rol='alumno') n FROM lti_cursos c JOIN lti_plataformas v ON v.id=c.plataforma ORDER BY c.nombre"):
            if self._lleva(r[PERSONA], c):
                res += [{**x, "curso": c["nombre"], "grupo": c["grupo"], "plataforma": c["plataforma_nombre"], "alumnos": c["n"]} for x in self.a.todos(
                    f"SELECT a.id, a.titulo, a.curso curso_id, a.visto, a.columna IS NOT NULL con_nota, r.titulo recurso, {cuenta.format('espera', 'espera')}, {cuenta.format('enviada', 'enviadas')}, {cuenta.format('fallo', 'fallos')} "
                    "FROM lti_actividades a LEFT JOIN lti_recursos r ON r.id=a.recurso WHERE a.curso=? ORDER BY a.titulo", c["id"])]
        return web.json_response(res)

    async def actividad(self, r):
        """Alumnado de una actividad con sus notas y cómo va cada envío"""
        act, c = self._actividad(r)
        rec = self.a.uno("SELECT * FROM lti_recursos WHERE id=?", act["recurso"])
        return web.json_response({
            "id": act["id"], "titulo": act["titulo"], "curso": c["nombre"], "curso_id": c["id"], "grupo": c["grupo"], "lista": bool(c["lista"]), "mirado": c["mirado"], "fallo": c["fallo"], "maximo": MAXIMO, "con_nota": bool(act["columna"]), "recurso": rec and rec["titulo"], "practica": self._reparto(rec),
            "alumnos": self.a.todos("SELECT p.id, p.nombre, n.nota, COALESCE(n.comentario,'') comentario, n.pub_nota*?/n.pub_maximo pub_nota, n.pub_comentario, COALESCE(n.estado,'') estado, COALESCE(n.error,'') error, n.sello publicada, n.enviada, "
                                    "(SELECT id FROM escritorios WHERE dueno=p.id AND despliegue=? AND estado NOT IN('papelera','desechando') ORDER BY creado LIMIT 1) escritorio "
                                    "FROM lti_miembros m JOIN personas p ON p.id=m.persona LEFT JOIN lti_notas n ON n.persona=p.id AND n.actividad=? WHERE m.curso=? AND m.rol='alumno' ORDER BY p.nombre", MAXIMO, rec["objeto"] if rec and rec["tipo"] == "despliegue" else "", act["id"], c["id"])})

    async def poner_notas(self, r):
        """Guarda notas como borrador o las publica: notas [{persona, nota, comentario}], publicar"""
        d, (act, c), filas = await cuerpo(r), self._actividad(r), []
        publicar = d.get("publicar") is True
        if not isinstance(d.get("notas"), list) or not 1 <= len(d["notas"]) <= 500:
            raise Problema("Escribe al menos una nota.")
        for x in d["notas"]:
            x = x if isinstance(x, dict) else {}
            nota, com, q = x.get("nota"), x.get("comentario") or "", x.get("persona")
            if type(q) is not int or not self.a.uno("SELECT 1 FROM lti_miembros WHERE curso=? AND persona=? AND rol='alumno'", c["id"], q):
                raise Problema("Esa persona no está en el curso.", 404)
            if (nota is not None or publicar) and (type(nota) not in (int, float) or not 0 <= nota <= MAXIMO):
                raise Problema(f"La nota va de 0 a {MAXIMO}.")
            if not isinstance(com, str) or len(com) > 5000 or not all(ch.isprintable() or ch in "\n\t\r" for ch in com):
                raise Problema("Revisa el comentario: 5000 caracteres como mucho.")
            filas.append((q, nota if nota is None else round(float(nota), 2), com.strip()))
        if publicar:
            self._con_columna(act)
        with self.acceso.transaccion():
            for q, nota, com in filas:
                self._borrador(act["id"], q, nota, com)
                if publicar:
                    self._a_la_cola(act["id"], q, nota, MAXIMO, com, r[PERSONA]["id"])
        if publicar:
            self.p.anotar(r, f"Publica {len(filas)} {'nota' if len(filas) == 1 else 'notas'} de «{act['titulo']}» ({c['nombre']})")
            self._empujar()
        return web.json_response({"ok": True})

    @staticmethod
    def _con_columna(act):
        if not act["columna"]:
            raise Problema("El aula virtual no ha dado una columna de notas a esta actividad. En Moodle, edítala, permite que la herramienta ponga calificaciones y ábrela otra vez.", 409)

    def _borrador(self, act, q, nota, com):
        self.a.hacer("INSERT INTO lti_notas(actividad,persona,nota,comentario) VALUES(?,?,?,?) ON CONFLICT(actividad,persona) DO UPDATE SET nota=excluded.nota, comentario=excluded.comentario", act, q, nota, com)

    def _a_la_cola(self, act, q, nota, maximo, com, autor):
        """Lo publicado se copia aparte: seguir editando el borrador no cambia lo que se envía. Publicar otra vez lo mismo no hace nada si ya está en camino."""
        n = self.a.uno("SELECT * FROM lti_notas WHERE actividad=? AND persona=?", act, q)
        if n["estado"] == "espera" and (n["pub_nota"], n["pub_maximo"], n["pub_comentario"]) == (nota, maximo, com):
            return
        self.a.hacer("UPDATE lti_notas SET pub_nota=?, pub_maximo=?, pub_comentario=?, sello=?, estado='espera', intentos=0, proxima=0, error='', autor=? WHERE actividad=? AND persona=?", nota, maximo, com, max(int(time.time()), n["sello"] + 1), autor, act, q)

    def _reparto(self, rec):
        """La práctica de lo enlazado. Con varias en el mismo despliegue no se sabe de cuál es la columna."""
        l = self.a.todos("SELECT id FROM practica_repartos WHERE despliegue=?", rec["objeto"]) if rec and rec["tipo"] == "despliegue" else []
        return l[0]["id"] if len(l) == 1 else None

    def al_publicar(self, reparto, persona, nota, comentario, autor):
        """Solo llega aquí lo que un docente ha aprobado y publicado en «Prácticas»; None es que la retira."""
        l = [a for a in self.a.todos("SELECT a.id, r.tipo, r.objeto FROM lti_actividades a JOIN lti_recursos r ON r.id=a.recurso JOIN lti_miembros m ON m.curso=a.curso AND m.persona=? AND m.rol='alumno' "
                                     "WHERE r.tipo='despliegue' AND r.objeto=? AND a.columna IS NOT NULL", persona, reparto["despliegue"]) if self._reparto(a) == reparto["id"]]
        for a in l:
            if nota is None and not self.a.uno("SELECT 1 FROM lti_notas WHERE actividad=? AND persona=? AND pub_nota IS NOT NULL", a["id"], persona):
                continue
            self._borrador(a["id"], persona, nota, comentario)
            self._a_la_cola(a["id"], persona, nota, MAXIMO, comentario, autor["id"])
        if l:
            self._empujar()

    async def reintentar(self, r):
        """Vuelve a enviar las notas que fallaron"""
        act, _ = self._actividad(r)
        self._con_columna(act)
        self.a.hacer("UPDATE lti_notas SET estado='espera', intentos=0, proxima=0, error='' WHERE actividad=? AND estado='fallo'", act["id"])
        self._empujar()
        return web.json_response({"ok": True})

    def _empujar(self):
        t = asyncio.get_running_loop().create_task(self.enviar())
        self.envios.add(t)
        t.add_done_callback(self.envios.discard)

    async def enviar(self):
        """La cola. Si el portal cae a medias, la nota sigue en espera y se repite con el mismo sello: el aula virtual no la cuenta dos veces."""
        async with self.mandando:
            for n in self.a.todos("SELECT n.*, a.columna, c.plataforma, i.sub FROM lti_notas n JOIN lti_actividades a ON a.id=n.actividad JOIN lti_cursos c ON c.id=a.curso JOIN lti_plataformas v ON v.id=c.plataforma AND v.activa=1 "
                                  "LEFT JOIN lti_identidades i ON i.plataforma=c.plataforma AND i.persona=n.persona WHERE n.estado='espera' AND n.proxima<=? ORDER BY n.proxima, n.sello LIMIT 100", time.time()):
                estado, error, proxima, intentos = "enviada", "", 0, n["intentos"] + 1
                try:
                    v = self.plataforma(n["plataforma"])
                    if not v or not n["sub"] or not n["columna"]:
                        raise Problema("Esta persona o esta actividad ya no están unidas al aula virtual.")
                    await self.cliente(v).poner_nota(n["columna"], n["sub"], n["pub_nota"], n["pub_maximo"], n["pub_comentario"], n["sello"])
                except lti.Despues as err:
                    estado, error, proxima = "espera" if intentos < 12 else "fallo", f"No ha llegado: {err}.", time.time() + min(3600, 15 * 2 ** intentos)
                except Problema as err:
                    estado, error = "fallo", str(err)
                except Exception:
                    log.exception("nota %s/%s", n["actividad"], n["persona"])
                    estado, error = "fallo", "Algo ha fallado al enviarla."
                # Si entretanto se ha publicado otra, esta fila ya no es la nuestra.
                self.a.hacer("UPDATE lti_notas SET estado=?, error=?, proxima=?, intentos=?, enviada=COALESCE(?,enviada) WHERE actividad=? AND persona=? AND sello=?",
                             estado, error, proxima, intentos, time.time() if estado == "enviada" else None, n["actividad"], n["persona"], n["sello"])

    # Vida
    def estado(self, persona, res):
        """Solo para quien pone notas en algún curso: así, sin Moodle no se ve nada de esto."""
        if permisos.al_menos(persona, "docente") and (l := [str(c["id"]) for c in self.a.todos("SELECT * FROM lti_cursos") if self._lleva(persona, c)]):
            # La pantalla se vuelve a pedir cuando esto cambia: solo con el recuento, una nota enviada entre dos miradas no se notaría.
            res["moodle"] = {x["estado"]: [x["n"], x["s"], x["i"]] for x in self.a.todos(f"SELECT n.estado, COUNT(*) n, SUM(n.sello) s, SUM(n.intentos) i FROM lti_notas n JOIN lti_actividades a ON a.id=n.actividad WHERE n.estado<>'' AND a.curso IN({','.join(l)}) GROUP BY n.estado")}

    async def tarea(self):
        self.a.hacer("DELETE FROM lti_usados WHERE caduca<?", time.time())
        await self.enviar()
        await self.barrer_entregas()
        c = self.a.uno("SELECT c.* FROM lti_cursos c JOIN lti_plataformas v ON v.id=c.plataforma AND v.activa=1 WHERE c.lista IS NOT NULL AND c.mirado<? AND EXISTS(SELECT 1 FROM lti_miembros WHERE curso=c.id) ORDER BY c.mirado LIMIT 1", time.time() - 86400)
        if c:
            with contextlib.suppress(Problema):
                await self.revisar(c)

    async def cerrar(self):
        if self.envios:
            await asyncio.wait(self.envios, timeout=5)

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        for t in ("lti_cursos", "lti_puestos"):
            self.a.hacer(f"UPDATE OR REPLACE {t} SET grupo=? WHERE grupo=? AND plataforma IN(SELECT id FROM lti_plataformas WHERE categoria=?)", nuevo or "", viejo, categoria)
        self.a.hacer("DELETE FROM lti_puestos WHERE grupo=''")

    def al_cambiar_categoria(self, p, nueva):
        """Una conexión solo sirve para su categoría: quien se va deja de estar unido."""
        for v in self.a.todos("SELECT v.id FROM lti_identidades i JOIN lti_plataformas v ON v.id=i.plataforma WHERE i.persona=? AND v.categoria<>?", p["id"], nueva):
            self.a.hacer("DELETE FROM lti_miembros WHERE persona=? AND curso IN(SELECT id FROM lti_cursos WHERE plataforma=?)", p["id"], v["id"])
            for t in ("lti_puestos", "lti_identidades"):
                self.a.hacer(f"DELETE FROM {t} WHERE persona=? AND plataforma=?", p["id"], v["id"])

    def al_borrar_categoria(self, categoria):
        self.a.hacer("UPDATE lti_plataformas SET activa=0, categoria='' WHERE categoria=?", categoria)      # otra podría llamarse igual después

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE lti_entregas SET persona=? WHERE persona=?", a["id"], de["id"])       # van con sus máquinas entregadas
        self.a.hacer("UPDATE lti_recursos SET autor=? WHERE autor=?", a["id"], de["id"])

    def al_unir(self, de, a):
        """La identidad abre la cuenta. Sus cursos y sus notas van con ella: sin identidad no se pueden poner al día ni enviar."""
        for t in ("lti_identidades", "lti_miembros", "lti_puestos", "lti_notas"):
            self.a.hacer(f"UPDATE OR IGNORE {t} SET persona=? WHERE persona=?", a["id"], de["id"])
