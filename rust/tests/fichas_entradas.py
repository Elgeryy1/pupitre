"""Permisos y respuesta de las fichas de entradas sin túneles de invitado."""
import asyncio
import json
from unittest.mock import patch

import aiohttp
from papelera import preparar as escritorios
from solo_base import igual, portales, rust
from vdi.partes.examen import PERMISOS, Modulo as Examen


def preparar(a):
    escritorios(a)
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible) VALUES('oculta','Oculta',2,'general',1,0)")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('otra','Otra',2,'otra',1)")
    a.hacer("INSERT INTO codocentes VALUES('otra',3)")
    a.hacer("UPDATE escritorios SET despliegue='oculta' WHERE id='f'")
    a.hacer("UPDATE escritorios SET despliegue='otra' WHERE id='g'")
    for i, dueno, estado in (("l", 6, "apagado"), ("p", 4, "papelera"), ("s", 4, "apagado")):
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
               VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,0)""",
            i, i, dueno, dueno, i, "vdi-" + i, estado,
        )
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('pieza','otra','Pieza','base',1024,1,'aislada',1)")
    a.hacer("INSERT INTO despliegue_ocultos VALUES('pieza',4)")
    a.hacer("UPDATE escritorios SET despliegue='otra',pieza='pieza' WHERE id='s'")
    a.hacer("INSERT INTO web_compartida VALUES('e',8000,2,1),('l',8080,2,1)")
    a.ajustar("entradas", {"ssh": True, "web": True})


async def compara(cliente):
    async with portales(preparar) as (_, original, datos, sesiones):
        async with rust(datos) as base:
            async def pedir(rol, i, estado=200, puertos=False):
                ruta = f"entradas/{i}" + ("/puertos" if puertos else "")
                return await igual(cliente, original, base, sesiones, rol, "GET", ruta, estado=estado)

            for rol, i, estado in (
                (None, "e", 401), ("alumno", "e", 200), ("alumno", "f", 404), ("alumno", "l", 404),
                ("alumno", "s", 404), ("alumno", "p", 404), ("gestor", "e", 200), ("gestor", "f", 200),
                ("gestor", "g", 404), ("docente", "e", 404), ("docente", "g", 200),
                ("admin", "g", 200), ("admin", "p", 404), ("admin", "nada", 404),
            ):
                await pedir(rol, i, estado)
                await pedir(rol, i, 403 if estado == 200 else estado, puertos=True)
            assert await pedir("alumno", "e") == {
                "nombre": "e", "persona": "Alumno", "propio": True, "estado": "apagado",
                "web": False, "compartida": 8000,
            }
            assert (await pedir("admin", "e"))["propio"] is False
            for rol in ("alumno", "docente", "gestor", "admin"):
                assert await pedir(rol, "companeros") == []
            await pedir(None, "companeros", 401)

            for url in (original, base):
                h = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"]}
                async with cliente.post(url + "/api/personas/4/ver-como", headers=h, json={}) as r:
                    assert r.status == 200, await r.text()
                    suplente = r.cookies["vdi_sesion"].value
                h["Cookie"] = "vdi_sesion=" + suplente
                async with cliente.get(url + "/api/entradas/e", headers=h) as r:
                    assert r.status == 200 and (await r.json())["propio"] is False
                async with cliente.get(url + "/api/entradas/f", headers=h) as r:
                    assert r.status == 404


def preparar_examen(a):
    preparar(a)
    a.hacer(
        """INSERT INTO examenes(id,titulo,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado,estado)
           VALUES('ex','Redes','Docente','grupo','general/A','A',1,60,?,'nada',1,'acabado')""",
        json.dumps(dict.fromkeys(PERMISOS, True) | {"otros": False, "red": "todo"}),
    )
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin) VALUES('ex','e',4,'Alumno',4000000000)")
    a.hacer("UPDATE escritorios SET despliegue=NULL,pieza=NULL WHERE id='s'")


async def examen(cliente):
    uso = Examen.al_usar

    def cargar_y_comprobar(modulo, *args):
        # La copia de prueba inserta el examen después de arrancar aiohttp.
        modulo.cargar()
        return uso(modulo, *args)

    with patch.object(Examen, "al_usar", cargar_y_comprobar):
        async with portales(preparar_examen) as (_, original, datos, sesiones):
            async with rust(datos) as base:
                for i, estado, puertos in (("e", 200, 403), ("s", 409, 409), ("l", 404, 404)):
                    await igual(cliente, original, base, sesiones, "alumno", "GET", f"entradas/{i}", estado=estado)
                    await igual(cliente, original, base, sesiones, "alumno", "GET", f"entradas/{i}/puertos", estado=puertos)
                for url in (original, base):
                    h = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones["alumno"]}
                    for sufijo, estado in (("", 200), ("/puertos", 409)):
                        async with cliente.head(url + "/api/entradas/e" + sufijo, headers=h) as r:
                            assert (r.status, await r.read()) == (estado, b"")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await compara(cliente)
        await examen(cliente)


if __name__ == "__main__":
    asyncio.run(principal())
