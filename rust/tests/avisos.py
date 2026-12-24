"""Avisos y límites de velocidad frente a Python. Las tablas se comparan al final y también tras un fallo del registro."""
import asyncio
from contextlib import closing
import random
import sqlite3

import aiohttp
from papelera import preparar
from solo_base import igual, portales, registro, rust

LEJOS=4102444800


def inicio(a):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios(persona,grupo) VALUES(6,'S')")
    aviso=lambda i,donde,titulo,autor,desde=None,hasta=None,**k: a.hacer(
        "INSERT INTO avisos(id,donde,titulo,autor,desde,hasta,creado) VALUES(?,?,?,?,?,?,1)",i,donde,titulo,autor,desde,hasta)
    aviso(1,"portal","De administración",1)
    aviso(2,"portal","De la gestión",2)
    aviso(3,"portal","Del docente",3)
    aviso(4,"entrada","En la entrada",1)
    aviso(5,"portal","De otra categoría",5)
    aviso(6,"portal","Ya acabó",1,hasta=5)
    aviso(7,"portal","Aún no empieza",1,desde=LEJOS)
    aviso(8,"portal","Sin autor",None)
    for i,con,valor in ((1,"todos",""),(2,"categoria","general"),(3,"grupo","general/A"),(5,"categoria","otra"),(6,"todos",""),(7,"todos",""),(8,"rol","admin"),(8,"persona","4")):
        a.hacer("INSERT INTO compartido VALUES('aviso',?,?,?)",str(i),con,valor)


def comparar(a,datos):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert registro(db)==registro(a.db),(registro(db),registro(a.db))
        for sql in ("SELECT id,donde,titulo,texto,tono,enlace,desde,hasta,autor,abs(creado-unixepoch())<60 FROM avisos ORDER BY id",
                    "SELECT * FROM avisos_vistos ORDER BY 1,2","SELECT * FROM compartido WHERE tipo='aviso' ORDER BY 2,3,4"):
            py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
            assert py==rs,(sql,py,rs)


def pedido(**k):
    return {**dict(titulo="Hola",texto="Una línea\r\ny otra",tono="info",destinos=[dict(con="grupo",valor="general/A")]),**k}


ENLACES=("https://centro.example/a?b=1#c","HTTP://A","http://a:99","http://usuario@sitio","http://[::1]:80/x","http://[fe80::1%eth0]/","https://ñandú.example",
         "ftp://a","//a","a","https:/a","https://","https://:80","https://@","https:///a","https://a b","https://a\n","\thttps://a","https://a\u00a0b","https://a\u200bb",
         "http://[::1","http://::1]","http://[1.2.3.4]","http://x[::1]","http://[::1]x","http://[::1%]/","http://a\u2100b","http://a\uff1ab","javascript:alert(1)","https://"+"a"*493,"https://"+"a"*492,
         5,True,0,False,[],{},[1],None,"")
FECHAS=(None,"",0,-1,1,2.5,LEJOS,1e11,99999999999,True,"mañana",[])
DESTINOS=(None,[],{}, "todos",[5],[{}],[[]],[dict(con="todos")],[dict(con="todos",valor="")],[dict(con="todos",valor="x")],[dict(con="todos",valor=None)],
          [dict(con="rol",valor="alumno")],[dict(con="rol",valor="jefe")],[dict(con="categoria",valor="general")],[dict(con="categoria",valor="otra")],[dict(con="categoria",valor="nada")],
          [dict(con="categoria",valor="general/A")],[dict(con="grupo",valor="general/A")],[dict(con="grupo",valor="general/B")],[dict(con="grupo",valor="general/A/B")],[dict(con="grupo",valor="general/")],
          [dict(con="grupo",valor="general")],[dict(con="grupo",valor="otra/B")],[dict(con="grupo",valor=5)],[dict(con="persona",valor="4")],[dict(con=5,valor="")],
          [dict(con="grupo",valor="general/A")]*2,[dict(con="grupo",valor="general/A")]*101,[dict(con="grupo",valor="general/A"),dict(con="todos",valor="x")])


async def avisos(cliente):
    async with portales(inicio) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def en(rol,metodo,ruta,d=None,estado=None):
                res=[]
                for url in (original,base):
                    async with cliente.request(metodo,url+"/api/"+ruta,headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]},json=d) as r:
                        res.append((r.status,await r.json()))
                assert res[0][0]<500 and sin_hora(res[0])==sin_hora(res[1]),(rol,metodo,ruta,d,res)
                assert estado is None or res[0][0]==estado,(rol,metodo,ruta,d,res)
                return res[0][1]
            def sin_hora(r):
                return r[0],[{k:v for k,v in x.items() if k!="creado"} for x in r[1]] if isinstance(r[1],list) else r[1]
            # Alcance: qué ve, cambia y quita cada cual
            for rol in ("alumno","docente","gestor","admin"):
                await en(rol,"GET","acceso/avisos")
                for i in (3,2,4,5,8,99,999999999999):
                    await en(rol,"POST",f"acceso/avisos/{i}",pedido(titulo=f"{rol} {i}"))
                for i in range(1,9):
                    await en(rol,"POST",f"acceso/avisos/{i}/visto",{})
            for d in DESTINOS:
                await asyncio.gather(*(en(rol,"POST","acceso/avisos/3",pedido(destinos=d)) for rol in ("alumno",)))
                for rol in ("docente","gestor","admin"):
                    await en(rol,"POST","acceso/avisos",pedido(destinos=d))
            for x in ENLACES:
                await en("docente","POST","acceso/avisos/3",pedido(enlace=x))
            for x in FECHAS:
                await en("docente","POST","acceso/avisos/3",pedido(desde=x))
                await en("docente","POST","acceso/avisos/3",pedido(hasta=x))
                await en("docente","POST","acceso/avisos/3",pedido(desde=5,hasta=x))
            for k,l in dict(donde=("portal","entrada",None,5,"","otro"),tono=("ojo","mal","",None,5,[]),titulo=("  dos   palabras ","",None,5,"a"*80,"a"*81,"a\nb","a\u200bb"),
                            texto=(None,5,"","  \n ","a"*1000,"a"*1001,"ñ"*1000,"a\tb","a\u00a0b","a\r\n\r\nb","a\rb")).items():
                for x in l:
                    for rol in ("docente","admin"):
                        await en(rol,"POST","acceso/avisos/3",pedido(**{k:x}))
            # El orden de las comprobaciones con varios datos mal a la vez
            azar=random.Random(7)
            for _ in range(250):
                d=pedido(enlace=azar.choice(ENLACES),desde=azar.choice(FECHAS),hasta=azar.choice(FECHAS),destinos=azar.choice(DESTINOS),
                         titulo=azar.choice(("Vale","")),texto=azar.choice(("","a\tb")),tono=azar.choice(("info","")),donde=azar.choice(("portal","portal","entrada","x")))
                for k in azar.sample(sorted(d),azar.randint(0,7)):
                    d[k]=pedido(donde="portal",enlace="",desde=None,hasta=None)[k]
                await en(azar.choice(("docente","gestor","admin")),"POST","acceso/avisos",d)
            # Al cambiarlo se vuelve a enseñar. Solo se marca lo que le llega
            await en("admin","POST","acceso/avisos/1",pedido(destinos=[dict(con="todos",valor="")]),200)
            for rol in ("alumno","admin"):
                for i in (1,2,3,6,7,8,99):
                    await en(rol,"POST",f"acceso/avisos/{i}/visto",{},200)
                await en(rol,"POST","acceso/avisos/1/visto",{},200)
            await en("alumno","DELETE","acceso/avisos/3",estado=403)
            await en("docente","DELETE","acceso/avisos/2",estado=404)
            await en("docente","DELETE","acceso/avisos/3",estado=200)
            await en("docente","DELETE","acceso/avisos/3",estado=404)
            await en("gestor","DELETE","acceso/avisos/2")
            await en("admin","DELETE","acceso/avisos/8",estado=200)
            await en("admin","GET","acceso/avisos")
        comparar(a,datos)
        # Si no se puede anotar, no queda nada
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            antes=list(db.iterdump())
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            for metodo,ruta,d in (("POST","acceso/avisos",pedido()),("POST","acceso/avisos/1",pedido()),("DELETE","acceso/avisos/1",None),("POST","limites",dict(limites=dict(bajada=1)))):
                async with cliente.request(metodo,base+"/api/"+ruta,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]},json=d) as r:
                    assert r.status==500,(ruta,await r.text())
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("DROP TRIGGER rechazo")
            distintas=[x for x in set(antes)^set(db.iterdump()) if any(t in x for t in ('"avisos','"compartido"','"registro"','limites')) and '"averias"' not in x]
            assert not distintas,distintas


async def limites(cliente):
    async with portales(inicio) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            pide=lambda *r,**k: igual(cliente,original,base,sesiones,*r,**k)
            for rol in ("alumno","docente","gestor"):
                await pide(rol,"POST","limites",dict(limites={}),estado=403)
            valores=(None,"",0,1,10000,10001,20000,20001,1000000,1000001,-1,1.0,True,"5",[])
            for k in ("bajada","subida","practicas","lectura","escritura","iops"):
                for v in valores:
                    await pide("admin","POST","limites",dict(limites={k:v}))
            for cat in ("general","otra","nada","",None,0,5,[],["general"],{},False,True):
                for d in (dict(bajada=7,otro="x"),{},None,[],"x",dict(iops=-1)):
                    await pide("admin","POST","limites",dict(categoria=cat,limites=d))
                    await pide("admin","GET","limites",estado=200)
            await pide("admin","POST","limites",{},estado=400)
            await pide("admin","POST","limites",dict(categoria="general",limites=dict(bajada=40,lectura=0)),estado=200)
            await pide("admin","GET","limites",estado=200)
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"admin","GET","limites",estado=200)
        comparar(a,datos)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(avisos(cliente),limites(cliente))


asyncio.run(principal())
