"""Recuperar entero un despliegue borrado (solo Rust): quién puede, qué vuelve y qué no, repetir, cortes a mitad y caducidad."""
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

    async def pide(self, metodo, ruta, datos=None, rol="docente", estado=200):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.c.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos) as r:
            d = await r.json() if r.content_type == "application/json" else await r.text()
            assert r.status == estado, (metodo, ruta, rol, r.status, d)
            return d

    def sql(self, consulta, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=8)) as db:
            r = db.execute(consulta, args).fetchall()
            db.commit()
            return r

    def uno(self, consulta, *args):
        return self.sql(consulta, *args)[0][0]

    async def espera(self, que, f, segundos=40):
        fin = time.time() + segundos
        while not f():
            assert time.time() < fin, que
            await asyncio.sleep(.1)

    async def borrados(self, rol="docente"):
        return await self.pide("GET", "despliegues-borrados", rol=rol)

    async def eliminar(self, i):
        await self.pide("DELETE", f"despliegues/{i}", estado=202)
        await self.espera("que se elimine", lambda: not self.uno("SELECT count(*) FROM despliegues WHERE id=?", i))

    async def recuperar(self, i, rol="docente", estado=200, visto=None):
        if visto is None:
            visto = next(x["huella"] for x in await self.borrados(rol) if x["id"] == i)
        return await self.pide("POST", f"despliegues-borrados/{i}/recuperar", {"visto": visto}, rol, estado)

    def escritorios(self):
        return self.sql("SELECT id,dueno,despliegue,pieza,estado FROM escritorios ORDER BY id")

    def todo(self):
        """Lo que tiene que volver igual."""
        return (self.escritorios(), self.sql("SELECT * FROM despliegues"), self.sql("SELECT * FROM despliegue_piezas ORDER BY id"),
                self.sql("SELECT * FROM despliegue_para ORDER BY 1,2,3"), self.sql("SELECT * FROM codocentes"), self.sql("SELECT * FROM despliegue_ocultos ORDER BY 1,2"),
                self.sql("SELECT nombre,persona,ambito,objeto,dias,encender,apagar,activo FROM horarios"), self.sql("SELECT tipo FROM papelera"))


@asynccontextmanager
async def abierto(cliente, datos, sesiones):
    p = await arrancar(datos)
    try:
        linea = (await asyncio.wait_for(p.stdout.readline(), 10)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"), (linea, await p.stderr.read())
        yield Portal(cliente, linea.removeprefix("Pupitre en "), datos, sesiones, p)
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


def gente(a, sesiones):
    """1 admin, 2 gestión, 3 docente, 4 alumna; y además dos alumnas (5, 6), un codocente (7) y quien no pinta nada (8)."""
    for usuario, rol, grupo in (("alumna2", "alumno", "A"), ("alumna3", "alumno", "A"), ("colega", "docente", "B"), ("ajena", "docente", "B")):
        sesiones[usuario] = a.abrir_sesion(a.crear_persona(usuario, usuario.title(), grupo, rol, cifrada="externa$$")[0])
    a.hacer("INSERT INTO docencia VALUES(3,'A')")


async def nuevo(p, nombre="Redes"):
    piezas = [{"nombre": n, "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"} for n in ("Servidor", "Cliente")]
    r = await p.pide("POST", "despliegues", {"nombre": nombre, "detalle": "", "para": [{"con": "grupo", "valor": "general/A"}], "piezas": piezas}, estado=201)
    assert r["hechos"] == 6 and not r["fallos"], r
    return r["id"]


async def principal(cliente):
    sesiones_extra = {}
    async with portales(lambda a: gente(a, sesiones_extra)) as (_, _, datos, sesiones):
        sesiones.update(sesiones_extra)
        async with abierto(cliente, datos, sesiones) as p:
            i = await nuevo(p)
            await p.pide("POST", f"despliegues/{i}/codocentes", {"personas": [7]})
            await p.pide("POST", "horarios", {"nombre": "Mañanas", "ambito": "despliegue", "objeto": i, "dias": [0, 1, 2, 3, 4], "encender": "08:00", "apagar": "14:00"})
            await p.pide("POST", f"despliegues/{i}/ver", {"persona": 4, "visible": False})
            await p.pide("POST", "redes", {"nombre": "Prácticas", "grupo": "A"})
            red = p.uno("SELECT id FROM redes WHERE nombre='Prácticas'")
            await p.pide("POST", f"redes/{red}/conectar", {"grupo": "general/A"})
            tarjetas = p.sql("SELECT escritorio,red,orden,numero FROM tarjetas ORDER BY 1")
            assert len(tarjetas) == 6, tarjetas
            antes = p.todo()
            assert len(antes[0]) == 6 and antes[4] and antes[6], antes
            await p.eliminar(i)
            assert {x[4] for x in p.escritorios()} == {"papelera"} and p.uno("SELECT count(*) FROM despliegues_borrados") == 1

            # Quién puede: quien podía eliminarlo. Para el resto no existe.
            for rol in ("alumno", "colega", "ajena"):
                assert await p.borrados(rol) == [], rol
                await p.pide("POST", f"despliegues-borrados/{i}/recuperar", {"visto": "x"}, rol, 404)
                await p.pide("DELETE", f"despliegues-borrados/{i}", rol=rol, estado=404)
            await p.pide("GET", "despliegues-borrados", rol=None, estado=401)
            for rol in ("admin", "gestor", "docente"):
                (x,) = await p.borrados(rol)
                assert x["id"] == i and len(x["vuelven"]) == 6 and not x["no_vuelven"] and x["bloqueo"] is None and len(x["papelera"]) == 6, (rol, x)
            await p.recuperar(i, visto="otra", estado=409)
            assert {x[4] for x in p.escritorios()} == {"papelera"}

            r = await p.recuperar(i)
            assert r["escritorios"] == 6
            assert p.todo() == antes, (p.todo(), antes)
            assert p.sql("SELECT escritorio,red,orden,numero FROM tarjetas ORDER BY 1") == tarjetas
            assert p.uno("SELECT count(*) FROM despliegues_borrados") == 0
            assert (await p.recuperar(i, visto="x"))["ya"] is True and p.todo() == antes, "repetirlo no duplica"
            await p.pide("POST", f"despliegues-borrados/{i}/recuperar", {}, "ajena", 404)

            # Cortes: el portal cae con el borrado a medias y en mitad de la recuperación.
            await p.pide("DELETE", f"despliegues/{i}", estado=202)
            p.proceso.kill()
            await p.proceso.wait()
        for vez in range(4):
            async with abierto(cliente, datos, sesiones) as p:
                await p.espera("que termine de eliminarse", lambda: not p.uno("SELECT count(*) FROM despliegues"))
                (x,) = await p.borrados()
                assert len(x["vuelven"]) == 6, x
                envio = asyncio.ensure_future(p.recuperar(i, visto=x["huella"]))
                await asyncio.sleep(random.random() / 50)
                p.proceso.kill()
                await p.proceso.wait()
                await asyncio.gather(envio, return_exceptions=True)
            async with abierto(cliente, datos, sesiones) as p:
                if p.uno("SELECT count(*) FROM despliegues_borrados"):
                    assert {x[4] for x in p.escritorios()} == {"papelera"} and not p.uno("SELECT count(*) FROM despliegues"), "o todo o nada"
                    await p.recuperar(i)
                assert p.todo()[:6] == antes[:6] and p.uno("SELECT count(*) FROM escritorios") == 6, (vez, p.todo())
                await p.eliminar(i)

        async with abierto(cliente, datos, sesiones) as p:
            await p.recuperar(i)
            # Lo que puede haber cambiado, todo a la vez.
            p.sql("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) SELECT 'mia','Mía','',volumen,'lista',creado,3 FROM plantillas WHERE id='debian13xfce'")
            servidor = p.uno("SELECT id FROM despliegue_piezas WHERE nombre='Servidor'")
            p.sql("UPDATE despliegue_piezas SET plantilla='mia' WHERE id=?", servidor)
            p.sql("UPDATE escritorios SET plantilla='mia' WHERE pieza=? AND dueno=4", servidor)
            await p.eliminar(i)
            await p.pide("DELETE", f"redes/{p.uno('SELECT id FROM redes')}")
            (x,) = await p.borrados()
            assert any("La red «Prácticas» ya no existe" in a for a in x["avisos"]), x
            de = lambda q: [x[0] for x in p.sql("SELECT id FROM escritorios WHERE dueno=? ORDER BY nombre", q)]
            vaciado = de(5)[0]
            fila = p.uno("SELECT id FROM papelera WHERE objeto=?", vaciado)
            await p.pide("DELETE", f"papelera/{fila}", rol="admin")
            await p.espera("que se borre del todo", lambda: not p.uno("SELECT count(*) FROM escritorios WHERE id=?", vaciado))
            await p.pide("POST", "personas/6/borrar", {}, "admin", 202)
            await p.espera("que se vaya la cuenta", lambda: not p.uno("SELECT count(*) FROM personas WHERE id=6"))
            p.sql("UPDATE personas SET grupo='B' WHERE id=5")
            p.sql("UPDATE plantillas SET estado='papelera' WHERE id='mia'")
            otro = (await p.pide("POST", "despliegues", {"nombre": "Redes", "detalle": "", "para": [{"con": "persona", "valor": "4"}],
                    "piezas": [{"nombre": "Suelto", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}]}, estado=201))["id"]
            (x,) = await p.borrados()
            motivos = sorted((q["persona"], q["motivo"].split()[0]) for q in x["no_vuelven"])
            assert motivos == [("Alumna2", "Ya"), ("Alumna3", "Ya"), ("Alumna3", "Ya"), ("Alumno", "Su")], (motivos, x)
            assert sorted(q["persona"] for q in x["vuelven"]) == ["Alumna2", "Alumno"], x
            assert [q["aviso"].split()[0] for q in x["vuelven"] if q["persona"] == "Alumna2"] == ["Ya"], x
            assert any("Redes (recuperado)" in a for a in x["avisos"]), x
            # Cuota: con el máximo de despliegues ya usado no se recupera, y se dice antes.
            p.sql("INSERT INTO cuotas VALUES('persona','3','{\"despliegues\":1}')")
            (y,) = await p.borrados()
            assert "máximo de 1 despliegue" in y["bloqueo"], y
            await p.recuperar(i, estado=409, visto=y["huella"])
            assert (await p.borrados("admin"))[0]["bloqueo"] is None, "administración no tiene topes"
            p.sql("DELETE FROM cuotas")
            await p.recuperar(i)
            assert p.uno("SELECT nombre FROM despliegues WHERE id=?", i) == "Redes (recuperado)"
            assert p.uno("SELECT count(*) FROM escritorios WHERE despliegue=? AND estado='apagado'", i) == 2
            espera = p.sql("SELECT id,pieza FROM escritorios WHERE despliegue=? AND estado='papelera'", i)
            assert len(espera) == 1 and espera[0][1] == servidor, espera
            # Recuperada la plantilla, el que esperaba vuelve suelto a su sitio.
            p.sql("UPDATE plantillas SET estado='lista' WHERE id='mia'")
            await p.pide("POST", f"papelera/{p.uno('SELECT id FROM papelera WHERE objeto=?', espera[0][0])}/restaurar", {})
            assert p.sql("SELECT despliegue,pieza,estado FROM escritorios WHERE id=?", espera[0][0]) == [(i, servidor, "apagado")]
            await p.eliminar(otro)
            assert [x["id"] for x in await p.borrados()] == [otro]

            # «Borrar del todo» se lleva también sus escritorios.
            await p.pide("DELETE", f"despliegues-borrados/{otro}")
            await p.espera("que se borren", lambda: not p.uno("SELECT count(*) FROM escritorios WHERE estado IN('papelera','borrando') AND nombre='Suelto'"))
            assert await p.borrados() == []

            # Caducidad: al vencer deja de verse, y lo guardado se elimina.
            await p.eliminar(i)
            p.sql("UPDATE despliegues_borrados SET caduca=1")
            assert await p.borrados() == []
            await p.pide("POST", f"despliegues-borrados/{i}/recuperar", {"visto": "x"}, estado=404)
        async with abierto(cliente, datos, sesiones) as p:
            await p.espera("que se olvide", lambda: not p.uno("SELECT count(*) FROM despliegues_borrados"))

            # Quien lo llevaba se da de baja: sigue guardado y lo recupera quien herede o administración.
            p.sql("DELETE FROM papelera")
            p.sql("DELETE FROM escritorios")
            p.sql("UPDATE personas SET grupo='A' WHERE id=5")
            r = await p.pide("POST", "despliegues", {"nombre": "Heredado", "detalle": "", "para": [{"con": "persona", "valor": "4"}],
                    "piezas": [{"nombre": "Equipo", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet"}]}, estado=201)
            await p.eliminar(r["id"])
            await p.pide("POST", "personas/3/borrar", {}, "admin", 202)
            await p.espera("que se vaya la cuenta", lambda: not p.uno("SELECT count(*) FROM personas WHERE id=3"))
            (x,) = await p.borrados("admin")
            assert x["vuelven"] and x["bloqueo"] is None, x
            await p.recuperar(r["id"], rol="admin")
            assert p.uno("SELECT dueno FROM despliegues WHERE id=?", r["id"]) == 1

            # Sin papelera no se guarda nada.
            p.sql("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":0}')")
            await p.pide("DELETE", f"despliegues/{r['id']}", rol="admin", estado=202)
            await p.espera("que se elimine", lambda: not p.uno("SELECT count(*) FROM despliegues"))
            assert await p.borrados("admin") == [] and p.uno("SELECT count(*) FROM despliegues_borrados") == 0
    print("despliegues borrados: bien")


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)


asyncio.run(main())
