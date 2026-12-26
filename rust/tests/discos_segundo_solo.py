"""El segundo disco en los puntos de recuperación (solo Rust), con el motor simulado y archivos de verdad en sus discos."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager, closing
import os
import random
import sqlite3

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

    def archivo(self, nombre):
        return self.datos / "discos-de-prueba" / nombre

    def discos(self):
        """Lo que hay dentro de cada disco del escritorio y el tamaño del segundo."""
        (v, v2, gb), = self.sql("SELECT volumen,disco2,disco2_gb FROM escritorios WHERE id='e'")
        lee = lambda n: self.archivo(n).read_text() if n and self.archivo(n).exists() else None
        return lee(v), lee(v2), gb

    def escribir(self, uno, dos=None):
        (v, v2), = self.sql("SELECT volumen,disco2 FROM escritorios WHERE id='e'")
        self.archivo(v).write_text(uno)
        if dos is not None:
            self.archivo(v2).write_text(dos)

    async def punto(self, nombre, rol="docente"):
        await self.pide("POST", "discos/e/puntos", {"nombre": nombre}, rol, 202)
        return self.uno("SELECT id FROM puntos WHERE nombre=?", nombre)

    async def volver(self, i, rol="docente", estado=202):
        return await self.pide("POST", f"discos/e/puntos/{i}/volver", {}, rol, estado)

    async def ver(self, rol="docente"):
        return await self.pide("GET", "discos/e", rol=rol)

    def guardados(self):
        """Ningún disco de un punto sin su punto, y ninguno borrado que se use."""
        assert not self.sql("SELECT 1 FROM puntos_disco2 WHERE punto NOT IN(SELECT id FROM puntos)")
        usados = [x[0] for x in self.sql("SELECT volumen FROM puntos UNION ALL SELECT volumen FROM puntos_disco2 WHERE volumen<>'' UNION ALL SELECT disco2 FROM escritorios WHERE disco2<>''")]
        assert len(usados) == len(set(usados)), usados
        assert not [v for v in usados if self.sql("SELECT 1 FROM sobrantes WHERE volumen=?", v)], (usados, self.sql("SELECT * FROM sobrantes"))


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
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,disco2,disco2_gb,tocado)"
            " VALUES('e','Puesto',4,4,'debian13xfce','u','vdi-e',1024,1,'aislada','apagado',1,'linux','vdi-e-d',5,2)")
    AJENA.append(a.abrir_sesion(a.crear_persona("ajena", "Ajena", "B", "alumno", cifrada="externa$$")[0]))


async def principal(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        sesiones["ajena"] = AJENA[0]
        carpeta = datos / "discos-de-prueba"
        carpeta.mkdir()
        (carpeta / "vdi-e").write_text("A1")
        (carpeta / "vdi-e-d").write_text("A2")
        async with abierto(cliente, datos, sesiones) as p:
            assert (await p.ver())["segundo"] == 5
            uno = await p.punto("Uno", "alumno")
            assert (await p.ver())["puntos"][0]["segundo"] == 5
            p.guardados()
            # Denegado: quien no lo ve no sabe que existe.
            await p.pide("GET", "discos/e", rol="ajena", estado=404)
            await p.volver(uno, "ajena", 404)
            await p.pide("GET", "discos/e", rol=None, estado=401)

            # Vuelven los dos a la vez.
            p.escribir("B1", "B2")
            await p.volver(uno, "alumno")
            assert p.discos() == ("A1", "A2", 5), p.discos()
            p.guardados()
            # Lo de justo antes queda en un punto que también lleva los dos.
            (antes,) = p.sql("SELECT id FROM puntos WHERE tipo='red'")[0]
            await p.volver(antes)
            assert p.discos() == ("B1", "B2", 5), p.discos()

            # Un punto antiguo, sin fila: el segundo disco se queda como está.
            p.sql("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco) VALUES('viejo','e','Antiguo','vdi-viejo',1,'mano',1,0)")
            p.archivo("vdi-viejo").write_text("V1")
        async with abierto(cliente, datos, sesiones) as p:
            assert ["segundo" in x for x in (await p.ver())["puntos"] if x["id"] == "viejo"] == [False]
            await p.volver("viejo")
            assert p.discos() == ("V1", "B2", 5), p.discos()
            p.guardados()

            # Quitado después del punto: vuelve. Ampliado (otro tamaño): vuelve el de entonces.
            await p.pide("POST", "equipos/e", {"disco2": 0})
            assert p.discos()[1:] == (None, 0)
            await p.volver(uno)
            assert p.discos() == ("A1", "A2", 5), p.discos()
            await p.pide("POST", "equipos/e", {"disco2": 0})
            await p.pide("POST", "equipos/e", {"disco2": 9})
            await p.volver(uno)
            assert p.discos() == ("A1", "A2", 5), p.discos()
            p.guardados()

            # Cuota: que vuelva un disco quitado o más pequeño cuenta como ampliar.
            await p.pide("POST", "equipos/e", {"disco2": 0})
            p.sql("INSERT INTO cuotas VALUES('persona','4','{\"disco\":3}')")
            await p.volver(uno, "alumno", 409)
            assert p.discos()[1:] == (None, 0)
            p.sql("DELETE FROM cuotas")

            # Sin segundo disco al guardar: al volver se quita, y antes se guarda el que hay.
            sin = await p.punto("Sin segundo")
            assert "segundo" not in await p.ver()
            await p.pide("POST", "equipos/e", {"disco2": 7})
            assert [x["segundo"] for x in (await p.ver())["puntos"] if x["id"] == sin] == [0]
        async with abierto(cliente, datos, sesiones) as p:  # el motor simulado lo crea al arrancar
            p.escribir("C1", "C2")
            p.sql("DELETE FROM puntos WHERE tipo='red'")
            p.sql("UPDATE escritorios SET tocado=NULL WHERE id='e'")  # aunque no conste usado, su contenido no se pierde
            await p.volver(sin)
            assert p.discos() == ("A1", None, 0), p.discos()
            p.guardados()
            (red,) = p.sql("SELECT id FROM puntos WHERE tipo='red'")[0]
            await p.volver(red)
            assert p.discos() == ("C1", "C2", 7), p.discos()

            # Restaurar a la plantilla no toca el segundo disco, y el punto de antes lleva los dos.
            p.sql("DELETE FROM puntos WHERE tipo='red'")
            p.sql("UPDATE escritorios SET tocado=3 WHERE id='e'")
            (v2,) = p.sql("SELECT disco2 FROM escritorios WHERE id='e'")[0]
            await p.pide("POST", "escritorios/e/restaurar", {})
            assert p.sql("SELECT disco2,disco2_gb FROM escritorios WHERE id='e'") == [(v2, 7)]
            (red,) = p.sql("SELECT id FROM puntos WHERE tipo='red'")[0]
            p.archivo(v2).write_text("después")
            await p.volver(red)
            assert p.discos() == ("C1", "C2", 7), p.discos()
            p.guardados()

            # Un punto de un disco que aún no se ha creado: vuelve vacío y del mismo tamaño.
            await p.pide("POST", "equipos/e", {"disco2": 0})
            await p.pide("POST", "equipos/e", {"disco2": 3})
            nunca = await p.punto("Sin estrenar")
            assert p.sql("SELECT volumen,gb FROM puntos_disco2 WHERE punto=?", nunca) == [("", 3)]
            await p.volver(uno)
            await p.volver(nunca)
            assert p.discos()[2] == 3 and p.uno("SELECT disco2 FROM escritorios WHERE id='e'"), p.discos()
            p.guardados()

            # Borrar un punto de en medio suelta solo lo suyo.
            medio = await p.punto("Medio")
            del_uno = p.uno("SELECT volumen FROM puntos_disco2 WHERE punto=?", uno)
            await p.pide("DELETE", f"discos/e/puntos/{uno}")
            assert not p.sql("SELECT 1 FROM puntos_disco2 WHERE punto=?", uno)
            fin = asyncio.get_running_loop().time() + 40
            while p.archivo(del_uno).exists() or p.sql("SELECT 1 FROM sobrantes"):
                assert asyncio.get_running_loop().time() < fin, ("se borra", p.sql("SELECT * FROM sobrantes"))
                await asyncio.sleep(.2)
                await p.pide("GET", "estado")
            p.guardados()
            assert medio

            # Cortes: el portal cae guardando y volviendo. O los dos discos o ninguno.
            for x in p.sql("SELECT id FROM puntos"):
                await p.pide("DELETE", f"discos/e/puntos/{x[0]}")
            await p.pide("POST", "equipos/e", {"disco2": 0})
            await p.pide("POST", "equipos/e", {"disco2": 4})
        async with abierto(cliente, datos, sesiones) as p:
            p.escribir("D1", "D2")
            firme = await p.punto("Firme")
            p.escribir("E1", "E2")
        for vez in range(12):
            async with abierto(cliente, datos, sesiones) as p:
                antes = p.discos()
                envio = asyncio.ensure_future(p.volver(firme) if vez % 2 else p.punto(f"Corte {vez}"))
                await asyncio.sleep(random.random() / 40)
                p.proceso.kill()
                await p.proceso.wait()
                await asyncio.gather(envio, return_exceptions=True)
            async with abierto(cliente, datos, sesiones) as p:
                assert p.discos() in (antes, ("D1", "D2", 4)), (vez, antes, p.discos())
                p.guardados()
                assert p.sql("SELECT count(*) FROM puntos WHERE tipo='mano' AND id NOT IN(SELECT punto FROM puntos_disco2)") == [(0,)]
                for x in p.sql("SELECT id FROM puntos WHERE id<>?", firme):
                    await p.pide("DELETE", f"discos/e/puntos/{x[0]}")
                p.escribir("E1", "E2")

        # Borrar el escritorio del todo no deja ningún disco de sus puntos.
        async with abierto(cliente, datos, sesiones) as p:
            p.sql("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":0}')")
            suyos = [x[0] for x in p.sql("SELECT volumen FROM puntos_disco2 WHERE volumen<>''")]
            assert suyos
            await p.pide("DELETE", "escritorios/e")
            fin = asyncio.get_running_loop().time() + 40
            while p.sql("SELECT 1 FROM escritorios") or p.sql("SELECT 1 FROM sobrantes") or any(p.archivo(v).exists() for v in suyos):
                assert asyncio.get_running_loop().time() < fin, ("se borra todo", p.sql("SELECT * FROM sobrantes"))
                await asyncio.sleep(.2)
                await p.pide("GET", "estado")
            assert not p.sql("SELECT 1 FROM puntos_disco2")
    print("segundo disco en los puntos: bien")


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)


if __name__ == "__main__":
    asyncio.run(main())
