"""Lo que no miraban las pruebas de recursos, redes y suplencias: escritorios ocultos, peticiones a la vez y bajas en cadena."""
import asyncio
from collections import Counter
from contextlib import closing
import datetime
import sqlite3
import sys
import time

import aiohttp
from fichas_entradas import preparar as fichas
from solo_base import portales, rust


def preparar(a):
    fichas(a)
    a.hacer("INSERT INTO compartido VALUES('recurso','memoria','todos','')")


def dia(n):
    return f"{datetime.date.today()+datetime.timedelta(days=n)}"


def pedido(**k):
    return {**dict(recurso="memoria",ambito="escritorio",objeto="e",fecha=dia(3),desde="10:00",hasta="11:00"),**k}


def cliente_de(cliente,base,sesiones):
    async def pedir(rol,metodo,ruta,datos=None,estado=None,ficha=None):
        h={"Origin":base,"Cookie":"vdi_sesion="+(ficha or sesiones[rol])}
        async with cliente.request(metodo,base+"/api/"+ruta,headers=h,json=datos) as r:
            x=await r.json()
            assert estado is None or r.status==estado,(rol,metodo,ruta,datos,r.status,x)
            pedir.ficha=r.cookies["vdi_sesion"].value if "vdi_sesion" in r.cookies else None
            return r.status,x
    return pedir


def leer(datos,sql,*args):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        return db.execute(sql,args).fetchall()


async def ocultos(cliente):
    """Lo que está en la papelera o te oculta tu docente no existe tampoco al reservar. Python sí lo deja."""
    async with portales(preparar) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            pedir=cliente_de(cliente,base,sesiones)
            nada=await pedir("alumno","POST","reservas",pedido(objeto="noexiste"),404)
            assert nada[1]=={"error":"Ese escritorio no existe."},nada
            mal=[]
            for rol,i in (("alumno","p"),("alumno","f"),("alumno","s"),("gestor","p"),("admin","p")):
                r=await pedir(rol,"POST","reservas",pedido(objeto=i))
                if r!=nada:
                    mal.append((rol,i,r))
            assert not mal,mal
            await pedir("alumno","POST","reservas",pedido(),200)
            await pedir("gestor","POST","reservas",pedido(objeto="f",fecha=dia(4)),200)      # quien lo gobierna sí lo ve
            await pedir("docente","POST","reservas",pedido(objeto="g",fecha=dia(5)),404)     # codocente: ni aquí ni en Python
        assert leer(datos,"SELECT persona,objeto FROM reservas ORDER BY id")==[(4,"e"),(2,"f")]


async def a_la_vez(cliente):
    def datos_de_carrera(a):
        preparar(a)
        a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',3,1,1,5)")
        a.hacer("INSERT INTO compartido VALUES('recurso','lic','todos','')")
        a.hacer("INSERT INTO docencia VALUES(3,'A')")
        a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('e','lic')")
    async with portales(datos_de_carrera) as (a,_,datos,sesiones):
        maximo=a.uno("SELECT maximo FROM reglas ORDER BY prioridad LIMIT 1")["maximo"]
        assert 0<maximo<8
        async with rust(datos) as base:
            pedir=cliente_de(cliente,base,sesiones)
            async def tanda(l):
                return Counter(x[0] for x in await asyncio.gather(*(pedir(*x) for x in l)))
            # El tope de reservas de una persona, y la misma reserva repetida.
            assert await tanda([("alumno","POST","reservas",pedido(fecha=dia(3+n))) for n in range(8)])=={200:maximo,409:8-maximo}
            igual=pedido(recurso="lic",ambito="grupo",objeto="general/A",puestos=1)
            assert await tanda([("docente","POST","reservas",igual)]*8)=={200:1,409:7}
            # Nadie se queda reservado en un recurso que se borra entretanto.
            r=await tanda([("docente","POST","reservas",{**igual,"fecha":dia(4+n)}) for n in range(6)]
                +[("admin","DELETE","recursos/lic")]+[("docente","POST","reservas",{**igual,"fecha":dia(12+n)}) for n in range(6)])
            assert set(r)<={200,404},r
            await pedir("docente","POST","reservas",igual,404)
        for sql in ("SELECT * FROM reservas WHERE recurso='lic'","SELECT * FROM usa WHERE recurso='lic'","SELECT * FROM compartido WHERE tipo='recurso' AND objeto='lic'"):
            assert leer(datos,sql)==[],sql
        assert len(leer(datos,"SELECT * FROM reservas"))==maximo


def con_redes(a):
    """Dos personas llegaron a «general» desde «otra» con su red personal puesta: 4, alumno, y 7, de administración, que aún está allí."""
    preparar(a)
    a.crear_persona("jefa","Jefa","B","admin",categoria="otra",cifrada="externa$$")
    t=time.time()
    for i,clase,dueno,cat,grupo in ((1,"personal",4,"otra",""),(2,"personal",7,"otra",""),(3,"personal",5,"otra",""),(4,"grupo",2,"otra","B"),(5,"personal",6,"general","")):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,creado) VALUES(?,?,?,?,?,?,?,1)",i,f"R{i}",clase,dueno,cat,grupo,f"10.100.{i}.0/24")
        a.hacer("INSERT INTO compartido VALUES('red',?,'persona','4')",str(i))
    for n,(e,red) in enumerate((("e",1),("e",4),("g",3),("l",5))):
        a.hacer("INSERT INTO tarjetas(escritorio,red,orden,numero) VALUES(?,?,?,?)",e,red,n,n+2)
    for n,(persona,ambito,objeto) in enumerate(((4,"escritorio","e"),(5,"escritorio","g"),(2,"grupo","otra/B"),(6,"escritorio","l")),1):
        a.hacer("INSERT INTO reservas VALUES(?,?,'memoria','R',?,'general',?,?,1024,?,?,10,0,?)",n,f"s{n}",persona,ambito,objeto,t+86400,t+90000,t)
        a.hacer("INSERT INTO recados VALUES(?,?,?,'Hola')",n,persona,t)


async def esperar(pedir,rol,ruta,i):
    """La base es del portal mientras corre: se pregunta por la API."""
    for _ in range(100):
        if all(x["id"]!=i for x in (await pedir(rol,"GET",ruta,estado=200))[1]):
            return
        await asyncio.sleep(.1)
    raise AssertionError("La baja no terminó.")


async def cadena(cliente):
    async with portales(con_redes) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            pedir=cliente_de(cliente,base,sesiones)
            await pedir("admin","POST","categorias/otra/borrar",dict(confirma="Otra"),202)
            await esperar(pedir,"admin","categorias","otra")
        # Se va lo de la categoría. La red personal de quien sigue en el centro, no.
        redes=leer(datos,"SELECT id,dueno,categoria FROM redes ORDER BY id")
        assert redes==[(1,4,"general"),(2,7,"general"),(5,6,"general")],redes
        assert leer(datos,"SELECT escritorio,red FROM tarjetas ORDER BY 1,2")==[("e",1),("l",5)]
        assert leer(datos,"SELECT objeto FROM compartido WHERE tipo='red' ORDER BY 1")==[("1",),("2",),("5",)]
        assert leer(datos,"SELECT id FROM reservas ORDER BY id")==[(1,),(4,)]
        assert leer(datos,"SELECT persona FROM recados WHERE persona=5")==[]


async def persona(cliente):
    async with portales(con_redes) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            pedir=cliente_de(cliente,base,sesiones)
            await pedir("admin","POST","personas/6/ver-como",{},200)
            vista=pedir.ficha
            await pedir(None,"GET","cuota",estado=200,ficha=vista)
            await pedir("gestor","POST","personas/6/borrar",dict(escritorios=True),202)
            # Quien la miraba no se queda con una sesión de nadie.
            await pedir(None,"GET","cuota",estado=401,ficha=vista)
            await pedir(None,"POST","volver",{},401,ficha=vista)
            await esperar(pedir,"gestor","personas",6)
        for sql in ("SELECT 1 FROM redes WHERE dueno=6","SELECT 1 FROM tarjetas WHERE red=5","SELECT 1 FROM reservas WHERE persona=6 OR objeto='l'",
                    "SELECT 1 FROM recados WHERE persona=6","SELECT 1 FROM compartido WHERE tipo='red' AND objeto='5'","SELECT 1 FROM suplencias"):
            assert leer(datos,sql)==[],sql
        assert len(leer(datos,"SELECT 1 FROM redes"))==4 and len(leer(datos,"SELECT 1 FROM reservas"))==3


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        for prueba in (ocultos,a_la_vez,cadena,persona):
            if not sys.argv[2:] or prueba.__name__ in sys.argv[2:]:
                await prueba(cliente)


asyncio.run(principal())
