"""Equipos: medios de instalación, escritorios desde cero, edición, temporales, servidores y apagado automático."""
import asyncio, io, json, logging, re, time, uuid
import aiohttp
from aiohttp import web
from . import Parte
from .. import descarga, permisos
from ..almacen import Problema, texto
from ..hardware import DE_SERIE, FIRMWARE, HEREDA, MAX_MEDIOS, SIN, SISTEMAS, Taller, elegir, entero, revisar, vestir
from ..motor import CARPETA

log = logging.getLogger("vdi")
GIB = 2 ** 30
CABEZA, TROZO, RESERVA = 40960, 64 * 2 ** 20, 20 * GIB     # lo que hace falta para reconocer un ISO, lo que cabe en un PUT y lo que se deja libre
DISQUETES = (163840, 184320, 327680, 368640, 737280, 1228800, 1474560, 1720320, 2949120)
AJENOS = (b"QFI\xfb", b"QED\0", b"KDMV", b"COWD", b"vhdxfile", b"conectix", b"# Disk Desc")
AVISO, MAX_PORTADA = 300, 5 * 2 ** 20
QUIETO, VIVO = ("apagado", "error"), ("arrancando", "listo", "apagando")
FISICO = ("ram", "cpu", "red", "arranque", "medios", "video", "disco_bus", "tarjeta_red", "disco2")
MOTIVO = {"tiempo": "Se ha parado solo: llevaba encendido el tiempo máximo.", "inactividad": "Se ha parado solo porque nadie lo estaba usando."}
USAN = "escritorio_medios x JOIN escritorios e ON e.id=x.escritorio JOIN personas p ON p.id=e.dueno"


def reconocer(tipo, cabeza, tam):
    """Devuelve qué tiene de malo el archivo, o nada si parece lo que dice ser. Sin cabeza solo se juzga el tamaño."""
    if any(cabeza.startswith(x) for x in AJENOS):       # libvirt leería en su cabecera de qué otro disco depende
        return "Es un disco virtual, no una imagen de CD ni de disquete."
    if tipo == "disquete":
        return None if tam in DISQUETES else "No es una imagen de disquete: su tamaño no corresponde a ninguno."
    if tam < CABEZA or cabeza and cabeza[32769:32774] not in (b"CD001", b"BEA01"):
        return "No es una imagen ISO de CD o DVD."


def minutos(d, clave):
    v = d.get(clave)
    if type(v) is not int or v != 0 and not 10 <= v <= 10080:
        raise Problema("El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo.")
    return v


def menor(a, b):
    return min(a, b) if a and b else a or b


def retratar(dato):
    """Se vuelve a dibujar: del archivo original no queda nada, ni metadatos ni contenido escondido."""
    from PIL import Image, ImageOps
    try:
        img = Image.open(io.BytesIO(dato), formats=("PNG", "JPEG"))
        if img.width * img.height > 25_000_000 or min(img.size) < 16:
            raise ValueError
        img.draft("RGB", (1280, 720))
        img = ImageOps.exif_transpose(img).convert("RGBA")
        fondo = Image.new("RGBA", img.size, "#10272d")
        fondo.alpha_composite(img)
        salida = io.BytesIO()
        ImageOps.fit(fondo.convert("RGB"), (640, 360)).save(salida, "JPEG", quality=84)
        return salida.getvalue()
    except Exception:
        raise Problema("No se puede leer esa imagen. Usa un archivo PNG o JPG normal.")


class Modulo(Parte):
    esquema = f"""
    CREATE TABLE IF NOT EXISTS medios(
      id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', tipo TEXT NOT NULL, volumen TEXT NOT NULL, tam INTEGER NOT NULL DEFAULT 0,
      recibido INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', origen TEXT NOT NULL DEFAULT '', archivo TEXT NOT NULL DEFAULT '',
      dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL, tocado REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS escritorio_medios(escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, medio TEXT NOT NULL REFERENCES medios(id) ON DELETE CASCADE,
      orden INTEGER NOT NULL, PRIMARY KEY(escritorio, medio));
    CREATE TABLE IF NOT EXISTS apagados(categoria TEXT PRIMARY KEY, tras INTEGER NOT NULL DEFAULT 0, inactivo INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS tpm_sobrantes(uuid TEXT PRIMARY KEY);
    INSERT OR IGNORE INTO plantillas(id,nombre,detalle,volumen,estado,creado,activa) VALUES('{SIN}','Sin plantilla','','ninguno','lista',0,0);
    """
    columnas = {
        "escritorios": {"detalle": "TEXT NOT NULL DEFAULT ''", "so": "TEXT NOT NULL DEFAULT ''", "firmware": "TEXT NOT NULL DEFAULT 'bios'", "tpm": "INTEGER NOT NULL DEFAULT 0",
                        "disco_bus": "TEXT NOT NULL DEFAULT 'virtio'", "tarjeta_red": "TEXT NOT NULL DEFAULT 'virtio'", "video": "TEXT NOT NULL DEFAULT 'virtio'",
                        "arranque": "TEXT NOT NULL DEFAULT 'disco'", "disco_gb": "INTEGER NOT NULL DEFAULT 0", "disco2": "TEXT NOT NULL DEFAULT ''", "disco2_gb": "INTEGER NOT NULL DEFAULT 0",
                        "temporal": "INTEGER NOT NULL DEFAULT 0", "servidor": "INTEGER NOT NULL DEFAULT 0", "apagar_tras": "INTEGER NOT NULL DEFAULT 0", "apagar_inactivo": "INTEGER NOT NULL DEFAULT 0",
                        "prorroga": "INTEGER NOT NULL DEFAULT 0", "encendido": "REAL", "portada": "INTEGER NOT NULL DEFAULT 0", "nvram": "TEXT NOT NULL DEFAULT ''"},
        "plantillas": {"equipo": "TEXT NOT NULL DEFAULT '{}'", "nvram": "TEXT NOT NULL DEFAULT ''"}}
    cada = 10

    def __init__(self, portal):
        super().__init__(portal)
        self.t, self.inicio = Taller(self.m), time.time()
        self.escribiendo, self.bajadas, self.progreso = set(), {}, {}
        self.mirado, self.avisados, self.pendientes = {}, {}, set()
        self.caidos = {}                    # {servidor que se ha parado sin que nadie lo pida: cuándo volver a iniciarlo}
        self.pincel = asyncio.Semaphore(1)
        self.portadas = portal.datos / "portadas"
        self.portadas.mkdir(mode=0o700, exist_ok=True)

    def rutas(self):
        from ..web import solo
        g, d, ge, a = (lambda f, rol=rol: solo(rol, f) for rol in permisos.ROLES)
        return [
            web.post("/api/medios", d(self.medio_nuevo)), web.get("/api/medios/{id}", d(self.medio_ver)), web.put("/api/medios/{id}/datos", d(self.medio_datos)),
            web.post("/api/medios/{id}/{accion}", d(self.medio_accion)), web.delete("/api/medios/{id}", d(self.medio_borrar)),
            web.post("/api/equipos/{id}", g(self.editar)), web.post("/api/equipos/{id}/dueno", d(self.cambiar_dueno)), web.post("/api/equipos/{id}/seguir", g(self.seguir)),
            web.get("/api/equipos/{id}/aviso", g(self.aviso)), web.get("/api/equipos/{id}/xml", a(self.ver_xml)), web.get("/api/equipos/{id}/portada", g(self.portada_ver)),
            web.put("/api/equipos/{id}/portada", g(self.portada_poner)), web.delete("/api/equipos/{id}/portada", g(self.portada_quitar)),
            web.post("/api/apagado", ge(self.politica))]

    # Vida del portal
    async def abrir(self):
        for m in self.a.todos("SELECT * FROM medios WHERE estado IN('bajando','borrando')"):
            if m["estado"] == "borrando":
                self._tirar(m)
            else:
                self._medio(m["id"], estado="error", aviso="La descarga se interrumpió. Pulsa «Reintentar».")
        self.arranque = asyncio.create_task(self._servidores())

    async def cerrar(self):
        ts = [self.arranque, *self.bajadas.values(), *self.pendientes]
        for t in ts:
            t.cancel()
        await asyncio.gather(*ts, return_exceptions=True)

    def _suelta(self, corutina):
        t = asyncio.create_task(corutina)
        self.pendientes.add(t)
        t.add_done_callback(self.pendientes.discard)

    async def _servidores(self):
        """Los marcados como servidor arrancan con el portal. Si aún no caben, se insiste un rato."""
        faltan = {e["id"] for e in self.a.todos("SELECT id FROM escritorios WHERE servidor=1 AND estado NOT IN('papelera','desechando')")}
        for _ in range(100):
            if not faltan:
                return
            await asyncio.sleep(3)
            vivos = await asyncio.to_thread(self.m.en_marcha)       # tras un corte de luz la base todavía los cree encendidos
            for i in list(faltan):
                e = self.a.escritorio(i)
                if not e or not e["servidor"] or e["uuid"] in vivos:
                    faltan.discard(i)
                elif e["estado"] in QUIETO:
                    try:
                        self.s.encender(i)
                    except Problema as err:
                        self.a.marcar(i, e["estado"], f"No ha podido arrancar solo. {err}")
        self.caidos.update(dict.fromkeys(faltan, 0))

    def _levantar(self):
        for i, cuando in list(self.caidos.items()):
            e = self.a.escritorio(i)
            if not e or not e["servidor"] or e["estado"] not in QUIETO:
                if not e or e["estado"] != "arrancando":
                    del self.caidos[i]
            elif time.monotonic() > cuando and i not in self.s.ocupados:
                self.caidos[i] = time.monotonic() + 60
                try:
                    self.s.encender(i)
                except Problema as err:
                    self.a.marcar(i, e["estado"], f"No ha podido arrancar solo. {err}")

    async def tarea(self):
        self._apagados()
        self._levantar()
        for e in self.a.todos("SELECT id FROM escritorios WHERE temporal=1 AND estado='apagado' AND encendido IS NOT NULL"):
            self._quitar_temporal(e["id"])
        for m in self.a.todos("SELECT * FROM medios WHERE estado='subiendo' AND tocado<?", time.time() - 48 * 3600):
            if m["id"] not in self.escribiendo:
                self._tirar(m)
        await self._limpiar()

    async def _limpiar(self):
        await self.s.recoger()
        for f in self.a.todos("SELECT uuid FROM tpm_sobrantes"):
            try:
                await asyncio.to_thread(self.t.olvidar_tpm, f["uuid"])
                self.a.hacer("DELETE FROM tpm_sobrantes WHERE uuid=?", f["uuid"])
            except Exception:
                log.exception("TPM de %s", f["uuid"])

    # Enganches del núcleo
    def nvram_nueva(self, de):
        """Nombre para unas variables UEFI. Queda escrito en la base de datos: las copias de seguridad y la limpieza de discos solo conocen lo que está ahí."""
        return f"{self.m.prefijo}-{de}-{uuid.uuid4().hex[:8]}-vars.fd"

    def _soltar_nvram(self, n):
        if n and not self.a.uno("SELECT 1 FROM plantillas WHERE nvram=? UNION SELECT 1 FROM escritorios WHERE nvram=?", n, n):
            self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", n)

    def dominio(self, e, raiz):
        e, ver = {**DE_SERIE, "disco2": "", "disco2_gb": 0, **e}, e.get("solo_ver")
        disco2 = nvram = codigo = None
        if e["disco2"]:
            if not ver:
                self.m.disco_vacio(e["disco2"], e["disco2_gb"])
            disco2 = f"{CARPETA}/{e['disco2']}"
        if FIRMWARE[e["firmware"]]:
            nvram, codigo = f"{CARPETA}/{e['nvram']}", self.t.firmware(e["firmware"], ver)
            if not ver:
                self.t.preparar_nvram(e, e["nvram"], self.a.uno("SELECT nvram FROM plantillas WHERE id=?", e["plantilla"])["nvram"])
        vestir(e, raiz, disco2, [(m["tipo"], f"{CARPETA}/{m['volumen']}") for m in self._conectados(e["id"])], nvram, codigo)

    def _conectados(self, i):
        return self.a.todos("SELECT m.* FROM escritorio_medios x JOIN medios m ON m.id=x.medio WHERE x.escritorio=? AND m.estado='listo' ORDER BY x.orden", i)

    def al_crear(self, persona, e, datos):
        c, medios = dict(DE_SERIE), None
        if e["plantilla"] == SIN:
            s = SISTEMAS.get(datos.get("so")) if isinstance(datos.get("so"), str) else None
            if not s:
                raise Problema("Elige qué sistema vas a instalar.")
            c.update({k: s[k] for k in HEREDA if k != "so"}, so=datos["so"])
            c["disco_gb"] = entero(datos.get("disco_gb", min(s["disco"], self.a.ajuste("disco_maximo", 200))), 1, self.a.ajuste("disco_maximo", 200), "el tamaño del disco en GB")
            if c["so"] != "win11":          # Windows 11 no se instala sin arranque seguro ni TPM
                if "firmware" in datos:
                    c["firmware"] = elegir(datos, "firmware", tuple(FIRMWARE), "el tipo de arranque")
                if "tpm" in datos:
                    c["tpm"] = int(datos["tpm"] is True)
            otros = datos.get("medios", [])
            medios = self._elegir_medios(persona, [datos.get("medio"), *(m for m in otros if m != datos.get("medio"))] if isinstance(otros, list) else None, ())
        else:
            c.update(json.loads(self.a.uno("SELECT equipo FROM plantillas WHERE id=?", e["plantilla"])["equipo"]))
        c = revisar(datos, c)
        if datos.get("temporal") is True:
            c["temporal"] = 1
        for k in ("apagar_tras", "apagar_inactivo"):
            if k in datos:
                c[k] = minutos(datos, k)
        if "parar_solo" in datos:
            c["apagar_inactivo"] = self._parar_solo(datos["parar_solo"])
        c["detalle"] = texto(datos.get("detalle") or "", "la descripción", 255, vacio=True)
        c["nvram"] = self.nvram_nueva(e["id"]) if FIRMWARE[c["firmware"]] else ""
        self._guardar(e["id"], c, medios)

    def _parar_solo(self, v):
        """Viene del diálogo de «Preparar una clase», como texto."""
        return minutos({"m": int(v) if isinstance(v, str) and v.isascii() and v.isdigit() and len(v) < 6 else None}, "m")

    def antes_de_crear(self, persona, tipo, datos):
        if tipo == "persona" and "parar_solo" in datos:     # antes de crear a nadie, no con la primera cuenta ya hecha
            self._parar_solo(datos["parar_solo"])

    def _elegir_medios(self, persona, ids, ya):
        if not isinstance(ids, list) or len(ids) > MAX_MEDIOS or len(set(map(str, ids))) != len(ids):
            raise Problema(f"Se pueden conectar hasta {MAX_MEDIOS} medios distintos.")
        l = [self.a.uno("SELECT * FROM medios WHERE id=?", i if isinstance(i, str) else "") for i in ids]
        for m in l:
            if not m or m["id"] not in ya and not (m["estado"] == "listo" and self.ve(persona, m)):
                raise Problema("Elige un medio disponible.")
        if sum(m["tipo"] == "disquete" for m in l) > 2:
            raise Problema("Se pueden conectar dos disquetes como mucho.")
        return ids

    def _guardar(self, i, cambios, medios=None):
        assert set(cambios) <= {*self.columnas["escritorios"], "nombre", "ram", "cpu", "red"}
        with self.a.cerrojo:
            if cambios:
                self.a.hacer(f"UPDATE escritorios SET {','.join(k + '=?' for k in cambios)} WHERE id=?", *cambios.values(), i)
            if medios is not None:
                self.a.hacer("DELETE FROM escritorio_medios WHERE escritorio=?", i)
                for n, m in enumerate(medios):
                    self.a.hacer("INSERT INTO escritorio_medios VALUES(?,?,?)", i, m, n)

    def al_cambiar(self, e, antes):
        i = e["id"]
        if e["estado"] == "arrancando" and antes not in ("listo", "arrancando"):
            self._guardar(i, {"encendido": time.time(), "prorroga": 0})
        elif e["estado"] in ("restaurando", "guardando", "copiando", "papelera") or antes == "papelera":
            self._guardar(i, {"encendido": None})       # al terminar queda parado, pero no es un apagado: un temporal no se borra
        if e["estado"] != "listo":
            self.avisados.pop(i, None)
            self.mirado.pop(i, None)
        if e["servidor"] and e["estado"] in QUIETO and antes in ("listo", "arrancando"):
            self.caidos.setdefault(i, time.monotonic() + 60)    # no al momento: puede estar apagándose el equipo entero
        elif e["estado"] in ("apagando", "listo"):
            self.caidos.pop(i, None)
        if e["estado"] == "apagado" and antes in VIVO and e["temporal"]:
            asyncio.get_running_loop().call_soon(self._quitar_temporal, i, self.s.tras_caida)

    def al_restaurar(self, e):
        """Con el disco de la plantilla, también sus variables UEFI, y el TPM de cero (preparar_nvram). Volver a un punto conserva los dos."""
        if e["nvram"]:
            self._guardar(e["id"], {"nvram": self.nvram_nueva(e["id"])})
            self._soltar_nvram(e["nvram"])

    # Cuando cambian las cuentas
    def al_borrar_persona(self, p, heredero):
        self.a.hacer("UPDATE medios SET dueno=? WHERE dueno=?", heredero, p["id"])

    def al_mudar(self, de, a):
        if permisos.al_menos(a, "docente"):
            self.a.hacer("UPDATE medios SET dueno=? WHERE dueno=?", a["id"], de["id"])

    def al_cambiar_categoria(self, p, nueva):
        if p["rol"] != "admin":
            permisos.dejar_de_compartir(self.a, "medio", "medios", p["id"], p["categoria"])

    def al_borrar_categoria(self, categoria):
        self.a.hacer("DELETE FROM apagados WHERE categoria=?", categoria)

    def _quitar_temporal(self, i, caida=False, espera=True):
        e = self.a.escritorio(i)
        if e and e["temporal"] and e["estado"] == "apagado":
            final = self.s.m.final(e["uuid"])
            if final is None and not caida and espera:      # el aviso de libvirt puede llegar un momento después
                asyncio.get_running_loop().call_later(2, self._quitar_temporal, i, False, False)
                return
            caida = caida or not final                      # solo se elimina si consta que lo apagaron
            try:
                self.s.libre(i)
                if caida:                       # un corte de luz o una caída no es «ya he terminado»: que se pueda recuperar
                    self.s.borrar(i)
                else:
                    self.s.borrar_del_todo(i)   # sin pasar por la papelera: para eso es temporal
                self.a.anotar("portal", f"Lleva a la papelera el escritorio temporal «{e['nombre']}», que no se apagó bien" if caida else f"Elimina el escritorio temporal «{e['nombre']}»")
            except Problema:
                pass                        # ocupado: lo recoge la siguiente vuelta

    def al_borrar(self, e):
        for v in (e["disco2"], e["nvram"]):
            if v:
                self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", v)
        if e["tpm"]:
            self.a.hacer("INSERT OR IGNORE INTO tpm_sobrantes VALUES(?)", e["uuid"])
        (self.portadas / (e["id"] + ".jpg")).unlink(missing_ok=True)
        if e["disco2"] or e["tpm"] or e["nvram"]:
            self._suelta(self._limpiar())

    async def plantilla_guardada(self, e, t):
        nueva = self.nvram_nueva("plantilla-" + t["id"]) if e["nvram"] else ""
        if nueva:
            self.s.en_obra.add(nueva)
        try:
            if nueva:
                await asyncio.to_thread(self.t.copiar, e["nvram"], nueva)
            antes = self.a.uno("SELECT nvram FROM plantillas WHERE id=?", t["id"])
            self.a.hacer("UPDATE plantillas SET equipo=?, nvram=? WHERE id=?", json.dumps({k: e[k] for k in HEREDA}), nueva, t["id"])
            self._soltar_nvram(antes and antes["nvram"])        # la de la versión anterior
        finally:
            self.s.en_obra.discard(nueva)

    def plantilla_copiada(self, t, nueva):
        self.a.hacer("UPDATE plantillas SET equipo=?, nvram=? WHERE id=?", t["equipo"], t["nvram"], nueva)     # tampoco cambia nunca: se comparte

    def plantilla_quitada(self, t):
        x = self.a.uno("SELECT nvram FROM plantillas WHERE id=?", t["id"])      # la fila que llega puede ser de antes de guardar el equipo
        if x and x["nvram"]:
            self.a.hacer("UPDATE plantillas SET nvram='' WHERE id=?", t["id"])
            self._soltar_nvram(x["nvram"])

    # Estado de la página
    def estado(self, persona, res):
        donde, args = self.p.alcance(persona)
        filas = {f["id"]: f for f in self.a.todos(
            "SELECT e.id, e.detalle, e.so, e.firmware, e.tpm, e.disco_bus, e.tarjeta_red, e.video, e.arranque, e.disco_gb, e.disco2_gb, e.temporal, e.servidor, e.apagar_tras, "
            f"e.apagar_inactivo, e.portada, e.creador FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}", *args)}
        con = {}
        for x in self.a.todos(f"SELECT x.escritorio, x.medio FROM {USAN} WHERE {donde} ORDER BY x.orden", *args):
            con.setdefault(x["escritorio"], []).append(x["medio"])
        docente = permisos.al_menos(persona, "docente")
        for e in res["escritorios"]:
            f = filas.get(e["id"])
            if not f:
                continue
            e.update(f, medios=con.get(e["id"], []), editable=docente or f["creador"] == persona["id"], propio=e["plantilla"] == SIN)
            if e["propio"]:
                e["plantilla_nombre"] = SISTEMAS.get(f["so"], {"nombre": "Copia"})["nombre"]      # una copia de una entrega puede ser de nuestro Debian
            if e["id"] in self.avisados:
                e["apaga"], e["apaga_por"] = self.avisados[e["id"]]
        so = {t["id"]: json.loads(t["equipo"]).get("so", "") for t in self.a.todos("SELECT id, equipo FROM plantillas WHERE equipo<>'{}'")}
        res["plantillas"] = [{**t, "so": so.get(t["id"], "")} for t in res["plantillas"] if t["id"] != SIN]
        res["medios"] = [self._publico(persona, m) for m in self.a.todos(
            "SELECT m.*, p.nombre dueno_nombre, (SELECT COUNT(*) FROM escritorio_medios WHERE medio=m.id) usos FROM medios m LEFT JOIN personas p ON p.id=m.dueno WHERE m.estado<>'borrando' ORDER BY m.creado")
            if self.gobierna(persona, m) or m["estado"] == "listo" and self.ve(persona, m)]
        res["sistemas"] = [{"id": k, **v} for k, v in SISTEMAS.items()]
        if permisos.al_menos(persona, "gestor"):
            res["apagados"] = {f["categoria"]: {"tras": f["tras"], "inactivo": f["inactivo"]} for f in self.a.todos("SELECT * FROM apagados")
                               if persona["rol"] == "admin" or f["categoria"] == persona["categoria"]}

    # Medios
    def _publico(self, persona, m):
        r = {k: m[k] for k in ("id", "nombre", "detalle", "tipo", "tam", "recibido", "estado", "aviso", "dueno", "creado", "usos")}
        r["dueno_nombre"], r["mio"] = m["dueno_nombre"] or "Cuenta eliminada", self.gobierna(persona, m)
        if r["mio"]:
            r.update(archivo=m["archivo"], de_red=bool(m["origen"]))
        if m["id"] in self.progreso:
            r["recibido"], r["tam"] = self.progreso[m["id"]]
        return r

    def gobierna(self, p, m):
        return p["rol"] == "admin" or m["dueno"] == p["id"] or p["rol"] == "gestor" and m["dueno"] is not None and permisos.alcanza(self.a, p, m["dueno"])

    def ve(self, p, m):
        return self.gobierna(p, m) or permisos.accesible(self.a, p, "medio", m["id"], m["dueno"])

    def propio(self, r):
        from ..web import PERSONA
        m = self.a.uno("SELECT * FROM medios WHERE id=? AND estado<>'borrando'", r.match_info["id"])
        if not m or not self.gobierna(r[PERSONA], m):
            raise Problema("Ese medio no existe.", 404)
        return m, r[PERSONA]

    def _medio(self, i, **cambios):
        cambios["tocado"] = time.time()
        self.a.hacer(f"UPDATE medios SET {','.join(k + '=?' for k in cambios)} WHERE id=?", *cambios.values(), i)

    def _tirar(self, m):
        with self.a.cerrojo:
            self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", m["volumen"])
            self.a.hacer("DELETE FROM compartido WHERE tipo='medio' AND objeto=?", m["id"])
            self.a.hacer("DELETE FROM medios WHERE id=?", m["id"])
        self._suelta(self._limpiar())

    async def _cabe(self, tam, menos=0):
        maximo = self.a.ajuste("medio_max_gb", 12)
        if tam > maximo * GIB:
            raise Problema(f"El archivo ocupa demasiado: el máximo son {maximo} GB.", 413)
        libre = (await asyncio.to_thread(self.m.espacio))["libre"]
        apalabrado = self.a.uno("SELECT COALESCE(SUM(tam-recibido),0) n FROM medios WHERE estado IN('subiendo','bajando')")["n"] - menos
        if libre - apalabrado - tam < RESERVA:
            raise Problema("No queda sitio en el servidor para ese archivo. Borra algún medio, plantilla o escritorio.", 507)

    async def medio_nuevo(self, r):
        """Apunta un CD o un disquete: nombre, detalle, tipo (iso o disquete) y tam (bytes) para subirlo, o url para descargarlo."""
        from ..web import PERSONA, cuerpo
        d, p = await cuerpo(r), r[PERSONA]
        nombre, detalle = texto(d.get("nombre"), "el nombre del medio", 60), texto(d.get("detalle") or "", "la descripción", 255, vacio=True)
        if d.get("tipo") not in ("iso", "disquete"):
            raise Problema("Elige si es un CD o DVD, o un disquete.")
        url, tam = d.get("url"), 0
        if url:
            url = str(descarga.revisar(url))
        else:
            tam = d.get("tam")
            if type(tam) is not int or tam <= 0:
                raise Problema("Elige un archivo que no esté vacío.")
            if mal := reconocer(d["tipo"], b"", tam):
                raise Problema(mal)
            await self._cabe(tam)
        for x in self.s.partes:
            x.antes_de_crear(p, "medio", {**d, "tam": tam})
        i = uuid.uuid4().hex[:12]
        volumen = f"{self.m.prefijo}-medio-{i}.{'iso' if d['tipo'] == 'iso' else 'img'}"
        archivo = d.get("archivo") if isinstance(d.get("archivo"), str) else ""
        self.a.hacer("INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,estado,origen,archivo,dueno,creado,tocado) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     i, nombre, detalle, d["tipo"], volumen, tam, "bajando" if url else "subiendo", url or "", archivo[:255], p["id"], time.time(), time.time())
        if url:
            self._bajar(i)
        else:
            try:
                await asyncio.to_thread(self.t.crudo, volumen, tam, True)
            except Exception:
                self._tirar(self.a.uno("SELECT * FROM medios WHERE id=?", i))
                raise
        self.p.anotar(r, f"Añade el medio «{nombre}»")
        return web.json_response({"id": i, "trozo": TROZO}, status=201)

    async def medio_ver(self, r):
        """Un medio y quién lo usa."""
        m, p = self.propio(r)
        donde, args = permisos.alcance(p)
        usan = self.a.todos(f"SELECT e.nombre, p.nombre de, e.estado, ({donde}) visible FROM {USAN} WHERE x.medio=?", *args, m["id"])
        dueno = self.a.uno("SELECT nombre FROM personas WHERE id=?", m["dueno"])
        m.update(usos=len(usan), dueno_nombre=dueno and dueno["nombre"])
        return web.json_response({**self._publico(p, m), "compartido": permisos.compartido_con(self.a, "medio", m["id"]), "otros": sum(not u["visible"] for u in usan),
                                  "usan": [{k: u[k] for k in ("nombre", "de", "estado")} for u in usan if u["visible"]]})

    async def medio_datos(self, r):
        """Sube un trozo del archivo. En la dirección, desde: el byte en el que empieza."""
        m, _ = self.propio(r)
        i, desde, largo = m["id"], r.query.get("desde", ""), r.content_length
        if m["estado"] != "subiendo" or i in self.escribiendo:
            raise Problema("Ese medio no está esperando datos.", 409)
        if not re.fullmatch(r"\d{1,15}", desde, re.A) or int(desde) != m["recibido"]:
            return web.json_response({"error": "La subida sigue por otro punto.", "recibido": m["recibido"]}, status=409)
        desde = int(desde)
        if not largo or largo > TROZO or desde + largo > m["tam"]:
            raise Problema("El trozo no tiene el tamaño esperado.", 413)
        self.escribiendo.add(i)
        try:
            v, escrito = await asyncio.to_thread(self.t.volcar, m["volumen"], desde, largo), 0
            try:
                junto, sigue = bytearray(), True
                while sigue:
                    try:
                        dato = await asyncio.wait_for(r.content.read(2 ** 20), 60)
                    except (Exception, asyncio.CancelledError):
                        dato = b""          # red cortada o portal cerrándose: lo que ha llegado se aprovecha
                    sigue = bool(dato)
                    junto += dato
                    if junto and (len(junto) >= 2 ** 20 or not sigue):
                        if escrito + len(junto) > largo:
                            raise Problema("Petición no válida.")
                        await asyncio.to_thread(v.escribir, bytes(junto))
                        escrito += len(junto)
                        junto.clear()
            except BaseException:
                v.abortar()
                raise
            await asyncio.to_thread(v.cerrar)
            recibido = desde + escrito
            self._medio(i, recibido=recibido)
            if desde < CABEZA <= recibido or recibido == m["tam"]:
                await self._comprobar(self.a.uno("SELECT * FROM medios WHERE id=?", i))
        finally:
            self.escribiendo.discard(i)
        return web.json_response({"recibido": recibido, "listo": recibido == m["tam"]})

    async def _comprobar(self, m):
        """Con el principio ya se sabe si es lo que dice ser: no se deja subir varios gigas para nada."""
        cabeza = await asyncio.to_thread(self.t.leer, m["volumen"], 0, min(CABEZA, m["tam"]))
        if mal := reconocer(m["tipo"], cabeza, m["tam"]):
            if not m["origen"]:
                self._tirar(m)
            raise Problema(mal, 415)
        if m["recibido"] == m["tam"]:
            self._medio(m["id"], estado="listo", aviso="")

    def _bajar(self, i):
        t = self.bajadas[i] = asyncio.create_task(self._descargar(i))
        t.add_done_callback(lambda _: (self.bajadas.pop(i, None), self.progreso.pop(i, None)))

    async def _descargar(self, i):
        aviso = "No se ha podido descargar. Comprueba la dirección y pulsa «Reintentar»."
        try:
            for vuelta in range(4):
                await asyncio.sleep(3 * vuelta)
                try:
                    return await self._tramo(i)
                except (aiohttp.ClientError, OSError, TimeoutError) as err:
                    log.info("descarga de %s: %s", i, type(err).__name__)
        except Problema as err:
            aviso = str(err)
        except asyncio.CancelledError:
            aviso = "Descarga detenida."
        except Exception:
            log.exception("descarga de %s", i)
        if self.a.uno("SELECT 1 FROM medios WHERE id=? AND estado='bajando'", i):
            self._medio(i, estado="error", aviso=aviso)

    async def _tramo(self, i):
        m = self.a.uno("SELECT * FROM medios WHERE id=?", i)
        async with descarga.abrir(m["origen"], m["recibido"]) as (r, desde, tam):
            if desde and tam != m["tam"]:
                self._medio(i, recibido=0, tam=0)
                raise Problema("El archivo ha cambiado en su servidor. Pulsa «Reintentar» para empezar de nuevo.")
            if not desde:
                if mal := reconocer(m["tipo"], b"", tam):
                    raise Problema(mal)
                await self._cabe(tam, m["tam"] - m["recibido"])
                dueno = self.a.uno("SELECT * FROM personas WHERE id=?", m["dueno"])
                for x in self.s.partes if dueno else ():        # hasta ahora no se sabía cuánto ocupa
                    x.antes_de_crear(dueno, "medio", {"tam": tam, "medio": i})
                await asyncio.to_thread(self.m.borrar_disco, m["volumen"])
                await asyncio.to_thread(self.t.crudo, m["volumen"], tam, True)
                self._medio(i, tam=tam, recibido=0)
            v, hecho, principio = await asyncio.to_thread(self.t.volcar, m["volumen"], desde, tam - desde), desde, bytearray()
            try:
                async for dato in r.content.iter_chunked(2 ** 20):
                    if hecho + len(dato) > tam:
                        raise Problema("Ese servidor envía más datos de los anunciados.")
                    if hecho < CABEZA and not desde:
                        principio += dato
                        if len(principio) >= min(CABEZA, tam) and (mal := reconocer(m["tipo"], bytes(principio), tam)):
                            raise Problema(mal)
                    await asyncio.to_thread(v.escribir, dato)
                    hecho += len(dato)
                    self.progreso[i] = (hecho, tam)
            except Problema:
                v.abortar()
                raise
            except BaseException:           # detenida o cortada: se guarda por dónde iba
                try:
                    v.cerrar()
                    self._medio(i, recibido=hecho)
                except Exception:
                    log.exception("cierre de %s", i)
                raise
            await asyncio.to_thread(v.cerrar)
        self._medio(i, recibido=hecho)
        if hecho < tam:
            raise aiohttp.ClientPayloadError("incompleta")
        await self._comprobar(self.a.uno("SELECT * FROM medios WHERE id=?", i))

    async def medio_accion(self, r):
        """editar (nombre, detalle), compartir (lista), dueno (dueno), detener o reintentar."""
        from ..web import cuerpo
        d, (m, p), que = await cuerpo(r), self.propio(r), r.match_info["accion"]
        i, nota = m["id"], None
        if que == "editar":
            self._medio(i, nombre=texto(d.get("nombre"), "el nombre del medio", 60), detalle=texto(d.get("detalle") or "", "la descripción", 255, vacio=True))
            nota = "Cambia el medio"
        elif que == "compartir":
            permisos.compartir(self.a, p, "medio", i, d.get("lista"))
            nota = "Cambia con quién comparte el medio"
        elif que == "dueno":
            nuevo = self.a.uno("SELECT * FROM personas WHERE id=?", d["dueno"] if type(d.get("dueno")) is int else 0)
            if not nuevo or not permisos.alcanza(self.a, p, nuevo["id"]) or not permisos.al_menos(nuevo, "docente"):
                raise Problema("Elige a alguien del profesorado.")
            for x in self.s.partes:
                x.antes_de_crear(nuevo, "medio", {"tam": m["tam"], "cambio": True})
            self._medio(i, dueno=nuevo["id"])
            nota = f"Pasa a {nuevo['usuario']} el medio"
        elif que == "detener":
            if t := self.bajadas.get(i):
                t.cancel()
        elif que == "reintentar":
            if m["estado"] != "error" or not m["origen"] or i in self.bajadas:
                raise Problema("No hay ninguna descarga que reintentar.", 409)
            self._medio(i, estado="bajando", aviso="")
            self._bajar(i)
            nota = "Vuelve a descargar el medio"
        else:
            raise Problema("Acción desconocida.", 404)
        if nota:
            self.p.anotar(r, f"{nota} «{m['nombre']}»")
        return web.json_response({"ok": True})

    async def medio_borrar(self, r):
        """Elimina un medio."""
        m, p = self.propio(r)
        if m["id"] in self.escribiendo:
            raise Problema("Se está subiendo ahora mismo. Detén la subida antes.", 409)
        donde, args = permisos.alcance(p)
        vivos = self.a.todos(f"SELECT e.nombre, p.nombre de, ({donde}) visible FROM {USAN} WHERE x.medio=? AND e.estado NOT IN('apagado','error','papelera')", *args, m["id"])
        if vivos:
            v = next((x for x in vivos if x["visible"]), None)
            quien = f"«{v['nombre']}», de {v['de']}" if v else "un escritorio de otra persona"
            raise Problema(f"Ahora mismo lo usa {quien}{f' y {len(vivos) - 1} más' if len(vivos) > 1 else ''}. Hay que pararlo antes.", 409)
        self._medio(m["id"], estado="borrando")
        if t := self.bajadas.get(m["id"]):
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        self._tirar(m)
        self.p.anotar(r, f"Elimina el medio «{m['nombre']}»")
        return web.json_response({"ok": True})

    # Edición
    def _editable(self, r):
        from ..web import PERSONA
        p, e = r[PERSONA], self.p.suyo(r)
        if not permisos.al_menos(p, "docente") and e["creador"] != p["id"]:
            raise Problema("Este escritorio te lo ha dado tu docente: solo se puede cambiar desde su cuenta.", 403)
        return p, e

    async def editar(self, r):
        """Cambia un escritorio parado: nombre, detalle, ram (MB), cpu, red, medios, disco2_gb, temporal, servidor, apagar_tras y otros."""
        from ..web import cuerpo
        d = await cuerpo(r)
        p, e = self._editable(r)
        i, c, medios = e["id"], {}, None
        self.s.libre(i)
        if "nombre" in d:
            c["nombre"] = texto(d["nombre"], "el nombre del escritorio", 40)
        if "detalle" in d:
            c["detalle"] = texto(d["detalle"] or "", "la descripción", 255, vacio=True)
        for k in ("apagar_tras", "apagar_inactivo"):
            if k in d:
                c[k] = minutos(d, k)
        for k in ("temporal", "servidor"):
            if k in d:
                c[k] = int(d[k] is True)
        if c.get("temporal") and not e["temporal"] and e["estado"] in QUIETO:
            c["encendido"] = None           # empieza a contar con el próximo uso: si no, se iría ahora mismo
        servidor = c.get("servidor", e["servidor"])
        if servidor != e["servidor"] and not permisos.al_menos(p, "gestor"):
            raise Problema("Solo gestión o administración pueden marcar un escritorio como servidor.", 403)
        if servidor and c.get("temporal", e["temporal"]):
            raise Problema("Un servidor no puede ser temporal.")
        ya = [x["medio"] for x in self.a.todos("SELECT medio FROM escritorio_medios WHERE escritorio=? ORDER BY orden", i)]
        hay = {**e, "medios": ya, "disco2": e["disco2_gb"]}
        fisico = {k: d[k] for k in FISICO if k in d and d[k] != hay[k]}
        if fisico:
            if e["estado"] not in QUIETO:
                raise Problema("Para el escritorio antes de cambiar su hardware.", 409)
            n = {k: fisico.get(k, e[k]) for k in ("ram", "cpu", "red")}
            if any(k in fisico for k in n):
                self.s.validar_equipo(**n)
                c.update(n)
            c.update(revisar(fisico, {}))
            if "medios" in fisico:
                medios = self._elegir_medios(p, fisico["medios"], ya)
            if "disco2" in fisico:
                gb = entero(fisico["disco2"], 0, self.a.ajuste("disco_maximo", 200), "el tamaño del segundo disco en GB")
                if gb and e["disco2"]:
                    raise Problema("Ya hay un segundo disco. Quítalo antes de poner otro de distinto tamaño.")
                c["disco2_gb"], c["disco2"] = gb, f"{self.m.prefijo}-{i}-d{uuid.uuid4().hex[:6]}.qcow2" if gb else ""     # se crea al encender
        if fisico or c.get("temporal", e["temporal"]) != e["temporal"]:
            for x in self.s.partes:
                x.antes_de_editar(p, e, c)
        fuera = e["disco2"] if c.get("disco2") == "" else ""
        with self.a.cerrojo:
            if fuera:
                self.a.hacer("INSERT OR IGNORE INTO sobrantes VALUES(?)", fuera)
            self._guardar(i, c, medios)
        self.avisados.pop(i, None)
        if fuera:
            self._suelta(self._limpiar())
        if c or medios is not None:
            self.p.anotar(r, f"Edita «{c.get('nombre', e['nombre'])}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True})

    async def cambiar_dueno(self, r):
        """Pasa un escritorio a otra persona: dueno."""
        from ..web import cuerpo
        d = await cuerpo(r)
        p, e = self._editable(r)
        self.s.libre(e["id"])
        nuevo = d.get("dueno")
        if type(nuevo) is not int or not permisos.alcanza(self.a, p, nuevo):
            raise Problema("Elige a quién pertenece.")
        if nuevo != e["dueno"]:
            for x in self.s.partes:
                x.antes_de_recibir(self.a.uno("SELECT * FROM personas WHERE id=?", nuevo), [e], [e] if nuevo == p["id"] else [])
            antes = self.p.dueno(e)
            self.p.cambiar_dueno(e, nuevo, p["id"])
            self.p.anotar(r, f"Pasa «{e['nombre']}» de {antes} a {self.p.dueno(self.a.escritorio(e['id']))}")
        return web.json_response({"ok": True})

    async def ver_xml(self, r):
        """Definición de la máquina, en XML de libvirt."""
        e = self.p.suyo(r)
        try:
            xml = await asyncio.to_thread(self.m.xml, e)
        except Exception:
            log.exception("xml de %s", e["id"])
            raise Problema("Ahora mismo no se puede leer. Puede que le falte el disco.", 409)
        return web.json_response({"xml": xml, "vivo": e["estado"] in VIVO})

    # Portada
    async def portada_poner(self, r):
        """Cambia la imagen de un escritorio: el archivo."""
        _, e = self._editable(r)
        dato = bytearray()
        while (r.content_length or 0) <= MAX_PORTADA and len(dato) <= MAX_PORTADA:
            x = await asyncio.wait_for(r.content.read(65536), 60)
            if not x:
                break
            dato += x
        else:
            raise Problema("La imagen no puede pasar de 5 MB.", 413)
        async with self.pincel:             # dibujar gasta procesador: de una en una
            foto = await asyncio.to_thread(retratar, bytes(dato))
        self._editable(r)                   # puede haberse borrado mientras tanto
        (self.portadas / (e["id"] + ".jpg")).write_bytes(foto)
        self._guardar(e["id"], {"portada": max(int(time.time()), e["portada"] + 1)})
        return web.json_response({"ok": True})

    async def portada_quitar(self, r):
        """Quita la imagen de un escritorio."""
        _, e = self._editable(r)
        self._guardar(e["id"], {"portada": 0})
        (self.portadas / (e["id"] + ".jpg")).unlink(missing_ok=True)
        return web.json_response({"ok": True})

    async def portada_ver(self, r):
        """Imagen de un escritorio, en JPEG."""
        ruta = self.portadas / (self.p.suyo(r)["id"] + ".jpg")
        if not ruta.exists():
            raise Problema("Este escritorio no tiene imagen propia.", 404)
        return web.Response(body=ruta.read_bytes(), content_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800, immutable"})   # la dirección lleva su versión

    # Apagado automático
    async def politica(self, r):
        """Apagado automático de una categoría: categoria, tras e inactivo (minutos; 0, nunca)."""
        from ..web import PERSONA, cuerpo
        d, p = await cuerpo(r), r[PERSONA]
        c = self.a.uno("SELECT * FROM categorias WHERE id=?", d.get("categoria") if isinstance(d.get("categoria"), str) else "")
        if not c or p["rol"] != "admin" and c["id"] != p["categoria"]:
            raise Problema("Esa categoría no existe.", 404)
        self.a.hacer("INSERT OR REPLACE INTO apagados VALUES(?,?,?)", c["id"], minutos(d, "tras"), minutos(d, "inactivo"))
        self.avisados.clear()
        self.p.anotar(r, f"Cambia el apagado automático de «{c['nombre']}»")
        return web.json_response({"ok": True})

    def _apagados(self):
        ahora, reglas = time.time(), {f["categoria"]: f for f in self.a.todos("SELECT * FROM apagados")}
        for e in self.a.todos("SELECT e.*, p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado IN('listo','arrancando') AND e.servidor=0"):
            i, g = e["id"], reglas.get(e["categoria"], {"tras": 0, "inactivo": 0})
            if self.s.mirando.get(i):
                self.mirado[i] = ahora
            if "paradas" in self.s.sin(i):      # ahora no se puede parar solo. El rato sin uso vuelve a contar después
                self.mirado[i] = ahora
                self.avisados.pop(i, None)
                continue
            tras, quieto, desde, fines = menor(e["apagar_tras"], g["tras"]), menor(e["apagar_inactivo"], g["inactivo"]), e["encendido"] or self.inicio, []
            if tras:
                fines.append((max(desde + tras * 60, e["prorroga"]), "tiempo"))
            if quieto:                      # tras reiniciar el portal no se sabe quién miraba: se cuenta desde entonces
                fines.append((max(self.mirado.get(i, self.inicio), desde, e["visto"] or 0) + quieto * 60, "inactividad"))
            fin, por = min(fines, default=(None, None))
            if fin is None or fin - ahora > AVISO:
                self.avisados.pop(i, None)
            elif i not in self.avisados or self.avisados[i][1] != por:
                self.avisados[i] = (max(fin, ahora + AVISO), por)       # pase lo que pase, cinco minutos de aviso
            elif ahora >= self.avisados[i][0]:
                self.s.motivos[i] = MOTIVO[por]
                try:
                    self.s.apagar(i)
                    self.a.anotar("portal", f"Para «{e['nombre']}» de {self.p.dueno(e)}: " + ("tiempo máximo" if por == "tiempo" else "sin uso"))
                except Problema:
                    self.s.motivos.pop(i, None)

    async def aviso(self, r):
        """Si el escritorio va a apagarse solo, y cuándo."""
        from ..web import PERSONA
        fin, por = self.avisados.get(self.p.suyo(r)["id"], (None, None))
        return web.json_response({"apaga": fin, "por": por, "puede": bool(fin) and (por == "inactividad" or permisos.al_menos(r[PERSONA], "docente"))})

    async def seguir(self, r):
        """Aplaza el apagado automático."""
        from ..web import PERSONA
        e, p = self.p.suyo(r, "seguir"), r[PERSONA]
        fin, por = self.avisados.get(e["id"], (0, ""))
        if por == "tiempo":
            if not permisos.al_menos(p, "docente"):
                raise Problema("Ha llegado al tiempo máximo. Pide más a tu docente.", 403)
            self.a.hacer("UPDATE escritorios SET prorroga=? WHERE id=?", int(fin) + 1800, e["id"])
            self.p.anotar(r, f"Da 30 minutos más a «{e['nombre']}» de {self.p.dueno(e)}")
        self.mirado[e["id"]] = time.time()
        self.avisados.pop(e["id"], None)
        return web.json_response({"ok": True})
