"""Nombres de otro centro: ni se adivinan probando apodos ni los ve su gestión en un despliegue."""
import asyncio
import json
import sqlite3
import time
from contextlib import closing

import aiohttp
from solo_base import portales, rust


def mete(db, tabla, **valores):
    """Una fila con lo obligatorio relleno: aquí solo importa de quién es."""
    for _, nombre, tipo, obligada, defecto, clave in db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if nombre not in valores and (obligada or clave) and defecto is None and not (clave and tipo == "INTEGER"):
            valores[nombre] = "" if tipo == "TEXT" else 0
    db.execute(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", tuple(valores.values()))


def preparar(a):
    a.hacer("INSERT OR IGNORE INTO categorias(id,nombre) VALUES('otra','Otra')")
    i = a.crear_persona("zuriluna", "Berengaria", "B", "alumno", cifrada="externa$$")[0]
    a.hacer("UPDATE personas SET categoria='otra' WHERE id=?", i)


async def probar():
    async with portales(preparar) as (a, _, datos, sesiones):
        async with rust(datos):
            pass  # crea las tablas que solo tiene este servidor
        with closing(sqlite3.connect(datos / "portal.db", timeout=30)) as db, db:
            lejos, = db.execute("SELECT id FROM personas WHERE usuario='zuriluna'").fetchone()
            alumno, = db.execute("SELECT id FROM personas WHERE usuario='alumno'").fetchone()
            ahora = time.time()
            db.execute("INSERT OR REPLACE INTO reto_ajustes VALUES('activo','1')")
            mete(db, "retos", id="r", titulo="R", enunciado="", tipo="bandera", puntos=1, pistas="[]", preparar="", solucion="x", creado=ahora)
            mete(db, "reto_aperturas", id="a", reto="r", foto="{}", despliegue="d9", abierta=1, marcador=1, creado=ahora)
            for quien in (alumno, lejos):
                mete(db, "reto_jugadores", apertura="a", persona=quien, escritorio="e" + str(quien), normas=ahora)
            db.execute("INSERT INTO despliegues(id,nombre,categoria,creado) VALUES('d9','Mixto','general',1)")
            db.execute("INSERT INTO despliegue_para VALUES('d9','grupo','general/A')")
            db.execute("INSERT INTO despliegue_para VALUES('d9','persona',?)", (str(lejos),))
            # Otro despliegue mixto, que se quita y se ha dejado de intentar: falta un escritorio de cada centro.
            db.execute("INSERT INTO despliegues(id,nombre,categoria,creado,borrando) VALUES('d8','Se quita','general',1,1)")
            for quien, nombre in ((alumno, "Cuaderno-de-aqui"), (lejos, "Secreto-lejano")):
                mete(db, "escritorios", id=nombre, nombre=nombre, dueno=quien, creador=quien, despliegue="d8", estado="error",
                     plantilla="base", uuid=nombre, volumen="vdi-" + nombre, ram=64, cpu=1, red="aislada", so="linux", medios="{}",
                     aviso="No se ha podido eliminar: al intentarlo, el programa que mueve los escritorios deja de contestar. "
                           "No se repetirá solo. Avisa a quien administra el servidor.")
            # Al arrancar se volvería a probar y el motor simulado lo borraría: se deja como estaba.
            db.execute("CREATE TRIGGER sigue_rendido AFTER UPDATE OF aviso ON escritorios WHEN NEW.aviso='' AND OLD.aviso LIKE 'No se ha podido eliminar%' "
                       "BEGIN UPDATE escritorios SET aviso=OLD.aviso WHERE id=NEW.id; END")

        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, rust(datos) as url:
            async def pedir(rol, metodo, ruta, datos=None):
                h = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones[rol]}
                async with cliente.request(metodo, url + "/api/" + ruta, headers=h, json=datos) as r:
                    return r.status, await r.text()

            def pendiente(t):
                return next(d for d in json.loads(t)["despliegues"] if d["id"] == "d8").get("pendiente", "")

            fallos = []
            # El nombre y el usuario de alguien de otro centro: como apodo tienen que valer igual que cualquier otra palabra.
            for apodo in ("Berengaria", "zuriluna"):
                c, t = await pedir("alumno", "POST", "retos/partidas/a/apodo", {"apodo": apodo})
                if c != 200:
                    fallos.append(f"apodo {apodo}: {c} {t}")
            # El de la propia clase se sigue rechazando.
            c, t = await pedir("alumno", "POST", "retos/partidas/a/apodo", {"apodo": "soy alumno"})
            assert c == 400, (c, t)

            c, t = await pedir("admin", "GET", "estado")
            assert c == 200 and "Berengaria" in t and "Mixto" in t, (c, t[:200])
            assert "Cuaderno-de-aqui de " in pendiente(t) and "Secreto-lejano de Berengaria" in pendiente(t), pendiente(t)
            c, t = await pedir("gestor", "GET", "estado")
            assert c == 200, (c, t)
            if "Berengaria" in t or "zuriluna" in t:
                fallos.append("la gestión de un centro ve el nombre de alguien de otro")
            if "Secreto-lejano" in t or "Cuaderno-de-aqui de " not in pendiente(t) or " y 1 más." not in pendiente(t):
                fallos.append("lo que falta por borrar, para la gestión: " + pendiente(t))
            # Ni gobernándolo: crear los que faltan actuaría sobre esa persona.
            c, t = await pedir("gestor", "POST", "despliegues/d9/faltan", {})
            if c == 200 or "Berengaria" in t:
                fallos.append(f"la gestión gobierna un despliegue con gente de otro centro: {c} {t[:200]}")
            assert not fallos, "\n".join(fallos)


if __name__ == "__main__":
    asyncio.run(probar())
