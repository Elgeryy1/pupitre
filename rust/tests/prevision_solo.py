"""La previsión de disco: permisos por rol, sin datos, con historial y el aviso, que sale una vez."""
import asyncio
from contextlib import closing
import datetime
import json
import os
import sqlite3

import aiohttp
from solo_base import ROLES, Falso, portales, rust
from pruebas import servicios

os.environ["VDI_PRUEBA_CUIDADO_MS"] = "100"
G = 1 << 30
TABLA = "CREATE TABLE prevision_disco(dia TEXT PRIMARY KEY, total INTEGER NOT NULL, libre INTEGER NOT NULL) WITHOUT ROWID"
# El motor simulado dice que quedan 100 GB de 1000 (en bytes).
TOTAL, LIBRE = 10**12, 10**11


async def ver(cliente, base, ficha, estado=200):
    h = {"Cookie": "vdi_sesion=" + ficha} if ficha else {}
    async with cliente.get(base + "/api/servidor/prevision", headers=h) as r:
        assert r.status == estado, (r.status, estado, await r.text())
        return await r.json()


def con_historial(dias, al_dia):
    """Puntos hasta ayer: cada día se ocupan `al_dia` bytes más."""
    def preparar(a):
        a.hacer(TABLA)
        hoy = datetime.date.today()
        for i in range(1, dias + 1):
            a.hacer("INSERT INTO prevision_disco VALUES(?,?,?)", str(hoy - datetime.timedelta(days=i)), TOTAL, LIBRE + i * al_dia)
    return preparar


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        # Recién puesto: permisos y «aún no hay datos».
        async with portales() as (_, _, datos, sesiones):
            async with rust(datos) as base:
                for rol in ROLES:
                    await ver(cliente, base, sesiones[rol], 200 if rol == "admin" else 403)
                await ver(cliente, base, None, 401)
                x = await ver(cliente, base, sesiones["admin"])
                assert x["texto"] == "Aún no hay datos para calcularlo." and x["dias"] is None, x

        # Diez días creciendo 10 GB al día: quedan menos de 14 y se avisa.
        smtp = await servicios.Smtp().abrir()
        try:
            async with portales(con_historial(10, 10 * G)) as (_, _, datos, sesiones):
                correo = {"servidor": "127.0.0.1", "puerto": smtp.puerto, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test", "ca": ""}
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    db.execute("INSERT OR REPLACE INTO ajustes VALUES('correo',?)", (json.dumps(correo),))
                    db.execute("UPDATE personas SET correo='jefa@centro.test', avisos=1 WHERE rol='admin'")
                    db.commit()
                async with rust(datos) as base:
                    for _ in range(100):
                        if smtp.cartas:
                            break
                        await asyncio.sleep(0.05)
                    await asyncio.sleep(1)
                    x = await ver(cliente, base, sesiones["admin"])
                    assert x["texto"] == "A este ritmo se llena en unos 8 días." and x["dias"] == 8, x
                    assert len(x["puntos"]) == 11 and x["puntos"][-1]["libre"] == LIBRE - 5 * G, x
                    assert len(smtp.cartas) == 1, smtp.cartas
                    assert "se llena en" in str(smtp.cartas[0]), smtp.cartas[0]
                with closing(sqlite3.connect(datos / "portal.db")) as db:
                    filas = db.execute("SELECT texto,avisado FROM problemas WHERE clave='disco_prevision'").fetchall()
                    assert len(filas) == 1 and filas[0][1], filas
                    assert db.execute("SELECT COUNT(*) FROM prevision_disco").fetchone()[0] == 11
        finally:
            await smtp.cerrar()
        print("Previsión de disco: bien")


asyncio.run(principal())
