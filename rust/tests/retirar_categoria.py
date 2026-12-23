"""Baja de una categoría con un administrador, otra de nombre parecido y recursos compartidos."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust


def preparar(a):
    for c in ("otra","otras"):
        a.hacer("INSERT INTO categorias VALUES(?,?,'')",c,c.title())
        a.hacer("INSERT INTO grupos VALUES(?,'A','')",c)
        a.hacer("INSERT INTO compartido VALUES('plantilla','base','grupo',?)",c+"/A")
        a.hacer("INSERT INTO cuotas VALUES('grupo',?,'{}')",c+"/A")
        a.ajustar(f"politica:{c}:docente",{"largo":12})
    a.crear_persona("ana","Ana","A","alumno",categoria="otra",cifrada="externa$$")
    a.crear_persona("doc","Doc","A","docente",categoria="otra",cifrada="externa$$")
    a.crear_persona("jefa","Jefa","A","admin",categoria="otra",cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','base','lista',0,6)")
    a.hacer("INSERT INTO lti_plataformas(id,nombre,activa,emisor,cliente,ajustes,categoria,creado) VALUES('p','Centro',1,'emisor','cliente','{}','otra',1)")
    a.ajustar("papelera",dict(categorias={"otra":5,"otras":2}))
    a.ajustar("mantenimiento",{"categorias":["otra","otras"],"global":False,"texto":""})
    for id in (4,5,6,7):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,'base',?,?,1024,1,'aislada','apagado',0)",str(id),"E",id,str(id),"vdi-"+str(id))


async def probar(cliente,fallo):
    async with portales(preparar) as (a,original,datos,sesiones):
        ruta=datos/"portal.db"
        if fallo:
            with closing(sqlite3.connect(ruta)) as db:
                db.executescript("CREATE TRIGGER rechazo BEFORE DELETE ON categorias BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            async def post(cat,nombre,cod,rol="admin"):
                return await igual(cliente,original,base,sesiones,rol,"POST",f"categorias/{cat}/borrar",dict(confirma=nombre),cod)
            await post("general","General",409)
            await post("otra","Otra",403,"gestor")
            await post("otra","otra",400)
            await post("nada","Nada",404)
            van=await igual(cliente,original,base,sesiones,"admin","GET","categorias/otra/arrastre",estado=200)
            assert van==await post("otra","Otra",202)
            assert van["personas"]==2 and van["administradores"]==1 and van["escritorios"]==2
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}
            async with cliente.post(base+"/api/personas",headers=h,json=dict(usuario="nuevo",nombre="Nuevo",rol="alumno",categoria="otra")) as r:
                assert r.status==409,r.status
            if not fallo:
                for _ in range(50):
                    async with cliente.get(base+"/api/categorias",headers=h) as r:
                        if not any(x["id"]=="otra" for x in await r.json()):
                            break
                    await asyncio.sleep(.1)
                else:
                    raise AssertionError("La baja no terminó en segundo plano.")
        if fallo:
            async with rust(datos):
                pass
            with closing(sqlite3.connect(ruta)) as db:
                assert db.execute("SELECT aviso FROM bajas WHERE tipo='categoria'").fetchone()[0]
                assert db.execute("SELECT categoria FROM lti_plataformas").fetchone()==("otra",)
                assert db.execute("SELECT COUNT(*) FROM cuotas").fetchone()==(2,)
                db.execute("DROP TRIGGER rechazo")
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT id FROM categorias ORDER BY id").fetchall()==[("general",),("otras",)]
            assert db.execute("SELECT id,categoria,grupo FROM personas WHERE id>4").fetchall()==[(7,"general","")]
            assert db.execute("SELECT dueno FROM escritorios ORDER BY dueno").fetchall()==[(4,),(7,)]
            assert db.execute("SELECT dueno FROM plantillas WHERE id='base'").fetchone()==(1,)
            assert db.execute("SELECT clave FROM cuotas").fetchall()==[("otras/A",)]
            assert db.execute("SELECT valor FROM compartido WHERE objeto='base'").fetchall()==[("otras/A",)]
            assert db.execute("SELECT clave FROM ajustes WHERE clave LIKE 'politica:%'").fetchall()==[("politica:otras:docente",)]
            for k,esperado in (("papelera",{"otras":2}),("mantenimiento",["otras"])):
                assert json.loads(db.execute("SELECT valor FROM ajustes WHERE clave=?",[k]).fetchone()[0])["categorias"]==esperado
            assert db.execute("SELECT activa,categoria FROM lti_plataformas").fetchall()==[(0,"")]
            assert not db.execute("SELECT * FROM bajas").fetchall()
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
            assert registro(db)==registro(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente,True)
        await probar(cliente,False)


asyncio.run(principal())
