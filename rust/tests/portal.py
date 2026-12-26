"""Prueba de extremo a extremo con el portal original y el motor de sus unitarias."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
import os
from pathlib import Path
import sys
import tempfile

for k in list(os.environ):
    if k.startswith(("VDI_", "PUPITRE_")):
        del os.environ[k]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from yarl import URL
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arranque import conectar
nativo = conectar(Path(sys.argv[1]).parent/"examples/libconsolas.so")
from pruebas.test_portal import Falso
from vdi import web as portal


async def eco(r):
    ws = web.WebSocketResponse(protocols=("binary",), max_msg_size=200000)
    await ws.prepare(r)
    async for msg in ws:
        if msg.type == aiohttp.WSMsgType.BINARY:
            await ws.send_bytes(msg.data)
        elif msg.type == aiohttp.WSMsgType.TEXT:
            await ws.send_str(msg.data)
    return ws


async def cabeceras(r):
    res = web.json_response([r.app[portal.PORTAL].direccion(r), r.host, r.headers.get("Origin"),
                             portal.segura(r), r.headers.get("Forwarded"), r.headers.get("X-Real-IP"),
                             r.headers.getall("Cookie"), r.raw_path])
    res.headers.add("Set-Cookie", "una=1; HttpOnly; Path=/")
    res.headers.add("Set-Cookie", "dos=2; SameSite=Strict; Path=/api/")
    res[portal.CAMBIA] = {"Content-Security-Policy": "default-src 'none'", "X-Frame-Options": None}
    return res


async def probar(datos):
    app = portal.montar(datos, Falso(), proxys=portal.proxys("127.0.0.1/32"))
    recibido = asyncio.Event()
    empieza = asyncio.Event()

    async def grande(r):
        res = web.StreamResponse(headers={"Content-Disposition": "attachment; filename=prueba"})
        await res.prepare(r)
        await res.write(b"inicio")
        await asyncio.wait_for(recibido.wait(), 10)
        for _ in range(256):
            await res.write(b"x" * 65536)
        return res

    async def subir(r):
        assert await r.content.readexactly(3) == b"uno"
        empieza.set()
        return web.Response(body=await r.content.read())

    app.add_routes([web.get("/api/eco", eco), web.get("/api/cabeceras", cabeceras),
                    web.get("/api/grande", grande), web.put("/api/subir", subir)])
    async def respuesta_python(r, res):
        res.headers["X-Prueba-Python"] = "1"

    app.on_response_prepare.append(respuesta_python)
    srv = TestServer(app, host="127.0.0.1")
    await srv.start_server()
    puerto = srv.port
    proceso = await asyncio.create_subprocess_exec(sys.argv[1], stdout=asyncio.subprocess.PIPE,
        env={**os.environ, "VDI_PUERTO": "0", "PUPITRE_PUERTO_PYTHON": str(puerto), "VDI_DATOS": str(datos)})
    try:
        base = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip().removeprefix("Pupitre en ")
        assert base.startswith("http://127.0.0.1:")
        origen = {"Origin": base}
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as c:
            for camino in ("/", "/consola", "/web/app.js", "/web/estilo.css", "/web/partes/moodle.js"):
                r = await c.get(base + camino)
                directo = await c.get(srv.make_url(camino))
                assert r.status == directo.status == 200
                assert await r.read() == await directo.read()
                for k in (*portal.CABECERAS, "Content-Type", "Content-Length", "Cache-Control", "ETag", "Last-Modified"):
                    assert r.headers[k] == directo.headers[k], (camino, k, r.headers[k], directo.headers[k])
                assert (await c.get(base + camino, headers={"If-None-Match": r.headers["ETag"]})).status == 304
                assert (await c.head(base + camino)).headers["Content-Length"] == r.headers["Content-Length"]
                parcial = await c.get(base + camino, headers={"Range":"bytes=2-13"})
                assert parcial.status == 206 and await parcial.read() == (await r.read())[2:14]
            for camino in ("/web/../vdi/web.py", "/web/%2e%2e/vdi/web.py", "/web/%2Fetc/passwd", "/datos/portal.db"):
                assert (await c.get(URL(base + camino, encoded=True))).status == 404
            ruta = "/api/cabeceras?dato=a%2Fb+%26"
            r = await c.get(URL(base + ruta, encoded=True), headers=[
                ("Origin",base), ("Cookie","a=1"), ("Cookie","b=2"),
                ("X-Forwarded-For","192.0.2.1"), ("X-Forwarded-For","192.0.2.2"),
                ("X-Real-IP","192.0.2.3"), ("Forwarded","for=192.0.2.4"),
                ("X-Forwarded-Proto","https"), ("X-Forwarded-Host","otro.test")])
            assert await r.json() == ["127.0.0.1", URL(base).authority, base, False, None, None, ["a=1","b=2"], ruta]
            assert len(r.headers.getall("Set-Cookie")) == 2
            assert r.headers["Content-Security-Policy"] == "default-src 'none'" and "X-Frame-Options" not in r.headers
            url = base + "/api/configurar"
            for h in ({}, {"Origin":"https://otro.test","X-Forwarded-Host":"otro.test"}, {**origen,"Sec-Fetch-Site":"cross-site"}):
                r = await c.post(url, headers=h, json={})
                assert r.status == 403 and (await r.json())["error"] == "Origen no permitido."
            for h in ([("Origin",base), ("Origin","https://otro.test")], {**origen, "Connection":"Sec-Fetch-Site"}):
                assert (await c.post(url,headers=h,json={})).status == 400
            assert (await c.post(url,headers=origen,json={"dato":"a"*262144})).status == 413
            assert (await c.post(url, headers=origen, data=b"x")).status == 415
            assert (await c.get(base+"/api/estado")).status == 401
            codigo = (datos/"codigo-instalacion").read_text()
            r = await c.post(url, headers=origen, json=dict(codigo=codigo, usuario="jefa", nombre="Jefa", clave="una clave larga"))
            assert r.status == 200 and "vdi_sesion" in r.cookies
            assert r.cookies["vdi_sesion"]["httponly"] and r.cookies["vdi_sesion"]["samesite"] == "Strict"
            quien = await (await c.get(base+"/api/yo")).json()
            assert quien["persona"]["usuario"] == "jefa"
            for camino in ("/api/personas/csv", "/api/personas/csv/cambios"):
                for valor in ("\ufeff", "\ufeff\ufeff \r\n", None, 7):
                    res = await c.post(base+camino, headers=origen, json={"texto":valor})
                    assert res.status == 400 and await res.json() == {"error":"El archivo está vacío."}
                assert (await c.post(base+camino, json={"texto":"\ufeff"})).status == 403
            res = await c.post(base+"/api/personas/csv", headers=origen, json={"texto":"\ufeffNombre;extra\nElena;1"})
            datos_csv = await res.json()
            assert res.status == 200 and datos_csv["ignoradas"] == ["extra"]
            assert datos_csv["filas"][0]["nombre"] == "Elena"
            from sesiones import comparar
            await comparar(base, srv, app[portal.PORTAL], c)
            from pantalla import pantalla
            await pantalla(base, app[portal.PORTAL], c, nativo)
            from sonido import probar_sonido
            await probar_sonido(base, app[portal.PORTAL], c, nativo)
            from aula import probar_emision
            await probar_emision(base, app[portal.PORTAL], c, nativo)
            from miniatura import probar_miniatura
            await probar_miniatura(base, app[portal.PORTAL], c)
            from consultas import comprobar
            await comprobar(base,srv,app[portal.PORTAL])
            assert (await c.get(base+"/api/estado")).status == 200
            assert (await c.get(base+"/api/eco", headers={"Upgrade":"websocket","Connection":"Upgrade","Origin":"http://otro.test"})).status == 403
            async with c.ws_connect(base+"/api/eco", origin=base, protocols=["binary"]) as ws:
                assert ws.protocol == "binary"
                await ws.send_str("á")
                assert await ws.receive_str() == "á"
                await ws.send_bytes(b"b"*180000)
                assert await ws.receive_bytes() == b"b"*180000
            async with c.get(base+"/api/grande") as r:
                assert r.headers["Content-Disposition"].endswith("filename=prueba")
                assert await r.content.readexactly(6) == b"inicio"
                recibido.set()
                n = 0
                async for b in r.content.iter_chunked(65536):
                    assert b == b"x"*len(b)
                    n += len(b)
                assert n == 16*1024**2

            async def trozos():
                yield b"uno"
                await asyncio.wait_for(empieza.wait(), 10)
                yield b"dos"

            r = await c.put(base+"/api/subir", headers=origen, data=trozos())
            assert await r.read() == b"dos"
            await srv.close()
            app[portal.PORTAL].a.db.close()
            r = await c.get(base+"/api/yo")
            assert r.status == 502 and "no responde" in (await r.json())["error"]
            assert (await c.get(base+"/")).status == 200
            app = portal.montar(datos, Falso(), proxys=portal.proxys("127.0.0.1/32"))
            srv = TestServer(app, host="127.0.0.1", port=puerto)
            await srv.start_server()
            assert (await (await c.get(base+"/api/yo")).json())["persona"] == quien["persona"]
    finally:
        if proceso.returncode is None:
            proceso.terminate()
            await proceso.wait()
        await srv.close()
        app[portal.PORTAL].a.db.close()


with tempfile.TemporaryDirectory() as carpeta:
    asyncio.run(asyncio.wait_for(probar(Path(carpeta)/"datos"), 75))
