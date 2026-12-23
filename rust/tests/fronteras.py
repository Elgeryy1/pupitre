"""Peticiones crudas en el borde: archivos y paso a HTTPS frente a Python, y lo que el proxy deja llegar detrás."""
import asyncio
import os
import resource
import sys
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from https_externo import certificados
from https_paso import paso_python, paso_rust
from solo_base import aiohttp, portales, rust, web
from vdi.tls import Tls


async def crudo(base, datos):
    u = urlsplit(base)
    lee, escribe = await asyncio.open_connection(u.hostname, u.port)
    escribe.write(datos)
    try:
        r = await asyncio.wait_for(lee.read(), 10)
    finally:
        escribe.close()
    cab, _, cuerpo = r.partition(b"\r\n\r\n")
    linea, *resto = cab.decode("latin1").split("\r\n")
    return int(linea.split()[1]), {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in resto)}, cuerpo


def peticion(metodo, destino, extra=""):
    return f"{metodo} {destino} HTTP/1.1\r\nHost: localhost\r\n{extra}Connection: close\r\n\r\n".encode()


async def archivos():
    casos = [("GET", "/web/app.js", f"Range: {r}\r\n", e) for r, e in (
        ("bytes=2-5", 206), ("Bytes=2-5", 206), ("bytes=-3", 206), ("bytes=0-" + "9" * 30, 206), ("bytes=-" + "9" * 30, 206),
        ("bytes=+2-5", 416), ("bytes=2-+5", 416), ("bytes=-+3", 416), ("bytes=5-3", 416), ("bytes=-", 416),
        ("bytes=" + "9" * 30 + "-", 416), ("bytes=0-1,3-4", 416), ("bytes=-0", 206))]
    casos += [("GET", p, "", 403) for p in ("/web", "/web/", "/web/partes", "/web/fuentes/")]
    casos += [(m, p, "Content-Length: 0\r\n", 405) for m in ("POST", "PUT", "DELETE", "OPTIONS")
              for p in ("/", "/consola", "/web/app.js", "/web/no-existe")]
    casos += [("GET", p, "", 404) for p in ("/web/%2e%2e/LEEME.md", "/web/..%2fLEEME.md", "/web/%2Fetc/passwd", "/web/app.js%00")]
    mal = []
    async with portales() as (_, python, datos, _):
        async with rust(datos) as base:
            for metodo, ruta, extra, estado in casos:
                res = []
                for url in (python, base):
                    codigo, cab, cuerpo = await crudo(url, peticion(metodo, ruta, extra))
                    claves = [k.lower() for k in (*web.CABECERAS, "Cache-Control", "Content-Range", "Allow")]
                    res.append((codigo, {k: cab.get(k) for k in claves}, cuerpo if codigo in (206, 403, 405) else b""))
                if res[0] != res[1] or res[0][0] != estado:
                    mal.append((metodo, ruta, extra.strip(), estado, *[(c, h["content-range"], h["allow"]) for c, h, _ in res]))
    assert not mal, "\n".join(map(str, mal))


async def paso():
    mal = []
    async with portales() as (_, _, datos, _):
        opciones, _ = certificados(datos / "externa")
        async with paso_rust(datos, **opciones) as (seguro, base):
            puerto = urlsplit(seguro).port
            async with paso_python(Tls(opciones["VDI_CERT"], opciones["VDI_CLAVE_CERT"]), puerto) as python:
                for destino, estado, a in (("*", 400, None), ("ajeno.test:80", 400, None),
                                           ("//ajeno.test/x", 307, f"https://localhost:{puerto}//ajeno.test/x"),
                                           ("http://ajeno.test/x", 307, f"https://localhost:{puerto}/x")):
                    res = [(c, h.get("location")) for c, h, _ in [await crudo(u, peticion("GET", destino)) for u in (python, base)]]
                    if res != [(estado, a)] * 2:
                        mal.append((destino, (estado, a), *res))
    assert not mal, "\n".join(map(str, mal))


@asynccontextmanager
async def delante(detras, limite=None, **entorno):
    """Rust delante de un Python de mentira: un socket que responde lo que diga «detras»."""
    servidor = await asyncio.start_server(detras, "127.0.0.1", 0)
    poner = limite and (lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (limite, limite)))
    proceso = await asyncio.create_subprocess_exec(sys.argv[1], stdout=asyncio.subprocess.PIPE, preexec_fn=poner, env={
        **os.environ, **entorno, "VDI_PUERTO": "0", "PUPITRE_PUERTO_PYTHON": str(servidor.sockets[0].getsockname()[1])})
    try:
        yield (await asyncio.wait_for(proceso.stdout.readline(), 10)).decode().strip().removeprefix("Pupitre en "), proceso
    finally:
        if proceso.returncode is None:
            proceso.terminate()
        await proceso.wait()
        servidor.close()


async def proxy():
    vistos = []

    async def detras(lee, escribe):
        dato = b""
        try:
            async with asyncio.timeout(.5):
                while t := await lee.read(65536):
                    dato += t
        except TimeoutError:
            pass
        vistos.append(dato)
        escribe.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: X-Salto\r\nX-Salto: 1\r\nKeep-Alive: timeout=5\r\n\r\nok")
        await escribe.drain()
        escribe.close()

    async with delante(detras) as (base, _):
        cola = "0\r\n\r\nGET /api/colada HTTP/1.1\r\nHost: localhost\r\n\r\n"
        for extra in (f"Content-Length: {len(cola)}\r\nTransfer-Encoding: chunked\r\n",
                      "Transfer-Encoding: chunked\r\nContent-Length: 4\r\n"):
            vistos.clear()
            codigo, cab, _ = await crudo(base, peticion("POST", "/api/a", extra) + cola.encode())
            assert codigo == 200 and "x-salto" not in cab and "keep-alive" not in cab, (codigo, cab)
            assert len(vistos) == 1 and b"colada" not in vistos[0] and b"content-length" not in vistos[0].lower(), vistos
        for extra in ("Transfer-Encoding: xchunked\r\nContent-Length: 4\r\n", "Transfer-Encoding: chunked\r\nTransfer-Encoding: identity\r\n",
                      "Transfer-Encoding : chunked\r\n", "Content-Length: +4\r\n", "Content-Length: 4\r\nContent-Length: 5\r\n",
                      "A: b\r\n c: d\r\n", "Host: otro.test\r\n", "Upgrade: h2c\r\n"):
            vistos.clear()
            codigo, *_ = await crudo(base, peticion("POST", "/api/a", extra) + cola.encode())
            assert codigo == 400 and not vistos, (extra, codigo, vistos)
        vistos.clear()
        await crudo(base, peticion("GET", "/api/a", "TE: trailers\r\nKeep-Alive: 1\r\nProxy-Authorization: x\r\nX-Real-IP: 192.0.2.1\r\n"
                                   "X-Forwarded-For: 192.0.2.1\r\nX-Forwarded-Server: x\r\nForwarded: for=192.0.2.1\r\n"))
        assert vistos == [b"GET /api/a HTTP/1.1\r\nhost: localhost\r\nx-forwarded-for: 127.0.0.1\r\nx-forwarded-proto: http\r\n\r\n"], vistos
    # Con un proxy declarado delante, la dirección y el cifrado son los que él dice, y solo por los saltos declarados.
    cadena = "X-Forwarded-For: 198.51.100.6, 203.0.113.9\r\nX-Forwarded-For: 10.1.2.3\r\nX-Forwarded-Proto: https\r\n"
    for redes, ip, esquema in (("127.0.0.1/32, 10.0.0.0/8", "203.0.113.9", "https"), ("127.0.0.0/8", "10.1.2.3", "https"),
                               ("192.0.2.0/24", "127.0.0.1", "http")):
        vistos.clear()
        async with delante(detras, VDI_PROXY=redes) as (base, _):
            await crudo(base, peticion("GET", "/api/a", cadena))
        assert f"x-forwarded-for: {ip}\r\nx-forwarded-proto: {esquema}\r\n".encode() in vistos[0], (redes, vistos)


async def mudo():
    """Python corta un WebSocket (sesión cerrada) y el navegador ni contesta ni cierra: no puede quedarse abierto."""
    async def detras(lee, escribe):
        await lee.readuntil(b"\r\n\r\n")
        escribe.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
        await escribe.drain()
        escribe.close()

    async with delante(detras) as (base, proceso):
        abiertos = lambda: len(os.listdir(f"/proc/{proceso.pid}/fd"))
        antes = abiertos()
        u = urlsplit(base)
        lee, escribe = await asyncio.open_connection(u.hostname, u.port)
        escribe.write(b"GET /api/x HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
        assert (await asyncio.wait_for(lee.read(), 10)).startswith(b"HTTP/1.1 101")
        for _ in range(200):
            if abiertos() <= antes:
                break
            await asyncio.sleep(.1)
        assert abiertos() <= antes, (antes, abiertos())
        escribe.close()


async def lleno():
    """Sin descriptores libres se espera, como hace asyncio: el portal no se muere."""
    async def detras(lee, escribe):
        escribe.close()

    async with delante(detras, limite=40) as (base, proceso):
        u = urlsplit(base)
        todas = [await asyncio.open_connection(u.hostname, u.port) for _ in range(80)]
        await asyncio.sleep(1)
        assert proceso.returncode is None, f"el portal ha terminado con {proceso.returncode}"
        for _, escribe in todas:
            escribe.close()
        codigo, *_ = await crudo(base, peticion("GET", "/web/icono.svg"))
        assert codigo == 200, codigo


async def tras_proxy():
    """Modo solo detrás de un proxy declarado: el freno cuenta por persona de verdad y la galleta sale Secure."""
    os.environ["VDI_PROXY"] = "127.0.0.1/32"
    clave = "Clave de prueba 1234"
    async with portales(preparar=lambda a: a.crear_persona("ana", "Ana", "A", "alumno", clave)) as (_, _, datos, _):
        async with rust(datos) as base, aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async def entrar(ip, c):
                async with cliente.post(base + "/api/entrar", json={"usuario": "ana", "clave": c},
                                        headers={"Origin": base, "X-Forwarded-For": ip, "X-Forwarded-Proto": "https"}) as r:
                    return r.status, r.headers.getall("Set-Cookie", [])
            fallos = [(await entrar("198.51.100.1", "mal"))[0] for _ in range(6)]
            assert fallos[-1] == 429, fallos
            estado, galletas = await entrar("198.51.100.2", clave)
            assert estado == 200, "otra persona paga los fallos de quien comparte proxy"
            assert galletas and all("Secure" in g for g in galletas), galletas


asyncio.run({"archivos": archivos, "paso": paso, "proxy": proxy, "mudo": mudo, "lleno": lleno, "tras_proxy": tras_proxy}[sys.argv[2]]())
