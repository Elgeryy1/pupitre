"""Listado de entradas por grupo y despliegue con el servicio apagado."""
import asyncio
from urllib.parse import urlencode

import aiohttp

from papelera import preparar as escritorios
from solo_base import ROLES, igual, portales, retener, rust


def preparar(a):
    escritorios(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios VALUES(4,'B')")
    a.hacer("UPDATE escritorios SET nombre='Áula (1)' WHERE id='e'")
    a.hacer("UPDATE escritorios SET nombre='Aula 1',so='win11' WHERE id='f'")
    a.hacer("INSERT INTO web_compartida VALUES('e',8080,3,1)")
    for i, borrando in (("d", 0), ("baja", 1), ("ajeno", 0)):
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,borrando) "
                "VALUES(?,?,2,'general',1,?)", i, i, borrando)
    retener(a, "baja")
    a.hacer("INSERT INTO codocentes VALUES('d',3)")
    a.hacer("INSERT INTO codocentes VALUES('baja',3)")
    a.hacer("UPDATE escritorios SET despliegue='d',nombre='🍐' WHERE id='g'")


async def probar():
    async with portales(preparar) as (_, original, datos, sesiones):
        async with rust(datos) as base, aiohttp.ClientSession() as cliente:
            async def lista(rol, tipo=None, valor="", estado=200, puerto=""):
                ruta = f"entradas/clase{puerto}?" + urlencode({"tipo": tipo, "valor": valor})
                return await igual(cliente, original, base, sesiones, rol, "GET", ruta, estado=estado)

            for rol in (*ROLES, None):
                cod = 401 if rol is None else 403 if rol == "alumno" else 200
                ficha = await lista(rol, "grupo", "general/A", cod)
                if cod == 200:
                    assert not ficha["ssh"] and not ficha["web"]
                    filas = {e["id"]: e for e in ficha["escritorios"]}
                    assert set(filas) == {"e", "f"} and filas["e"]["compartida"] == 8080
                    assert filas["e"]["linux"] and not filas["f"]["linux"]
                    assert (filas["e"]["ssh"], filas["f"]["ssh"]) == ("e", "f")
            assert len((await lista("docente", "grupo", "general/B"))["escritorios"]) == 2
            assert not (await lista("gestor", "grupo", "otra/B"))["escritorios"]
            fila, = (await lista("docente", "despliegue", "d"))["escritorios"]
            assert (fila["id"], fila["ssh"]) == ("g", "ajena.g")
            for tipo, valor, cod in (("despliegue", "baja", 409), ("despliegue", "ajeno", 404),
                                     ("despliegue", "falta", 404), ("otro", "d", 400)):
                await lista("docente", tipo, valor, cod)
            for puerto in ("/0", "/8080", "/99999"):
                await lista("docente", "grupo", "general/A", 403, puerto=puerto)


asyncio.run(probar())
