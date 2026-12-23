"""Prueba el segundo plano de cuidado: .estado.json, avisos SMTP sin datos de alumnos y recuperación de fallo SMTP."""
import asyncio
from contextlib import closing
import json
import os
import socket
import sqlite3
import time

import aiohttp
from solo_base import Falso, portales, rust
from pruebas import servicios

# Intervalo rápido en depuración para no esperar 30 s en las pruebas.
os.environ["VDI_PRUEBA_CUIDADO_MS"] = "100"


def puerto_cerrado():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def preparar(a):
    ahora = time.time()
    # Alumna y escritorio con error cuyo nombre y dueño no deben aparecer en ningún correo.
    ana = a.crear_persona("anabel", "Anabel Secreta", "A", "alumno", cifrada="externa$$")[0]
    a.hacer(
        "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,aviso,creado) "
        "VALUES('e-secreto','Practica secreta',?,'debian13xfce','u-ana','vdi-e-secreto-g1.qcow2',1024,1,'internet','error','Fallo de Anabel',1)",
        ana,
    )
    a.hacer(
        "INSERT OR IGNORE INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) "
        "VALUES('debian13xfce','Debian','base-debian13.qcow2','lista',1,1,'{\"so\":\"linux\"}')"
    )
    a.hacer("UPDATE personas SET correo='jefa@centro.test', avisos=1 WHERE id=1")
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('direccion',?)", json.dumps("https://portal.centro.test"))
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('copias',?)", json.dumps({"activa": True, "desde": ahora}))
    a.hacer(
        "INSERT OR REPLACE INTO ajustes VALUES('copias_ultima',?)",
        json.dumps({"cuando": ahora, "ok": False, "texto": "No se ha leído el disco de Anabel"}),
    )
    # Dejamos el problema de escritorio en error ya maduro (> 300 s) para que salga en el primer correo junto a copia_fallo.
    a.hacer(
        "INSERT INTO problemas VALUES('error','mal','Hay 1 escritorio con un error.','Mira en «Escritorios».',300,1,?,NULL,NULL)",
        ahora - 400,
    )


async def principal():
    m = Falso()
    m.nuevo("base-debian13.qcow2")
    smtp = await servicios.Smtp().abrir()
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with portales(preparar, m) as (_a, _original, datos, sesiones):
                # 1. Envío real a SMTP local sin datos personales + comprobación de .estado.json
                correo_ok = json.dumps({
                    "servidor": "127.0.0.1",
                    "puerto": smtp.puerto,
                    "cifrado": "no",
                    "usuario": "",
                    "remitente": "portal@centro.test",
                    "ca": "",
                })
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (correo_ok,))
                    db.commit()

                async with rust(datos) as base:
                    # 1a. .estado.json escrito atómicamente con salud superada
                    estado_ruta = datos / ".estado.json"
                    estado_json = {}
                    for _ in range(60):
                        if estado_ruta.exists():
                            estado_json = json.loads(estado_ruta.read_text("utf-8"))
                            if estado_json.get("listo"):
                                break
                        await asyncio.sleep(0.05)
                    assert not (datos / ".estado.json.nuevo").exists()
                    assert estado_json["version"] == "0.9.0", estado_json
                    assert estado_json["esquema"] == 5, estado_json
                    assert isinstance(estado_json["pid"], int) and estado_json["pid"] > 0
                    assert estado_json["listo"] is True
                    assert estado_json["fallo"] == "", estado_json
                    assert estado_json["pantallas"] == 0
                    assert estado_json["trabajos"] == 0
                    assert abs(time.time() - estado_json["cuando"]) < 30

                    # 1b. Correo automático al SMTP local sin nombres de alumnos ni escritorios
                    for _ in range(60):
                        if smtp.cartas:
                            break
                        await asyncio.sleep(0.05)
                    assert len(smtp.cartas) == 1, smtp.cartas
                    carta = smtp.cartas[0]
                    assert carta["para"] == ["jefa@centro.test"]
                    todo = json.dumps(carta, ensure_ascii=False).lower()
                    for prohibido in ("anabel", "secreta", "e-secreto"):
                        assert prohibido not in todo, (prohibido, carta)
                    assert "1 escritorio con un error" in todo, carta
                    assert "copia de seguridad ha fallado" in todo, carta
                    assert "https://portal.centro.test/#servidor" in todo, carta

                    async with cliente.get(base + "/api/cuidado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                        assert r.status == 200
                        ficha = await r.json()
                    assert ficha["correo"]["fallo"] is None
                    assert ficha["correo"]["ultimo"] is not None

                # 2. Fallo de SMTP anotado en GET /api/cuidado y recuperación automática al arreglarlo
                cerrado = puerto_cerrado()
                correo_mal = json.dumps({
                    "servidor": "127.0.0.1",
                    "puerto": cerrado,
                    "cifrado": "no",
                    "usuario": "",
                    "remitente": "portal@centro.test",
                    "ca": "",
                })
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    db.execute("DELETE FROM problemas")
                    db.execute("DELETE FROM ajustes WHERE clave='avisos_correo'")
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (correo_mal,))
                    db.commit()

                async with rust(datos) as base:
                    ficha = {}
                    for _ in range(80):
                        async with cliente.get(base + "/api/cuidado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                            assert r.status == 200
                            ficha = await r.json()
                        if ficha["correo"]["fallo"]:
                            break
                        await asyncio.sleep(0.05)
                    assert ficha["correo"]["fallo"] and "no responde" in ficha["correo"]["fallo"], ficha["correo"]
                    assert ficha["correo"]["fallo_cuando"] is not None

                # Restauramos el SMTP bueno y ponemos espera=0 para comprobar la recuperación en segundo plano
                smtp.cartas.clear()
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (correo_ok,))
                    fila = db.execute("SELECT valor FROM ajustes WHERE clave='avisos_correo'").fetchone()
                    av = json.loads(fila[0])
                    assert av["fallos"] >= 1 and av["espera"] > time.time()
                    av["espera"] = 0
                    db.execute("UPDATE ajustes SET valor=? WHERE clave='avisos_correo'", (json.dumps(av),))
                    db.commit()

                async with rust(datos) as base:
                    ficha = {}
                    for _ in range(80):
                        async with cliente.get(base + "/api/cuidado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                            assert r.status == 200
                            ficha = await r.json()
                        if ficha["correo"]["fallo"] is None and ficha["correo"]["ultimo"] is not None:
                            break
                        await asyncio.sleep(0.05)
                    assert ficha["correo"]["fallo"] is None, ficha["correo"]
                    assert ficha["correo"]["fallo_cuando"] is None, ficha["correo"]
                    assert ficha["correo"]["ultimo"] is not None, ficha["correo"]
                    assert len(smtp.cartas) == 1, smtp.cartas
    finally:
        await smtp.cerrar()


asyncio.run(principal())
