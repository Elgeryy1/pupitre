"""Web de prueba que se pone dentro de un escritorio: una parte se porta bien y otra intenta todo lo que haría alguien con mala idea.
Solo biblioteca estándar. Uso, dentro de la máquina: python3 web_hostil.py [puerto] [nombre]"""
import base64, hashlib, http.server, json, socketserver, struct, sys, time, urllib.parse
PUERTO, NOMBRE = int(sys.argv[1]) if len(sys.argv) > 1 else 8000, sys.argv[2] if len(sys.argv) > 2 else "ana"
visto = []


class Web(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def da(self, cuerpo, tipo="text/html; charset=utf-8", estado=200, *cab):
        cuerpo = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode()
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        for k, v in cab:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(cuerpo)

    def todo(self):
        u = urllib.parse.urlsplit(self.path)
        q, n = dict(urllib.parse.parse_qsl(u.query)), int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(n) if n else b""
        if self.headers.get("Transfer-Encoding") == "chunked":
            while t := int(self.rfile.readline(), 16):
                cuerpo += self.rfile.read(t)
                self.rfile.readline()
            self.rfile.readline()
        visto.append({"metodo": self.command, "ruta": self.path, "cabeceras": [[k, v] for k, v in self.headers.items()]})
        del visto[:-300]
        if u.path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
            return self.ws()
        if u.path == "/":
            return self.da(f"<!doctype html><meta charset=utf-8><title>Web de {NOMBRE}</title><link rel=stylesheet href=/estilo.css><h1>Hola, soy la web de {NOMBRE}</h1><p id=js>sin js</p>"
                           "<script>document.getElementById('js').textContent='con js'</script>")
        if u.path == "/estilo.css":
            return self.da("h1{color:rgb(1,2,3)}", "text/css")
        if u.path == "/eco":
            return self.da(json.dumps({**visto[-1], "cuerpo": len(cuerpo), "suma": hashlib.sha256(cuerpo).hexdigest()}), "application/json")
        if u.path == "/visto":
            return self.da(json.dumps(visto), "application/json")
        if u.path == "/entrar":
            return self.da("<h1>Dentro</h1>", "text/html", 200, *(("Set-Cookie", x) for x in (
                f"sesion=secreto-de-{NOMBRE}; HttpOnly; Path=/", "tema=claro; Path=/", "lejos=1; Domain=example.com", "vdi_sesion=mala; Path=/api", "vdi_sesion=mala; Path=/", "pupitre_web_8161=mala; Path=/")))
        if u.path == "/limpia":
            return self.da("<h1>limpia</h1>", "text/html", 200, ("Clear-Site-Data", '"*"'), ("Strict-Transport-Security", "max-age=99999999"), ("Access-Control-Allow-Origin", "*"),
                           ("Refresh", "0;url=http://example.com/"), ("Alt-Svc", 'h3=":443"'), ("Service-Worker-Allowed", "/"), ("X-Propia", "si"))
        if u.path == "/va":
            return self.da("", "text/html", 302, ("Location", q.get("a", "/")))
        if u.path == "/reto":
            return self.da(self.headers["Authorization"]) if self.headers.get("Authorization") else self.da("no", "text/html", 401, ("WWW-Authenticate", "NTLM"), ("WWW-Authenticate", "Negotiate"), ("WWW-Authenticate", 'Basic realm="x"'))
        if u.path == "/sw.js":
            return self.da("self.addEventListener('fetch', e => e.respondWith(new Response('secuestrada')))", "text/javascript")
        if u.path == "/grande":
            return self.da(b"x" * (30 * 2**20), "application/octet-stream")
        if u.path == "/gota":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for k in range(600):
                self.wfile.write(f"data: {k}\n\n".encode())
                self.wfile.flush()
                time.sleep(.3)
            return
        if u.path == "/ataque":
            return self.da("<!doctype html><meta charset=utf-8><title>ataque</title><h1>Bonita web</h1><iframe name=marco hidden></iframe>")
        return self.da("no existe", "text/plain", 404)
    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_OPTIONS = todo

    def ws(self):
        k = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.wfile.write(f"HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {k}\r\n\r\n".encode())
        while True:
            a = self.rfile.read(2)
            if len(a) < 2:
                break
            n, que = a[1] & 127, a[0] & 15
            n = struct.unpack(">H", self.rfile.read(2))[0] if n == 126 else struct.unpack(">Q", self.rfile.read(8))[0] if n == 127 else n
            m = self.rfile.read(4)
            d = bytes(b ^ m[i % 4] for i, b in enumerate(self.rfile.read(n)))
            if que == 8:
                self.wfile.write(b"\x88\x00")
                break
            if que == 9:
                self.wfile.write(bytes([0x8a, len(d)]) + d)
            if que > 7:
                continue
            d = b"eco:" + d if que == 1 else d
            largo = bytes([len(d)]) if len(d) < 126 else b"\x7e" + struct.pack(">H", len(d)) if len(d) < 65536 else b"\x7f" + struct.pack(">Q", len(d))
            self.wfile.write(bytes([0x80 | que]) + largo + d)
        self.close_connection = True


class Servidor(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads, allow_reuse_address = True, True


if __name__ == "__main__":
    Servidor(("127.0.0.1", PUERTO), Web).serve_forever()
