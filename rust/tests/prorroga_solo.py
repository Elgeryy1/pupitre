"""Prorrogar un apagado por reglas: quién puede, cuántas veces, qué lo impide y que sobrevive a un corte."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import arrancar, portales

# 1 admin, 2 gestor, 3 docente, 4 alumno (grupo A), 5 ajena (categoría «otra»), 6 libre. «e» y «f» son de 4; «g», de 5.


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET estado='listo',encendido=? WHERE id IN('e','f')", time.time() - 7200)
    a.hacer("UPDATE escritorios SET apagar_tras=60 WHERE id IN('e','f')")


def filas(datos, sql, *x):
    """Con el portal parado: en marcha tiene la base para él solo."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        return db.execute(sql, x).fetchall()


async def portal(datos):
    p = await arrancar(datos)
    linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
    assert linea.startswith("Pupitre en "), linea
    return p, linea.removeprefix("Pupitre en ")


async def main():
    async with aiohttp.ClientSession() as cliente, portales(inicio) as (_, _, datos, sesiones):
        proceso = base = None

        async def pedir(rol, ruta, d=None, cod=200):
            h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
            async with cliente.request("POST" if d is not None else "GET", base + "/api/" + ruta, headers=h, json=d) as r:
                x = await r.json()
                assert r.status == cod, (rol, ruta, d, r.status, x)
                return x

        async def abrir():
            nonlocal proceso, base
            proceso, base = await portal(datos)

        async def cortar():
            proceso.kill()
            await proceso.wait()

        async def aviso(rol="alumno", i="e"):
            """El vigilante tarda un momento en volver a avisar."""
            for _ in range(60):
                x = await pedir(rol, f"equipos/{i}/aviso")
                if x["apaga"]:
                    return x
                await asyncio.sleep(.25)
            raise AssertionError("no avisa")

        def regla(prorroga, veces=None, clave="alumno", tras=None):
            return dict(categoria="general", ambito="rol", clave=clave, inactivo=None, tras=tras, prorroga=prorroga, veces=veces)

        def hora(minutos):
            return (datetime.now() + timedelta(minutes=minutos)).strftime("%H:%M")

        def guardada():
            return filas(datos, "SELECT prorroga FROM escritorios WHERE id='e'")[0][0]

        async def con_la_base(sql, *x):
            """Cambia la base con el portal cortado, y lo vuelve a arrancar."""
            await cortar()
            filas(datos, sql, *x)
            await abrir()

        async def poner(r):
            """Poner una regla da un cuarto de hora de margen: aquí se da por pasado."""
            await pedir("gestor", "apagado/regla", r)
            await con_la_base("UPDATE apagado_cambio SET cuando=0")

        await abrir()
        try:
            # Sin ninguna regla de prórroga, como siempre: el alumnado pide a su docente.
            x = await aviso()
            assert x["boton"] is None and not x["puede"] and "docente" in x["motivo"], x
            assert (await aviso("gestor"))["boton"] == "Dar 30 minutos más"
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]), 403)

            for mala in (regla(5), regla(241), regla("30"), regla(30, 0), regla(30, 11), regla(True, 1)):
                await pedir("admin", "apagado/regla", mala, 400)
            await pedir("alumno", "apagado/regla", regla(30, 2), 403)

            # «No» se dice.
            await poner(regla(0))
            x = await aviso()
            assert x["boton"] is None and "no dejan" in x["motivo"], x
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]), 403)

            await poner(regla(30, 2))
            x = await aviso()
            assert x["boton"] == "Seguir 30 minutos más" and x["puede"] and x["motivo"] is None, x
            y = await pedir("alumno", "equipos/e/apagado")
            assert y["prorroga"] == dict(minutos=30, veces=2), y
            tarjeta = next(e for e in (await pedir("alumno", "estado"))["escritorios"] if e["id"] == "e")
            assert (tarjeta["apaga"], tarjeta["apaga_por"], tarjeta["apaga_boton"]) == (x["apaga"], "tiempo", "Seguir 30 minutos más"), tarjeta

            # El de otra persona no.
            for i in ("g", "no-existe"):
                await pedir("alumno", f"equipos/{i}/seguir", {}, 404)
            await pedir("gestor", "equipos/g/seguir", {}, 404)

            # Horario que lo apaga antes de que acabe la media hora.
            await con_la_base("INSERT INTO horarios(nombre,ambito,objeto,persona,dias,apagar,hecho_apagar,creado) VALUES('Cierre','escritorio','e',1,'0123456',?,'',0)", hora(20))
            x = await aviso()
            assert x["boton"] is None and "«Cierre»" in x["motivo"], x
            e = await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]), 409)
            assert "«Cierre»" in e["error"], e
            # Mucho después de la media hora, no estorba.
            await con_la_base("UPDATE horarios SET apagar=?", hora(90))
            assert (await aviso())["boton"]
            await con_la_base("DELETE FROM horarios")

            # Una clase con reserva que necesita la memoria.
            t = time.time()
            await con_la_base("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','memoria','Clase',3,'general','grupo','general/B',16000,?,?,1,0)", t + 1200, t + 4800)
            x = await aviso()
            assert x["boton"] is None and "memoria" in x["motivo"], x
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]), 409)
            await con_la_base("UPDATE reservas SET unidades=1024")
            assert (await aviso())["boton"]
            await con_la_base("DELETE FROM reservas")

            # Su propia reserva no se cuenta dos veces.
            await con_la_base("UPDATE escritorios SET estado='apagado' WHERE id='f'")
            t = time.time()
            await con_la_base("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('p','memoria','Mía',4,'general','escritorio','e',16000,?,?,1,0)", t + 1200, t + 4800)
            x = await aviso()
            assert x["boton"], x
            await con_la_base("DELETE FROM reservas")

            # Un horario con arranque por tandas empieza antes de su hora.
            await con_la_base("UPDATE escritorios SET ram=16000 WHERE id='g'")
            await con_la_base("INSERT INTO horarios(id,nombre,ambito,objeto,persona,dias,encender,hecho_encender,creado) VALUES(7,'Abrir','escritorio','g',1,'0123456',?,'',0)", hora(45))
            assert (await aviso())["boton"]
            await con_la_base("INSERT INTO arranques VALUES('horario',7,15)")
            x = await aviso()
            assert x["boton"] is None and "memoria" in x["motivo"], x
            for sql in ("DELETE FROM horarios", "DELETE FROM arranques", "UPDATE escritorios SET ram=1024 WHERE id='g'",
                        "UPDATE escritorios SET estado='listo' WHERE id='f'"):
                await con_la_base(sql)

            # Dos pulsaciones a la vez no suman dos, y la media hora queda guardada.
            x = await aviso()
            await asyncio.gather(*(pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"])) for _ in range(2)))
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]))
            assert (await pedir("alumno", "equipos/e/aviso"))["apaga"] is None
            await cortar()
            assert guardada() == int(x["apaga"] + 1800), (guardada(), x)
            assert filas(datos, "SELECT veces FROM apagado_prorrogadas") == [(1,)]
            assert filas(datos, "SELECT count(*) FROM registro WHERE que LIKE 'Prorroga 30 minutos%'") == [(1,)]
            # Tras el corte la prórroga sigue: no avisa otra vez hasta que se acerque la nueva hora.
            await abrir()
            await asyncio.sleep(2.5)
            assert (await pedir("alumno", "equipos/e/aviso"))["apaga"] is None
            # Se acerca la nueva hora: queda una.
            await con_la_base("UPDATE escritorios SET prorroga=? WHERE id='e'", int(time.time()) + 60)
            x = await aviso()
            assert x["boton"] == "Seguir 30 minutos más", x
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]))
            await con_la_base("UPDATE escritorios SET prorroga=? WHERE id='e'", int(time.time()) + 60)
            x = await aviso()
            assert x["boton"] is None and "2 veces" in x["motivo"], x
            await pedir("alumno", "equipos/e/seguir", dict(apaga=x["apaga"]), 409)
            # El personal sigue pudiendo, y no gasta las del alumno.
            y = await aviso("gestor")
            assert y["boton"] == "Dar 30 minutos más", y
            await pedir("gestor", "equipos/e/seguir", dict(apaga=y["apaga"]))
            # Al encenderlo de nuevo, la cuenta empieza otra vez.
            await con_la_base("UPDATE escritorios SET encendido=?,prorroga=0 WHERE id='e'", time.time() - 7000)
            assert (await aviso())["boton"] == "Seguir 30 minutos más"

        finally:
            if proceso.returncode is None:
                proceso.terminate()
            await proceso.wait()


asyncio.run(main())
