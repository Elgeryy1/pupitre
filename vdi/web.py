"""Servidor web: sesiones, permisos, API y pantalla por WebSocket."""
import asyncio, collections, concurrent.futures, contextlib, fcntl, functools, hashlib, hmac, ipaddress, json, logging, math, os, pathlib, secrets, socket, time
from urllib.parse import urlsplit
from aiohttp import WSMsgType, web
from . import partes, permisos
from .almacen import EXTERNA, Almacen, NoArranca, Problema, clave_temporal, coincide
from .hardware import SIN
from .motor import Motor
from .rfb import Filtro, Raro
from .servicio import CPUS, FABRICA, RAMS, Servicio

log = logging.getLogger("vdi")
WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
GALLETA, MARCA = "vdi_sesion", "X-Pupitre-Sesion"
EQUIPO = "vdi_equipo"       # firma de que en este navegador ya entró alguien: no abre nada, solo evita que le frenen los fallos de otros
BASE, BASES_DE_ANTES = "base-debian13-xfce-2.qcow2", ("base-debian13-xfce-1.qcow2",)      # la 2 trae sonido
VEDADO = {"clave", "ver_como", "condiciones_aceptar", "aviso_visto", "entregar", "pedir_ayuda", "leidos", "programa", "rdp", "enlace"}          # nombres de funciones que administración no puede usar mientras ve el portal como otra persona
HILOS = 64                  # para lo que bloquea. Casi todo es esperar a libvirt o al disco, no calcular
PORTAL = web.AppKey("portal", object)
CAMBIA = web.ResponseKey("cambia", dict)        # cabeceras de seguridad distintas solo en esa respuesta; None quita la cabecera
PERSONA = web.RequestKey("persona", object)
MOTIVO = web.RequestKey("motivo", object)       # por qué no se le deja, si se sabe
ENTRA = web.RequestKey("entra", dict)           # {proveedor}: la sesión que se va a abrir viene de otra web o de un directorio
API = web.RequestKey("api", bool)               # llega con una clave de API, no con la sesión del navegador
CABECERAS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
                               "media-src 'self'; connect-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}


class Freno:
    """Tras varios fallos seguidos, espera creciente por usuario y por dirección. Una hora sin fallos lo borra."""
    def __init__(self):
        self.f = {}

    def espera(self, *claves):
        return max((max(0, self.f.get(c, (0, 0))[1] - time.monotonic()) for c in claves), default=0)

    def fallo(self, *claves):
        if len(self.f) > 5000:                  # se olvida lo más antiguo, no los frenos en vigor
            for c in sorted(self.f, key=lambda c: self.f[c][1:])[:1000]:
                del self.f[c]
        for c in claves:
            n, hasta = self.f.get(c, (0, 0, 0))[0] + 1, self.f.get(c, (0, 0, 0))[2]
            if time.monotonic() - hasta > 3600:
                n = 1
            limite = 30 if c.startswith("ip:") else 20 if c.startswith("t:") else math.inf if c.startswith("de:") else 5      # un aula entera puede salir por una sola dirección
            self.f[c] = (n, time.monotonic() + (0 if n < limite else min(300, 2 ** min(9, n - limite + 1))), time.monotonic())

    def acierto(self, *claves):
        for c in claves:
            self.f.pop(c, None)

    def perdonar(self, suyos, de_todos):
        """Quien acierta retira de la cuenta de su dirección los fallos que puso con su propio usuario, y ninguno más."""
        n, _, cuando = self.f.pop(suyos, (0, 0, 0))
        if n and de_todos in self.f and time.monotonic() - cuando <= 3600:
            quedan, hasta, ultimo = self.f[de_todos]
            self.f[de_todos] = (max(0, quedan - n), hasta, ultimo)


def proxys(t):
    """VDI_PROXY: direcciones o redes, separadas por comas, de los proxys que hay delante del portal."""
    return [ipaddress.ip_network(x.strip(), strict=False) for x in t.split(",") if x.strip()]


# Las galletas no distinguen puertos: una web servida desde esta misma máquina, como la de un escritorio, no puede leer la nuestra (HttpOnly) pero sí
# plantar otra con el mismo nombre para que alguien use sin saberlo la cuenta de otro. Por eso la página guarda aparte, donde solo llega su origen,
# una señal de cuál es su sesión, y la manda en una cabecera.
def marca(ficha):
    """Señal de una sesión. No sirve para entrar ni para averiguar la ficha."""
    return hashlib.sha256(b"marca:" + ficha.encode()).hexdigest()[:24]


def fichas(r):
    """Todas las que trae el navegador. Las de camino más largo van primero: la nuestra, que vale para todo «/», es la última."""
    trozos = (x.strip().partition("=") for c in r.headers.getall("Cookie", ()) for x in c.split(";"))
    return [v.strip('"') for k, _, v in trozos if k == GALLETA]


def ficha_de(r):
    """La sesión de este navegador; si la página dice cuál es la suya, esa o ninguna."""
    todas, quiere = fichas(r), r.headers.get(MARCA)
    return next((f for f in todas if marca(f) == quiere), None) if quiere else todas[-1] if todas else None


def segura(r):
    return r.secure or r.headers.get("X-Forwarded-Proto") == "https"


def publica(p):
    return {k: p[k] for k in ("id", "usuario", "nombre", "grupo", "rol", "cambiar", "categoria", "activa")}


async def cuerpo(r):
    try:
        d = await r.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        d = None
    if not isinstance(d, dict):
        raise Problema("Petición no válida.")
    return d


class Conexion:
    """Una pantalla abierta. Lo que envía el navegador se lee mensaje a mensaje: quien no manda, no teclea."""
    def __init__(self, persona, e, escribe=None, filtro=None, enlace=False):
        self.persona, self.e, self.escribe, self.enlace = persona, e, escribe, enlace     # enlace: llega sin cuenta, con un enlace directo
        self.anuncio = "Abre la pantalla de"        # cómo queda en la Actividad cuando no es la propia; None si ya lo apunta quien la abre
        self.propia, self.fin = persona["id"] == e["dueno"] and not persona.get("suplente"), asyncio.Event()      # viendo como otra persona, se mira pero no se toca
        self.filtro = filtro or Filtro(self.propia)     # el de los programas de escritorio está en spice.py

    def mandar(self, si):
        if dato := self.filtro.mandar(si):
            self.escribe.write(dato)

    def compartir(self, si):
        if self.escribe and (dato := self.filtro.compartir(si)):        # con un programa de escritorio lo hace spice.Agente
            self.escribe.write(dato)


def sin_mando(rol):
    """Con una clave de API no se crea ni se asciende a quien manda: una robada daría una cuenta que sigue ahí al retirarla."""
    if permisos.al_menos({"rol": rol}, "gestor"):
        raise Problema("Con una clave de API solo se crean cuentas de alumnado y docentes.", 403)


class Portal:
    def __init__(self, datos, servicio):
        self.datos, self.s, self.a, self.m, self.tls = datos, servicio, servicio.a, servicio.m, None
        self.freno, self.cifrado, self.fotos = Freno(), asyncio.Semaphore(2), {}
        self.probando, self.camara, self.posando = collections.Counter(), asyncio.Semaphore(2), {}
        self.abiertas, self.proxys = set(), []
        self.carpeta = datos / "capturas"
        self.carpeta.mkdir(mode=0o700, exist_ok=True)
        servicio.olvidar = self.olvidar
        self.partes = servicio.partes = partes.cargar(self)
        servicio.m.adornos = [x.dominio for x in self.partes]
        self.por_nombre = {type(x).__module__.rsplit(".", 1)[1]: x for x in self.partes}

    # Código de instalación: solo lo puede leer quien tiene la cuenta del servidor
    def codigo(self):
        ruta = self.datos / "codigo-instalacion"
        if self.a.hay_admin():
            ruta.unlink(missing_ok=True)
            return None
        if not ruta.exists():
            with os.fdopen(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write("-".join(f"{secrets.randbelow(10000):04}" for _ in range(4)) + "\n")
        return ruta.read_text().strip()

    async def con_cifrado(self, f, *args):
        async with self.cifrado:
            return await asyncio.to_thread(f, *args)

    def con_sesion(self, r, persona, res=None):
        """Siempre una sesión nueva: la que trajera el navegador se cierra."""
        self.a.cerrar_sesion(ficha_de(r))
        ficha = self.a.abrir_sesion(persona)
        res = res or web.json_response({"ok": True, "marca": marca(ficha)})
        for x in self.partes:
            x.al_entrar(r, persona, ficha)
        res.set_cookie(GALLETA, ficha, max_age=self.por_nombre["acceso"].duracion(), httponly=True, samesite="Strict", path="/", secure=segura(r))
        return res

    def persona_de(self, r):
        """Quién hace la petición, por su clave de API o por su sesión. Si algo le impide usar el portal, nadie."""
        ficha = r.headers.get("Authorization", "")
        r[API] = ficha[:7].lower() == "bearer "
        if r[API]:
            p = next(({"suplente": None, **y} for x in self.partes if (y := x.portador(ficha[7:].strip()))), None)
        else:
            p = self.a.de_sesion(ficha_de(r))
        r[MOTIVO] = self.bloqueo(p) if p else None
        return None if r[MOTIVO] else p

    # A quien administra viendo como otra persona no se le piden sus condiciones ni se le cierra la vuelta.
    def bloqueo(self, p):
        return None if p.get("suplente") else next((y for x in self.partes if (y := x.bloqueo(p))), None)

    def pendiente(self, p):
        return None if p.get("suplente") else next((y for x in self.partes if (y := x.pendiente(p))), None)

    def cambiar_dueno(self, e, nuevo, creador=None):
        """Un escritorio pasa a otra persona. Cada parte retira lo que era del dueño anterior: enlaces, despliegue, reservas, redes."""
        self.s.exige(e["id"], "cambios")
        for x in self.partes:
            x.al_cambiar_dueno(e, nuevo)
        self.a.hacer("UPDATE escritorios SET dueno=?, creador=?, visto=NULL WHERE id=?", nuevo, creador, e["id"])
        self.cortar(e["id"])

    def cortar(self, i):
        for c in self.abiertas:
            if c.e["id"] == i:
                c.fin.set()

    def trasladar(self, p, nueva):
        """Lo que pierde quien cambia de categoría, se cambie a mano o lo diga el directorio. Va en la transacción de quien llama."""
        for t in ("secundarios", "docencia"):
            self.a.hacer(f"DELETE FROM {t} WHERE persona=?", p["id"])
        self.a.hacer("DELETE FROM compartido WHERE con='persona' AND valor=?", str(p["id"]))
        if p["rol"] != "admin":         # las plantillas se las lleva: la categoría que deja ya no las ve
            permisos.dejar_de_compartir(self.a, "plantilla", "plantillas", p["id"], p["categoria"])
        for x in self.partes:
            x.al_cambiar_categoria(p, nueva)

    def anotar(self, r, que):
        p = r[PERSONA]
        self.a.anotar(p["suplente"] or p["usuario"], que + (f" (viendo como {p['usuario']})" if p["suplente"] else ""), self.llave(p))

    @staticmethod
    def llave(p):
        """Con qué clave de API llega, para la Actividad: su nombre y cómo acaba. Nunca la clave."""
        k = p.get("llave")
        return k and f"{k['nombre']} (…{k['final']})"

    def direccion(self, r):
        """Desde dónde llega. La cabecera la puede escribir cualquiera: solo vale lo que añade un proxy declarado."""
        ip = str(r.remote or "")
        try:
            for otra in reversed([x.strip() for v in r.headers.getall("X-Forwarded-For", ()) for x in v.split(",")]):
                if not any(ipaddress.ip_address(ip) in p for p in self.proxys):
                    break
                ip = str(ipaddress.ip_address(otra))
        except ValueError:
            pass
        return ip

    def _firma(self, persona):
        if not (sello := self.a.ajuste("sello_equipos")):
            self.a.ajustar("sello_equipos", sello := secrets.token_hex(32))
        return f"{persona}." + hmac.new(sello.encode(), str(persona).encode(), hashlib.sha256).hexdigest()

    def equipo(self, r):
        """Quién entró por última vez en este navegador, o None."""
        x = r.cookies.get(EQUIPO, "")
        quien = x.partition(".")[0]
        return int(quien) if quien.isascii() and quien.isdigit() and len(quien) < 13 and x.isascii() and hmac.compare_digest(x, self._firma(int(quien))) else None

    # Acceso
    async def yo(self, r):
        p = r[PERSONA]
        res = {"configurado": self.a.hay_admin(), "persona": publica(p) if p else None, "pendiente": self.pendiente(p) if p else None}
        # A quien no se le deja entrar ahora, como en mantenimiento, no se le ofrece seguir con su sesión: la página lo intentaría sin fin.
        if not r[API] and not r[MOTIVO] and (f := ficha_de(r) if p else next((f for f in reversed(fichas(r)) if self.a.de_sesion(f)), None)):
            if p:
                res["marca"] = marca(f)
            elif r.headers.get(MARCA):          # hay una sesión, pero no es la que abrió esta página: que lo decida la persona
                res["otra"] = {**{k: v for k, v in self.a.de_sesion(f).items() if k in ("nombre", "usuario")}, "marca": marca(f)}
        for x in self.partes:
            x.al_presentar(p, res)
        return web.json_response(res)

    async def configurar(self, r):
        d = await cuerpo(r)
        if self.a.hay_admin():
            raise Problema("El portal ya está configurado.", 409)
        if self.freno.espera("configurar"):
            raise Problema("Demasiados intentos. Espera un momento.", 429)
        limpio = "".join(c for c in str(d.get("codigo", "")) if c in "0123456789")
        if not hmac.compare_digest(limpio, self.codigo().replace("-", "")):
            self.freno.fallo("configurar")
            raise Problema("El código de instalación no es correcto.", 403)
        pid = await self.con_cifrado(self.a.crear_primer_admin, d.get("usuario"), d.get("nombre"), d.get("clave"))
        self.codigo()
        self.a.anotar(self.a.uno("SELECT usuario FROM personas WHERE id=?", pid)["usuario"], "Configura el portal")
        return self.con_sesion(r, pid)

    async def entrar(self, r):
        d = await cuerpo(r)
        u = str(d.get("usuario", "")).strip().lower()[:64]
        desde = self.direccion(r)
        ip, suyos = "ip:" + desde, f"de:{u}@{desde}"
        claves = (f"u:{u}@{desde}", "t:" + u, ip)      # que otro falle con tu usuario desde otro sitio tarda más en frenarte a ti
        falta, equipo = self.freno.espera(*claves), self.equipo(r)
        if falta and equipo:            # navegador conocido: tiene su propia cuenta, de cinco fallos, y no paga los de los demás
            suya = self.a.uno("SELECT usuario FROM personas WHERE id=?", equipo) == {"usuario": u}
            falta = self.freno.espera(f"eq:{equipo}", *([] if suya else claves[:2]))
        if falta:
            raise Problema(f"Demasiados intentos. Espera {int(falta) + 1} segundos.", 429)
        clave = d.get("clave") if isinstance(d.get("clave"), str) and len(d["clave"]) <= 1024 else ""
        if self.probando[u] >= 3 or self.probando[ip] >= 40:       # a la vez: si no, cien intentos simultáneos pasarían antes del primer fallo
            raise Problema("Demasiados intentos a la vez. Espera un momento.", 429)
        for c in (u, ip):
            self.probando[c] += 1
        try:
            p = await self.con_cifrado(self.a.comprobar, u, clave)
            if p and p["rol"] != "admin" and self.a.ajuste("solo_externos"):
                p = None                    # administración entra siempre con su contraseña: si no, un proveedor caído la dejaría fuera
            for x in self.partes:
                p = p or await x.identificar(u, clave)
        except Problema:                    # directorio caído: también cuenta, pero no frena a toda el aula
            self.freno.fallo(*claves[:2], *([f"eq:{equipo}"] if equipo else []))
            raise
        finally:
            for c in (u, ip):
                self.probando[c] -= 1
                if not self.probando[c]:
                    del self.probando[c]
        if not p:
            self.freno.fallo(*claves, suyos, *([f"eq:{equipo}"] if equipo else []))
            raise Problema("Usuario o contraseña incorrectos.", 401)
        self.freno.acierto(*claves[:2])
        self.freno.perdonar(suyos, ip)
        if self.bloqueo(p):
            raise Problema(self.bloqueo(p), 503)
        self.a.anotar(p["usuario"], "Entra")
        if p.get("proveedor"):
            r[ENTRA] = {"proveedor": p["proveedor"]}
        res = self.con_sesion(r, p["id"])
        res.set_cookie(EQUIPO, self._firma(p["id"]), max_age=180 * 86400, httponly=True, samesite="Strict", path="/api/entrar", secure=segura(r))
        return res

    async def salir(self, r):
        ir = await self.por_nombre["acceso"].salida_de(r[PERSONA])
        self.a.cerrar_sesion(ficha_de(r))
        res = web.json_response({"ok": True, **({"ir": ir} if ir else {})})
        res.del_cookie(GALLETA, path="/")
        return res

    async def clave(self, r):
        d, p = await cuerpo(r), r[PERSONA]
        if p["clave"] == EXTERNA:
            raise Problema("Entras con una cuenta externa. Su contraseña se cambia donde te la dieron.", 409)
        marca = "clave:" + p["usuario"]
        if self.freno.espera(marca):
            raise Problema("Demasiados intentos. Espera un momento.", 429)
        if not isinstance(d.get("actual"), str) or not await self.con_cifrado(coincide, d["actual"], p["clave"]):
            self.freno.fallo(marca)
            raise Problema("La contraseña actual no es correcta.", 403)
        if d.get("nueva") == d["actual"]:
            raise Problema("La contraseña nueva debe ser distinta.")
        await self.con_cifrado(self.a.poner_clave, p["id"], d.get("nueva"))
        self.anotar(r, "Cambia su contraseña")
        return self.con_sesion(r, p["id"])

    # Estado completo de la página, según el rol
    async def estado(self, r):
        p = r[PERSONA]
        (donde, args), (cuales, mas) = permisos.alcance(p), self.alcance(p)
        filas = self.a.todos("SELECT e.*, p.nombre dueno_nombre, p.grupo, p.categoria, t.nombre plantilla_nombre FROM escritorios e "
                             "JOIN personas p ON p.id=e.dueno JOIN plantillas t ON t.id=e.plantilla "
                             f"WHERE e.estado<>'papelera' AND {cuales} ORDER BY p.categoria, p.grupo, p.nombre, e.creado", *mas)
        campos = ("id", "nombre", "dueno", "dueno_nombre", "grupo", "categoria", "plantilla", "plantilla_nombre", "ram", "cpu", "red", "estado", "aviso", "creado", "visto", "creador", "version", "disco", "edita")
        res = {"escritorios": [{**{k: e[k] for k in campos}, "mirando": self.s.mirando.get(e["id"], 0)} for e in filas]}
        res["plantillas"] = [{**{k: t[k] for k in ("id", "nombre", "detalle", "estado", "creado", "usos", "dueno", "activa", "version", "portada")},
                              "fabrica": t["id"] == FABRICA, "mia": self.gobierna_plantilla(p, t)}
                             for t in self.a.todos("SELECT t.*, (SELECT COUNT(*) FROM escritorios WHERE plantilla=t.id AND estado<>'papelera') usos "
                                                   "FROM plantillas t WHERE estado NOT IN('papelera','convertida') ORDER BY creado")
                             if permisos.accesible(self.a, p, "plantilla", t["id"], t["dueno"])]
        res["rams"], res["cpus"] = RAMS, CPUS
        if permisos.al_menos(p, "docente"):
            res["personas"] = [publica(x) for x in self.a.todos(f"SELECT p.* FROM personas p WHERE {donde} ORDER BY p.categoria, p.grupo, p.nombre", *args)]
            res["categorias"] = self.a.todos("SELECT * FROM categorias WHERE ? OR id=? ORDER BY nombre", int(p["rol"] == "admin"), p["categoria"])
            res["docencia"] = [x["grupo"] for x in self.a.todos("SELECT grupo FROM docencia WHERE persona=? ORDER BY grupo", p["id"])]
            res["grupos"] = permisos.grupos_que_lleva(self.a, p)
            disco = await asyncio.to_thread(self.m.espacio)
            res["recursos"] = {"ram_uso": self.s.ram_en_uso(), "ram_max": self.s.ram_max, "disco_libre": disco["libre"] >> 30 << 30, "rams": RAMS, "cpus": CPUS}
        for x in self.partes:
            x.estado(p, res)
        return web.json_response(res)

    def alcance(self, p):
        """Como permisos.alcance, pero de escritorios («e» y «p»): añade los que cada parte concede."""
        donde, args = permisos.alcance(p)
        for x in self.partes:
            if mas := x.ademas(p):
                donde, args = f"({donde} OR {mas[0]})", args + list(mas[1])
        return donde, args

    def puede(self, p, e, que="ver"):
        donde, args = self.alcance(p)
        if not e or e["estado"] == "papelera" or not self.a.uno(f"SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND {donde}", e["id"], *args):
            raise Problema("Ese escritorio no existe.", 404)      # no se revela si es de otra persona
        for x in self.partes:
            x.al_usar(p, e, que)

    def suyo(self, r, que=None):
        e = self.a.escritorio(r.match_info["id"])
        self.puede(r[PERSONA], e, que or r.match_info.get("accion") or {"DELETE": "borrar", "GET": "ver"}.get(r.method, "cambiar"))
        return e

    def gobierna_plantilla(self, p, t):
        """Editar, compartir o borrar: quien la hizo, admin, o el gestor de su categoría."""
        if t["id"] == SIN:
            return False
        if p["rol"] == "admin" or t["dueno"] is not None and t["dueno"] == p["id"] and permisos.al_menos(p, "docente"):
            return True
        return p["rol"] == "gestor" and t["dueno"] is not None and permisos.alcanza(self.a, p, t["dueno"])

    def usable(self, p, t):
        """Plantilla con la que esa persona puede crear escritorios."""
        x = self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista' AND activa=1", t if isinstance(t, str) else "")
        if not x or not permisos.accesible(self.a, p, "plantilla", x["id"], x["dueno"]):
            raise Problema("Elige una plantilla disponible.")
        return x

    def dueno(self, e):
        return self.a.uno("SELECT usuario FROM personas WHERE id=?", e["dueno"])["usuario"]

    async def crear(self, r):
        d, p = await cuerpo(r), r[PERSONA]
        dueno = d.get("dueno", p["id"])
        if type(dueno) is not int or not 0 < dueno < 2**63 or not permisos.alcanza(self.a, p, dueno):
            raise Problema("Elige a quién pertenece.")
        if d.get("medio") is not None:
            d["plantilla"] = SIN            # disco vacío que se instala desde un medio: lo revisa «equipos» en al_crear
        else:
            self.usable(p, d.get("plantilla"))
        e = self.s.crear(d.get("nombre"), dueno, d.get("plantilla"), d.get("ram"), d.get("cpu"), d.get("red"), d.get("encender") is True, p, d)
        self.anotar(r, f"Crea «{e['nombre']}» para {self.dueno(e)}")
        return web.json_response({"id": e["id"]}, status=201)

    async def accion(self, r):
        e, que = self.suyo(r), r.match_info["accion"]
        verbos = {"encender": "Inicia", "apagar": "Para", "forzar": "Fuerza la parada de", "reiniciar": "Reinicia", "reset": "Fuerza el reinicio de", "restaurar": "Restaura"}
        if que not in verbos:
            raise Problema("Acción desconocida.", 404)
        if que == "apagar" and e["estado"] == "listo":
            await self.capturar(e)          # así la tarjeta enseña cómo se dejó
        if que == "forzar":
            self.s.apagar(e["id"], True)
        else:
            getattr(self.s, que)(e["id"])
        self.anotar(r, f"{verbos[que]} «{e['nombre']}» de {self.dueno(e)}")
        return web.json_response({"ok": True})

    async def borrar(self, r):
        e, p = self.suyo(r), r[PERSONA]
        if p["rol"] == "alumno" and e["creador"] != p["id"]:
            raise Problema("Este escritorio te lo ha dado tu docente: solo se puede eliminar desde su cuenta.", 403)
        self.s.borrar(e["id"], p)
        self.anotar(r, f"Elimina «{e['nombre']}» de {self.dueno(e)}")
        return web.json_response({"ok": True})

    async def clase(self, r):
        d = await cuerpo(r)
        self.usable(r[PERSONA], d.get("plantilla"))
        lista, fallos = await self.s.preparar_clase(d.get("grupo"), d.get("nombres"), d.get("plantilla"), d.get("ram"),
                                                    d.get("cpu"), d.get("red"), d.get("encender") is True, r[PERSONA], d)
        self.anotar(r, f"Prepara la clase «{d['grupo']}», {len(lista)} personas" + (f" y {len(fallos)} fallos" if fallos else ""))
        return web.json_response({"personas": lista, "fallos": fallos})

    async def grupo(self, r):
        d = await cuerpo(r)
        res = self.s.sobre_grupo(str(d.get("grupo", "")), d.get("accion"), r[PERSONA], d.get("categoria"))
        self.anotar(r, f"Grupo «{d.get('grupo')}», orden de {d['accion']} a {res['hechos']} escritorios")
        return web.json_response(res)

    async def persona_nueva(self, r):
        d, yo = await cuerpo(r), r[PERSONA]
        if d.get("rol") not in permisos.ROLES or yo["rol"] != "admin" and permisos.nivel(d["rol"]) >= permisos.nivel(yo["rol"]):
            raise Problema("No puedes crear ese tipo de cuenta.", 403)
        if r[API]:
            sin_mando(d["rol"])
        categoria = d.get("categoria") or yo["categoria"] if yo["rol"] == "admin" else yo["categoria"]
        if not isinstance(categoria, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", categoria):
            raise Problema("Revisa el tipo de cuenta y la categoría.")
        d["grupo"] = self.s.nombre_grupo(categoria, d.get("grupo"), vacio=True)
        for x in self.partes:
            x.antes_de_crear(yo, "persona", {**d, "categoria": categoria})
        pid, temporal = await self.con_cifrado(self.a.crear_persona, d.get("usuario"), d.get("nombre"), d.get("grupo"), d.get("rol"), None, categoria)
        usuario = self.a.uno("SELECT usuario FROM personas WHERE id=?", pid)["usuario"]
        self.anotar(r, f"Crea la cuenta {usuario} ({d['rol']})")
        return web.json_response({"id": pid, "nombre": d["nombre"], "usuario": usuario, "clave": temporal}, status=201)

    def otra(self, r):
        p = self.a.uno("SELECT * FROM personas WHERE id=?", int(r.match_info["pid"]))
        if not p:
            raise Problema("Esa cuenta no existe.", 404)
        if p["id"] == r[PERSONA]["id"]:
            raise Problema("No puedes hacer esto con tu propia cuenta.", 409)
        if not permisos.manda_sobre(self.a, r[PERSONA], p):
            raise Problema("Esa cuenta no existe.", 404)
        return p

    def con_clave_propia(self, p):
        """Una contraseña de aquí no sirve a quien entra con su cuenta externa: solo le cerraría el paso con «cámbiala». Si ya no tiene por dónde entrar, sí."""
        if p["clave"] == EXTERNA and "acceso" in self.por_nombre and self.a.uno("SELECT 1 FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? AND v.activo=1", p["id"]):
            raise Problema(f"{p['nombre']} entra con una cuenta externa. Su contraseña se cambia donde se la dieron.", 409)

    async def persona_clave(self, r):
        p, temporal = self.otra(r), clave_temporal()
        self.con_clave_propia(p)
        await self.con_cifrado(self.a.poner_clave, p["id"], temporal, True)
        self.anotar(r, f"Renueva la contraseña de {p['usuario']}")
        return web.json_response({"nombre": p["nombre"], "usuario": p["usuario"], "clave": temporal})

    def quitar_persona(self, p, heredero=None):
        self.a.sin_escritorios(p["id"])
        for x in self.partes:
            x.al_borrar_persona(p, heredero)
        self.a.borrar_persona(p["id"], heredero)

    async def persona_borrar(self, r):
        p = self.otra(r)
        self.quitar_persona(p, r[PERSONA]["id"])
        self.anotar(r, f"Elimina la cuenta {p['usuario']}")
        return web.json_response({"ok": True})

    async def plantilla_nueva(self, r):
        d, p = await cuerpo(r), r[PERSONA]
        e = self.a.escritorio(str(d.get("escritorio", "")))
        if not e or not permisos.alcanza(self.a, p, e["dueno"]):
            raise Problema("Ese escritorio no existe.", 404)
        async with self.s.hueco(e["volumen"], True):        # que no quepa se dice ahora; al llegarle el turno se vuelve a mirar
            pass
        self.s.guardar_plantilla(e["id"], d.get("nombre"), d.get("detalle"), p)
        self.anotar(r, f"Guarda la plantilla «{d['nombre']}»")
        return web.json_response({"ok": True}, status=202)


    # Pantalla
    async def miniatura(self, r):
        e = self.suyo(r)
        hora, foto = self.fotos.get(e["id"], (0, None))
        if e["estado"] != "listo":
            ruta = self.carpeta / (e["id"] + ".jpg")
            foto = ruta.read_bytes() if ruta.exists() else None
        elif time.monotonic() - hora > 4:
            foto = await self.capturar(e)
        if not foto:
            return web.Response(status=204)
        return web.Response(body=foto, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def capturar(self, e):
        """Quien la pide mientras otra está en marcha espera a esa misma."""
        t = self.posando.get(e["id"])
        if not t:
            t = self.posando[e["id"]] = asyncio.create_task(self._capturar(e))
            t.add_done_callback(lambda _: self.posando.pop(e["id"], None))
        return await asyncio.shield(t)

    async def _capturar(self, e):
        foto = None
        try:
            async with self.camara:
                foto = await asyncio.to_thread(self.m.miniatura, e["uuid"])
        except Exception as err:
            log.info("miniatura %s: %s", e["id"], err)
        x = self.a.escritorio(e["id"])
        if not x or (x["estado"], x["generacion"]) != ("listo", e["generacion"]):
            return None                     # se restauró o borró mientras tanto: no se guarda
        if len(self.fotos) > 200:
            self.fotos.clear()
        self.fotos[e["id"]] = (time.monotonic(), foto)
        if foto:
            (self.carpeta / (e["id"] + ".jpg")).write_bytes(foto)
        return foto

    def olvidar(self, i):
        self.fotos.pop(i, None)
        (self.carpeta / (i + ".jpg")).unlink(missing_ok=True)

    def repasar(self, *cuales):
        """Vuelve a decidir quién manda y quién sigue dentro. Se llama cada pocos segundos y al cambiar algo."""
        for c in cuales or list(self.abiertas):
            try:
                self.puede(c.persona, self.a.escritorio(c.e["id"]), "seguir")
                c.mandar(all(x.manda(c) for x in self.partes))
                c.compartir("portapapeles" not in self.s.sin(c.e["id"]))
            except Problema:
                c.fin.set()

    async def pantalla(self, r):
        e = self.suyo(r, "abrir")
        for x in self.partes:
            x.antes_de_ver(r[PERSONA], e, "navegador")

        def sigue():
            p = self.persona_de(r)
            try:
                return p and self.puede(p, self.a.escritorio(e["id"]), "seguir") or p
            except Problema:                    # ya no es suyo, está oculto o ha ido a la papelera
                return None
        return await self.puente(r, e, r[PERSONA], sigue)

    @contextlib.contextmanager
    def dentro(self, c):
        """Apunta una pantalla abierta mientras dure, sea en el navegador o con otro programa."""
        i, m = c.e["id"], self.s.mirando
        if m.get(i, 0) >= 6:
            raise Problema("Hay demasiadas conexiones a este escritorio.", 429)
        m[i] = m.get(i, 0) + 1
        self.abiertas.add(c)
        try:
            if c.propia:
                self.a.hacer("UPDATE escritorios SET visto=? WHERE id=?", time.time(), i)
            if c.anuncio and (c.enlace or not c.propia):
                self.a.anotar("enlace directo" if c.enlace else c.persona.get("suplente") or c.persona["usuario"], f"{c.anuncio} {self.dueno(c.e)}", self.llave(c.persona))
            self.repasar(c)
            for x in self.partes:
                x.al_abrir_pantalla(c)
            yield c
        finally:
            self.abiertas.discard(c)
            m[i] -= 1
            for x in self.partes:
                x.al_cerrar_pantalla(c)

    async def vigilar(self, c, sigue):
        """Vuelve cuando hay que cortar: cerrar sesión o perder la cuenta corta también la pantalla."""
        while not c.fin.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(c.fin.wait(), 4)
            p = sigue()
            if not p:
                return
            c.persona = p
            self.repasar(c)

    async def puente(self, r, e, persona, sigue, protocolos=(), enlace=False):
        """Une el navegador con la pantalla de la máquina. sigue(): la persona, o None para cortar."""
        if self.s.mirando.get(e["id"], 0) >= 6:
            raise Problema("Hay demasiadas conexiones a este escritorio.", 429)
        fd = await asyncio.to_thread(self.m.pantalla, e["uuid"])
        if fd is None:
            raise Problema("El escritorio está apagado.", 409)
        lee, escribe = await asyncio.open_connection(sock=socket.socket(fileno=fd))
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=2 * 2**20, compress=False, protocols=protocolos)
        try:
            await ws.prepare(r)
        except BaseException:
            escribe.close()
            raise
        c = Conexion(persona, e, escribe, enlace=enlace)

        async def hacia_navegador():
            while dato := await lee.read(65536):
                await ws.send_bytes(dato)

        async def hacia_maquina():
            async for m in ws:
                if m.type != WSMsgType.BINARY:
                    break
                for i in range(0, len(m.data), 4096):       # a trozos: un mensaje enorme no puede parar a los demás
                    try:
                        dato = c.filtro.pasar(m.data[i:i + 4096])
                    except Raro as err:
                        return log.info("pantalla %s: %s", e["id"], err)
                    if dato:
                        escribe.write(dato)
                        await escribe.drain()
                    if len(m.data) > 4096:
                        await asyncio.sleep(0)
        tareas = []
        try:
            with self.dentro(c):
                tareas = [asyncio.create_task(x) for x in (hacia_navegador(), hacia_maquina(), self.vigilar(c, sigue))]
                await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tareas:
                t.cancel()
            await asyncio.gather(*tareas, return_exceptions=True)
            if dato := c.filtro.mandar(False):  # sin teclas pegadas al irse con una pulsada
                escribe.write(dato)
            escribe.close()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws


def en_persona(f):
    """Lo que cambia cómo se entra en una cuenta no se hace con una clave de API: si se filtra, no debe poder quedarse con la cuenta."""
    @functools.wraps(f)
    async def g(r):
        if r[API]:
            raise Problema("Esto solo se puede hacer desde el portal, no con una clave de API.", 403)
        return await f(r)
    g.en_persona = True
    return g


def con_clave(permiso):
    """Desde qué permiso de clave de API se puede pedir una ruta: «lectura» o «asistente». Las que no lo dicen exigen «todo»."""
    def poner(f):
        f.con_clave = permiso
        return f
    return poner


def solo(rol, f):
    @functools.wraps(f)
    async def g(r):
        p = r[PERSONA]
        if not p:
            raise Problema(r[MOTIVO] or "Entra con tu cuenta.", 503 if r[MOTIVO] and r[API] else 401)
        if p["suplente"] and (f.__name__ in VEDADO or getattr(f, "en_persona", False)):
            raise Problema("Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.", 403)
        if p["cambiar"] and f.__name__ != "clave":
            raise Problema("Cambia antes tu contraseña.", 403)
        if not getattr(f, "previa", f.__name__ == "clave") and (falta := r.app[PORTAL].pendiente(p)):
            err = Problema("Hay algo que debes aceptar en el portal antes de seguir.", 403)
            err.mas = {"pendiente": falta}
            raise err
        if not permisos.al_menos(p, rol):
            raise Problema("No tienes permiso.", 403)
        return await f(r)
    g.rol = rol
    return g


@web.middleware
async def guardia(request, handler):
    r = request
    api = r.path.startswith("/api/")
    r[PERSONA] = r[MOTIVO] = None
    try:
        if api:
            r[PERSONA] = r.app[PORTAL].persona_de(r)
            if r[API] and r[PERSONA]:
                for x in r.app[PORTAL].partes:
                    x.al_pedir(r, r[PERSONA])
        # Una clave de API no la manda el navegador por su cuenta: no hay petición cruzada que temer.
        de_fuera = getattr(r.match_info.handler, "de_fuera", False)
        # Donde el navegador lo dice (HTTPS), nada de la API se pide desde otro origen, aunque sea otro puerto de esta máquina.
        if api and not r[API] and not de_fuera and r.headers.get("Sec-Fetch-Site") in ("same-site", "cross-site") and r.headers.get("Sec-Fetch-Mode") != "navigate":
            raise Problema("Origen no permitido.", 403)
        if api and not r[API] and not de_fuera and (r.method not in ("GET", "HEAD") or r.path.endswith("/pantalla") or r.headers.get("Upgrade", "").lower() == "websocket"):
            origen = r.headers.get("Origin")
            if not origen or urlsplit(origen).netloc != r.host:
                raise Problema("Origen no permitido.", 403)
            if r.method == "POST" and r.content_type != "application/json":
                raise Problema("Petición no válida.", 415)
        return await handler(r)
    except Problema as err:
        return web.json_response({"error": str(err), **getattr(err, "mas", {})}, status=err.codigo)
    except (web.HTTPException, ConnectionResetError):
        raise
    except Exception:
        log.exception("%s %s", r.method, r.path)
        return web.json_response({"error": "Algo ha fallado en el servidor. Inténtalo de nuevo."}, status=500)


async def cabeceras(r, res):
    res.headers.update({k: v for k, v in {**CABECERAS, **res.get(CAMBIA, {})}.items() if v})
    tls = r.app[PORTAL].tls
    if tls and tls.hsts and r.secure:
        res.headers["Strict-Transport-Security"] = "max-age=2592000"
    res.headers.setdefault("Cache-Control", "no-store" if r.path.startswith("/api/") else "no-cache")


def pagina(nombre):
    async def f(_):
        return web.FileResponse(WEB / nombre)
    return f


def con_hilos():
    """Los de fábrica son el número de procesadores más 4: con órdenes, tareas y copias a la vez se acaban, y entonces no entra nadie."""
    asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(HILOS, "portal"))


def en_uso(datos):
    """Un solo portal por carpeta de datos: dos a la vez se pisarían los escritorios. Se suelta al cerrarlo, también si se cae."""
    llave = open(datos / ".en-uso", "w")
    try:
        fcntl.flock(llave, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        llave.close()
        err = NoArranca(f"Ya hay otro portal en marcha con los datos de {datos}. Para ese antes de iniciar este.")
        err.codigo = 75             # se reintenta: puede ser el de antes, que está terminando de cerrarse
        raise err from None
    return llave


def montar(datos, motor=None, tls=None, proxys=(), **opciones):
    datos = pathlib.Path(datos)
    datos.mkdir(mode=0o700, parents=True, exist_ok=True)
    llave = en_uso(datos)
    s = Servicio(Almacen(str(datos / "portal.db")), motor or Motor(), **opciones)
    p = Portal(datos, s)
    p.tls, p.proxys = tls, list(proxys)
    app = web.Application(middlewares=[guardia], client_max_size=256 * 1024)
    app[PORTAL] = p
    app.on_response_prepare.append(cabeceras)
    g, d, ge, _ = (functools.partial(solo, x) for x in permisos.ROLES)
    app.add_routes([
        web.get("/api/yo", p.yo), web.post("/api/configurar", p.configurar), web.post("/api/entrar", p.entrar), web.post("/api/salir", p.salir),
        web.post("/api/clave", g(p.clave)), web.get("/api/estado", g(p.estado)),
        web.post("/api/escritorios", g(p.crear)), web.post("/api/escritorios/{id}/{accion}", g(p.accion)),
        web.delete("/api/escritorios/{id}", g(p.borrar)), web.get("/api/escritorios/{id}/miniatura", g(p.miniatura)),
        web.get("/api/escritorios/{id}/pantalla", g(p.pantalla)),
        web.post("/api/clase", d(p.clase)), web.post("/api/grupo", d(p.grupo)),
        web.post("/api/personas", ge(p.persona_nueva)), web.post(r"/api/personas/{pid:\d{1,12}}/clave", d(en_persona(p.persona_clave))),
        web.delete(r"/api/personas/{pid:\d{1,12}}", ge(p.persona_borrar)),
        web.post("/api/plantillas", d(p.plantilla_nueva)),
        web.get("/", pagina("index.html")), web.get("/consola", pagina("consola.html")), web.static("/web", WEB)])
    for x in p.partes:
        app.add_routes(x.rutas())

    async def vida(_):
        await asyncio.to_thread(s.m.preparar)
        antes = s.a.uno("SELECT volumen FROM plantillas WHERE id=?", FABRICA)
        if antes and antes["volumen"] in BASES_DE_ANTES and await asyncio.to_thread(s.m.existe_disco, BASE):
            # Como cualquier versión nueva: cada escritorio sigue con la suya hasta que se restaure, y la vieja se borra cuando no la use nadie.
            s.a.a_la_vez(("UPDATE plantillas SET volumen=?, version=version+1 WHERE id=?", BASE, FABRICA), ("INSERT OR IGNORE INTO sobrantes VALUES(?)", antes["volumen"]))
        if not antes and await asyncio.to_thread(s.m.existe_disco, BASE):
            s.a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado) VALUES(?,?,?,?,'lista',?)", FABRICA, "Debian 13 de clase",
                      "Escritorio en español con Firefox, LibreOffice, Geany y Python.", BASE, time.time())
        # La plantilla de fábrica es de todo el profesorado mientras nadie decida otra cosa.
        if not s.a.ajuste("fabrica_compartida"):
            for rol in ("docente", "gestor"):
                s.a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','rol',?)", rol)
            s.a.ajustar("fabrica_compartida", True)
        p.codigo()
        for x in p.partes:
            await x.abrir()
        await s.retomar()

        async def repetir(x):
            while True:
                await asyncio.sleep(x.cada)
                try:
                    await x.tarea()
                except Exception:
                    log.exception("tarea de %s", type(x).__module__)
        ts = [asyncio.create_task(s.vigilar())] + [asyncio.create_task(repetir(x)) for x in p.partes if x.cada]
        yield
        for t in ts:
            t.cancel()
        await asyncio.gather(*ts, return_exceptions=True)
        for x in p.partes:
            await x.cerrar()
        if s.tareas:
            await asyncio.wait(s.tareas, timeout=20)
        llave.close()
    app.cleanup_ctx.append(vida)
    return app
