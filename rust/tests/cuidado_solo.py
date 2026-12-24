"""Compara la parte «cuidado» (6 rutas, avisos SMTP, comprobación y estado) frente a Python."""
import asyncio
from contextlib import closing
import json
import sqlite3
import time

import aiohttp
from solo_base import Falso, ROLES, igual, portales, registro, rust
from pruebas import servicios


def preparar(a):
    # Dos problemas: uno vigente («mal») y uno en espera que todavía no debe salir
    ahora = time.time()
    a.hacer(
        "INSERT INTO problemas VALUES('disco_lleno','mal','El disco casi lleno.','Libera sitio.',0,1,?,NULL,NULL)",
        ahora - 100,
    )
    a.hacer(
        "INSERT INTO problemas VALUES('copia_nunca','ojo','Sin copias automáticas.','Actívalas.',0,0,?,NULL,NULL)",
        ahora - 50,
    )
    a.hacer(
        "INSERT INTO problemas VALUES('futuro','mal','Aún esperando.','Espera.',600,1,?,NULL,NULL)",
        ahora - 10,
    )
    a.hacer(
        "INSERT INTO comprobaciones VALUES(?,?,?,?,?,?)",
        ahora - 3600, "bien", "Todo funciona.", 1.5, "admin", "escritorio",
    )
    a.hacer(
        "INSERT OR IGNORE INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('debian13xfce','Debian','base-debian13.qcow2','lista',1,1,'{\"so\":\"linux\"}')"
    )


async def principal():
    m = Falso()
    m.nuevo("base-debian13.qcow2")

    smtp = await servicios.Smtp().abrir()
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with portales(preparar, m) as (a, original, datos, sesiones):
                async with rust(datos) as base:
                    # 1. Permisos por rol y sin sesión en las 6 rutas
                    rutas = (
                        ("GET", "version", None),
                        ("GET", "cuidado", None),
                        ("POST", "cuidado/avisos", {"callado": True}),
                        ("POST", "cuidado/avisos/probar", {}),
                        ("POST", "cuidado/comprobacion", {"activa": True, "hora": "06:30"}),
                        ("POST", "cuidado/comprobar", {}),
                    )
                    for rol in (None, "alumno", "docente", "gestor"):
                        esperado = 401 if rol is None else 403
                        for metodo, ruta, cuerpo in rutas:
                            await igual(cliente, original, base, sesiones, rol, metodo, ruta, cuerpo, esperado)

                    # 2. GET /api/version y HEAD /api/version
                    v = await igual(cliente, original, base, sesiones, "admin", "GET", "version", estado=200)
                    assert v["version"] == "0.9.0" and v["esquema"] == 5
                    for url in (original, base):
                        async with cliente.head(url + "/api/version", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                            assert r.status == 200

                    # 3. GET /api/cuidado y GET /api/estado (campo cuidado)
                    c = await igual(cliente, original, base, sesiones, "admin", "GET", "cuidado", estado=200)
                    assert [x["clave"] for x in c["problemas"]] == ["disco_lleno", "copia_nunca"]
                    assert c["comprobacion"] == {"activa": True, "hora": "06:30", "copia": True}
                    assert c["correo"]["servidor"] is False and c["correo"]["callado"] is False

                    for rol in ROLES:
                        async with cliente.get(original + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones[rol]}) as rp, \
                                   cliente.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones[rol]}) as rr:
                            ep, er = await rp.json(), await rr.json()
                            assert ep.get("cuidado") == er.get("cuidado"), (rol, ep.get("cuidado"), er.get("cuidado"))
                            if rol == "admin":
                                assert er["cuidado"]["sin_correo"] == "servidor"
                                assert [x["clave"] for x in er["cuidado"]["problemas"]] == ["disco_lleno"]
                            else:
                                assert "cuidado" not in er

                    # 4. POST /api/cuidado/avisos/probar sin servidor de correo -> 409 (también sin cuerpo)
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos/probar", {}, 409)
                    resp = []
                    for url in (original, base):
                        async with cliente.post(url + "/api/cuidado/avisos/probar", headers={"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"], "Content-Type": "application/json"}, data=b"") as r:
                            resp.append((r.status, await r.json()))
                    assert resp[0] == resp[1] and resp[0][0] == 409, resp

                    # 5. POST /api/cuidado/avisos: validaciones 400 y cambios válidos
                    for malo in ({}, {"persona": 2, "recibe": True}, {"persona": "1", "recibe": True}, {"persona": 1, "recibe": 1}, {"persona": 999, "recibe": True}):
                        await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos", malo, 400)
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos", {"persona": 1, "recibe": False}, 200)
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos", {"callado": True}, 200)
                    # Con callado=True, sin_correo es ""
                    async with cliente.get(original + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as rp, \
                               cliente.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as rr:
                        assert (await rp.json())["cuidado"] == (await rr.json())["cuidado"]
                        assert (await rr.json())["cuidado"]["sin_correo"] == ""
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos", {"callado": False}, 200)

                    # 6. POST /api/cuidado/comprobacion: validaciones 400 y persistencia
                    for malo in (
                        {},
                        {"activa": 1, "hora": "06:30"},
                        {"activa": True, "hora": "25:00"},
                        {"activa": True, "hora": "6:30"},
                        {"activa": True, "hora": "06:60"},
                        {"activa": True, "hora": "06:30", "copia": 1},
                    ):
                        await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/comprobacion", malo, 400)
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/comprobacion", {"activa": True, "hora": "05:15", "copia": False}, 200)
                    # Omitir copia conserva False
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/comprobacion", {"activa": False, "hora": "05:16"}, 200)
                    c2 = await igual(cliente, original, base, sesiones, "admin", "GET", "cuidado", estado=200)
                    assert c2["comprobacion"] == {"activa": False, "hora": "05:16", "copia": False}

                # 7. Configurar SMTP y probar POST /api/cuidado/avisos/probar con envío real local (y fallo limpiado)
                correo_cfg = json.dumps({"servidor": "127.0.0.1", "puerto": smtp.puerto, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test", "ca": ""})
                av_mal = json.dumps({"fallo": "Antes falló", "fallo_cuando": 100.0, "espera": 9999999999.0, "fallos": 3, "ultimo": 50.0})
                for db_conn in (a.db,):
                    db_conn.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (correo_cfg,))
                    db_conn.execute("INSERT OR REPLACE INTO ajustes VALUES('avisos_correo',?)", (av_mal,))
                    db_conn.execute("INSERT OR REPLACE INTO ajustes VALUES('direccion',?)", (json.dumps("https://portal.centro.test"),))
                    db_conn.execute("UPDATE personas SET correo='admin@centro.test', avisos=0 WHERE id=1")
                    db_conn.commit()
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (correo_cfg,))
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('avisos_correo',?)", (av_mal,))
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('direccion',?)", (json.dumps("https://portal.centro.test"),))
                    db.execute("UPDATE personas SET correo='admin@centro.test', avisos=0 WHERE id=1")
                    # También dejamos restos de una comprobación interrumpida para probar limpieza al arrancar
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('comprobacion_marcha',?)", (json.dumps({"uuid": "u-roto", "volumenes": ["vdi-prueba-roto-g1.qcow2"]}),))
                    db.execute("INSERT OR IGNORE INTO sobrantes VALUES('vdi-prueba-roto-g1.qcow2')")
                    db.commit()
                (datos / ".prueba-huerfana.db").write_bytes(b"resto")

                async with rust(datos) as base:
                    assert not (datos / ".prueba-huerfana.db").exists()
                    # Nadie marcado -> 409 y sin_correo == "nadie"
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos/probar", {}, 409)
                    async with cliente.get(original + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as rp, \
                               cliente.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as rr:
                        assert (await rp.json())["cuidado"]["sin_correo"] == (await rr.json())["cuidado"]["sin_correo"] == "nadie"

                    # Activar avisos para admin -> envío de prueba ok (en ambos, con y sin cuerpo)
                    await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos", {"persona": 1, "recibe": True}, 200)
                    smtp.cartas.clear()
                    res_p = await igual(cliente, original, base, sesiones, "admin", "POST", "cuidado/avisos/probar", {}, 200)
                    assert res_p == {"enviados": 1, "de": 1}
                    assert len(smtp.cartas) == 2
                    smtp.cartas.clear()
                    resp = []
                    for url in (original, base):
                        async with cliente.post(url + "/api/cuidado/avisos/probar", headers={"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"], "Content-Type": "application/json"}, data=b"") as r:
                            resp.append((r.status, await r.json()))
                    assert resp[0] == resp[1] == (200, {"enviados": 1, "de": 1}), resp
                    assert len(smtp.cartas) == 2
                    for carta in smtp.cartas:
                        assert carta["para"] == ["admin@centro.test"]
                        assert carta["asunto"] == "Pupitre: aviso de prueba"
                        assert "https://portal.centro.test/#servidor" in carta["texto"]

                    # El fallo anterior de avisos_correo se limpia pero ultimo se conserva
                    c3 = await igual(cliente, original, base, sesiones, "admin", "GET", "cuidado", estado=200)
                    assert c3["correo"]["fallo"] is None and c3["correo"]["fallo_cuando"] is None and c3["correo"]["ultimo"] == 50.0

                    # 8. POST /api/cuidado/comprobar (sin cuerpo como escritorio, y copia sin copias -> 202)
                    async with cliente.post(base + "/api/cuidado/comprobar", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"], "Content-Type": "application/json"}, data=b"") as r:
                        assert r.status == 202 and await r.json() == {"ok": True}
                    for _ in range(40):
                        async with cliente.get(base + "/api/cuidado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                            x = await r.json()
                            if x["comprobando"] is None and len(x["historial"]) >= 2:
                                break
                        await asyncio.sleep(0.05)
                    assert x["comprobando"] is None
                    assert x["historial"][0]["resultado"] == "bien" and x["historial"][0]["quien"] == "admin" and x["historial"][0]["que"] == "escritorio"

                    async with cliente.post(original + "/api/cuidado/comprobar", headers={"Origin": original, "Cookie": "vdi_sesion=" + sesiones["admin"], "Content-Type": "application/json"}, data=b"") as r:
                        assert r.status == 202 and await r.json() == {"ok": True}

                    # Con cuerpo, tiene que ser un objeto
                    for malo in (b"{", b"[]", b"5"):
                        resp = []
                        for url in (original, base):
                            async with cliente.post(url + "/api/cuidado/comprobar", headers={"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"], "Content-Type": "application/json"}, data=malo) as r:
                                resp.append((r.status, await r.json()))
                        assert resp[0] == resp[1] and resp[0][0] == 400, (malo, resp)

                    async with cliente.post(base + "/api/cuidado/comprobar", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}, json={"copia": True}) as r:
                        assert r.status == 202
                    for _ in range(40):
                        async with cliente.get(base + "/api/cuidado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                            x = await r.json()
                            if x["comprobando"] is None and x["historial"][0]["que"] == "copia":
                                break
                        await asyncio.sleep(0.05)
                    assert x["historial"][0]["resultado"] == "luego" and "ninguna copia" in x["historial"][0]["texto"]

                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    assert db.execute("SELECT 1 FROM ajustes WHERE clave='comprobacion_marcha'").fetchone() is None
                    assert db.execute("SELECT 1 FROM sobrantes WHERE volumen='vdi-prueba-roto-g1.qcow2'").fetchone() is None
                    # Rust comprueba una vez más que Python: esas filas no se comparan
                    reg_py, reg_rs = ([x for x in registro(b) if x[1] != "Comprueba el servidor"] for b in (a.db, db))
                    assert reg_py == reg_rs, (reg_py, reg_rs)
    finally:
        await smtp.cerrar()


asyncio.run(principal())
