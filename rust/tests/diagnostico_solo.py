"""«¿Por qué no me va?»: qué dice de cada escritorio, quién puede pedirlo, cuántas veces y que no cambia nada. Solo existe en Rust."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3
import sys

import aiohttp
from aula_solo import examen, gente
from solo_base import portales, rust


def preparar(a):
    gente(a)
    a.hacer("UPDATE escritorios SET estado='apagado' WHERE id='o'")        # si no, el cupo de «alumno» no deja sitio a otro
    for i, ram, estado in (("mio", 1024, "listo"), ("parado", 1024, "apagado"), ("enorme", 900000, "apagado")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,4,4,'base',?,?,?,1,'aislada',?,0)",
                i, i.title(), i, "vdi-" + i, ram, estado)


async def agente(lee, escribe):
    while linea := await lee.readline():
        o = json.loads(linea)
        escribe.write((json.dumps({"return": o["arguments"]["id"] if o["execute"] == "guest-sync" else {}}) + "\n").encode())
        await escribe.drain()


async def pantalla(lee, escribe):
    escribe.close()


async def maquina(datos, uuid, con_agente=True, con_pantalla=True):
    l = []
    for carpeta, si, atiende in (("agentes", con_agente, agente), ("pantallas", con_pantalla, pantalla)):
        (datos / carpeta).mkdir(exist_ok=True)
        if si:
            l.append(await asyncio.start_unix_server(atiende, datos / carpeta / uuid))
    return l


def foto(datos):
    with closing(sqlite3.connect(f"file:{datos / 'portal.db'}?mode=ro", uri=True)) as db:
        return [db.execute(q).fetchall() for q in ("SELECT id,estado,aviso,visto,tocado FROM escritorios ORDER BY id", "SELECT * FROM registro", "SELECT * FROM conexiones ORDER BY id")]


async def pedir(c, url, sesion, ruta, datos=None, esperado=200, origen=None):
    h = {"Origin": origen or url}
    if sesion:
        h["Cookie"] = "vdi_sesion=" + sesion
    async with c.post(url + "/api/" + ruta, headers=h, json=datos or {}) as r:
        d = await r.json()
        assert r.status == esperado, (ruta, r.status, d)
        return d


def pasos(d):
    return {p["id"]: (p["como"], p["texto"]) for p in d["pasos"]}


async def mirar(c, url, sesion, i, esperado=200):
    return await pedir(c, url, sesion, f"escritorios/{i}/diagnostico", esperado=esperado)


def sin_direcciones(d):
    t = json.dumps(d)
    assert not re.search(r"://|\b\d{1,3}(\.\d{1,3}){3}\b|/tmp|vdi-|pantallas/", t), t


async def en_marcha(c):
    async with portales(preparar) as (a, _, datos, s):
        antes = foto(datos)
        async with rust(datos) as url:
            alumno, admin = s["alumno"], s["admin"]
            servidores = await maquina(datos, "mio")
            d = await mirar(c, url, alumno, "mio")
            p = pasos(d)
            assert [p[x][0] for x in ("portal", "escritorio", "pantalla", "agente", "clase")] == ["bien"] * 5, p
            assert d["propio"] and "servidor" not in p and "navegador" in d["permitidos"], d
            sin_direcciones(d)
            p = pasos(await mirar(c, url, admin, "mio"))
            assert "Memoria disponible" in p["servidor"][1], p
            # Parado: con sitio y sin él.
            p = pasos(await mirar(c, url, alumno, "parado"))
            assert p["escritorio"] == ("mal", "Está parado. Pulsa «Iniciar».") and "agente" not in p and "pantalla" not in p, p
            p = pasos(await mirar(c, url, alumno, "enorme"))
            assert p["escritorio"][0] == "mal" and "No queda memoria" in p["escritorio"][1], p
            for x in servidores:
                x.close()
        assert foto(datos) == antes, ("la prueba ha cambiado algo", antes, foto(datos))
        async with rust(datos) as url:
            # Sin agente ni pantalla detrás: lo dice, y no lo da por bueno.
            for carpeta in ("agentes", "pantallas"):
                (datos / carpeta / "mio").unlink(missing_ok=True)
            p = pasos(await mirar(c, url, s["alumno"], "mio"))
            assert p["agente"][0] == "aviso" and p["pantalla"][0] == "mal", p
            # La clase parada se dice a quien no puede teclear.
            await pedir(c, url, s["docente"], "aula/bloquear", {"ambito": {"tipo": "grupo", "valor": "general/A"}})
            p = pasos(await mirar(c, url, s["alumno"], "mio"))
            assert p["clase"][0] == "mal" and "ha parado la clase" in p["clase"][1], p


async def quien(c):
    async with portales(preparar) as (a, _, datos, s):
        async with rust(datos) as url:
            # Quien no lo ve no sabe ni que existe: la misma respuesta que uno inventado.
            no = await mirar(c, url, s["alumno"], "m", 404)
            assert no == await mirar(c, url, s["alumno"], "o", 404), no     # suyo, pero en un despliegue oculto
            assert no == await mirar(c, url, s["alumno"], "noexiste", 404) == {"error": "Ese escritorio no existe."}, no
            await mirar(c, url, None, "mio", 401)
            await pedir(c, url, s["alumno"], "escritorios/mio/diagnostico", esperado=403, origen="http://otra.es")
            # Quien da la clase puede con los de su alumnado.
            d = await mirar(c, url, s["docente"], "mio")
            assert not d["propio"], d
            # Tope de repeticiones por persona.
            for _ in range(6):
                await mirar(c, url, s["alumno"], "mio")
            d = await mirar(c, url, s["alumno"], "mio", 429)
            assert "Espera un minuto" in d["error"], d
            await mirar(c, url, s["gestor"], "mio")


async def limitado(c):
    def parar(a):
        preparar(a)
        a.hacer("INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('mantenimiento',?)", json.dumps({"global": True, "categorias": []}))
    async with portales(parar) as (_, _, datos, s):
        async with rust(datos) as url:
            # El alumnado no entra; administración sí, y ve por qué no se inicia.
            await mirar(c, url, s["alumno"], "parado", 401)
            p = pasos(await mirar(c, url, s["admin"], "parado"))
            assert p["portal"][0] == "aviso" and "mantenimiento" in p["escritorio"][1], p
    sesiones = {}

    def con_examen(a):
        preparar(a)
        examen(a)
        sesiones["examinada"] = a.abrir_sesion(10)
    async with portales(con_examen) as (_, _, datos, s):
        async with rust(datos) as url:
            # Quien está en un examen que no deja usar otros.
            p = pasos(await mirar(c, url, sesiones["examinada"], "y"))
            assert p["clase"][0] == "mal" and "examen «Final»" in p["clase"][1], p


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        await en_marcha(c)
        await quien(c)
        await limitado(c)
    print("Diagnóstico: bien")

if __name__ == "__main__":
    asyncio.run(main())
