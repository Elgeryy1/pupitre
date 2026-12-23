"""El portal se cuida solo: avisos de lo que va mal, comprobación diaria, servidores que vuelven a levantarse y lo que actualizar.sh necesita saber."""
import asyncio, json, logging, os, re, time
from aiohttp import web
from .. import autocomprobacion, version, vigia
from ..almacen import Problema
from ..web import PERSONA, cuerpo, en_persona, solo
from . import Parte

log = logging.getLogger("vdi")
CAIDO = 60              # lo que se espera antes de volver a encender un servidor que se ha caído: puede estar apagándose el equipo entero
INTENTOS = 5            # al día


class Modulo(Parte):
    esquema = vigia.ESQUEMA + autocomprobacion.ESQUEMA
    columnas = {"personas": {"avisos": "INTEGER NOT NULL DEFAULT 1"}}
    cada = 30

    def __init__(self, portal):
        super().__init__(portal)
        self.prueba, self.vigia = autocomprobacion.Prueba(self), vigia.Vigia(self)
        self.vuelta, self.latido, self.caidos = 0, None, {}         # caidos: {escritorio: desde cuándo}

    def rutas(self):
        a = lambda f: solo("admin", f)
        return [web.get("/api/version", a(self.ver_version)), web.get("/api/cuidado", a(self.ver)), web.post("/api/cuidado/avisos", a(en_persona(self.avisos))), web.post("/api/cuidado/avisos/probar", a(self.probar)),
                web.post("/api/cuidado/comprobacion", a(self.comprobacion)), web.post("/api/cuidado/comprobar", a(self.comprobar))]

    # Vida
    async def abrir(self):
        await self.prueba.limpiar()
        self.latido = asyncio.create_task(self.latir())

    async def cerrar(self):
        if self.latido:
            self.latido.cancel()
            await asyncio.gather(self.latido, return_exceptions=True)
        await self.prueba.cerrar()

    async def tarea(self):
        self.vuelta += 1
        if self.vuelta % 2:
            await self.vigia.pasar()
        self.prueba.a_su_hora()
        await self.levantar()

    # Lo que lee actualizar.sh: quién es este proceso, si ya está atendiendo y si hay alguien dentro
    async def latir(self):
        ruta, fallo, visto = self.p.datos / ".estado.json", "", False
        while True:
            listo = not self.s.tras_caida
            if listo and not visto:
                visto = True
                try:
                    await self.salud()
                except Exception:
                    log.exception("la página principal no se puede preparar")
                    fallo = "no puede preparar la página principal"
            copias = self.p.por_nombre["almacenaje"].copias if "almacenaje" in self.p.por_nombre else None
            x = {"version": version.VERSION, "esquema": version.ESQUEMA, "pid": os.getpid(), "cuando": time.time(), "listo": listo, "fallo": fallo,
                 "pantallas": sum(self.s.mirando.values()), "trabajos": len(self.s.ocupados) + bool(copias and copias.trabajo)}
            try:
                await asyncio.to_thread(self.escribir, ruta, x)
            except OSError as err:
                log.warning("estado: %s", err)
            await asyncio.sleep(5 if listo else 0.5)

    @staticmethod
    def escribir(ruta, x):
        tmp = ruta.with_name(ruta.name + ".nuevo")
        tmp.write_text(json.dumps(x), "utf-8")
        os.replace(tmp, ruta)

    async def salud(self):
        """La página principal, como la vería alguien de cada rol. También la prueba actualizar.sh con una copia de la base, antes de cambiar nada."""
        for p in self.a.todos("SELECT * FROM personas WHERE activa=1 GROUP BY rol"):
            await self.p.estado({PERSONA: {**p, "suplente": None}})

    # Servidores que se caen
    def al_cambiar(self, e, antes):
        if e["estado"] == "arrancando":
            self.prueba.estorba()
        if e["estado"] in ("arrancando", "listo"):
            self.caidos.pop(e["id"], None)
        elif e.get("servidor") and (e["estado"] == "error" and antes in ("arrancando", "listo") or e["estado"] == "apagado" and antes == "listo" and not e["aviso"]):
            self.caidos.setdefault(e["id"], time.monotonic())

    async def levantar(self):
        """Los marcados como servidor que se han parado sin que nadie lo pidiera. «equipos» se ocupa de los que ya estaban parados al arrancar el portal."""
        for i, desde in list(self.caidos.items()):
            e = self.a.escritorio(i)
            if not e or not e["servidor"] or e["estado"] not in ("apagado", "error"):
                self.caidos.pop(i, None)
            elif time.monotonic() - desde >= CAIDO:
                hoy = [t for t in self.a.ajuste("levantados", {}).get(i, []) if time.time() - t < 86400]
                if len(hoy) >= INTENTOS:
                    self.caidos.pop(i)
                    self.a.marcar(i, e["estado"], f"Se ha caído {INTENTOS} veces en un día. Ya no se vuelve a iniciar solo: mira qué le pasa.")
                    continue
                self.caidos[i] = time.monotonic()           # si no se puede ahora, dentro de otro rato
                try:
                    self.s.encender(i)
                except Problema as err:
                    self.a.marcar(i, e["estado"], f"Se ha parado solo y no ha podido volver a iniciarse. {err}")
                    continue
                todos = {k: v for k, v in self.a.ajuste("levantados", {}).items() if self.a.escritorio(k)}
                self.a.ajustar("levantados", {**todos, i: [*hoy, time.time()]})
                self.a.anotar("El portal", f"Vuelve a iniciar «{e['nombre']}», que se había parado solo")

    # Lo que ve administración
    def estado(self, persona, res):
        if persona["rol"] == "admin":
            res["cuidado"] = {"problemas": [x for x in self.vigia.vigentes() if x["nivel"] == "mal"], "sin_correo": self.sin_correo()}

    def sin_correo(self):
        """Por qué no llegaría ningún aviso, o vacío si llegan o si ya han dicho que da igual."""
        if self.a.ajuste("avisos_callar"):
            return ""
        return "servidor" if not self.vigia.servidor() else "nadie" if not self.vigia.destinatarios() else ""

    async def ver_version(self, r):
        """Versión instalada, cuándo se puso, versiones guardadas y última actualización"""
        return web.json_response(await asyncio.to_thread(version.ficha))

    async def ver(self, r):
        """Problemas del servidor, comprobación diaria, versión y quién recibe los avisos por correo"""
        x = self.a.ajuste("avisos_correo", {})
        return web.json_response({
            "problemas": self.vigia.vigentes(), "version": await asyncio.to_thread(version.ficha),
            "comprobacion": {k: v for k, v in self.prueba.ajustes().items() if k != "desde"}, "comprobando": self.prueba.marcha, "historial": self.prueba.historial(),
            "correo": {"servidor": self.vigia.servidor(), "callado": bool(self.a.ajuste("avisos_callar")), "fallo": x.get("fallo"), "fallo_cuando": x.get("fallo_cuando"), "ultimo": x.get("ultimo"),
                       "personas": self.a.todos("SELECT id, usuario, nombre, correo, avisos FROM personas WHERE rol='admin' AND activa=1 ORDER BY nombre")}})

    async def avisos(self, r):
        """Quién recibe los avisos por correo: persona y recibe, o callado para no volver a recordar que falta configurarlo"""
        d = await cuerpo(r)
        if type(d.get("callado")) is bool:
            self.a.ajustar("avisos_callar", d["callado"])
        else:
            if type(d.get("recibe")) is not bool or type(d.get("persona")) is not int or not self.a.uno("SELECT 1 FROM personas WHERE id=? AND rol='admin'", d["persona"]):
                raise Problema("Elige a una persona de administración.")
            self.a.hacer("UPDATE personas SET avisos=? WHERE id=?", d["recibe"], d["persona"])
        self.p.anotar(r, "Cambia quién recibe los avisos del servidor")
        return web.json_response({"ok": True})

    async def probar(self, r):
        """Envía un aviso de prueba a quienes los reciben"""
        if not self.vigia.servidor():
            raise Problema("Configura antes el servidor de correo, en «Acceso».", 409)
        para = self.vigia.destinatarios()
        if not para:
            raise Problema("Nadie recibe avisos todavía. Marca a alguien que tenga correo en su cuenta.", 409)
        n = await self.vigia.enviar(para, "Pupitre: aviso de prueba", "Es una prueba. Si algo va mal en el servidor, el aviso llegará a este buzón.")
        self.a.ajustar("avisos_correo", {k: v for k, v in self.a.ajuste("avisos_correo", {}).items() if k not in ("fallo", "fallo_cuando", "espera", "fallos")})
        return web.json_response({"enviados": n, "de": len(para)})

    async def comprobacion(self, r):
        """Cuándo se hace la comprobación diaria: activa, hora y copia (probar también una copia de seguridad por semana)"""
        d = await cuerpo(r)
        if type(d.get("activa")) is not bool or not isinstance(d.get("hora"), str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", d["hora"]):
            raise Problema("Escribe la hora como 06:30.")
        copia = d.get("copia", self.prueba.ajustes()["copia"])
        if type(copia) is not bool:
            raise Problema("Revisa la comprobación.")
        self.a.ajustar("comprobacion", {"activa": d["activa"], "hora": d["hora"], "copia": copia, "desde": time.time()})
        self.p.anotar(r, "Cambia la comprobación diaria del servidor")
        return web.json_response({"ok": True})

    async def comprobar(self, r):
        """Crea, enciende, mira y borra un escritorio de prueba, para saber si todo funciona. Con copia, uno recuperado de la última copia de seguridad"""
        copia = r.can_read_body and (await cuerpo(r)).get("copia") is True
        self.prueba.pedir(r[PERSONA]["usuario"], "copia" if copia else "escritorio")
        self.p.anotar(r, "Comprueba el servidor")
        return web.json_response({"ok": True}, status=202)
