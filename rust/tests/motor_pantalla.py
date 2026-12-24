"""Lo que se pide a la máquina con libvirt y su controlador de pruebas: imagen, pantalla, agente y puertos. No da gráficos por descriptor, agente ni
monitor de QEMU: aquí se mira quién puede pedirlos y qué se dice cuando la máquina no contesta. Lo demás está en motor/pruebas.rs."""
import asyncio
from contextlib import closing
import io
import os
import socket
import sqlite3
import sys

import aiohttp
from PIL import Image
from motor_solo import Lento, Los, inicio
from solo_base import portales, rust


def libres(n):
    l = [socket.socket() for _ in range(n)]
    for s in l:
        s.bind(("127.0.0.1", 0))
    res = [s.getsockname()[1] for s in l]
    for s in l:
        s.close()
    return res


class Uno(Los):
    async def rust(self, metodo, ruta, rol="alumno", datos=None, **cab):
        h = {"Origin": self.rs, **cab} | ({"Cookie": "vdi_sesion=" + self.sesiones[rol]} if rol else {})
        async with self.c.request(metodo, self.rs + "/api/" + ruta, json=datos, headers=h) as r:
            return r.status, r.headers, await r.read()

    async def abrir(self, ruta, rol="alumno"):
        """Con qué contesta a quien pide un WebSocket."""
        try:
            ws = await self.c.ws_connect(self.rs + "/api/" + ruta, headers={"Origin": self.rs, "Cookie": "vdi_sesion=" + self.sesiones[rol]})
        except aiohttp.WSServerHandshakeError as e:
            return e.status
        await ws.close()
        return 101


async def con(cliente, prueba, antes=None, despues=None):
    def todo(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET visores='{\"rdp\":true}'")
        if antes:
            antes(a)
    async with portales(todo, Lento()) as (a, original, datos, sesiones):
        # Con el portal de Python ya abierto, que si no los coge él.
        spice, rdp, ssh, web = map(str, libres(4))
        os.environ |= {"VDI_PUERTO_SPICE": spice, "VDI_PUERTO_RDP": rdp, "VDI_PUERTO_SSH": ssh, "VDI_PUERTOS_WEB": f"{web}-{web}"}
        async with rust(datos) as base:
            await prueba(Uno(cliente, a, original, base, sesiones), datos)
        if despues:     # con el portal cerrado: mientras está en marcha, la base es solo suya
            despues(datos)


def medidas(b, lado):
    with Image.open(io.BytesIO(b)) as foto:
        assert foto.format == "JPEG" and 1 < max(foto.size) <= lado, foto.size
        return foto.size


async def imagenes(cliente):
    async def prueba(p, datos):
        mini, captura, guardada = "escritorios/e/miniatura", "escritorios/e/captura", datos / "capturas" / "e.jpg"
        assert (await p.rust("GET", mini))[0] == 204
        assert (await p.rust("GET", captura, "admin"))[0] == 409
        await p.pedir("POST", "escritorios/e/encender")
        await p.esperar("e", "listo")
        # Varias a la vez son una. La última queda guardada.
        l = await asyncio.gather(*(p.rust("GET", mini) for _ in range(8)))
        assert {x[0] for x in l} == {200} and len({x[2] for x in l}) == 1, [x[0] for x in l]
        s, cab, foto = l[0]
        medidas(foto, 560)
        assert cab["Content-Type"] == "image/jpeg" and cab["Cache-Control"] == "no-store" and guardada.read_bytes() == foto
        assert guardada.stat().st_mode & 0o777 == 0o600
        s, cab, nada = await p.rust("HEAD", mini)
        assert (s, cab["Content-Length"], nada) == (200, str(len(foto)), b"")
        for rol, espera in ((None, 401), ("docente", 404), ("gestor", 200), ("admin", 200)):
            assert (await p.rust("GET", mini, rol))[0] == espera, rol
        # La del asistente es más grande, queda apuntada y no la puede pedir cualquiera.
        s, cab, grande = await p.rust("GET", captura, "admin")
        assert s == 200 and cab["Content-Type"] == "image/jpeg" and cab["Cache-Control"] == "no-store"
        medidas(grande, 1280)
        assert [(await p.rust("GET", captura, r))[0] for r in (None, "alumno", "docente")] == [401, 403, 404]
        assert (await p.rust("GET", "escritorios/nada/captura", "admin"))[0] == 404
        # Parado se enseña la guardada. Al restaurar, lo de antes no vale.
        guardada.unlink()      # al parar se vuelve a mirar, aunque nadie haya pedido la imagen
        await p.suelto("e", "POST", "escritorios/e/apagar")
        await p.esperar("e", "apagado")
        assert guardada.exists()
        s, _, otra = await p.rust("GET", mini)
        assert s == 200 and otra == guardada.read_bytes()
        assert (await p.rust("GET", captura, "admin"))[0] == 409
        await p.suelto("e", "POST", "escritorios/e/restaurar")
        await p.esperar("e", "apagado", None)
        assert not guardada.exists() and (await p.rust("GET", mini))[0] == 204

    def apuntada(datos):
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT count(*) FROM registro WHERE que LIKE 'Mira la pantalla de % con una captura'").fetchone() == (1,)
    await con(cliente, prueba, despues=apuntada)


async def caminos(cliente):
    """Pantalla, sonido, visores, agente y entradas."""
    async def prueba(p, datos):
        para = {q: [{"con": "rol", "valor": "alumno"}] for q in ("ssh", "web")}
        s, _, b = await p.rust("POST", "ajustes/entradas", "admin", {"ssh": True, "web": True, "quien": para})
        assert s == 200, b
        # Lo que hubiera en las carpetas de pruebas no vale con el motor de verdad.
        for n in ("pantallas", "agentes", "pasos"):
            (datos / n).mkdir()
        s = await asyncio.start_unix_server(lambda l, e: e.close(), datos / "pantallas" / "e")
        async def todo(*espera):
            async def pide(ruta, **d):
                s, _, b = await p.rust("POST", ruta, datos=d)
                return s, b.decode()
            hay = (await p.abrir("escritorios/e/pantalla"), *[(await pide("visores/e/" + v)) for v in ("programa", "rdp")])
            assert (hay[0], hay[1][0], hay[2][0]) == espera, hay
        await todo(409, 409, 409)
        await p.pedir("POST", "escritorios/e/encender")
        await p.esperar("e", "listo")
        # El controlador no sabe: se dice, sin colgarse ni dejar nada a medias.
        await todo(500, 500, 504)
        for ruta in ("escritorios/e/pantalla", "escritorios/e/sonido"):
            assert await p.abrir(ruta, "docente") == 404, ruta
        for v in ("programa", "rdp"):
            assert (await p.rust("POST", "visores/e/" + v, "docente", {}))[0] == 404
        # Nadie contesta dentro.
        s, _, b = await p.rust("POST", "ordenes/e", "admin", {"orden": "ls"})
        assert s == 504 and "no ha contestado" in b.decode(), (s, b)
        assert (await p.rust("POST", "ordenes/e", "docente", {"orden": "ls"}))[0] == 404
        assert (await p.rust("POST", "ordenes/e", "admin", {"orden": "ls"}))[0] == 504, "la orden anterior sigue apuntada"
        s, _, b = await p.rust("GET", "entradas/e/puertos")
        assert s == 409 and "no contesta" in b.decode(), (s, b)
        assert (await p.rust("GET", "entradas/e/puertos", "docente"))[0] == 404
        s, _, b = await p.rust("POST", "entradas/e/rdp", datos={})
        assert s in (409, 504), (s, b)
        await p.suelto("e", "POST", "escritorios/e/forzar")
        await p.esperar("e", "apagado")
        await todo(409, 409, 409)
        assert (await p.rust("POST", "ordenes/e", "admin", {"orden": "ls"}))[0] == 409
        assert (await p.rust("GET", "entradas/e/puertos"))[0] == 409
    await con(cliente, prueba)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=40)) as c:
        for n in sys.argv[2:]:
            await {"imagenes": imagenes, "caminos": caminos}[n](c)


if __name__ == "__main__":
    asyncio.run(principal())
