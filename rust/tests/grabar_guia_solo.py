"""Guías grabadas, por HTTP contra el portal de Rust: quién graba, qué imágenes entran, qué sobrevive a un reinicio,
quién ve el borrador y la guía publicada, y que al borrar no queden imágenes."""
import asyncio
from contextlib import closing
import io
import json
import os
import random
import sqlite3
import time

import aiohttp
from PIL import Image
from aula_solo import gente
from vdi.partes.examen import PERMISOS
from solo_base import portales, rust

os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"          # para mirar la base con el portal en marcha
DIA = 86400
SESIONES = {}


def base(a):
    """«al» es del alumno 4 en el taller d1 de la docente 3. «m» es de la docente y «me» también, pero está en un examen."""
    gente(a)
    ajeno, _ = a.crear_persona("ajeno", "Otro docente", "", "docente", cifrada="externa$$")
    for usuario in ("codo", "suelto", "ajeno"):
        i = a.db.execute("SELECT id FROM personas WHERE usuario=?", (usuario,)).fetchone()[0]
        SESIONES[usuario] = a.abrir_sesion(i)
    a.hacer("UPDATE plantillas SET dueno=3")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z1','d1','Pieza','base',1024,1,'aislada',1)")
    for i, dueno, estado, despliegue, pieza in (("al", 4, "listo", "d1", "z1"), ("me", 3, "listo", None, None), ("mp", 3, "apagado", None, None)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue,pieza) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada',?,0,?,?)",
                i, i.upper(), dueno, i, "vdi-" + i, estado, despliegue, pieza)
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',1,'D','grupo','general/A','A',1,60,?,'{}','curso',1)", json.dumps({**dict.fromkeys(PERMISOS, False), "red": "todo"}))
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','me',10,'E',?,'dentro')", time.time() + 9 * DIA)


def jpeg(ancho=320, alto=200, color=(40, 120, 200), ruido=False, formato="JPEG"):
    im = Image.frombytes("RGB", (ancho, alto), random.randbytes(ancho * alto * 3)) if ruido else Image.new("RGB", (ancho, alto), color)
    f = io.BytesIO()
    im.save(f, formato, quality=85)
    return f.getvalue()


class Portal:
    def __init__(self, cliente, url, sesiones):
        self.c, self.url, self.s = cliente, url, sesiones

    async def __call__(self, rol, metodo, ruta, d=None, estado=200, cuerpo=None):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.s[rol]
        if metodo == "POST" and d is None:
            d = {}
        async with self.c.request(metodo, f"{self.url}/api/{ruta}", headers=h, json=d, data=cuerpo) as r:
            x = await r.read()
            assert r.status == estado, (rol, metodo, ruta, r.status, x[:300])
            if r.content_type == "image/jpeg":
                assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"
                assert "default-src" in r.headers["Content-Security-Policy"]
                return x
            return json.loads(x)

    async def paso(self, g, rol="docente", escritorio="m", como="clic", foto=None, estado=201):
        return await self(rol, "PUT", f"guias/{g}/pasos?escritorio={escritorio}&como={como}", cuerpo=jpeg() if foto is None else foto, estado=estado)


def cuantas(datos, tabla, donde="1"):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(f"SELECT count(*) FROM {tabla} WHERE {donde}").fetchone()[0]


def en_disco(datos, trozo):
    """Si esos bytes siguen en algún sitio de la base, con el diario ya volcado."""
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return trozo in (datos / "portal.db").read_bytes()


async def grabar(p, datos):
    # Quién puede empezar
    await p(None, "POST", "guias", {"escritorio": "m"}, 401)
    await p("alumno", "POST", "guias", {"escritorio": "al"}, 403)
    x = await p("docente", "POST", "guias", {"escritorio": "al"}, 403)
    assert "no se graba" in x["error"], x
    await p("ajeno", "POST", "guias", {"escritorio": "m"}, 404)
    await p("admin", "POST", "guias", {"escritorio": "m"}, 403)
    await p("docente", "POST", "guias", {"escritorio": "mp"}, 409)
    x = await p("docente", "POST", "guias", {"escritorio": "me"}, 409)
    assert "examen" in x["error"], x
    await p("docente", "POST", "guias", {"escritorio": "nada"}, 404)

    g = (await p("docente", "POST", "guias", {"escritorio": "m"}, 201))["id"]
    ruta = f"guias/{g}"
    # En cada captura se vuelve a mirar
    await p.paso(g, escritorio="al", estado=403)
    await p.paso(g, escritorio="me", estado=409)
    await p.paso(g, escritorio="mp", estado=409)
    await p.paso(g, rol="ajeno", estado=404)
    await p.paso(g, rol="alumno", estado=403)
    await p.paso(g, rol="admin", estado=403)
    # Solo un JPEG entero y de tamaño razonable
    bueno = jpeg()
    for mala in (jpeg(formato="PNG"), b"<svg onload=alert(1)/>", b"\xff\xd8\xff<script>alert(1)</script>", bueno[: len(bueno) // 2], jpeg(2561, 10), jpeg(2560, 1601), b""):
        await p.paso(g, foto=mala, estado=400)
    await p.paso(g, foto=bueno + bytes(2 << 20), estado=413)
    assert cuantas(datos, "guia_pasos") == 0
    assert not list((datos / "guias-provisionales").iterdir())

    a = (await p.paso(g, como="clic", foto=jpeg(ruido=True) + b"<script>cola</script>"))["id"]
    b = (await p.paso(g, como="escrito-intro"))["id"]
    c = (await p.paso(g, como="mano"))["id"]
    d = (await p.paso(g, como="contrasena123"))["id"]
    x = await p("docente", "GET", ruta)
    assert [y["texto"] for y in x["pasos"]] == ["Haz clic donde señala la marca.", "Escribe lo que toque y pulsa Intro.", "", ""], x
    servida = await p("docente", "GET", f"{ruta}/pasos/{a}/imagen")
    assert Image.open(io.BytesIO(servida)).size == (320, 200) and b"<script>" not in servida
    assert not list((datos / "guias-provisionales").iterdir())
    return g, (a, b, c, d), x, servida


async def editar(p, datos, g, ids, antes, servida):
    a, b, c, d = ids
    ruta = f"guias/{g}"
    # Sigue tras reiniciar
    assert await p("docente", "GET", ruta) == antes
    assert await p("docente", "GET", f"{ruta}/pasos/{a}/imagen") == servida
    assert [y["id"] for y in (await p("docente", "GET", "guias"))["guias"]] == [g]
    # El borrador: solo quien lo graba y administración
    for rol, cod in (("ajeno", 404), ("codo", 404), ("gestor", 404), ("alumno", 403)):
        await p(rol, "GET", ruta, estado=cod)
        await p(rol, "GET", f"{ruta}/pasos/{a}/imagen", estado=cod)
        await p(rol, "DELETE", ruta, estado=cod)
        await p(rol, "POST", f"{ruta}/publicar", estado=cod)
    assert (await p("ajeno", "GET", "guias"))["guias"] == []
    assert [y["id"] for y in (await p("admin", "GET", "guias"))["guias"]] == [g]
    await p("admin", "GET", ruta)

    await p("docente", "POST", f"{ruta}/publicar", estado=409)      # faltan textos
    await p("docente", "POST", f"{ruta}/pasos/{c}", {"texto": "<img src=x onerror=alert(1)> Abre la terminal"})
    await p("docente", "POST", f"{ruta}/pasos/{d}", {"texto": "Cierra"})
    await p("docente", "POST", f"{ruta}/pasos/{d}", {"texto": "x" * 1001}, 400)
    await p("docente", "POST", f"{ruta}/pasos/{d}", {"texto": "a\x00b"}, 400)
    await p("docente", "POST", f"{ruta}/pasos/otro", {"texto": "x"}, 404)
    await p("docente", "POST", ruta, {"titulo": "Montar el servidor"})
    await p("docente", "POST", ruta, {"titulo": " "}, 400)
    await p("docente", "POST", f"{ruta}/orden", {"orden": [b, a, c, d]})
    await p("docente", "POST", f"{ruta}/orden", {"orden": [b, a, c]}, 409)
    await p("docente", "POST", f"{ruta}/pasos/{c}/unir")
    await p("docente", "POST", f"{ruta}/pasos/{c}/unir", estado=409)
    await p("docente", "DELETE", f"{ruta}/pasos/{b}")
    x = await p("docente", "GET", ruta)
    assert [y["id"] for y in x["pasos"]] == [a, c] and x["pasos"][1]["texto"].endswith("Abre la terminal\nCierra"), x
    # Tapar: la captura anterior no queda en ninguna parte
    trozo = servida[len(servida) // 2:][:64]
    assert en_disco(datos, trozo)
    await p("ajeno", "PUT", f"{ruta}/pasos/{a}/imagen", cuerpo=jpeg(), estado=404)
    await p("docente", "PUT", f"{ruta}/pasos/{a}/imagen", cuerpo=jpeg(formato="PNG"), estado=400)
    await p("docente", "PUT", f"{ruta}/pasos/{a}/imagen", cuerpo=jpeg(color=(0, 0, 0)))
    nueva = await p("docente", "GET", f"{ruta}/pasos/{a}/imagen")
    assert Image.open(io.BytesIO(nueva)).getpixel((10, 10)) == (0, 0, 0)
    assert (await p("docente", "GET", ruta))["pasos"][0]["version"] == 2
    assert not en_disco(datos, trozo), "la captura sin tapar sigue en la base"


async def publicar(p, datos, g):
    ruta = f"guias/{g}"
    practica = (await p("docente", "POST", f"{ruta}/publicar"))["practica"]
    x = await p("docente", "GET", "practicas")
    assert [(y["id"], y["titulo"], y["n"], y["guia"], y["plantilla"]) for y in x["practicas"]] == [(practica, "Montar el servidor", 0, 2, "base")], x
    # Antes de repartirla, el alumnado no tiene nada
    assert await p("alumno", "GET", "repartos/mios") == []
    r = (await p("docente", "POST", f"practicas/{practica}/repartir", {"despliegue": "d1"}, 201))["id"]
    x = await p("alumno", "GET", "repartos/mios")
    assert [(y["id"], y["guia"], y["criterios"]) for y in x] == [(r, 2, [])], x
    x = await p("alumno", "GET", f"repartos/{r}/guia")
    assert len(x["pasos"]) == 2, x
    orden = x["pasos"][0]["orden"]
    foto = await p("alumno", "GET", f"repartos/{r}/guia/{orden}")
    for rol in ("docente", "codo", "admin"):
        assert await p(rol, "GET", f"repartos/{r}/guia/{orden}") == foto
    for rol, cod in (("suelto", 404), ("ajeno", 404), (None, 401)):
        await p(rol, "GET", f"repartos/{r}/guia", estado=cod)
        await p(rol, "GET", f"repartos/{r}/guia/{orden}", estado=cod)
    await p("alumno", "GET", f"repartos/{r}/guia/99", estado=404)
    await p("alumno", "GET", ruta, estado=403)
    x = await p("docente", "POST", f"repartos/{r}/corregir", estado=409)
    assert "guía" in x["error"], x
    await p("docente", "POST", f"repartos/{r}/actualizar")
    # Cambiar el borrador no cambia lo publicado hasta volver a publicar
    primero = (await p("docente", "GET", ruta))["pasos"][0]["id"]
    await p("docente", "POST", f"{ruta}/pasos/{primero}", {"texto": "Texto nuevo"})
    assert (await p("docente", "GET", ruta))["pendiente"] is True
    assert (await p("alumno", "GET", f"repartos/{r}/guia"))["pasos"][0]["texto"] != "Texto nuevo"
    await p("ajeno", "POST", f"{ruta}/publicar", {"practica": practica}, 404)
    await p("docente", "POST", f"{ruta}/publicar", {"practica": "noexiste"}, 404)
    await p("docente", "POST", f"{ruta}/publicar", {"practica": practica})
    assert (await p("alumno", "GET", f"repartos/{r}/guia"))["pasos"][0]["texto"] == "Texto nuevo"
    assert cuantas(datos, "guia_publicada") == 2
    # Publicar y duplicar copian las capturas: también cuentan para los topes, y si no caben no queda nada a medias
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        antes = db.execute("SELECT rowid,bytes FROM guia_pasos").fetchall()
        db.execute("UPDATE guia_pasos SET bytes=?", (80 << 20,))
    n = cuantas(datos, "practicas")
    for destino in ({}, {"practica": practica}):
        x = await p("docente", "POST", f"{ruta}/publicar", destino, 409)
        assert "ocupan demasiado" in x["error"], x
    x = await p("docente", "POST", f"practicas/{practica}/duplicar", estado=409)
    assert cuantas(datos, "practicas") == n and cuantas(datos, "guia_publicada") == 2, x
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        db.executemany("UPDATE guia_pasos SET bytes=? WHERE rowid=?", [(b, i) for i, b in antes])
    await p("docente", "POST", f"practicas/{practica}/duplicar", estado=201)
    assert cuantas(datos, "guia_publicada") == 4
    await p("ajeno", "DELETE", f"practicas/{practica}/guia", estado=404)
    await p("alumno", "DELETE", f"practicas/{practica}/guia", estado=403)
    return practica, r


async def borrar(p, datos, g, practica, r):
    # Retirar, volver a publicar y eliminar la práctica: no quedan imágenes publicadas suyas
    await p("docente", "DELETE", f"practicas/{practica}/guia")
    assert "guia" not in (await p("alumno", "GET", "repartos/mios"))[0]
    assert cuantas(datos, "guia_publicada", f"practica='{practica}'") == 0
    await p("docente", "POST", f"guias/{g}/publicar", {"practica": practica})
    await p("docente", "DELETE", f"practicas/{practica}")
    assert cuantas(datos, "guia_publicada", f"practica='{practica}'") == 0
    assert (await p("alumno", "GET", f"repartos/{r}/guia"))["pasos"] == []
    x = await p("docente", "GET", f"guias/{g}")
    assert x["practica"] is None and len(x["pasos"]) == 2, x
    await p("docente", "DELETE", f"guias/{g}")
    await p("docente", "GET", f"guias/{g}", estado=404)
    assert cuantas(datos, "guia_pasos") == 0 and cuantas(datos, "guias") == 0

    # Topes: pasos por guía
    g = (await p("docente", "POST", "guias", {"escritorio": "m"}, 201))["id"]
    pequena = jpeg(16, 16)
    for _ in range(40):
        await p.paso(g, foto=pequena)
    x = await p.paso(g, foto=pequena, estado=409)
    assert "40" in x["error"], x
    vacia = (await p("docente", "POST", "guias", {"escritorio": "m"}, 201))["id"]
    return g, vacia


async def principal():
    async with portales(base) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        sesiones = {**sesiones, **SESIONES}
        async with rust(datos) as url:
            p = Portal(cliente, url, sesiones)
            g, ids, antes, servida = await grabar(p, datos)
        async with rust(datos) as url:
            p = Portal(cliente, url, sesiones)
            await editar(p, datos, g, ids, antes, servida)
            practica, r = await publicar(p, datos, g)
            lleno, vacia = await borrar(p, datos, g, practica, r)
        # Los borradores abandonados se van al arrancar, con sus imágenes
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("UPDATE guias SET cambiado=? WHERE id=?", (time.time() - 2 * DIA, vacia))
            db.execute("UPDATE guias SET cambiado=? WHERE id=?", (time.time() - 29 * DIA, lleno))
        async with rust(datos) as url:
            p = Portal(cliente, url, sesiones)
            assert [y["id"] for y in (await p("docente", "GET", "guias"))["guias"]] == [lleno]
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("UPDATE guias SET cambiado=?", (time.time() - 31 * DIA,))
        async with rust(datos):
            pass
        assert cuantas(datos, "guias") == 0 and cuantas(datos, "guia_pasos") == 0
    print("Guías grabadas: bien")


if __name__ == "__main__":
    asyncio.run(principal())
