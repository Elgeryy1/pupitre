"""Peticiones crudas en el borde: archivos y paso a HTTPS frente a Python, y lo que el proxy deja llegar detrás."""
import asyncio
import os
import sys
from urllib.parse import urlsplit

from https_externo import certificados
from https_paso import paso_python, paso_rust
from solo_base import portales, rust, web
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
        ("bytes=" + "9" * 30 + "-", 416), ("bytes=0-1,3-4", 416))]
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
                    res.append((codigo, {k: cab.get(k) for k in claves}, cuerpo if codigo in (206, 405) else b""))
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

    servidor = await asyncio.start_server(detras, "127.0.0.1", 0)
    proceso = await asyncio.create_subprocess_exec(sys.argv[1], stdout=asyncio.subprocess.PIPE, env={
        **os.environ, "VDI_PUERTO": "0", "PUPITRE_PUERTO_PYTHON": str(servidor.sockets[0].getsockname()[1])})
    try:
        base = (await asyncio.wait_for(proceso.stdout.readline(), 10)).decode().strip().removeprefix("Pupitre en ")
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
    finally:
        proceso.terminate()
        await proceso.wait()
        servidor.close()


asyncio.run({"archivos": archivos, "paso": paso, "proxy": proxy}[sys.argv[2]]())
