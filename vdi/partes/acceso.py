"""Quién entra y cómo: proveedores externos, claves de registro y de API, avisos, condiciones, mantenimiento y HTTPS."""
import asyncio, contextlib, hashlib, hmac, json, logging, os, pathlib, re, secrets, sqlite3, time, unicodedata, urllib.parse
from aiohttp import web
from .. import externos, openapi, permisos, tls
from ..acceso_avisos import Avisos
from ..acceso_cuentas import PERMISOS, Cuentas, entero
from ..acceso_mudanzas import Mudanzas
from ..acceso_sesiones import Sesiones
from ..almacen import DESACTIVADA, EXTERNA, Problema, texto
from ..correo import direccion as correo_valido
from ..csvs import llano
from ..externos import GOOGLE, Oidc, Saml, direccion_segura
from ..web import ENTRA, PERSONA, cuerpo, en_persona, segura, solo
from . import Parte

log = logging.getLogger("vdi")
TIPOS = ("ldap", "google", "oidc", "saml")
IDA = "vdi_ida"
# Lo que ya hacía el núcleo, para la referencia de la API. Las demás rutas se describen con la primera línea de su función.
NUCLEO = {
    ("GET", "/api/yo"): "Quién eres", ("GET", "/api/estado"): "Escritorios, plantillas, personas y recursos que alcanzas", ("POST", "/api/clave"): "Cambia tu contraseña: actual, nueva",
    ("POST", "/api/escritorios"): "Crea un escritorio: nombre, dueno, plantilla, ram (MB), cpu, red (internet o aislada), encender", ("DELETE", "/api/escritorios/{id}"): "Elimina un escritorio",
    ("POST", "/api/escritorios/{id}/{accion}"): "encender, apagar, forzar, reiniciar o restaurar", ("GET", "/api/escritorios/{id}/miniatura"): "Última captura de la pantalla, en JPEG",
    ("GET", "/api/escritorios/{id}/pantalla"): "Pantalla en directo: VNC sobre WebSocket", ("POST", "/api/clase"): "Prepara una clase: grupo, nombres, plantilla, ram, cpu, red, encender",
    ("POST", "/api/grupo"): "Orden a todo un grupo: grupo, accion (encender, apagar, restaurar)", ("POST", "/api/personas"): "Crea una cuenta: usuario, nombre, grupo, rol, categoria",
    ("POST", "/api/personas/{pid}/clave"): "Contraseña temporal nueva para una cuenta", ("DELETE", "/api/personas/{pid}"): "Elimina una cuenta",
    ("POST", "/api/plantillas"): "Guarda un escritorio como plantilla: escritorio, nombre, detalle", ("DELETE", "/api/plantillas/{id}"): "Elimina una plantilla", ("GET", "/api/registro"): "Actividad reciente"}


class Secretos:
    """Contraseñas y claves de los servicios, en un archivo que solo lee la cuenta del portal. Ninguna ruta de la API las devuelve."""
    def __init__(self, ruta):
        self.ruta = ruta
        self.d = json.loads(ruta.read_text()) if ruta.exists() else {}
        if ruta.exists():
            os.chmod(ruta, 0o600)

    def leer(self, clave):
        return self.d.get(clave, "")

    def poner(self, clave, valor):
        nuevo = {k: v for k, v in self.d.items() if k != clave} | ({clave: valor} if valor else {})
        tls.escribir(self.ruta, json.dumps(nuevo).encode())
        self.d = nuevo


def corto(d, campo, nombre, maximo=200, vacio=True):
    v = d.get(campo, "")
    v = v.strip() if isinstance(v, str) else ""
    if (not v and not vacio) or len(v) > maximo or not v.isprintable():
        raise Problema(f"Revisa {nombre}.")
    return v


def nodo_y_puerto(d, defecto):
    nodo = corto(d, "servidor", "el servidor", 253, vacio=False).lower()
    try:
        tls.separar([nodo])
    except ValueError:
        raise Problema("Escribe solo el nombre o la dirección del servidor, sin «ldap://» ni barras.")
    return nodo, entero(d.get("puerto") or defecto, "el puerto", 1, 65535)


def autoridad(d):
    ca = d.get("ca") or ""
    if ca:
        try:
            if not isinstance(ca, str) or len(ca) > 20000 or "BEGIN CERTIFICATE" not in ca:
                raise ValueError
            externos.contexto(ca)
        except (ValueError, OSError):
            raise Problema("El certificado de la autoridad debe estar en formato PEM.")
    return ca.strip()


def salta(donde):
    """Siempre a una ruta fija de este portal: ninguna dirección que llegue en la petición decide adónde se va."""
    return web.Response(status=303, headers={"Location": donde})


class Modulo(Sesiones, Mudanzas, Cuentas, Avisos, Parte):
    esquema = Avisos.esquema_avisos + Cuentas.esquema_cuentas + Mudanzas.esquema_mudanzas + """
CREATE TABLE IF NOT EXISTS proveedores(id TEXT PRIMARY KEY, tipo TEXT NOT NULL, nombre TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 0, ajustes TEXT NOT NULL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS identidades(
  proveedor TEXT NOT NULL REFERENCES proveedores(id) ON DELETE CASCADE, externo TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  cuando REAL NOT NULL, visto REAL, PRIMARY KEY(proveedor,externo), UNIQUE(proveedor,persona));
CREATE TABLE IF NOT EXISTS docencia_externa(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
"""
    columnas = {"personas": {"correo": "TEXT NOT NULL DEFAULT ''", "condiciones": "INTEGER NOT NULL DEFAULT 0", "condiciones_cuando": "REAL", "correo_pedido": "REAL", "correo_luego": "REAL NOT NULL DEFAULT 0", "mudar": "REAL NOT NULL DEFAULT 0"},
                "claves_api": {"permiso": "TEXT NOT NULL DEFAULT 'todo'"}}
    cada = 3600

    def __init__(self, portal):
        super().__init__(portal)
        self.secretos = Secretos(portal.datos / "secretos.json")
        self.pendientes, self.vivos, self.turno, self.paso = set(), {}, asyncio.Semaphore(4), None

    def rutas(self):
        n, d, a = (lambda f: solo("alumno", f)), (lambda f: solo("docente", f)), (lambda f: solo("admin", f))
        g, p, b, x = web.get, web.post, web.delete, "/api/acceso/"
        nid = r"/{%s:\d{1,12}}"
        return [
            g("/raiz.crt", self.raiz), g(x + "entrada", self.entrada), g(x + "ir/{prov}", self.ir), g(x + "vuelta/{prov}", self.vuelta), g(x + "fin", self.fin),
            p(x + "saml/{prov}", self.acs), g(x + "saml/{prov}/metadatos", self.metadatos), g(x + "saml/{prov}/salida", self.salida),
            p(x + "registro/mirar", self.registro_mirar), p(x + "registro", self.registro), p(x + "recuperar", self.recuperar), p(x + "recuperar/poner", self.recuperar_poner), p(x + "correo/confirmar", self.correo_confirmar),
            g(x + "condiciones", n(self.condiciones_ver)), p(x + "condiciones", n(self.condiciones_aceptar)),
            g(x + "sesion", n(self.sesion_ver)), p(x + "sesion", n(self.sesion_aqui)), p(x + "sesion/seguir", n(en_persona(self.sesion_seguir))),
            g(x + "cuenta", n(self.cuenta)), p(x + "cuenta/correo", n(en_persona(self.correo_cambiar))), p(x + "cuenta/correo/luego", n(en_persona(self.correo_luego))), p(x + "vincular/{prov}", n(en_persona(self.vincular))), b(x + "vincular/{prov}", n(en_persona(self.desvincular))),
            p(x + "mudanza/salida", n(en_persona(self.mudanza_salida))), p(x + "mudanza/mirar", n(en_persona(self.mudanza_mirar))), p(x + "mudanza/entrada", n(en_persona(self.mudanza_entrada))), p(x + "mudanza/anterior", n(en_persona(self.mudanza_anterior))),
            g(x + "mudanzas", a(self.mudanzas)), b(x + "mudanzas" + nid % "mid", a(en_persona(self.mudanza_anular))),
            g(x + "claves", d(self.claves_api)), p(x + "claves", d(en_persona(self.clave_api_nueva))), b(x + "claves" + nid % "kid", d(en_persona(self.clave_api_borrar))), g(x + "rutas", d(self.referencia)), g(x + "openapi.json", d(self.descripcion)),
            g(x + "inscripciones", d(self.inscripciones)), p(x + "inscripciones", d(self.inscripcion_nueva)), b(x + "inscripciones" + nid % "iid", d(self.inscripcion_borrar)),
            g(x + "avisos", d(self.avisos_lista)), p(x + "avisos", d(self.aviso_guardar)), p(x + "avisos" + nid % "aid", d(self.aviso_guardar)), b(x + "avisos" + nid % "aid", d(self.aviso_borrar)), p(x + "avisos" + nid % "aid" + "/visto", n(self.aviso_visto)),
            g(x + "personas" + nid % "pid", d(self.persona_ver)), p(x + "personas" + nid % "pid", d(en_persona(self.persona_cambiar))), b(x + "personas" + nid % "pid" + "/{prov}", d(en_persona(self.persona_soltar))),
            g(x + "ajustes", a(self.ajustes)), p(x + "ajustes/{que}", a(en_persona(self.ajuste_guardar))), p(x + "correo/probar", a(en_persona(self.correo_probar))),
            p(x + "proveedores", a(en_persona(self.proveedor_guardar))), p(x + "proveedores/{prov}", a(en_persona(self.proveedor_guardar))), b(x + "proveedores/{prov}", a(en_persona(self.proveedor_borrar))),
            p(x + "proveedores/{prov}/probar", a(en_persona(self.proveedor_probar)))]

    # Vida
    async def abrir(self):
        self.retomar_sesiones()
        puerto = os.environ.get("VDI_PUERTO_HTTP")
        if puerto and self.p.tls:
            app = web.Application()
            app.router.add_get("/raiz.crt", self.raiz)
            app.router.add_route("GET", "/{resto:.*}", self._a_https)
            self.paso = web.AppRunner(app, access_log=None)
            await self.paso.setup()
            await web.TCPSite(self.paso, os.environ.get("VDI_ESCUCHA", "127.0.0.1"), int(puerto)).start()

    async def cerrar(self):
        if self.paso:
            await self.paso.cleanup()
        if self.pendientes:
            await asyncio.wait(self.pendientes, timeout=5)

    async def tarea(self):
        self.a.hacer("DELETE FROM fichas WHERE caduca<?", time.time())
        self.a.hacer("DELETE FROM claves_api WHERE caduca<?", time.time() - 30 * 86400)
        if self.p.tls:
            await asyncio.to_thread(self.p.tls.renovar)
        for v in self.proveedores(activos=True):
            if v["tipo"] == "saml" and v["ajustes"]["metadatos_url"] and time.time() - v["ajustes"]["idp_cuando"] > 86400:
                try:                            # el proveedor puede cambiar de certificado; de nombre, no
                    idp = await asyncio.to_thread(externos.leer_metadatos, await externos.bajar("GET", v["ajustes"]["metadatos_url"], v["ajustes"]["ca"]))
                    if idp["entityId"] == v["ajustes"]["idp"]["entityId"]:
                        self._ajustes_de(v["id"], {**v["ajustes"], "idp": idp, "idp_cuando": time.time()})
                except Problema as err:
                    log.warning("metadatos de «%s»: %s", v["nombre"], err)

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        """Si las claves de registro y las reglas de los directorios siguieran con el nombre de antes, ese grupo volvería a aparecer."""
        de = "grupo=? AND persona IN(SELECT id FROM personas WHERE categoria=?)"
        if not nuevo:
            self.a.hacer("DELETE FROM inscripciones WHERE categoria=? AND grupo=?", categoria, viejo)
            self.a.hacer("DELETE FROM docencia_externa WHERE " + de, viejo, categoria)
            return
        self.a.hacer("UPDATE inscripciones SET grupo=? WHERE categoria=? AND grupo=?", nuevo, categoria, viejo)
        self.a.hacer("UPDATE OR REPLACE docencia_externa SET grupo=? WHERE " + de, nuevo, viejo, categoria)
        for v in self.proveedores():
            aj, otro = v["ajustes"], lambda g: nuevo if g and llano(g) == llano(viejo) else g
            if aj["categoria"] == categoria and not aj["categoria_atributo"]:       # con varias categorías, la regla vale también para el grupo de las otras
                self._ajustes_de(v["id"], {**aj, "grupo": otro(aj["grupo"]), "reglas": [{**x, "grupo": otro(x["grupo"])} for x in aj["reglas"]]})

    def al_cambiar_categoria(self, p, nueva):
        self.a.hacer("DELETE FROM docencia_externa WHERE persona=?", p["id"])

    def al_borrar_categoria(self, categoria):
        self.a.hacer("DELETE FROM inscripciones WHERE categoria=?", categoria)
        m = self.mantenimiento()
        if categoria in m["categorias"]:
            self.a.ajustar("mantenimiento", {**m, "categorias": [c for c in m["categorias"] if c != categoria]})

    def estado(self, persona, res):
        res["avisos"] = self.avisos_de(persona)
        if permisos.al_menos(persona, "admin"):
            m = self.mantenimiento()
            res["mantenimiento"] = {"global": m["global"], "categorias": m["categorias"]}

    @contextlib.contextmanager
    def transaccion(self):
        with self.a.cerrojo:
            self.a.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.a.db.execute("COMMIT")
            except BaseException:
                self.a.db.execute("ROLLBACK")
                raise

    # HTTPS
    async def raiz(self, r):
        der = self.p.tls and self.p.tls.raiz()
        if not der:
            raise web.HTTPNotFound()
        return web.Response(body=der, content_type="application/x-x509-ca-cert", headers={"Content-Disposition": 'attachment; filename="pupitre-raiz.crt"'})

    async def _a_https(self, r):
        nombres = self.p.tls.ficha()["nombres"]
        nodo = r.url.host if r.url.host in nombres else next((n for n in nombres if "*" not in n), None)
        if not nodo:
            raise web.HTTPNotFound()
        puerto = os.environ.get("VDI_PUERTO", "8088")
        return web.Response(status=307, headers={"Location": f"https://{f'[{nodo}]' if ':' in nodo else nodo}{'' if puerto == '443' else ':' + puerto}{urllib.parse.quote(r.path)}"})

    # Proveedores
    def proveedores(self, activos=False):
        return [{**v, "ajustes": json.loads(v["ajustes"])} for v in self.a.todos("SELECT * FROM proveedores WHERE activo OR ? ORDER BY creado, id", int(not activos))]

    def proveedor(self, i, activo=False):
        v = self.a.uno("SELECT * FROM proveedores WHERE id=? AND (activo OR ?)", i, int(not activo))
        return v and {**v, "ajustes": json.loads(v["ajustes"])}

    def _ajustes_de(self, i, ajustes):
        self.a.hacer("UPDATE proveedores SET ajustes=? WHERE id=?", json.dumps(ajustes), i)
        self.vivos.pop(i, None)

    def _dir(self, camino):
        base = self.a.ajuste("direccion")
        if not base:
            raise Problema("Falta poner la dirección del portal en «Acceso».", 409)
        return base + camino

    def cliente(self, v):
        """El objeto que habla con el proveedor. Se conserva porque recuerda sus claves públicas."""
        c = self.vivos.get(v["id"])
        if not c:
            c = self.vivos[v["id"]] = (Saml(v["ajustes"], self.secretos.leer("saml:" + v["id"]), v["ajustes"]["cert"], self._dir(f"/api/acceso/saml/{v['id']}/metadatos"), self._dir(f"/api/acceso/saml/{v['id']}"))
                                       if v["tipo"] == "saml" else Oidc(v["ajustes"], self.secretos.leer(v["id"])))
        return c

    async def entrada(self, r):
        """Formas de entrar y avisos de la página de entrada"""
        l, solo_externos, m = self.proveedores(activos=True), bool(self.a.ajuste("solo_externos")), self.mantenimiento()
        return web.json_response({
            "local": not solo_externos, "formulario": not solo_externos or any(v["tipo"] == "ldap" for v in l), "proveedores": [{k: v[k] for k in ("id", "nombre", "tipo")} for v in l if v["tipo"] != "ldap"],
            "registro": bool(self.a.uno("SELECT 1 FROM inscripciones WHERE caduca>? AND usos<maximo", time.time())), "recuperar": self.hay_correo(), "mensajes": self.vigentes("entrada"),
            "mantenimiento": (m["texto"] or "Pupitre está en mantenimiento. Ahora solo entra administración.") if m["global"] else None, "raiz": bool(self.p.tls and self.p.tls.propia)})

    # Identidades: el enlace es siempre proveedor + identificador fijo, nunca el correo ni el nombre
    def _de_identidad(self, prov, externo):
        return self.a.uno("SELECT p.* FROM identidades i JOIN personas p ON p.id=i.persona WHERE i.proveedor=? AND i.externo=?", prov, externo)

    def usuario_libre(self, ident):
        for base in (ident["usuario"].partition("@")[0], ident["correo"].partition("@")[0]):
            plano = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()
            plano = re.sub(r"[^a-z0-9._-]+", ".", plano).strip("._-")[:27]
            if len(plano) >= 2:
                n, u = 1, plano
                while self.a.uno("SELECT 1 FROM personas WHERE usuario=?", u):
                    n += 1
                    u = f"{plano}{n}"
                return u
        return self.s.usuario_para(ident["nombre"])

    def crear_externa(self, prov, ident, categoria, grupo, rol, nombre=None):
        """Cuenta sin contraseña propia. Si ya hay otra con el mismo usuario o correo, no se tocan ni se juntan. Va dentro de una transacción."""
        nombre = " ".join(str(nombre or ident["nombre"] or ident["usuario"] or "Sin nombre").split())[:60]
        pid, _ = self.a.crear_persona(self.usuario_libre(ident), "".join(c for c in nombre if c.isprintable()) or "Sin nombre", grupo, rol, secrets.token_urlsafe(24), categoria)
        correo = ""
        with contextlib.suppress(Problema):
            correo = correo_valido(ident["correo"]) if ident["correo_fiable"] else ""
        self.a.hacer("UPDATE personas SET clave=?, cambiar=0, correo=?, mudar=? WHERE id=?", EXTERNA, correo, int(bool((self.proveedor(prov) or {"ajustes": {}})["ajustes"].get("mudanza"))), pid)
        self.a.hacer("INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,?)", prov, ident["externo"], pid, time.time())
        return pid

    def _docencia(self, pid, rol, grupos):
        """Pone los grupos que da el directorio y quita los que dio antes y ya no. Los puestos a mano no se tocan."""
        grupos = set(grupos if rol == "docente" else ())
        antes = {x["grupo"] for x in self.a.todos("SELECT grupo FROM docencia_externa WHERE persona=?", pid)}
        for g in antes - grupos:
            self.a.hacer("DELETE FROM docencia WHERE persona=? AND grupo=?", pid, g)
            self.a.hacer("DELETE FROM docencia_externa WHERE persona=? AND grupo=?", pid, g)
        for g in grupos - antes:
            if self.a.hacer("INSERT OR IGNORE INTO docencia VALUES(?,?)", pid, g).rowcount == 1:
                self.a.hacer("INSERT INTO docencia_externa VALUES(?,?)", pid, g)

    def _toca(self, cfg, ident):
        cat, grupo, rol, docencia = externos.repartir(cfg, ident, self.a.todos("SELECT * FROM categorias"))
        return cat, self.p.s.nombre_grupo(cat, grupo, vacio=True), rol, [self.p.s.nombre_grupo(cat, g) for g in docencia]

    async def reconocer(self, v, ident):
        """La persona de esa identidad: la que ya tenía, puesta al día, o una nueva si hay alta automática. None si no hay cuenta."""
        cfg, p = v["ajustes"], self._de_identidad(v["id"], ident["externo"])
        if not p and not cfg["alta"]:
            externos.comprobar_dominio(cfg, ident)
            return None
        if p and not p["activa"]:
            return p
        cat, grupo, rol, docencia = self._toca(cfg, ident) if not p or cfg["recalcular"] else externos.comprobar_dominio(cfg, ident) or (None,) * 4
        if not p:
            for x in self.p.partes:
                x.antes_de_crear(self.a.uno("SELECT * FROM personas WHERE rol='admin' ORDER BY id LIMIT 1"), "persona", {"rol": rol, "grupo": grupo, "categoria": cat, "nombre": ident["nombre"], "usuario": ident["usuario"]})

            def nueva():
                with self.transaccion():
                    ya = self._de_identidad(v["id"], ident["externo"])      # dos primeras entradas a la vez
                    pid = ya["id"] if ya else self.crear_externa(v["id"], ident, cat, grupo, rol)
                    self._docencia(pid, rol, docencia)
                    return pid
            pid = await self.p.con_cifrado(nueva)
            p = self.a.uno("SELECT * FROM personas WHERE id=?", pid)
            self.a.anotar(p["usuario"], f"Cuenta creada al entrar con {v['nombre']} ({rol})")
        elif cfg["recalcular"]:
            if cat != p["categoria"] and self.p.por_nombre["personas"].de_baja("categoria", cat):
                raise Problema("Tu categoría se está eliminando. Avisa a quien gestiona las cuentas.", 409)
            if (cat, grupo) != (p["categoria"], p["grupo"]):
                try:
                    self.p.por_nombre["personas"].cuotas.personas(cat, grupo, solo_grupo=cat == p["categoria"])
                except Problema as err:
                    self.a.anotar(p["usuario"], f"{v['nombre']} no puede pasar su cuenta a {cat}, {grupo or 'sin grupo'}. {err}")
                    if cat != p["categoria"]:       # donde estaba ya no le toca: como a una cuenta nueva sin sitio, se le dice y no entra
                        raise
                    grupo = p["grupo"]              # otro grupo de los suyos: sigue donde estaba hasta que haya sitio
            with self.transaccion():
                if permisos.nivel(p["rol"]) > permisos.nivel(cfg.get("rol_maximo") or "admin"):
                    rol = p["rol"]          # por encima de lo que puede dar este proveedor, lo ha puesto alguien a mano: tampoco lo quita
                if p["rol"] == "admin" and rol != "admin" and not self.a.uno("SELECT 1 FROM personas WHERE rol='admin' AND activa=1 AND id<>?", p["id"]):
                    rol = "admin"           # quitar el último admin dejaría el portal sin nadie que lo gestione
                if (rol, cat, grupo) != (p["rol"], p["categoria"], p["grupo"]):
                    if cat != p["categoria"]:
                        self.p.trasladar(p, cat)
                    if rol != "docente":
                        self.a.hacer("DELETE FROM docencia WHERE persona=?", p["id"])
                    self.a.hacer("UPDATE personas SET rol=?, categoria=?, grupo=? WHERE id=?", rol, cat, grupo, p["id"])
                    self.a.hacer("DELETE FROM secundarios WHERE persona=? AND grupo=?", p["id"], grupo)
                    self.a.anotar(p["usuario"], f"{v['nombre']} cambia su cuenta: {rol}, {cat}, {grupo or 'sin grupo'}")
                self._docencia(p["id"], rol, docencia)
            p = self.a.uno("SELECT * FROM personas WHERE id=?", p["id"])
        if ident["correo_fiable"] and not p["correo"]:
            with contextlib.suppress(Problema):
                self.a.hacer("UPDATE personas SET correo=? WHERE id=?", correo_valido(ident["correo"]), p["id"])
        self.a.hacer("UPDATE identidades SET visto=? WHERE proveedor=? AND externo=?", time.time(), v["id"], ident["externo"])
        return {**p, "proveedor": v["id"]}

    async def _ldap(self, v, usuario, clave, **x):
        async with self.turno:
            return await asyncio.to_thread(externos.ldap, v["ajustes"], self.secretos.leer(v["id"]), usuario, clave, **x)

    async def identificar(self, usuario, clave):
        """Usuario y contraseña de los directorios LDAP, en orden. Uno caído no impide probar el siguiente."""
        fallo = None
        for v in self.proveedores(activos=True):
            if v["tipo"] != "ldap":
                continue
            try:
                ident = await self._ldap(v, usuario, clave)
            except Problema as err:
                fallo = err
                continue
            if ident:
                p = await self.reconocer(v, ident)
                if not p:
                    raise Problema("Tu contraseña es correcta, pero aún no tienes cuenta aquí. Pídela a administración.", 403)
                if not p["activa"]:
                    raise Problema(DESACTIVADA, 401)
                return p
        if fallo:
            raise fallo
        return None

    # Ida y vuelta a un proveedor web
    async def _salida(self, r, v, persona=None):
        """(dirección del proveedor, galleta). La galleta ata la vuelta a este navegador; todo lo demás se queda en el servidor."""
        state, galleta, nonce, verif = (secrets.token_urlsafe(32) for _ in range(4))
        cli, peticion = self.cliente(v), None
        if v["tipo"] == "saml":
            url, peticion = await asyncio.to_thread(cli.ida, state)
        else:
            url = await cli.ida(self._dir(f"/api/acceso/vuelta/{v['id']}"), state, nonce, verif)
        self.ficha_nueva("ida", {"prov": v["id"], "nonce": nonce, "verif": verif, "peticion": peticion, "galleta": hashlib.sha256(galleta.encode()).hexdigest()}, 600, persona, state)
        return url, galleta

    def _con_galleta(self, r, res, nombre, valor, dura):
        # «Lax» y no «Strict»: tiene que volver con el navegador desde la página del proveedor.
        res.set_cookie(nombre, valor, max_age=dura, httponly=True, samesite="Lax", path="/api/acceso", secure=segura(r))
        return res

    async def ir(self, r):
        """Empieza la entrada con un proveedor externo (navegador)"""
        v = self.proveedor(r.match_info["prov"], activo=True)
        if not v or v["tipo"] == "ldap":
            return salta("/#entrada/proveedor")
        try:
            url, galleta = await self._salida(r, v)
        except Problema as err:
            log.warning("entrada con «%s»: %s", v["nombre"], err)
            return salta("/#entrada/proveedor")
        return self._con_galleta(r, salta(url), IDA, galleta, 600)

    def _vuelve(self, r, tipo, ficha, prov=None):
        f, galleta = self.ficha_usar(tipo, ficha), r.cookies.get(IDA, "")
        if not f or prov and f["datos"]["prov"] != prov or not hmac.compare_digest(hashlib.sha256(galleta.encode()).hexdigest(), f["datos"]["galleta"]):
            return None, None
        v = self.proveedor(f["datos"]["prov"], activo=True)
        return (f, v) if v else (None, None)

    async def vuelta(self, r):
        """Vuelta desde Google u OpenID Connect (navegador)"""
        q = r.query
        f, v = self._vuelve(r, "ida", q.get("state"), r.match_info["prov"])
        if not f or v["tipo"] == "saml":
            return salta("/#entrada/caducado")
        if "error" in q or not 1 <= len(q.get("code", "")) <= 4096:
            return salta("/#entrada/cancelado")
        if q.get("iss", v["ajustes"]["emisor"]) != v["ajustes"]["emisor"]:
            return salta("/#entrada/caducado")
        return await self._llegada(r, v, f["persona"], self.cliente(v).canjear(q["code"], self._dir(f"/api/acceso/vuelta/{v['id']}"), f["datos"]["nonce"], f["datos"]["verif"]))

    async def acs(self, r):
        """Respuesta de un proveedor SAML (navegador)"""
        # Llega como formulario desde otra web, así que sin galleta: se comprueba la firma y el navegador sigue a «fin», donde ya la trae.
        d = await r.post()
        resp, state, v = d.get("SAMLResponse"), d.get("RelayState"), self.proveedor(r.match_info["prov"], activo=True)
        f = self.ficha_usar("ida", state) if isinstance(state, str) else None
        if not f or not v or v["tipo"] != "saml" or f["datos"]["prov"] != v["id"] or not isinstance(resp, str):
            return salta("/#entrada/caducado")
        try:
            ident = await asyncio.to_thread(self.cliente(v).comprobar, resp, f["datos"]["peticion"])
        except Problema as err:
            log.warning("entrada con «%s»: %s", v["nombre"], err)
            return salta("/#entrada/proveedor")
        return salta("/api/acceso/fin?f=" + self.ficha_nueva("llegada", {**f["datos"], "ident": ident}, 120, f["persona"]))
    acs.de_fuera = True

    async def fin(self, r):
        """Último paso de la entrada con SAML (navegador)"""
        f, v = self._vuelve(r, "llegada", r.query.get("f"))
        if not f:
            return salta("/#entrada/caducado")

        async def ya():
            return f["datos"]["ident"]
        return await self._llegada(r, v, f["persona"], ya())

    async def _llegada(self, r, v, persona, identidad):
        try:
            ident = await identidad
            if persona is not None:
                self._enlazar(v, ident, persona)
                return salta("/#vinculada")
            p = await self.reconocer(v, ident)
        except Problema as err:
            log.warning("entrada con «%s»: %s", v["nombre"], err)
            return salta("/#entrada/" + {403: "permiso", 409: "ocupada"}.get(err.codigo, "proveedor"))
        if not p:
            return self._con_galleta(r, salta("/#registro/externo"), "vdi_alta", self.ficha_nueva("alta", {"prov": v["id"], "ident": ident}, 900), 900)
        if not p["activa"] or self.p.bloqueo(p):
            return salta("/#entrada/" + ("inactiva" if not p["activa"] else "mantenimiento"))
        self.a.anotar(p["usuario"], f"Entra con {v['nombre']}")
        r[ENTRA] = {"proveedor": v["id"], "salida": json.dumps(ident["salida"]) if ident.get("salida") else None}
        res = self.p.con_sesion(r, p["id"], salta("/"))
        res.del_cookie(IDA, path="/api/acceso")
        return res

    async def metadatos(self, r):
        """Metadatos SAML del portal para dárselos al proveedor"""
        v = self.proveedor(r.match_info["prov"])
        if not v or v["tipo"] != "saml":
            raise Problema("Ese proveedor no existe.", 404)
        return web.Response(body=await asyncio.to_thread(self.cliente(v).metadatos), content_type="application/samlmetadata+xml")

    # Vincular la cuenta propia
    def _enlazar(self, v, ident, persona):
        externos.comprobar_dominio(v["ajustes"], ident)
        try:
            self.a.hacer("INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,?)", v["id"], ident["externo"], persona, time.time())
        except sqlite3.IntegrityError:
            raise Problema("Esa cuenta ya está vinculada a otra persona, o ya tienes una de ese proveedor.", 409)
        self.a.anotar(self.a.uno("SELECT usuario FROM personas WHERE id=?", persona)["usuario"], f"Vincula su cuenta de {v['nombre']}")

    async def vincular(self, r):
        """Vincula tu cuenta con una externa: clave (tu contraseña) y, si es un directorio, usuario y clave_externa"""
        d, v = await cuerpo(r), self.proveedor(r.match_info["prov"], activo=True)
        if not v:
            raise Problema("Ese proveedor no existe.", 404)
        await self.demostrar(r, d)
        if v["tipo"] != "ldap":
            url, galleta = await self._salida(r, v, r[PERSONA]["id"])
            return self._con_galleta(r, web.json_response({"ir": url}), IDA, galleta, 600)
        marca = f"vincular:{r[PERSONA]['id']}"
        self.frenar(marca)
        usuario = d.get("usuario").strip() if isinstance(d.get("usuario"), str) else ""
        ident = await self._ldap(v, usuario, d.get("clave_externa"))
        if not ident:
            self.p.freno.fallo(marca)
            raise Problema("El usuario o la contraseña de esa cuenta no son correctos.", 403)
        self._enlazar(v, ident, r[PERSONA]["id"])
        return web.json_response({"ok": True})

    async def desvincular(self, r):
        """Deja de poder entrar con esa cuenta externa"""
        p, v = r[PERSONA], r.match_info["prov"]
        n = self.a.uno("SELECT COUNT(*) n, COALESCE(SUM(proveedor=?),0) esta FROM identidades WHERE persona=?", v, p["id"])
        if not n["esta"]:
            raise Problema("Esa cuenta no está vinculada.", 404)
        if p["clave"] == EXTERNA and n["n"] < 2:
            raise Problema("Es tu única forma de entrar. Vincula otra antes.", 409)
        self.a.hacer("DELETE FROM identidades WHERE persona=? AND proveedor=?", p["id"], v)
        self.p.anotar(r, "Quita una cuenta externa vinculada")
        return web.json_response({"ok": True})

    # Lo mismo, sobre las cuentas de otras personas
    async def persona_ver(self, r):
        """Correo y cuentas externas de otra persona"""
        p = self.p.otra(r)
        return web.json_response({"correo": p["correo"], "con_clave": p["clave"] != EXTERNA, "proveedores": [{k: v[k] for k in ("id", "nombre", "tipo")} for v in self.proveedores()], "vinculadas": self.a.todos(
            "SELECT i.proveedor, v.nombre, i.externo, i.cuando, i.visto FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? ORDER BY v.nombre", p["id"])})

    async def persona_cambiar(self, r):
        """Pone el correo de otra persona: correo"""
        p, d = self.p.otra(r), await cuerpo(r)
        self.a.hacer("UPDATE personas SET correo=? WHERE id=?", correo_valido(d.get("correo"), vacio=True), p["id"])
        self.a.hacer("DELETE FROM fichas WHERE persona=? AND tipo IN('clave','correo')", p["id"])
        self.p.anotar(r, f"Cambia el correo de {p['usuario']}")
        return web.json_response({"ok": True})

    async def persona_soltar(self, r):
        """Quita una cuenta externa a otra persona"""
        p = self.p.otra(r)
        self.a.hacer("DELETE FROM identidades WHERE persona=? AND proveedor=?", p["id"], r.match_info["prov"])
        self.p.anotar(r, f"Quita una cuenta externa a {p['usuario']}")
        return web.json_response({"ok": True})

    # Configuración, solo administración
    async def ajustes(self, r):
        """Configuración del acceso. Los secretos no salen nunca: solo si están puestos"""
        l = []
        for v in self.proveedores():
            base = self.a.ajuste("direccion") or ""
            l.append({**{k: v[k] for k in ("id", "tipo", "nombre", "activo")}, "ajustes": {k: x for k, x in v["ajustes"].items() if k != "cert"}, "hay_secreto": bool(self.secretos.leer(v["id"])),
                      "personas": self.a.uno("SELECT COUNT(*) n FROM identidades WHERE proveedor=?", v["id"])["n"],
                      "vuelta": base and f"{base}/api/acceso/{'saml' if v['tipo'] == 'saml' else 'vuelta'}/{v['id']}", "entidad": base and v["tipo"] == "saml" and f"{base}/api/acceso/saml/{v['id']}/metadatos"})
        c = self.a.ajuste("correo") or {}
        return web.json_response({"local": not self.a.ajuste("solo_externos"), "direccion": self.a.ajuste("direccion") or "", "correo_obligatorio": self.a.ajuste("correo_obligatorio") or [], "correo": {**c, "hay_clave": bool(self.secretos.leer("correo"))}, "proveedores": l,
                                  "condiciones": self.a.ajuste("condiciones") or {"activas": False, "texto": "", "version": 0}, "mantenimiento": self.mantenimiento(), "sesion": self.sesion(),
                                  "aceptadas": self.a.uno("SELECT COUNT(*) n FROM personas WHERE rol<>'admin' AND condiciones>=?", (self.a.ajuste("condiciones") or {"version": 1})["version"])["n"],
                                  "https": await asyncio.to_thread(self.p.tls.ficha) if self.p.tls else None, "cifrada": segura(r)})

    async def ajuste_guardar(self, r):
        """Cambia un ajuste: local, direccion, correo, condiciones, mantenimiento, sesion o correo_obligatorio"""
        f = {"local": self._ajuste_local, "direccion": self._ajuste_direccion, "correo": self._ajuste_correo, "condiciones": self._ajuste_condiciones, "mantenimiento": self._ajuste_mantenimiento, "sesion": self._ajuste_sesion, "correo_obligatorio": self._ajuste_obligatorio}.get(r.match_info["que"])
        if not f:
            raise Problema("Ese ajuste no existe.", 404)
        d = await cuerpo(r)
        if f == self._ajuste_obligatorio and self.a_quienes(d):
            await self.correo_funciona(r[PERSONA])
        self.p.anotar(r, "Cambia " + f(d))
        return web.json_response({"ok": True})

    def _ajuste_local(self, d):
        if d.get("activo") is False:
            if not self.proveedores(activos=True):
                raise Problema("Antes activa otra forma de entrar.", 409)
            if not self.a.uno("SELECT 1 FROM personas WHERE rol='admin' AND activa=1 AND clave<>?", EXTERNA):
                raise Problema("Hace falta una cuenta de administración con contraseña propia para no quedaros fuera si falla el proveedor.", 409)
        self.a.ajustar("solo_externos", d.get("activo") is False)
        return "la entrada con contraseña del portal"

    def _ajuste_direccion(self, d):
        v = corto(d, "direccion", "la dirección del portal", 300).rstrip("/")
        if v:
            try:
                u = urllib.parse.urlsplit(v)
                u.port
            except ValueError:
                u = None
            if not u or u.scheme not in ("http", "https") or not u.hostname or u.username or u.path or u.query or u.fragment or " " in v:
                raise Problema("Escribe solo el principio de la dirección, por ejemplo https://pupitre.micentro.cat")
        self.a.ajustar("direccion", v)
        self.vivos.clear()
        return "la dirección del portal"

    def _guardar_secreto(self, clave, d, campo, cambia_destino):
        """El secreto guardado no se envía a un servidor distinto de aquel para el que se escribió."""
        nuevo = d.get(campo)
        if nuevo is not None and (not isinstance(nuevo, str) or len(nuevo) > 2000 or not nuevo.isprintable()):
            raise Problema("Revisa la contraseña o el secreto.")
        if nuevo or d.get("quitar_" + campo) is True:
            self.secretos.poner(clave, nuevo or "")
        elif cambia_destino and self.secretos.leer(clave):
            raise Problema("Has cambiado el servidor o su comprobación. Escribe otra vez la contraseña o el secreto.", 409)

    def _ajuste_correo(self, d):
        if not d.get("servidor"):
            self.a.ajustar("correo", {})
            self.secretos.poner("correo", "")
            return "el envío de correo"
        antes = self.a.ajuste("correo") or {}
        cifrado = d.get("cifrado")
        if cifrado not in ("tls", "starttls", "no"):
            raise Problema("Elige cómo se cifra la conexión.")
        nodo, puerto = nodo_y_puerto(d, {"tls": 465, "starttls": 587, "no": 25}[cifrado])
        c = {"servidor": nodo, "puerto": puerto, "cifrado": cifrado, "usuario": corto(d, "usuario", "el usuario"), "remitente": correo_valido(d.get("remitente")), "ca": autoridad(d)}
        if cifrado == "no" and c["usuario"]:
            raise Problema("Sin cifrar no se envía la contraseña del correo. Elige TLS o STARTTLS.")
        self._guardar_secreto("correo", d, "clave", any(antes.get(k) != c[k] for k in ("servidor", "puerto", "cifrado", "ca")))
        self.a.ajustar("correo", c)
        return "el envío de correo"

    async def correo_probar(self, r):
        """Envía un correo de prueba: para"""
        para = correo_valido((await cuerpo(r)).get("para"))
        if not (self.a.ajuste("correo") or {}).get("servidor"):
            raise Problema("Configura antes el servidor de correo.", 409)
        await self.enviar(para, "Prueba de Pupitre", "Si lees esto, el portal ya puede enviar correos.")
        self.a.ajustar("correo_probado", self.a.ajuste("correo"))      # si luego se cambia algo, deja de coincidir y vuelve a estar sin probar
        return web.json_response({"ok": True})

    def _reparto(self, d, antes=None):
        """Lo común a todos: quién se da de alta solo y qué cuenta le toca."""
        cat, rol = d.get("categoria") or "general", d.get("rol") or ""
        if not isinstance(cat, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat):
            raise Problema("Revisa la categoría.")
        if rol not in ("",) + permisos.ROLES:
            raise Problema("Revisa el tipo de cuenta.")
        reglas = d.get("reglas") or []
        if not isinstance(reglas, list) or len(reglas) > 200 or not all(isinstance(x, dict) and x.get("rol", "") in ("",) + permisos.ROLES for x in reglas):
            raise Problema("Revisa las reglas.")
        tope = d.get("rol_maximo") or (antes or {}).get("rol_maximo") or "admin"
        if tope not in permisos.ROLES:
            raise Problema("Revisa el tipo de cuenta máximo.")
        for x, de in ((rol, "el tipo de cuenta por defecto"), *((x.get("rol", ""), f"la regla «{str(x.get('valor'))[:60]}»") for x in reglas)):
            if x and permisos.nivel(x) > permisos.nivel(tope):
                raise Problema(f"No cuadra: {de} da más de lo que permites como máximo. Sube el máximo o cambia ese tipo de cuenta.")
        res = {"alta": d.get("alta") is True, "mudanza": d.get("mudanza") is True, "recalcular": d.get("recalcular") is True, "categoria": cat, "categoria_atributo": corto(d, "categoria_atributo", "el atributo de la categoría"), "rol": rol, "rol_maximo": tope,
               "grupo": texto(d.get("grupo") or "", "el grupo", 30, vacio=True), "grupo_atributo": corto(d, "grupo_atributo", "el atributo del grupo"),
               "reglas": [{"valor": corto(x, "valor", "las reglas", 500, vacio=False), "rol": x.get("rol", ""), "grupo": texto(x.get("grupo") or "", "el grupo", 30, vacio=True)} for x in reglas], "ca": autoridad(d)}
        for k in ("categoria_patron", "grupo_patron"):
            res[k] = corto(d, k, "el patrón", 200)
            try:
                re.compile(res[k])
            except re.error:
                raise Problema("El patrón no está bien escrito.")
        dominios = d.get("dominios") or []
        dominios = dominios if isinstance(dominios, list) else re.split(r"[\s,;]+", str(dominios))
        res["dominios"] = list(dict.fromkeys(str(x).strip().lower().lstrip("@") for x in dominios if str(x).strip()))
        if len(res["dominios"]) > 50 or not all(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", x) for x in res["dominios"]):
            raise Problema("Revisa los dominios de correo, por ejemplo micentro.cat")
        return res

    async def _config(self, tipo, d, antes):
        c = self._reparto(d, antes)
        if tipo == "ldap":
            cifrado = d.get("cifrado")
            if cifrado not in ("ldaps", "starttls", "no"):
                raise Problema("Elige cómo se cifra la conexión.")
            nodo, puerto = nodo_y_puerto(d, 636 if cifrado == "ldaps" else 389)
            c |= {"servidor": nodo, "puerto": puerto, "cifrado": cifrado, "comprobar": d.get("comprobar") is not False, "cuenta": corto(d, "cuenta", "la cuenta de servicio", 500), "base": corto(d, "base", "la base de búsqueda", 500, vacio=False),
                  "filtro": externos.comprobar_filtro(corto(d, "filtro", "el filtro", 500) or "(&(objectClass=person)(uid={usuario}))", "usuario"), "base_grupos": corto(d, "base_grupos", "la base de grupos", 500)}
            c["filtro_grupos"] = externos.comprobar_filtro(corto(d, "filtro_grupos", "el filtro de grupos", 500) or "(member={dn})", "dn") if c["base_grupos"] else ""
            for k, defecto in (("id", "entryUUID"), ("usuario", "uid"), ("nombre", "cn"), ("correo", "mail"), ("grupos", "memberOf")):
                c["atributo_" + k] = corto(d, "atributo_" + k, "los atributos", 60) or defecto
            if not all(re.fullmatch(r"[A-Za-z0-9.;-]*", c[k]) for k in c if k.startswith("atributo_") or k.endswith("_atributo")):
                raise Problema("Los nombres de los atributos solo llevan letras, números, puntos y guiones.")
        elif tipo in ("google", "oidc"):
            c |= {"emisor": GOOGLE if tipo == "google" else direccion_segura(corto(d, "emisor", "el emisor", 500, vacio=False), "La dirección del emisor"), "cliente": corto(d, "cliente", "el identificador de cliente", 500, vacio=False),
                  "ambitos": "openid email profile" if tipo == "google" else corto(d, "ambitos", "los permisos que se piden", 300) or "openid email profile", "correo_fiable": tipo == "oidc" and d.get("correo_fiable") is True,
                  "campo_grupos": "" if tipo == "google" else corto(d, "campo_grupos", "el campo de grupos", 100)}
            if tipo == "google" and c["alta"] and not c["dominios"]:
                raise Problema("Escribe los dominios de tu centro. Si no, cualquier cuenta de Google podría entrar.")
            if "openid" not in c["ambitos"].split():
                raise Problema("Entre los permisos que se piden debe estar «openid».")
        else:
            c |= {"atributo_" + k: corto(d, "atributo_" + k, "los atributos") for k in ("id", "usuario", "nombre", "correo", "grupos")}
            c |= {"firmar": d.get("firmar") is True, "salir": d.get("salir") is not False, "metadatos_url": corto(d, "metadatos_url", "la dirección de los metadatos", 1000), "cert": antes.get("cert"), "idp": antes.get("idp"), "idp_cuando": time.time()}
            if c["metadatos_url"]:
                direccion_segura(c["metadatos_url"], "La dirección de los metadatos")
            xml = await externos.bajar("GET", c["metadatos_url"], c["ca"]) if c["metadatos_url"] else d.get("metadatos_xml")
            if xml or not c["idp"]:
                c["idp"] = await asyncio.to_thread(externos.leer_metadatos, xml)
        if c["reglas"] and not c.get("atributo_grupos") and not c.get("campo_grupos"):
            raise Problema("Google no dice a qué grupos pertenece cada persona: quita las reglas." if tipo == "google" else "Para usar reglas, escribe en qué atributo vienen los grupos.")
        return c

    async def proveedor_guardar(self, r):
        """Añade o cambia una forma de entrar: tipo, nombre, activo, ajustes, secreto"""
        d, i = await cuerpo(r), r.match_info.get("prov")
        v = self.proveedor(i) if i else None
        if i and not v:
            raise Problema("Ese proveedor no existe.", 404)
        tipo, aj = v["tipo"] if v else d.get("tipo"), d.get("ajustes")
        if tipo not in TIPOS:
            raise Problema("Elige el tipo de proveedor.")
        nombre, activo, antes = texto(d.get("nombre"), "el nombre", 40), d.get("activo") is True, v["ajustes"] if v else {}
        c = await self._config(tipo, aj if isinstance(aj, dict) else {}, antes)
        if tipo != "ldap" and activo:
            self._dir("")
        if v and not activo and self.a.ajuste("solo_externos") and len(self.proveedores(activos=True)) == 1 and v["activo"]:
            raise Problema("Es la única forma de entrar que queda. Activa antes la contraseña del portal.", 409)
        i = i or secrets.token_hex(5)
        if tipo == "saml" and not c["cert"]:
            clave, c["cert"] = await asyncio.to_thread(self._par_saml)
            self.secretos.poner("saml:" + i, clave)
        elif tipo != "saml":
            destino = ("servidor", "puerto", "cifrado", "comprobar", "ca") if tipo == "ldap" else ("emisor", "ca")
            self._guardar_secreto(i, d, "secreto", bool(v) and any(antes.get(k) != c[k] for k in destino))
        self.a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre, activo=excluded.activo, ajustes=excluded.ajustes", i, tipo, nombre, int(activo), json.dumps(c), time.time())
        self.vivos.pop(i, None)
        self.p.anotar(r, f"{'Cambia' if v else 'Añade'} la forma de entrar «{nombre}»")
        return web.json_response({"id": i}, status=200 if v else 201)

    @staticmethod
    def _par_saml():
        """Clave y certificado con los que el portal firma sus peticiones SAML."""
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization as s
        from cryptography.hazmat.primitives.asymmetric import rsa
        clave, n, ya = rsa.generate_private_key(65537, 2048), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Pupitre")]), datetime.datetime.now(datetime.UTC)
        cert = x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(clave.public_key()).serial_number(x509.random_serial_number()).not_valid_before(ya).not_valid_after(ya + datetime.timedelta(3650)).sign(clave, hashes.SHA256())
        return clave.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(), cert.public_bytes(s.Encoding.PEM).decode()

    async def proveedor_borrar(self, r):
        """Quita una forma de entrar y todos sus vínculos"""
        v = self.proveedor(r.match_info["prov"])
        if not v:
            raise Problema("Ese proveedor no existe.", 404)
        if self.a.ajuste("solo_externos") and v["activo"] and len(self.proveedores(activos=True)) == 1:
            raise Problema("Es la única forma de entrar que queda. Activa antes la contraseña del portal.", 409)
        self.a.hacer("DELETE FROM proveedores WHERE id=?", v["id"])
        self.vivos.pop(v["id"], None)
        for k in (v["id"], "saml:" + v["id"]):
            self.secretos.poner(k, "")
        self.p.anotar(r, f"Quita la forma de entrar «{v['nombre']}»")
        return web.json_response({"ok": True})

    async def proveedor_probar(self, r):
        """Comprueba la conexión. En un directorio, además, qué cuenta le tocaría a un usuario: usuario"""
        d, v = await cuerpo(r), self.proveedor(r.match_info["prov"])
        if not v:
            raise Problema("Ese proveedor no existe.", 404)
        if v["tipo"] == "saml":
            await asyncio.to_thread(self.cliente(v).ida, "prueba")
            return web.json_response({"bien": f"Configuración correcta. Se entra en {urllib.parse.urlsplit(v['ajustes']['idp']['url']).hostname}."})
        if v["tipo"] != "ldap":
            await self.cliente(v).configuracion()
            return web.json_response({"bien": "El proveedor responde y su configuración es correcta."})
        usuario = corto(d, "usuario", "el usuario", 128, vacio=False)
        ident = await self._ldap(v, usuario, None, probar=True)
        if not ident:
            return web.json_response({"mal": "El directorio responde, pero no encuentra a esa persona (o encuentra a varias)."})
        try:
            cat, grupo, rol, _ = self._toca(v["ajustes"], ident)
            toca = {"categoria": cat, "grupo": grupo, "rol": rol}
        except Problema:
            toca = None
        return web.json_response({"identidad": {k: ident[k] for k in ("externo", "usuario", "nombre", "correo", "grupos")}, "toca": toca})

    async def referencia(self, r):
        """Esta lista: todo lo que puedes pedir con una clave"""
        return web.json_response(self.lo_que_puede(r))

    async def descripcion(self, r):
        """La misma lista en formato OpenAPI, para generar programas o probarla con otras herramientas"""
        return web.json_response(openapi.describir(self.lo_que_puede(r), self.a.ajuste("direccion") or ""), dumps=lambda x: json.dumps(x, ensure_ascii=False, indent=1))

    def lo_que_puede(self, r):
        res, llave = [], r[PERSONA].get("llave")
        for x in r.app.router.routes():
            camino, rol = x.resource.canonical if x.resource else "", getattr(x.handler, "rol", None)
            if x.method == "HEAD" or not camino.startswith("/api/") or rol and not permisos.al_menos(r[PERSONA], rol):
                continue
            permiso = self.permiso_de(x.method, camino, x.handler)
            if llave and PERMISOS.index(permiso) > PERMISOS.index(llave["permiso"]):
                continue
            doc = NUCLEO.get((x.method, camino)) or (x.handler.__doc__ or "").strip().partition("\n")[0].rstrip(".")
            if (rol or camino == "/api/yo") and "(navegador)" not in doc and camino != "/api/clave" and not getattr(x.handler, "en_persona", False):
                res.append({"metodo": x.method, "ruta": camino, "rol": rol, "que": doc, "permiso": permiso})
        return sorted(res, key=lambda x: (x["ruta"], x["metodo"]))
