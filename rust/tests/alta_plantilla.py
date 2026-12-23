"""Alta de plantillas y recuperación de una copia interrumpida."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust


def preparar_portal(a, motor):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("UPDATE escritorios SET estado='listo',so='linux',video='vga' WHERE id='e'")
    a.hacer("UPDATE escritorios SET estado='listo',so='win11' WHERE id='g'")
    motor.nuevo("vdi-base", dentro=b"base")
    for id in ("e", "f", "g"):
        motor.nuevo(f"vdi-{id}", "vdi-base", dentro=id.encode())
    motor.vivos.update(("e", "g"))
    motor.uso.update({"vdi-e": "e", "vdi-g": "g"})


async def esperar(a, id, estado):
    for _ in range(250):
        if a.escritorio(id)["estado"] == estado:
            return
        await asyncio.sleep(.02)
    raise AssertionError(a.escritorio(id))


async def comparar(cliente):
    motor = Falso()
    async with portales(lambda a: preparar_portal(a, motor), motor) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            async def post(rol="docente", cod=202, **cambios):
                d = {"escritorio": "e", "nombre": " Con  GIMP ", "detalle": " Para clase "}
                return await igual(cliente, original, base, sesiones, rol, "POST", "plantillas", d | cambios, cod)
            await post("alumno", 403)
            await post(None, 401)
            await post("docente", 404, escritorio="g")
            await post("gestor", 404, escritorio="falta")
            await post("admin", 409, escritorio="f")
            await post("admin", 409, escritorio="g")
            await post(cod=400, nombre=" ")
            await post(cod=400, detalle="x" * 141)
            await igual(cliente, original, base, sesiones, "admin", "POST", "cuotas",
                        {"ambito": "persona", "clave": "3", "cuota": {"plantillas": 0}}, 200)
            await post(cod=409)
            await igual(cliente, original, base, sesiones, "admin", "POST", "cuotas",
                        {"ambito": "persona", "clave": "3", "cuota": {"plantillas": 1}}, 200)
            assert await post() == {"ok": True}
            await esperar(a, "e", "apagado")
            await post(cod=409)
            await igual(cliente, original, base, sesiones, "docente", "POST", "escritorios/f/encender", {}, 200)
            await esperar(a, "f", "listo")
            cuota = await post(cod=409, escritorio="f")
            assert cuota["error"].startswith("Has llegado a tu máximo de 1 plantilla.")

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            sql = ("SELECT nombre,detalle,estado,dueno,equipo,nvram,windows FROM plantillas "
                   "WHERE nombre='Con GIMP'")
            def plantilla(bd):
                n, d, estado, dueno, equipo, nvram, windows = bd.execute(sql).fetchone()
                return n, d, estado, dueno, json.loads(equipo), nvram, windows
            assert plantilla(a.db) == plantilla(db)
            assert db.execute("SELECT estado,aviso,encendido FROM escritorios WHERE id='e'").fetchone() == ("apagado", "", None)
            nuevo, = db.execute("SELECT id FROM plantillas WHERE nombre='Con GIMP'").fetchone()
            assert registro(db) == registro(a.db)
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["docente"], "Origin": base}
            async with cliente.get(base + f"/api/plantillas/{nuevo}/detalle", headers=h) as r:
                assert r.status == 200 and (await r.json())["dueno_nombre"] == "Docente"
            async with cliente.post(base + "/api/escritorios", headers=h, json={
                "nombre": "Copia", "plantilla": nuevo, "ram": 1024, "cpu": 1, "red": "aislada"
            }) as r:
                assert r.status == 201, await r.text()
        vol, = a.db.execute("SELECT volumen FROM plantillas WHERE nombre='Con GIMP'").fetchone()
        assert motor.dentro[vol] == b"basee" and vol not in motor.base


async def recuperacion(cliente):
    motor = Falso()
    async with portales(lambda a: preparar_portal(a, motor), motor) as (_, _, datos, sesiones):
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            db.executescript("""
                CREATE TRIGGER fallo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Guarda la plantilla%'
                BEGIN SELECT RAISE(ABORT,'fallo de registro'); END;
            """)
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            async with cliente.post(base + "/api/plantillas", headers=h,
                                    json={"escritorio": "e", "nombre": "Fallará"}) as r:
                assert r.status == 500 and "fallo de registro" not in await r.text()
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT estado FROM escritorios WHERE id='e'").fetchone() == ("listo",)
            assert not db.execute("SELECT 1 FROM plantillas WHERE nombre='Fallará'").fetchone()
            db.executescript("""
               DROP TRIGGER fallo;
               UPDATE escritorios SET estado='guardando', firmware='uefi', nvram='vdi-origen-vars.fd' WHERE id='e';
               INSERT INTO plantillas(id,nombre,volumen,estado,creado,nvram)
                   VALUES('rota','Rota','vdi-plantilla-rota.qcow2','guardando',0,'vdi-rota-vars.fd');
               INSERT INTO compartido VALUES('plantilla','rota','todos','');
            """)
        async with rust(datos):
            pass
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not db.execute("SELECT 1 FROM plantillas WHERE id='rota'").fetchone()
            assert not db.execute("SELECT 1 FROM compartido WHERE tipo='plantilla' AND objeto='rota'").fetchone()
            assert db.execute("SELECT estado,aviso FROM escritorios WHERE id='e'").fetchone() == (
                "listo", "Se interrumpió el guardado de la plantilla.")
            assert set(db.execute("SELECT volumen FROM sobrantes")) >= {
                ("vdi-plantilla-rota.qcow2",), ("vdi-rota-vars.fd",)}
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            async with cliente.post(base + "/api/plantillas", headers=h,
                                    json={"escritorio": "e", "nombre": "Recuperada"}) as r:
                assert r.status == 202, await r.text()
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            id, equipo, nvram = db.execute(
                "SELECT id,equipo,nvram FROM plantillas WHERE nombre='Recuperada'"
            ).fetchone()
            assert json.loads(equipo)["firmware"] == "uefi"
            assert nvram.startswith(f"vdi-plantilla-{id}-") and nvram.endswith("-vars.fd")
            assert db.execute("SELECT nvram FROM escritorios WHERE id='e'").fetchone() == ("vdi-origen-vars.fd",)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await comparar(cliente)
        await recuperacion(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
