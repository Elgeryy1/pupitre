"""Escritorio remoto (RDP) dentro del navegador. El protocolo lo habla IronRDP en la página; aquí solo se le lleva hasta el puerto 3389 de su escritorio.

La página no puede abrir TLS por su cuenta, así que lo abre el portal y le da el certificado de la máquina (RDCleanPath, de Devolutions): con él, la página hace
la autenticación de red (NLA). La contraseña va de la página a la máquina: aquí ni se lee ni se guarda."""
import asyncio, contextlib, secrets, ssl, struct, time
from aiohttp import WSMsgType, web
from .almacen import Problema
from .web import CABECERAS, CAMBIA, PERSONA, WEB, Conexion, en_persona, log

VERSION, DURA = 3390, 60
NO_RESPONDE = 16386                 # del 16384 en adelante son para cada pasante
NO_CIFRA = "El escritorio remoto de esa máquina no cifra la conexión, y así no se abre. En Linux, pon security_layer=tls en /etc/xrdp/xrdp.ini, comprueba que xrdp puede leer su certificado y reinícialo."
# WebAssembly solo en esta página. «data:» porque IronRDP lleva su programa dentro del propio archivo.
CSP = CABECERAS["Content-Security-Policy"].replace("script-src 'self'", "script-src 'self' 'wasm-unsafe-eval'").replace("connect-src 'self'", "connect-src 'self' data:")


# RDCleanPath: un mensaje ASN.1 DER de ida y otro de vuelta
def der(marca, dato):
    n = len(dato)
    largo = bytes([n]) if n < 128 else (lambda b: bytes([0x80 | len(b)]) + b)(n.to_bytes((n.bit_length() + 7) // 8, "big"))
    return bytes([marca]) + largo + dato


def entero(n):
    return der(2, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def leer(d):
    """[(marca, dato)] de una lista de elementos DER seguidos."""
    res = []
    while d:
        if len(d) < 2 or d[0] & 31 == 31:
            raise ValueError
        n, i = d[1], 2
        if n & 0x80:
            k = n & 0x7f
            if not 1 <= k <= 3 or len(d) < 2 + k:
                raise ValueError
            n, i = int.from_bytes(d[2:2 + k], "big"), 2 + k
        if len(d) < i + n:
            raise ValueError
        res.append((d[0], d[i:i + n]))
        d = d[i + n:]
    return res


def peticion(d):
    """La petición de conexión (X.224) que quiere enviar la página y su billete. El destino que pida da igual: siempre es su escritorio."""
    try:
        (marca, dentro), = leer(d)
        campos = dict(leer(dentro))
        (m1, version), = leer(campos[0xA0])
        (m2, x224), = leer(campos[0xA6])
        (m3, billete), = leer(campos[0xA3])
    except (ValueError, KeyError):
        raise Problema("Petición no válida.")
    if (marca, m1, m2, m3) != (0x30, 2, 4, 12) or int.from_bytes(version, "big") != VERSION or not 11 <= len(x224) <= 1024 or x224[0] != 3 or struct.unpack(">H", x224[2:4])[0] != len(x224):
        raise Problema("Petición no válida.")
    return x224, billete.decode("ascii", "replace")


def negocia(x224):
    """Qué seguridad admite la página: es lo único de su petición que le llega a la máquina."""
    return x224[-8:] if len(x224) >= 19 and x224[-8] == 1 and x224[-6:-4] == b"\x08\0" else b""


def respuesta(x224, certificados):
    return der(0x30, der(0xA0, entero(VERSION)) + der(0xA6, der(4, x224)) + der(0xA7, der(0x30, b"".join(der(4, c) for c in certificados))) + der(0xA9, der(12, b"escritorio")))


def fallo(codigo):
    return der(0x30, der(0xA0, entero(VERSION)) + der(0xA1, der(0x30, der(0xA0, entero(codigo)))))


def cifrado():
    """El certificado de la máquina no lo firma nadie, y no hace falta: el camino hasta ella no sale de este equipo."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
    return c


def elegida(x224):
    """Seguridad que ha elegido la máquina: 0 sin TLS, 1 TLS, 2 NLA… o None si ha rechazado."""
    if len(x224) < 19:
        return 0
    return struct.unpack("<I", x224[15:19])[0] if x224[11] == 2 else None


class RdpWeb:
    """casa: la parte «entradas». Los permisos son los del escritorio remoto de la parte «visores»."""
    def __init__(self, casa, corte):
        self.casa, self.p, self.corte = casa, casa.p, corte
        self.billetes = {}

    # Un WebSocket no puede llevar la señal de la sesión (web.ficha_de): la comprueba la petición que da el billete, y sin él no se abre.
    def dar(self, persona, e):
        ahora = time.monotonic()
        self.billetes = {k: v for k, v in self.billetes.items() if v[2] > ahora}
        for k in [k for k, v in self.billetes.items() if v[0] == persona["id"]][:-4]:
            del self.billetes[k]
        billete = secrets.token_urlsafe(24)
        self.billetes[billete] = persona["id"], e["id"], ahora + DURA
        return billete

    def usar(self, billete, persona, e):
        """Vale una vez, para esa persona y ese escritorio. Uno ajeno no se gasta: solo lo gasta quien lo pidió."""
        v = self.billetes.get(billete)
        if not v or v[:2] != (persona["id"], e["id"]):
            return False
        del self.billetes[billete]
        return v[2] > time.monotonic()

    @property
    def visores(self):
        return self.p.por_nombre["visores"]

    def exigir(self, persona, e):
        if not (WEB / "ironrdp").is_dir():
            raise Problema("Falta instalar el escritorio remoto del navegador. Ejecuta instalar.sh en el servidor.", 409)
        self.visores.exigir(persona, e, "rdp")

    async def pagina(self, _):
        res = web.FileResponse(WEB / "rdp.html")
        res[CAMBIA] = {"Content-Security-Policy": CSP}
        return res

    async def comprobar(self, r):
        """¿Se puede abrir con escritorio remoto en el navegador? Devuelve el usuario guardado y si hay que pedir la contraseña antes de entrar (nla)."""
        e = self.p.suyo(r, "abrir")        # va por POST, pero no cambia nada: en un examen que lo permite se abre
        self.exigir(r[PERSONA], e)
        _, escribe, x224 = await self.visores.entrar_rdp(e, struct.pack("<BBHI", 1, 0, 8, 3))
        escribe.close()
        if not elegida(x224):
            raise Problema(NO_CIFRA, 409)
        return web.json_response({"nombre": e["nombre"], "persona": self.casa.a.uno("SELECT nombre FROM personas WHERE id=?", e["dueno"])["nombre"], "propio": e["dueno"] == r[PERSONA]["id"],
                                  "usuario": self.visores.propio(e)["rdp_usuario"], "windows": e["so"].startswith("win"), "nla": elegida(x224) != 1, "billete": self.dar(r[PERSONA], e)})

    async def canal(self, r):
        """Escritorio remoto en el navegador, por WebSocket (navegador)."""
        e, persona = self.p.suyo(r), r[PERSONA]
        self.exigir(persona, e)
        vale = self.visores.vale_sesion(r, e, "rdp")
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=4 * 2**20, compress=False)
        await ws.prepare(r)
        me = None
        try:
            m = await asyncio.wait_for(ws.receive(), 15)
            if m.type != WSMsgType.BINARY:
                return ws
            pide, billete = peticion(m.data)
            if not self.usar(billete, persona, e):
                raise Problema("billete que no vale")
            async with self.visores.paso_local(e, 3389) as puerto:
                try:
                    ml, me, x224 = await self.visores.saludar_rdp(puerto, negocia(pide))
                    if not elegida(x224):
                        raise Problema(NO_CIFRA)
                    await asyncio.wait_for(me.start_tls(cifrado()), 10)
                except (Problema, OSError, ssl.SSLError, TimeoutError) as err:
                    log.info("escritorio remoto en el navegador: %s", err)
                    await ws.send_bytes(fallo(NO_RESPONDE))
                    return ws
            await ws.send_bytes(respuesta(x224, [me.get_extra_info("ssl_object").getpeercert(True)]))

            async def ida():
                async for x in ws:
                    if x.type == WSMsgType.BINARY:
                        me.write(x.data)
                        await me.drain()

            async def vuelta():
                while d := await ml.read(65536):
                    await ws.send_bytes(d)
            c = Conexion(persona, e)
            c.anuncio, c.filtro = "Abre con escritorio remoto en el navegador «" + e["nombre"] + "» de", self.corte(c.propia, c.fin.set)
            with self.p.dentro(c):
                await self.visores.hasta_que_acabe(ida(), vuelta(), self.p.vigilar(c, vale))
        except (Problema, OSError, TimeoutError, asyncio.IncompleteReadError) as err:
            log.info("escritorio remoto en el navegador: %s", err)
        finally:
            if me:
                me.close()
            with contextlib.suppress(Exception):
                await ws.close()
        return ws
