"""Miniaturas guardadas, permisos y archivos ajenos en una copia marcada."""
import asyncio
import io
import json
import os
from unittest.mock import patch

import aiohttp
from PIL import Image
from fichas_entradas import preparar, preparar_examen, Examen
from solo_base import Falso, portales, rust, web


def jpeg():
    salida = io.BytesIO()
    Image.new("RGB", (16, 16), "blue").save(salida, "JPEG")
    return salida.getvalue()


async def pedir(cliente, base, sesiones, i, rol="alumno", metodo="GET"):
    h = {"Origin": base}
    if rol:
        h["Cookie"] = "vdi_sesion=" + sesiones[rol]
    async with cliente.request(metodo, base + f"/api/escritorios/{i}/miniatura", headers=h) as r:
        cab = {k: r.headers.get(k) for k in (*web.CABECERAS, "Content-Type", "Content-Length", "Cache-Control")}
        return r.status, cab, await r.read()


def paridad(r):
    estado, cab, cuerpo = r
    if estado >= 400:
        # La serialización JSON de los errores usa espacios distintos.
        cab = {k: v for k, v in cab.items() if k != "Content-Length"}
        cuerpo = json.loads(cuerpo) if cuerpo else cuerpo
    return estado, cab, cuerpo


async def comparar(cliente):
    def con_iniciado(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='g'")

    motor = Falso()
    motor.vivos.add("g")
    motor.miniatura = lambda _uuid: None
    async with portales(con_iniciado, motor) as (_, original, datos, sesiones):
        foto = jpeg()
        for raiz in (datos.parent / "python", datos):
            carpeta = raiz / "capturas"
            carpeta.mkdir(exist_ok=True)
            for i, contenido in (("e", foto), ("f", foto), ("g", foto), ("p", foto), ("s", foto), ("l", b"")):
                (carpeta / (i + ".jpg")).write_bytes(contenido)
        async with rust(datos) as base:
            for i, rol, estado in (
                ("e", "alumno", 200), ("e", "gestor", 200), ("e", "admin", 200), ("e", "docente", 404),
                ("e", None, 401), ("f", "alumno", 404), ("f", "gestor", 200),
                ("p", "admin", 404), ("s", "alumno", 404), ("g", "admin", 204),
                ("l", "admin", 204), ("nada", "admin", 404),
            ):
                for metodo in ("GET", "HEAD"):
                    py = await pedir(cliente, original, sesiones, i, rol, metodo)
                    rs = await pedir(cliente, base, sesiones, i, rol, metodo)
                    assert paridad(rs) == paridad(py) and rs[0] == estado, (i, rol, metodo, py, rs)
                    if estado == 200:
                        assert rs[1]["Content-Type"] == "image/jpeg"
                        assert rs[1]["Cache-Control"] == "no-store"
                        assert rs[1]["Content-Length"] == str(len(foto))
                        assert rs[2] == (foto if metodo == "GET" else b"")
            (datos / "capturas" / "e.jpg").unlink()
            assert (await pedir(cliente, base, sesiones, "e"))[0] == 204


async def archivos(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        fuera = datos.parent / "fotos-prueba"
        fuera.mkdir()
        foto = fuera / "e.jpg"
        foto.write_bytes(jpeg())
        carpeta = datos / "capturas"
        async with rust(datos) as base:
            async def comprobar():
                r = await pedir(cliente, base, sesiones, "e")
                assert r[0] == 204 and not r[2], (r[0], r[1])

            carpeta.symlink_to(fuera, target_is_directory=True)
            await comprobar()
            carpeta.unlink()
            carpeta.mkdir()
            destino = carpeta / "e.jpg"
            destino.symlink_to(foto)
            await comprobar()
            destino.unlink()
            os.link(foto, destino)
            await comprobar()
            destino.unlink()
            destino.mkdir()
            await comprobar()
            destino.rmdir()
            os.mkfifo(destino)
            await asyncio.wait_for(comprobar(), 2)
            destino.unlink()
            with destino.open("wb") as f:
                f.truncate(5 * 1024 * 1024 + 1)
            await comprobar()
            destino.write_bytes(foto.read_bytes())
            assert (await pedir(cliente, base, sesiones, "e"))[2] == foto.read_bytes()


async def examen(cliente):
    uso = Examen.al_usar

    def cargar_y_comprobar(modulo, *args):
        modulo.cargar()
        return uso(modulo, *args)

    with patch.object(Examen, "al_usar", cargar_y_comprobar):
        async with portales(preparar_examen) as (_, original, datos, sesiones):
            async with rust(datos) as base:
                for i, metodo, estado in (("e", "GET", 204), ("e", "HEAD", 409), ("s", "GET", 409), ("l", "GET", 404)):
                    rs = await pedir(cliente, base, sesiones, i, metodo=metodo)
                    py = await pedir(cliente, original, sesiones, i, metodo=metodo)
                    assert paridad(rs) == paridad(py) and rs[0] == estado, (i, metodo, py, rs)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        await comparar(cliente)
        await archivos(cliente)
        await examen(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
