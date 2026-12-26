"""La historia de un escritorio (solo Rust): qué se apunta, quién lo ve y qué pasa si el portal cae, con el motor simulado."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager, closing
import os
import random
import sqlite3
import time

import aiohttp
from solo_base import arrancar, portales

os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"  # para mirar la base con el portal en marcha


class Portal:
    def __init__(self, cliente, url, datos, sesiones, proceso):
        self.c, self.url, self.datos, self.sesiones, self.proceso = cliente, url, datos, sesiones, proceso

    async def pide(self, metodo, ruta, datos=None, rol="docente", estado=(200, 202)):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.c.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos) as r:
            d = await r.json() if r.content_type == "application/json" else await r.text()
            assert r.status in (estado if isinstance(estado, tuple) else (estado,)), (metodo, ruta, rol, r.status, d)
            return d

    def sql(self, consulta, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=8)) as db:
            r = db.execute(consulta, args).fetchall()
            db.commit()
            return r

    async def historia(self, rol="alumno", filtro="", salto=0, id="e", estado=200):
        return await self.pide("GET", f"escritorios/{id}/historia?filtro={filtro}&salto={salto}", rol=rol, estado=estado)

    async def apuntes(self, rol="alumno", filtro=""):
        """Todos, del más nuevo al más viejo."""
        lista, mas = [], True
        while mas:
            x = await self.historia(rol, filtro, len(lista))
            lista += x["apuntes"]
            mas = x["mas"]
        return lista

    async def quieto(self, *estados):
        fin = asyncio.get_running_loop().time() + 30
        while self.sql("SELECT estado FROM escritorios WHERE id='e'")[0][0] not in estados:
            assert asyncio.get_running_loop().time() < fin, (estados, self.sql("SELECT estado,aviso FROM escritorios WHERE id='e'"))
            await asyncio.sleep(.1)
            await self.pide("GET", "estado")


@asynccontextmanager
async def abierto(cliente, datos, sesiones):
    p = await arrancar(datos)
    try:
        linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"), (linea, await p.stderr.read())
        yield Portal(cliente, linea.removeprefix("Pupitre en "), datos, sesiones, p)
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


AJENA = []


def preparar(a):
    """Un escritorio de antes de que hubiera historia: creado, un rato encendido y un punto."""
    ahora = time.time()
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    AJENA.append(a.crear_persona("ajena", "Ajena", "B", "alumno", cifrada="externa$$")[0])
    AJENA.append(a.abrir_sesion(AJENA[0]))
    for i, nombre, dueno in (("e", "Puesto", 4), ("x", "De otra", AJENA[0])):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)"
                " VALUES(?,?,?,3,'debian13xfce',?,?,1024,1,'aislada','apagado',?,'linux')", i, nombre, dueno, "u" + i, "vdi-" + i, ahora - 7200)
    a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto)"
            " VALUES('e','Puesto',4,'alumno','Alumno','alumno','A','general',1024,1,?,?,0)", ahora - 3600, ahora - 3500)
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,quien) VALUES('viejo','e','Antiguo','vdi-viejo',?,'mano',1,0,3)", ahora - 3000)


def nombre(a, rol):
    return a.sql("SELECT nombre FROM personas WHERE rol=? AND id<5", rol)[0][0]


async def principal(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        sesiones["ajena"] = AJENA[1]
        carpeta = datos / "discos-de-prueba"
        carpeta.mkdir()
        for v in ("vdi-e", "vdi-x", "vdi-viejo"):
            (carpeta / v).write_text("A")
        async with abierto(cliente, datos, sesiones) as p:
            docente, admin = nombre(p, "docente"), nombre(p, "admin")
            # De antes solo sale lo que ya se guardaba, sin inventar quién.
            x = await p.historia()
            assert [a["texto"] for a in x["apuntes"]] == ["Punto de recuperación «Antiguo».", "Se paró.", "Se inició.", "Se creó."], x
            assert x["desde"] > x["apuntes"][0]["cuando"] and not x["mas"]
            assert x["apuntes"][0]["quien"] == "un docente" and x["apuntes"][2]["quien"] == "", x

            # Denegado: 404 a quien no lo ve, y no se cuela por la de otro.
            await p.historia("ajena", estado=404)
            await p.historia("alumno", id="x", estado=404)
            await p.historia("alumno", id="nada", estado=404)
            await p.historia(None, estado=401)
            await p.historia(filtro="otro", estado=404)
            assert [a["texto"] for a in (await p.historia("ajena", id="x"))["apuntes"]] == ["Se creó."]

            # Quién inicia y quién para. El alumnado no ve nombres ajenos; el docente, los de su gente.
            await p.pide("POST", "escritorios/e/encender", {})
            await p.quieto("listo")
            await p.pide("POST", "escritorios/e/apagar", {}, "alumno")
            await p.quieto("apagado")
            suyo = await p.apuntes("alumno", "uso")
            assert [(a["tipo"], a["quien"]) for a in suyo[:2]] == [("parado", "ti"), ("encendido", "un docente")], suyo
            visto = await p.apuntes("docente", "uso")
            assert [a["quien"] for a in visto[:2]] == [nombre(p, "alumno"), "ti"], visto
            assert docente not in str(await p.apuntes("alumno"))

            # Cambios de equipo, puntos y restauración.
            await p.pide("POST", "equipos/e", {"ram": 2048}, "docente")
            await p.pide("POST", "discos/e/puntos", {"nombre": "Mío"}, "alumno")
            await p.quieto("apagado")
            mio = p.sql("SELECT id FROM puntos WHERE nombre='Mío'")[0][0]
            p.sql("UPDATE escritorios SET tocado=creado+1 WHERE id='e'")
            await p.pide("POST", f"discos/e/puntos/{mio}/volver", {}, "alumno")
            await p.quieto("apagado")
            await p.pide("DELETE", f"discos/e/puntos/{mio}", rol="alumno")
            textos = [a["texto"] for a in await p.apuntes()]
            assert textos[0] == "Se borró el punto «Mío»." and "Punto de recuperación «Antes de volver a «Mío»»." in textos, textos
            assert "Se sustituyó su disco: se restauró o se recuperó." in textos, textos
            assert "Cambió memoria: 1024 → 2048 MB." in textos, textos
            discos = await p.apuntes(filtro="discos")
            assert {a["tipo"] for a in discos} == {"punto", "punto_borrado", "disco"}, discos
            assert [a["quien"] for a in discos if a["tipo"] == "disco"] == ["ti"], discos
            assert [a["texto"] for a in await p.apuntes(filtro="cambios")][-1] == "Se creó."

            # Más de una página: ni se repite ni se pierde nada.
            for _ in range(20):
                await p.pide("POST", "escritorios/e/encender", {}, "alumno")
                await p.quieto("listo")
                await p.pide("POST", "escritorios/e/forzar", {}, "alumno")
                await p.quieto("apagado")
            uno = await p.historia(filtro="uso")
            dos = await p.historia(filtro="uso", salto=30)
            assert len(uno["apuntes"]) == 30 and uno["mas"] and len(dos["apuntes"]) == 14 and not dos["mas"], (len(uno["apuntes"]), len(dos["apuntes"]))
            todo = [(a["cuando"], a["tipo"]) for a in uno["apuntes"] + dos["apuntes"]]
            assert len(set(todo)) == len(todo) and todo == sorted(todo, reverse=True)

        # Cae a mitad de iniciar o parar: lo apuntado cuadra con el estado, porque va en la misma transacción.
        for vez in range(12):
            async with abierto(cliente, datos, sesiones) as p:
                estado = p.sql("SELECT estado FROM escritorios WHERE id='e'")[0][0]
                accion = "encender" if estado == "apagado" else "forzar"
                envio = asyncio.ensure_future(p.pide("POST", f"escritorios/e/{accion}", {}, "alumno"))
                await asyncio.sleep(random.random() / 60)
                p.proceso.kill()
                await p.proceso.wait()
                await asyncio.gather(envio, return_exceptions=True)
            async with abierto(cliente, datos, sesiones) as p:
                await p.quieto("apagado", "listo", "error")
                estado = p.sql("SELECT estado FROM escritorios WHERE id='e'")[0][0]
                ultimo = (await p.apuntes(filtro="uso"))[0]["tipo"]
                if estado != "error":
                    assert ultimo == {"apagado": "parado", "listo": "encendido"}[estado], (vez, estado, ultimo)

        async with abierto(cliente, datos, sesiones) as p:
            await p.pide("POST", "escritorios/e/forzar", {}, "alumno", (200, 202, 409))
            await p.quieto("apagado")
            # Papelera: deja de verse; al recuperarlo está todo, y lo que pasó.
            p.sql("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":24}')")
            await p.pide("DELETE", "escritorios/e")
            await p.historia("docente", estado=404)
            pieza = p.sql("SELECT id FROM papelera WHERE objeto='e'")[0][0]
            await p.pide("POST", f"papelera/{pieza}/restaurar", {})
            assert [a["texto"] for a in (await p.apuntes(filtro="cambios"))[:2]] == ["Se recuperó de la papelera.", "Se mandó a la papelera."]

            # Otro dueño: el nuevo, si es alumno, no ve lo de antes de que fuera suyo.
            await p.pide("POST", "equipos/e/dueno", {"dueno": AJENA[0]}, "admin")
            nuevo = await p.apuntes("ajena")
            assert [a["texto"] for a in nuevo] == ["Cambió de dueño: de otra persona a ti."], nuevo
            assert nuevo[0]["quien"] == "administración" and admin not in str(nuevo)
            await p.historia("alumno", estado=404)
            assert len(await p.apuntes("admin")) > 40

            # Eliminado del todo, no queda nada suyo.
            p.sql("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":0}')")
            await p.pide("DELETE", "escritorios/e", rol="admin")
            fin = asyncio.get_running_loop().time() + 40
            while p.sql("SELECT 1 FROM escritorios WHERE id='e'"):
                assert asyncio.get_running_loop().time() < fin, "se elimina"
                await asyncio.sleep(.2)
                await p.pide("GET", "estado")
            assert not p.sql("SELECT 1 FROM historia WHERE escritorio='e'")
    print("historia de un escritorio: bien")


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)


if __name__ == "__main__":
    asyncio.run(main())
