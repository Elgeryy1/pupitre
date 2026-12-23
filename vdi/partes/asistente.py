"""El asistente de IA que cada docente conecta con su clave de API (asistente/pupitre_mcp.py): órdenes dentro de un escritorio,
capturas que se pueden leer y peticiones.

Una petición es algo que borra, deshace o afecta a otras personas. El asistente la deja escrita, el portal calcula a qué afecta
exactamente y solo se hace si su docente la aprueba aquí, con su sesión: con la clave no se puede aprobar. Lo que se aprueba es la
lista que se ha enseñado, no lo que haya cambiado después. Vive en memoria: si el portal se reinicia, se vuelve a pedir."""
import asyncio, functools, pathlib, re, time, uuid
from aiohttp import web
from . import Parte
from .. import permisos, windows
from ..almacen import Problema, texto
from ..archivos import Invitado, Mudo, plural
from ..web import PERSONA, con_clave, cuerpo, en_persona, solo
from ..windows import preguntas

PROGRAMA = pathlib.Path(__file__).resolve().parents[2] / "asistente" / "pupitre_mcp.py"
ESPERA, RECUERDO, TOPE = 15 * 60, 3600, 5   # s para contestar, s que se recuerda una contestada, peticiones a la vez por persona
MAX_ORDEN, MAX_SALIDA, MAX_SEGUNDOS = 4000, 8000, 120
RASTRO = 20                                 # s que se sigue viendo al asistente en un escritorio tras su última orden
VERBO = {"encender": "Iniciar", "apagar": "Parar", "forzar": "Forzar la parada de", "restaurar": "Restaurar", "eliminar": "Eliminar"}
APUNTE = {"encender": "Inicia", "apagar": "Para", "forzar": "Fuerza la parada de", "restaurar": "Restaura", "eliminar": "Elimina"}
PASA = {"encender": "", "apagar": "Quien lo esté usando deja de verlo. Se puede perder lo que no haya guardado.", "forzar": "Es como quitar la corriente: se pierde lo que no esté guardado.",
        "restaurar": "Vuelve a estar como su plantilla: todo lo que se haya hecho dentro desaparece."}
# $1 segundos, $2 orden, $3 «root» o nada. Salida y errores juntos. Del principio y del final se guarda una parte: si la salida
# se cortara sin leerla entera, el programa moriría a mitad (una instalación, por ejemplo).
GUION = f"""export LC_ALL=C.UTF-8 TERM=dumb PAGER=cat SYSTEMD_PAGER=cat DEBIAN_FRONTEND=noninteractive PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
if [ "$3" = root ]; then cd /root; export HOME=/root; set -- "$1" "$2"          # el límite va dentro de runuser: por fuera, avisa en la salida de que lo cierran
else u=$(getent passwd 1000) || exit 125; n=${{u%%:*}}; export HOME=$(echo "$u" | cut -d: -f6); cd "$HOME"; export USER="$n" LOGNAME="$n" XDG_RUNTIME_DIR=/run/user/1000; set -- "$1" "$2" runuser -u "$n" --; fi
s=$1 o=$2; shift 2
exec 4>&1
r=$({{ {{ "$@" timeout -k 2 "$s" sh -c "$o" </dev/null 2>&1 3>&- 4>&-; echo $? >&3; }} | {{ head -c {MAX_SALIDA}; tail -c {MAX_SALIDA}; }} >&4; }} 3>&1)
exit "$r"
"""


def hora(t):
    return time.strftime("%H:%M", time.localtime(t))


class Modulo(Parte):
    cada = 30

    def __init__(self, portal):
        super().__init__(portal)
        self.peticiones, self.permitidos, self.presentes, self.trabajando = {}, {}, {}, set()

    def rutas(self):
        d = functools.partial(solo, "docente")
        x = "/api/asistente"
        return [web.get(x, d(self.ficha)), web.get(x + "/pupitre_mcp.py", d(self.programa)), web.get("/api/escritorios/{id}/captura", d(self.captura)),
                web.post("/api/ordenes/{id}", d(self.orden)), web.post(x + "/peticiones", d(self.pedir)), web.get(x + "/peticiones/{n}", d(self.ver)),
                web.post(x + "/peticiones/{n}/{respuesta}", d(en_persona(self.responder))), web.delete(x + "/permisos/{escritorio}", d(en_persona(self.retirar)))]

    # Presencia y permisos
    def tambien_dentro(self, escritorio):
        ahora = time.monotonic()
        return [(q, nombre, modo) for (q, modo), (nombre, hasta) in self.presentes.get(escritorio, {}).items() if hasta > ahora]

    def entra(self, e, p, modo, segundos):
        self.presentes.setdefault(e["id"], {})[p["id"], modo] = (p["nombre"], time.monotonic() + segundos)
        self.avisar()

    def avisar(self):
        if clase := self.p.por_nombre.get("clase"):
            clase.cambio()

    def concede(self, persona, e):
        x = self.permitidos.get((persona["id"], e["id"]))
        return bool(x and x["llave"] == persona["llave"]["id"] and x["dueno"] == e["dueno"] and x["hasta"] > time.time())

    # Lo que pide el asistente
    @con_clave("lectura")
    async def ficha(self, r):
        """Quién eres y qué puede hacer la clave con la que llamas."""
        p = r[PERSONA]
        k = p.get("llave")
        return web.json_response({**{x: p[x] for x in ("id", "usuario", "nombre", "rol", "categoria")}, "clave": k and {x: k[x] for x in ("nombre", "permiso")}})

    async def programa(self, r):
        """El programa que conecta un asistente de IA con el portal (servidor MCP)."""
        return web.FileResponse(PROGRAMA, headers={"Content-Type": "text/x-python; charset=utf-8", "Content-Disposition": 'attachment; filename="pupitre_mcp.py"'})

    @con_clave("lectura")
    async def captura(self, r):
        """Captura de la pantalla con tamaño para leerla, en JPEG. Queda apuntada."""
        e, p = self.p.suyo(r), r[PERSONA]
        if e["estado"] not in ("listo", "arrancando"):
            raise Problema("El escritorio está parado.", 409)
        self.p.anotar(r, f"Mira la pantalla de {self.p.dueno(e)} con una captura")
        if p.get("llave"):
            self.entra(e, p, "asistente-mira", RASTRO)
        async with self.p.camara:
            foto = await asyncio.to_thread(self.m.miniatura, e["uuid"], 1280)
        if not foto:
            raise Problema("La pantalla no está disponible.", 409)
        return web.Response(body=foto, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @con_clave("asistente")
    async def orden(self, r):
        """Ejecuta una orden dentro de un escritorio en marcha: orden, segundos (hasta 120), root. Queda apuntada y la ve quien lo usa."""
        d, e, p = await cuerpo(r), self.p.suyo(r), r[PERSONA]
        orden, segundos = d.get("orden"), d.get("segundos", 30)
        if not isinstance(orden, str) or not orden.strip() or len(orden) > MAX_ORDEN or "\0" in orden:
            raise Problema(f"Escribe la orden, de hasta {MAX_ORDEN} caracteres.")
        if type(segundos) is not int or not 1 <= segundos <= MAX_SEGUNDOS:
            raise Problema(f"Los segundos van de 1 a {MAX_SEGUNDOS}.")
        self.p.puede(p, e, "orden")
        if e["estado"] != "listo":
            raise Problema("El escritorio tiene que estar en marcha.", 409)
        if e["id"] in self.trabajando:
            raise Problema("Ya se está ejecutando otra orden en ese escritorio.", 409)
        if len(self.trabajando) >= 6:
            raise Problema("Se están ejecutando demasiadas órdenes a la vez. Espera un momento.", 429)
        root = d.get("root") is True
        if windows.es(e) and not root:
            raise Problema("En Windows, las órdenes solo se ejecutan como administración del equipo y con PowerShell: pide «root».", 409)
        self.trabajando.add(e["id"])
        try:
            self.p.anotar(r, f"Ejecuta en «{e['nombre']}» de {self.p.dueno(e)}{', como administración del equipo' if root else ''}: {' '.join(orden.split())[:300]}")
            self.entra(e, p, "asistente", segundos + RASTRO)
            try:
                codigo, sale = await asyncio.to_thread(lambda: preguntas.suelta(windows.Invitado(self.m, e["uuid"]), orden, segundos, 2 * MAX_SALIDA) if windows.es(e)
                                                       else Invitado(self.m, e["uuid"]).guion(GUION, str(segundos), orden, "root" if root else "", espera=segundos + 8))
            except Mudo:
                raise Problema("El escritorio no ha contestado a tiempo. Puede que la orden siga en marcha: si deja algo en segundo plano, manda su salida a un archivo.", 504)
            finally:
                self.entra(e, p, "asistente", RASTRO)
        finally:
            self.trabajando.discard(e["id"])
        if codigo == 125 and not sale:
            raise Problema("Este sistema no admite órdenes sin ser root.", 409)
        larga = len(sale) >= 2 * MAX_SALIDA
        if larga:
            sale = sale[:MAX_SALIDA] + "\n[… falta un trozo …]\n".encode() + sale[MAX_SALIDA:2 * MAX_SALIDA]
        return web.json_response({"codigo": codigo, "salida": sale.decode(errors="replace"), "a_medias": codigo in (124, 137), "recortada": larga})

    # Peticiones
    @con_clave("asistente")
    async def pedir(self, r):
        """Deja escrita una petición para que la apruebes en el portal: accion (encender, apagar, forzar, restaurar, eliminar con escritorios o grupo; volver con escritorio y punto; ordenes con escritorio y minutos; repartir con tarea; clase)."""
        d, p = await cuerpo(r), r[PERSONA]
        if not p.get("llave"):
            raise Problema("Esto es para las claves de API: en el portal lo haces directamente.")
        self.limpiar()
        if sum(x["persona"] == p["id"] and x["estado"] == "pendiente" for x in self.peticiones.values()) >= TOPE:
            raise Problema("Ya hay cinco peticiones sin contestar. Espera a que se contesten en el portal.", 429)
        que = d.get("accion")
        f = getattr(self, "_pide_" + que, None) if que in ("volver", "ordenes", "repartir", "clase") else functools.partial(self._pide_varios, que) if que in VERBO else None
        if not f:
            raise Problema("Acción desconocida.")
        x = f(p, d)
        x.update(id=uuid.uuid4().hex[:12], accion=que, persona=p["id"], llave=p["llave"]["id"], clave=p["llave"]["nombre"], creada=time.time(), caduca=time.time() + ESPERA, estado="pendiente", resultado=None)
        self.peticiones[x["id"]] = x
        self.p.anotar(r, f"Pide permiso: {x['titulo']}"[:400])
        return web.json_response(self.publica(x), status=201)

    @staticmethod
    def publica(x):
        return {k: x[k] for k in ("id", "accion", "titulo", "consecuencia", "afecta", "clave", "creada", "caduca", "estado", "resultado")}

    def limpiar(self):
        ahora = time.time()
        for i, x in list(self.peticiones.items()):
            if x["estado"] == "pendiente" and (ahora > x["caduca"] or not self.a.uno("SELECT 1 FROM claves_api WHERE id=? AND caduca>?", x["llave"], ahora)):
                x["estado"] = "caducada"
            if ahora > x["caduca"] + RECUERDO:
                del self.peticiones[i]
        for c, x in list(self.permitidos.items()):
            if ahora > x["hasta"]:
                del self.permitidos[c]
        ahora = time.monotonic()
        for i, x in list(self.presentes.items()):
            if all(hasta < ahora for _, hasta in x.values()):
                del self.presentes[i]

    async def tarea(self):
        self.limpiar()

    def _mia(self, r):
        self.limpiar()
        p, x = r[PERSONA], self.peticiones.get(r.match_info["n"])
        if not x or x["persona"] != p["id"] or p.get("llave") and p["llave"]["id"] != x["llave"]:
            raise Problema("Esa petición no existe.", 404)
        return x

    @con_clave("asistente")
    async def ver(self, r):
        """Cómo va una petición: pendiente, haciendo, hecha, fallida, rechazada o caducada."""
        return web.json_response(self.publica(self._mia(r)))

    async def responder(self, r):
        """Aprueba o rechaza lo que pide tu asistente."""
        x, que, p = self._mia(r), r.match_info["respuesta"], r[PERSONA]
        if que not in ("aprobar", "rechazar"):
            raise Problema("Acción desconocida.", 404)
        if x["estado"] != "pendiente":
            raise Problema("Esa petición ya no espera respuesta. Si hace falta, que la vuelva a pedir.", 409)
        if que == "rechazar":
            x["estado"] = "rechazada"
            self.p.anotar(r, f"Rechaza lo que pide su asistente: {x['titulo']}"[:400])
            return web.json_response({"ok": True})
        x["estado"] = "haciendo"
        self.p.anotar(r, f"Aprueba lo que pide su asistente: {x['titulo']}"[:400])
        apunta = lambda t: self.a.anotar(p["usuario"], t, self.a.uno("SELECT nombre||' (…'||final||')' t FROM claves_api WHERE id=?", x["llave"])["t"])
        try:
            x["resultado"], para_ti = await x["hacer"](p, x, apunta)
        except Exception as err:
            x["estado"], x["resultado"] = "fallida", str(err) if isinstance(err, Problema) else "Algo ha fallado en el servidor."
            raise
        x["estado"] = "hecha"
        return web.json_response({"ok": True, "resultado": x["resultado"], **para_ti})      # para_ti no llega nunca a la clave

    async def retirar(self, r):
        """Retira el permiso de tu asistente en un escritorio."""
        self.permitidos.pop((r[PERSONA]["id"], r.match_info["escritorio"]), None)
        return web.json_response({"ok": True})

    # Qué afecta y cómo se hace cada cosa
    def el_escritorio(self, p, i, que="ver"):
        e = self.a.escritorio(i if isinstance(i, str) else "")
        self.p.puede(p, e, que)
        return e

    def quien(self, e):
        return self.a.uno("SELECT nombre FROM personas WHERE id=?", e["dueno"])["nombre"]

    def _del_grupo(self, p, grupo):
        clase, (donde, args) = self.p.por_nombre["clase"], permisos.alcance(p)
        if not isinstance(grupo, str) or grupo.endswith("/") or not clase.alcanza_grupo(p, grupo):
            raise Problema("Ese grupo no existe.", 404)
        return self.a.todos("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.rol='alumno' AND p.categoria||'/'||p.grupo=? "
                            f"AND e.estado NOT IN('papelera','desechando') AND {donde} ORDER BY p.nombre, e.creado", grupo, *args)

    def _pide_varios(self, que, p, d):
        ids = d.get("escritorios")
        if d.get("grupo") is not None:
            ids = [x["id"] for x in self._del_grupo(p, d["grupo"])]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 200 or not all(isinstance(i, str) for i in ids):
            raise Problema("No hay ningún escritorio al que hacérselo.")
        l = [self.el_escritorio(p, i, {"eliminar": "borrar"}.get(que, que)) for i in dict.fromkeys(ids)]
        sobra = {"encender": ("listo", "arrancando"), "apagar": ("apagado", "apagando", "error"), "forzar": ("apagado", "error")}.get(que, ())
        l = [e for e in l if e["estado"] not in sobra]
        if not l:
            raise Problema("No hace falta: ya están así.", 409)
        pasa = PASA.get(que)
        if que == "eliminar":
            horas = [self.p.por_nombre["almacenaje"].horas(self.a.uno("SELECT categoria FROM personas WHERE id=?", e["dueno"])["categoria"]) for e in l]
            pasa = "Borra para siempre todo lo que hay dentro. No se puede deshacer." if not all(horas) else f"Pasa a la papelera con todo lo que hay dentro. Se puede recuperar durante {min(horas)} horas."
        elif que == "restaurar" and all(self.p.por_nombre["almacenaje"].conservar(e, "") for e in l):
            pasa += " El disco de ahora se guarda un tiempo como punto de recuperación."
        return dict(titulo=f"{VERBO[que]} {plural(len(l)) if len(l) > 1 else f'«{l[0]['nombre']}» de {self.quien(l[0])}'}", consecuencia=pasa, afecta=[f"{self.quien(e)}: {e['nombre']}" for e in l],
                    escritorios=[(e["id"], e["dueno"], e["generacion"]) for e in l], hacer=self._haz_varios)

    async def _haz_varios(self, p, x, apunta):
        hechos, fallos, que = 0, [], x["accion"]
        for i, dueno, generacion in x["escritorios"]:
            e = self.a.escritorio(i)
            try:
                if not e or (e["dueno"], e["generacion"]) != (dueno, generacion):
                    raise Problema("ha cambiado desde que se pidió y no se ha tocado.")
                self.p.puede(p, e, {"eliminar": "borrar"}.get(que, que))
                if que == "eliminar":
                    self.s.borrar(i, p)
                elif que == "forzar":
                    self.s.apagar(i, True)
                else:
                    if que == "apagar" and e["estado"] == "listo":
                        await self.p.capturar(e)
                    getattr(self.s, que)(i)
                hechos += 1
                apunta(f"{APUNTE[que]} «{e['nombre']}» de {self.p.dueno(e)}")
            except Problema as err:
                fallos.append(f"{self.quien(e) if e else i}: {err}")
        if not hechos:
            raise Problema("No se ha hecho nada. " + " ".join(fallos)[:300], 409)
        return {"hechos": hechos, "fallos": fallos}, {}

    def _pide_volver(self, p, d):
        e, almacenaje = self.el_escritorio(p, d.get("escritorio"), "restaurar"), self.p.por_nombre["almacenaje"]
        x = almacenaje.punto(e, str(d.get("punto", "")))
        return dict(titulo=f"Devolver «{e['nombre']}» de {self.quien(e)} al punto «{x['nombre']}»", afecta=[f"{self.quien(e)}: {e['nombre']}"], escritorios=[(e["id"], e["dueno"], e["generacion"])], punto=x["id"], hacer=self._haz_volver,
                    consecuencia=f"Queda como estaba el {time.strftime('%d/%m a las %H:%M', time.localtime(x['creado']))}. " + (
                        "Lo hecho después se guarda un tiempo como punto de recuperación." if almacenaje.conservar(e, "") else "Lo hecho después se pierde.") + (" Si está en marcha, se para y se vuelve a iniciar." if e["estado"] == "listo" else ""))

    async def _haz_volver(self, p, x, apunta):
        (i, dueno, generacion), = x["escritorios"]
        e = self.el_escritorio(p, i)
        if (e["dueno"], e["generacion"]) != (dueno, generacion):
            raise Problema("El escritorio ha cambiado desde que se pidió. No se ha tocado.", 409)
        apunta(await self.p.por_nombre["almacenaje"].volver(p, e, x["punto"]))
        return {"hechos": 1}, {}

    def _pide_ordenes(self, p, d):
        e, minutos = self.el_escritorio(p, d.get("escritorio"), "orden"), d.get("minutos", 30)
        if type(minutos) is not int or not 5 <= minutos <= 60:
            raise Problema("Los minutos van de 5 a 60.")
        return dict(titulo=f"Trabajar {minutos} minutos en «{e['nombre']}» de {self.quien(e)}", afecta=[f"{self.quien(e)}: {e['nombre']}"], escritorios=[(e["id"], e["dueno"], 0)], minutos=minutos, hacer=self._haz_ordenes,
                    consecuencia="Podrá ejecutar órdenes dentro, también como administración del equipo, pararlo y guardar puntos. Puede cambiar o borrar lo que haya. Lo ve quien lo usa y cada orden queda en Actividad.")

    async def _haz_ordenes(self, p, x, apunta):
        (i, dueno, _), = x["escritorios"]
        e = self.el_escritorio(p, i, "orden")
        if e["dueno"] != dueno:
            raise Problema("El escritorio ha cambiado de dueño desde que se pidió.", 409)
        hasta = time.time() + 60 * x["minutos"]
        self.permitidos[p["id"], i] = {"llave": x["llave"], "dueno": dueno, "hasta": hasta, "de": self.quien(e), "nombre": e["nombre"], "clave": x["clave"]}
        if dueno != p["id"]:
            self.p.por_nombre["clase"].decir(dueno, p["nombre"], f"Mi asistente de IA puede trabajar en tu escritorio «{e['nombre']}» hasta las {hora(hasta)}. Verás un aviso mientras lo hace.")
            self.avisar()
        return {"hasta": hasta}, {}

    def _pide_repartir(self, p, d):
        clase = self.p.por_nombre["clase"]
        t = clase.la_tarea(p, str(d.get("tarea", "")))
        if t["estado"] != "borrador":
            raise Problema("Esa tarea ya está repartida.", 409)
        x = self.contenido(t["id"])
        gente = x["para"]
        fs = [f["ruta"] for f in x["archivos"]]
        return dict(titulo=f"Repartir la tarea «{t['titulo']}» a {plural(len(gente))}", afecta=[g["nombre"] for g in gente], tarea=t["id"], contenido=x, hacer=self._haz_repartir,
                    consecuencia=f"Les llega un aviso y la carpeta «{t['carpeta']}»" + (f" con {', '.join(fs[:8])}{f' y {len(fs) - 8} más' if len(fs) > 8 else ''}" if fs else "") + "."
                    + (" Se recogen sus entregas" + (f" hasta el {time.strftime('%d/%m a las %H:%M', time.localtime(t['limite']))}." if t["limite"] else ".") if t["recoge"] else "") + (f" Instrucciones: {t['detalle']}" if t["detalle"] else ""))

    def contenido(self, tarea):
        """Todo lo que se va a repartir. Si cambia algo entre pedirlo y aprobarlo, no es lo que se ha aprobado."""
        return {"tarea": self.a.uno("SELECT * FROM tareas WHERE id=?", tarea), "archivos": self.a.todos("SELECT * FROM tarea_archivos WHERE tarea=? ORDER BY ruta, archivo", tarea),
                "para": self.a.todos("SELECT * FROM tarea_para WHERE tarea=? ORDER BY nombre, escritorio", tarea)}

    async def _haz_repartir(self, p, x, apunta):
        clase = self.p.por_nombre["clase"]
        t = clase.la_tarea(p, x["tarea"])
        if self.contenido(t["id"]) != x["contenido"]:
            raise Problema("La tarea ha cambiado desde que se pidió. No se ha repartido.", 409)
        apunta(clase.poner_en_reparto(t))
        clase.despachar()
        clase.cambio()
        return {"tarea": t["id"], "personas": len(x["afecta"])}, {}

    def _pide_clase(self, p, d):
        """Sin nombres, vale para quien ya está en el grupo. grupo: «categoría/grupo», o solo el nombre en la categoría propia."""
        grupo = str(d.get("grupo", ""))
        cat, barra, resto = grupo.partition("/")
        cat, grupo = (cat, resto) if barra and self.a.uno("SELECT 1 FROM categorias WHERE id=?", cat) else (p["categoria"], grupo)
        t = self.p.usable(p, d.get("plantilla"))
        if cat != p["categoria"] and p["rol"] != "admin":
            raise Problema("Ese grupo no es de tu categoría.", 403)
        grupo, nombres = texto(grupo, "el grupo", 30), d.get("nombres") or []
        self.s.validar_equipo(d.get("ram"), d.get("cpu"), d.get("red"))
        if p["rol"] == "docente" and grupo.casefold() in map(str.casefold, self.s.grupos_de(cat)) and not self.a.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", p["id"], grupo):
            raise Problema("Ese grupo ya existe y no es tuyo.", 403)
        donde, args = permisos.alcance(p)
        ya = {x["nombre"]: x for x in self.a.todos(f"SELECT p.id, p.nombre, p.activa FROM personas p WHERE p.rol='alumno' AND p.categoria=? AND p.grupo=? AND {donde} ORDER BY p.nombre", cat, grupo, *args)}
        if not isinstance(nombres, list) or len(nombres) > 40:
            raise Problema("Entre 1 y 40 nombres.")
        nombres = list(dict.fromkeys(texto(n, "cada nombre") for n in nombres)) or [n for n, x in ya.items() if x["activa"]]
        if not 1 <= len(nombres) <= 40:
            raise Problema("Ese grupo no tiene a nadie: escribe los nombres." if not nombres else "El grupo pasa de 40 personas: escribe los nombres por partes.")
        afecta, cuentas, nuevos = [], 0, 0
        for n in nombres:
            tiene = n in ya and self.a.uno("SELECT 1 FROM escritorios WHERE dueno=? AND plantilla=? AND estado NOT IN('papelera','desechando')", ya[n]["id"], t["id"])
            cuentas, nuevos = cuentas + (n not in ya), nuevos + (not tiene)
            afecta.append(f"{n}: " + ("ya lo tiene, no cambia" if tiene else "escritorio nuevo" if n in ya else "cuenta nueva y escritorio nuevo"))
        if not nuevos:
            raise Problema("No hace falta: todo el grupo tiene ya un escritorio de esa plantilla.", 409)
        gb = f"{d['ram'] / 1024:g}".replace(".", ",")
        return dict(titulo=f"Preparar «{grupo}» con «{t['nombre']}»: {plural(nuevos)}", afecta=afecta, hacer=self._haz_clase,
                    consecuencia=f"Cada uno con {gb} GB de memoria y {d['cpu']} procesador{'es' if d['cpu'] > 1 else ''}, {'con internet' if d['red'] == 'internet' else 'sin red'}{', y se inician ahora' if d.get('encender') is True else ''}."
                    + (f" Se crean {cuentas} cuentas: al aprobar verás aquí sus contraseñas. Tu asistente no las recibe." if cuentas else ""),
                    datos=dict(grupo=grupo, categoria=cat, nombres=nombres, plantilla=t["id"], ram=d["ram"], cpu=d["cpu"], red=d["red"], encender=d.get("encender") is True))

    async def _haz_clase(self, p, x, apunta):
        d = x["datos"]
        self.p.usable(p, d["plantilla"])
        lista, fallos = await self.s.preparar_clase(d["grupo"], d["nombres"], d["plantilla"], d["ram"], d["cpu"], d["red"], d["encender"], p, d)
        apunta(f"Prepara la clase «{d['grupo']}», {len(lista)} personas" + (f" y {len(fallos)} fallos" if fallos else ""))
        return {"grupo": f"{d['categoria']}/{d['grupo']}", "personas": len(lista), "cuentas_nuevas": sum(bool(y["clave"]) for y in lista), "fallos": fallos}, {"personas": lista, "fallos": fallos}

    # Lo que se ve en el portal
    def estado(self, persona, res):
        if not permisos.al_menos(persona, "docente") or persona.get("suplente") or persona.get("llave"):
            return
        self.limpiar()
        res["peticiones_ia"] = [self.publica(x) for x in self.peticiones.values() if x["persona"] == persona["id"] and x["estado"] in ("pendiente", "haciendo")]
        res["permisos_ia"] = [{"escritorio": i, **{k: x[k] for k in ("hasta", "de", "nombre", "clave")}} for (q, i), x in self.permitidos.items() if q == persona["id"]]
