"""Reglas de los escritorios. La base de datos dice qué se quiere; libvirt, qué hay. Aquí se concilian."""
import asyncio, contextlib, logging, re, time, unicodedata, uuid
from .almacen import Problema, texto
from .csvs import llano
from .hardware import SIN
from .motor import EnUso, memoria_libre
from .permisos import alcance
from .windows import es

log = logging.getLogger("vdi")
RAMS, CPUS = (1024, 1536, 2048, 3072, 4096, 6144, 8192), (1, 2, 3, 4)
FABRICA = "debian13xfce"
SITIO = 2 * 2**30        # disco libre para que siga una máquina en pausa por falta de sitio
TARDA = "Tarda más de lo normal. Puedes abrirlo para ver qué ocurre."
CONGELADO = "En pausa: el servidor se ha quedado sin disco. No lo pares. Seguirá solo cuando haya sitio."
DE_PASO = ("creando", "restaurando", "borrando", "guardando", "copiando", "desechando", "papelera")


class Servicio:
    def __init__(self, almacen, motor, ram_max=16384, ram_reserva=3072):
        self.a, self.m, self.ram_max, self.ram_reserva = almacen, motor, ram_max, ram_reserva
        self.ocupados, self.tareas, self.desde, self.mirando, self.pedidos = set(), set(), {}, {}, {}
        self.turno, self.turno_discos = asyncio.Semaphore(6), asyncio.Semaphore(3)      # copiar discos no hace esperar a quien enciende
        self.escoba = asyncio.Lock()
        self.partes = []
        self.motivos = {}                   # por qué se va a parar cada uno, para decirlo cuando se pare
        self.seguidas = {}                  # cuándo se intentó que siguiera una máquina en pausa por falta de disco
        self.tras_caida = True              # hasta la primera vuelta de vigilancia: lo que aparezca parado no lo ha apagado nadie
        self.olvidar = lambda i: None       # el portal borra aquí la última captura
        self.vivos = set()                  # máquinas encendidas en la última vuelta de vigilancia
        self.prestada = 0                   # MB de la comprobación diaria, que se retira en cuanto alguien los necesita
        self.en_obra = set()                # discos a medio hacer: apuntados como sobrantes por si hay una caída, pero en uso
        # Los tres los pone la parte de almacenaje. Sin ella, se borra directamente.
        self.desechar = lambda e, persona: False        # True: va a la papelera
        self.conservar = lambda e, motivo: None         # orden SQL que guarda el disco que se deja de usar
        self.hueco = lambda volumen, entero=False: contextlib.nullcontext()     # reserva sitio para copiarlo, o lanza Problema
        self.windows = None                 # lo pone la parte de Windows: listo(e), avisa(e), sin_identidad(e) y vaciar_huecos(e)

    # Utilidades
    def pedir(self, i):
        e = self.a.escritorio(i)
        if not e:
            raise Problema("Ese escritorio ya no existe.", 404)
        return e

    async def siguiente_disco(self, e):
        """(generación, nombre) de su siguiente disco. Un resto apuntado se quita. Cualquier otro que ya exista se salta: puede ser trabajo que la base no conoce."""
        g = e["generacion"] + 1
        while True:
            n = f"{self.m.prefijo}-{e['id']}-g{g}.qcow2"
            if self.a.uno("SELECT 1 FROM sobrantes WHERE volumen=?", n):
                await asyncio.to_thread(self.m.borrar_disco, n)
            if not await asyncio.to_thread(self.m.existe_disco, n):
                return g, n
            g += 1

    def sin(self, i):
        """Lo que un escritorio no tiene ahora mismo, y por qué: {qué: texto}."""
        res = {}
        for x in self.partes:
            res |= x.quita(i)
        return res

    def exige(self, i, que):
        if por := self.sin(i).get(que):
            raise Problema(por, 409)

    def libre(self, i, cambia=True):
        """cambia: se va a tocar su disco, su equipo o su dueño, no solo a encender o parar."""
        e = self.pedir(i)
        if e["estado"] == "papelera":
            raise Problema("Ese escritorio está en la papelera.", 404)
        if i in self.ocupados or e["estado"] in DE_PASO:
            raise Problema("El escritorio está ocupado. Espera a que termine.", 409)
        if cambia:
            self.exige(i, "cambios")
        return e

    def marcar(self, i, estado, aviso=""):
        antes = (self.a.escritorio(i) or {}).get("estado")
        self.desde[i] = time.monotonic()
        self.pedidos.pop(i, None)
        if estado != "apagando":            # el motivo se escribe a la vez que el estado: nadie llega a verlo parado sin saber por qué
            motivo = self.motivos.pop(i, "")
            aviso = aviso or (motivo if estado in ("apagado", "error") else "")
        self.a.marcar(i, estado, aviso)
        if antes != estado:
            e = self.a.escritorio(i)
            for x in self.partes:
                try:
                    x.al_cambiar(e, antes)
                except Exception:
                    log.exception("al_cambiar de %s", type(x).__module__)

    def permitir(self, e):
        """Todo lo que puede impedir un encendido: memoria, cuotas, reservas, mantenimiento."""
        self.comprobar_ram(e)
        for x in self.partes:
            x.antes_de_encender(e)

    def lanzar(self, i, corutina, disco=False):
        """disco: puede tardar minutos copiando."""
        self.ocupados.add(i)

        async def envuelta():
            try:
                async with self.turno_discos if disco else self.turno:
                    await corutina
            except Exception as err:
                log.exception("escritorio %s", i)
                if self.a.escritorio(i):
                    self.marcar(i, "error", str(err)[:200] if isinstance(err, Problema) else "No se ha podido completar la operación.")
            finally:
                self.ocupados.discard(i)
        t = asyncio.create_task(envuelta())
        self.tareas.add(t)
        t.add_done_callback(self.tareas.discard)
        return t

    def gasta(self, e):
        """¿Ocupa memoria? Quien guarda su plantilla o copia su disco la ocupa hasta que su máquina se para."""
        return e["estado"] in ("arrancando", "listo", "apagando") or e["estado"] in DE_PASO and e["uuid"] in self.vivos

    def ram_en_uso(self):
        return sum(e["ram"] for e in self.a.todos("SELECT ram, uuid, estado FROM escritorios") if self.gasta(e))

    def comprobar_ram(self, e):
        if self.ram_en_uso() + e["ram"] > self.ram_max:
            raise Problema("No queda memoria para otro escritorio. Para alguno e inténtalo de nuevo.", 409)
        # Lo recién encendido aún no ha ocupado su memoria: se descuenta entero mientras arranca. Si se queda atascado ahí, ya la ocupa.
        ahora = time.monotonic()
        pendiente = sum(x["ram"] for x in self.a.todos("SELECT id, ram FROM escritorios WHERE estado='arrancando'") if ahora - self.desde.get(x["id"], ahora) < 180)
        if memoria_libre() + self.prestada - pendiente - e["ram"] < self.ram_reserva:
            raise Problema("El servidor va justo de memoria ahora mismo. Apaga algún escritorio.", 409)

    def validar_equipo(self, ram, cpu, red):
        if ram not in RAMS or cpu not in CPUS or red not in ("internet", "aislada"):
            raise Problema("Revisa la memoria, los procesadores y la red.")

    async def listo(self, e):
        """Nuestra imagen avisa desde dentro. Un sistema instalado a mano no tiene por qué llevar agente: si está en marcha, ya hay pantalla que abrir."""
        if self.windows and es(e):
            return await self.windows.listo(e)
        return bool(e.get("so")) or await asyncio.to_thread(self.m.listo, e["uuid"])

    async def sin_identidad(self, e):
        """Antes de copiar su disco a una plantilla."""
        if self.windows and es(e):
            await self.windows.sin_identidad(e)
        elif not e.get("so"):
            await asyncio.to_thread(self.m.limpiar_identidad, e["uuid"])

    async def vaciar_huecos(self, e):
        return await (self.windows.vaciar_huecos(e) if self.windows and es(e) else asyncio.to_thread(self.m.vaciar_huecos, e["uuid"]))

    # Acciones
    def crear(self, nombre, dueno, plantilla, ram, cpu, red, encender=False, persona=None, datos=None):
        nombre = texto(nombre, "el nombre del escritorio", 40)
        self.validar_equipo(ram, cpu, red)
        p = self.plantilla(plantilla)
        if type(dueno) is not int or not self.a.uno("SELECT 1 FROM personas WHERE id=?", dueno):
            raise Problema("Elige a quién pertenece.")
        for x in self.partes:
            x.antes_de_crear(persona or self.a.uno("SELECT * FROM personas WHERE id=?", dueno), "escritorio", {**(datos or {}), "dueno": dueno, "ram": ram, "cpu": cpu})
        e = self.a.nuevo_escritorio(nombre, dueno, p["id"], ram, cpu, red, self.m.prefijo, persona and persona["id"])
        try:
            for x in self.partes:
                x.al_crear(persona, e, datos or {})
        except Exception:
            self.a.hacer("DELETE FROM escritorios WHERE id=?", e["id"])
            raise
        self.lanzar(e["id"], self._crear(e["id"], encender))
        return e

    def plantilla(self, t):
        p = self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista'", t if isinstance(t, str) else "")
        if not p:
            raise Problema("Elige una plantilla disponible.")
        return p

    async def _crear(self, i, encender=False):
        e = self.pedir(i)
        await self.capa_nueva(e, e["volumen"])
        self.marcar(i, "apagado")
        if encender:
            await self._encender(i)

    async def capa_nueva(self, e, nuevo):
        """Disco sobre la versión de la plantilla que esté publicada ahora mismo."""
        for x in self.partes:
            if await x.traer_disco(e, nuevo):
                return
        if e["plantilla"] == SIN:
            return await asyncio.to_thread(self.m.disco_vacio, nuevo, e["disco_gb"])
        for intento in (1, 2):
            p = self.a.uno("SELECT * FROM plantillas WHERE id=?", e["plantilla"])
            try:
                await asyncio.to_thread(self.m.disco_desde, p["volumen"], nuevo, *([e["disco"]] if e.get("disco") else []))
                break
            except Exception:       # se ha publicado otra versión justo ahora
                if intento == 2 or self.a.uno("SELECT volumen v FROM plantillas WHERE id=?", e["plantilla"])["v"] == p["volumen"]:
                    raise
        if "version" in p:
            self.a.hacer("UPDATE escritorios SET version=? WHERE id=?", p["version"], e["id"])

    def encender(self, i):
        e = self.libre(i, False)
        if e["estado"] in ("arrancando", "listo"):
            return
        if e["estado"] == "apagando":       # la máquina de antes todavía existe: se daría por arrancada y se apagaría enseguida
            raise Problema("El escritorio se está parando. Espera a que termine para iniciarlo.", 409)
        self.permitir(e)
        if e["estado"] == "error" and not e.get("tocado"):      # no llegó a crearse, o nadie lo ha usado: se repite desde ahí
            self.marcar(i, "creando")
            self.lanzar(i, self._crear(i, True))
            return
        self.marcar(i, "arrancando")
        self.lanzar(i, self._encender(i, True))

    async def _encender(self, i, reservado=False):
        e = self.pedir(i)
        if not reservado:
            try:
                self.permitir(e)
            except Problema as err:
                self.marcar(i, "apagado", str(err))
                return
            self.marcar(i, "arrancando")
        if not await asyncio.to_thread(self.m.existe_disco, e["volumen"]):
            raise Problema("Falta el disco del escritorio. " + ("Recupéralo de una copia de seguridad." if e["plantilla"] == SIN else "Recupéralo de una copia de seguridad o restáuralo para volver a empezar."))
        await asyncio.to_thread(self.m.encender, e)

    def apagar(self, i, forzar=False):
        e = self.libre(i, False)
        if e["estado"] == "apagado":
            return
        self.marcar(i, "apagando")

        async def pedirlo():
            await asyncio.to_thread(self.m.forzar if forzar else self.m.apagar, e["uuid"])
            self.desde[i] = time.monotonic()        # el plazo cuenta desde que lo sabe la máquina, no desde que se puso a la cola
        self.lanzar(i, pedirlo())

    def reset(self, i):
        self.reiniciar(i, True)

    def reiniciar(self, i, forzar=False):
        e = self.libre(i, False)
        if e["estado"] != "listo":
            raise Problema("Solo se puede reiniciar un escritorio encendido.", 409)
        self.marcar(i, "arrancando")

        async def reinicio():
            await asyncio.to_thread(self.m.reset if forzar else self.m.reiniciar, e["uuid"])
            avisa = bool(self.windows and es(e) and self.windows.avisa(e))
            if e.get("so") and not avisa:
                return                      # sin agente no hay forma de saber si ha hecho caso: queda «Forzar reinicio»
            for _ in range(360 if avisa else 60):       # el «listo» de antes del reinicio no cuenta
                await asyncio.sleep(0.5)
                if not await self.listo(e):
                    return
            raise Problema("El escritorio no ha respondido a la orden de reinicio.")
        self.lanzar(i, reinicio())

    def restaurar(self, i):
        e = self.libre(i)
        if e["plantilla"] == SIN:
            raise Problema("Este escritorio no sale de una plantilla: no hay nada a lo que volver.", 409)
        encendido = e["estado"] in ("listo", "arrancando")
        self.marcar(i, "restaurando")
        self.olvidar(i)
        self.lanzar(i, self._restaurar(i, encendido))

    async def _restaurar(self, i, encender=False):
        e = self.pedir(i)
        await asyncio.to_thread(self.m.forzar, e["uuid"])
        g, nuevo = await self.siguiente_disco(e)
        self.en_obra.add(nuevo)
        try:
            self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", nuevo)        # si el portal se cae aquí, al repetirlo se sabe que es un resto
            await self.capa_nueva(e, nuevo)
            self.a.cambiar_disco(i, e["volumen"], nuevo, g, guardar=self.conservar(e, "Antes de restaurar"))
        finally:
            self.en_obra.discard(nuevo)
        for x in self.partes:
            x.al_restaurar(self.a.escritorio(i))
        self.marcar(i, "apagado")
        await self.recoger()
        if encender:
            await self._encender(i)

    def borrar(self, i, persona=None):
        """A la papelera, si se conserva algo en ella; si no, para siempre."""
        e = self.libre(i)
        if self.desechar(e, persona):
            return
        self.borrar_del_todo(i)

    def borrar_del_todo(self, i):
        self.marcar(i, "borrando")
        self.olvidar(i)
        return self.lanzar(i, self._borrar(i))

    async def _borrar(self, i):
        e = self.pedir(i)
        await asyncio.to_thread(self.m.forzar, e["uuid"])
        await asyncio.to_thread(self.m.borrar_disco, e["volumen"])
        for x in self.partes:
            x.al_borrar(e)
        self.a.hacer("DELETE FROM escritorios WHERE id=?", i)
        self.desde.pop(i, None)
        self.pedidos.pop(i, None)
        self.seguidas.pop(i, None)
        self.motivos.pop(i, None)
        await self.recoger()

    async def recoger(self):
        sobra = "SELECT volumen FROM sobrantes WHERE volumen NOT IN(SELECT volumen FROM plantillas)"
        async with self.escoba:
            for f in self.a.todos(sobra):
                # Se vuelve a mirar justo antes: mientras se borraba el anterior ha podido terminar la obra de este, y ya no sobra.
                if f["volumen"] in self.en_obra or not self.a.uno(sobra + " AND volumen=?", f["volumen"]):
                    continue
                try:
                    await asyncio.to_thread(self.m.borrar_disco, f["volumen"], f["volumen"].startswith("base-"))      # o una de fábrica que ya se ha renovado
                    self.a.hacer("DELETE FROM sobrantes WHERE volumen=?", f["volumen"])
                except EnUso:           # versión anterior de una plantilla que alguien usa todavía: ya le tocará
                    pass
                except Exception:
                    log.exception("sobrante %s", f["volumen"])

    # Plantillas
    def guardar_plantilla(self, i, nombre, detalle, persona=None):
        e = self.libre(i)
        nombre, detalle = texto(nombre, "el nombre de la plantilla", 40), texto(detalle or "", "la descripción", 140, vacio=True)
        if e["estado"] != "listo":
            raise Problema("Enciende el escritorio antes de guardarlo como plantilla.", 409)
        if persona:
            for x in self.partes:
                x.antes_de_crear(persona, "plantilla", {"escritorio": i})
        t = uuid.uuid4().hex[:12]
        self.a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES(?,?,?,?,'guardando',?,?)", t, nombre, detalle,
                     f"{self.m.prefijo}-plantilla-{t}.qcow2", time.time(), persona and persona["id"])
        self.marcar(i, "guardando")
        self.lanzar(i, self._guardar(i, t), disco=True)
        return t

    async def _guardar(self, i, t):
        e, p = self.pedir(i), self.a.uno("SELECT * FROM plantillas WHERE id=?", t)
        try:
            async with self.hueco(e["volumen"], True):
                await self.sin_identidad(e)
                if not await self.parar(e, self.paciencia(e)):
                    raise Problema("El escritorio no se ha apagado a tiempo. La plantilla no se ha guardado.")
                await asyncio.to_thread(self.m.copiar_disco, e["volumen"], p["volumen"])
            for x in self.partes:
                await x.plantilla_guardada(e, p)
            self.a.hacer("UPDATE plantillas SET estado='lista' WHERE id=?", t)
            self.marcar(i, "apagado")
        except Exception:
            await self._quitar_plantilla(p)
            raise

    def paciencia(self, e):
        """Segundos de apagado ordenado. Un sistema instalado a mano (Windows, por ejemplo) se toma más tiempo."""
        return 240 if e.get("so") else 60

    async def parar(self, e, espera=60, forzar=False):
        """Apagado ordenado. Devuelve si la máquina ha quedado parada."""
        fin, otra = time.monotonic() + espera, 0
        while e["uuid"] in await asyncio.to_thread(self.m.en_marcha):
            if time.monotonic() >= otra:        # un sistema que está arrancando puede no hacer caso a la primera
                otra = time.monotonic() + 10
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.m.apagar, e["uuid"])
            if time.monotonic() > fin:
                if forzar:
                    await asyncio.to_thread(self.m.forzar, e["uuid"])
                return forzar
            await asyncio.sleep(0.5)
        return True

    async def _quitar_plantilla(self, p):
        for x in self.partes:
            x.plantilla_quitada(p)
        # Su disco puede servir todavía a un duplicado o a un escritorio antiguo: «recoger» lo borra cuando no lo use nadie.
        propio = p["volumen"].startswith(self.m.prefijo + "-")
        self.a.a_la_vez(*([("INSERT OR IGNORE INTO sobrantes VALUES(?)", p["volumen"])] if propio else []),
                        ("DELETE FROM compartido WHERE tipo='plantilla' AND objeto=?", p["id"]), ("DELETE FROM plantillas WHERE id=?", p["id"]))
        await self.recoger()

    def grupos_de(self, categoria):
        """Nombres de grupo que ya están en uso en una categoría. La parte «personas» añade los que aún no tienen a nadie."""
        return [x["grupo"] for x in self.a.todos("SELECT DISTINCT grupo FROM personas WHERE categoria=? AND grupo<>''", categoria)]

    def nombre_grupo(self, categoria, nombre, vacio=False):
        """Nombre limpio. «smx 1a» y «SMX 1A» son el mismo grupo: manda el que ya existe. Si de antes hay varios, el escrito igual."""
        nombre = texto(nombre or "", "el grupo", 30, vacio=vacio)
        iguales = [g for g in self.grupos_de(categoria) if llano(g) == llano(nombre)] if nombre else []
        return nombre if nombre in iguales or not iguales else iguales[0]

    # Clase completa. Repetirla no duplica: reutiliza a quien ya está en el grupo.
    async def preparar_clase(self, grupo, nombres, plantilla, ram, cpu, red, encender, persona=None, datos=None):
        grupo = texto(grupo, "el grupo", 30)
        categoria = persona["categoria"] if persona else "general"
        if persona and persona["rol"] == "admin" and (datos or {}).get("categoria"):
            categoria = datos["categoria"]
            if not isinstance(categoria, str) or not self.a.uno("SELECT 1 FROM categorias WHERE id=?", categoria):
                raise Problema("Elige una categoría.")
        grupo = self.nombre_grupo(categoria, grupo)
        nuevo = persona and persona["rol"] == "docente" and not self.a.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", persona["id"], grupo)
        if nuevo and grupo in self.grupos_de(categoria):       # también si aún no tiene a nadie
            raise Problema("Ese grupo ya existe y no es tuyo. Pide a quien gestiona las cuentas que te lo asigne.", 403)
        if not isinstance(nombres, list) or not 1 <= len(nombres) <= 40:
            raise Problema("Escribe entre 1 y 40 nombres, uno por línea.")
        unicos, repetidos = {}, []
        for n in (texto(n, "cada nombre") for n in nombres):
            if llano(n) in unicos:
                repetidos.append(n)
            unicos.setdefault(llano(n), n)
        self.validar_equipo(ram, cpu, red)
        p, res, primero, bien = self.plantilla(plantilla), [], None, 0
        fallos = [f"{n}: está dos veces en la lista y se ha hecho una. Si son dos personas, añade algo que las distinga." for n in repetidos]
        if nuevo:
            self.a.hacer("INSERT INTO docencia VALUES(?,?)", persona["id"], grupo)
        for nombre in unicos.values():      # las contraseñas ya creadas solo se ven en la respuesta: lo que falle con una persona no la tira
            try:
                ya, clave = self.en_el_grupo(nombre, grupo, categoria, "alumno"), None
                if ya:
                    pid, usuario = ya["id"], ya["usuario"]
                else:
                    for x in self.partes:
                        x.antes_de_crear(persona, "persona", {**(datos or {}), "grupo": grupo, "categoria": categoria, "rol": "alumno"})
                    usuario = self.usuario_para(nombre)
                    pid, clave = await asyncio.to_thread(self.a.crear_persona, usuario, nombre, grupo, "alumno", None, categoria)
                    bien += 1
                res.append({"nombre": nombre, "usuario": usuario, "clave": clave})
                if not self.a.uno("SELECT 1 FROM escritorios WHERE dueno=? AND plantilla=? AND estado NOT IN('papelera','desechando')", pid, plantilla):
                    self.crear(p["nombre"], pid, plantilla, ram, cpu, red, encender, persona, datos)
                bien += 1
            except Exception as err:
                if not isinstance(err, Problema):
                    log.exception("preparar clase: %s", nombre)
                primero = primero or err
                fallos.append(f"{nombre}: {err if isinstance(err, Problema) else 'no se ha podido completar.'}")
        if not bien:
            if nuevo:
                self.a.hacer("DELETE FROM docencia WHERE persona=? AND grupo=?", persona["id"], grupo)
            raise primero
        return res, fallos

    def en_el_grupo(self, nombre, grupo, categoria, rol=None):
        """Quien ya está en ese grupo con ese nombre. «JOSE GIL» y «José Gil» son la misma persona; si hay de las dos formas, la escrita igual."""
        l = [p for p in self.a.todos("SELECT * FROM personas WHERE grupo=? AND categoria=? AND (? IS NULL OR rol=?) ORDER BY id", grupo, categoria, rol, rol) if llano(p["nombre"]) == llano(nombre)]
        return next((p for p in l if p["nombre"] == nombre), l[0] if l else None)

    def usuario_para(self, nombre):
        plano = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode().lower()
        trozos = re.findall(r"[a-z0-9]+", plano)
        base = ".".join(trozos[:2])[:26].strip(".")
        if len(base) < 2:
            base = "alumno"
        n, u = 1, base
        while self.a.uno("SELECT 1 FROM personas WHERE usuario=?", u):
            n += 1
            u = f"{base}{n}"
        return u

    def sobre_grupo(self, grupo, accion, persona=None, categoria=None):
        donde, args = alcance(persona) if persona else ("1", [])
        if accion not in ("encender", "apagar", "restaurar"):
            raise Problema("Acción desconocida.")
        hechos, fallos, categoria = 0, [], categoria if isinstance(categoria, str) else None
        es = self.a.todos("SELECT e.id, e.estado, p.nombre, p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno "
                          f"WHERE p.grupo=? AND (? IS NULL OR p.categoria=?) AND p.rol='alumno' AND e.estado NOT IN('papelera','desechando') AND {donde} ORDER BY p.nombre", grupo, categoria, categoria, *args)
        if len({e["categoria"] for e in es}) > 1:
            raise Problema(f"Hay un grupo «{grupo}» en más de una categoría. Di en cuál: recarga la página e inténtalo de nuevo.", 409)
        for e in es:
            if (accion == "encender" and e["estado"] in ("listo", "arrancando")
                    or accion == "apagar" and e["estado"] in ("apagado", "apagando")):
                continue
            try:
                getattr(self, accion)(e["id"])
                hechos += 1
            except Problema as err:
                fallos.append(f"{e['nombre']}: {err}")
        return {"hechos": hechos, "fallos": fallos}

    # Conciliación
    async def retomar(self):
        """Tras una caída del portal, termina lo que quedó a medias. Todos los pasos se pueden repetir."""
        for p in self.a.todos("SELECT * FROM plantillas WHERE estado IN('guardando','borrando')"):
            await self._quitar_plantilla(p)
        sigue = {"creando": self._crear, "restaurando": self._restaurar, "borrando": self._borrar}
        for e in self.a.todos("SELECT * FROM escritorios"):
            if e["estado"] == "guardando":
                self.marcar(e["id"], "apagado", "Se interrumpió el guardado de la plantilla.")
            elif e["estado"] == "copiando":     # la copia a medias está en sobrantes. Si el disco ya se había cambiado, el de antes es un punto
                self.marcar(e["id"], "apagado", "Se interrumpió la copia del disco. No se ha perdido nada: mira sus puntos de recuperación.")
            elif e["estado"] in sigue:
                self.lanzar(e["id"], sigue[e["estado"]](e["id"]))
        await self.recoger()

    async def conciliar(self):
        # La foto de la base va primero: lo que empiece después no se juzga con datos viejos.
        filas = [e for e in self.a.todos("SELECT * FROM escritorios") if e["id"] not in self.ocupados and e["estado"] not in DE_PASO]
        vivos = self.vivos = await asyncio.to_thread(self.m.en_marcha)
        congeladas = await asyncio.to_thread(self.m.congeladas)

        async def uno(e):
            i, vivo = e["id"], e["uuid"] in vivos
            lleva = time.monotonic() - self.desde.setdefault(i, time.monotonic())
            nuevo = aviso = None
            forzar = False
            if vivo and e["uuid"] in congeladas and e["estado"] in ("arrancando", "listo", "apagando"):
                self.desde[i] = time.monotonic()        # en pausa no puede ni arrancar ni apagarse: el plazo empieza cuando siga
                if e["aviso"] != CONGELADO:
                    self.a.marcar(i, e["estado"], CONGELADO)
                if time.monotonic() - self.seguidas.get(i, -1e9) > 30 and (await asyncio.to_thread(self.m.espacio))["libre"] > SITIO:
                    self.seguidas[i] = time.monotonic()
                    await asyncio.to_thread(self.m.seguir, e["uuid"])
                return
            if e["aviso"] == CONGELADO:
                self.a.marcar(i, e["estado"], "")
                e = {**e, "aviso": ""}
            if e["estado"] == "arrancando":
                if not vivo:
                    nuevo = ("error", "El escritorio se apagó mientras arrancaba.")
                elif await self.listo(e):
                    nuevo = ("listo", "" if e["aviso"] == TARDA else e["aviso"])
                elif lleva > (480 if es(e) else 180) and not e["aviso"]:
                    aviso = TARDA
            elif e["estado"] == "listo" and not vivo:
                nuevo = ("apagado", "")
            elif e["estado"] == "apagando":
                nuevo, forzar = (None, lleva > (self.paciencia(e) if (e.get("so") or "").startswith("win") else 45)) if vivo else (("apagado", ""), False)
                if vivo and not forzar and lleva > 10 * self.pedidos.get(i, 1):
                    self.pedidos[i] = self.pedidos.get(i, 1) + 1
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(self.m.apagar, e["uuid"])
            elif e["estado"] in ("apagado", "error") and vivo:
                nuevo = ("arrancando", e["aviso"])      # algo ha fallado sin llegar a pararla: que no se pierda el porqué
            # Solo se aplica si nadie ha actuado mientras se comprobaba.
            ahora = self.a.escritorio(i)
            if i in self.ocupados or not ahora or (ahora["estado"], ahora["generacion"]) != (e["estado"], e["generacion"]):
                return
            if nuevo:
                self.marcar(i, *nuevo)
            elif aviso:
                self.a.marcar(i, e["estado"], aviso)
            elif forzar:
                self.marcar(i, "apagando")
                self.lanzar(i, asyncio.to_thread(self.m.forzar, e["uuid"]))
        for e, r in zip(filas, await asyncio.gather(*(uno(e) for e in filas), return_exceptions=True)):
            if isinstance(r, Exception):        # una máquina rara no deja a las demás sin vigilar
                log.error("escritorio %s", e["id"], exc_info=r)
        self.tras_caida = False

    async def vigilar(self):
        while True:
            try:
                await self.conciliar()
            except Exception:
                log.exception("conciliación")
            await asyncio.sleep(1)
