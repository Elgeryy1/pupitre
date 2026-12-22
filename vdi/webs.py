"""La web que sirve un escritorio, vista con la sesión del portal.

Esa web la escribe el alumnado: aquí se trata como hostil. Las galletas no distinguen puertos y otro puerto de la misma máquina es «el mismo sitio»,
así que un puerto aparte no basta. Lo que la aísla, y pruebas/real_entradas.py intenta romper en un navegador de verdad:
· Cada web tiene su puerto: otro origen, sin acceso a la página, al almacenamiento ni a las respuestas del portal.
· Se entra con un billete de un solo uso que se cambia por una galleta propia. La del portal no se acepta aquí.
· Hacia la máquina no va ninguna galleta que no sea suya, ni una clave de API del portal. Las HttpOnly de la web se quedan en el portal, no en el navegador.
· Hacia el navegador no pasan galletas con nombre del portal, ni cabeceras que afecten a la máquina entera (Clear-Site-Data, HSTS…), ni service workers.
· Una CSP propia impide a esa página llamar a otros puertos de esta máquina o a la red del centro sin cifrar.
· Se conecta siempre a «localhost» dentro de ese escritorio. Una redirección a otro sitio se enseña; el portal nunca la sigue."""
import asyncio, contextlib, hashlib, html, logging, pathlib, re, secrets, shutil, tempfile, time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit
import aiohttp
from aiohttp import WSMsgType, web
from multidict import CIMultiDict
from yarl import URL
from .almacen import Problema

log = logging.getLogger("vdi")
BILLETE, OLVIDO, A_LA_VEZ, GALLETAS = 30, 12 * 3600, 60, 60
AQUI = "/.pupitre/"
PROPIAS = re.compile(r"(vdi_|pupitre|__host-|__secure-)", re.I)
SALTO = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te", "trailer", "transfer-encoding", "upgrade"}
NO_IDA = SALTO | {"host", "cookie", "origin", "referer", "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "x-pupitre-sesion", "expect", "accept-encoding"}
NO_VUELTA = SALTO | {"set-cookie", "location", "refresh", "clear-site-data", "strict-transport-security", "public-key-pins", "public-key-pins-report-only", "alt-svc", "service-worker-allowed", "nel",
                     "report-to", "reporting-endpoints", "timing-allow-origin", "cache-control", "referrer-policy", "permissions-policy", "cross-origin-opener-policy", "cross-origin-embedder-policy",
                     "cross-origin-resource-policy", "origin-agent-cluster", "www-authenticate", "server", "date", "content-security-policy-report-only", "document-policy", "speculation-rules", "x-dns-prefetch-control",
                     "accept-ch", "critical-ch", "use-as-dictionary", "activate-storage-access", "set-login", "sourcemap-report"}
MUDAS = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=(), bluetooth=(), midi=(), display-capture=(), publickey-credentials-get=(), identity-credentials-get=(), otp-credentials=(), local-network-access=()"
LIMPIA = """(async () => {
  const listo = () => location.replace("/");
  setTimeout(listo, 3000);
  try { localStorage.clear(); sessionStorage.clear(); } catch { /* sin almacenamiento */ }
  try { for (const b of await indexedDB.databases()) indexedDB.deleteDatabase(b.name); } catch { /* nada que borrar */ }
  try { for (const c of await caches.keys()) await caches.delete(c); } catch { /* solo existe con HTTPS */ }
  try { for (const s of await navigator.serviceWorker.getRegistrations()) await s.unregister(); } catch { /* igual */ }
  listo();
})();"""


def politica(origen):
    """CSP que se añade a la que traiga la web; valen las dos a la vez. «https://*» es solo el puerto 443: bibliotecas de fuera, no otros puertos de aquí."""
    ws = origen.replace("http", "ws", 1)
    return (f"default-src 'self' https://* data: blob: 'unsafe-inline' 'unsafe-eval'; connect-src 'self' {ws} https://* wss://* data: blob:; object-src 'none'; "
            "base-uri 'self'; form-action 'self' https://*; frame-ancestors 'self'; worker-src 'self' blob:")


def pagina(titulo, texto, estado=200, mas="", guion=""):
    t = (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(titulo)}</title>'
         f'<link rel="stylesheet" href="{AQUI}estilo.css">{guion}</head><body><main><h1>{html.escape(titulo)}</h1><p>{html.escape(texto)}</p>{mas}</main></body></html>')
    return web.Response(text=t, status=estado, content_type="text/html", headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})


ESTILO = """:root{color-scheme:light dark}body{font:16px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;background:Canvas;color:CanvasText}
main{max-width:34rem;padding:2rem}h1{font-size:1.4rem;margin:0 0 .5rem}code{overflow-wrap:anywhere;display:block;padding:.75rem;border:1px solid GrayText;border-radius:6px;margin:1rem 0}"""


class Visita:
    """Una persona viendo una web. Muere con su sesión del portal; mientras tanto guarda las galletas de esa web."""
    def __init__(self, hueco, persona, vale):
        self.hueco, self.persona, self.vale, self.tarro = hueco, persona, vale, aiohttp.CookieJar(unsafe=True, quote_cookie=False)
        self.a_la_vista, self.usada, self.mirada, self.sigue, self.vivas, self.vigia = set(), time.monotonic(), 0, True, set(), None

    def permitida(self, cada=1):
        """¿Puede seguir? Se vuelve a preguntar como mucho una vez por segundo: una página pide cien cosas a la vez."""
        if self.sigue and time.monotonic() - self.mirada > cada:
            self.mirada, self.sigue = time.monotonic(), bool(self.vale())
        return self.sigue

    @contextlib.contextmanager
    def viva(self):
        """Apunta la petición en marcha: si se retira el permiso a media descarga o con un websocket abierto, se corta."""
        t = asyncio.current_task()
        self.vivas.add(t)
        self.usada = time.monotonic()
        if not self.vigia or self.vigia.done():
            self.vigia = asyncio.create_task(self._vigilar())
        try:
            yield
        finally:
            self.vivas.discard(t)
            self.usada = time.monotonic()

    async def _vigilar(self):
        while self.vivas:
            await asyncio.sleep(3)
            if not self.permitida():
                self.cortar()

    def cortar(self):
        self.sigue = False
        for t in self.vivas:
            t.cancel()

    # Galletas
    def guardar(self, url, cabeceras):
        """Apunta las que pone la web y devuelve las que deben llegar al navegador: solo las que su propio JavaScript podría leer."""
        res = []
        for c in cabeceras[:GALLETAS]:
            try:
                s = SimpleCookie(c[:4500])
            except CookieError:
                continue
            for n, m in s.items():
                if PROPIAS.match(n) or len(self.tarro) > 200:
                    continue
                m["domain"] = ""
                self.tarro.update_cookies({n: m}, url)
                if m["httponly"]:
                    self.a_la_vista.discard(n)
                    continue
                self.a_la_vista.add(n)
                m["samesite"], m["secure"] = "Lax", ""
                res.append(m.OutputString())
        return res

    def para(self, url, vienen, todas):
        """Cabecera Cookie hacia la máquina. «todas»: este nombre de servidor es solo para webs, así que no hay galletas de otros programas que proteger."""
        van = {n: m.value for n, m in self.tarro.filter_cookies(url).items() if n not in self.a_la_vista}
        for n, v in vienen:
            if not PROPIAS.match(n) and n not in van and (todas or n in self.a_la_vista):
                van[n] = v
        return "; ".join(f"{n}={v}" for n, v in van.items())


class Hueco:
    """Un puerto del portal, ocupado por un puerto de un escritorio."""
    def __init__(self, fuera, escritorio, dentro):
        self.fuera, self.escritorio, self.dentro, self.sena = fuera, escritorio, dentro, ""
        self.sitio, self.cliente, self.oyente, self.maquina, self.visitas, self.usado, self.cerrojo = None, None, None, None, {}, time.monotonic(), asyncio.Lock()


class Webs:
    """casa: la parte «entradas»."""
    def __init__(self, casa, donde, rango, nombre="", ctx=None):
        self.casa, self.donde, self.rango, self.nombre, self.ctx = casa, donde, rango, nombre, ctx
        self.huecos, self.billetes, self.corredor, self.carpeta = {}, {}, None, None

    async def abrir(self):
        self.carpeta = pathlib.Path(tempfile.mkdtemp(prefix="pupitre-"))
        self.corredor = web.ServerRunner(web.Server(self.atender, access_log=None), shutdown_timeout=2)
        await self.corredor.setup()

    async def cerrar(self):
        for h in list(self.huecos.values()):
            await self.soltar(h)
        self.billetes.clear()
        if self.corredor:
            await self.corredor.cleanup()
            self.corredor = None
        if self.carpeta:
            shutil.rmtree(self.carpeta, ignore_errors=True)

    # Puertos
    async def hueco(self, escritorio, dentro):
        """El mismo puerto para la misma web siempre que se pueda. Si no quedan, el que lleve más tiempo sin usarse y nadie esté mirando."""
        for h in self.huecos.values():
            if (h.escritorio, h.dentro) == (escritorio, dentro):
                return h
        antes, usados = self.casa.orden_puertos(escritorio, dentro)
        libres = sorted((p for p in self.rango if p not in self.huecos), key=lambda p: (p != antes, usados.get(p, 0)))
        for fuera in libres:
            h = Hueco(fuera, escritorio, dentro)
            h.sitio = web.TCPSite(self.corredor, self.donde, fuera, ssl_context=self.ctx)
            self.huecos[fuera] = h                  # antes de esperar nada, para que nadie coja el mismo
            try:
                await h.sitio.start()
            except OSError:                         # lo usa otro programa del servidor
                del self.huecos[fuera]
                continue
            h.sena = self.casa.apuntar_puerto(escritorio, dentro, fuera)
            return h
        viejo = min((h for h in self.huecos.values() if not any(v.vivas for v in h.visitas.values()) and time.monotonic() - h.usado > 600), key=lambda h: h.usado, default=None)
        if not viejo:
            raise Problema("Hay demasiadas webs abiertas a la vez. Vuelve a probar dentro de unos minutos.", 503)
        await self.soltar(viejo)
        return await self.hueco(escritorio, dentro)

    async def soltar(self, h):
        self.huecos.pop(h.fuera, None)
        for v in h.visitas.values():
            v.cortar()
        h.visitas.clear()
        await self._desconectar(h)
        if h.sitio:
            with contextlib.suppress(RuntimeError, OSError):
                await h.sitio.stop()

    async def _desconectar(self, h):
        if h.oyente:
            h.oyente.close()
        if h.cliente:
            await h.cliente.close()
        h.oyente = h.cliente = h.maquina = None

    def cortar(self, escritorio):
        """El escritorio se para, se borra o cambia de manos."""
        for h in list(self.huecos.values()):
            if h.escritorio == escritorio:
                for v in h.visitas.values():
                    v.cortar()
                h.visitas.clear()

    async def repasar(self):
        ahora = time.monotonic()
        for b in [b for b, x in self.billetes.items() if x[0] < ahora]:
            del self.billetes[b]
        for h in list(self.huecos.values()):
            for k, v in list(h.visitas.items()):
                if ahora - v.usada > OLVIDO or not v.vivas and not v.permitida():
                    del h.visitas[k]
            if not h.visitas and ahora - h.usado > 1800:
                await self.soltar(h)
            elif h.cliente and ahora - h.usado > 600 and not any(v.vivas for v in h.visitas.values()):
                await self._desconectar(h)

    def en_uso(self):
        return {h.escritorio for h in self.huecos.values() if any(v.vivas for v in h.visitas.values())}

    # Entrada
    def nombre_de(self, servidor, fuera):
        """Con qué nombre se sirve: el del portal, uno aparte o, con «*.», uno distinto para cada web."""
        return self.nombre.replace("*", f"web{fuera}") if self.nombre else servidor

    async def billete(self, servidor, escritorio, dentro, persona, vale):
        h = await self.hueco(escritorio, dentro)
        b = secrets.token_urlsafe(32)
        if len(self.billetes) > 5000:
            self.billetes.clear()
        self.billetes[hashlib.sha256(b.encode()).hexdigest()] = (time.monotonic() + BILLETE, h, persona, vale)
        h.usado = time.monotonic()
        return f"{'https' if self.ctx else 'http'}://{self.nombre_de(servidor, h.fuera)}:{h.fuera}{AQUI}entrar?billete={b}"

    def entrar(self, r, h):
        x = self.billetes.pop(hashlib.sha256(r.query.get("billete", "").encode()).hexdigest(), None)
        if not x or x[0] < time.monotonic() or x[1] is not h or not x[3]():
            return pagina("Este enlace ya no vale", "Vuelve a Pupitre y abre la web otra vez.", 403)
        nombre, puede = f"pupitre_web_{h.fuera}", {n: v for n, v in galletas(r)}
        v = h.visitas.get(puede.get(nombre, ""))
        if v and v.persona["id"] == x[2]["id"]:         # ya la tenía abierta: conserva las galletas de la web
            v.vale, v.sigue, v.mirada, ficha = x[3], True, 0, puede[nombre]
        else:
            ficha = secrets.token_urlsafe(32)
            h.visitas[ficha] = Visita(h, x[2], x[3])
        limpio = puede.get(f"pupitre_sena_{h.fuera}") == h.sena
        # Ese puerto pudo ser antes de otro escritorio: lo que su página dejara guardado en este navegador no es para esta.
        res = web.Response(status=303, headers={"Location": "/"}) if limpio else pagina("Abriendo…", "Un momento.", guion=f'<script src="{AQUI}limpia.js"></script>')
        for n, valor in ((nombre, ficha), (f"pupitre_sena_{h.fuera}", h.sena)):
            res.set_cookie(n, valor, httponly=True, samesite="Lax", path="/", secure=bool(self.ctx), max_age=OLVIDO)
        res.headers["Cache-Control"], res.headers["Referrer-Policy"] = "no-store", "no-referrer"
        return res

    async def atender(self, r):
        h = self.huecos.get(r.transport.get_extra_info("sockname")[1]) if r.transport else None
        try:
            if not h:
                return pagina("Aquí no hay nada", "Abre la web desde Pupitre.", 404)
            return await self._atender(r, h)
        except Problema as err:
            return pagina("No se puede ver esta web", str(err), err.codigo)
        except (ConnectionResetError, asyncio.CancelledError):
            raise
        except Exception:
            log.exception("web de %s", h and h.escritorio)
            return pagina("No se puede ver esta web", "Algo ha fallado. Vuelve a probar en un momento.", 500)

    async def _atender(self, r, h):
        crudo = r.raw_path
        if not crudo.startswith("/") or r.method in ("CONNECT", "TRACE"):
            raise Problema("Petición no válida.", 400)
        if r.path.startswith(AQUI):
            if r.method != "GET":
                raise Problema("Petición no válida.", 405)
            if r.path == AQUI + "entrar":
                return self.entrar(r, h)
            fijo = {"estilo.css": (ESTILO, "text/css"), "limpia.js": (LIMPIA, "text/javascript")}.get(r.path[len(AQUI):])
            if not fijo:
                raise Problema("Aquí no hay nada.", 404)
            return web.Response(text=fijo[0], content_type=fijo[1], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
        v = next((x for n, f in galletas(r) if n == f"pupitre_web_{h.fuera}" and (x := h.visitas.get(f))), None)
        if not v or not v.permitida():
            return pagina("Abre esta web desde Pupitre", "Para verla hace falta tu sesión. Entra en Pupitre y vuelve a abrirla.", 403)
        ws = r.headers.get("Upgrade", "").lower() == "websocket"
        origen = f"{'https' if self.ctx else 'http'}://{r.host}"
        if (o := r.headers.get("Origin")) and o != origen or not o and (ws or r.method not in ("GET", "HEAD", "OPTIONS")) and r.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise Problema("Esta petición viene de otra página.", 403)
        if r.headers.get("Sec-Fetch-Site") in ("same-site", "cross-site") and r.headers.get("Sec-Fetch-Mode") != "navigate":
            raise Problema("Esta petición viene de otra página.", 403)
        if r.headers.get("Service-Worker") or r.headers.get("Sec-Fetch-Dest") == "serviceworker":
            raise Problema("Aquí no se pueden usar service workers.", 403)
        if len(v.vivas) >= A_LA_VEZ:
            raise Problema("Demasiadas peticiones a la vez.", 429)
        h.usado = time.monotonic()
        self.casa.web_usada(h.escritorio, v.persona)
        with v.viva():
            try:
                await self.conectar(h)
                return await (self._ws if ws else self._pagina)(r, h, v, crudo, origen)
            except asyncio.CancelledError:
                if v.sigue:
                    raise
                if r.transport:                     # se ha retirado el permiso: se corta aquí, sin despedida
                    r.transport.abort()
                raise ConnectionResetError
            except (aiohttp.ClientError, OSError, TimeoutError) as err:
                if isinstance(err, ConnectionResetError):
                    raise
                raise Problema(f"En el puerto {h.dentro} de este escritorio no contesta ninguna web. Comprueba que el programa que la sirve está en marcha.", 502)

    async def conectar(self, h):
        """Cliente HTTP que solo sabe llegar a ese puerto de ese escritorio: habla por un zócalo local que asyncssh lleva hasta su «localhost»."""
        async with h.cerrojo:
            maquina = await self.casa.conexion(h.escritorio)
            if h.maquina is maquina and h.cliente:
                return
            await self._desconectar(h)
            ruta = self.carpeta / f"{h.fuera}-{secrets.token_hex(4)}"
            h.oyente = await maquina.forward_local_path_to_port(str(ruta), "localhost", h.dentro)
            h.cliente = aiohttp.ClientSession(connector=aiohttp.UnixConnector(str(ruta), limit=60), cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                                              timeout=aiohttp.ClientTimeout(total=None, connect=15), max_line_size=16384, max_field_size=16384)
            h.maquina = maquina

    def url(self, h, crudo):
        return URL(f"http://localhost{'' if h.dentro == 80 else f':{h.dentro}'}{crudo.split('#')[0]}", encoded=True)

    def ida(self, r, h, v, url):
        fuera = del_tramo(r.headers) | NO_IDA
        c = CIMultiDict((k, x) for k, x in r.headers.items() if k.lower() not in fuera and not k.lower().startswith(("sec-websocket", "cf-", "x-forwarded-")))
        if c.get("Authorization", "").lower().startswith("bearer pup_"):
            del c["Authorization"]
        c["Accept-Encoding"] = "gzip, deflate" if "gzip" in r.headers.get("Accept-Encoding", "") else "identity"
        aqui = str(url.origin())
        if r.headers.get("Origin"):
            c["Origin"] = aqui
        if ref := r.headers.get("Referer"):
            x = urlsplit(ref)
            if x.netloc == r.host:
                c["Referer"] = aqui + (x.path or "/") + (f"?{x.query}" if x.query else "")
        if g := v.para(url, galletas(r), bool(self.nombre)):
            c["Cookie"] = g
        return c

    async def _pagina(self, r, h, v, crudo, origen):
        url = self.url(h, crudo)
        c = self.ida(r, h, v, url)
        cuerpo = r.content if r.can_read_body else None
        async with h.cliente.request(r.method, url, headers=c, data=cuerpo, allow_redirects=False, skip_auto_headers=("User-Agent", "Accept", "Content-Type", "Accept-Encoding")) as x:
            fuera = del_tramo(x.headers) | NO_VUELTA
            cab = CIMultiDict((k, y) for k, y in x.headers.items() if k.lower() not in fuera and not k.lower().startswith(("access-control-", "sec-")))
            if x.status == 101 or x.status < 200:
                raise Problema("La web ha contestado algo que no se entiende.", 502)
            for reto in x.headers.getall("WWW-Authenticate", ()):       # nada de NTLM ni Kerberos: un navegador de un dominio los contesta solo
                if reto.split(" ")[0].lower() in ("basic", "digest", "bearer"):
                    cab.add("WWW-Authenticate", reto)
            if "Location" in x.headers and 300 <= x.status < 400:
                cerca, lejos = destino(x.headers["Location"], h.dentro)
                if lejos is not None:
                    enlace = f'<p><a rel="noreferrer noopener" href="{html.escape(lejos)}">Ir a esa dirección</a></p>' if re.match(r"https?://", lejos) else ""
                    res = pagina("Esta web te lleva a otro sitio", "La página quiere enviarte fuera del escritorio. Sigue solo si reconoces la dirección:", mas=f"<code>{html.escape(lejos[:500])}</code>{enlace}")
                    for g in v.guardar(url, x.headers.getall("Set-Cookie", [])):
                        res.headers.add("Set-Cookie", g)
                    return res
                cab["Location"] = cerca
            cab.add("Content-Security-Policy", politica(origen))
            cab.update({"Cache-Control": "no-store", "Referrer-Policy": "same-origin", "Permissions-Policy": MUDAS, "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin"})
            for g in v.guardar(url, x.headers.getall("Set-Cookie", [])):
                cab.add("Set-Cookie", g)
            res = web.StreamResponse(status=x.status, reason=re.sub(r"[^ -~]", "", x.reason or "")[:80], headers=cab)
            if "Content-Type" not in cab:
                res.content_type = "application/octet-stream"
            await res.prepare(r)
            if r.method != "HEAD" and x.status not in (204, 304):
                async for trozo in x.content.iter_any():
                    await res.write(trozo)
            await res.write_eof()
            return res

    async def _ws(self, r, h, v, crudo, origen):
        url = self.url(h, crudo)
        protocolos = [p.strip() for p in r.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
        async with h.cliente.ws_connect(url, protocols=protocolos, headers=self.ida(r, h, v, url), autoping=True, heartbeat=25, max_msg_size=4 * 2**20, compress=0) as otro:
            ws = web.WebSocketResponse(protocols=[otro.protocol] if otro.protocol else (), heartbeat=25, max_msg_size=4 * 2**20, compress=False)
            await ws.prepare(r)

            async def pasar(de, a):
                async for m in de:
                    if m.type == WSMsgType.TEXT:
                        await a.send_str(m.data)
                    elif m.type == WSMsgType.BINARY:
                        await a.send_bytes(m.data)
                codigo = de.close_code if de.close_code and (de.close_code in (1000, 1001, 1003, 1007, 1008, 1009, 1011) or 3000 <= de.close_code < 5000) else 1000
                await a.close(code=codigo)
            ts = [asyncio.create_task(pasar(ws, otro)), asyncio.create_task(pasar(otro, ws))]
            try:
                await asyncio.wait(ts, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in ts:
                    t.cancel()
                await asyncio.gather(*ts, return_exceptions=True)
            return ws


def del_tramo(cabeceras):
    """Las que una cabecera Connection declara propias de ese tramo."""
    return {x.strip().lower() for c in cabeceras.getall("Connection", ()) for x in c.split(",")}


def galletas(r):
    return [(n, v) for c in r.headers.getall("Cookie", ()) for x in c.split(";") for n, i, v in [x.strip().partition("=")] if i]


def destino(lugar, dentro):
    """(ruta de esta misma web, None) o (None, dirección de fuera). Se lee como la leería un navegador: «/\\sitio» también es otro servidor."""
    t = re.sub(r"[\x00-\x20\x7f]", "", lugar).replace("\\", "/")
    try:
        x = urlsplit(t)
        puerto = x.port or (443 if x.scheme == "https" else 80)
    except ValueError:
        return "/", None
    if not x.scheme and not x.netloc and not t.startswith("//"):
        return t, None
    if x.scheme in ("http", "") and x.hostname in ("localhost", "127.0.0.1", "::1") and (puerto == dentro or x.scheme == "" and not x.port):
        return "/" + (x.path or "/").lstrip("/") + (f"?{x.query}" if x.query else "") + (f"#{x.fragment}" if x.fragment else ""), None
    return None, t
