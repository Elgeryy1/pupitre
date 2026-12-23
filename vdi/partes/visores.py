"""Formas de abrir un escritorio: navegador con sonido, programa de escritorio (SPICE), escritorio remoto (RDP) y enlace directo.

Para otras partes: portal.por_nombre["visores"].crear_enlace(id_escritorio, quien, caduca) devuelve la ficha del enlace directo,
quitar_enlace(id) lo anula y direccion(ficha) da la ruta que se reparte, sin el servidor delante."""
import asyncio, contextlib, hashlib, json, os, pathlib, re, secrets, socket, struct, time
from urllib.parse import urlsplit
from xml.etree import ElementTree
from aiohttp import web
import libvirt, libvirt_qemu
from .. import spice, vnc
from ..almacen import Problema
from ..web import PERSONA, WEB, Conexion, cuerpo, log, solo
from . import Parte

VISORES = ("navegador", "programa", "rdp")
GENERAL = {"navegador": True, "programa": True, "rdp": True, "sonido": True, "usb": True, "enlaces": True, "rdp_certificado": 2}
PROPIO = {"navegador": True, "programa": True, "rdp": False, "pantallas": 1, "rdp_usuario": ""}
ESPERA, MAX_CANALES = 90, 24            # segundos para usar un archivo descargado; canales SPICE por sesión
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"
ElementTree.register_namespace("qemu", QEMU)


# Pantallas de la 2 en adelante. QEMU solo las enciende si lo pide un agente SPICE de verdad, y aquí ese canal es del portapapeles:
# se dan por conectadas desde dentro. Solo en los escritorios Linux de la plantilla. Argumentos: «ancho alto x y» de cada pantalla, o ceros.
MAS_PANTALLAS = r"""
x() { runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority xrandr "$@"; }
a="--output Virtual-1 --preferred --pos $3x$4"; n=2; shift 4
while [ $# -ge 4 ]; do
  s=$(ls -d /sys/class/drm/card*-Virtual-$n 2>/dev/null | head -1); o=Virtual-$n; n=$((n+1))
  [ -n "$s" ] || break
  if [ $1 = 0 ]; then
    if [ "$(cat $s/status)" = connected ]; then x --output $o --off; echo detect > $s/status; fi
  else
    if [ "$(cat $s/status)" != connected ]; then echo on > $s/status; sleep 0.5; fi
    m=pupitre-$1x$2; x --newmode $m $((($1+160)*($2+30)*60/1000000)) $1 $(($1+48)) $(($1+80)) $(($1+160)) $2 $(($2+3)) $(($2+8)) $(($2+30)) 2>/dev/null
    x --addmode $o $m; a="$a --output $o --mode $m --pos $3x$4"
  fi
  shift 4
done
# El gestor de pantallas de Xfce recoloca por su cuenta al ver una nueva: se repite cuando ya ha acabado.
x $a; sleep 2; x $a"""


class Cable:
    """RDP va cifrado de extremo a extremo y no se puede filtrar: quien deja de mandar se queda sin conexión."""
    x = y = 0
    def __init__(self):
        self.manda, self.cortar = True, None

    def mandar(self, si):
        self.manda = si
        if not si and self.cortar:
            self.cortar()
        return b""


class Paso:
    """Permiso de un archivo .vv o .rdp: poco tiempo para usarlo y, después, solo mientras dure su sesión."""
    def __init__(self, tipo, e, vale):
        self.tipo, self.e, self.vale, self.caduca = tipo, e, vale, time.monotonic() + ESPERA
        self.ip, self.escritores, self.vivo, self.medidas, self.midiendo = None, set(), False, None, None
        self.filtro = spice.Entradas() if tipo == "programa" else Cable()

    def cortar(self):
        for x in list(self.escritores):
            x.close()


class Modulo(Parte):
    esquema = """CREATE TABLE IF NOT EXISTS enlaces(escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE,
      huella TEXT UNIQUE NOT NULL, creado REAL NOT NULL, caduca REAL, quien INTEGER);"""
    columnas = {"escritorios": {"visores": "TEXT NOT NULL DEFAULT ''"}}
    cada = 30

    def __init__(self, portal):
        super().__init__(portal)
        self.puertos = {"programa": int(os.environ.get("VDI_PUERTO_SPICE") or 0), "rdp": int(os.environ.get("VDI_PUERTO_RDP") or 0)}
        self.pasos, self.oyendo, self.servidores, self.sueltas, self.nuevas = {}, {}, [], set(), {}

    def rutas(self):
        g, a = lambda f: solo("alumno", f), lambda f: solo("admin", f)
        return [web.get("/api/escritorios/{id}/sonido", g(self.sonido)), web.get("/api/visores/{id}", g(self.ver)), web.post("/api/visores/{id}", g(self.guardar)),
                web.post("/api/visores/{id}/programa", g(self.programa)), web.post("/api/visores/{id}/rdp", g(self.rdp)),
                web.post("/api/visores/{id}/enlace", g(self.enlace)), web.delete("/api/visores/{id}/enlace", g(self.enlace_quitar)),
                web.post("/api/ajustes/visores", a(self.ajustes)),
                web.post("/api/enlace/ver", self.libre_ver), web.post("/api/enlace/encender", self.libre_encender), web.post("/api/enlace/reiniciar", self.libre_reiniciar),
                web.get("/api/enlace/pantalla", self.libre_pantalla), web.get("/api/enlace/sonido", self.libre_sonido), web.get("/enlace", self.pagina)]

    # Qué permite cada escritorio y qué permite administración
    def general(self):
        return {**GENERAL, **(self.a.ajuste("visores") or {})}

    def propio(self, e):
        try:
            return {**PROPIO, **json.loads(e.get("visores") or "{}")}
        except ValueError:
            return dict(PROPIO)

    def permitidos(self, e, general=None):
        g, x = general or self.general(), self.propio(e)
        return [v for v in VISORES if g[v] and x[v] and (v == "navegador" or self.puertos[v])]

    def abre(self, e):
        """Los permitidos que además se pueden usar ahora mismo."""
        fuera = self.s.sin(e["id"])
        return [v for v in self.permitidos(e) if v not in fuera]

    def exigir(self, persona, e, visor):
        if visor not in self.permitidos(e):
            raise Problema("Este escritorio no se puede abrir de esa forma.", 403)
        if e["estado"] not in ("listo", "arrancando"):
            raise Problema("Inicia antes el escritorio.", 409)
        for x in self.p.partes:
            x.antes_de_ver(persona, e, visor)
        if not self.deja_teclear(persona, e):
            raise Problema("Tu docente ha parado la clase. Espera a que la reanude." if persona["id"] == e["dueno"] else
                           "Con un programa se entra controlando. Ábrelo antes en el navegador y pulsa «Controlar».", 409)

    def deja_teclear(self, persona, e):
        c = Conexion(persona, e)
        return all(x.manda(c) for x in self.p.partes)

    def antes_de_ver(self, persona, e, visor):
        # Quien da la clase puede mirar siempre; el límite es para quien usa el escritorio.
        if visor in VISORES and persona["id"] == e["dueno"] and visor not in self.permitidos(e):
            raise Problema("Este escritorio no se abre en el navegador. Usa otro visor.", 403)

    def estado(self, persona, res):
        g = self.general()
        suyos = {f["id"]: f for f in self.a.todos("SELECT id, visores FROM escritorios WHERE visores<>''")}
        enlaces = {f["escritorio"]: f["caduca"] for f in self.a.todos("SELECT escritorio, caduca FROM enlaces WHERE caduca IS NULL OR caduca>?", time.time())}
        for e in res["escritorios"]:
            fuera = self.s.sin(e["id"])
            e["visores"] = [v for v in self.permitidos(suyos.get(e["id"], {}), g) if v not in fuera]
            if g["enlaces"] and e["id"] in enlaces:
                e["enlace"] = {"caduca": enlaces[e["id"]]}
        res["visores"] = {**g, "puede_programa": bool(self.puertos["programa"]), "puede_rdp": bool(self.puertos["rdp"])}

    def al_crear(self, persona, e, datos):
        if datos.get("visores") is not None:
            self.a.hacer("UPDATE escritorios SET visores=? WHERE id=?", json.dumps(self.limpiar(datos["visores"])), e["id"])

    def al_borrar(self, e):
        self.quitar_enlace(e["id"])

    def limpiar(self, d):
        if not isinstance(d, dict) or not set(d) <= set(PROPIO):
            raise Problema("Revisa los visores.")
        x = {**PROPIO, **d}
        if any(type(x[v]) is not bool for v in VISORES) or type(x["pantallas"]) is not int or not 1 <= x["pantallas"] <= 4:
            raise Problema("Revisa los visores.")
        if not isinstance(x["rdp_usuario"], str) or not re.fullmatch(r"[\w.@\\ -]{0,64}", x["rdp_usuario"]):
            raise Problema("Revisa el usuario del escritorio remoto.")
        if not any(x[v] for v in VISORES):
            raise Problema("Deja al menos una forma de abrirlo.")
        return x

    def puede_cambiar(self, persona, e):
        return persona["rol"] != "alumno" or e["creador"] == persona["id"]

    async def ver(self, r):
        """Cómo se puede abrir un escritorio y si tiene enlace directo."""
        e, f = self.p.suyo(r), None
        if self.general()["enlaces"]:
            f = self.a.uno("SELECT creado, caduca FROM enlaces WHERE escritorio=? AND (caduca IS NULL OR caduca>?)", e["id"], time.time())
        return web.json_response({**self.propio(e), "permitidos": self.permitidos(e), "enlace": f, "puede_cambiar": self.puede_cambiar(r[PERSONA], e)})

    async def guardar(self, r):
        """Elige cómo se abre un escritorio: navegador, programa, rdp, pantallas, rdp_usuario."""
        e, x = self.p.suyo(r), self.limpiar(await cuerpo(r))
        if not self.puede_cambiar(r[PERSONA], e):
            raise Problema("Los visores de este escritorio los elige tu docente.", 403)
        self.a.hacer("UPDATE escritorios SET visores=? WHERE id=?", json.dumps(x), e["id"])
        self.p.anotar(r, f"Cambia los visores de «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True, "reiniciar": e["estado"] in ("listo", "arrancando") and self.propio(e) != x})

    async def ajustes(self, r):
        """Formas de abrir permitidas en todo el portal: navegador, programa, rdp, sonido, usb, enlaces, rdp_certificado."""
        d = await cuerpo(r)
        if not set(d) <= set(GENERAL) or any(type(v) is not type(GENERAL[k]) for k, v in d.items()) or d.get("rdp_certificado", 2) not in (0, 1, 2):
            raise Problema("Revisa los ajustes.")
        x = {**self.general(), **d}
        if not any(x[v] for v in VISORES):
            raise Problema("Deja al menos una forma de abrir los escritorios.")
        self.a.ajustar("visores", x)
        self.p.anotar(r, "Cambia los visores permitidos")
        return web.json_response({"ok": True})

    # Máquina virtual
    def dominio(self, e, raiz):
        g, x, dis, nuevo = self.general(), self.propio(e), raiz.find("devices"), ElementTree.SubElement
        vis, vnc = self.permitidos(e, g), dis.find("graphics[@type='vnc']")
        if g["sonido"] and vnc is not None and dis.find("sound") is None:
            # Solo salida: con entrada, el programa de escritorio mandaría el micrófono de quien mira a una máquina ajena.
            s = nuevo(dis, "sound", model="ich9")
            nuevo(s, "codec", type="output")
            nuevo(s, "audio", id="1")
            nuevo(vnc, "audio", id="1")
            nuevo(dis, "audio", id="1", type="spice" if "programa" in vis else "none")
        if "programa" in vis and dis.find("graphics[@type='spice']") is None:
            s = nuevo(dis, "graphics", type="spice")
            nuevo(s, "listen", type="none")
            nuevo(s, "image", compression="auto_glz")
            nuevo(s, "streaming", mode="filter")
            nuevo(s, "filetransfer", enable="no")
            for _ in range(2 if g["usb"] else 0):
                nuevo(dis, "redirdev", bus="usb", type="spicevmc")
            video = dis.find("video/model[@type='virtio']")
            if video is not None:
                video.set("heads", str(x["pantallas"]))
        if "rdp" in vis:
            tarjeta_cerrada(e, raiz)

    async def abrir_grafico(self, e, tipo):
        """Descriptor conectado a la pantalla de ese tipo, o Problema."""
        def f():
            d = self.m.dominio(e["uuid"])
            if d is None:
                raise Problema("El escritorio está apagado.", 409)
            tipos = [x.get("type") for x in ElementTree.fromstring(d.XMLDesc()).findall("devices/graphics")]
            if tipo not in tipos:
                raise Problema("Para el escritorio y vuelve a iniciarlo para poder abrirlo así.", 409)
            return d.openGraphicsFD(tipos.index(tipo), libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)
        return await asyncio.to_thread(f)

    # Permiso que se vuelve a comprobar durante toda la sesión
    def vale_sesion(self, r, e, visor):
        """Función que devuelve la persona mientras pueda seguir, o None."""
        def vale():
            p, x = self.p.persona_de(r), self.a.escritorio(e["id"])
            with contextlib.suppress(Problema):
                self.p.puede(p, x, "seguir") if p else None
                return p if p and (p["id"] != x["dueno"] or visor in self.abre(x)) else None
        return vale

    async def vigilar(self, vale):
        while vale():
            await asyncio.sleep(5)

    async def hasta_que_acabe(self, *cosas):
        ts = [asyncio.create_task(x) for x in cosas]
        try:
            await asyncio.wait(ts, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in ts:
                t.cancel()
            await asyncio.gather(*ts, return_exceptions=True)

    def mismo_origen(self, r):
        o = r.headers.get("Origin")
        if not o or urlsplit(o).netloc != r.host:
            raise Problema("Origen no permitido.", 403)

    # Sonido hacia el navegador
    async def sonido(self, r):
        """Sonido en directo, por WebSocket (navegador)."""
        self.mismo_origen(r)
        e = self.p.suyo(r, "seguir")
        for x in self.p.partes:
            x.antes_de_ver(r[PERSONA], e, "navegador")
        vale = self.vale_sesion(r, e, "navegador")

        def oye():      # en el escritorio de otra persona, solo con su pantalla abierta: así sabe que hay alguien
            p = "sonido" not in self.s.sin(e["id"]) and vale()
            return p and (p["id"] == e["dueno"] and not p["suplente"] or any(c.e["id"] == e["id"] and c.persona["id"] == p["id"] for c in self.p.abiertas))
        self.s.exige(e["id"], "sonido")
        if not oye():
            raise Problema("Abre antes la pantalla de este escritorio.", 409)
        return await self.dar_sonido(r, e, oye)

    async def dar_sonido(self, r, e, vale, protocolos=()):
        i = e["id"]
        if not self.general()["sonido"]:
            raise Problema("El sonido está desactivado en este portal.", 409)
        if self.oyendo.get(i, 0) >= 6:
            raise Problema("Hay demasiadas conexiones a este escritorio.", 429)
        self.oyendo[i] = self.oyendo.get(i, 0) + 1
        x, ws = None, web.WebSocketResponse(heartbeat=20, max_msg_size=1024, compress=False, protocols=protocolos)

        async def sale():
            callado = 0
            x.oir()
            async for que, dato in x.sucesos():
                if que != "sonido":
                    continue
                callado = 0 if dato.strip(b"\0") else callado + 1
                # Tras medio segundo de silencio se deja de enviar. Con la línea atascada lo viejo se tira: mejor un salto que un retraso.
                if callado < 50 and r.transport and r.transport.get_write_buffer_size() < 60000:
                    await ws.send_bytes(dato)

        async def entra():
            async for _ in ws:
                pass
        try:
            x = await vnc.Rfb.abrir(await self.abrir_grafico(e, "vnc"), vnc.SONIDO)
            await ws.prepare(r)
            await self.hasta_que_acabe(sale(), entra(), self.vigilar(vale))
        finally:
            self.oyendo[i] -= 1
            if x:
                x.cerrar()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws

    # Archivos para abrir desde un programa
    def nuevo_paso(self, tipo, r, e):
        ahora, persona = time.monotonic(), r[PERSONA]
        self.pasos = {k: v for k, v in self.pasos.items() if v.vivo or v.caduca > ahora}
        if len(self.pasos) > 2000:
            raise Problema("Hay demasiadas conexiones. Inténtalo en un momento.", 429)
        ficha = secrets.token_hex(24)
        self.pasos[ficha] = Paso(tipo, e, self.vale_sesion(r, e, tipo))
        if persona["id"] == e["dueno"]:
            self.a.hacer("UPDATE escritorios SET visto=? WHERE id=?", time.time(), e["id"])
        self.p.anotar(r, f"Abre con {'el programa de escritorio' if tipo == 'programa' else 'escritorio remoto'} «{e['nombre']}» de {self.p.dueno(e)}")
        return ficha

    def servidor(self, r):
        n = urlsplit("//" + r.host).hostname or ""
        if not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", n):
            raise Problema("No se reconoce la dirección del portal.")
        return f"[{n}]" if ":" in n else n

    async def programa(self, r):
        """Archivo .vv para abrirlo con un programa de escritorio. Vale 90 segundos."""
        e = self.p.suyo(r, "abrir")
        self.exigir(r[PERSONA], e, "programa")
        os.close(await self.abrir_grafico(e, "spice"))      # la máquina lo admite: mejor saberlo ahora que al abrir el archivo
        ficha = self.nuevo_paso("programa", r, e)
        lineas = ["[virt-viewer]", "type=spice", f"host=pupitre-{ficha}", "port=5900", f"proxy=http://{self.servidor(r)}:{self.puertos['programa']}", "password=pupitre", "delete-this-file=1",
                  f"title={' - '.join(filter(None, [limpio(e['nombre']), *(limpio(x.rotulo(e['id'])) for x in self.p.partes)]))}", f"enable-usbredir={int(self.general()['usb'] and 'usb' not in self.s.sin(e['id']))}", "enable-usb-autoshare=0", "toggle-fullscreen=shift+f11", "release-cursor=shift+f12", "secure-attention=ctrl+alt+end", ""]
        return web.json_response({"nombre": archivo(e["nombre"]) + ".vv", "tipo": "application/x-virt-viewer", "contenido": "\n".join(lineas)})

    async def rdp(self, r):
        """Archivo .rdp para abrirlo con escritorio remoto. Vale 90 segundos."""
        e = self.p.suyo(r, "abrir")
        self.exigir(r[PERSONA], e, "rdp")
        _, escribe, _ = await self.entrar_rdp(e, struct.pack("<BBHI", 1, 0, 8, 3))
        escribe.close()
        usuario, ficha = self.propio(e)["rdp_usuario"], self.nuevo_paso("rdp", r, e)
        lineas = [f"full address:s:{self.servidor(r)}:{self.puertos['rdp']}", f"loadbalanceinfo:s:Cookie: msts=pupitre-{ficha}", "prompt for credentials:i:1",
                  f"authentication level:i:{self.general()['rdp_certificado']}", "enablecredsspsupport:i:1", "screen mode id:i:1", "dynamic resolution:i:1", "smart sizing:i:1",
                  "redirectclipboard:i:1", "audiomode:i:0", "redirectdrives:i:0", "redirectprinters:i:0", "autoreconnection enabled:i:1"]
        if usuario:
            lineas.append(f"username:s:{usuario}")
        return web.json_response({"nombre": archivo(e["nombre"]) + ".rdp", "tipo": "application/x-rdp", "contenido": "\r\n".join(lineas) + "\r\n"})

    def paso(self, m, tipo, escribe):
        """El primero que llega con la ficha se la queda; después solo vale desde esa dirección y mientras dure la sesión."""
        x, ip = m and self.pasos.get(m[1].decode()), escribe.get_extra_info("peername")[0]
        if (not x or x.tipo != tipo or x.ip not in (None, ip) or not x.vivo and time.monotonic() > x.caduca
                or len(x.escritores) >= MAX_CANALES or not x.vale()):
            return None
        x.ip = ip
        self.nuevas.pop(asyncio.current_task(), None)
        return x

    async def atender(self, x, escribe, principal, f):
        """El canal principal mantiene viva la sesión. Al acabar, o al perderse el permiso, se cortan todos."""
        x.escritores.add(escribe)
        try:
            if not principal:
                return await f()
            persona = x.vale()
            if not persona:
                return
            c = Conexion(persona, x.e, filtro=x.filtro)
            if x.tipo == "rdp":
                x.filtro.cortar = c.fin.set
            with self.p.dentro(c):
                x.vivo = True
                try:
                    await self.hasta_que_acabe(f(), self.p.vigilar(c, x.vale))
                finally:
                    x.vivo = False
                    x.cortar()
        finally:
            x.escritores.discard(escribe)

    async def servir(self, f, lee, escribe):
        t, ip = asyncio.current_task(), escribe.get_extra_info("peername", ("",))[0]
        # Quien aún no ha enseñado su ficha tiene un cupo aparte: sin cuenta no se puede dejar sin sitio a los demás.
        if len(self.sueltas) >= 600 or len(self.nuevas) >= 200 or list(self.nuevas.values()).count(ip) >= 30:
            return escribe.close()
        self.sueltas.add(t)
        self.nuevas[t] = ip
        try:
            await f(lee, escribe)
        except (Problema, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, struct.error, libvirt.libvirtError) as err:
            log.info("conexión de un visor: %r", err)
        except Exception:
            log.exception("conexión de un visor")
        finally:
            self.sueltas.discard(t)
            self.nuevas.pop(t, None)
            escribe.close()

    async def canal_spice(self, lee, escribe):
        cabeza = await asyncio.wait_for(lee.readuntil(b"\r\n\r\n"), 10)
        x = self.paso(re.match(rb"CONNECT pupitre-([0-9a-f]{48}):\d+ HTTP/1\.[01]\r\n", cabeza), "programa", escribe)
        if not x:
            escribe.write(b"HTTP/1.0 403 Forbidden\r\n\r\n")
            return await escribe.drain()
        escribe.write(b"HTTP/1.0 200 OK\r\n\r\n")
        saludo = await asyncio.wait_for(spice.enlace(lee), 10)
        principal = spice.canal(saludo[1]) == spice.PRINCIPAL
        if principal and time.monotonic() > x.caduca or not principal and not x.vivo:
            return                                  # la sesión empieza por el canal principal, y solo una vez
        if principal:
            x.caduca = 0
        entradas = x.filtro if spice.canal(saludo[1]) == spice.ENTRADAS else None
        if entradas and entradas.me:
            return
        usb, fuera = spice.canal(saludo[1]) == spice.USB, self.s.sin(x.e["id"])
        if usb and "usb" in fuera or spice.canal(saludo[1]) in (spice.SONIDO, spice.MICRO) and "sonido" in fuera:
            return
        if usb and not x.filtro.manda:
            return                                  # un teclado USB redirigido también teclea
        ml, me = await asyncio.open_connection(sock=socket.socket(fileno=await self.abrir_grafico(x.e, "spice")))

        async def abrir_vnc():
            return await vnc.Rfb.abrir(await self.abrir_grafico(x.e, "vnc"), vnc.PORTAPAPELES, vnc.TAMANO)
        varias = principal and self.propio(self.a.escritorio(x.e["id"]))["pantallas"] > 1
        x.escritores.add(me)
        if usb:
            x.filtro.usb.add(me)
        try:
            await self.atender(x, escribe, principal, lambda: spice.unir((lee, escribe), (ml, me), saludo, spice.Agente(abrir_vnc, varias and (lambda pide: self.medir_mas(x, pide)), lambda: "portapapeles" not in self.s.sin(x.e["id"])) if principal else None, entradas))
        finally:
            x.escritores.discard(me)
            x.filtro.usb.discard(me)
            me.close()
            if varias:
                self.medir_mas(x, [])               # el navegador solo enseña la primera: que no queden ventanas en las otras

    def medir_mas(self, x, pide):
        """Ajusta las pantallas adicionales. Al mover ventanas llegan muchas órdenes seguidas: solo cuenta la última."""
        x.medidas = [v for w in range(4) for v in ((pide[w][0] & ~7, *pide[w][1:]) if w < len(pide) and pide[w] else (0, 0, 0, 0))]

        async def aplicar():
            while x.medidas is not None:
                v, x.medidas = x.medidas, None
                await asyncio.sleep(0.4)
                if x.medidas is None:
                    with contextlib.suppress(libvirt.libvirtError, KeyError, ValueError):       # sin agente dentro, se queda como está
                        await asyncio.to_thread(self.m.orden, x.e["uuid"], "/bin/sh", ["-c", MAS_PANTALLAS, "sh", *(str(max(0, n)) for n in v)], 10)
        if not x.midiendo or x.midiendo.done():
            x.midiendo = asyncio.create_task(aplicar())

    async def canal_rdp(self, lee, escribe):
        cab = await asyncio.wait_for(lee.readexactly(4), 10)
        largo = struct.unpack(">BxH", cab)[1]
        if cab[0] != 3 or not 11 <= largo <= 1024:
            return
        d = await asyncio.wait_for(lee.readexactly(largo - 4), 10)
        x = self.paso(re.search(rb"pupitre-([0-9a-f]{48})", d), "rdp", escribe)
        if not x:
            return
        # Tras la ficha va qué seguridad admite el programa. Al escritorio solo le llega eso.
        ml, me, respuesta = await self.entrar_rdp(x.e, d[7:].partition(b"\r\n")[2])
        x.escritores.add(me)
        escribe.write(respuesta)
        try:
            await self.atender(x, escribe, not x.vivo, lambda: self.hasta_que_acabe(spice.copiar(lee, me), spice.copiar(ml, escribe)))
        finally:
            x.caduca = time.monotonic() + ESPERA    # los programas de RDP cortan y vuelven a entrar al pedir la contraseña
            x.escritores.discard(me)
            me.close()

    @contextlib.asynccontextmanager
    async def paso_local(self, e, dentro):
        """Mientras dure, un puerto de 127.0.0.1 lleva a ese puerto del escritorio. Hay que esperar a que conteste antes de cerrarlo."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            puerto = s.getsockname()[1]

        def orden(que):
            d = self.m.dominio(e["uuid"])
            if d is None:
                raise Problema("El escritorio está apagado.", 409)
            return libvirt_qemu.qemuMonitorCommand(d, que, libvirt_qemu.VIR_DOMAIN_QEMU_MONITOR_COMMAND_HMP).strip()
        if await asyncio.to_thread(orden, f"hostfwd_add rdp tcp:127.0.0.1:{puerto}-:{dentro}"):
            raise Problema("Para el escritorio y vuelve a iniciarlo para poder abrirlo así.", 409)
        try:
            yield puerto
        finally:
            await asyncio.to_thread(orden, f"hostfwd_remove rdp tcp:127.0.0.1:{puerto}")

    async def entrar_rdp(self, e, pide):
        """Saluda al 3389 del escritorio. Devuelve la conexión y la primera respuesta."""
        async with self.paso_local(e, 3389) as puerto:
            return await self.saludar_rdp(puerto, pide)

    async def saludar_rdp(self, puerto, pide):
        escribe = None
        try:
            lee, escribe = await asyncio.open_connection("127.0.0.1", puerto)
            escribe.write(struct.pack(">BBHBBHHB", 3, 0, 11 + len(pide), 6 + len(pide), 0xE0, 0, 0, 0) + pide)
            cab = await asyncio.wait_for(lee.readexactly(4), 6)
            largo = struct.unpack(">BxH", cab)[1]
            if cab[0] != 3 or not 7 <= largo <= 1024:
                raise ConnectionError
            return lee, escribe, cab + await asyncio.wait_for(lee.readexactly(largo - 4), 6)
        except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            if escribe:
                escribe.close()
            raise Problema("El escritorio remoto no responde. Actívalo dentro del escritorio: en Windows, «Escritorio remoto»; en Linux, el paquete xrdp.", 409)

    async def abrir(self):
        donde = os.environ.get("VDI_ESCUCHA", "127.0.0.1")
        for tipo, f in (("programa", self.canal_spice), ("rdp", self.canal_rdp)):
            if self.puertos[tipo]:
                try:
                    s = await asyncio.start_server(lambda l, e, f=f: self.servir(f, l, e), donde, self.puertos[tipo], limit=2**16)
                    for x in s.sockets:
                        con_vida(x)         # lo heredan las conexiones que acepta
                    self.servidores.append(s)
                except OSError as err:
                    log.error("no se puede usar el puerto %s (%s): %s", self.puertos[tipo], tipo, err)
                    self.puertos[tipo] = 0

    async def cerrar(self):
        for s in self.servidores:
            s.close()
        for t in list(self.sueltas):
            t.cancel()
        await asyncio.gather(*self.sueltas, return_exceptions=True)

    async def tarea(self):
        self.a.hacer("DELETE FROM enlaces WHERE caduca<?", time.time())

    # Enlace directo
    def al_cambiar_dueno(self, e, nuevo):
        self.quitar_enlace(e["id"])

    def enlace_directo(self, persona, e, dias=None):
        """Dirección nueva para ese escritorio; la que tuviera deja de valer."""
        if dias is not None and (type(dias) is not int or not 1 <= dias <= 365):
            raise Problema("Revisa cuántos días vale el enlace.")
        return self.direccion(self.crear_enlace(e["id"], persona["id"], dias and time.time() + dias * 86400))

    def crear_enlace(self, i, quien=None, caduca=None):
        """Activa o regenera el enlace de un escritorio y devuelve su ficha, que no se vuelve a poder leer. caduca: hora Unix o None."""
        if not self.general()["enlaces"]:
            raise Problema("Los enlaces directos están desactivados en este portal.", 403)
        ficha = secrets.token_urlsafe(32)
        self.a.hacer("INSERT OR REPLACE INTO enlaces VALUES(?,?,?,?,?)", i, huella(ficha), time.time(), caduca, quien)
        return ficha

    def quitar_enlace(self, i):
        self.a.hacer("DELETE FROM enlaces WHERE escritorio=?", i)

    @staticmethod
    def direccion(ficha):
        return "/enlace#" + ficha       # tras la almohadilla: no sale del navegador ni queda en registros

    async def enlace(self, r):
        """Crea un enlace directo y anula el anterior: dias (sin él, no caduca)."""
        e, d = self.p.suyo(r), await cuerpo(r)
        if not self.puede_cambiar(r[PERSONA], e):
            raise Problema("Este escritorio te lo ha dado tu docente: el enlace lo crea su cuenta.", 403)
        ruta = self.enlace_directo(r[PERSONA], e, d.get("dias"))
        self.p.anotar(r, f"Crea un enlace directo a «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ruta": ruta}, status=201)

    async def enlace_quitar(self, r):
        """Quita el enlace directo."""
        e = self.p.suyo(r)
        self.quitar_enlace(e["id"])
        self.p.anotar(r, f"Quita el enlace directo a «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True})

    def de_enlace(self, ficha, que="enlace"):
        """(escritorio, su dueño). Quien llega con un enlace puede lo mismo que el dueño, y nada cuando el dueño no podría."""
        n = isinstance(ficha, str) and len(ficha) < 100 and self.general()["enlaces"] and self.a.uno(
            "SELECT e.dueno, e.id, n.quien FROM enlaces n JOIN escritorios e ON e.id=n.escritorio JOIN personas p ON p.id=e.dueno "
            "WHERE n.huella=? AND (n.caduca IS NULL OR n.caduca>?) AND p.activa=1", huella(ficha), time.time())
        if n:
            e, p = self.a.escritorio(n["id"]), {**self.a.uno("SELECT * FROM personas WHERE id=?", n["dueno"]), "suplente": None}
            if por := self.p.bloqueo(p):
                raise Problema(por, 503)
            autor = p if n["quien"] in (None, p["id"]) else self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", n["quien"])
            try:                                        # oculto por su docente, en la papelera, o quien creó el enlace ya no llega a él
                self.p.puede(p, e, que)
                if autor:
                    self.p.puede(autor, e)
                    return e, p
            except Problema as err:
                if err.codigo == 409:                   # es suyo, pero no ahora
                    raise
        raise Problema("Este enlace ya no sirve. Pide otro a quien te lo dio.", 404)

    async def pagina(self, _):
        return web.FileResponse(pathlib.Path(WEB) / "consola.html")

    async def libre_ver(self, r):
        """Lo que se puede saber con un enlace directo: ficha (navegador)."""
        e, p = self.de_enlace((await cuerpo(r)).get("ficha"))
        return web.json_response({**{k: e[k] for k in ("nombre", "estado", "aviso")}, "mirando": self.s.mirando.get(e["id"], 0),
                                  "sonido": self.general()["sonido"] and "sonido" not in self.s.sin(e["id"]), "parada": not self.deja_teclear(p, e), "visores": [v for v in self.abre(e) if v == "navegador"]})

    async def libre_encender(self, r):
        e, p = self.de_enlace((await cuerpo(r)).get("ficha"))
        self.p.puede(p, e, "encender")
        self.s.encender(e["id"])
        self.a.anotar("enlace directo", f"Inicia «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True})

    async def libre_reiniciar(self, r):
        """Como el botón de reinicio de un equipo: vale aunque el sistema de dentro no responda."""
        e, p = self.de_enlace((await cuerpo(r)).get("ficha"))
        if not self.deja_teclear(p, e):
            raise Problema("El docente ha parado la clase. Espera a que la reanude.", 409)
        if self.s.libre(e["id"], False)["estado"] not in ("listo", "arrancando"):
            raise Problema("El escritorio no está encendido.", 409)

        def corte():
            d = self.m.dominio(e["uuid"])
            if d:
                d.reset(0)
        self.s.marcar(e["id"], "arrancando")
        self.s.lanzar(e["id"], asyncio.to_thread(corte))
        self.a.anotar("enlace directo", f"Fuerza el reinicio de «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"ok": True})

    def ficha_ws(self, r):
        """La ficha viaja como subprotocolo del WebSocket: fuera de la dirección y de los registros."""
        self.mismo_origen(r)
        ficha = next((x.strip()[6:] for x in r.headers.get("Sec-WebSocket-Protocol", "").split(",") if x.strip().startswith("ficha.")), "")
        e, p = self.de_enlace(ficha)
        if "navegador" not in self.abre(e):
            raise Problema("Este escritorio no se puede abrir en el navegador.", 403)

        def vale():
            with contextlib.suppress(Problema):
                x, p = self.de_enlace(ficha, "seguir")
                return p if x["id"] == e["id"] and "navegador" in self.abre(x) and "enlace" not in self.s.sin(x["id"]) else None
        return e, p, vale

    async def libre_sonido(self, r):
        e, _, vale = self.ficha_ws(r)
        self.s.exige(e["id"], "sonido")
        return await self.dar_sonido(r, e, lambda: "sonido" not in self.s.sin(e["id"]) and vale(), ("binary",))

    async def libre_pantalla(self, r):
        e, p, vale = self.ficha_ws(r)
        return await self.p.puente(r, e, p, vale, ("binary",), enlace=True)


def tarjeta_cerrada(e, raiz):
    """Segunda tarjeta, en modo usuario y cerrada (restrict): no lleva a ningún sitio. Solo sirve para que el portal entre a un puerto
    del escritorio cuando hace falta, así que ni la red de escritorios ni su filtro cambian. La usan RDP y la parte «entradas»."""
    o = raiz.find(f"{{{QEMU}}}commandline")
    if o is None:
        o = ElementTree.SubElement(raiz, f"{{{QEMU}}}commandline")
    if any("id=rdp," in x.get("value", "") for x in o):
        return
    for v in ("-netdev", "user,id=rdp,restrict=on,ipv6=off", "-device", f"e1000e,netdev=rdp,id=rdp0,mac={mac_rdp(e['uuid'])},bus=pcie.0,addr=0x10"):
        ElementTree.SubElement(o, f"{{{QEMU}}}arg", value=v)


def huella(ficha):
    return hashlib.sha256(ficha.encode()).hexdigest()


def con_vida(s):
    """Un portátil que se duerme o pierde la wifi no se despide. A los dos minutos sin señal se da por ido, esté callado o con datos por recoger."""
    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for que, n in ((socket.TCP_KEEPIDLE, 60), (socket.TCP_KEEPINTVL, 15), (socket.TCP_KEEPCNT, 4), (socket.TCP_USER_TIMEOUT, 120_000)):
        s.setsockopt(socket.IPPROTO_TCP, que, n)


def mac_rdp(identidad):
    # Otro prefijo que la tarjeta normal (52:54): así «listo» sabe que esta no cuenta como red.
    h = identidad.replace("-", "")
    return "52:55:00:" + ":".join(h[i:i + 2] for i in (0, 2, 4))


def limpio(t):
    return "".join(c for c in t if c.isprintable())[:60]


def archivo(t):
    return re.sub(r"[^\w -]", "", t).strip()[:40] or "escritorio"
