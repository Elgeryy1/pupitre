"""Lo que impide iniciar un escritorio: el disco lleno y, también al crearlo, el mantenimiento."""
import asyncio
from contextlib import closing
import os
import sqlite3

import aiohttp
from papelera import preparar as con_escritorios
from solo_base import Falso, portales, rust

MARGEN=5*2**30


class Motor(Falso):
    def __init__(self):
        super().__init__()
        for i in ("base","e","f","g"):
            self.nuevo("vdi-"+i)


def inicio(a):
    con_escritorios(a)
    a.hacer("UPDATE escritorios SET so='linux'")


async def pedir(cliente,url,sesiones,rol,ruta,datos):
    async with cliente.post(url+"/api/"+ruta,headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]},json=datos) as r:
        return r.status,await r.json()


async def disco(cliente,libre,cabe):
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        next(x for x in a.servicio.partes if hasattr(x,"con_sitio")).libre=a.servicio.m.libre=libre
        os.environ["VDI_PRUEBA_DISCO"]=str(libre)
        try:
            async with rust(datos) as base:
                py=await pedir(cliente,original,sesiones,"alumno","escritorios/e/encender",{})
                rs=await pedir(cliente,base,sesiones,"alumno","escritorios/e/encender",{})
        finally:
            del os.environ["VDI_PRUEBA_DISCO"]
        # Python contesta 507; el resto de límites de Rust, 409. El aviso es el mismo.
        assert (py[0],rs[0])==((200,200) if cabe else (507,409)) and py[1]==rs[1],(libre,py,rs)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            estado,=db.execute("SELECT estado FROM escritorios WHERE id='e'").fetchone()
        assert (estado!="apagado")==cabe,(libre,estado)


async def creado(cliente,ajuste,extra,inicia):
    def preparar(a):
        inicio(a)
        a.ajustar("mantenimiento",{"texto":"",**ajuste})
    nuevo=dict(nombre="Nuevo",plantilla="debian13xfce",ram=1024,cpu=1,red="aislada",encender=True,**extra)
    sql="SELECT estado,aviso FROM escritorios WHERE nombre='Nuevo'"
    async with portales(preparar,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for url in (original,base):
                r=await pedir(cliente,url,sesiones,"admin","escritorios",nuevo)
                assert r[0]==201,(url,r)
            for _ in range(250):
                py=tuple(a.db.execute(sql).fetchone())
                if py[0]=="listo" or py[1]:
                    break
                await asyncio.sleep(.02)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            rs=db.execute(sql).fetchone()
        assert py==rs and (py[0]=="listo")==inicia,(ajuste,extra,py,rs)


async def principal():
    fallos=[]
    async with aiohttp.ClientSession() as cliente:
        casos=[("disco lleno",disco(cliente,MARGEN-1,False)),
               ("disco justo",disco(cliente,MARGEN,True)),
               ("mantenimiento general",creado(cliente,{"global":True,"categorias":[]},{},False)),
               ("categoría parada",creado(cliente,{"global":False,"categorias":["general"]},{"dueno":4},False)),
               ("administración exenta",creado(cliente,{"global":False,"categorias":["general"]},{},True))]
        for nombre,caso in casos:
            try:
                await caso
                print("bien:",nombre)
            except AssertionError as e:
                print("MAL:",nombre,e)
                fallos.append(nombre)
    assert not fallos,fallos


asyncio.run(principal())
