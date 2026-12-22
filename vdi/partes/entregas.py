"""Entregar la máquina: el escritorio entero, congelado tal como estaba, para que su docente lo abra.

Qué se guarda: una copia exacta de la capa del disco (y del segundo disco y las variables UEFI, si los hay) con la máquina parada, en discos
aparte. No es un punto de recuperación: los puntos son del alumnado, que puede borrarlos, y se van con el escritorio. Cada copia solo depende
del disco de la plantilla, que «recoger» no borra mientras algo lo use, aunque la plantilla se retire. Antes de copiar se apaga con orden: con
ella en marcha, lo que está en memoria y sin escribir se perdería y el disco podría quedar a medias. El TPM no se copia: es de libvirt.

Una entrega existe cuando está su fila, y la fila se escribe de una vez con todo ya copiado. Si el portal se cae antes, no hay entrega y los
discos a medias están en «sobrantes»; el encargo sigue en «maquinas_turno» y se repite. Mientras, ese escritorio no se puede encender.

Para usar una entrega desde otra parte (Moodle, una corrección): p.por_nombre["entregas"].ficha(id) dice lo que es; abrir_copia(id, persona)
devuelve un escritorio de usar y tirar con ella dentro, y al_entregar(entrega) avisa a todas las partes de cada entrega nueva."""
import asyncio, contextlib, functools, hashlib, json, logging, time, uuid
from aiohttp import web
from .. import permisos
from ..almacen import Problema, texto
from ..copias import huella_disco
from ..hardware import HEREDA, SIN, Taller
from ..web import PERSONA, cuerpo, solo
from . import Parte
from .almacenaje import MARGEN, QUIETO

log = logging.getLogger("vdi")
DIA, DIAS, AVISO = 86400, 90, 7 * 86400     # cuánto se guardan, de serie, y con cuánta antelación se avisa
COLA = 600                                  # lo que puede tardar en congelarse una clase entera
INTENTOS = 3
OLVIDO = 6 * 3600                           # una copia abierta que se quedó parada
DISCOS = ("disco", "disco2", "nvram")
NOMBRE_DISCO = {"disco": "disco", "disco2": "segundo disco", "nvram": "arranque UEFI"}
IDOS = "('papelera','desechando','borrando')"


def como(x, limite):
    """Cómo cuenta frente al plazo. A quien entrega se le mira la hora en que lo pidió, no la de la copia: la cola no es culpa suya."""
    if x["por"] == "limite":
        # Parada al acabar el plazo no se ha podido encender hasta guardarla: es lo que había. En marcha, solo si se congeló enseguida.
        return "al_acabar" if not x["viva"] or x["congelada"] - x["solicitada"] <= COLA else "tras_plazo"
    return "reabierta" if x["corregida"] else "tarde" if limite and x["solicitada"] > limite else "a_tiempo"


def total(huellas):
    """Huella de la entrega: la de la lista de huellas de sus discos, siempre en el mismo orden."""
    return hashlib.sha256("".join(f"{k} {huellas[k]}\n" for k in DISCOS if k in huellas).encode()).hexdigest()


class Modulo(Parte):
    esquema = """
CREATE TABLE IF NOT EXISTS maquinas_pedidas(
  id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', autor INTEGER, tipo TEXT NOT NULL, valor TEXT NOT NULL, para TEXT NOT NULL, categoria TEXT NOT NULL,
  creado REAL NOT NULL, limite REAL, tardias INTEGER NOT NULL DEFAULT 0, repetir INTEGER NOT NULL DEFAULT 1, recoger INTEGER NOT NULL DEFAULT 0,
  cerrada INTEGER NOT NULL DEFAULT 0, conservar REAL);
CREATE TABLE IF NOT EXISTS maquinas_entregadas(
  id TEXT PRIMARY KEY, pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id), persona INTEGER NOT NULL, nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL,
  escritorio TEXT NOT NULL, escritorio_nombre TEXT NOT NULL, disco TEXT NOT NULL, disco2 TEXT NOT NULL DEFAULT '', nvram TEXT NOT NULL DEFAULT '', equipo TEXT NOT NULL,
  por TEXT NOT NULL, solicitada REAL NOT NULL, congelada REAL NOT NULL, viva INTEGER NOT NULL, forzada INTEGER NOT NULL DEFAULT 0, corregida INTEGER NOT NULL DEFAULT 0,
  numero INTEGER NOT NULL DEFAULT 1, huella TEXT NOT NULL, huellas TEXT NOT NULL, bytes INTEGER NOT NULL,
  comentario TEXT NOT NULL DEFAULT '', devuelta REAL, reabierta INTEGER NOT NULL DEFAULT 0, avisada REAL, borrada REAL, UNIQUE(pedida, persona));
CREATE TABLE IF NOT EXISTS maquinas_turno(
  pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id) ON DELETE CASCADE, persona INTEGER NOT NULL, escritorio TEXT NOT NULL, por TEXT NOT NULL, solicitada REAL NOT NULL,
  corregida INTEGER NOT NULL DEFAULT 0, viva INTEGER, intentos INTEGER NOT NULL DEFAULT 0, aviso TEXT NOT NULL DEFAULT '', PRIMARY KEY(pedida, persona));
CREATE INDEX IF NOT EXISTS maquinas_turno_de ON maquinas_turno(escritorio);
"""
    columnas = {"escritorios": {"entrega": "TEXT NOT NULL DEFAULT ''"}}         # copia abierta por su docente: de qué entrega
    cada = 2

    def __init__(self, portal):
        super().__init__(portal)
        self.t, self.barrido = Taller(self.m), None

    @property
    def al(self): return self.p.por_nombre["almacenaje"]

    @property
    def clase(self): return self.p.por_nombre["clase"]

    def rutas(self):
        g, d, ad = (functools.partial(solo, rol) for rol in ("alumno", "docente", "admin"))
        q, m = "/api/entregas/{id:[0-9a-f]{12}}", "/api/entregas/maquinas/{id:[0-9a-f]{12}}"
        return [web.get("/api/entregas", d(self.lista)), web.post("/api/entregas", d(self.nueva)), web.post("/api/entregas/ajustes", ad(self.ajustes)),
                web.get(q, d(self.ver)), web.post(q + "/editar", d(self.editar)), web.delete(q, d(self.quitar)), web.post(q + "/entregar", g(self.entregar)),
                web.get(m, g(self.recibo)), web.post(m + "/abrir", d(self.abrir_ruta)), web.post(m + "/devolver", d(self.devolver)),
                web.post(m + "/comprobar", d(self.comprobar)), web.delete(m, d(self.borrar))]

    # A quién alcanza cada cual
    def ve(self, p, q):
        if p["rol"] == "admin":
            return True
        if not permisos.al_menos(p, "docente"):
            return False
        if q["tipo"] == "despliegue" and (x := self.a.uno("SELECT * FROM despliegues WHERE id=?", q["valor"])):
            return self.clase.gobierna(p, x)
        if q["tipo"] == "grupo" and q["valor"]:
            return self.clase.alcanza_grupo(p, q["valor"])
        return q["autor"] == p["id"] or p["rol"] == "gestor" and q["categoria"] == p["categoria"]      # su grupo o su despliegue ya no existen

    def pedida(self, p, i):
        q = self.a.uno("SELECT * FROM maquinas_pedidas WHERE id=?", i)
        if not q or not self.ve(p, q):
            raise Problema("Esa entrega no existe.", 404)
        return q

    def entregada(self, p, i, viva=True):
        x = self.a.uno("SELECT * FROM maquinas_entregadas WHERE id=?", i)
        if not x:
            raise Problema("Esa entrega no existe. Puede que se haya sustituido por otra más nueva.", 404)
        q = self.pedida(p, x["pedida"])
        if viva and x["borrada"]:
            raise Problema("Esta máquina ya se ha borrado. Solo queda el recibo.", 409)
        return x, q

    def gente(self, q):
        """Quién tiene que entregar, ahora mismo."""
        if q["tipo"] == "grupo":
            donde, args = self.clase.dentro_de({**q, "de": q["autor"]})
            return self.a.todos(f"SELECT p.id, p.nombre, p.usuario, p.grupo FROM personas p WHERE {donde} ORDER BY p.nombre", *args)
        return self.a.todos("SELECT DISTINCT p.id, p.nombre, p.usuario, p.grupo FROM escritorios e JOIN personas p ON p.id=e.dueno "
                            f"WHERE e.despliegue=? AND e.estado NOT IN{IDOS} ORDER BY p.grupo, p.nombre", q["valor"])

    def posibles(self, q, persona):
        """Con qué escritorios puede entregar."""
        return self.a.todos(f"SELECT * FROM escritorios WHERE dueno=? AND entrega='' AND estado<>'creando' AND estado NOT IN{IDOS} AND (?<>'despliegue' OR despliegue=?) ORDER BY creado",
                            persona, q["tipo"], q["valor"])

    def de(self, q, persona):
        return self.a.uno("SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?", q["id"], persona)

    def enlazables(self, p):
        return [{"tipo": "entrega", "clase": "Una entrega de máquina que ya has pedido", "id": q["id"], "titulo": q["titulo"], "detalle": "Para " + q["para"]}
                for q in self.a.todos("SELECT * FROM maquinas_pedidas WHERE tipo<>'moodle' ORDER BY creado DESC LIMIT 200") if self.ve(p, q)]

    def abrir_enlace(self, persona, tipo, i, autor):
        q = tipo == "entrega" and self.a.uno("SELECT * FROM maquinas_pedidas WHERE id=?", i)
        return "/#entregas" if q and (self.de(q, persona["id"]) or self.ve(persona, q) or persona["id"] in {x["id"] for x in self.gente(q)}) else None

    # Peticiones
    def _limite(self, x):
        if x is None:
            return None
        if type(x) not in (int, float) or not time.time() < x < time.time() + 2 * 366 * DIA:
            raise Problema("La fecha límite tiene que ser futura.")
        return float(x)

    def _opciones(self, d, q, limite):
        res = {}
        for k in ("tardias", "repetir", "recoger"):
            v = d.get(k, bool(q[k]))
            if type(v) is not bool:
                raise Problema("Petición no válida.")
            res[k] = int(v)
        if not limite and (res["recoger"] or res["tardias"]):
            raise Problema("Pon una fecha límite o quita lo que depende de ella.")
        return res

    async def lista(self, r):
        """Las entregas de máquinas que se han pedido y cuántas hay."""
        return web.json_response(self.resumen(r[PERSONA]))

    async def nueva(self, r):
        """Pide a un grupo o despliegue que entregue su máquina: titulo, detalle, ambito {tipo, valor}, limite, tardias, repetir, recoger."""
        d, p = await cuerpo(r), r[PERSONA]
        titulo, detalle, limite = texto(d.get("titulo"), "el título", 60), texto(d.get("detalle") or "", "las instrucciones", 500, vacio=True), self._limite(d.get("limite"))
        amb, o = self.clase.ambito(p, d.get("ambito")), self._opciones(d, dict(tardias=0, repetir=1, recoger=0), limite)
        categoria = amb["valor"].partition("/")[0] if amb["tipo"] == "grupo" else self.a.uno("SELECT categoria FROM despliegues WHERE id=?", amb["valor"])["categoria"]
        q = dict(id=uuid.uuid4().hex[:12], titulo=titulo, detalle=detalle, autor=p["id"], tipo=amb["tipo"], valor=amb["valor"], para=amb["nombre"], categoria=categoria,
                 creado=time.time(), limite=limite, **o)
        self.a.hacer(f"INSERT INTO maquinas_pedidas({','.join(q)}) VALUES({','.join('?' * len(q))})", *q.values())
        self.p.anotar(r, f"Pide a {amb['nombre']} que entregue su máquina: «{titulo}»")
        # Que no quepa se dice ahora, no cuando falten cinco minutos para el plazo.
        discos, espacio = await self.al.discos(), await asyncio.to_thread(self.m.espacio)
        hacen = sum(discos.get(v, {}).get("ocupado", 0) for x in self.gente(q) for e in self.posibles(q, x["id"])[-1:] for v in (e["volumen"], e["disco2"]))
        return web.json_response({"id": q["id"], "bytes": hacen, "cabe": espacio["libre"] - hacen > MARGEN}, status=201)

    async def editar(self, r):
        """Cambia una entrega: titulo, detalle, limite, tardias, repetir, recoger, conservar (guardar las máquinas otra vez el tiempo entero)."""
        d, q = await cuerpo(r), self.pedida(r[PERSONA], r.match_info["id"])
        titulo, detalle = texto(d.get("titulo", q["titulo"]), "el título", 60), texto(d.get("detalle", q["detalle"]) or "", "las instrucciones", 500, vacio=True)
        limite = q["limite"] if d.get("limite", q["limite"]) == q["limite"] else self._limite(d["limite"])
        o, cambia, mas = self._opciones(d, q, limite), limite != q["limite"], d.get("conservar") is True
        self.a.a_la_vez(("UPDATE maquinas_pedidas SET titulo=?, detalle=?, limite=?, tardias=?, repetir=?, recoger=?, cerrada=?, conservar=? WHERE id=?", titulo, detalle, limite, *o.values(),
                         0 if cambia else q["cerrada"], time.time() if mas else q["conservar"], q["id"]),
                        *([("DELETE FROM maquinas_turno WHERE pedida=? AND aviso<>''", q["id"])] if cambia else []),
                        *([("UPDATE maquinas_entregadas SET avisada=NULL WHERE pedida=?", q["id"])] if mas else []))
        self.p.anotar(r, f"Cambia la entrega «{titulo}»")
        return web.json_response({"ok": True})

    async def quitar(self, r):
        """Elimina una entrega y todas sus máquinas. En la dirección, maquinas=1 si ya hay alguna entregada."""
        q = self.pedida(r[PERSONA], r.match_info["id"])
        if self.a.uno("SELECT 1 FROM maquinas_turno WHERE pedida=? AND aviso=''", q["id"]):
            raise Problema("Se está guardando alguna máquina. Espera un momento.", 409)
        vivas = self.a.todos("SELECT * FROM maquinas_entregadas WHERE pedida=? AND borrada IS NULL", q["id"])
        if vivas and r.query.get("maquinas") != "1":
            raise Problema(f"Se borrarían {len(vivas)} máquinas entregadas. Confirma que ya no hacen falta.", 409)
        self.a.a_la_vez(*(o for x in vivas for o in self._soltar(x)), ("DELETE FROM maquinas_entregadas WHERE pedida=?", q["id"]), ("DELETE FROM maquinas_pedidas WHERE id=?", q["id"]))
        self.p.anotar(r, f"Elimina la entrega «{q['titulo']}» y sus {len(vivas)} máquinas")
        await self._limpiar()
        return web.json_response({"ok": True})

    def _soltar(self, x):
        return [("INSERT OR IGNORE INTO sobrantes VALUES(?)", x[k]) for k in DISCOS if x[k]]

    async def _limpiar(self):
        await self.s.recoger()
        self.al.vistos = (0, {})

    # Entregar
    async def entregar(self, r):
        """Entrega tu máquina: escritorio. Se para, se copia y se vuelve a encender."""
        d, p = await cuerpo(r), r[PERSONA]
        q = self.a.uno("SELECT * FROM maquinas_pedidas WHERE id=?", r.match_info["id"])
        if not q or not self.de(q, p["id"]) and p["id"] not in {x["id"] for x in self.gente(q)}:
            raise Problema("Esa entrega no existe.", 404)
        e = self.a.escritorio(str(d.get("escritorio", "")))
        if not e or e["id"] not in {x["id"] for x in self.posibles(q, p["id"])}:
            raise Problema("Elige uno de tus escritorios.", 404)
        self.p.puede(p, e)
        await self._cabe(e)
        # Desde aquí, sin esperas: nada puede cambiar entre lo que se comprueba y lo que se apunta.
        self.vencer()
        q, ya = self.a.uno("SELECT * FROM maquinas_pedidas WHERE id=?", q["id"]), self.de(q, p["id"])
        if not q:
            raise Problema("Esa entrega no existe.", 404)
        if self.a.uno("SELECT 1 FROM maquinas_turno WHERE persona=? AND aviso='' AND (pedida=? OR escritorio=?)", p["id"], q["id"], e["id"]):
            raise Problema("Ya se está guardando tu máquina.", 409)
        if pega := self.pega(q, ya):
            raise Problema(pega, 409)
        self.s.libre(e["id"])
        t = self._apuntar(q, p["id"], e, "alumno", time.time(), bool(ya and ya["reabierta"]))
        self.p.anotar(r, f"Entrega su máquina «{e['nombre']}» en «{q['titulo']}»")
        self._lanzar(t)
        return web.json_response({"ok": True}, status=202)

    def pega(self, q, ya):
        """Por qué no puede entregar ahora, o nada."""
        if ya and ya["reabierta"]:
            return ""
        vencida = q["limite"] and time.time() > q["limite"]
        if ya and vencida:
            return "El plazo ha terminado y tu entrega ya está guardada."
        if ya and not q["repetir"]:
            return "Ya has entregado, y solo se puede una vez."
        return "El plazo ha terminado y no se admiten entregas tardías." if vencida and not q["tardias"] else ""

    async def _cabe(self, e):
        espacio, discos = await asyncio.gather(asyncio.to_thread(self.m.espacio), asyncio.to_thread(self.m.volumenes))
        if espacio["libre"] - sum(discos.get(v, {}).get("ocupado", 0) for v in (e["volumen"], e["disco2"])) < MARGEN:
            raise Problema("No queda sitio en el servidor para copiar la máquina. Avisa a quien lo administra.", 507)

    def _apuntar(self, q, persona, e, por, hora, corregida=False, aviso=""):
        t = dict(pedida=q["id"], persona=persona, escritorio=e["id"] if e else "", por=por, solicitada=hora, corregida=int(corregida), aviso=aviso)
        self.a.hacer(f"INSERT OR REPLACE INTO maquinas_turno({','.join(t)}) VALUES({','.join('?' * len(t))})", *t.values())
        return {**t, "viva": None}

    def vencer(self):
        """Al acabar un plazo que recoge solo, apunta a quien falta. Desde aquí su escritorio, si está parado, no se enciende hasta guardarlo."""
        for q in self.a.todos("SELECT * FROM maquinas_pedidas WHERE recoger=1 AND cerrada=0 AND limite<=?", time.time()):
            n = 0
            for x in self.gente(q):
                if self.de(q, x["id"]) or self.a.uno("SELECT 1 FROM maquinas_turno WHERE pedida=? AND persona=? AND aviso=''", q["id"], x["id"]):
                    continue
                l = self.posibles(q, x["id"])
                if len(l) == 1:
                    self._apuntar(q, x["id"], l[0], "limite", q["limite"])
                    n += 1
                elif l:             # no se adivina: que lo decida alguien
                    self._apuntar(q, x["id"], None, "limite", q["limite"], aviso=f"Tiene {len(l)} escritorios y no eligió cuál entregar. No se ha guardado ninguno.")
            self.a.hacer("UPDATE maquinas_pedidas SET cerrada=1 WHERE id=?", q["id"])       # lo último: si se cae antes, se repite y no duplica
            self.a.anotar("portal", f"Termina el plazo de «{q['titulo']}»: guarda {n} máquinas de quien no ha entregado")

    def antes_de_encender(self, e):
        self.vencer()
        t = self.a.uno("SELECT q.titulo FROM maquinas_turno t JOIN maquinas_pedidas q ON q.id=t.pedida WHERE t.escritorio=? AND t.aviso=''", e["id"])
        if t:
            raise Problema(f"Se está guardando para la entrega «{t['titulo']}». Podrás iniciarlo en un momento.", 409)

    def guardando(self, escritorio):
        return bool(self.a.uno("SELECT 1 FROM maquinas_turno WHERE escritorio=? AND aviso=''", escritorio))

    def _fallo(self, t, aviso):
        self.a.hacer("UPDATE maquinas_turno SET aviso=? WHERE pedida=? AND persona=?", aviso, t["pedida"], t["persona"])

    def _lanzar(self, t):
        e = self.s.libre(t["escritorio"])
        viva = t["viva"] if t["viva"] is not None else int(e["estado"] not in QUIETO)       # tras una caída manda lo que había al empezar
        self.a.hacer("UPDATE maquinas_turno SET viva=?, intentos=intentos+1 WHERE pedida=? AND persona=?", viva, t["pedida"], t["persona"])
        self.s.marcar(e["id"], "copiando")
        self.s.lanzar(e["id"], self._congelar({**t, "viva": viva}), disco=True)

    async def _congelar(self, t):
        i, aviso, nueva = t["escritorio"], "", None
        try:
            nueva = await self._guardar(t, self.s.pedir(i))
        except Exception as err:
            log.exception("entrega de %s", i)
            aviso = str(err) if isinstance(err, Problema) else "No se ha podido guardar la máquina. El escritorio está como estaba."
            self._fallo(t, aviso)
        self.s.marcar(i, "apagado", aviso)
        if nueva:
            self._avisar(t, nueva)
        if t["viva"]:
            await self.s._encender(i)

    def _avisar(self, t, nueva):
        x = self.ficha(nueva)
        if t["por"] == "limite":
            self.clase.decir(t["persona"], "Pupitre", f"Ha terminado el plazo de «{x['titulo']}» y se ha guardado tu máquina tal como estaba.")
        for parte in self.s.partes:
            try:
                parte.al_entregar(x)
            except Exception:
                log.exception("al_entregar de %s", type(parte).__module__)

    async def _guardar(self, t, e):
        """Copia los discos y apunta la entrega. Hasta la última orden no hay entrega; después, está entera."""
        en_hilo, i, m, forzada = asyncio.to_thread, e["id"], uuid.uuid4().hex[:12], False
        if not await self.s.parar(e, self.s.paciencia(e)):
            if t["por"] != "limite":
                raise Problema("Tu escritorio no se ha parado a tiempo y no se ha entregado nada. Apágalo desde dentro y vuelve a entregar.")
            await en_hilo(self.m.forzar, e["uuid"])         # negarse a apagar no puede servir para saltarse el plazo
            forzada = True
        congelada = time.time()
        await self._cabe(e)
        nombres = dict(disco=f"{self.m.prefijo}-{i}-e{m}.qcow2", disco2=f"{self.m.prefijo}-{i}-e{m}b.qcow2", nvram=f"{self.m.prefijo}-{i}-e{m}-vars.fd")
        huellas, son = {}, dict.fromkeys(DISCOS, "")
        async with contextlib.AsyncExitStack() as pila:
            for k, origen in (("disco", e["volumen"]), ("disco2", e["disco2"]), ("nvram", e["nvram"])):
                if not origen or k != "disco" and not await en_hilo(self.m.existe_disco, origen):     # nacen con el primer encendido
                    continue
                son[k] = nombres[k]
                await pila.enter_async_context(self.al.obra(son[k]))
                await en_hilo(self.t.copiar if k == "nvram" else self.m.copiar_capa, origen, son[k])
                huellas[k] = await en_hilo(huella_disco, self.m, son[k])
            discos = await en_hilo(self.m.volumenes)
            persona, plantilla = self.a.uno("SELECT * FROM personas WHERE id=?", t["persona"]), self.a.uno("SELECT nombre FROM plantillas WHERE id=?", e["plantilla"])
            viejo = self.a.uno("SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?", t["pedida"], t["persona"])
            x = dict(id=m, pedida=t["pedida"], persona=t["persona"], nombre=persona["nombre"], usuario=persona["usuario"], grupo=persona["grupo"], escritorio=i, escritorio_nombre=e["nombre"],
                     **son, equipo=json.dumps({**{k: e[k] for k in (*HEREDA, "ram", "cpu", "disco2_gb")}, "plantilla": plantilla["nombre"]}), por=t["por"],
                     solicitada=t["solicitada"], congelada=congelada, viva=t["viva"], forzada=int(forzada), corregida=t["corregida"], numero=viejo["numero"] + 1 if viejo else 1,
                     huella=total(huellas), huellas=json.dumps(huellas), bytes=sum(discos[v]["ocupado"] for v in son.values() if v),
                     # Lo que se le dijo sobre la anterior sigue a la vista: la nueva suele ser la respuesta.
                     comentario=viejo["comentario"] if viejo else "", devuelta=viejo["devuelta"] if viejo else None)
            self.a.a_la_vez(*(self._soltar(viejo) if viejo else []), ("DELETE FROM maquinas_entregadas WHERE pedida=? AND persona=?", t["pedida"], t["persona"]),
                            (f"INSERT INTO maquinas_entregadas({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values()),
                            *(("DELETE FROM sobrantes WHERE volumen=?", v) for v in son.values() if v), ("DELETE FROM maquinas_turno WHERE pedida=? AND persona=?", t["pedida"], t["persona"]))
        if viejo:
            await self.s.recoger()
        return m

    # Usar una entrega
    def ficha(self, i):
        """Todo lo que se puede contar de una entrega, sin nombres de discos. Es también el recibo."""
        x = self.a.uno("SELECT * FROM maquinas_entregadas WHERE id=?", i)
        if not x:
            raise Problema("Esa entrega no existe.", 404)
        return self._ficha(x, self.a.uno("SELECT * FROM maquinas_pedidas WHERE id=?", x["pedida"]))

    def _ficha(self, x, q):
        eq = json.loads(x["equipo"])
        return {**{k: x[k] for k in ("id", "pedida", "persona", "nombre", "usuario", "grupo", "escritorio", "escritorio_nombre", "por", "solicitada", "congelada", "numero", "huella", "bytes",
                                     "comentario", "devuelta", "borrada")},
                "forzada": bool(x["forzada"]), "reabierta": bool(x["reabierta"]), "titulo": q["titulo"], "limite": q["limite"], "como": como(x, q["limite"]), "se_borra": self.fin(x, q),
                "huellas": [{"que": NOMBRE_DISCO[k], "huella": h} for k, h in json.loads(x["huellas"]).items()], "tpm": bool(eq["tpm"]), "plantilla": eq["plantilla"], "ram": eq["ram"], "cpu": eq["cpu"]}

    async def recibo(self, r):
        """Recibo de una entrega: fechas, tamaño y huella. El alumnado, solo de lo suyo."""
        p, i = r[PERSONA], r.match_info["id"]
        x = self.a.uno("SELECT persona FROM maquinas_entregadas WHERE id=?", i)
        if not x or x["persona"] != p["id"]:
            self.entregada(p, i, False)
        return web.json_response(self.ficha(i))

    async def abrir_copia(self, i, persona, red="aislada"):
        """Escritorio nuevo de «persona», de usar y tirar, con una copia de la entrega. La entrega no se toca. Quien llama comprueba antes si puede verla.
        Vuelve enseguida: hay que esperar a que esté «listo». Para tirarlo, s.borrar_del_todo(id)."""
        x = self.a.uno("SELECT * FROM maquinas_entregadas WHERE id=? AND borrada IS NULL", i)
        if not x:
            raise Problema("Esa entrega ya no existe.", 404)
        eq = json.loads(x["equipo"])
        self.s.validar_equipo(eq["ram"], eq["cpu"], red)
        await self._cabe({"volumen": x["disco"], "disco2": x["disco2"]})
        if ya := self.a.uno(f"SELECT * FROM escritorios WHERE entrega=? AND dueno=? AND estado NOT IN{IDOS}", i, persona["id"]):
            if ya["red"] != red:
                raise Problema("Ya tienes abierta una copia con otra red. Ciérrala antes.", 409)
            return ya
        self.s.comprobar_ram(eq)
        for parte in self.s.partes:
            parte.antes_de_crear(persona, "escritorio", {"dueno": persona["id"], "ram": eq["ram"], "cpu": eq["cpu"]})
        n = uuid.uuid4().hex[:12]
        e = dict(id=n, nombre=f"Entrega de {x['nombre']}"[:40], dueno=persona["id"], creador=persona["id"], plantilla=SIN, uuid=str(uuid.uuid4()), volumen=f"{self.m.prefijo}-{n}-g1.qcow2",
                 ram=eq["ram"], cpu=eq["cpu"], red=red, estado="creando", creado=time.time(), entrega=i, temporal=1, apagar_inactivo=60, **{k: eq[k] for k in HEREDA},
                 disco2=f"{self.m.prefijo}-{n}-d2.qcow2" if eq["disco2_gb"] else "", disco2_gb=eq["disco2_gb"],
                 nvram=self.p.por_nombre["equipos"].nvram_nueva(n) if eq["firmware"] != "bios" else "", detalle="Copia de una entrega. Al pararla se borra; la entrega no cambia.")
        self.a.hacer(f"INSERT INTO escritorios({','.join(e)}) VALUES({','.join('?' * len(e))})", *e.values())
        self.s.lanzar(n, self.s._crear(n, True), disco=True)
        return self.a.escritorio(n)

    async def traer_disco(self, e, nuevo):
        """Se copia la capa en vez de poner otra encima: así nada escribe junto a la entrega, y la máquina sigue siendo plantilla y una capa, que es lo que sabe describir «motor»."""
        if not e["entrega"]:
            return False
        x = self.a.uno("SELECT * FROM maquinas_entregadas WHERE id=? AND borrada IS NULL", e["entrega"])
        if not x:
            raise Problema("Esa entrega ya no existe.")
        origen = {x[k] for k in DISCOS if x[k]} - self.s.en_obra
        self.s.en_obra |= origen                # que nadie la recoja mientras se lee
        try:
            for k, destino in (("disco", nuevo), ("disco2", e["disco2"]), ("nvram", e["nvram"])):
                if x[k] and destino:
                    await asyncio.to_thread(self.m.borrar_disco, destino)       # restos de una caída a mitad de copia
                    await asyncio.to_thread(self.t.copiar if k == "nvram" else self.m.copiar_capa, x[k], destino)
        finally:
            self.s.en_obra -= origen
        return True

    async def abrir_ruta(self, r):
        """Abre una copia de usar y tirar de una entrega: red (aislada, si no se dice nada, o internet)."""
        d, p = await cuerpo(r), r[PERSONA]
        x, q = self.entregada(p, r.match_info["id"])
        red = d.get("red", "aislada")
        e = await self.abrir_copia(x["id"], p, red if isinstance(red, str) else "")
        self.p.anotar(r, f"Abre una copia de la entrega de {x['nombre']} en «{q['titulo']}»" + (", con internet" if e["red"] == "internet" else ""))
        return web.json_response({"id": e["id"]}, status=202)

    async def devolver(self, r):
        """Devuelve una entrega: comentario, reabrir (puede volver a entregar, aunque haya acabado el plazo)."""
        d, p = await cuerpo(r), r[PERSONA]
        x, q = self.entregada(p, r.match_info["id"], False)
        comentario, reabrir = texto(d.get("comentario") or "", "el comentario", 1000, vacio=True), d.get("reabrir") is True
        if not comentario and not reabrir:
            raise Problema("Escribe un comentario o deja que vuelva a entregar.")
        self.a.hacer("UPDATE maquinas_entregadas SET comentario=?, devuelta=?, reabierta=? WHERE id=?", comentario, time.time(), int(reabrir), x["id"])
        if self.a.uno("SELECT 1 FROM personas WHERE id=?", x["persona"]):
            self.clase.decir(x["persona"], p["nombre"], f"Ha revisado tu entrega «{q['titulo']}»." + (" Puedes volver a entregar." if reabrir else "") + " Lo tienes en «Entregas».")
        self.p.anotar(r, f"Devuelve la entrega de {x['nombre']} en «{q['titulo']}»" + (" y la reabre" if reabrir else ""))
        return web.json_response({"ok": True})

    async def comprobar(self, r):
        """Vuelve a calcular la huella de una entrega y dice si coincide con la del recibo."""
        x, q = self.entregada(r[PERSONA], r.match_info["id"])
        async with self.s.turno_discos:
            try:
                ahora = {k: await asyncio.to_thread(huella_disco, self.m, x[k]) for k in DISCOS if x[k]}
            except Exception:
                log.exception("huella de %s", x["id"])
                raise Problema("No se ha podido leer la máquina entregada. Avisa a quien administra el servidor.", 500)
        igual = total(ahora) == x["huella"]
        self.p.anotar(r, f"Comprueba la entrega de {x['nombre']} en «{q['titulo']}»: {'no ha cambiado' if igual else 'NO COINCIDE'}")
        return web.json_response({"igual": igual, "huella": total(ahora)})

    async def borrar(self, r):
        """Borra la máquina de una entrega. Queda el recibo."""
        x, q = self.entregada(r[PERSONA], r.match_info["id"])
        self._vaciar(x)
        self.p.anotar(r, f"Borra la máquina entregada por {x['nombre']} en «{q['titulo']}»")
        await self._limpiar()
        return web.json_response({"ok": True})

    def _vaciar(self, x):
        self.a.a_la_vez(*self._soltar(x), ("UPDATE maquinas_entregadas SET disco='', disco2='', nvram='', borrada=? WHERE id=?", time.time(), x["id"]))

    # Cuánto se guardan
    def dias(self): return self.a.ajuste("entregas", {}).get("dias", DIAS)

    async def ajustes(self, r):
        """Cuántos días se guardan las máquinas entregadas: dias."""
        dias = (await cuerpo(r)).get("dias")
        if type(dias) is not int or not 7 <= dias <= 1095:
            raise Problema("Elige entre 7 días y 3 años.")
        self.a.ajustar("entregas", {"dias": dias})
        self.p.anotar(r, f"Guarda las máquinas entregadas {dias} días")
        return web.json_response({"ok": True})

    def _toca(self, x, q):
        return max(x["congelada"], q["limite"] or 0, q["conservar"] or 0) + self.dias() * DIA

    def fin(self, x, q):
        """Cuándo se borra. Nunca antes de una semana desde el primer aviso, aunque se acorte el ajuste."""
        return None if x["borrada"] else max(self._toca(x, q), (x["avisada"] or time.time()) + AVISO)

    async def _caducar(self):
        ahora, qs, borradas = time.time(), {q["id"]: q for q in self.a.todos("SELECT * FROM maquinas_pedidas")}, {}
        for x in self.a.todos("SELECT * FROM maquinas_entregadas WHERE borrada IS NULL"):
            q = qs[x["pedida"]]
            if self._toca(x, q) - AVISO > ahora:
                if x["avisada"]:                # se ha alargado: el aviso ya no vale
                    self.a.hacer("UPDATE maquinas_entregadas SET avisada=NULL WHERE id=?", x["id"])
            elif not x["avisada"]:
                self.a.hacer("UPDATE maquinas_entregadas SET avisada=? WHERE id=?", ahora, x["id"])
            elif self.fin(x, q) <= ahora and not {x[k] for k in DISCOS} & self.s.en_obra:
                self._vaciar(x)
                borradas[q["titulo"]] = borradas.get(q["titulo"], 0) + 1
        for titulo, n in borradas.items():
            self.a.anotar("portal", f"Acaba el tiempo que se guarda «{titulo}»: borra {n} máquinas entregadas")
        if borradas:
            await self._limpiar()

    async def abrir(self):
        self.a.hacer("UPDATE maquinas_turno SET aviso='El portal se ha interrumpido varias veces al guardarla. No se ha entregado nada.' WHERE aviso='' AND intentos>=?", INTENTOS)

    async def tarea(self):
        self.vencer()
        for t in self.a.todos("SELECT * FROM maquinas_turno WHERE aviso='' ORDER BY solicitada"):
            e = self.a.escritorio(t["escritorio"])
            if not e or e["dueno"] != t["persona"] or e["estado"] in ("papelera", "desechando", "borrando"):
                self._fallo(t, "El escritorio se eliminó antes de guardarlo. No se ha entregado nada.")
                continue
            with contextlib.suppress(Problema):         # ocupado en otra cosa, o ya en marcha: en la siguiente vuelta
                self._lanzar(t)
        if self.barrido is None or time.monotonic() - self.barrido > 60:
            self.barrido = time.monotonic()
            await self._caducar()
            for e in self.a.todos("SELECT id FROM escritorios WHERE entrega<>'' AND estado IN('apagado','error') AND creado<?", time.time() - OLVIDO):
                with contextlib.suppress(Problema):
                    self.s.libre(e["id"])
                    self.s.borrar_del_todo(e["id"])

    # Cuando cambian las cuentas. Una entrega no depende del escritorio, de la persona ni de la plantilla: solo se va con su petición o con su plazo.
    def al_borrar(self, e):
        self.a.hacer("UPDATE maquinas_turno SET aviso='El escritorio se eliminó antes de guardarlo. No se ha entregado nada.' WHERE escritorio=? AND aviso=''", e["id"])

    def al_borrar_persona(self, p, heredero):
        self.a.hacer("UPDATE maquinas_pedidas SET autor=? WHERE autor=?", heredero, p["id"])
        self.a.hacer("DELETE FROM maquinas_turno WHERE persona=?", p["id"])
        if n := self.a.uno("SELECT COUNT(*) n FROM maquinas_entregadas WHERE persona=? AND borrada IS NULL", p["id"])["n"]:
            self.a.anotar("portal", f"Se conservan {n} máquinas entregadas por {p['nombre']} aunque se elimine su cuenta")

    def al_mudar(self, de, a):
        for tabla in ("maquinas_entregadas", "maquinas_turno"):
            self.a.hacer(f"UPDATE OR IGNORE {tabla} SET persona=? WHERE persona=?", a["id"], de["id"])
        self.a.hacer("UPDATE maquinas_pedidas SET autor=? WHERE autor=?", a["id"], de["id"])

    def al_cambiar_grupo(self, categoria, viejo, nuevo):
        self.a.hacer("UPDATE maquinas_pedidas SET valor=?, para=COALESCE(?,para) WHERE tipo='grupo' AND valor=?", f"{categoria}/{nuevo}" if nuevo else "", nuevo, f"{categoria}/{viejo}")

    # Lo que se enseña
    def al_medir(self, persona, res, mide):
        res["entregas"] = [{"id": x["id"], "nombre": x["nombre"], "sub": q["titulo"], "ocupado": sum(mide(x[k]) for k in DISCOS)} for q in self.a.todos("SELECT * FROM maquinas_pedidas")
                           if self.ve(persona, q) for x in self.a.todos("SELECT * FROM maquinas_entregadas WHERE pedida=? AND borrada IS NULL", q["id"])]

    def resumen(self, p):
        res = []
        for q in self.a.todos("SELECT q.*, p.nombre autor_nombre FROM maquinas_pedidas q LEFT JOIN personas p ON p.id=q.autor WHERE q.tipo<>'moodle' ORDER BY q.creado DESC LIMIT 200"):
            if not self.ve(p, q):
                continue
            l = self.a.todos("SELECT * FROM maquinas_entregadas WHERE pedida=?", q["id"])
            fines = [f for x in l if (f := self.fin(x, q))]
            res.append({**self._publica(q), "autor": q["autor_nombre"], "personas": len({x["id"] for x in self.gente(q)} | {x["persona"] for x in l}), "entregadas": len(l),
                        "tarde": sum(como(x, q["limite"]) in ("tarde", "tras_plazo") for x in l), "vivas": len(fines), "bytes": sum(x["bytes"] for x in l if not x["borrada"]),
                        "en_curso": self.a.uno("SELECT COUNT(*) n FROM maquinas_turno WHERE pedida=? AND aviso=''", q["id"])["n"], "se_borra": min(fines, default=None)})
        return res

    def _publica(self, q):
        return {**{k: q[k] for k in ("id", "titulo", "detalle", "tipo", "para", "creado", "limite")}, **{k: bool(q[k]) for k in ("tardias", "repetir", "recoger")}}

    async def ver(self, r):
        """Una entrega y la lista de la clase: quién ha entregado, cuándo y cuánto ocupa."""
        p = r[PERSONA]
        q = self.pedida(p, r.match_info["id"])
        discos = await self.al.discos()
        hay = {x["persona"]: x for x in self.a.todos("SELECT * FROM maquinas_entregadas WHERE pedida=? ORDER BY grupo, nombre", q["id"])}
        turnos = {t["persona"]: t for t in self.a.todos("SELECT * FROM maquinas_turno WHERE pedida=?", q["id"])}
        copias = {e["entrega"]: {k: e[k] for k in ("id", "estado", "aviso", "red")}
                  for e in self.a.todos(f"SELECT * FROM escritorios WHERE entrega<>'' AND dueno=? AND estado NOT IN{IDOS}", p["id"])}
        gente = self.gente(q)
        ahora, filas = {x["id"] for x in gente}, []
        gente += [{"id": i, **{k: x[k] for k in ("nombre", "usuario", "grupo")}} for i, x in hay.items() if i not in ahora]
        for x in gente:
            y, t = hay.get(x["id"]), turnos.get(x["id"])
            f = y and {**self._ficha(y, q), "ocupado": sum(discos.get(y[k], {}).get("ocupado", 0) for k in DISCOS if y[k]), "copia": copias.get(y["id"])}
            filas.append({"persona": x["id"], "nombre": x["nombre"], "usuario": x["usuario"], "grupo": x["grupo"], "sigue": x["id"] in ahora, "entrega": f,
                          "en_curso": bool(t and not t["aviso"]), "aviso": t["aviso"] if t else ""})
        return web.json_response({**self._publica(q), "personas": filas, "dias": self.dias()})

    def mias(self, p, visibles):
        """Lo que ve el alumnado: lo que se le pide y lo que ya entregó."""
        res = []
        for q in self.a.todos("SELECT q.*, d.nombre de FROM maquinas_pedidas q LEFT JOIN personas d ON d.id=q.autor WHERE q.tipo='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=? AND " + permisos.en_grupo("q.valor") + ") "
                              "OR q.tipo='despliegue' AND q.valor IN(SELECT despliegue FROM escritorios WHERE dueno=?) OR q.id IN(SELECT pedida FROM maquinas_entregadas WHERE persona=?) "
                              "ORDER BY q.creado DESC LIMIT 50", p["id"], p["id"], p["id"]):
            x, t = self.de(q, p["id"]), self.a.uno("SELECT * FROM maquinas_turno WHERE pedida=? AND persona=?", q["id"], p["id"])
            if not x and q["tipo"] == "grupo" and p["id"] not in {y["id"] for y in self.gente(q)}:
                continue
            con = [{"id": e["id"], "nombre": e["nombre"], "estado": e["estado"], "tpm": bool(e["tpm"])} for e in self.posibles(q, p["id"]) if e["id"] in visibles]
            if not con and not x and q["tipo"] == "despliegue":
                continue                        # su docente lo tiene oculto
            res.append({**self._publica(q), "de": q["de"], "entrega": x and self._ficha(x, q), "en_curso": bool(t and not t["aviso"]), "aviso": t["aviso"] if t else "",
                        "escritorios": con, "pega": self.pega(q, x)})
        return sorted(res, key=lambda q: (bool(q["entrega"]) or bool(q["pega"]), q["limite"] or 9e12))

    def estado(self, persona, res):
        if permisos.al_menos(persona, "docente"):
            res["entregas"], res["entregas_dias"] = self.resumen(persona), self.dias()
            copias = {e["id"]: e["entrega"] for e in self.a.todos("SELECT id, entrega FROM escritorios WHERE entrega<>''")}
            for e in res["escritorios"]:
                if e["id"] in copias:
                    e["entrega"] = copias[e["id"]]
        else:
            res["entregas"] = self.mias(persona, {e["id"] for e in res["escritorios"]})
