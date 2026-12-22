"""Una vez al día, con el servidor tranquilo, se hace lo que hará la primera clase: crear un escritorio, encenderlo, ver que contesta y que da imagen, y borrarlo.

No es de nadie: no sale en ninguna lista, ni en las cuotas ni en el uso. Tampoco quita sitio: solo empieza si sobra memoria, y si alguien la necesita mientras tanto se retira."""
import asyncio, datetime, io, logging, select, socket, time, uuid
from . import servicio
from .almacen import Problema

log = logging.getLogger("vdi")
RAM, HOLGURA = 1024, 2048       # lo que ocupa y lo que debe quedar libre además, para que quepa otro escritorio
ESQUEMA = """
CREATE TABLE IF NOT EXISTS comprobaciones(cuando REAL PRIMARY KEY, resultado TEXT NOT NULL CHECK(resultado IN('bien','mal','luego')), texto TEXT NOT NULL, segundos REAL NOT NULL, quien TEXT NOT NULL);
"""
FALLOS = {"disco": "no se ha podido crear el disco de un escritorio.", "encender": "un escritorio de prueba no ha podido arrancar.", "listo": "un escritorio de prueba ha arrancado, pero no contesta.",
          "imagen": "un escritorio de prueba ha arrancado, pero no da imagen.", "borrar": "el escritorio de prueba funcionó, pero no se ha podido borrar."}


class Cede(Exception):
    """Hace falta la memoria: se deja para luego."""


def saludo(fd):
    """¿Hay un servidor de pantalla al otro lado?"""
    with socket.socket(fileno=fd) as s:
        return bool(select.select([s], [], [], 5)[0]) and s.recv(12).startswith(b"RFB ")


def hay_imagen(jpg):
    """Una pantalla toda del mismo color no cuenta: es lo que se ve cuando el escritorio no ha llegado a dibujar nada."""
    from PIL import Image
    if not jpg:
        return False
    return any(alto - bajo > 24 for bajo, alto in Image.open(io.BytesIO(jpg)).convert("RGB").getextrema())


class Prueba:
    PLAZO, PASO = 180, 2

    def __init__(self, parte):
        self.a, self.s, self.m, self.p = parte.a, parte.s, parte.m, parte.p
        self.marcha, self.ceder, self.tarea = None, False, None

    def ajustes(self):
        return {"activa": True, "hora": "06:30", **self.a.ajuste("comprobacion", {})}

    def ultima(self):
        """La última que llegó a hacerse."""
        return self.a.uno("SELECT * FROM comprobaciones WHERE resultado<>'luego' ORDER BY cuando DESC LIMIT 1")

    def historial(self):
        return self.a.todos("SELECT * FROM comprobaciones ORDER BY cuando DESC LIMIT 30")

    def apuntar(self, resultado, texto, segundos, quien):
        # De los aplazamientos solo interesa el último.
        self.a.a_la_vez(("DELETE FROM comprobaciones WHERE resultado='luego' OR cuando<?", time.time() - 90 * 86400),
                        ("INSERT INTO comprobaciones VALUES(?,?,?,?,?)", time.time(), resultado, texto, segundos, quien))

    # Cuándo
    def pega(self):
        """Por qué no conviene ahora, o None."""
        usada = self.s.ram_en_uso()
        if usada + RAM + (HOLGURA if usada else 0) > self.s.ram_max or self.sobra() < RAM + HOLGURA:
            return "No había memoria de sobra."
        if self.m.espacio()["libre"] < 8 * 2**30:
            return "Queda muy poco disco."
        if self.s.ocupados:
            return "Se estaban preparando otros escritorios."

    def sobra(self):
        """Memoria que nadie ha pedido todavía, sin contar la que el equipo se guarda."""
        return servicio.memoria_libre() - self.a.uno("SELECT COALESCE(SUM(ram),0) n FROM escritorios WHERE estado='arrancando'")["n"] - self.s.ram_reserva

    def a_su_hora(self, ahora=None):
        """La de cada día. Si a esa hora no se puede, se vuelve a intentar cada diez minutos hasta la hora del día siguiente."""
        aj, ahora = self.ajustes(), ahora or datetime.datetime.now()
        if not aj["activa"] or self.marcha:
            return False
        h, m = map(int, aj["hora"].split(":"))
        toca = ahora.replace(hour=h, minute=m, second=0, microsecond=0)
        if toca > ahora:
            toca -= datetime.timedelta(days=1)
        if "desde" not in aj:                       # recién instalado: la primera, en la próxima hora que toque
            self.a.ajustar("comprobacion", aj := {**aj, "desde": ahora.timestamp()})
        u = self.a.uno("SELECT MAX(cuando) t FROM comprobaciones WHERE resultado<>'luego'")["t"] or 0
        luego = self.a.uno("SELECT MAX(cuando) t FROM comprobaciones WHERE resultado='luego'")["t"] or 0
        if toca.timestamp() <= max(aj["desde"], u) or ahora.timestamp() - luego < 600:
            return False
        pega = self.pega() or ("Había gente usando sus escritorios." if self.s.mirando and sum(self.s.mirando.values()) else None)
        if pega:
            self.apuntar("luego", pega + " Se vuelve a intentar cada diez minutos.", 0, "El portal")
            return False
        self.empezar("El portal")
        return True

    def pedir(self, quien):
        if self.marcha:
            raise Problema("Ya se está comprobando.", 409)
        if pega := self.pega():
            raise Problema(pega + " Prueba en otro momento: la comprobación no debe quitar sitio a nadie.", 409)
        self.empezar(quien)

    def empezar(self, quien):
        self.marcha, self.ceder = {"paso": "Creando un escritorio…", "desde": time.time()}, False
        self.tarea = asyncio.create_task(self.hacer(quien))

    def estorba(self):
        """Alguien enciende un escritorio: si va a quedar justo, la prueba se quita de en medio."""
        if self.marcha and (self.sobra() < RAM or self.s.ram_en_uso() + RAM > self.s.ram_max):
            self.ceder = True

    # Hacerla
    async def hacer(self, quien):
        t = time.monotonic()
        try:
            for intento in range(2):                # un tropiezo suelto no merece un aviso
                fallo = await self.una()
                if fallo:
                    log.warning("comprobación, intento %s: %s", intento + 1, fallo)
                if fallo in (None, "borrar"):
                    break
            texto = FALLOS[fallo] if fallo else "Crear, encender, ver la pantalla y borrar: todo funciona."
            self.apuntar("mal" if fallo else "bien", texto[0].upper() + texto[1:], time.monotonic() - t, quien)
        except Cede:
            self.apuntar("luego", "Se ha dejado a medias porque hacía falta la memoria. Se vuelve a intentar cada diez minutos.", time.monotonic() - t, quien)
        except Problema as err:
            self.apuntar("luego", str(err), 0, quien)
        except Exception:
            log.exception("comprobación")
            self.apuntar("mal", "No se ha podido terminar la comprobación. El detalle está en el registro del servicio.", time.monotonic() - t, quien)
        finally:
            self.marcha, self.s.prestada = None, 0

    async def una(self):
        """El paso que ha fallado, o None."""
        t = (self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista'", servicio.FABRICA) or
             self.a.uno("SELECT * FROM plantillas WHERE estado='lista' AND volumen LIKE 'base-%' ORDER BY creado LIMIT 1"))
        if not t:
            raise Problema("No hay ninguna plantilla con la que probar.")
        i, en_hilo = "prueba-" + uuid.uuid4().hex[:8], asyncio.to_thread
        # Como una fila recién creada: cada parte mira sus columnas al preparar la máquina.
        fabrica = {c["name"]: self.a.uno(f"SELECT {c['dflt_value']} v")["v"] if c["dflt_value"] else None for c in self.a.todos("PRAGMA table_info(escritorios)")}
        e = {**fabrica, "id": i, "uuid": str(uuid.uuid4()), "nombre": "Comprobación", "ram": RAM, "cpu": 1, "red": "internet", "generacion": 1, "plantilla": t["id"],
             "volumen": f"{self.m.prefijo}-{i}-g1.qcow2", "dueno": 0, "estado": "arrancando"}
        # Apuntado antes de crearlo: si el portal se cae, al volver se para la máquina (limpiar) y se borra el disco (Servicio.recoger).
        self.s.en_obra.add(e["volumen"])
        self.a.ajustar("comprobacion_marcha", {"uuid": e["uuid"], "volumen": e["volumen"]})
        self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", e["volumen"])
        paso = "disco"
        try:
            await en_hilo(self.m.disco_desde, t["volumen"], e["volumen"])
            paso, self.marcha["paso"] = "encender", "Encendiéndolo…"
            self.mirar_sitio()
            self.s.prestada = RAM
            await en_hilo(self.m.encender, e)
            paso, self.marcha["paso"] = "listo", "Esperando a que conteste…"
            await self.hasta(self.m.listo, e["uuid"], self.PLAZO)
            paso, self.marcha["paso"] = "imagen", "Mirando la pantalla…"
            await self.hasta(self.da_imagen, e["uuid"], 30)
            paso = None
        except (Cede, asyncio.CancelledError):
            raise
        except Exception as err:
            log.warning("comprobación, %s: %s", paso, str(err)[:300])
        finally:
            if self.marcha:
                self.marcha["paso"] = "Borrándolo…"
            quitado = await asyncio.shield(self.quitar(e["uuid"], e["volumen"]))
        return paso or (None if quitado else "borrar")

    def mirar_sitio(self):
        if self.ceder:
            raise Cede()

    async def hasta(self, f, identidad, plazo):
        fin = time.monotonic() + plazo
        while True:
            self.mirar_sitio()
            if await asyncio.to_thread(f, identidad):
                return
            if time.monotonic() > fin:
                raise TimeoutError(f"pasados {plazo} segundos")
            await asyncio.sleep(self.PASO)

    def da_imagen(self, identidad):
        fd = self.m.pantalla(identidad)
        return fd is not None and saludo(fd) and hay_imagen(self.m.miniatura(identidad))

    async def quitar(self, identidad, volumen):
        try:
            await asyncio.to_thread(self.m.forzar, identidad)
            await asyncio.to_thread(self.m.borrar_disco, volumen)
            bien = not await asyncio.to_thread(self.m.existe_disco, volumen)
        except Exception as err:
            log.warning("comprobación, al borrar: %s", str(err)[:300])
            bien = False
        self.s.en_obra.discard(volumen)
        if bien:
            self.a.a_la_vez(("DELETE FROM sobrantes WHERE volumen=?", volumen), ("DELETE FROM ajustes WHERE clave='comprobacion_marcha'",))
        return bien

    async def limpiar(self):
        """Al arrancar: lo que dejó a medias una caída."""
        if x := self.a.ajuste("comprobacion_marcha"):
            await self.quitar(x["uuid"], x["volumen"])

    async def cerrar(self):
        if self.tarea and not self.tarea.done():
            self.tarea.cancel()
            await asyncio.wait([self.tarea], timeout=30)
