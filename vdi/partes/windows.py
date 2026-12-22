"""Windows de principio a fin: el CD «Preparar este Windows», el paso a los controladores rápidos, saber si está listo y copias con identidad propia.

Un escritorio con Windows pasa por esto (columna «windows»):
  ''          recién creado. Arranca con hardware que Windows ya conoce (disco SATA, red Intel) y con el CD de preparación conectado.
  'avisado'   el CD ha terminado: se para en unos segundos para cambiarle el hardware. 'avisado-sata': igual, pero sin poder tocar el disco.
  'probando'  arranca por primera vez con el hardware virtio.
  'volviendo' no ha arrancado con él: se para y vuelve al de antes.
  'preparado' el agente contesta. Desde aquí se puede guardar como plantilla."""
import asyncio, functools, hashlib, json, logging, os, time, uuid
import aiohttp
from aiohttp import web
from .. import descarga, windows
from ..almacen import Problema
from ..archivos import Mudo
from ..hardware import MAX_MEDIOS, SIN
from ..web import PERSONA, cuerpo, solo
from . import Parte
from .visores import PROPIO

log = logging.getLogger("vdi")
QUIETO = ("apagado", "error")
GRANO = 65536                   # octetos: un trozo de un disco qcow2
AVISO = 25                      # segundos entre que se avisa y se para
PRUEBA, RENDIRSE = 420, 900     # segundos sin contestar para volver al hardware de antes, y para dejar entrar igualmente
VACIO = 8 * 2**20               # un disco recién creado no ha escrito nada
TECLAS, CADENCIA = 60, 0.5      # la pregunta del CD dura cinco segundos y sale entre el segundo 2 y el 15
RAPIDO = {"tarjeta_red": "virtio", "video": "virtio"}
LENTO = {"disco_bus": "sata", "tarjeta_red": "e1000e", "video": "vga"}
PREPARADO = "Windows ya está preparado. Guarda lo que tengas abierto: se va a parar y a iniciar solo para terminar."
FALTA = "Antes de guardarlo como plantilla hay que preparar este Windows: ábrelo y haz doble clic en «Preparar este Windows», en el CD."


class Modulo(Parte):
    columnas = {"escritorios": {"windows": "TEXT NOT NULL DEFAULT ''"}, "plantillas": {"windows": "TEXT NOT NULL DEFAULT ''"}}
    cada = 5

    def __init__(self, portal):
        super().__init__(portal)
        self.casa, self.bajando, self.fallo, self.sueltas = portal.datos / "windows", None, "", set()
        self.parar_a, self.seguir, self.pendientes = {}, set(), {}      # cuándo parar a cada uno, a quién hay que volver a iniciar y qué decirle al terminar
        self.s.windows = self

    def rutas(self):
        ad, g = functools.partial(solo, "admin"), functools.partial(solo, "alumno")
        return [web.post("/api/windows/controladores", ad(self.descargar)), web.put("/api/windows/controladores", ad(self.recibir)), web.get("/api/windows/{id}", g(self.ver)), web.post("/api/windows/{id}/cd", g(self.conectar))]

    async def abrir(self):
        if self.archivo.exists():       # el CD lleva guiones de esta versión del portal: si han cambiado, se rehace
            self._suelta(self.montar())

    async def cerrar(self):
        for t in (ts := [*self.sueltas, *([self.bajando] if self.bajando else [])]):
            t.cancel()
        await asyncio.gather(*ts, return_exceptions=True)

    def _suelta(self, corutina):
        t = asyncio.create_task(corutina)
        self.sueltas.add(t)
        t.add_done_callback(self.sueltas.discard)
        t.add_done_callback(lambda t: t.cancelled() or not t.exception() or log.error("windows", exc_info=t.exception()))
        return t

    # ---- El CD
    @property
    def archivo(self): return self.casa / windows.CONTROLADORES["archivo"]

    @property
    def equipos(self): return self.p.por_nombre["equipos"]

    def cd(self):
        x = self.a.ajuste("windows_cd") or {}
        return self.a.uno("SELECT * FROM medios WHERE id=? AND estado='listo'", x.get("medio", ""))

    async def montar(self, persona=None):
        """Escribe el CD en el almacén y lo ofrece al profesorado. Si ya está y no ha cambiado, no hace nada."""
        dato = await asyncio.to_thread(lambda: windows.imagen(self.archivo.read_bytes()))
        huella, antes = hashlib.sha256(dato).hexdigest(), self.a.ajuste("windows_cd") or {}
        viejo = self.a.uno("SELECT * FROM medios WHERE id=?", antes.get("medio", ""))
        if viejo and viejo["estado"] == "listo" and antes.get("huella") == huella:
            return
        i, ahora = uuid.uuid4().hex[:12], time.time()
        volumen = f"{self.m.prefijo}-medio-{i}.iso"
        self.a.hacer("INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,estado,origen,archivo,dueno,creado,tocado) VALUES(?,?,?,'iso',?,?,'subiendo','','preparar-windows.iso',?,?,?)", i,
                     "Preparar este Windows", "Controladores, agentes y ajustes. Se conecta solo al instalar un Windows.", volumen, len(dato), persona["id"] if persona else viejo and viejo["dueno"], ahora, ahora)

        def escribir():
            self.equipos.t.crudo(volumen, len(dato), True)
            v = self.equipos.t.volcar(volumen, 0, len(dato))
            v.escribir(dato); v.cerrar()
        await asyncio.to_thread(escribir)
        with self.a.cerrojo:
            self.a.hacer("UPDATE medios SET estado='listo', recibido=tam WHERE id=?", i)
            self.a.hacer("INSERT INTO compartido VALUES('medio',?,'rol','docente')", i)
            self.a.ajustar("windows_cd", {"medio": i, "huella": huella})
            if viejo:
                self.a.hacer("UPDATE escritorio_medios SET medio=? WHERE medio=?", i, viejo["id"])
                self.equipos._tirar(viejo)

    async def _quedarse(self, trozos, persona):
        """Guarda el instalador solo si es exactamente el que se espera."""
        c, h, n = windows.CONTROLADORES, hashlib.sha256(), 0
        self.casa.mkdir(mode=0o700, exist_ok=True)
        paso = self.casa / f".{uuid.uuid4().hex[:8]}"
        try:
            with open(paso, "wb") as f:
                async for x in trozos:
                    n += len(x)
                    if n > c["tam"]:
                        break
                    h.update(x)
                    f.write(x)
            if n != c["tam"] or h.hexdigest() != c["huella"]:
                raise Problema(f"No es el archivo esperado: tiene que ser «{c['archivo']}», versión {c['version']}, sin modificar.", 415)
            os.replace(paso, self.archivo)
        finally:
            paso.unlink(missing_ok=True)
        await self.montar(persona)

    async def descargar(self, r):
        """Descarga los controladores de Windows del proyecto virtio-win y prepara el CD «Preparar este Windows»."""
        if self.bajando and not self.bajando.done():
            raise Problema("Ya se están descargando.", 409)
        self.fallo, persona = "", r[PERSONA]

        async def ir():
            try:
                if self.archivo.exists():
                    return await self.montar(persona)
                async with descarga.abrir(windows.CONTROLADORES["url"], 0) as (resp, _, _):
                    await self._quedarse(resp.content.iter_chunked(2**20), persona)
            except Problema as err:
                self.fallo = str(err)
            except (aiohttp.ClientError, OSError, TimeoutError):
                self.fallo = "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
            except Exception:
                log.exception("controladores de Windows")
                self.fallo = "No se han podido preparar."
        self.bajando = asyncio.create_task(ir())
        self.p.anotar(r, "Añade los controladores de Windows")
        return web.json_response({"ok": True}, status=202)

    async def recibir(self, r):
        """Sube el instalador de controladores (virtio-win-guest-tools.exe), si el servidor no tiene internet."""
        async def trozos():
            while x := await asyncio.wait_for(r.content.read(2**20), 60):
                yield x
        await self._quedarse(trozos(), r[PERSONA])
        self.fallo = ""
        self.p.anotar(r, "Añade los controladores de Windows")
        return web.json_response({"ok": True})

    async def ver(self, r):
        """En qué punto está la preparación de un Windows, para quien puede cambiarlo."""
        _, e = self.equipos._editable(r)
        if not windows.es(e):
            raise Problema("Esto es solo para escritorios con Windows.", 404)
        return web.json_response({"paso": e["windows"], "cd": bool(self._con_cd(e["id"]))})

    async def conectar(self, r):
        """Conecta el CD de preparación a un Windows parado."""
        _, e = self.equipos._editable(r)
        await cuerpo(r)
        if not windows.es(e):
            raise Problema("Esto es solo para escritorios con Windows.")
        self.s.libre(e["id"])
        if e["estado"] not in QUIETO:
            raise Problema("Para el escritorio antes de conectar el CD.", 409)
        if not self._poner_cd(e["id"]):
            raise Problema("Falta el CD de preparación o ya hay cuatro medios conectados. Lo añade administración en «Medios».", 409)
        return web.json_response({"ok": True})

    def _poner_cd(self, i):
        cd, ya = self.cd(), [x["medio"] for x in self.a.todos("SELECT medio FROM escritorio_medios WHERE escritorio=? ORDER BY orden", i)]
        if not cd or cd["id"] not in ya and len(ya) >= MAX_MEDIOS:
            return False
        if cd["id"] not in ya:
            self.a.hacer("INSERT INTO escritorio_medios SELECT ?,?,COALESCE(MAX(orden),-1)+1 FROM escritorio_medios WHERE escritorio=?", i, cd["id"], i)
        return True

    def _con_cd(self, i):
        cd = self.cd()
        return bool(cd and self.a.uno("SELECT 1 FROM escritorio_medios WHERE escritorio=? AND medio=?", i, cd["id"])) and cd

    # ---- Enganches
    def estado(self, persona, res):
        filas = {f["id"]: f["windows"] for f in self.a.todos("SELECT id, windows FROM escritorios WHERE so LIKE 'win%'")}
        cd = self.cd()
        for e in res["escritorios"]:
            if e["id"] in filas:
                e["windows"] = {"preparado": filas[e["id"]] == "preparado", "paso": filas[e["id"]], "cd": bool(cd and cd["id"] in e.get("medios", ()))}
        res["windows"] = {"cd": bool(cd)}
        if persona["rol"] == "admin":
            res["windows"].update(bajando=bool(self.bajando and not self.bajando.done()), fallo=self.fallo, archivo=windows.CONTROLADORES["archivo"], version=windows.CONTROLADORES["version"])

    def antes_de_crear(self, persona, tipo, datos):
        if tipo == "plantilla" and (e := self.a.escritorio(datos.get("escritorio") or "")) and windows.es(e) and e["windows"] != "preparado":
            raise Problema(FALTA, 409)

    def al_crear(self, persona, e, datos):
        e = self.a.escritorio(e["id"])
        if not windows.es(e):
            return
        if e["plantilla"] == SIN:
            self._poner_cd(e["id"])
        elif w := self.a.uno("SELECT windows FROM plantillas WHERE id=?", e["plantilla"])["windows"]:
            self.a.hacer("UPDATE escritorios SET windows='preparado' WHERE id=?", e["id"])
            if "visores" not in datos:          # se entra por escritorio remoto con la misma cuenta que en la plantilla
                self.a.hacer("UPDATE escritorios SET visores=? WHERE id=?", w, e["id"])

    async def plantilla_guardada(self, e, t):
        self.a.hacer("UPDATE plantillas SET windows=? WHERE id=?", (e.get("visores") or json.dumps(PROPIO)) if windows.es(e) and e["windows"] == "preparado" else "", t["id"])

    def plantilla_copiada(self, t, nueva):
        self.a.hacer("UPDATE plantillas SET windows=(SELECT windows FROM plantillas WHERE id=?) WHERE id=?", t["id"], nueva)

    def dominio(self, e, raiz):
        """Mientras falta preparar, el mismo CD va también como disco virtio de solo lectura: así Windows deja puesto ese controlador para arrancar."""
        if not windows.es(e):
            return
        from ..hardware import _sub
        disp = raiz.find("devices")
        for d in disp.findall("disk[target]"):
            # Sin decirle de cuánto en cuánto se libera, Windows falla con «error de datos» al devolver el espacio de un disco virtio entero.
            if d.get("device", "disk") == "disk" and d.find("target").get("bus") == "virtio":
                _sub(d, "blockio", discard_granularity=str(GRANO))
        if e.get("windows") or not (cd := self._con_cd(e["id"])):
            return
        d = _sub(disp, "disk", type="file", device="disk")
        _sub(d, "driver", name="qemu", type="raw"); _sub(d, "source", file=self.m.ruta_disco(cd["volumen"]))
        _sub(d, "target", dev="vdp", bus="virtio"); _sub(d, "readonly"); _sub(d, "serial", "PREPARAR")

    def al_cambiar(self, e, antes):
        i = e["id"]
        if not windows.es(e):
            return
        if e["estado"] == "arrancando" and antes in QUIETO and not e["windows"]:
            self._suelta(self._pulsar(e))
        if e["estado"] == "listo" and i in self.pendientes:
            self.a.marcar(i, "listo", self.pendientes.pop(i))

    async def _pulsar(self, e):
        """El CD de Windows espera cinco segundos a que alguien pulse una tecla, y en inglés. La primera vez, con el disco vacío, la pulsa el portal."""
        cd = self.cd()
        if not self.a.uno("SELECT 1 FROM escritorio_medios x JOIN medios m ON m.id=x.medio WHERE x.escritorio=? AND m.tipo='iso' AND m.id<>?", e["id"], cd["id"] if cd else ""):
            return
        if (await asyncio.to_thread(self.m.volumen, e["volumen"]))["ocupado"] > VACIO:
            return
        for _ in range(TECLAS):
            await asyncio.sleep(CADENCIA)
            ahora = self.a.escritorio(e["id"])
            if not ahora or ahora["estado"] not in ("arrancando", "listo"):
                return
            try:
                await asyncio.to_thread(windows.tecla, self.m, e["uuid"])
            except Exception as err:            # se está encendiendo o apagando justo ahora
                log.debug("tecla en %s: %s", e["id"], err)

    # ---- Lo que el núcleo pregunta de un Windows
    def avisa(self, e):
        return e["windows"] in ("probando", "preparado")

    async def listo(self, e):
        # Sin preparar no hay agente: si está en marcha, ya hay pantalla que abrir. Y si un día deja de contestar, tampoco se queda nadie fuera.
        if not self.avisa(e) or time.monotonic() - self.s.desde.get(e["id"], 0) > RENDIRSE:
            return True
        return await asyncio.to_thread(windows.listo, self.m, e["uuid"])

    async def sin_identidad(self, e):
        try:
            if e["windows"] != "preparado":
                raise Problema(FALTA, 409)
            await asyncio.to_thread(windows.generalizar, self.m, e["uuid"])
        except Problema as err:
            self.pendientes[e["id"]] = str(err)     # sigue encendido: el aviso tiene que verse también cuando vuelva a «listo»
            raise

    async def vaciar_huecos(self, e):
        return await asyncio.to_thread(windows.vaciar_huecos, self.m, e["uuid"])

    # ---- Del CD al hardware rápido
    async def tarea(self):
        for e in self.a.todos("SELECT * FROM escritorios WHERE so LIKE 'win%' AND windows<>'preparado'"):
            if e["id"] in self.s.ocupados:
                continue
            try:
                await self.seguir_con(e)
            except Problema as err:
                log.info("preparar %s: %s", e["id"], err)
            except Exception:
                log.exception("preparar %s", e["id"])

    def _paso(self, i, paso, **mas):
        mas["windows"] = paso
        self.a.hacer(f"UPDATE escritorios SET {','.join(k + '=?' for k in mas)} WHERE id=?", *mas.values(), i)

    def _iniciar(self, i):
        if i in self.seguir:
            self.seguir.discard(i)
            self.s.encender(i)

    async def seguir_con(self, e):
        i, paso, estado = e["id"], e["windows"], e["estado"]
        lleva = time.monotonic() - self.s.desde.get(i, time.monotonic())
        if paso == "" and estado == "listo" and self._con_cd(i):
            x = await asyncio.to_thread(windows.marca, self.m, e["uuid"])
            if x and self.a.escritorio(i)["estado"] == "listo":
                v = {**PROPIO, **json.loads(e["visores"] or "{}"), "rdp": x["remoto"], "rdp_usuario": x["usuario"]}
                self._paso(i, "avisado" if x["disco"] else "avisado-sata", visores=json.dumps(v))
                self.a.marcar(i, "listo", PREPARADO)
                self.parar_a[i] = time.monotonic() + AVISO
        elif paso.startswith("avisado"):
            if estado in QUIETO:
                self._paso(i, "probando", **RAPIDO, **({"disco_bus": "virtio"} if paso == "avisado" else {}))
                self._iniciar(i)
            elif estado == "listo" and time.monotonic() > self.parar_a.setdefault(i, time.monotonic() + AVISO):
                self.parar_a.pop(i)
                self.seguir.add(i)
                self.s.apagar(i)
        elif paso == "probando":
            if estado in ("listo", "arrancando") and await asyncio.to_thread(windows.listo, self.m, e["uuid"]):
                self._paso(i, "preparado")
                if cd := self.cd():
                    self.a.hacer("DELETE FROM escritorio_medios WHERE escritorio=? AND medio=?", i, cd["id"])
            elif estado in ("listo", "arrancando") and lleva > PRUEBA:
                self._paso(i, "volviendo")
                self.seguir.add(i)
                self.s.apagar(i, forzar=True)
        elif paso == "volviendo" and estado in QUIETO:
            self._paso(i, "preparado", **LENTO)
            self.pendientes[i] = "Windows no arrancaba con los controladores rápidos: sigue con los de antes. Funciona igual, algo más despacio."
            self._iniciar(i)
