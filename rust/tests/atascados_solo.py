"""«Atascados en este paso», que Python no tiene: quién lo ve, qué distingue y desde cuándo cuenta. Las comprobaciones son
las de verdad, contra escritorios de mentira."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from practicas_solo import crit, dos, hechos, poner, practica, reparto
from solo_base import rust


def con(a,comun):
    (comun/"si").write_text("")
    (comun/"e").write_text("nada")
    hechos(a)
    practica(a,"p",3,[crit(1,"archivo",ruta=str(comun/"si")),crit(2,"archivo",ruta=str(comun/"e"),contiene="bien"),crit(3,"orden",orden="echo no",salida="si",oculto=True)])
    a.hacer("DELETE FROM practica_repartos WHERE id IN('rdoc','rciego')")
    reparto(a,"r","p",creado=300,por=10)


async def cambia(p,*ordenes):
    """Solo en la base de Rust, que para eso tiene que estar parado."""
    p.quieto=True
    await p.proceso.__aexit__(None,None,None)
    with closing(sqlite3.connect(p.datos/"portal.db")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        res=[db.execute(sql,args).fetchall() for sql,*args in ordenes]
    p.proceso=rust(p.datos)
    p.base=await p.proceso.__aenter__()
    p.quieto=False
    return res[-1]


async def principal(cliente):
    async with dos(cliente,con,{"a4":{},"a6":{},"a8":{}},al_final=False) as p:
        async def pide(rol,reparto="r"):
            estado,_,x=await p.crudo(1,rol,"GET",f"repartos/{reparto}/atascados")
            return estado,json.loads(x)

        async def ver():
            estado,x=await pide("docente")
            assert estado==200 and set(x)=={"titulo","atascados","parados","sin_comprobar","terminados"},(estado,x)
            return x

        def nombres(l):
            return [q["persona"] for q in l]

        async def comprueba(rol):
            await p.pide(rol,"POST","repartos/r/comprobar",{},202)
            await p.quieta_propia(rol,"r")

        # Solo quien lleva esa clase
        for rol,cod in (("docente",200),("codo",200),("admin",200),("alumno",403),("libre",403),(None,401),("vecino",404)):
            assert (await pide(rol))[0]==cod,(rol,cod,await pide(rol))
        assert (await pide("docente","nada"))[0]==404

        # Nada comprobado no es «no avanza», y un escritorio parado se dice aparte
        x=await ver()
        assert x["atascados"]==[] and x["terminados"]==0,x
        assert set(nombres(x["sin_comprobar"]))=={4,6} and {8,10}<=set(nombres(x["parados"])),x
        assert all(q["punto"] is None and "visto" not in q for q in x["sin_comprobar"]),x

        await comprueba("alumno")
        x=await ver()
        q,=x["atascados"]
        assert (q["persona"],q["punto"]["n"],q["lleva"],q["visto"],q["ayuda"],q["escritorio"])==(4,2,0,0,False,"a4"),q
        assert "nota" not in json.dumps(x) and "salida" not in json.dumps(x),x

        # Pasa el tiempo (y el portal se reinicia): volver a comprobar sin avanzar no pone el reloj a cero
        await cambia(p,("UPDATE practica_avances SET desde=desde-600,visto=visto-600",))
        x=await ver()
        assert (x["atascados"][0]["lleva"],x["atascados"][0]["visto"])==(10,10),x
        await comprueba("alumno")
        await comprueba("libre")
        await cambia(p,("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(6,'a6',1)",))
        x=await ver()
        assert [(q["persona"],q["lleva"],q["visto"],q["ayuda"]) for q in x["atascados"]]==[(4,10,0,False),(6,0,0,True)],x

        # Parado su escritorio, ya no consta como atascado, pero se sabe en qué punto estaba
        await cambia(p,("UPDATE escritorios SET estado='apagado' WHERE id='a4'",))
        x=await ver()
        q=next(q for q in x["parados"] if q["persona"]==4)
        assert q["punto"]["n"]==2 and nombres(x["atascados"])==[6],x
        await cambia(p,("UPDATE escritorios SET estado='listo' WHERE id='a4'",))

        # Al avanzar sale de la lista; si se estropea después, cuenta desde entonces
        (p.comun/"e").write_text("bien")
        await comprueba("alumno")
        x=await ver()
        assert x["terminados"]==1 and nombres(x["atascados"])==[6],x
        (p.comun/"e").write_text("mal")
        await comprueba("alumno")
        q=next(q for q in (await ver())["atascados"] if q["persona"]==4)
        assert (q["punto"]["n"],q["lleva"])==(2,0),q

        # La corrección del docente también cuenta, con los criterios ocultos
        (p.comun/"e").write_text("bien")
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[6]),202)
        await p.calma("r")
        x=await ver()
        libre=next((q for q in x["atascados"] if q["persona"]==6),None)
        assert libre and libre["punto"]["n"]==3 and libre["punto"]["texto"]=="Criterio 3",x

        # Al actualizar la práctica se vuelve a contar, y al quitar el reparto no queda nada
        await p.pide("docente","POST","repartos/r/actualizar",{},200)
        x=await ver()
        assert x["atascados"]==[] and set(nombres(x["sin_comprobar"]))=={4,6},x
        await comprueba("alumno")
        await p.pide("docente","DELETE","repartos/r",estado=200)
        assert (await pide("docente"))[0]==404
        assert await cambia(p,("SELECT COUNT(*) FROM practica_avances",))==[(0,)]
    print("atascados: bien")


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)


if __name__=="__main__":
    asyncio.run(main())
