"""Con un examen en marcha, su escritorio ni se entrega ni se recoge hasta que acabe."""
import asyncio
from contextlib import closing
import json
import sqlite3
import sys
import time

import aiohttp
from entregas_resto import escribir_discos, parte_entregas, quieto, sembrar_clase
from solo_base import Falso, igual, portales, rust

PERMISOS = ("portapapeles", "archivos", "sonido", "usb", "programa", "rdp", "enlace", "otros")


def en_examen(a, limite, recoger):
    """Ana (persona 4) está dentro de un examen con «e». Se pide una entrega a su grupo."""
    permite = json.dumps({**dict.fromkeys(PERMISOS, True), "red": "todo"})
    a.hacer(
        """INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado)
           VALUES('x1','Final',3,'D','grupo','general/A','A',?,600,?,'nada','curso',1)""",
        time.time(), permite,
    )
    a.hacer(
        "INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x1','e',4,'Ana',?,'dentro')",
        time.time() + 36000,
    )
    a.hacer(
        """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite,recoger)
           VALUES('000000000001','Servidor web',3,'grupo','general/A','A','general',10,?,?)""",
        limite, recoger,
    )


def preparado(a, datos, motor):
    next(p for p in a.servicio.partes if p.__class__.__module__.endswith(".examen")).cargar()
    parte_entregas(a).t.copiar = lambda o, n: motor.nuevo(n, dentro=motor.dentro[o])
    escribir_discos(datos, {"vdi-e-g1.qcow2": b"apuntes", "vdi-e-d2.qcow2": b"datos",
                            "vdi-e-vars.fd": b"efi", "vdi-e2-g1.qcow2": b"de luis"})


def mirar(datos, sql, *valores):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql, valores).fetchall()


async def entregar_en_examen(cliente):
    motor, gente = Falso(), {}

    def preparar(a):
        sembrar_clase(a, gente, motor)
        en_examen(a, time.time() + 3600, 0)

    async with portales(preparar, motor) as (a, original, datos, sesiones):
        sesiones.update(gente)
        preparado(a, datos, motor)
        async with rust(datos) as base:
            ruta = "entregas/000000000001/entregar"
            await igual(cliente, original, base, sesiones, "alumno", "POST", ruta, {"escritorio": "e"}, 409)
            # Quien no está en el examen entrega como siempre.
            await igual(cliente, original, base, sesiones, "luis", "POST", ruta, {"escritorio": "e2"}, 202)
            await quieto(a)
        # La base de Rust solo se puede leer con su portal parado.
        assert not mirar(datos, "SELECT 1 FROM maquinas_turno WHERE persona=4")
        assert not mirar(datos, "SELECT 1 FROM maquinas_entregadas WHERE persona=4")
        assert mirar(datos, "SELECT estado FROM escritorios WHERE id='e'") == [("listo",)]


async def recoger_en_examen(cliente):
    motor, gente = Falso(), {}

    def preparar(a):
        sembrar_clase(a, gente, motor)
        en_examen(a, time.time() - 5, 1)

    de_ana = "SELECT 1 FROM maquinas_entregadas WHERE persona=4"
    async with portales(preparar, motor) as (a, original, datos, sesiones):
        preparado(a, datos, motor)
        await parte_entregas(a).tarea()
        await asyncio.sleep(0.5)
        assert not a.uno(de_ana), "Python no recoge un escritorio en examen"
        async with rust(datos):
            await asyncio.sleep(7)
        assert mirar(datos, "SELECT 1 FROM maquinas_entregadas WHERE persona=5"), "el plazo sí se ha repasado"
        assert not mirar(datos, de_ana), "Rust ha recogido un escritorio en pleno examen"
        assert mirar(datos, "SELECT aviso FROM maquinas_turno WHERE persona=4") == [("",)]
        # Al acabar el examen, lo que esperaba se recoge.
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("UPDATE examen_puestos SET fase='hecho'")
        async with rust(datos):
            await asyncio.sleep(7)
        assert mirar(datos, de_ana), "después del examen no se ha recogido"


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        for f in (entregar_en_examen, recoger_en_examen):
            if not sys.argv[2:] or f.__name__ in sys.argv[2:]:
                await f(cliente)
                print(f.__name__, "bien")


if __name__ == "__main__":
    asyncio.run(principal())
