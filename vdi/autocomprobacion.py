"""Una vez al día, con el servidor tranquilo, se hace lo que hará la primera clase: crear un escritorio, encenderlo, ver que contesta y que da imagen, y borrarlo.

No es de nadie: no sale en ninguna lista, ni en las cuotas ni en el uso. Tampoco quita sitio: solo empieza si sobra memoria, y si alguien la necesita mientras tanto se retira.
Una vez por semana, además, recupera un escritorio de la última copia de seguridad, para saber que sirve."""
import asyncio, contextlib, datetime, io, json, logging, select, socket, sqlite3, time, uuid
from . import copias, servicio
from .almacen import Problema
from .hardware import DE_SERIE, FIRMWARE, HEREDA

log = logging.getLogger("vdi")
RAM, HOLGURA = 1024, 2048       # lo que ocupa y lo que debe quedar libre además, para que quepa otro escritorio
ESQUEMA = """
CREATE TABLE IF NOT EXISTS comprobaciones(cuando REAL PRIMARY KEY, resultado TEXT NOT NULL CHECK(resultado IN('bien','mal','luego')), texto TEXT NOT NULL, segundos REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL DEFAULT 'escritorio');
"""
FALLOS = {"disco": "no se ha podido crear el disco de un escritorio.", "encender": "un escritorio de prueba no ha podido arrancar.", "listo": "un escritorio de prueba ha arrancado, pero no contesta.",
          "imagen": "un escritorio de prueba ha arrancado, pero no da imagen.", "borrar": "el escritorio de prueba funcionó, pero no se ha podido borrar."}
DE_COPIA = {"traer": "un disco no se ha podido recuperar. Haz otra copia.", "encender": "el escritorio recuperado no ha podido arrancar.", "listo": "el escritorio recuperado arranca, pero no contesta.",
            "imagen": "el escritorio recuperado arranca, pero no da imagen.", "borrar": "el escritorio recuperado funcionó, pero no se ha podido borrar."}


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
        return {"activa": True, "hora": "06:30", "copia": True, **self.a.ajuste("comprobacion", {})}

    def ultima(self, que="escritorio"):
        """La última que llegó a hacerse."""
        return self.a.uno("SELECT * FROM comprobaciones WHERE resultado<>'luego' AND que=? ORDER BY cuando DESC LIMIT 1", que)

    def historial(self):
        return self.a.todos("SELECT * FROM comprobaciones ORDER BY cuando DESC LIMIT 30")

    def apuntar(self, resultado, texto, segundos, quien, que="escritorio"):
        # De los aplazamientos solo interesa el último.
        self.a.a_la_vez(("DELETE FROM comprobaciones WHERE resultado='luego' AND que=? OR cuando<?", que, time.time() - 90 * 86400),
                        ("INSERT INTO comprobaciones VALUES(?,?,?,?,?,?)", time.time(), resultado, texto, segundos, quien, que))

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
        u = self.a.uno("SELECT MAX(cuando) t FROM comprobaciones WHERE resultado<>'luego' AND que='escritorio'")["t"] or 0
        luego = self.a.uno("SELECT MAX(cuando) t FROM comprobaciones WHERE resultado='luego' AND que='escritorio'")["t"] or 0
        if toca.timestamp() <= max(aj["desde"], u) or ahora.timestamp() - luego < 600:
            return False
        pega = self.pega() or ("Había gente usando sus escritorios." if self.s.mirando and sum(self.s.mirando.values()) else None)
        if pega:
            self.apuntar("luego", pega + " Se vuelve a intentar cada diez minutos.", 0, "El portal")
            return False
        self.empezar("El portal")
        return True

    def pedir(self, quien, que="escritorio"):
        if self.marcha:
            raise Problema("Ya se está comprobando.", 409)
        if pega := self.pega():
            raise Problema(pega + " Prueba en otro momento: la comprobación no debe quitar sitio a nadie.", 409)
        self.empezar(quien, que)

    def empezar(self, quien, que="escritorio"):
        self.marcha, self.ceder = {"paso": "Creando un escritorio…", "desde": time.time()}, False
        self.tarea = asyncio.create_task(self.hacer(quien, que))

    def estorba(self):
        """Alguien enciende un escritorio: si va a quedar justo, la prueba se quita de en medio."""
        if self.marcha and (self.sobra() < RAM or self.s.ram_en_uso() + RAM > self.s.ram_max):
            self.ceder = True

    # Hacerla
    async def hacer(self, quien, que):
        try:
            await self.apuntando(que, quien, self.diaria if que == "escritorio" else self.copia)
            if que == "escritorio" and quien == "El portal" and self.ultima()["resultado"] == "bien" and not self.ceder and not self.pega() and self.toca_copia():
                await self.apuntando("copia", quien, self.copia)
        finally:
            self.marcha, self.s.prestada = None, 0

    async def apuntando(self, que, quien, f):
        t = time.monotonic()
        try:
            resultado, texto = await f()
        except Cede:
            resultado, texto = "luego", "Se ha dejado a medias porque hacía falta la memoria. " + ("Se vuelve a intentar cada diez minutos." if que == "escritorio" else "Se vuelve a intentar mañana.")
        except Problema as err:
            resultado, texto = "luego", str(err)
        except Exception:
            log.exception("comprobación")
            resultado, texto = "mal", "No se ha podido terminar la comprobación. El detalle está en el registro del servicio."
        self.apuntar(resultado, texto, time.monotonic() - t, quien, que)

    async def diaria(self):
        for intento in range(2):                # un tropiezo suelto no merece un aviso
            fallo = await self.una()
            if fallo:
                log.warning("comprobación, intento %s: %s", intento + 1, fallo)
            if fallo in (None, "borrar"):
                break
        texto = FALLOS[fallo] if fallo else "Crear, encender, ver la pantalla y borrar: todo funciona."
        return "mal" if fallo else "bien", texto[0].upper() + texto[1:]

    async def una(self):
        """El paso que ha fallado, o None."""
        t = (self.a.uno("SELECT * FROM plantillas WHERE id=? AND estado='lista'", servicio.FABRICA) or
             self.a.uno("SELECT * FROM plantillas WHERE estado='lista' AND volumen LIKE 'base-%' ORDER BY creado LIMIT 1"))
        if not t:
            raise Problema("No hay ninguna plantilla con la que probar.")
        return await self.probar("disco", lambda e, _: self.m.disco_desde(t["volumen"], e["volumen"]), plantilla=t["id"])

    async def probar(self, paso, poner, con_base=False, **equipo):
        """«poner» deja listos los discos. Devuelve el paso que ha fallado, o None."""
        i = "prueba-" + uuid.uuid4().hex[:8]
        # Como una fila recién creada: cada parte mira sus columnas al preparar la máquina.
        fabrica = {c["name"]: self.a.uno(f"SELECT {c['dflt_value']} v")["v"] if c["dflt_value"] else None for c in self.a.todos("PRAGMA table_info(escritorios)")}
        e = {**fabrica, "red": "internet", "plantilla": "", **equipo, "id": i, "uuid": str(uuid.uuid4()), "nombre": "Comprobación", "ram": RAM, "cpu": 1, "generacion": 1,
             "volumen": f"{self.m.prefijo}-{i}-g1.qcow2", "dueno": 0, "estado": "arrancando"}
        base = f"{self.m.prefijo}-{i}-g0.qcow2"
        volumenes = [e["volumen"], base] if con_base else [e["volumen"]]
        # Apuntado antes de crearlo: si el portal se cae, al volver se para la máquina (limpiar) y se borran los discos (Servicio.recoger).
        self.s.en_obra.update(volumenes)
        self.a.ajustar("comprobacion_marcha", {"uuid": e["uuid"], "volumenes": volumenes})
        for v in volumenes:
            self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", v)
        try:
            await self.sin_soltar(poner, e, base)
            paso, self.marcha["paso"] = "encender", "Encendiéndolo…"
            self.mirar_sitio()
            self.s.prestada = RAM
            await asyncio.to_thread(self.m.encender, e)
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
            quitado = await asyncio.shield(self.quitar(e["uuid"], volumenes))
            self.s.prestada = 0
        return paso or (None if quitado else "borrar")

    async def sin_soltar(self, f, *args):
        """En un hilo. Si se cancela, espera a que el hilo lo deje: todavía está escribiendo el disco que se va a borrar."""
        t = asyncio.ensure_future(asyncio.to_thread(f, *args))
        try:
            return await asyncio.shield(t)
        except asyncio.CancelledError:
            self.ceder = True
            await asyncio.wait([t], timeout=20)
            raise

    # Una copia de seguridad solo vale si se puede volver a usar: se recupera un escritorio en una máquina aparte, sin red, y se enciende
    async def copia(self):
        """(resultado, texto) de probar la última copia, sin tocar el escritorio de nadie."""
        self.marcha["paso"] = "Buscando la última copia…"
        try:
            de, candidatos = await self.sin_soltar(self.elegir)
        except copias.Danada as err:
            return "mal", str(err)
        if not candidatos:
            raise Problema("En la última copia no hay ningún escritorio que se pueda probar aquí. Los de Windows no se prueban.")
        libre = (await asyncio.to_thread(self.m.espacio))["libre"]
        candidatos = [x for x in candidatos if x["largo"] * 1.2 + copias.MARGEN < libre]
        if not candidatos:
            raise Problema("No hay sitio en el disco para recuperar un escritorio de prueba.")
        fallo = None
        for x in candidatos[:2]:                    # el primero puede haberlo estropeado quien lo usa: con otro se sale de dudas
            self.marcha["paso"] = "Recuperando un escritorio de la copia…"
            self.a.ajustar("copia_probada", [x["id"], *[y for y in self.a.ajuste("copia_probada", []) if y != x["id"]]][:200])
            fallo = await self.probar("traer", lambda e, base, x=x: self.traer(de, x, e["volumen"], base), con_base=bool(x["base"]), red="aislada", **x["equipo"])
            if fallo and not await asyncio.to_thread(de.is_dir):
                raise Problema("La copia ha dejado de estar disponible mientras se probaba.")
            if fallo in (None, "borrar"):
                break
        dia = time.strftime("%d/%m/%Y", time.localtime(copias.manifiesto(de)["cuando"]))
        return ("mal", f"Copia del {dia}: {DE_COPIA[fallo]}") if fallo else ("bien", f"Copia del {dia}: se ha recuperado un escritorio en una máquina aparte y arranca.")

    def elegir(self):
        """La última copia y qué se puede probar de ella: primero lo que hace más que no se prueba, y de eso lo que menos ocupa."""
        c = self.p.por_nombre["almacenaje"].copias
        if c.trabajo:
            raise Problema("Hay una tarea de copias en marcha.")
        de = next(iter(copias.todas(c.carpeta())), None)
        if not de:
            raise Problema("Todavía no hay ninguna copia de seguridad.")
        foto = self.p.datos / f".prueba-{uuid.uuid4().hex}.db"
        try:
            m = copias.manifiesto(de)
            c.sacar_base(de, m, foto)
            with contextlib.closing(sqlite3.connect(foto)) as db:
                db.row_factory = sqlite3.Row
                filas = [dict(x) for x in db.execute("SELECT * FROM escritorios")]
                bases = [{**json.loads(x["equipo"] or "{}"), "id": x["id"], "volumen": x["volumen"]} for x in db.execute("SELECT * FROM plantillas")]
        except OSError:
            raise Problema("No se ha podido leer la última copia de seguridad.")
        except (Problema, sqlite3.Error, ValueError, EOFError, copias.zstd.ZstdError):
            raise copias.Danada("La última copia está dañada: no se pueden leer sus cuentas. Haz otra.")
        finally:
            foto.unlink(missing_ok=True)
        discos = {q["volumen"]: q for q in m["discos"]}
        res = self.probables(filas, discos) or self.probables(bases, discos)
        hechas = {i: n for n, i in enumerate(self.a.ajuste("copia_probada", []))}
        return de, sorted(res, key=lambda x: (-hechas.get(x["id"], 10**6), x["largo"]))

    @staticmethod
    def probables(filas, discos):
        """Los que arrancan sin nada más que su disco: sin Windows ni UEFI, que necesitan más memoria y otros archivos."""
        res = []
        for x in filas:
            q, equipo = discos.get(x["volumen"]), {**DE_SERIE, **{k: x[k] for k in HEREDA if k in x}}
            if q and not FIRMWARE.get(equipo["firmware"], True) and not equipo["tpm"] and equipo["so"] in ("", "linux") and (not q["base"] or q["base"] in discos and not discos[q["base"]]["base"]):
                res.append({"id": x["id"], "disco": q, "base": discos.get(q["base"]), "equipo": equipo, "largo": q["largo"] + (discos[q["base"]]["largo"] if q["base"] else 0)})
        return res

    def traer(self, de, x, volumen, base):
        """También la base sale de la copia: lo que se prueba es que con ella basta."""
        parar = lambda: self.ceder
        q, b = x["disco"], x["base"]
        try:
            if b:
                self.m.subir(base, copias.leer(de / b["archivo"], b, parar), b["capacidad"], True)
            trozos = copias.leer(de / q["archivo"], q, parar)
            self.m.subir(volumen, copias.cambiar_base(trozos, self.m.ruta_disco(base)) if b else trozos, q["capacidad"], False)
        except copias.Parada:
            raise Cede()

    def toca_copia(self):
        """Una vez por semana. Si la última salió mal, todos los días hasta que salga bien."""
        if not self.ajustes()["copia"] or not self.p.por_nombre.get("almacenaje") or not self.a.ajuste("copias_ultima"):
            return False
        u = self.ultima("copia")
        return not u or time.time() - u["cuando"] > (0.8 if u["resultado"] == "mal" else 6.8) * 86400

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

    async def quitar(self, identidad, volumenes):
        try:
            await asyncio.to_thread(self.m.forzar, identidad)
            for v in volumenes:                     # el disco antes que su base
                await asyncio.to_thread(self.m.borrar_disco, v)
            bien = not any([await asyncio.to_thread(self.m.existe_disco, v) for v in volumenes])
        except Exception as err:
            log.warning("comprobación, al borrar: %s", str(err)[:300])
            bien = False
        self.s.en_obra.difference_update(volumenes)
        if bien:
            self.a.a_la_vez(*[("DELETE FROM sobrantes WHERE volumen=?", v) for v in volumenes], ("DELETE FROM ajustes WHERE clave='comprobacion_marcha'",))
        return bien

    async def limpiar(self):
        """Al arrancar: lo que dejó a medias una caída."""
        for f in self.p.datos.glob(".prueba-*.db"):
            f.unlink(missing_ok=True)
        if x := self.a.ajuste("comprobacion_marcha"):
            await self.quitar(x["uuid"], x["volumenes"])

    async def cerrar(self):
        if self.tarea and not self.tarea.done():
            self.tarea.cancel()
            await asyncio.wait([self.tarea], timeout=30)
