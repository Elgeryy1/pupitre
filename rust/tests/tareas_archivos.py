"""Archivos de las tareas y ZIP de entregas frente a Python: permisos, nombres y ZIP hostiles, topes, cortes y limpieza."""
import asyncio
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit
import warnings
import zipfile
import zlib

import aiohttp
from yarl import URL
from aula_solo import DIA, comparar, gente, sesiones_de
from solo_base import arrancar, portales, rust, web
from vdi import tareas
from vdi.archivos import MAX_ARCHIVO

warnings.simplefilter("ignore")       # nombres repetidos y entradas solapadas, a propósito
CAB=(*web.CABECERAS,"Content-Type","Cache-Control","Content-Disposition","Set-Cookie")


def tarea(a,i,autor=3,estado="borrador",despliegue=None,limite=None,titulo=None):
    a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge,estado) VALUES(?,?,'',?,?,?,?,?,1,?)",i,titulo or "T "+i,titulo or "T "+i,autor,despliegue,time.time(),limite,estado)
    (a.clase.carpeta/i/"archivos").mkdir(parents=True)      # Python la crea con la tarea; Rust, al subir


def ocupar(a,t,bytes_=0,n=1):
    """Deja poco sitio en una tarea sin escribir cientos de megas."""
    for x in range(n):
        a.hacer("INSERT INTO tarea_archivos VALUES(?,?,?,?)",t,f"no-esta-{x}",f"ocupa-{x}",bytes_)


def zeta(*entradas,nivel=1,**k):
    """Cada entrada: nombre, datos y, si hace falta, método y atributos."""
    f=io.BytesIO()
    with zipfile.ZipFile(f,"w",**k) as z:
        for nombre,datos,*mas in entradas:
            i=zipfile.ZipInfo(nombre)
            i.compress_type=mas[0] if mas else 8
            i.external_attr=(mas[1] if len(mas)>1 else 0o100644)<<16
            z.writestr(i,datos,compresslevel=nivel)
    return f.getvalue()


def cambiar(z,donde,formato,valor,n=0,firma=b"PK\x01\x02"):
    """Cambia un campo de la entrada n del índice, o de su cabecera."""
    i=-1
    for _ in range(n+1):
        i=z.index(firma,i+1)
    z=bytearray(z)
    struct.pack_into(formato,z,i+donde,valor)
    return bytes(z)


class Par:
    """Los dos portales con los mismos datos. La carpeta de cada uno está en a.clase.carpeta y en datos/tareas."""
    def __init__(self,cliente,a,original,base,datos,sesiones):
        self.cliente,self.a,self.urls,self.datos,self.sesiones=cliente,a,(original,base),datos,sesiones
        self.carpetas=(a.clase.carpeta,datos/"tareas")

    def cab(self,url,rol):
        return {"Origin":url,**({"Cookie":"vdi_sesion="+self.sesiones[rol]} if rol else {})}

    async def uno(self,url,rol,metodo,ruta,cuerpo=None,**mas):
        async with self.cliente.request(metodo,URL(url+"/api/"+ruta,encoded=True),headers={**self.cab(url,rol),**mas},data=cuerpo() if callable(cuerpo) else cuerpo) as r:
            b=await r.read()
            return r.status,{k:r.headers.getall(k,[]) for k in CAB},b if r.content_type=="application/zip" else await r.json() if b else None

    async def pide(self,*r,estado=None,**mas):
        py,rs=[await self.uno(u,*r,**mas) for u in self.urls]
        if zipfile.is_zipfile(io.BytesIO(py[2])) if isinstance(py[2],bytes) else False:
            mismo_zip(py[2],rs[2])
            py,rs=py[:2],rs[:2]
        assert py==rs and py[0]!=500,(r[:3],py[::2],rs[::2],py[1]==rs[1])
        assert estado in (None,py[0]),(r[:3],py)
        return py

    async def subir(self,rol,t,nombre,cuerpo=b"x",abrir=False,**k):
        return await self.pide(rol,"PUT",f"tareas/{t}/archivos?nombre={quote(nombre)}{'&abrir=1' if abrir else ''}",cuerpo,**k)

    def disco(self):
        return [sorted(str(x.relative_to(c)) for x in c.rglob("*")) for c in self.carpetas]


def mismo_zip(py,rs):
    a,b=(zipfile.ZipFile(io.BytesIO(x)) for x in (py,rs))
    assert b.testzip() is None and a.namelist()==b.namelist(),(a.namelist(),b.namelist())
    for n,(x,y) in enumerate(zip(a.infolist(),b.infolist())):
        for k in ("compress_type","comment","extra","create_system","create_version","extract_version","flag_bits","internal_attr","external_attr","CRC","file_size",*(["date_time"] if n else [])):
            assert getattr(x,k)==getattr(y,k),(x.filename,k,getattr(x,k),getattr(y,k))
        assert a.read(x)==b.read(y)


def guardado(db,carpeta):
    """Lo que dice la base y lo que hay en el disco."""
    filas=[tuple(f) for f in db.execute("SELECT tarea,archivo,ruta,tamano FROM tarea_archivos ORDER BY tarea,rowid")]
    res=[]
    for t,archivo,ruta,tamano in filas:
        f=carpeta/t/"archivos"/archivo
        res.append((t,ruta,tamano,None if archivo.startswith("no-esta") else hashlib.sha256(f.read_bytes()).hexdigest()))
        assert archivo.startswith("no-esta") or f.stat().st_size==tamano
    hay={(x.parent.parent.name,x.name) for x in carpeta.glob("*/archivos/*")}
    return res,hay-{f[:2] for f in filas}


def iguales(a,datos,sobran=0):
    comparar(a,datos,("SELECT * FROM tareas ORDER BY id","SELECT * FROM entregas ORDER BY 1,2,3","SELECT * FROM tarea_para ORDER BY 1,2"))
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        (py,resto),(rs,limpio)=guardado(a.db,a.clase.carpeta),guardado(db,datos/"tareas")
    assert py==rs,[x for x in zip(py,rs) if x[0]!=x[1]][:3] or (len(py),len(rs))
    assert not limpio and len(resto)==sobran,(limpio,resto)


async def con(cliente,preparar,f):
    extra={}
    def antes(a):
        gente(a)
        sesiones_de(a,extra)
        preparar(a)
    async with portales(antes) as (a,original,datos,sesiones):
        sesiones.update(extra)
        if (a.clase.carpeta).exists():
            shutil.copytree(a.clase.carpeta,datos/"tareas",symlinks=True)
        async with rust(datos) as base:
            sobran=await f(Par(cliente,a,original,base,datos,sesiones))
        iguales(a,datos,sobran or 0)


TODOS=("alumno","docente","gestor","admin","codo","ajena","libre","examinada")

def entrega(a,t,e,archivos,por="alumno",cuando=0,pedida=0,lote=None,**p):
    q=a.uno("SELECT p.*,e.generacion FROM personas p JOIN escritorios e ON e.dueno=p.id WHERE e.id=?",e)
    q={**q,**p}
    a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto,entrega,entrega_por,lote,entrega_cuando,entrega_pedida,entrega_encendido,n) VALUES(?,?,?,?,?,?,'hecho','hecho',?,?,?,?,?,?)",
            t,e,q["id"],q["nombre"],q["usuario"],q["grupo"],por,lote,cuando,pedida,p.get("encendido"),len(archivos))
    for n,(ruta,datos) in enumerate(archivos):
        f=a.clase.carpeta/t/"entregas"/lote/str(n)
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(datos)
        a.hacer("INSERT INTO entregas VALUES(?,?,?,?)",t,e,str(n),ruta)


async def permisos(cliente):
    t0=time.time()-5*DIA
    def antes(a):
        for i,autor,desp in (("mia",3,None),("suya",1,None),("taller",1,"d1"),("sola",None,None),("perdida",None,"nada"),("ajena",5,None)):
            tarea(a,i,autor,despliegue=desp)
            tarea(a,i+"2",autor,"activa",desp,limite=t0,titulo=f"T {i}: ñ;'&%/ 1")
            entrega(a,i+"2","e",[("a.txt",b"hola"),("sub/ñ.bin",os.urandom(300000)),("cero",b"")],lote="l1",cuando=t0-5,pedida=t0-9)
            # Cada forma de contar frente al plazo, y nombres que chocan o que una hoja de cálculo ejecutaría
            for e,p in dict(f=dict(por="limite",cuando=t0+9,pedida=t0),g=dict(por="limite",cuando=t0+301,pedida=t0),l=dict(cuando=t0+9,pedida=t0+5,nombre='=Ana;"B"/c\\d',usuario="-x",grupo="@g\nh"),
                            m=dict(por="docente",cuando=t0+9,pedida=t0+5),s=dict(cuando=t0+9,pedida=t0-1,encendido=t0,nombre="ALUMNO",usuario="alumno"),b=dict(cuando=1,pedida=None,nombre="CON.")).items():
                entrega(a,i+"2",e,[("a.txt",b"x"*70000)],lote="l"+e,**p)
            entrega(a,i+"2","o",[])
        tarea(a,"vacia",estado="activa")
    async def f(p):
        for rol in (None,*TODOS):
            for t in ("mia","suya","taller","sola","perdida","ajena","vacia","nada"):
                for i in (t,t+"2"):
                    await p.subir(rol,i,"a.txt",rol and rol.encode() or b"")
                    await p.pide(rol,"GET",f"tareas/{i}/entregas.zip")
                    await p.pide(rol,"HEAD",f"tareas/{i}/entregas.zip")
        for q,s in (("escritorio=e",200),("escritorio=o",409),("escritorio=nada",409),("escritorio=",200),("escritorio=%65&escritorio=o",200),("x=1",200)):
            await p.pide("docente","GET","tareas/mia2/entregas.zip?"+q,estado=s)
        for rol,t,s in (("alumno","mia",403),("docente","mia",201),("gestor","mia",201),("admin","sola",201),("codo","mia",404),("codo","taller",201),("docente","suya",404),("docente","mia2",409),("gestor","ajena",404)):
            await p.subir(rol,t,"b.txt",estado=s)
            await p.pide(rol,"GET",f"tareas/{t.rstrip('2')}2/entregas.zip",estado={201:200,409:200}.get(s,s))
        # Origen
        for h in ({"Origin":"http://otra"},{"Sec-Fetch-Site":"cross-site"},{"Sec-Fetch-Site":"same-origin"}):
            await p.pide("docente","PUT","tareas/mia/archivos?nombre=o",b"x",**h)
            await p.pide("docente","GET","tareas/mia2/entregas.zip",**h)
        await p.pide("docente","PUT","tareas/mia/archivos?nombre=o",b"x",Origin="http://otra",estado=403)
        # Al borrar la tarea se va su carpeta
        await p.pide("docente","DELETE","tareas/mia2",estado=200)
        await p.pide("docente","DELETE","tareas/mia",estado=200)
        assert not any(x.split("/")[0] in ("mia","mia2") for l in p.disco() for x in l)
    await con(cliente,antes,f)


NOMBRES=("a.txt","A.TXT","a.txt","carpeta/a.txt","Carpeta/A.txt","../../../x","/etc/passwd","C:\\Windows\\win.ini","..","","...","a/../b","./c","con","CON.txt","x/NUL/y","com1.a.b","COM10","lpt9 .txt","a. . ","  b  ",
         ".oculto",".oculto","<>:\"|?*","a\nb","a\0b","a\u202eb","\ue000","é","e\u0301","🦊"*40+".extension","x"*200+".unaextensionlarga","/".join("abcdefghijk"),"İ","i̇","ΑΣ","ας","a//b\\\\c","x"*990+"/corto.txt","todo.zip")
CRUDOS=("nombre=%ff.txt","nombre=a+b%2B","nombre=%zz","nombre=%C3%28","nombre=%ed%a0%80","nombre=a&nombre=b","","nombre","=x","nombre=a;b","%6eombre=c","nombre=d=e","nombre=%")

async def nombres(cliente):
    async def f(p):
        for _ in range(2):
            for n in NOMBRES:
                await p.subir("docente","t",n,n.encode())
        for q in CRUDOS:
            await p.pide("docente","PUT","tareas/t/archivos?"+q,b"q")
        async def trozos():
            for _ in range(5):
                yield b"y"*70000
        await p.subir("docente","t","grande.bin",os.urandom(3<<20),estado=201)
        await p.subir("docente","t","trozos.bin",trozos,estado=201)
        await p.subir("docente","t","",estado=400)
        await p.subir("docente","t","todo.zip",b"no es un zip",estado=201)
        await p.subir("docente","t","todo.txt",b"no es un zip",abrir=True,estado=201)
        await p.pide("docente","GET","tareas/t",estado=200)
        await p.pide("docente","POST","tareas/t/repartir",b"{}",**{"Content-Type":"application/json"},estado=200)
        await p.subir("docente","t","tarde",estado=409)
    await con(cliente,lambda a: tarea(a,"t"),f)


def hostiles():
    """Nombre, zip y lo que se espera, si importa fijarlo."""
    t=b"texto "*30
    bueno=zeta(("uno.txt",t),("dos.txt",b"2",0),("d/",b"",0,0o40755),("d/tres",os.urandom(5000)))
    yield "bueno",bueno,201
    yield "rutas",zeta(*((n or "/",b"r") for n in NOMBRES if "\0" not in n)),201
    yield "enlaces",zeta(("enlace",b"/etc/passwd",0,0o120777),("tubo",b"",0,0o10644),("carpeta",b"",0,0o40755),("normal",b"n",0,0),("vale",b"v")),201
    yield "solo enlaces",zeta(("enlace",b"/etc/passwd",0,0o120777)),201
    yield "mac",zeta(("__MACOSX/x",b"1"),("a/__MACOSX/x",b"2"),("__macosx/x",b"3")),201
    yield "repetidos",zeta(*(("A/b.txt" if n%2 else "a/B.TXT",bytes([n])) for n in range(9))),201
    yield "con nulo",zeta(("ANTESxDESPUES",b"1")).replace(b"ANTESx",b"ANTES\0"),201
    yield "nulo delante",zeta(("xDESPUES",b"1")).replace(b"xDESPUES",b"\0DESPUES"),201
    viejos=zeta(*((f"{n}"+"@"*32,b"v") for n in range(4)))
    for n in range(4):
        viejos=viejos.replace(b"%d"%n+b"@"*32,b"%d"%n+bytes(range(128+32*n,160+32*n)))
    yield "cp437",viejos,201
    yield "utf8 roto",zeta(("ñoño",b"1")).replace("ñ".encode(),b"\xff\xfe"),400
    yield "vacío",zeta(),201
    yield "nada",b"",400
    yield "un octeto",b"P",400
    yield "otra cosa",os.urandom(100000),400
    yield "basura delante",b"#!/bin/sh\n"*50+bueno,201
    yield "basura detrás",bueno+b"x",201
    yield "mucha basura detrás",bueno+b"x"*70000,400
    f=io.BytesIO(bueno)
    with zipfile.ZipFile(f,"a") as z:
        z.comment=b"comentario "*500
    yield "comentario",f.getvalue(),201
    for n in (1,10,21,22,23,60,len(bueno)//2,len(bueno)-40):
        yield f"cortado {n}",bueno[:-n],400
    yield "contraseña",cambiar(cambiar(bueno,8,"<H",1),6,"<H",1,firma=b"PK\x03\x04"),400
    yield "contraseña la segunda",cambiar(bueno,8,"<H",1,1),400
    yield "contraseña después de romperse",cambiar(cambiar(bueno,16,"<L",7),8,"<H",1,1),400
    for m in (0x20,0x40,0x2000):
        yield f"marcas {m}",cambiar(bueno,8,"<H",m),None
    yield "suma mala",cambiar(bueno,16,"<L",7,1),400
    for n in (0,1,5,179,181,10**6,2**32-1):
        yield f"tamaño {n}",cambiar(bueno,24,"<L",n),None
        yield f"tamaño {n} con su suma",cambiar(cambiar(bueno,24,"<L",n),16,"<L",zlib.crc32(t[:n])),None
        yield f"comprimido {n}",cambiar(bueno,20,"<L",n),None
        yield f"guardado {n}",cambiar(bueno,20,"<L",n,1),None
        yield f"sitio {n}",cambiar(bueno,42,"<L",n),None
    yield "método 9",cambiar(bueno,10,"<H",9),400
    yield "versión 99",cambiar(bueno,6,"<B",99),400
    yield "versión 63",cambiar(bueno,6,"<B",63),201
    yield "otro nombre",bueno.replace(b"uno.txt",b"mal.txt",1),400
    yield "mismo sitio",cambiar(cambiar(bueno,42,"<L",0,1).replace(b"dos.txt",b"uno.txt"),10,"<H",8,1),None
    igual=zeta(("aa",t),("aa",t),("aa",t))
    yield "mismo sitio tres veces",cambiar(cambiar(igual,42,"<L",0,1),42,"<L",0,2),201
    dentro=zeta(("fuera",zeta(("fuera",b"x"*50,0)),0),("fuera",b"x"*50,0))
    yield "una dentro de otra",cambiar(dentro,42,"<L",35,1),400
    # Zip64
    f=io.BytesIO()
    with zipfile.ZipFile(f,"w",8) as z:
        for n in range(3):
            with z.open(f"z{n}","w",force_zip64=True) as s:
                s.write(t)
    yield "zip64",f.getvalue(),201
    # Los demás métodos de compresión de zipfile
    for m in (12,14,93):
        entero=zeta(("uno",t*200,m),("azar",azar.randbytes(2**20+5),m),("vacio",b"",m))
        yield f"método {m}",entero,201
        yield f"método {m} mal",cambiar(entero,16,"<L",0),400
        yield f"método {m} cortado",cambiar(entero,20,"<L",10),400
        yield f"método {m} basura",entero[:45]+bytes(20)+entero[65:],None
    def con_extra(extra,**campos):
        f=io.BytesIO()
        with zipfile.ZipFile(f,"w") as z:
            i=zipfile.ZipInfo("extra")
            i.extra=extra
            z.writestr(i,t)
        z=f.getvalue()
        for k,v in campos.items():
            z=cambiar(z,dict(comprimido=20,tamano=24,sitio=42)[k],"<L",v)
        return z
    m=2**32-1
    q=lambda *n: struct.pack("<HH"+"Q"*len(n),1,8*len(n),*n)
    yield "extra completo",con_extra(q(len(t),len(t),0),comprimido=m,tamano=m,sitio=m),201
    yield "extra corto",con_extra(q(len(t)),comprimido=m,tamano=m),400
    yield "extra enorme",con_extra(q(2**64-1,2**63-1),comprimido=m,tamano=m),None
    yield "extra que se sale",con_extra(struct.pack("<HH",9,50)+b"x"),400
    for v,suma,nombre in ((1,zlib.crc32(b"extra"),"ñ/otro.txt".encode()),(1,5,b"no"),(2,zlib.crc32(b"extra"),b"no"),(1,zlib.crc32(b"extra"),b""),(1,zlib.crc32(b"extra"),b"\xff"),(1,zlib.crc32(b"extra"),b"../con\0x")):
        yield f"otro nombre {v} {nombre}",con_extra(struct.pack("<HHBL",0x7075,5+len(nombre),v,suma)+nombre),None
    yield "nombre corto",con_extra(struct.pack("<HH",0x7075,2)+b"xx"),400
    muchos=zeta(*((f"{n}",b"") for n in range(66000)),nivel=None)
    yield "66000 archivos",muchos,413
    for k in (0,4,12,24,40,48,56,60,64,72):
        i=muchos.rindex(b"PK\x06\x06")+k
        yield f"zip64 roto {k}",muchos[:i]+bytes([muchos[i]^1])+muchos[i+1:],None
    # Lecturas de más de un mega, con lo comprimido y lo guardado en los límites
    for n in (2**20-1,2**20,2**20+1,2**20+4096,3*2**20+5):
        yield f"grande {n}",zeta(("ceros",bytes(n)),("azar",azar.randbytes(n)),("guardado",azar.randbytes(n),0),("texto",(b"%d "*1000%tuple(range(1000)))*(n//4000),8)),201


async def zips(cliente):
    casos=list(hostiles())
    base=[z for n,z,_ in casos if n in ("bueno","comentario","zip64","enlaces","basura delante","extra completo","cp437")]
    for n in range(700):
        z=bytearray(azar.choice(base))
        fin=z.rindex(b"PK\x05\x06")
        zona=azar.choice((range(len(z)),range(max(0,fin-260),fin),range(fin,min(len(z),fin+22)),range(0,60)))
        for _ in range(azar.choice((1,1,2,4))):
            i=azar.choice(zona)
            z[i]=azar.choice((z[i]^(1<<azar.randrange(8)),0,255,azar.randrange(256)))
        casos.append((f"azar {n}",bytes(z),None))
    vistos=[0,0,0]
    def antes(a):
        for n in range(len(casos)//8+1):
            tarea(a,f"z{n}")
    async def f(p):
        async def lote(k):
            for n in range(k,len(casos),8*6):
                for j in range(n,min(n+8,len(casos))):
                    nombre,z,s=casos[j]
                    ruta=f"tareas/z{j//8}/archivos?nombre=x.zip&abrir=1"
                    py,rs=[await p.uno(u,"docente","PUT",ruta,z) for u in p.urls]
                    vistos[py[0]//100-2 if py[0]<500 else 1]+=1
                    if py[0]==500:          # un número que no le cabe a Python: aquí es un zip dañado como otro cualquiera
                        vistos[1]-=1
                        fallos.append(nombre)
                        assert rs[0]==400,(nombre,rs)
                    else:
                        assert py==rs and s in (None,py[0]),(nombre,s,py,rs,z[:3000].hex() if "azar" in nombre else "")
        await asyncio.gather(*(lote(8*k) for k in range(6)))
        sobran=guardado(p.a.db,p.carpetas[0])[1]
        return len(sobran)
    fallos=[]
    await con(cliente,antes,f)
    assert vistos[0]>150 and vistos[2]>200,vistos
    print("zips:",vistos[0],"abiertos,",vistos[2],"rechazados,",len(fallos),"con error 500 en Python",sorted(set(fallos))[:8])


async def topes(cliente):
    def antes(a):
        for t,bytes_,n in (("justa",MAX_ARCHIVO-1000,1),("llena",MAX_ARCHIVO,1),("muchos",0,997),("mil",0,1000),("larga",0,0)):
            tarea(a,t)
            ocupar(a,t,bytes_,n)
    async def f(p):
        def trozos(n):
            async def g():
                for _ in range(n):
                    yield b"z"*100
            return g
        await p.subir("docente","justa","a",b"x"*1001,estado=413)
        await p.subir("docente","justa","a",trozos(11),estado=413)
        await p.subir("docente","justa","b.zip",zeta(("a",b"1"*400),("b",b"2"*601)),abrir=True,estado=413)
        await p.subir("docente","justa","b.zip",zeta(("bomba",bytes(50<<20))[:2]),estado=413)
        bomba=zeta(("bomba",bytes(300<<10)),nivel=9)
        await p.subir("docente","justa","b.zip",bomba,abrir=True,estado=413)
        await p.subir("docente","justa","b.zip",cambiar(bomba,24,"<L",5),abrir=True,estado=400)      # dice que ocupa menos
        await p.subir("docente","justa","a",trozos(3),estado=201)
        await p.subir("docente","justa","b.zip",zeta(("a",b"1"*400),("b",b"2"*300)),abrir=True,estado=201)
        await p.subir("docente","justa","c",b"",estado=201)
        await p.subir("docente","justa","c",b"1",estado=413)
        await p.subir("docente","llena","c",b"",estado=201)
        await p.subir("docente","muchos","b.zip",zeta(*((str(n),b"") for n in range(4))),abrir=True,estado=413)
        await p.subir("docente","muchos","b.zip",zeta(*((str(n),b"") for n in range(2))),abrir=True,estado=201)
        await p.subir("docente","muchos","ultimo",estado=201)
        for t in ("muchos","mil"):
            await p.subir("docente",t,"otro",estado=413)
        # El tope de verdad, sin enviar nada: responde sin esperar al cuerpo
        for n,s in ((MAX_ARCHIVO+1,b"413"),(10**18,b"413")):
            res=[]
            for i,u in enumerate(p.urls):
                lee,escribe=await abrir(p,i,"larga","x",n)
                res.append((await asyncio.wait_for(lee.readuntil(b"\r\n\r\n"),10)).split()[1])
                escribe.close()
            assert res==[s,s],res
    await con(cliente,antes,f)


async def abrir(p,i,t,nombre,largo,rol="docente",metodo="PUT"):
    """Una subida a mano, para poder dejarla a medias."""
    u=urlsplit(p.urls[i])
    lee,escribe=await asyncio.open_connection(u.hostname,u.port)
    escribe.write(f"{metodo} /api/tareas/{t}/archivos?nombre={nombre} HTTP/1.1\r\nHost: {u.netloc}\r\nOrigin: {p.urls[i]}\r\nCookie: vdi_sesion={p.sesiones[rol]}\r\nContent-Length: {largo}\r\n\r\n".encode())
    await escribe.drain()
    return lee,escribe


async def hasta(f,texto):
    for _ in range(300):
        if f():
            return
        await asyncio.sleep(.02)
    raise AssertionError(texto)


def sueltos(carpeta,t):
    d=carpeta/t/"archivos"
    return [x for x in d.iterdir()] if d.exists() else []


async def cortes(cliente):
    def antes(a):
        for t in ("corte","reparte","borra","sale","dos"):
            tarea(a,t)
    async def f(p):
        async def a_medias(i,t,nombre="x",rol="docente"):
            antes_=len(sueltos(p.carpetas[i],t))
            lee,escribe=await abrir(p,i,t,nombre,900000,rol)
            escribe.write(b"m"*400000)
            await escribe.drain()
            await hasta(lambda: len(sueltos(p.carpetas[i],t))>antes_,"no empieza")
            return lee,escribe
        async def acabar(lee,escribe):
            escribe.write(b"m"*500000)
            cab=await asyncio.wait_for(lee.readuntil(b"\r\n\r\n"),10)
            n=int([x for x in cab.lower().split(b"\r\n") if x.startswith(b"content-length")][0].split(b":")[1])
            cuerpo=await lee.readexactly(n)
            escribe.close()
            return int(cab.split()[1]),json.loads(cuerpo)["error" if cab.split()[1]!=b"201" else "archivos"]
        for i in (0,1):         # se corta a la mitad y, mientras tanto, el portal atiende
            for brusco in (True,False):
                _,escribe=await a_medias(i,"corte")
                assert (await asyncio.wait_for(p.uno(p.urls[i],"docente","GET","tareas/corte"),2))[0]==200
                escribe.transport.abort() if brusco else escribe.close()
                await hasta(lambda: not sueltos(p.carpetas[i],"corte"),f"quedan restos {i}")
        # Lo que cambia mientras se envía se vuelve a mirar al final
        JSON={"Content-Type":"application/json"}
        async def durante(t,cambio):
            res=[]
            for i,u in enumerate(p.urls):
                x=await a_medias(i,t)
                await cambio(u)
                res.append(await acabar(*x))
                await hasta(lambda: not sueltos(p.carpetas[i],t),"quedan restos")
            return res
        async def pedir(u,rol,metodo,ruta,cuerpo=None):
            r=await p.uno(u,rol,metodo,ruta,cuerpo,**(JSON if cuerpo else {}))
            assert r[0]==200,r
        for t,cambio in (("reparte",lambda u: pedir(u,"docente","POST","tareas/reparte/repartir",b"{}")),("borra",lambda u: pedir(u,"docente","DELETE","tareas/borra"))):
            py,rs=await durante(t,cambio)
            assert py==rs and py[0]==409 and "ya se ha repartido" in rs[1],(py,rs)
        # Python solo mira la sesión y los permisos al empezar. Aquí también al acabar.
        res=[]
        for i,u in enumerate(p.urls):
            x=await a_medias(i,"sale",rol="gestor")
            await pedir(u,"gestor","POST","salir",b"{}")
            res.append((await acabar(*x))[0])
        assert res==[201,401] and not sueltos(p.carpetas[1],"sale"),res
        for x in p.a.todos("SELECT archivo FROM tarea_archivos WHERE tarea='sale'"):
            (p.carpetas[0]/"sale/archivos"/x["archivo"]).unlink()
        p.a.hacer("DELETE FROM tarea_archivos WHERE tarea='sale'")
        # Dos subidas a la vez con el mismo nombre no chocan. Python repite el nombre.
        xs=[await a_medias(1,"dos","igual.txt") for _ in range(2)]
        assert [(await acabar(*x))[0] for x in xs]==[201,201]
        r=await p.uno(p.urls[1],"docente","GET","tareas/dos")
        assert [x["ruta"] for x in r[2]["archivos"]]==["igual (2).txt","igual.txt"],r
        for u in p.urls:
            await pedir(u,"docente","DELETE","tareas/dos")
        assert not (p.carpetas[1]/"dos").exists()
    await con(cliente,antes,f)


def memoria(pid):
    return int([x for x in Path(f"/proc/{pid}/status").read_text().splitlines() if x.startswith("VmHWM")][0].split()[1])//1024


async def caida(cliente):
    """Solo Rust: memoria con archivos grandes, silencio, cierre de golpe a mitad de una subida, SQLite que falla y limpieza al arrancar."""
    def antes(a):
        gente(a)
        for t in ("t","u","lento"):
            tarea(a,t)
        tarea(a,"g",estado="activa")
        entrega(a,"g","e",[("ceros",b"")],lote="vale",cuando=time.time())
    async with portales(antes) as (a,original,datos,sesiones):
        shutil.copytree(a.clase.carpeta,datos/"tareas")
        os.truncate(datos/"tareas/g/entregas/vale/0",300<<20)
        proceso=await arrancar(datos)
        try:
            base=(await proceso.stdout.readline()).decode().split()[-1]
            p=Par(cliente,a,original,base,datos,sesiones)
            async def cuerpo():
                for _ in range(150):
                    yield bytes(1<<20)
            r=await p.uno(base,"docente","PUT","tareas/u/archivos?nombre=g",cuerpo)
            assert r[2]=={"archivos":1,"bytes":150<<20},r
            n,z=0,zlib.crc32(b"")
            async with cliente.get(base+"/api/tareas/g/entregas.zip",headers=p.cab(base,"docente")) as r:
                async for d in r.content.iter_any():
                    n+=len(d)
            assert r.status==200 and n>10**6
            assert memoria(proceso.pid)<80,memoria(proceso.pid)
            print("memoria máxima con 150 MB subidos y 300 MB descargados:",memoria(proceso.pid),"MB")
            # Una descarga que se deja a medias no estorba. Si falta un archivo, se corta y se nota.
            async with cliente.get(base+"/api/tareas/g/entregas.zip",headers=p.cab(base,"docente")) as r:
                await r.content.read(1000)
                r.close()
            (datos/"tareas/g/entregas/vale/0").unlink()
            try:
                await p.uno(base,"docente","GET","tareas/g/entregas.zip")
                raise AssertionError("parece un zip bueno")
            except aiohttp.ClientError:         # con la cabecera ya enviada o antes, según lo rápido que falle
                pass
            # Quien deja de enviar recibe un 408 a los 30 segundos
            t0=time.monotonic()
            lee,escribe=await abrir(p,1,"lento","x",1000)
            escribe.write(b"poco")
            linea=await asyncio.wait_for(lee.readline(),40)
            assert b" 408 " in linea and 29<time.monotonic()-t0<35 and not sueltos(p.carpetas[1],"lento"),linea
            escribe.close()
            _,escribe=await abrir(p,1,"t","x",10**6)
            escribe.write(b"m"*400000)
            await hasta(lambda: sueltos(p.carpetas[1],"t"),"no empieza")
        finally:
            proceso.kill()
            await proceso.wait()
        assert len(sueltos(datos/"tareas","t"))==1
        (datos/"tareas/no-esta/archivos").mkdir(parents=True)
        async with rust(datos) as base:
            assert not sueltos(datos/"tareas","t") and len(sueltos(datos/"tareas","u"))==1 and not (datos/"tareas/no-esta").exists()
        # Si falla SQLite no queda nada, ni en la base ni en el disco
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER uno BEFORE INSERT ON tarea_archivos WHEN NEW.ruta='mal' BEGIN SELECT RAISE(ABORT,'fallo'); END;"
                             "CREATE TRIGGER dos BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            for ruta,c in (("nombre=mal",b"x"),("nombre=a.zip&abrir=1",zeta(("bien",b"1"),("mal",b"2")))):
                assert (await p.uno(base,"docente","PUT","tareas/t/archivos?"+ruta,c))[0]==500
            assert not sueltos(datos/"tareas","t")
            assert (await p.uno(base,"docente","GET","tareas/g/entregas.zip"))[0]==500
            assert (await p.uno(base,"docente","DELETE","tareas/g"))[0]==500
            assert (datos/"tareas/g/entregas/vale").exists()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT tarea,ruta FROM tarea_archivos").fetchall()==[("u","g")] and db.execute("SELECT count(*) FROM tareas").fetchone()==(4,)


async def arranque(cliente):
    """Los mismos restos en los dos portales: al arrancar queda lo mismo."""
    def antes(a):
        gente(a)
        tarea(a,"viva")
        tarea(a,"activa",estado="activa")
        entrega(a,"activa","e",[("a",b"1")],lote="bueno",cuando=5)
        c=a.clase.carpeta
        for x in ("muerta/archivos/x","activa/entregas/malo/0","viva/entregas/malo/0","fuera/x"):
            (c/x).parent.mkdir(parents=True,exist_ok=True)
            (c/x).write_bytes(b"x")
        (c/"suelto").write_bytes(b"x")
        (c/"activa/entregas/suelto").write_bytes(b"x")
        destino=c.parent/"no-tocar"
        destino.mkdir()
        (destino/"x").write_bytes(b"x")
        (c/"enlace").symlink_to(destino)
        (c/"activa/entregas/enlace").symlink_to(destino)
    async with portales(antes) as (a,original,datos,sesiones):
        shutil.copytree(a.clase.carpeta,datos/"tareas",symlinks=True)
        a.clase.abrir_tareas()
        for _ in range(2):
            async with rust(datos) as base:
                p=Par(cliente,a,original,base,datos,sesiones)
                py,rs=p.disco()
                assert py==rs and "activa/entregas/bueno/0" in rs and "muerta" not in rs,(py,rs)
                assert (a.clase.carpeta.parent/"no-tocar/x").exists()
        shutil.rmtree(datos/"tareas")
        async with rust(datos):
            assert stat.S_IMODE((datos/"tareas").stat().st_mode)==0o700


async def sin_sitio(cliente):
    """Con el disco casi lleno. Lo que queda se lo dice a Rust un archivo."""
    reserva=tareas.RESERVA
    with tempfile.NamedTemporaryFile("w+") as t:
        libre=Path(t.name)
        libre.write_text(str(reserva-1))
        os.environ["VDI_PRUEBA_LIBRE"],tareas.RESERVA=t.name,2**70
        try:
            async def f(p):
                await p.subir("docente","t","a",estado=507)
                libre.write_text(str(reserva+4095))
                assert (await p.uno(p.urls[1],"docente","PUT","tareas/t/archivos?nombre=a",b"x"*4096))[0]==507
                libre.write_text(str(reserva+4096))
                tareas.RESERVA=reserva
                await p.subir("docente","t","a",b"x"*4096,estado=201)
            await con(cliente,lambda a: tarea(a,"t"),f)
        finally:
            tareas.RESERVA=reserva
            del os.environ["VDI_PRUEBA_LIBRE"]


async def muchas(cliente):
    """Las descargas en pausa tienen un tope y no dejan sin hilos al resto."""
    def antes(a):
        gente(a)
        tarea(a,"t",estado="activa")
        entrega(a,"t","e",[("a",os.urandom(12_000_000))],lote="l")
    async def f(p):
        u=urlsplit(p.urls[1])
        async def una():
            lee,escribe=await asyncio.open_connection(u.hostname,u.port,limit=1024)
            escribe.write(f"GET /api/tareas/t/entregas.zip HTTP/1.1\r\nHost: {u.netloc}\r\nCookie: vdi_sesion={p.sesiones['docente']}\r\n\r\n".encode())
            return (await lee.readline()).split()[1],escribe
        abiertas=[await una() for _ in range(33)]
        assert [x[0] for x in abiertas]==[b"200"]*32+[b"429"],[x[0] for x in abiertas]
        assert (await p.uno(p.urls[1],"docente","GET","yo"))[0]==200
        for _,e in abiertas:
            e.transport.abort()
        for _ in range(100):
            if (r:=await p.uno(p.urls[1],"docente","GET","tareas/t/entregas.zip"))[0]==200:
                break
            await asyncio.sleep(.05)
        assert r[0]==200,r
    async with portales(antes) as (a,original,datos,sesiones):
        shutil.copytree(a.clase.carpeta,datos/"tareas")
        async with rust(datos) as base:
            await f(Par(cliente,a,original,base,datos,sesiones))


async def denegados(cliente):
    """Una petición denegada no toca el disco, tampoco con una ruta que sale de la carpeta. La escribe el socket: aiohttp la arreglaría."""
    def antes(a):
        gente(a)
        entrega_de(a)
    def entrega_de(a):
        tarea(a,"t")
        (a.clase.carpeta/"t/archivos/x").write_bytes(b"x")
        a.hacer("INSERT INTO tarea_archivos VALUES('t','x','x',1)")
    async with portales(antes) as (a,original,datos,sesiones):
        shutil.copytree(a.clase.carpeta,datos/"tareas")
        async with rust(datos) as base:
            u=urlsplit(base)
            for rol,cookie in (("alumno",sesiones["alumno"]),("caducada","x"*43),("docente",sesiones["docente"])):
                for i in ("t","..",".","../tareas","%2e%2e","..%2f..","no-esta",""):
                    if rol=="docente" and i=="t":
                        continue
                    lee,escribe=await asyncio.open_connection(u.hostname,u.port)
                    escribe.write(f"DELETE /api/tareas/{i} HTTP/1.1\r\nHost: {u.netloc}\r\nOrigin: {base}\r\nCookie: vdi_sesion={cookie}\r\nConnection: close\r\n\r\n".encode())
                    linea=await lee.readline()
                    escribe.close()
                    assert linea.split()[1] in (b"400",b"401",b"403",b"404",b"405",b"501"),(rol,i,linea)
                    assert (datos/"tareas/t/archivos/x").exists() and (datos/"portal.db").exists(),(rol,i,linea)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        elegidas=sys.argv[2:]           # sin nombres, todas
        if not elegidas or "sin_sitio" in elegidas:
            await sin_sitio(cliente)    # antes que las demás: cambia el entorno
        await asyncio.gather(*(f(cliente) for f in (permisos,nombres,zips,topes,cortes,caida,arranque,denegados,muchas) if not elegidas or f.__name__ in elegidas))


azar=random.Random(11)
asyncio.run(principal())
