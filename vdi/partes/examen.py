"""Modo examen: durante un rato, los escritorios de un grupo o de un despliegue tienen límites que pone el servidor.

El reloj es la hora de la base de datos, no un contador: si el portal se reinicia, el examen sigue por donde iba. Los límites se
consultan en memoria (self.dentro) porque se preguntan en cada petición; self.cargar() la rehace tras cada cambio.
No es un sistema contra las trampas: no sabe nada del móvil ni del ordenador desde el que se conecta cada persona."""
import asyncio, functools, json, logging, time, uuid
from xml.etree import ElementTree
from aiohttp import web
import libvirt
from . import Parte, examen_video
from .entradas import Corte
from .. import permisos
from ..almacen import Problema, texto
from ..rfb import Filtro
from ..servicio import DE_PASO
from ..web import PERSONA, cuerpo, solo

log = logging.getLogger("vdi")
# Examen: programado, marcha, cerrando (ya no entra nadie más), acabado. Cada puesto: dentro, cerrando (se para y se guarda), hecho.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS examenes(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', autor INTEGER, autor_nombre TEXT NOT NULL,
  tipo TEXT NOT NULL, valor TEXT NOT NULL, nombre TEXT NOT NULL, plantilla TEXT NOT NULL DEFAULT '', empieza REAL NOT NULL, minutos INTEGER NOT NULL,
  permite TEXT NOT NULL, al_acabar TEXT NOT NULL, encender INTEGER NOT NULL DEFAULT 0, grabar INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL DEFAULT 'programado',
  aviso TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '', creado REAL NOT NULL, acabado REAL);
CREATE TABLE IF NOT EXISTS examen_extra(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, persona INTEGER NOT NULL, minutos INTEGER NOT NULL, PRIMARY KEY(examen,persona));
CREATE TABLE IF NOT EXISTS examen_puestos(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, fin REAL NOT NULL, fase TEXT NOT NULL DEFAULT 'dentro', bloqueado INTEGER NOT NULL DEFAULT 0, cortada INTEGER NOT NULL DEFAULT 0, guardado INTEGER NOT NULL DEFAULT 0,
  aviso TEXT NOT NULL DEFAULT '', entro REAL, salio REAL, cortes INTEGER NOT NULL DEFAULT 0, cerrado REAL,
  visto REAL, conservar TEXT NOT NULL DEFAULT '', conserva TEXT NOT NULL DEFAULT '', PRIMARY KEY(examen,escritorio));
CREATE INDEX IF NOT EXISTS examen_puestos_de ON examen_puestos(persona);
CREATE TABLE IF NOT EXISTS examen_intentos(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, persona INTEGER NOT NULL, que TEXT NOT NULL,
  veces INTEGER NOT NULL DEFAULT 1, ultimo REAL NOT NULL, PRIMARY KEY(examen,persona,que));
""" + examen_video.ESQUEMA
PERMISOS = ("portapapeles", "archivos", "sonido", "usb", "programa", "rdp", "enlace", "otros")
CORTA = {"todo": (), "practicas": ("network",), "nada": ("network", "udp")}         # tarjetas que se desenchufan: la de internet y las de las redes de prácticas
FUERA = {"portapapeles": "copiar y pegar con el equipo de fuera", "archivos": "recibir ni entregar archivos", "sonido": "el sonido", "usb": "conectar aparatos USB",
         "programa": "abrirlo con el programa de escritorio", "rdp": "abrirlo con escritorio remoto", "enlace": "entrar con un enlace directo"}
TOCAR = {"cambiar": "Cambiar el escritorio", "restaurar": "Restaurar el escritorio", "borrar": "Eliminar el escritorio"}
INTENTOS = {**TOCAR, "otro": "Usar otro escritorio", "crear": "Crear otro escritorio", "programa": "Abrirlo con el programa de escritorio", "rdp": "Abrirlo con escritorio remoto",
            "enlace": "Entrar con un enlace directo", "archivos": "Entregar archivos", "ssh": "Entrar por SSH", "web": "Ver la web de un escritorio"}
QUIETO, VIVO, IDOS = ("apagado", "error"), ("listo", "arrancando", "apagando"), ("papelera", "desechando", "borrando")
MAX_MIN, TARDE, REPITE, VECES = 600, 30 * 60, 30, 3     # minutos; s que puede empezar tarde si el portal estaba parado; s para contar otro intento; veces que se prueba a guardar


def hora(t):
    return time.strftime("%H:%M", time.localtime(t))


def entero(x, desde, hasta, que):
    if type(x) is not int or not desde <= x <= hasta:
        raise Problema(f"Revisa {que}: entre {desde} y {hasta} minutos.")
    return x


def enchufar(motor, identidad, fuera):
    """Desenchufa, con la máquina en marcha, las tarjetas de los tipos de «fuera» y enchufa las demás. Es QEMU quien deja de pasar tramas:
    dentro no se puede deshacer, y las conexiones que hubiera abiertas también se quedan sin salida."""
    d = motor.dominio(identidad)
    if d is None:
        return
    for n in ElementTree.fromstring(d.XMLDesc()).iterfind("devices/interface"):
        l, abajo = n.find("link"), n.get("type") in fuera
        if (l is not None and l.get("state") == "down") != abajo:
            if l is None:
                l = ElementTree.SubElement(n, "link")
            l.set("state", "down" if abajo else "up")
            d.updateDeviceFlags(ElementTree.tostring(n, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)


class Modulo(Parte):
    esquema = ESQUEMA
    cada = 2

    def __init__(self, portal):
        super().__init__(portal)
        self.dentro, self.gente = {}, {}            # {escritorio: puesto} mientras tiene límites o está bloqueado; {persona: [puestos sin acabar]}
        self.cerrandose, self.guardando, self.fallos, self.sin_cortar, self.esperan = {}, set(), {}, set(), set()
        self.vuelta, self.contado, self.enchufando = 0, {}, asyncio.Lock()
        self.video = examen_video.Videos(self)

    @functools.cached_property
    def clase(self): return self.p.por_nombre["clase"]

    def rutas(self):
        g, d = functools.partial(solo, "alumno"), functools.partial(solo, "docente")
        v, a = self.video, functools.partial(solo, "admin")
        return [web.get("/api/examenes/grabaciones", a(v.ver_ajustes)), web.post("/api/examenes/grabaciones", a(v.poner_ajustes)), web.get(r"/api/examenes/grabacion/{pase:[\w-]{20,60}}/{n:\d{1,12}}", d(v.trozo)),
                web.get("/api/examenes/{id}/grabacion/{escritorio}", d(v.ficha)), web.get("/api/examenes/{id}/grabacion/{escritorio}/descarga", d(v.descarga)), web.post("/api/examenes/{id}/grabacion/{escritorio}", d(v.cambiar)),
                web.post("/api/examenes/escritorio/{id}/enterado", g(self.enterado)),
                web.get("/api/examenes", d(self.lista)), web.post("/api/examenes", d(self.nuevo)), web.get("/api/examenes/hora", g(self.hora)), web.get("/api/examenes/escritorio/{id}", g(self.uno)),
                web.post("/api/examenes/{id}", d(self.editar)), web.delete("/api/examenes/{id}", d(self.quitar)), web.post("/api/examenes/{id}/{accion}", d(self.hacer))]

    def cargar(self):
        dentro, gente = {}, {}
        for x in self.a.todos("SELECT u.*, x.titulo, x.permite, x.al_acabar, x.grabar FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.fase<>'hecho' OR u.bloqueado=1 ORDER BY u.fase='hecho'"):
            x["permite"] = json.loads(x["permite"])
            dentro.setdefault(x["escritorio"], x)
            if x["fase"] != "hecho":
                gente.setdefault(x["persona"], []).append(x)
        self.dentro, self.gente = dentro, gente

    # Límites: los pregunta el núcleo cada vez que alguien pide algo
    def quita(self, i):
        x = self.dentro.get(i)
        if not x or x["fase"] == "hecho":
            return {}
        res = {k: f"Durante el examen «{x['titulo']}» no se permite {v}." for k, v in FUERA.items() if not x["permite"][k]}
        if x["grabar"] or x["permite"]["red"] != "todo" or not (x["permite"]["portapapeles"] and x["permite"]["archivos"]):      # por SSH y por la web pasa de todo, y no sale en la grabación
            res |= {"ssh": f"Durante el examen «{x['titulo']}» no se permite entrar por SSH.", "web": f"Durante el examen «{x['titulo']}» no se permite ver webs de los escritorios."}
        res["paradas"] = f"Está en el examen «{x['titulo']}»."
        if i not in self.guardando:
            res["cambios"] = f"Este escritorio está en el examen «{x['titulo']}». Se podrá cambiar cuando acabe."
        return res

    def rotulo(self, i):
        x = self.dentro.get(i)
        return "Este examen graba tu pantalla" if x and x["grabar"] and x["fase"] == "dentro" else ""

    def solo_este(self, persona):
        """El examen que está haciendo, si no deja usar otros escritorios."""
        return next((x for x in self.gente.get(persona, ()) if not x["permite"]["otros"]), None)

    def al_usar(self, persona, e, que):
        if persona["rol"] != "alumno":
            if que in TOCAR:
                self.s.exige(e["id"], "cambios")
            return
        x = self.dentro.get(e["id"])
        if not x:
            if y := self.solo_este(persona["id"]):
                if que not in ("ver", "seguir"):
                    self.intento(y, "otro")
                raise Problema(f"Durante el examen «{y['titulo']}» solo puedes usar el escritorio del examen.", 409)
        elif x["fase"] != "dentro":
            if que != "ver":
                raise Problema(self.acabado(x), 409)
        elif que in TOCAR:
            self.intento(x, que)
            self.s.exige(e["id"], "cambios")
        elif que in ("enlace", "entregar"):
            self.negar(x, "archivos" if que == "entregar" else que)
            self.video.marca(x, "entrega", "Entregó archivos")
        elif que in ("abrir", "seguir"):
            self.sin_leer(x)

    def acabado(self, x):
        return f"El examen «{x['titulo']}» ha terminado. " + ("Se está guardando tu trabajo." if x["fase"] == "cerrando" else "Podrás volver a entrar cuando tu docente desbloquee el escritorio.")

    def sin_leer(self, x):
        if x["grabar"] and not x["visto"]:
            raise Problema(examen_video.AVISO, 409)

    def negar(self, x, que):
        if por := self.quita(x["escritorio"]).get(que):
            self.intento(x, que)
            raise Problema(por, 409)

    def antes_de_ver(self, persona, e, visor):
        x = self.dentro.get(e["id"])
        if visor in ("ssh", "web") and persona["rol"] == "alumno":         # no pasan por Portal.suyo, que es quien llama a al_usar
            if (y := self.solo_este(persona["id"])) and y["escritorio"] != e["id"]:
                self.intento(y, visor)
                raise Problema(f"Durante el examen «{y['titulo']}» solo puedes usar el escritorio del examen.", 409)
            if x and x["fase"] != "dentro":
                raise Problema(self.acabado(x), 409)
            if x and x["persona"] != persona["id"]:         # la web de otro: el intento no es de quien hace ese examen
                return self.s.exige(e["id"], visor)
        if x and persona["rol"] == "alumno" and x["fase"] == "dentro":
            self.sin_leer(x)
            if visor != "navegador":
                self.negar(x, visor)

    def antes_de_crear(self, persona, tipo, datos):
        if tipo == "escritorio" and persona["rol"] == "alumno" and (x := self.solo_este(persona["id"])):
            self.intento(x, "crear")
            raise Problema(f"Durante el examen «{x['titulo']}» no puedes crear escritorios.", 409)

    def antes_de_encender(self, e):
        if self.dentro.get(e["id"], {}).get("fase") == "cerrando":
            raise Problema("El examen ha terminado y se está guardando. Espera un momento.", 409)

    def intento(self, x, que):
        """Algo no permitido que ha pedido esa persona. Una página abierta insiste sola: lo mismo en unos segundos cuenta una vez."""
        clave, t = (x["examen"], x["persona"], que), time.monotonic()
        if t - self.contado.get(clave, t - REPITE) >= REPITE:
            self.a.hacer("INSERT INTO examen_intentos(examen,persona,que,ultimo) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET veces=veces+1, ultimo=excluded.ultimo", *clave, time.time())
            self.video.marca(x, "intento", "Intentó: " + INTENTOS.get(que, que)[0].lower() + INTENTOS.get(que, que)[1:])
        self.contado[clave] = t

    def dominio(self, e, raiz):
        x = self.dentro.get(e["id"])
        if x and x["fase"] != "hecho":              # se enciende en pleno examen: ya nace desenchufada
            for n in raiz.iterfind("devices/interface"):
                if n.get("type") in CORTA[x["permite"]["red"]]:
                    ElementTree.SubElement(n, "link", state="down")

    async def cables(self):
        """Deja la red de cada escritorio como manda su examen, o como estaba si ya ha acabado. Se repasa siempre: una tarjeta añadida en marcha también se corta."""
        async with self.enchufando:
            for x in self.a.todos("SELECT u.examen, u.escritorio, u.cortada, e.uuid, e.estado FROM examen_puestos u JOIN escritorios e ON e.id=u.escritorio WHERE u.fase<>'hecho' OR u.cortada=1"):
                i, y, este = x["escritorio"], self.dentro.get(x["escritorio"]), (x["examen"], x["escritorio"])
                activo = y and y["fase"] != "hecho"
                if activo and y["examen"] != x["examen"]:           # ya está en otro examen: su red es cosa de ese
                    self.a.hacer("UPDATE examen_puestos SET cortada=0 WHERE examen=? AND escritorio=?", *este)
                    continue
                fuera = CORTA[y["permite"]["red"]] if activo else ()
                if fuera and not x["cortada"]:                      # antes de cortar: si el portal cae, se sabe que hay que devolverla
                    self.a.hacer("UPDATE examen_puestos SET cortada=1 WHERE examen=? AND escritorio=?", *este)
                try:
                    if x["estado"] in VIVO:
                        await asyncio.to_thread(enchufar, self.m, x["uuid"], fuera)
                    self.sin_cortar.discard(i)
                    if not activo:
                        self.a.hacer("UPDATE examen_puestos SET cortada=0 WHERE examen=? AND escritorio=?", *este)
                except Exception as err:
                    log.warning("red de %s: %s", i, err)
                    self.sin_cortar.add(i)

    def aplicar(self, *nuevos):
        """Corta lo que ya estaba abierto y ahora no se permite. «nuevos»: escritorios que acaban de entrar en el examen."""
        for c in list(self.p.abiertas):
            x = self.dentro.get(c.e["id"])
            if c.persona["rol"] != "alumno":
                continue
            if not x:
                fuera = self.solo_este(c.persona["id"])
            elif x["fase"] != "dentro":
                fuera = True
            elif x["grabar"] and not x["visto"]:    # nadie está delante de una pantalla que se graba sin haberlo leído
                fuera = True
            elif isinstance(c.filtro, Filtro):
                fuera = c.enlace and not x["permite"]["enlace"]
            elif isinstance(c.filtro, Corte):       # SSH o escritorio remoto en el navegador
                fuera = c.e["id"] in nuevos and not {"ssh", "rdp"}.isdisjoint(self.quita(c.e["id"]))
            else:                                   # un programa abre un canal para cada cosa: con algo limitado, que vuelva a entrar
                fuera = c.e["id"] in nuevos and not all(x["permite"][k] for k in ("programa", "sonido", "usb", "portapapeles"))
            if fuera:
                c.fin.set()
        self.clase.cambio()
        self.lanzar(self.cables())

    def lanzar(self, corutina):
        async def bien():
            try:
                await corutina
            except Exception:
                log.exception("examen")
        t = asyncio.create_task(bien())
        self.s.tareas.add(t)
        t.add_done_callback(self.s.tareas.discard)
        return t

    # Quién está dentro
    def suya(self, c):
        x = self.dentro.get(c.e["id"])
        return x if x and x["fase"] == "dentro" and c.persona["id"] == x["persona"] and not c.persona.get("suplente") else None

    def al_abrir_pantalla(self, c):
        if x := self.suya(c):
            if self.a.uno("SELECT 1 FROM examen_puestos WHERE examen=? AND escritorio=? AND (entro IS NULL OR salio IS NOT NULL)", x["examen"], x["escritorio"]):
                self.video.marca(x, "entra", "Entró")
            self.a.hacer("UPDATE examen_puestos SET entro=COALESCE(entro,?), salio=NULL, aviso='' WHERE examen=? AND escritorio=?", time.time(), x["examen"], x["escritorio"])

    def al_cerrar_pantalla(self, c):
        x = self.suya(c)
        if x and not self.conectado(x):
            self.video.marca(x, "corte", "Perdió la conexión")
            self.a.hacer("UPDATE examen_puestos SET salio=?, cortes=cortes+1 WHERE examen=? AND escritorio=? AND entro IS NOT NULL", time.time(), x["examen"], x["escritorio"])

    def conectado(self, x):
        return any(c.e["id"] == x["escritorio"] and c.persona["id"] == x["persona"] and not c.persona.get("suplente") for c in self.p.abiertas)

    # Ciclo
    async def abrir(self):
        self.a.hacer("UPDATE examen_puestos SET salio=? WHERE fase='dentro' AND entro IS NOT NULL AND salio IS NULL", time.time())
        self.cargar()
        for x in self.dentro.values():
            if x["fase"] == "dentro" and x["visto"]:
                self.video.marca(x, "portal", "Pupitre se reinició")
        await self.video.abrir()

    async def cerrar(self):
        # Las conexiones que ha cortado el propio portal al pararse no son desconexiones de nadie.
        t = time.time() - 5
        self.a.hacer("UPDATE examen_puestos SET cortes=MAX(0,cortes-1) WHERE fase='dentro' AND salio>?", t)
        self.a.hacer("DELETE FROM examen_marcas WHERE tipo='corte' AND cuando>?", t)
        await self.video.cerrar()

    def al_cambiar(self, e, antes):
        x = self.dentro.get(e["id"])
        if x and x["fase"] == "dentro" and x["visto"] and e["estado"] in ("apagado", "listo") and e["estado"] != antes:
            self.video.marca(x, "maquina", "Se apagó el escritorio" if e["estado"] == "apagado" else "El escritorio está en marcha")

    async def tarea(self):
        ahora = time.time()
        self.vuelta += 1
        for x in self.a.todos("SELECT * FROM examenes WHERE estado='programado' AND empieza<=?", ahora):
            if x["empieza"] < ahora - TARDE:
                self.a.hacer("UPDATE examenes SET estado='acabado', acabado=?, aviso='No llegó a empezar: el portal estaba parado a esa hora.' WHERE id=?", ahora, x["id"])
            else:
                self.empezar(x, "Pupitre")
        for x in self.a.todos("SELECT * FROM examenes WHERE estado='marcha'"):
            self.completar(x)
        for x in [x for x in self.dentro.values() if x["fase"] == "dentro" and x["fin"] <= ahora]:
            self.cerrar_puesto(x)
        for x in [x for x in self.dentro.values() if x["fase"] == "cerrando"]:
            if (x["examen"], x["escritorio"]) not in self.cerrandose:
                self.cerrandose[x["examen"], x["escritorio"]] = self.lanzar(self.guardar(x))
        for x in self.a.todos("SELECT id FROM examenes WHERE (estado='cerrando' OR estado='marcha' AND empieza+minutos*60<=?) AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE examen=examenes.id AND fase<>'hecho')", ahora):
            if not any(i == x["id"] for i, _ in self.esperan):
                self.a.hacer("UPDATE examenes SET estado='acabado', acabado=?, aviso='' WHERE id=?", ahora, x["id"])
        self.video.vuelta()
        if self.vuelta % 2:
            await self.cables()

    def escritorios(self, x):
        donde, args = self.clase.dentro_de({"tipo": x["tipo"], "valor": x["valor"], "de": x["autor"]})
        return self.a.todos("SELECT e.*, p.nombre persona_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.rol='alumno' AND e.estado NOT IN('papelera','desechando','borrando') "
                            f"AND {donde}" + (" AND e.plantilla=?" if x["plantilla"] else "") + " ORDER BY p.nombre, e.creado", *args, *([x["plantilla"]] if x["plantilla"] else []))

    def empezar(self, x, quien):
        """La hora de empezar es la de ahora: si empieza tarde, nadie pierde tiempo."""
        ahora = time.time()
        if not self.a.hacer("UPDATE examenes SET estado='marcha', empieza=?, nota=? WHERE id=? AND estado='programado'", ahora, f"Empezó a las {hora(ahora)}.", x["id"]).rowcount:
            raise Problema("Ese examen ya ha empezado.", 409)
        self.completar(self.a.uno("SELECT * FROM examenes WHERE id=?", x["id"]))
        self.a.anotar(quien, f"Empieza el examen «{x['titulo']}» de «{x['nombre']}»")
        if x["encender"]:
            for u in self.a.todos("SELECT u.escritorio, e.estado FROM examen_puestos u JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=?", x["id"]):
                if u["estado"] in QUIETO:
                    try:
                        self.s.encender(u["escritorio"])
                    except Problema as err:
                        self.a.hacer("UPDATE examen_puestos SET aviso=? WHERE examen=? AND escritorio=?", str(err), x["id"], u["escritorio"])

    def completar(self, x):
        """Mete en el examen a quien falte: al empezar, todos; después, quien llegue al grupo. Quien ya está sigue dentro aunque cambie de grupo."""
        ya, extra = {u["escritorio"] for u in self.a.todos("SELECT escritorio FROM examen_puestos WHERE examen=?", x["id"])}, self.extras(x["id"])
        nuevos, otros, ahora = [], {}, time.time()
        for e in self.escritorios(x):
            if e["id"] in ya:
                continue
            if any(y["examen"] != x["id"] for y in self.gente.get(e["dueno"], ())):
                otros[x["id"], e["dueno"]] = e["persona_nombre"]
                continue
            # Quien venía de otro examen tiene el rato entero desde que llega. Quien se incorpora al grupo, el que quede.
            fin = (ahora if (x["id"], e["dueno"]) in self.esperan else x["empieza"]) + 60 * (x["minutos"] + extra.get(e["dueno"], 0))
            if fin <= ahora:
                continue
            nuevos.append(e["id"])
            self.a.a_la_vez(("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin) VALUES(?,?,?,?,?)", x["id"], e["id"], e["dueno"], e["persona_nombre"], fin),
                            ("UPDATE examen_puestos SET bloqueado=0 WHERE escritorio=? AND bloqueado=1", e["id"]))
        self.esperan = {k for k in self.esperan if k[0] != x["id"]} | set(otros)
        aviso = f"Falta {', '.join(sorted(set(otros.values()))[:5])}: sigue en otro examen. Entrará en este cuando lo acabe, con todo su tiempo." if otros else ""
        if aviso != x["aviso"]:
            self.a.hacer("UPDATE examenes SET aviso=? WHERE id=?", aviso, x["id"])
        if nuevos:
            self.cargar()
            self.aplicar(*nuevos)
            for c in self.p.abiertas:
                if c.e["id"] in nuevos and not c.fin.is_set():      # lo que el propio examen acaba de cerrar no cuenta como haber entrado ni como un corte
                    self.al_abrir_pantalla(c)

    def cerrar_puesto(self, x):
        self.a.hacer("UPDATE examen_puestos SET fase='cerrando', cerrado=? WHERE examen=? AND escritorio=? AND fase='dentro'", time.time(), x["examen"], x["escritorio"])
        self.a.hacer("UPDATE escritorios SET temporal=0 WHERE id=?", x["escritorio"])       # uno de usar y tirar desaparecería al pararse, con el examen dentro
        self.video.marca(x, "fin", "Acabó el examen")
        self.video.para(x)
        self.cargar()
        self.aplicar()

    async def guardar(self, x):
        """Para el escritorio, guarda su punto y lo bloquea si toca. Se puede repetir desde el principio: así sigue tras una caída del portal."""
        i, clave, autor = x["escritorio"], (x["examen"], x["escritorio"]), self.a.uno("SELECT autor FROM examenes WHERE id=?", x["examen"])["autor"]
        hecho = lambda: bool(self.a.uno("SELECT 1 FROM puntos WHERE escritorio=? AND tipo='examen' AND creado>=?", i, x["cerrado"]))
        aviso, tope = "", time.monotonic() + 300
        try:
            while (e := self.a.escritorio(i)) and e["estado"] not in IDOS and (i in self.s.ocupados or e["estado"] not in QUIETO):
                if time.monotonic() > tope:
                    raise Problema("El escritorio no se ha parado a tiempo.")
                if i not in self.s.ocupados and e["estado"] not in (*DE_PASO, "apagando"):
                    self.s.apagar(i)
                await asyncio.sleep(0.5)
            if not e or e["estado"] in IDOS:
                aviso = "El escritorio ya no existe."
            elif not hecho():
                self.guardando.add(i)
                try:
                    await (await self.p.por_nombre["almacenaje"].guardar_punto(i, f"Examen: {x['titulo']}", autor and {"id": autor}, "examen"))
                finally:
                    self.guardando.discard(i)
                if not hecho():
                    raise Problema(self.s.pedir(i)["aviso"] or "No se ha podido copiar el disco.")
        except Problema as err:
            self.fallos[clave] = self.fallos.get(clave, 0) + 1
            aviso = f"Sin punto guardado. {err}"
            if self.fallos[clave] < VECES:                      # la siguiente vuelta lo repite
                self.a.hacer("UPDATE examen_puestos SET aviso=? WHERE examen=? AND escritorio=?", aviso, *clave)
                await asyncio.sleep(5 * self.fallos[clave])
                self.cerrandose.pop(clave, None)
                return
        except BaseException:
            self.cerrandose.pop(clave, None)
            raise
        self.fallos.pop(clave, None)
        self.cerrandose.pop(clave, None)
        self.a.hacer("UPDATE examen_puestos SET fase='hecho', aviso=?, guardado=?, bloqueado=? WHERE examen=? AND escritorio=? AND fase='cerrando'",
                     aviso, int(hecho()), int(x["al_acabar"] == "bloquear"), *clave)
        self.cargar()
        self.clase.cambio()

    # Quién lo lleva
    def gobierna(self, p, x):
        if p["rol"] == "admin":
            return True
        try:
            self.clase.ambito(p, x)
            return True
        except Problema:        # con el despliegue ya eliminado, sigue siendo de quien lo puso
            return x["autor"] == p["id"] and x["tipo"] == "despliegue" and not self.a.uno("SELECT 1 FROM despliegues WHERE id=?", x["valor"])

    def el_examen(self, r):
        x = self.a.uno("SELECT * FROM examenes WHERE id=?", r.match_info["id"])
        if not x or not self.gobierna(r[PERSONA], x):
            raise Problema("Ese examen no existe.", 404)
        return x

    def extras(self, i):
        return {f["persona"]: f["minutos"] for f in self.a.todos("SELECT persona, minutos FROM examen_extra WHERE examen=?", i)}

    # Preparar
    def leer(self, p, d, este="", autor=None):
        """Revisa lo que llega y devuelve (columnas, extra, avisos)."""
        amb, permite = self.clase.ambito(p, d.get("ambito")), d.get("permite")
        lineas = d.get("detalle") or ""
        if not isinstance(lineas, str) or len(lineas) > 1000:
            raise Problema("Las instrucciones son demasiado largas: caben 1000 caracteres.")
        lineas = lineas.splitlines()
        x = {"titulo": texto(d.get("titulo"), "el título", 50), "detalle": "\n".join(texto(l, "las instrucciones", 1000, vacio=True) for l in lineas).strip(), "tipo": amb["tipo"], "valor": amb["valor"], "nombre": amb["nombre"],
             "plantilla": "" if d.get("plantilla") is None else d["plantilla"], "minutos": entero(d.get("minutos"), 1, MAX_MIN, "la duración"), "al_acabar": d.get("al_acabar"), "encender": int(d.get("encender") is True), "grabar": int(d.get("grabar") is True)}
        if not isinstance(permite, dict) or set(permite) != {"red", *PERMISOS} or permite["red"] not in list(CORTA) or any(type(permite[k]) is not bool for k in PERMISOS):
            raise Problema("Revisa qué se permite.")
        if permite["rdp"] and not all(permite[k] for k in ("portapapeles", "archivos", "sonido", "usb")):
            raise Problema("Con escritorio remoto el portal no puede impedir copiar, el sonido, los USB ni pasar archivos. Permite también esas cuatro cosas o quita el escritorio remoto.")
        if x["grabar"] and not self.video.puede:
            raise Problema("Para grabar la pantalla hace falta instalar el paquete ffmpeg en el servidor. Díselo a quien lo administra.", 409)
        if x["grabar"] and permite["rdp"]:
            raise Problema("Con escritorio remoto la pantalla que se ve no es la que se graba. Quita el escritorio remoto o la grabación.")
        if x["grabar"] and permite["enlace"]:
            raise Problema("Si se graba, cada persona tiene que entrar con su cuenta para leer el aviso. Quita el enlace directo o la grabación.")
        if x["al_acabar"] not in ("bloquear", "parar") or not isinstance(x["plantilla"], str):
            raise Problema("Revisa qué pasa al acabar.")
        t = d.get("empieza")
        if t is not None and (type(t) not in (int, float) or not time.time() - 60 < t < time.time() + 366 * 86400):
            raise Problema("Elige una hora que no haya pasado.")
        x["empieza"], x["permite"] = float(t or time.time()), json.dumps(permite)
        es = self.escritorios({**x, "autor": autor or p["id"]})
        if not es:
            raise Problema("Ahí no hay ningún escritorio de alumnado.")
        extra, l = {}, d.get("extra") or []
        if not isinstance(l, list) or len(l) > 200 or not all(isinstance(f, dict) and type(f.get("persona")) is int and any(e["dueno"] == f["persona"] for e in es) for f in l):
            raise Problema("El tiempo extra solo se puede dar a quien va a hacer el examen.")
        for f in l:
            extra[f["persona"]] = entero(f.get("minutos"), 1, MAX_MIN, "el tiempo extra")
        ciegos = [e for e in es if "navegador" not in (v := self.p.por_nombre["visores"].permitidos(e)) and not any(permite[k] and k in v for k in ("programa", "rdp"))]
        if ciegos:
            raise Problema(f"El escritorio de {ciegos[0]['persona_nombre']}{f' y {len(ciegos) - 1} más' if len(ciegos) > 1 else ''} no se abre en el navegador, y no has permitido otra forma de entrar. "
                           "Cámbialo en «Formas de abrirlo» o permite ese programa.", 409)
        self.sin_choque(x, extra, {e["dueno"]: e["persona_nombre"] for e in es}, este)
        ram, avisos = sum(e["ram"] for e in es), []
        if ram > self.s.ram_max:
            avisos.append(f"No caben todos encendidos a la vez: harían falta {ram / 1024:.0f} GB de memoria y hay {self.s.ram_max / 1024:.0f}.")
        if x["grabar"]:
            if por := self.video.no_cabra(x, extra, len(es)):
                avisos.append(por)
            if permite["programa"] and any(self.p.por_nombre["visores"].propio(e)["pantallas"] > 1 for e in es):
                avisos.append("Con el programa de escritorio se pueden usar varias pantallas y solo se graba la primera.")
        return x, extra, avisos

    def ventana(self, x, extra):
        """Desde cuándo y hasta cuándo ocupa a la gente."""
        return x["empieza"], max([x["empieza"] + 60 * (x["minutos"] + max(extra.values(), default=0))] + [f["fin"] for f in self.a.todos("SELECT fin FROM examen_puestos WHERE examen=? AND fase='dentro'", x.get("id", ""))])

    def sin_choque(self, x, extra, gente, este):
        desde, hasta = self.ventana(x, extra)
        for y in self.a.todos("SELECT * FROM examenes WHERE estado IN('programado','marcha') AND id<>?", este):
            a, b = self.ventana(y, self.extras(y["id"]))
            if desde < b and a < hasta:
                suya = {e["dueno"] for e in self.escritorios(y)} if y["estado"] == "programado" else {u["persona"] for u in self.a.todos("SELECT persona FROM examen_puestos WHERE examen=? AND fase='dentro'", y["id"])}
                if ambos := sorted(gente[i] for i in suya & set(gente)):
                    raise Problema(f"{ambos[0]}{f' y {len(ambos) - 1} más ya tienen' if len(ambos) > 1 else ' ya tiene'} «{y['titulo']}», de {y['autor_nombre']}, de {hora(a)} a {hora(b)}. Elige otra hora.", 409)

    def poner_extra(self, i, extra):
        self.a.a_la_vez(("DELETE FROM examen_extra WHERE examen=?", i), *(("INSERT INTO examen_extra VALUES(?,?,?)", i, p, m) for p, m in extra.items()))

    async def nuevo(self, r):
        """Prepara un examen: titulo, detalle, ambito {tipo, valor}, plantilla, empieza (hora Unix; sin ella, ya), minutos, extra [{persona, minutos}], permite {red, portapapeles…}, al_acabar, encender."""
        d, p, i = await cuerpo(r), r[PERSONA], uuid.uuid4().hex[:12]
        x, extra, avisos = self.leer(p, d)
        x.update(id=i, autor=p["id"], autor_nombre=p["nombre"], creado=time.time())
        self.a.hacer(f"INSERT INTO examenes({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())
        self.poner_extra(i, extra)
        self.p.anotar(r, f"Prepara el examen «{x['titulo']}» para «{x['nombre']}»" + (f", el {time.strftime('%d/%m a las %H:%M', time.localtime(x['empieza']))}" if d.get("empieza") else ""))
        if d.get("empieza") is None:
            self.empezar(x, p["usuario"])
        return web.json_response({"id": i, "avisos": avisos}, status=201)

    async def editar(self, r):
        """Cambia un examen que no ha empezado. Se envía entero, como al prepararlo."""
        d, x = await cuerpo(r), self.el_examen(r)
        if x["estado"] != "programado":
            raise Problema("Ya ha empezado: solo se puede dar más tiempo o terminarlo.", 409)
        y, extra, avisos = self.leer(r[PERSONA], {**d, "empieza": d.get("empieza") or x["empieza"]}, x["id"], x["autor"])
        self.a.hacer(f"UPDATE examenes SET {','.join(k + '=?' for k in y)} WHERE id=?", *y.values(), x["id"])
        self.poner_extra(x["id"], extra)
        self.p.anotar(r, f"Cambia el examen «{y['titulo']}»")
        return web.json_response({"ok": True, "avisos": avisos})

    async def quitar(self, r):
        """Quita un examen que no ha empezado, o borra del portal uno acabado. Los puntos guardados se quedan."""
        x = self.el_examen(r)
        if x["estado"] in ("marcha", "cerrando"):
            raise Problema("Está en marcha. Termínalo o anúlalo antes.", 409)
        if self.a.uno("SELECT 1 FROM examen_puestos WHERE examen=? AND bloqueado=1", x["id"]):
            raise Problema("Todavía hay escritorios bloqueados. Desbloquéalos antes.", 409)
        if self.a.uno("SELECT 1 FROM examen_puestos WHERE examen=? AND cortada=1", x["id"]):
            raise Problema("Se está devolviendo la red a los escritorios. Espera un momento.", 409)
        if self.a.uno("SELECT 1 FROM examen_videos WHERE examen=?", x["id"]) and not self.video.ve(r[PERSONA], x):
            raise Problema("Tiene grabaciones: solo lo puede quitar quien lo puso o quien administra el portal.", 403)
        self.a.hacer("DELETE FROM examenes WHERE id=?", x["id"])
        self.video.podar()
        self.p.anotar(r, f"Elimina el examen «{x['titulo']}»")
        return web.json_response({"ok": True})

    # Mientras dura
    async def hacer(self, r):
        """empezar, tiempo (minutos y persona, o a todos), terminar (persona, o todos), anular o desbloquear (persona, o todos)."""
        d, x, que = await cuerpo(r), self.el_examen(r), r.match_info["accion"]
        f = {"empezar": self._empezar, "tiempo": self._tiempo, "terminar": self._terminar, "anular": self._anular, "desbloquear": self._desbloquear}.get(que)
        if not f:
            raise Problema("Acción desconocida.", 404)
        us = self.a.todos("SELECT * FROM examen_puestos WHERE examen=?", x["id"])
        if d.get("persona") is not None:
            us = [u for u in us if u["persona"] == d["persona"]]
            if not us and not (que == "tiempo" and x["estado"] == "programado" and any(e["dueno"] == d["persona"] for e in self.escritorios(x))):
                raise Problema("Esa persona no está en el examen.", 404)
        nota = f(r[PERSONA], x, us, d)
        self.a.hacer("UPDATE examenes SET nota=? WHERE id=?", f"{hora(time.time())}, {r[PERSONA]['nombre']}: {nota}.", x["id"])
        self.p.anotar(r, f"Examen «{x['titulo']}»: {nota}")
        self.cargar()
        self.clase.cambio()
        return web.json_response({"ok": True})

    def _empezar(self, p, x, us, d):
        if x["estado"] == "programado":
            self.sin_choque({**x, "empieza": time.time()}, self.extras(x["id"]), {e["dueno"]: e["persona_nombre"] for e in self.escritorios(x)}, x["id"])
        self.empezar(x, p["usuario"])
        return "lo empieza"

    def _tiempo(self, p, x, us, d):
        """«tenia»: los minutos que veía quien lo pide. Si otra persona los acaba de cambiar, no se suman dos veces."""
        n, uno = entero(d.get("minutos"), 1, MAX_MIN, "los minutos"), d.get("persona")
        tiene = x["minutos"] if uno is None else self.extras(x["id"]).get(uno, 0)
        if d.get("tenia") is not None and d["tenia"] != tiene:
            raise Problema("Otra persona acaba de cambiar el tiempo. Míralo y repítelo si hace falta.", 409)
        if tiene + n > 2 * MAX_MIN:
            raise Problema("Es demasiado tiempo.")
        if uno is None:
            if x["estado"] not in ("programado", "marcha"):
                raise Problema("El examen ya ha terminado. Puedes dar más tiempo a personas concretas.", 409)
            self.a.a_la_vez(("UPDATE examenes SET minutos=minutos+? WHERE id=?", n, x["id"]), ("UPDATE examen_puestos SET fin=fin+? WHERE examen=? AND fase='dentro'", 60 * n, x["id"]))
            return f"{n} min más para todos"
        if any(u["fase"] == "cerrando" for u in us):
            raise Problema("Se está guardando su trabajo. Espera un momento.", 409)
        if any(y["examen"] != x["id"] for y in self.gente.get(uno, ())):
            raise Problema("Ahora está en otro examen.", 409)
        ordenes = [("INSERT INTO examen_extra VALUES(?,?,?) ON CONFLICT DO UPDATE SET minutos=minutos+excluded.minutos", x["id"], uno, n)]
        for u in us:
            if u["fase"] == "dentro":
                ordenes.append(("UPDATE examen_puestos SET fin=fin+? WHERE examen=? AND escritorio=?", 60 * n, x["id"], u["escritorio"]))
            elif self.a.escritorio(u["escritorio"]):        # ya había acabado: vuelve a entrar, y al final se guarda otro punto
                ordenes += [("UPDATE examen_puestos SET fin=?, fase='dentro', bloqueado=0, guardado=0, aviso='' WHERE examen=? AND escritorio=?", time.time() + 60 * n, x["id"], u["escritorio"]),
                            ("UPDATE examenes SET estado='marcha', acabado=NULL WHERE id=?", x["id"])]
        self.a.a_la_vez(*ordenes)
        self.cargar()
        self.aplicar(*(u["escritorio"] for u in us if u["fase"] == "hecho"))
        return f"{n} min más para {self.nombre(uno)}"

    def nombre(self, persona):
        return (self.a.uno("SELECT nombre FROM personas WHERE id=?", persona) or {"nombre": "una persona"})["nombre"]

    def _terminar(self, p, x, us, d):
        if x["estado"] not in ("marcha", "cerrando"):
            raise Problema("El examen no está en marcha.", 409)
        if d.get("persona") is None:
            self.a.hacer("UPDATE examenes SET estado='cerrando' WHERE id=?", x["id"])
        for u in us:
            y = self.dentro.get(u["escritorio"])
            if y and y["examen"] == x["id"] and y["fase"] == "dentro":
                self.a.hacer("UPDATE examen_puestos SET fin=? WHERE examen=? AND escritorio=?", time.time(), x["id"], u["escritorio"])
                self.cerrar_puesto(y)
        return "lo termina" + (f" para {self.nombre(d['persona'])}" if d.get("persona") is not None else "")

    def _anular(self, p, x, us, d):
        """Como si no hubiera examen: se quitan los límites y no se para ni se guarda nada."""
        if x["estado"] != "marcha":
            raise Problema("Solo se anula un examen en marcha.", 409)
        if self.a.uno("SELECT 1 FROM examen_puestos WHERE examen=? AND fase='cerrando'", x["id"]):
            raise Problema("Se está guardando el trabajo de alguien. Espera un momento.", 409)
        self.a.a_la_vez(("UPDATE examen_puestos SET fase='hecho', bloqueado=0 WHERE examen=?", x["id"]),
                        ("UPDATE examenes SET estado='acabado', acabado=?, aviso='Anulado: se quitaron los límites y no se guardó nada.' WHERE id=?", time.time(), x["id"]))
        for u in us:
            self.video.para({"examen": x["id"], "escritorio": u["escritorio"]})
        self.cargar()
        self.aplicar()
        return "lo anula"

    def _desbloquear(self, p, x, us, d):
        for u in us:
            self.a.hacer("UPDATE examen_puestos SET bloqueado=0 WHERE examen=? AND escritorio=?", x["id"], u["escritorio"])
        return "desbloquea " + (f"el escritorio de {self.nombre(d['persona'])}" if d.get("persona") is not None else "los escritorios")

    # Lo que ve cada cual
    def limitado(self, permite):
        """Frases cortas de lo que no se puede, para el alumnado."""
        return ([{"nada": "Sin red", "practicas": "Sin internet"}[permite["red"]]] if permite["red"] != "todo" else []) + [
            t for k, t in (("portapapeles", "Sin copiar y pegar con tu equipo"), ("archivos", "Sin recibir ni entregar archivos"), ("sonido", "Sin sonido"), ("usb", "Sin USB"), ("otros", "Solo este escritorio")) if not permite[k]] + (
            ["Solo desde el navegador"] if not any(permite[k] for k in ("programa", "rdp")) else [])

    def del_alumno(self, x):
        """Lo suyo y nada más: ni la hora de los demás ni que a alguien se le haya dado tiempo extra."""
        return {"id": x["examen"], "titulo": x["titulo"], "escritorio": x["escritorio"], "fase": x["fase"], "fin": x["fin"], "bloqueado": bool(x["bloqueado"]), "guardado": bool(x["guardado"]),
                "detalle": x["detalle"], "al_acabar": x["al_acabar"], "limites": self.limitado(json.loads(x["permite"])), **{k: json.loads(x["permite"])[k] for k in ("portapapeles", "sonido")},
                "grabar": bool(x["grabar"]), "enterado": bool(x["visto"]), **({"dias": self.video.ajustes()["dias"]} if x["grabar"] else {})}

    def publico(self, x, p):
        permite, extra = json.loads(x["permite"]), self.extras(x["id"])
        res = {**{k: x[k] for k in ("id", "titulo", "detalle", "autor_nombre", "plantilla", "empieza", "minutos", "al_acabar", "estado", "aviso", "nota", "acabado")},
               "ambito": {k: x[k] for k in ("tipo", "valor", "nombre")}, "encender": bool(x["encender"]), "grabar": bool(x["grabar"]), "ve_video": bool(x["grabar"]) and self.video.ve(p, x), "permite": permite, "limites": self.limitado(permite),
               "extra": [{"persona": p, "nombre": self.nombre(p), "minutos": m} for p, m in extra.items()]}
        if x["estado"] == "programado":
            es = self.escritorios(x)
            return {**res, "total": len({e["dueno"] for e in es}), "puestos": [], "aviso": x["grabar"] and self.video.no_cabra(x, extra, len(es)) or x["aviso"]}
        videos = self.video.panel(x)
        intentos = {}
        for f in self.a.todos("SELECT * FROM examen_intentos WHERE examen=? ORDER BY ultimo DESC", x["id"]):
            intentos.setdefault(f["persona"], []).append({"que": INTENTOS.get(f["que"], f["que"]), "veces": f["veces"], "ultimo": f["ultimo"]})
        res["puestos"] = [{**{k: u[k] for k in ("escritorio", "persona", "nombre", "fin", "fase", "aviso", "entro", "salio", "cortes", "estado", "equipo")}, "bloqueado": bool(u["bloqueado"]), "guardado": bool(u["guardado"]),
                           "extra": extra.get(u["persona"], 0), "conectado": self.conectado(u), "sin_cortar": u["escritorio"] in self.sin_cortar, "intentos": intentos.get(u["persona"], []), "video": videos.get(u["escritorio"])}
                          for u in self.a.todos("SELECT u.*, e.estado, e.nombre equipo FROM examen_puestos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=? ORDER BY u.nombre", x["id"])]
        return {**res, "total": len({u["persona"] for u in res["puestos"]})}

    def los_de(self, p, dias):
        return [self.publico(x, p) for x in self.a.todos("SELECT * FROM examenes WHERE estado<>'acabado' OR acabado>? OR EXISTS(SELECT 1 FROM examen_puestos WHERE examen=examenes.id AND bloqueado=1) "
                                                      "ORDER BY estado='acabado', CASE WHEN estado='acabado' THEN -empieza ELSE empieza END LIMIT 60", time.time() - dias * 86400) if self.gobierna(p, x)]

    def estado(self, persona, res):
        ahora = time.time()
        for e in res["escritorios"]:
            if x := self.dentro.get(e["id"]):
                e["examen"] = {"titulo": x["titulo"], "fin": x["fin"], "fase": x["fase"]}
        if permisos.al_menos(persona, "docente"):
            res["examenes"], res["grabaciones"] = self.los_de(persona, 14), {"puede": self.video.puede, "dias": self.video.ajustes()["dias"]}
            return
        y = self.solo_este(persona["id"])
        for e in res["escritorios"]:                # por qué no se puede abrir ahora: lo enseñan la tarjeta y la consola
            x = self.dentro.get(e["id"])
            if x and x["fase"] != "dentro":
                e["no_abre"] = self.acabado(x)
            elif x and x["grabar"] and not x["visto"]:
                e["no_abre"] = examen_video.AVISO
            elif y and not x:
                e["no_abre"] = f"Durante el examen «{y['titulo']}» solo puedes usar el escritorio del examen."
        res["examen"] = [self.del_alumno(x) for x in self.a.todos("SELECT u.*, x.titulo, x.detalle, x.permite, x.al_acabar, x.grabar FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.persona=? "
                                                                  "AND (u.fase<>'hecho' OR u.bloqueado=1 OR u.guardado=1 AND u.cerrado>?) ORDER BY u.fin", persona["id"], ahora - 7200)]
        if any(x["fase"] != "hecho" for x in res["examen"]):        # con uno en marcha, los de antes solo distraen
            res["examen"] = [x for x in res["examen"] if x["fase"] != "hecho"]
        res["proximos"] = [{"id": x["id"], "titulo": x["titulo"], "empieza": x["empieza"], "limites": self.limitado(json.loads(x["permite"])), "grabar": bool(x["grabar"]), "minutos": x["minutos"] + self.extras(x["id"]).get(persona["id"], 0)}
                           for x in self.a.todos("SELECT * FROM examenes WHERE estado='programado' AND empieza<? ORDER BY empieza", ahora + 86400) if any(e["dueno"] == persona["id"] for e in self.escritorios(x))]

    async def lista(self, r):
        """Exámenes de tus grupos y despliegues, con cómo va cada persona."""
        return web.json_response(self.los_de(r[PERSONA], 366))

    async def hora(self, _):
        """La hora del servidor, para que la cuenta atrás no dependa del reloj de cada equipo."""
        return web.json_response({"ahora": time.time()})

    async def enterado(self, r):
        """El alumno confirma que ha leído que se graba su pantalla. Hasta entonces ni entra ni se graba."""
        e, p = self.a.escritorio(r.match_info["id"]), r[PERSONA]
        x = self.dentro.get(e["id"]) if e and e["dueno"] == p["id"] and not p.get("suplente") else None
        if not x or x["fase"] != "dentro" or not x["grabar"]:
            raise Problema("Ese examen no está en marcha.", 404)
        if self.a.hacer("UPDATE examen_puestos SET visto=? WHERE examen=? AND escritorio=? AND visto IS NULL", time.time(), x["examen"], x["escritorio"]).rowcount:
            self.p.anotar(r, f"Lee que el examen «{x['titulo']}» graba su pantalla")
            self.cargar()
            self.video.marca(x, "entra", "Leyó el aviso y empezó")
            self.video.vuelta()
        return web.json_response({"ok": True})

    async def uno(self, r):
        """El examen de un escritorio: hasta cuándo, qué se limita y en qué fase está. Sin él, solo la hora del servidor."""
        e = self.p.suyo(r)
        x = self.a.uno("SELECT u.*, x.titulo, x.detalle, x.permite, x.al_acabar, x.grabar FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1 OR u.guardado=1 AND u.cerrado>?) "
                       "ORDER BY u.fase='hecho', u.cerrado DESC LIMIT 1", e["id"], time.time() - 600)
        return web.json_response({"ahora": time.time(), **(self.del_alumno(x) if x else {})})

    # Cuando cambian las cuentas y los escritorios
    def al_borrar(self, e):
        self.a.hacer("UPDATE examen_puestos SET fase='hecho', bloqueado=0, cortada=0, aviso='El escritorio ya no existe.' WHERE escritorio=? AND (fase<>'hecho' OR bloqueado=1)", e["id"])
        self.cargar()

    def al_cambiar_dueno(self, e, nuevo):
        self.a.hacer("UPDATE examen_puestos SET bloqueado=0 WHERE escritorio=?", e["id"])       # en pleno examen no se puede cambiar; después, ya es de otra persona
        self.cargar()

    def al_borrar_persona(self, p, heredero):
        self.a.hacer("UPDATE examenes SET autor=? WHERE autor=?", heredero, p["id"])
        self.a.hacer("DELETE FROM examen_extra WHERE persona=?", p["id"])
        self.video.de_persona(p["id"])

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        antes = f"{categoria}/{viejo}"
        if nuevo:
            self.a.hacer("UPDATE examenes SET valor=?, nombre=? WHERE tipo='grupo' AND valor=?", f"{categoria}/{nuevo}", nuevo, antes)
        else:
            self.a.hacer("DELETE FROM examenes WHERE tipo='grupo' AND valor=? AND estado='programado'", antes)

    def al_borrar_categoria(self, categoria):
        self.a.hacer("DELETE FROM examenes WHERE tipo='grupo' AND substr(valor,1,?)=? AND estado IN('programado','acabado')", len(categoria) + 1, categoria + "/")
        self.cargar()

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE examenes SET autor=? WHERE autor=?", a["id"], de["id"])
        self.a.hacer("UPDATE examen_puestos SET persona=?, nombre=? WHERE persona=?", a["id"], a["nombre"], de["id"])
        self.a.hacer("UPDATE examen_videos SET persona=? WHERE persona=?", a["id"], de["id"])
        for t in ("examen_extra", "examen_intentos"):
            self.a.hacer(f"UPDATE OR REPLACE {t} SET persona=? WHERE persona=?", a["id"], de["id"])
        self.cargar()
