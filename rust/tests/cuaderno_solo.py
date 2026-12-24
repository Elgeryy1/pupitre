"""El cuaderno de capturas. Solo lo tiene Rust, así que no se compara con Python: se comprueba lo que promete.
Las partes «maquinas» usa libvirt con su controlador de pruebas, que no crea ninguna máquina."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time

import aiohttp
from solo_base import portales, rust


class Portal:
    def __init__(self, cliente, base, sesiones):
        self.c, self.base, self.sesiones = cliente, base, sesiones

    async def crudo(self, rol, metodo, ruta, datos=None, cabeceras=None):
        h = {"Origin": self.base, **(cabeceras or {})}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        if metodo == "POST" and datos is None:
            datos = {}
        async with self.c.request(metodo, self.base + "/api/" + ruta, headers=h, json=datos) as r:
            return r.status, r.headers, await r.read()

    async def pedir(self, rol, metodo, ruta, s=200, datos=None, **k):
        estado, _, cuerpo = await self.crudo(rol, metodo, ruta, datos, **k)
        assert estado == s, (rol, metodo, ruta, estado, cuerpo[:300])
        return json.loads(cuerpo) if cuerpo[:1] in (b"{", b"[") else cuerpo


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,3)")
    for i, nombre, estado in (("uno", "<b>Redes</b>", "listo"), ("dos", "Dos", "listo"), ("tres", "Tres", "listo"), ("quieto", "Quieto", "apagado")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,4,4,'base',?,?,1024,1,'aislada',?,0)",
                i, nombre, i, "vdi-" + i, estado)


def contar(datos, donde="1"):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute("SELECT count(*) FROM cuaderno WHERE " + donde).fetchone()[0]


def hacer(datos, sql, *args):
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(sql, args)


async def principal(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        clave = "pup_" + secrets.token_urlsafe(24)
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("INSERT INTO claves_api(huella,persona,nombre,final,creado,caduca) VALUES(?,3,'k','x',0,?)",
                       (hashlib.sha256(("api:" + clave).encode()).hexdigest(), time.time() + 3600))
            # Una clave de API (solo las tiene el profesorado) y la administración entrando como el alumno.
            ficha = secrets.token_urlsafe(32)
            huella = hashlib.sha256(ficha.encode()).hexdigest()
            db.execute("INSERT INTO sesiones VALUES(?,4,?)", (huella, time.time() + 3600))
            db.execute("INSERT INTO suplencias VALUES(?,1,?)", (huella, hashlib.sha256(sesiones["admin"].encode()).hexdigest()))
        sesiones["suplente"] = ficha

        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones)
            assert (await p.pedir("alumno", "GET", "cuaderno"))["cuadernos"] == []
            v = await p.pedir("alumno", "GET", "cuaderno/uno")
            assert v["propio"] and v["pruebas"] == [], v

            # Guardar, con y sin nota.
            uno = (await p.pedir("alumno", "POST", "cuaderno/uno"))["id"]
            nota = "  <script>alert(1)</script> \"comillas\" 'simples' &amp;\r\nsegunda línea\t.  "
            dos = (await p.pedir("alumno", "POST", "cuaderno/uno", datos={"nota": nota}))["id"]
            tres = (await p.pedir("alumno", "POST", "cuaderno/uno", datos={"nota": "tercera"}))["id"]
            estado, cab, foto = await p.crudo("alumno", "GET", f"cuaderno/uno/{uno}/imagen")
            assert estado == 200 and cab["Content-Type"] == "image/jpeg" and foto[:2] == b"\xff\xd8" and cab["Cache-Control"] == "no-store"
            l = (await p.pedir("alumno", "GET", "cuaderno/uno"))["pruebas"]
            assert [x["id"] for x in l] == [uno, dos, tres] and l[1]["nota"].startswith("<script>") and "\r" not in l[1]["nota"] and abs(l[0]["cuando"] - time.time()) < 60

            # Lo que no vale.
            r = await p.pedir("alumno", "POST", "cuaderno/quieto", 409)
            assert "parado" in r["error"], r
            for mala in ("x" * 2001, "a\x07b", 5, ["a"]):
                await p.pedir("alumno", "POST", "cuaderno/uno", 400, {"nota": mala})
                await p.pedir("alumno", "POST", f"cuaderno/uno/{uno}", 400, {"nota": mala})
            await p.pedir("alumno", "POST", "cuaderno/uno", 200, {"nota": "ñ" * 2000})
            cuarta = (await p.pedir("alumno", "GET", "cuaderno/uno"))["pruebas"][-1]["id"]
            await p.pedir("alumno", "DELETE", f"cuaderno/uno/{cuarta}")
            await p.pedir("alumno", "POST", "cuaderno/nada", 404)
            await p.pedir("alumno", "DELETE", "cuaderno/uno/nada", 404)
            await p.pedir("alumno", "POST", "cuaderno/uno/nada", 404, {"nota": "a"})
            await p.pedir("alumno", "POST", f"cuaderno/uno/{uno}/mover", 400, {"hacia": "arriba"})
            await p.pedir("alumno", "GET", "cuaderno/quieto/memoria", 404)

            # Nadie más: ni sin cuenta, ni el profesorado ni la administración, ni con las mismas direcciones.
            for metodo, ruta, datos_ in (("GET", "cuaderno", None), ("GET", "cuaderno/uno", None), ("POST", "cuaderno/uno", None),
                                         ("GET", f"cuaderno/uno/{uno}/imagen", None), ("GET", "cuaderno/uno/memoria", None)):
                await p.pedir(None, metodo, ruta, 401, datos_)
                await p.pedir("suplente", metodo, ruta, 403, datos_)
                await p.pedir(None, metodo, ruta, 403, datos_, cabeceras={"Authorization": "Bearer " + clave})
            for rol in ("admin", "gestor", "docente"):
                assert (await p.pedir(rol, "GET", "cuaderno"))["cuadernos"] == []
                v = await p.pedir(rol, "GET", "cuaderno/uno")
                assert v["pruebas"] == [] and not v["propio"], v
                await p.pedir(rol, "POST", "cuaderno/uno", 404)
                await p.pedir(rol, "GET", f"cuaderno/uno/{uno}/imagen", 404)
                await p.pedir(rol, "GET", "cuaderno/uno/memoria", 404)
                await p.pedir(rol, "POST", f"cuaderno/uno/{uno}", 404, {"nota": "mía"})
                await p.pedir(rol, "DELETE", f"cuaderno/uno/{uno}", 404)
                assert (await p.pedir(rol, "DELETE", "cuaderno/uno"))["borradas"] == 0
            # Sin venir de la propia página no se guarda.
            await p.pedir("alumno", "POST", "cuaderno/uno", 403, cabeceras={"Origin": "http://otra.invalid"})
            assert len((await p.pedir("alumno", "GET", "cuaderno/uno"))["pruebas"]) == 3

            # Orden.
            async def orden():
                return [x["id"] for x in (await p.pedir("alumno", "GET", "cuaderno/uno"))["pruebas"]]
            await p.pedir("alumno", "POST", f"cuaderno/uno/{tres}/mover", datos={"hacia": "antes"})
            assert await orden() == [uno, tres, dos]
            await p.pedir("alumno", "POST", f"cuaderno/uno/{uno}/mover", datos={"hacia": "antes"})     # ya es la primera
            await p.pedir("alumno", "POST", f"cuaderno/uno/{uno}/mover", datos={"hacia": "despues"})
            assert await orden() == [tres, uno, dos]
            await p.pedir("alumno", "POST", f"cuaderno/uno/{uno}", datos={"nota": "la de en medio"})

            # La memoria: un solo archivo, sin nada de fuera y con todo escapado.
            estado, cab, html = await p.crudo("alumno", "GET", "cuaderno/uno/memoria")
            html = html.decode()
            assert estado == 200 and cab["Content-Disposition"].startswith("attachment") and cab["Content-Type"].startswith("text/html")
            assert html.count("data:image/jpeg;base64,") == 3 and "<script" not in html and "<b>" not in html
            assert "&lt;b&gt;Redes&lt;/b&gt;" in html and "&lt;script&gt;alert(1)&lt;/script&gt; &quot;comillas&quot; &#39;simples&#39; &amp;amp;\nsegunda línea" in html
            assert "http://" not in html and "https://" not in html and "src=\"/" not in html and "<link" not in html
            assert html.index("tercera") < html.index("la de en medio") < html.index("segunda línea")

            # Topes: 40 por cuaderno y 100 por persona. Al llegar se avisa y no se borra nada.
            for _ in range(37):
                await p.pedir("alumno", "POST", "cuaderno/uno")
            r = await p.pedir("alumno", "POST", "cuaderno/uno", 409)
            assert "40" in r["error"], r
            for _ in range(40):
                await p.pedir("alumno", "POST", "cuaderno/dos")
            for _ in range(20):
                await p.pedir("alumno", "POST", "cuaderno/tres")
            r = await p.pedir("alumno", "POST", "cuaderno/tres", 409)
            assert "llenos" in r["error"], r
            x = await p.pedir("alumno", "GET", "cuaderno")
            assert sorted((c["escritorio"], c["pruebas"]) for c in x["cuadernos"]) == [("dos", 40), ("tres", 20), ("uno", 40)] and x["bytes"] > 0, x
            assert (await p.pedir("alumno", "DELETE", "cuaderno/tres"))["borradas"] == 20
            assert (await p.pedir("alumno", "DELETE", "cuaderno/dos"))["borradas"] == 40
        assert contar(datos) == 40

        # Topes de tamaño, por persona y del servidor. Sobrevive al reinicio.
        for dueno, cuanto, dice in ((4, (30 << 20) - 10, "llenos"), (3, 1 << 30, "servidor")):
            hacer(datos, "INSERT INTO cuaderno VALUES('gorda',?,'otro','x',0,1,'',?,x'00')", dueno, cuanto)
            async with rust(datos) as base:
                r = await Portal(cliente, base, sesiones).pedir("alumno", "POST", "cuaderno/dos", 409)
                assert dice in r["error"], r
            hacer(datos, "DELETE FROM cuaderno WHERE id='gorda'")

        # Durante un examen no se abre ni se guarda, tampoco en otro escritorio.
        hacer(datos, "INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',?,600,?,'{}','curso',1)",
              time.time() - 60, json.dumps({**dict.fromkeys(("portapapeles", "archivos", "sonido", "usb", "programa", "rdp", "enlace", "otros"), True), "red": "todo"}))
        hacer(datos, "INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','tres',4,'E',?,'dentro')", time.time() + 36000)
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones)
            for metodo, ruta, d in (("GET", "cuaderno", None), ("GET", "cuaderno/uno", None), ("POST", "cuaderno/uno", None), ("POST", "cuaderno/dos", None),
                                    ("POST", "cuaderno/tres", None), ("GET", f"cuaderno/uno/{uno}/imagen", None), ("GET", "cuaderno/uno/memoria", None),
                                    ("POST", f"cuaderno/uno/{uno}", {"nota": "a"}), ("POST", f"cuaderno/uno/{uno}/mover", {"hacia": "antes"}),
                                    ("DELETE", f"cuaderno/uno/{uno}", None), ("DELETE", "cuaderno/uno", None)):
                r = await p.pedir("alumno", metodo, ruta, 409, d)
                assert "Final" in r["error"], (ruta, r)
        assert contar(datos) == 40

        # Acabado el examen con el escritorio aún bloqueado: se consulta, pero ese no se captura.
        hacer(datos, "UPDATE examen_puestos SET fase='hecho',bloqueado=1")
        hacer(datos, "UPDATE examenes SET estado='hecho'")
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones)
            await p.pedir("alumno", "GET", "cuaderno/uno")
            await p.pedir("alumno", "POST", "cuaderno/tres", 409)
            await p.pedir("alumno", "POST", "cuaderno/dos")

            # Al eliminar el escritorio el cuaderno se queda. Al eliminar la cuenta se va con ella.
            await p.pedir("admin", "DELETE", "escritorios/uno")
            for _ in range(100):
                x = {c["escritorio"]: c for c in (await p.pedir("alumno", "GET", "cuaderno"))["cuadernos"]}
                if not x["uno"]["existe"]:
                    break
                await asyncio.sleep(.1)
            assert not x["uno"]["existe"] and x["uno"]["pruebas"] == 40 and x["uno"]["nombre"] == "<b>Redes</b>" and x["dos"]["existe"], x
            v = await p.pedir("alumno", "GET", "cuaderno/uno")
            assert not v["propio"] and len(v["pruebas"]) == 40
            assert b"Prueba 40" in await p.pedir("alumno", "GET", "cuaderno/uno/memoria")
            for i in ("dos", "tres", "quieto"):
                await p.pedir("admin", "DELETE", "escritorios/" + i)
            await asyncio.sleep(1)
            estado, _, cuerpo = await p.crudo("admin", "POST", "personas/4/borrar", {"confirma": "alumno"})
            assert estado in (200, 202), (estado, cuerpo)
            for _ in range(100):
                estado, _, _ = await p.crudo("alumno", "GET", "yo")
                if estado != 200 or not json.loads((await p.crudo("alumno", "GET", "yo"))[2]).get("persona"):
                    break
                await asyncio.sleep(.1)
            await asyncio.sleep(1)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            persona = db.execute("SELECT activa FROM personas WHERE id=4").fetchone()
            assert persona is None and contar(datos) == 0, (persona, contar(datos))
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def maquinas(cliente):
    """Con el motor real la captura se hace con la base suelta."""
    def linux(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET so='linux',tocado=1,estado='apagado'")
        a.hacer("UPDATE escritorios SET uuid='0a0b0c0d-3333-4222-8333-000000000001',id='e' WHERE id='uno'")
    os.environ["PUPITRE_LIBVIRT"] = "test:///default"
    async with portales(linux) as (a, _, datos, sesiones):
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones)
            await p.pedir("alumno", "POST", "cuaderno/e", 409)
            await p.pedir("alumno", "POST", "escritorios/e/encender")
            for _ in range(100):
                x = await p.pedir("alumno", "GET", "estado")
                if next(e for e in x["escritorios"] if e["id"] == "e")["estado"] == "listo":
                    break
                await asyncio.sleep(.1)
            estado, _, cuerpo = await p.crudo("alumno", "POST", "cuaderno/e", {"nota": "de la máquina"})
            print("captura con el controlador de pruebas:", estado, cuerpo.decode())
            assert estado in (200, 409), (estado, cuerpo)
            l = (await p.pedir("alumno", "GET", "cuaderno/e"))["pruebas"]
            if estado == 200:
                assert [x["nota"] for x in l] == ["de la máquina"]
                assert (await p.pedir("alumno", "GET", f"cuaderno/e/{l[0]['id']}/imagen"))[:2] == b"\xff\xd8"
            else:
                assert not l and "No hay imagen" in json.loads(cuerpo)["error"]


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        if len(sys.argv) < 3 or "principal" in sys.argv[2:]:
            await principal(c)
        if len(sys.argv) < 3 or "maquinas" in sys.argv[2:]:
            await maquinas(c)


asyncio.run(main())
