"""Lo que va mal en el servidor, mirado en segundo plano. Cada problema tiene una clave: así se sabe cuándo empieza, si sigue y cuándo se arregla.

En el portal se ve siempre. Por correo va uno al empezar, uno al arreglarse y, si dura, un resumen al día. Los correos no llevan nombres de nadie ni de escritorios:
solo cuántos, y qué hacer. Si el correo falla se reintenta cada vez más despacio y el portal lo dice."""
import asyncio, datetime, logging, shutil, time
from .almacen import Problema
from .servicio import CONGELADO

log = logging.getLogger("vdi")
GIB, DIA = 2**30, 86400
CALMA = 600             # un problema que va y viene no cuenta como arreglado hasta que lleva este rato bien
RESUMEN = 8             # hora del resumen diario
ESQUEMA = """
CREATE TABLE IF NOT EXISTS problemas(clave TEXT PRIMARY KEY, nivel TEXT NOT NULL, texto TEXT NOT NULL, hacer TEXT NOT NULL, espera INTEGER NOT NULL, correo INTEGER NOT NULL,
  desde REAL NOT NULL, bien REAL, avisado REAL);
"""


def varios(n, uno, muchos):
    return f"{n} {uno if n == 1 else muchos}"


class Vigia:
    def __init__(self, parte):
        self.parte, self.p, self.a, self.s, self.m = parte, parte.p, parte.a, parte.s, parte.m
        self.lentas, self.hora_lentas = {}, 0

    # Mirar. Cada problema: clave → (nivel «mal» u «ojo», texto, qué hacer, segundos que debe durar para contarlo, ¿va por correo?)
    def mirar(self, antes=()):
        """Bloquea: en otro hilo. «antes» son las claves que ya estaban mal, para no entrar y salir cuando algo está justo en el límite."""
        res, recursos = {}, self.p.por_nombre.get("recursos")
        if recursos:
            sv = recursos.servidor
            for k, (nivel, texto) in sv.problemas(sv.medir(False), self.m.espacio(), "disco" in antes).items():
                res[k] = (nivel, texto, "Elimina escritorios, plantillas o copias que no se usen." if k == "disco" else "", 0 if k == "disco" else 300, k == "disco")
        libre = self.m.espacio()["libre"]
        if libre < (8 if "disco_lleno" in antes else 5) * GIB:
            res["disco_lleno"] = ("mal", f"El disco de los escritorios está casi lleno: quedan {libre // GIB} GB. Si se llena del todo, los que están en marcha se quedan en pausa.", "Libera sitio hoy mismo.", 0, True)
        datos = shutil.disk_usage(self.p.datos).free
        if datos < (3 if "datos" in antes else 2) * GIB:
            res["datos"] = ("mal", "El disco donde el portal guarda las cuentas y los ajustes está casi lleno.", "Libera sitio en él: sin espacio, el portal deja de funcionar.", 0, True)
        try:
            self.m.en_marcha()
        except Exception as err:
            log.warning("libvirt no contesta: %s", type(err).__name__)
            res["libvirt"] = ("mal", "El programa que mueve los escritorios no contesta. Los que ya están en marcha siguen, pero no se pueden iniciar ni parar.",
                              "Si no se arregla solo en unos minutos, reinicia el servidor cuando nadie lo use.", 120, True)
        n = {x["k"]: x["n"] for x in self.a.todos("SELECT CASE WHEN aviso=? THEN 'pausa' ELSE estado END k, COUNT(*) n FROM escritorios WHERE estado NOT IN('papelera','desechando') GROUP BY 1", CONGELADO)}
        if n.get("error"):
            res["error"] = ("mal", f"Hay {varios(n['error'], 'escritorio', 'escritorios')} con un error.", "Mira en «Escritorios» qué dice cada uno. Casi siempre basta con volver a iniciarlo.", 300, True)
        if n.get("pausa"):
            res["pausa"] = ("mal", f"Hay {varios(n['pausa'], 'escritorio', 'escritorios')} en pausa porque no queda sitio en el disco.", "No los pares: seguirán solos en cuanto liberes sitio.", 60, True)
        if self.p.tls:
            quedan = (self.p.tls.ficha()["caduca"] - time.time()) / DIA
            if quedan < 14:
                res["certificado"] = ("mal", "El certificado del portal ha caducado." if quedan < 0 else f"El certificado del portal caduca en {varios(int(quedan), 'día', 'días')}.", "Renuévalo: cuando caduca, los navegadores no dejan entrar.", 0, True)
        res.update(self.copias())
        if (u := self.parte.prueba.ultima()) and u["resultado"] == "mal":
            res["comprobacion"] = ("mal", f"La comprobación diaria ha fallado: {u['texto']}", "Es probable que los escritorios no se puedan usar bien. En «Servidor» puedes repetirla.", 0, True)
        if (u := self.parte.prueba.ultima("copia")) and u["resultado"] == "mal":
            res["copia_prueba"] = ("mal", f"La última copia de seguridad probada no sirve. {u['texto']}", "Haz otra copia y pulsa «Probar la última copia» en «Servidor».", 0, True)
        return res

    def copias(self):
        almacenaje = self.p.por_nombre.get("almacenaje")
        if not almacenaje:
            return {}
        c, res = almacenaje.copias, {}
        aj, u = c.ajustes(), self.a.ajuste("copias_ultima")
        if u and not u["ok"]:
            res["copia_fallo"] = ("mal", "La última copia de seguridad ha fallado.", "En «Copias de seguridad» está el motivo. Haz otra cuando lo arregles.", 0, True)
        elif c.atrasada():
            res["copia_falta"] = ("mal", "Hace días que no se completa ninguna copia de seguridad.", "Mira en «Copias de seguridad» qué ocurre.", 0, True)
        if time.monotonic() > self.hora_lentas:       # tocar una carpeta de red cada minuto no aporta nada
            self.hora_lentas, self.lentas = time.monotonic() + 600, {}
            if aj["carpeta"]:
                try:
                    c.carpeta()
                except (Problema, OSError):
                    self.lentas["copia_carpeta"] = ("mal", "La carpeta de las copias de seguridad no está conectada.", "Comprueba que el NAS o el disco externo está encendido. Mientras tanto no se hacen copias.", 1800, aj["activa"])
            if aj["activa"] and not self.lentas and c.sitio()["donde"] == "mismo":
                self.lentas["copia_sitio"] = ("ojo", "Las copias de seguridad están en el mismo disco que los escritorios. Si se estropea, se pierde todo.",
                                              "Guárdalas fuera: «Copias de seguridad», «Guardarlas en otro equipo».", 0, False)
        res.update(self.lentas)
        if not aj["activa"]:
            res["copia_nunca"] = ("ojo", "No se hacen copias de seguridad automáticas.", "Actívalas en «Copias de seguridad», «Ajustes».", 0, False)
        return res

    # Recordar
    async def pasar(self, ahora=None):
        ahora = ahora or time.time()
        antes = {x["clave"]: x for x in self.a.todos("SELECT * FROM problemas")}
        hay = await asyncio.to_thread(self.mirar, {k for k, x in antes.items() if x["bien"] is None})
        for k, (nivel, texto, hacer, espera, por_correo) in hay.items():
            if k in antes:
                self.a.hacer("UPDATE problemas SET nivel=?, texto=?, hacer=?, espera=?, correo=?, bien=NULL WHERE clave=?", nivel, texto, hacer, espera, por_correo, k)
            else:
                self.a.hacer("INSERT INTO problemas VALUES(?,?,?,?,?,?,?,NULL,NULL)", k, nivel, texto, hacer, espera, por_correo, ahora)
        for k, x in antes.items():
            if k in hay:
                continue
            if x["bien"] is None:
                self.a.hacer("UPDATE problemas SET bien=? WHERE clave=?", ahora, k)
            if not x["avisado"] and (x["bien"] is None and ahora - x["desde"] < x["espera"] or x["bien"] and ahora - x["bien"] >= CALMA):
                self.a.hacer("DELETE FROM problemas WHERE clave=?", k)
        await self.escribir(ahora)

    def vigentes(self, ahora=None):
        """Lo que hay que enseñar, lo peor primero. Barato: solo la base de datos."""
        return self.a.todos("SELECT clave, nivel, texto, hacer, desde FROM problemas WHERE bien IS NULL AND ?-desde>=espera ORDER BY nivel, desde, clave", ahora or time.time())

    # Correo
    def servidor(self):
        return bool((self.a.ajuste("correo") or {}).get("servidor"))

    def destinatarios(self):
        return [x["correo"] for x in self.a.todos("SELECT DISTINCT correo FROM personas WHERE rol='admin' AND activa=1 AND correo<>'' AND avisos=1 ORDER BY correo")]

    async def escribir(self, ahora):
        """Como mucho un correo por vuelta, con todo lo nuevo y lo arreglado junto."""
        x = self.a.ajuste("avisos_correo", {})
        dichos = {k: t for k, t in x.get("dichos", {}).items() if ahora - t < DIA}       # lo que va y viene se cuenta una vez al día
        filas = self.a.todos("SELECT * FROM problemas WHERE correo=1 OR avisado IS NOT NULL ORDER BY nivel, desde, clave")
        malos = [f for f in filas if f["bien"] is None and ahora - f["desde"] >= f["espera"]]
        nuevos = [f for f in malos if not f["avisado"] and f["clave"] not in dichos]
        bien = [f for f in filas if f["avisado"] and f["bien"] and ahora - f["bien"] >= CALMA]
        hora = datetime.datetime.fromtimestamp(ahora)
        siguen = [f for f in malos if f not in nuevos and ahora - f["desde"] > DIA / 2]
        toca = bool(siguen) and hora.hour >= RESUMEN and x.get("resumen") != str(hora.date())
        if not nuevos and not bien and not toca:
            return
        para = self.destinatarios() if self.servidor() else []
        if not para:                    # sin nadie a quien decírselo, lo arreglado se olvida sin más. El portal ya lo enseña
            for f in bien:
                self.a.hacer("DELETE FROM problemas WHERE clave=?", f["clave"])
            return
        if ahora < x.get("espera", 0):
            return
        partes = []
        if nuevos:
            partes.append("\n\n".join(f"{f['texto']} {f['hacer']}".strip() for f in nuevos))
        if bien:
            partes.append("Ya está arreglado:\n" + "\n".join("- " + f["texto"] for f in bien))
        if toca:
            partes.append("Sigue sin arreglar:\n" + "\n".join(f"- {f['texto']} (desde el {datetime.datetime.fromtimestamp(f['desde']):%d/%m})" for f in siguen))
        asunto = (nuevos[0]["texto"].partition(".")[0].partition(":")[0] if len(nuevos) == 1 else f"{len(nuevos)} problemas en el servidor") if nuevos else "Resuelto" if bien else f"{varios(len(siguen), 'problema', 'problemas')} sin arreglar"
        try:
            await self.enviar(para, "Pupitre: " + asunto, *partes)
        except Problema as err:
            n = x.get("fallos", 0) + 1
            self.a.ajustar("avisos_correo", {**x, "dichos": dichos, "fallos": n, "espera": ahora + min(6 * 3600, 450 * 2**n), "fallo": str(err), "fallo_cuando": ahora})
            return
        for f in nuevos:
            self.a.hacer("UPDATE problemas SET avisado=? WHERE clave=?", ahora, f["clave"])
        for f in bien:
            self.a.hacer("DELETE FROM problemas WHERE clave=?", f["clave"])
        self.a.ajustar("avisos_correo", {"dichos": {**dichos, **{f["clave"]: ahora for f in nuevos}}, "resumen": str(hora.date()) if toca else x.get("resumen"), "ultimo": ahora})

    async def enviar(self, para, asunto, *partes):
        """Uno por persona: nadie ve la dirección de los demás. Vale si ha llegado a alguien."""
        sitio, fallo = self.a.ajuste("direccion"), None
        pie = "Lo envía Pupitre porque administras el portal." + (f"\n{sitio}/#servidor" if sitio else "") + "\nPara no recibir más, quita la casilla en «Servidor», «Avisos por correo»."
        bien = 0
        for d in para:
            try:
                await self.p.por_nombre["acceso"].enviar(d, asunto, *partes, pie)
                bien += 1
            except Problema as err:
                fallo = err
        if not bien:
            raise fallo
        return bien
