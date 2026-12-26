"""Quien tiene algo pendiente no abre ninguna conexión en directo, y al cambiar el dueño de un despliegue
quien lo dejaba pierde también lo que tenía abierto."""
import asyncio

import aiohttp
from solo_base import portales, rust

EXTRA = {}
DIRECTAS = ("escritorios/e/aula", "escritorios/e/pantalla", "escritorios/e/sonido",
            "escritorios/e/emision/pantalla", "entradas/e/rdp")


def preparar(a):
    for usuario, rol in (("relevo", "docente"), ("pendiente", "alumno")):
        i = a.crear_persona(usuario, usuario.title(), "A", rol, cifrada="externa$$")[0]
        EXTRA[usuario] = (i, a.abrir_sesion(i))
    a.hacer("UPDATE personas SET cambiar=1 WHERE usuario='pendiente'")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible) VALUES('d','Redes',3,'general',1,1)")
    a.hacer("INSERT INTO despliegue_para VALUES('d','grupo','general/A')")
    for i, dueno, d in (("e", 4, "d"), ("p", EXTRA["pendiente"][0], "")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue) "
                "VALUES(?,?,?,?,'debian13xfce',?,?,1024,1,'aislada','listo',0,?)", i, i, dueno, dueno, "u-" + i, "vdi-" + i, d)


async def probar():
    async with portales(preparar) as (_, _, datos, sesiones):
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, rust(datos) as url:
            def cab(ficha):
                return {"Origin": url, "Cookie": "vdi_sesion=" + ficha}

            async def abrir(ficha, ruta):
                try:
                    return await cliente.ws_connect(url + "/api/" + ruta, headers=cab(ficha)), 101
                except aiohttp.WSServerHandshakeError as e:
                    return None, e.status

            async def pedir(ficha, ruta, datos):
                async with cliente.post(url + "/api/" + ruta, headers=cab(ficha), json=datos) as r:
                    return r.status, await r.text()

            for ruta in DIRECTAS:
                ws, estado = await abrir(EXTRA["pendiente"][1], ruta.replace("/e/", "/p/"))
                assert ws is None and estado == 403, (ruta, estado)

            viejo, estado = await abrir(sesiones["docente"], "escritorios/e/aula")
            assert viejo is not None, estado
            await asyncio.wait_for(viejo.receive_str(), 5)
            ws, estado = await abrir(EXTRA["relevo"][1], "escritorios/e/aula")
            assert ws is None, "quien aún no es responsable no entra"

            c, t = await pedir(sesiones["admin"], "despliegues/d/dueno", {"persona": EXTRA["relevo"][0]})
            assert c == 200, (c, t)

            async def hasta_que_se_cierre():
                async for _ in viejo:
                    pass
            await asyncio.wait_for(hasta_que_se_cierre(), 10)
            ws, estado = await abrir(sesiones["docente"], "escritorios/e/aula")
            assert ws is None, "quien lo dejó sigue entrando"
            c, t = await pedir(sesiones["docente"], "escritorios/e/apagar", {})
            assert c in (403, 404), (c, t)
            ws, estado = await abrir(EXTRA["relevo"][1], "escritorios/e/aula")
            assert ws is not None, estado
            await ws.close()


if __name__ == "__main__":
    asyncio.run(probar())
    print("Relevo y pendientes: bien")
