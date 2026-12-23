"""Antes de retirar una plantilla se confirman las dependencias visibles."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from papelera import preparar
from plantillas_solo import Motor
from solo_base import igual, portales, registro, rust


def datos_base(a):
    preparar(a)
    a.crear_persona("externo","Externo","B","docente",categoria="otra",cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('otra','Otra','vdi-base','lista',0,3)")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Clase',7,'otra',1)")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES('p','d','Pieza','base',1024,1,'aislada','{}',1)")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(datos_base,Motor(["vdi-base","vdi-e","vdi-f","vdi-g"])) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol,r,d=None,cod=200,m="POST"):
                return await igual(cliente,original,base,sesiones,rol,m,"plantillas/"+r,d,cod)
            await pedir("admin","sin-plantilla/detalle",cod=404,m="GET")
            await pedir("admin","debian13xfce",cod=409,m="DELETE")
            await pedir("docente","base/detalle",cod=404,m="GET")
            await pedir("alumno","base/editar",{},403)
            for d in (dict(activa=0),dict(nombre="  "),dict(detalle="a"*141),dict(detalle=None)):
                await pedir("gestor","base/editar",d,400)
            await pedir("gestor","base/editar",dict(nombre="   Aula  2 ",activa=False,detalle=" Linux "))
            await pedir("gestor","base/editar",dict(activa=True,detalle=""))
            await pedir("gestor","base/compartir",dict(lista=["todos"]),400)
            todos=dict(con="todos")
            await pedir("gestor","base/compartir",dict(lista=[todos]),403)
            await pedir("admin","base/compartir",dict(lista=[todos]))
            await pedir("gestor","base/compartir",dict(lista=[todos,dict(con="grupo",valor="general/A")]))
            for invalido in ("3",4,7,999):
                await pedir("gestor","base/dueno",dict(dueno=invalido),400)
            await pedir("gestor","base/dueno",dict(dueno=3))
            det=await pedir("docente","base/detalle",m="GET")
            assert len(det["compartido"])==2 and det["otros"]==3 and det["despliegues_otros"]==1
            await pedir("docente","base",cod=409,m="DELETE")
            await pedir("admin","base/dueno",dict(dueno=7))
            assert not (await pedir("admin","base/detalle",m="GET"))["compartido"]
            await pedir("gestor","base/detalle",cod=404,m="GET")
            await pedir("admin","base",cod=409,m="DELETE")
            for d in (dict(arrastrar=1),dict(arrastrar=3),dict(arrastrar=3,despliegues=2)):
                await pedir("admin","base/borrar",d,409)
            await pedir("admin","base/borrar",dict(arrastrar=3,despliegues=1))
            for _ in range(100):
                if all(a.escritorio(i)["estado"]=="papelera" for i in "efg"):
                    break
                await asyncio.sleep(.01)
            await pedir("admin","base/detalle",cod=404,m="GET")
            assert (await igual(cliente,original,base,sesiones,"admin","POST","papelera/1/restaurar",{},200))["escritorios"]==3
            await pedir("admin","base/detalle",m="GET")
            await pedir("docente","otra",m="DELETE")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT id,estado,dueno,nombre,detalle,activa FROM plantillas ORDER BY id","SELECT id,estado FROM escritorios ORDER BY id","SELECT tipo,objeto,lote FROM papelera","SELECT * FROM compartido ORDER BY objeto"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


asyncio.run(principal())
