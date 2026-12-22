"""Claves de registro, claves de API, contraseña olvidada, correo y paso de una cuenta a otra. Es un trozo de la parte «acceso»."""
import asyncio, hashlib, json, logging, re, secrets, time
from aiohttp import web
from . import almacen, correo, permisos
from .almacen import EXTERNA, Problema, texto
from .web import API, GALLETA, PERSONA, cuerpo

log = logging.getLogger("vdi")
LETRAS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"       # sin las que se confunden al copiarlas de la pizarra
DIA = 86400


def huella(tipo, ficha):
    return hashlib.sha256(f"{tipo}:{ficha}".encode()).hexdigest()


def entero(v, campo, menor, mayor):
    if type(v) is not int or not menor <= v <= mayor:
        raise Problema(f"Revisa {campo}: entre {menor} y {mayor}.")
    return v


# Qué puede pedir una clave de API según su permiso, contado desde lo que ya puede su dueño. Lista de lo permitido: una ruta
# nueva queda fuera de las limitadas mientras no lo diga ella (web.con_clave) o esté aquí.
PERMISOS = ("lectura", "asistente", "todo")
E, D = "/api/escritorios", "/api/discos/{id}"
CON_LECTURA = {("GET", x) for x in ("/api/yo", "/api/estado", E + "/{id}/miniatura", D, "/api/tareas/{id}", "/api/asistencia", "/api/plantillas/{id}/detalle", "/api/acceso/rutas")}
CON_ASISTENTE = {("POST", E), ("POST", E + "/{id}/{accion}"), ("POST", D + "/puntos"), ("POST", "/api/plantillas"), ("POST", "/api/tareas"), ("PUT", "/api/tareas/{id}/archivos")}


class Cuentas:
    esquema_cuentas = """
CREATE TABLE IF NOT EXISTS fichas(huella TEXT PRIMARY KEY, tipo TEXT NOT NULL, persona INTEGER REFERENCES personas(id) ON DELETE CASCADE, datos TEXT NOT NULL, caduca REAL NOT NULL);
CREATE INDEX IF NOT EXISTS fichas_tipo ON fichas(tipo, caduca);
CREATE TABLE IF NOT EXISTS claves_api(
  id INTEGER PRIMARY KEY, huella TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL, final TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  creado REAL NOT NULL, caduca REAL NOT NULL, usada REAL);
CREATE TRIGGER IF NOT EXISTS claves_api_fuera AFTER UPDATE OF clave ON personas BEGIN DELETE FROM claves_api WHERE persona=NEW.id; DELETE FROM fichas WHERE persona=NEW.id; END;
CREATE TABLE IF NOT EXISTS inscripciones(
  id INTEGER PRIMARY KEY, clave TEXT UNIQUE NOT NULL, categoria TEXT NOT NULL, grupo TEXT NOT NULL, rol TEXT NOT NULL CHECK(rol IN('alumno','docente')),
  caduca REAL NOT NULL, maximo INTEGER NOT NULL, usos INTEGER NOT NULL DEFAULT 0, autor INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, creado REAL NOT NULL);
"""

    # Fichas de un solo uso: enlaces de correo, idas a un proveedor, códigos de mudanza. Solo se guarda su huella.
    def ficha_nueva(self, tipo, datos, dura, persona=None, ficha=None, unica=False):
        ficha = ficha or secrets.token_urlsafe(32)
        with self.a.cerrojo:
            self.a.hacer("DELETE FROM fichas WHERE caduca<?", time.time())
            if unica:
                self.a.hacer("DELETE FROM fichas WHERE tipo=? AND persona=?", tipo, persona)
            if persona is None:         # las piden desconocidos: con tope para que no llenen el disco
                self.a.hacer("DELETE FROM fichas WHERE tipo=? AND huella IN (SELECT huella FROM fichas WHERE tipo=? ORDER BY caduca DESC LIMIT -1 OFFSET 3000)", tipo, tipo)
            self.a.hacer("INSERT INTO fichas VALUES(?,?,?,?,?)", huella(tipo, ficha), tipo, persona, json.dumps(datos), time.time() + dura)
        return ficha

    def ficha_ver(self, tipo, ficha):
        f = self.a.uno("SELECT * FROM fichas WHERE huella=? AND tipo=? AND caduca>?", huella(tipo, ficha), tipo, time.time()) if isinstance(ficha, str) and len(ficha) < 200 else None
        return f and {**f, "datos": json.loads(f["datos"])}

    def ficha_usar(self, tipo, ficha):
        """La devuelve y la borra a la vez: dos peticiones simultáneas no pueden gastarla dos veces."""
        with self.a.cerrojo:
            f = self.ficha_ver(tipo, ficha)
            if f:
                self.a.hacer("DELETE FROM fichas WHERE huella=?", f["huella"])
            return f

    def frenar(self, *claves):
        falta = self.p.freno.espera(*claves)
        if falta:
            raise Problema(f"Demasiados intentos. Espera {int(falta) + 1} segundos.", 429)

    async def demostrar(self, r, d):
        """Antes de cambiar cómo se entra en la cuenta, la contraseña otra vez. Quien no la tiene acaba de entrar por su proveedor."""
        p = r[PERSONA]
        if p["clave"] == EXTERNA:
            return
        marca = "clave:" + p["usuario"]
        self.frenar(marca)
        if not isinstance(d.get("clave"), str) or not await self.p.con_cifrado(almacen.coincide, d["clave"][:1024], p["clave"]):
            self.p.freno.fallo(marca)
            raise Problema("La contraseña no es correcta.", 403)
        self.p.freno.acierto(marca)

    # Claves de registro
    def _inscripcion(self, clave):
        """La clave si se puede usar ahora. Deja de valer si quien la hizo ya no podría hacerla."""
        clave = re.sub(r"[^A-Z0-9]", "", clave.upper()) if isinstance(clave, str) and len(clave) < 40 else ""
        x = self.a.uno("SELECT * FROM inscripciones WHERE clave=? AND caduca>? AND usos<maximo", clave, time.time())
        autor = x and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", x["autor"])
        if not autor or not self._puede_inscribir(autor, x["categoria"], x["grupo"], x["rol"]):
            return None
        return {**x, "autor": autor}

    def _puede_inscribir(self, p, categoria, grupo, rol):
        if p["rol"] == "admin":
            return True
        if categoria != p["categoria"] or permisos.nivel(rol) >= permisos.nivel(p["rol"]):
            return False
        return p["rol"] == "gestor" or p["rol"] == "docente" and bool(self.a.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", p["id"], grupo))

    async def inscripciones(self, r):
        """Claves de registro que puedes gestionar"""
        p = r[PERSONA]
        l = self.a.todos("SELECT i.*, p.nombre autor_nombre FROM inscripciones i JOIN personas p ON p.id=i.autor ORDER BY i.id DESC LIMIT 500")
        return web.json_response([{**x, "vale": bool(self._inscripcion(x["clave"]))} for x in l if self._puede_inscribir(p, x["categoria"], x["grupo"], x["rol"])])

    async def inscripcion_nueva(self, r):
        """Crea una clave de registro: categoria, grupo, rol, dias, maximo"""
        d, p = await cuerpo(r), r[PERSONA]
        cat, grupo, rol = d.get("categoria") or p["categoria"], texto(d.get("grupo"), "el grupo", 30), d.get("rol")
        if rol not in ("alumno", "docente") or not isinstance(cat, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat):
            raise Problema("Revisa el tipo de cuenta y la categoría.")
        grupo = self.p.s.nombre_grupo(cat, grupo)
        if not self._puede_inscribir(p, cat, grupo, rol):
            raise Problema("Solo puedes crear claves para el alumnado de tus grupos." if p["rol"] == "docente" else "No puedes crear esa clave de registro.", 403)
        dias, maximo = entero(d.get("dias"), "los días", 1, 365), entero(d.get("maximo"), "el número de usos", 1, 1000)
        clave = "".join(secrets.choice(LETRAS) for _ in range(8))
        self.a.hacer("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,autor,creado) VALUES(?,?,?,?,?,?,?,?)", clave, cat, grupo, rol, time.time() + dias * DIA, maximo, p["id"], time.time())
        self.p.anotar(r, f"Crea una clave de registro para {grupo} ({rol}, {maximo} usos)")
        return web.json_response({"clave": clave}, status=201)

    async def inscripcion_borrar(self, r):
        """Anula una clave de registro"""
        x = self.a.uno("SELECT * FROM inscripciones WHERE id=?", int(r.match_info["iid"]))
        if not x or not self._puede_inscribir(r[PERSONA], x["categoria"], x["grupo"], x["rol"]):
            raise Problema("Esa clave de registro no existe.", 404)
        self.a.hacer("DELETE FROM inscripciones WHERE id=?", x["id"])
        self.p.anotar(r, f"Anula una clave de registro de {x['grupo']}")
        return web.json_response({"ok": True})

    async def _pedir_inscripcion(self, r, d):
        marca = "ip:registro:" + self.p.direccion(r)
        self.frenar(marca)
        x = self._inscripcion(d.get("clave"))
        if not x:
            self.p.freno.fallo(marca)
            raise Problema("Esa clave de registro no existe o ya no vale. Pide otra a tu docente.", 404)
        return x

    async def registro_mirar(self, r):
        """Qué cuenta crea una clave de registro: clave"""
        x = await self._pedir_inscripcion(r, await cuerpo(r))
        alta, normas = self.ficha_ver("alta", r.cookies.get("vdi_alta")), self.p.por_nombre["personas"]
        return web.json_response({"grupo": x["grupo"], "rol": x["rol"], "politica": normas.explicar(normas.politica(x["categoria"], x["rol"])), "categoria": self.a.uno("SELECT nombre FROM categorias WHERE id=?", x["categoria"])["nombre"],
                                  "externo": alta and {"nombre": alta["datos"]["ident"]["nombre"], "correo": alta["datos"]["ident"]["correo"]}})

    async def registro(self, r):
        """Crea tu cuenta con una clave de registro: clave, nombre, usuario, nueva"""
        d = await cuerpo(r)
        x = await self._pedir_inscripcion(r, d)
        falta = self.bloqueo({"rol": x["rol"], "categoria": x["categoria"]})
        if falta:
            raise Problema(falta, 503)
        for y in self.p.partes:
            y.antes_de_crear(x["autor"], "persona", {"rol": x["rol"], "grupo": x["grupo"], "categoria": x["categoria"], "nombre": d.get("nombre"), "usuario": d.get("usuario")})
        ident = None
        if d.get("externo") is True:
            alta = self.ficha_usar("alta", r.cookies.get("vdi_alta"))
            if not alta or not self.proveedor(alta["datos"]["prov"], activo=True):
                raise Problema("Ha pasado demasiado tiempo. Vuelve a entrar con tu cuenta externa.", 409)
            ident = alta["datos"]
        elif self.a.ajuste("solo_externos"):
            raise Problema("Aquí se entra con una cuenta externa. Pulsa su botón en la página de entrada y luego escribe la clave de registro.", 409)
        else:
            almacen.validar_clave(d.get("nueva"))
            self.p.por_nombre["personas"].exigir_a(x["categoria"], x["rol"], str(d.get("usuario") or "").strip(), d["nueva"])

        def alta_nueva():
            with self.transaccion():
                if self.a.hacer("UPDATE inscripciones SET usos=usos+1 WHERE id=? AND usos<maximo", x["id"]).rowcount != 1:
                    raise Problema("Esa clave de registro ya no admite más cuentas. Pide otra a tu docente.", 409)
                if ident:
                    pid = self.crear_externa(ident["prov"], ident["ident"], x["categoria"], x["grupo"], x["rol"], d.get("nombre"))
                else:
                    pid = self.a.crear_persona(d.get("usuario"), d.get("nombre"), x["grupo"], x["rol"], d.get("nueva"), x["categoria"])[0]
                if x["rol"] == "docente":
                    self.a.hacer("INSERT OR IGNORE INTO docencia VALUES(?,?)", pid, x["grupo"])
                return pid
        pid = await self.p.con_cifrado(alta_nueva)
        self.a.anotar(self.a.uno("SELECT usuario FROM personas WHERE id=?", pid)["usuario"], f"Se registra en {x['grupo']} con una clave de {x['autor']['usuario']}")
        res = self.p.con_sesion(r, pid)
        res.del_cookie("vdi_alta", path="/api/acceso")
        return res

    # Claves de API
    def portador(self, ficha):
        if not ficha.startswith("pup_") or len(ficha) > 100:
            return None
        k = self.a.uno("SELECT id, persona, usada, nombre, final, permiso FROM claves_api WHERE huella=? AND caduca>?", huella("api", ficha), time.time())
        p = k and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", k["persona"])
        if not p or not permisos.al_menos(p, "docente"):
            return None
        if time.time() - (k["usada"] or 0) > 60:
            self.a.hacer("UPDATE claves_api SET usada=? WHERE id=?", time.time(), k["id"])
        return {**p, "llave": {x: k[x] for x in ("id", "nombre", "final", "permiso")}}

    @staticmethod
    def permiso_de(metodo, ruta, handler):
        """El permiso más corto con el que una clave puede pedir esa ruta."""
        x = ("GET" if metodo == "HEAD" else metodo, ruta)
        return "lectura" if x in CON_LECTURA else "asistente" if x in CON_ASISTENTE else getattr(handler, "con_clave", "todo")

    def al_pedir(self, r, p):
        permiso, ruta, i = p["llave"]["permiso"], r.match_info.route.resource, r.match_info
        if permiso == "todo" or not ruta:
            return
        if PERMISOS.index(self.permiso_de(r.method, ruta.canonical, i.handler)) > PERMISOS.index(permiso) or i.get("accion", "encender") not in ("encender", "apagar"):
            raise Problema("Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso.", 403)
        # Lo propio, sí. En lo de otra persona, mirar y encender: un aviso escondido en una pantalla no debe bastar para tocar las demás.
        if r.method not in ("GET", "HEAD") and i.get("id") and "/tareas/" not in ruta.canonical and i.get("accion") != "encender":
            self.propio_o_concedido(p, self.a.escritorio(i["id"]))

    def propio_o_concedido(self, p, e):
        self.p.puede(p, e)
        if e["dueno"] != p["id"] and not any(x.concede(p, e) for x in self.p.partes):
            err = Problema("Es el escritorio de otra persona: con esta clave solo se puede mirar y encender. Hace falta un permiso, que se da en el portal.", 403)
            err.mas = {"falta_permiso": e["id"]}
            raise err

    def antes_de_crear(self, persona, tipo, datos):
        if not persona or (persona.get("llave") or {}).get("permiso") != "asistente":
            return
        if tipo == "plantilla":
            self.propio_o_concedido(persona, self.a.escritorio(datos["escritorio"]))
        elif tipo == "escritorio" and datos["dueno"] != persona["id"]:
            raise Problema("Con esta clave solo se crean escritorios propios. Para el alumnado, prepara la clase y apruébala en el portal.", 403)

    async def claves_api(self, r):
        """Tus claves de API, sin su valor"""
        return web.json_response(self.a.todos("SELECT id, nombre, final, permiso, creado, caduca, usada FROM claves_api WHERE persona=? ORDER BY id DESC", r[PERSONA]["id"]))

    async def clave_api_nueva(self, r):
        """Crea una clave de API: nombre, dias, permiso (lectura, asistente o todo), clave (tu contraseña)"""
        d, p = await cuerpo(r), r[PERSONA]
        nombre, dias = texto(d.get("nombre"), "el nombre", 40), entero(d.get("dias"), "los días", 1, 365)
        permiso = d.get("permiso", "todo")
        if permiso not in PERMISOS:
            raise Problema("Elige qué puede hacer la clave.")
        await self.demostrar(r, d)
        if self.a.uno("SELECT COUNT(*) n FROM claves_api WHERE persona=? AND caduca>?", p["id"], time.time())["n"] >= 10:
            raise Problema("Ya tienes diez claves. Anula alguna antes.", 409)
        ficha = "pup_" + secrets.token_urlsafe(32)
        self.a.hacer("INSERT INTO claves_api(huella,nombre,final,permiso,persona,creado,caduca) VALUES(?,?,?,?,?,?,?)", huella("api", ficha), nombre, ficha[-4:], permiso, p["id"], time.time(), time.time() + dias * DIA)
        self.p.anotar(r, f"Crea la clave de API «{nombre}» (…{ficha[-4:]}), permiso «{permiso}»")
        return web.json_response({"clave": ficha}, status=201)

    async def clave_api_borrar(self, r):
        """Anula una clave de API"""
        x = self.a.uno("SELECT nombre FROM claves_api WHERE id=? AND persona=?", int(r.match_info["kid"]), r[PERSONA]["id"])
        if not x:
            raise Problema("Esa clave no existe.", 404)
        self.a.hacer("DELETE FROM claves_api WHERE id=?", int(r.match_info["kid"]))
        self.p.anotar(r, f"Anula la clave de API «{x['nombre']}»")
        return web.json_response({"ok": True})

    # Correo: contraseña olvidada y cambio de dirección
    def hay_correo(self):
        return bool((self.a.ajuste("correo") or {}).get("servidor") and self.a.ajuste("direccion"))

    async def enviar(self, para, asunto, *lineas):
        try:
            await asyncio.to_thread(correo.enviar, self.a.ajuste("correo"), self.secretos.leer("correo"), para, asunto, "\n\n".join(lineas) + "\n")
        except Problema:
            self.correo_mal = time.time()
            raise
        self.correo_mal = 0

    # Correo obligatorio. Se pide al entrar, nunca a administración, se puede dejar para luego unos días y no se pide si el correo no sale: nadie se queda fuera por él.
    correo_mal, GRACIA = 0, 7 * DIA

    def debe_correo(self, p):
        return not p["correo"] and p["rol"] != "admin" and p["rol"] in (self.a.ajuste("correo_obligatorio") or ()) and self.hay_correo()

    def falta_correo(self, p):
        return bool(self.debe_correo(p) and p["correo_pedido"] and p["correo_luego"] < time.time() and time.time() - self.correo_mal > 3600 and not p.get("llave"))

    async def correo_luego(self, r):
        """Deja para luego poner tu correo, si aún hay días"""
        p = r[PERSONA]
        if time.time() > (p["correo_pedido"] or time.time()) + self.GRACIA:
            raise Problema("Ya no se puede dejar para luego. Si no te llega el enlace, pide a tu docente que ponga tu correo.", 409)
        self.a.hacer("UPDATE personas SET correo_luego=? WHERE id=?", time.time() + DIA / 2, p["id"])
        return web.json_response({"ok": True})
    correo_luego.previa = True

    async def correo_funciona(self, p):
        """Antes de pedírselo a los demás, uno de prueba a quien lo activa."""
        if not self.hay_correo():
            raise Problema("Configura antes el servidor de correo y la dirección del portal.", 409)
        if not p["correo"]:
            raise Problema("Pon antes tu correo en «Mi cuenta»: así compruebas que los enlaces llegan.", 409)
        await self.enviar(p["correo"], "Correo obligatorio en Pupitre", "Has activado el correo obligatorio. Si lees esto, los enlaces de confirmación llegan.")

    @staticmethod
    def a_quienes(d):
        l = d.get("roles")
        if not isinstance(l, list) or any(x not in permisos.ROLES[:3] for x in l):
            raise Problema("Elige a qué tipos de cuenta se pide. A administración nunca se le exige.")
        return [x for x in permisos.ROLES if x in l]

    def _ajuste_obligatorio(self, d):
        l = self.a_quienes(d)
        self.a.ajustar("correo_obligatorio", l)
        self.a.hacer("UPDATE personas SET correo_pedido=NULL, correo_luego=0 WHERE rol NOT IN(SELECT value FROM json_each(?))", json.dumps(l))      # si se vuelve a activar, con sus días enteros
        return "a quién se pide el correo"

    def _segundo_plano(self, corutina):
        async def f():
            try:
                await corutina
            except Problema as err:
                log.warning("correo sin enviar: %s", err)
            except Exception:
                log.exception("correo")
        t = asyncio.create_task(f())
        self.pendientes.add(t)
        t.add_done_callback(self.pendientes.discard)

    async def recuperar(self, r):
        """Pide un enlace para poner otra contraseña: cuenta (usuario o correo)"""
        cuenta = str((await cuerpo(r)).get("cuenta", "")).strip()[:254]
        if not self.hay_correo():
            raise Problema("Este portal no envía correos. Pide una contraseña nueva a tu docente.", 409)
        marca = "ip:recuperar:" + self.p.direccion(r)
        self.frenar(marca)
        self.p.freno.fallo(marca)
        self._segundo_plano(self._mandar_enlaces(cuenta))       # la respuesta sale igual y a la vez, exista o no la cuenta
        return web.json_response({"ok": True})

    async def _mandar_enlaces(self, cuenta):
        l = self.a.todos("SELECT * FROM personas WHERE (usuario=? OR correo=? COLLATE NOCASE) AND correo<>'' AND activa=1 AND clave<>? LIMIT 5", cuenta, cuenta, EXTERNA) if cuenta else []
        for p in l:
            marca = f"recuperar:{p['id']}"
            if p["rol"] != "admin" and self.a.ajuste("solo_externos") or self.p.freno.espera(marca):
                continue
            self.p.freno.fallo(marca)
            f = self.ficha_nueva("clave", {}, 1800, p["id"], unica=True)
            await self.enviar(p["correo"], "Contraseña nueva en Pupitre", f"Hola, {p['nombre']}:", f"Para poner otra contraseña a la cuenta «{p['usuario']}», abre este enlace antes de 30 minutos. Solo sirve una vez.",
                              f"{self.a.ajuste('direccion')}/#recuperar/{f}", "Si no lo has pedido tú, no hagas nada: tu contraseña sigue siendo la misma.")

    def _ficha_mala(self, r):
        """Una ficha buena no se frena nunca: son 256 bits al azar y nadie la acierta probando. Lo que se frena es seguir preguntando."""
        marca = "ip:ficha:" + self.p.direccion(r)
        self.frenar(marca)
        self.p.freno.fallo(marca)

    async def recuperar_poner(self, r):
        """Pone la contraseña nueva: ficha (la del enlace), nueva"""
        d = await cuerpo(r)
        if not (f := self.ficha_ver("clave", d.get("ficha"))):
            self._ficha_mala(r)
            raise Problema("El enlace ya no vale. Pide otro.", 410)
        almacen.validar_clave(d.get("nueva"))
        if self.a.uno("SELECT 1 FROM personas WHERE id=?", f["persona"]):
            await self.p.con_cifrado(self.a.exigir, f["persona"], d["nueva"])     # antes de gastar el enlace: si no cumple las normas, se puede escribir otra
        f = self.ficha_usar("clave", d["ficha"])
        p = f and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1 AND clave<>?", f["persona"], EXTERNA)
        if not p:
            raise Problema("El enlace ya no vale. Pide otro.", 410)
        await self.p.con_cifrado(self.a.poner_clave, p["id"], d["nueva"])       # cierra sesiones y anula sus claves de API
        self.a.hacer("DELETE FROM fichas WHERE persona=?", p["id"])
        self.a.anotar(p["usuario"], "Recupera su contraseña por correo")
        return web.json_response({"usuario": p["usuario"]})

    async def cuenta(self, r):
        """Tu correo, tus cuentas externas vinculadas y las que puedes vincular"""
        espera = self.a.uno("SELECT datos FROM fichas WHERE tipo='correo' AND persona=? AND caduca>?", r[PERSONA]["id"], time.time())
        p = r[PERSONA]
        l = self.a.todos("SELECT i.proveedor, i.cuando, v.nombre, v.tipo, v.activo FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? ORDER BY v.nombre", p["id"])
        ya = {x["proveedor"] for x in l}
        return web.json_response({"correo": p["correo"], "con_clave": p["clave"] != EXTERNA, "puede_correo": self.hay_correo(), "esperando": json.loads(espera["datos"])["correo"] if espera else "",
                                  "luego": (p["correo_pedido"] or 0) + self.GRACIA if self.debe_correo(p) else None, "vinculadas": l,
                                  "vinculables": [{"id": v["id"], "nombre": v["nombre"], "tipo": v["tipo"]} for v in self.proveedores(activos=True) if v["id"] not in ya]})

    cuenta.previa = True

    async def correo_cambiar(self, r):
        """Cambia tu correo: correo, clave (tu contraseña). Vale cuando abres el enlace que se envía"""
        d, p = await cuerpo(r), r[PERSONA]
        nuevo = correo.direccion(d.get("correo"), vacio=True)
        await self.demostrar(r, d)
        if not nuevo:
            self.a.hacer("UPDATE personas SET correo='' WHERE id=?", p["id"])
            self.p.anotar(r, "Quita su correo")
            return web.json_response({"ok": True, "enviado": False})
        if not self.hay_correo():
            raise Problema("Este portal no envía correos. Pide a quien gestiona las cuentas que ponga tu dirección.", 409)
        marca = f"correo:{p['id']}"
        self.frenar(marca)
        self.p.freno.fallo(marca)
        f = self.ficha_nueva("correo", {"correo": nuevo}, 86400, p["id"], unica=True)
        try:
            await self.enviar(nuevo, "Confirma tu correo en Pupitre", f"Hola, {p['nombre']}:", f"Abre este enlace para usar esta dirección en la cuenta «{p['usuario']}». Vale 24 horas.",
                              f"{self.a.ajuste('direccion')}/#correo/{f}", "Si no lo has pedido tú, no hagas nada.")
        except Problema:
            self.a.hacer("DELETE FROM fichas WHERE persona=? AND tipo='correo'", p["id"])
            if not self.debe_correo(p):
                raise
            return web.json_response({"ok": True, "enviado": False, "fallo": True})     # se le estaba exigiendo: pasa sin él
        return web.json_response({"ok": True, "enviado": True})
    correo_cambiar.previa = True

    async def correo_confirmar(self, r):
        """Confirma un correo: ficha (la del enlace)"""
        f = self.ficha_usar("correo", (await cuerpo(r)).get("ficha"))
        if not f:
            self._ficha_mala(r)
            raise Problema("El enlace ya no vale. Vuelve a escribir tu correo en «Mi cuenta».", 410)
        self.a.hacer("UPDATE personas SET correo=? WHERE id=?", f["datos"]["correo"], f["persona"])
        self.a.anotar(self.a.uno("SELECT usuario FROM personas WHERE id=?", f["persona"])["usuario"], "Confirma su correo")
        return web.json_response({"ok": True})

    # Mudanza: lo de una cuenta pasa a otra de la misma categoría
    async def mudanza_salida(self, r):
        """Código de una hora para pasar lo tuyo a otra cuenta: clave (tu contraseña)"""
        await self.demostrar(r, await cuerpo(r))
        f = self.ficha_nueva("mudanza", {}, 3600, r[PERSONA]["id"], unica=True)
        self.p.anotar(r, "Pide un código para pasar sus cosas a otra cuenta")
        return web.json_response({"codigo": f}, status=201)

    def _origen(self, r, d, usar=False):
        a, marca = r[PERSONA], f"mudanza:{r[PERSONA]['id']}"
        self.frenar(marca)
        codigo = d.get("codigo").strip() if isinstance(d.get("codigo"), str) else None
        f = (self.ficha_usar if usar else self.ficha_ver)("mudanza", codigo)
        de = f and self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", f["persona"])
        if not de:
            self.p.freno.fallo(marca)
            raise Problema("Ese código no existe o ha caducado. Pide otro desde la otra cuenta.", 404)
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
        return de, es, ps

    async def mudanza_mirar(self, r):
        """Qué pasaría a tu cuenta con un código: codigo"""
        de, es, ps = self._origen(r, await cuerpo(r))
        return web.json_response({"nombre": de["nombre"], "usuario": de["usuario"], "escritorios": [e["nombre"] + (" (en la papelera)" if e["estado"] == "papelera" else "") for e in es], "plantillas": [p["nombre"] for p in ps]})

    async def mudanza_entrada(self, r):
        """Trae a tu cuenta lo de otra: codigo"""
        d, a = await cuerpo(r), r[PERSONA]
        with self.transaccion():                # si algo lo impide, el código se conserva y no se mueve nada
            de, es, ps = self._origen(r, d, usar=True)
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
        self.p.anotar(r, f"Trae lo de la cuenta {de['usuario']}: {len(es)} escritorios y {len(ps)} plantillas")
        return web.json_response({"escritorios": len(es), "plantillas": len(ps)})
