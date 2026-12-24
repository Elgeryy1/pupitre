"""Portadas de las plantillas frente a Python: permisos, imágenes hostiles, topes, cortes, fallos de la base y limpieza."""
import asyncio
from contextlib import closing
from functools import partial
import io
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import struct
import sys
import time
from urllib.parse import urlsplit
import warnings
import zlib

import aiohttp
from PIL import Image, ImageChops, ImageDraw, ImageStat
from yarl import URL
from aula_solo import comparar, examen, gente, sesiones_de
from solo_base import arrancar, portales, rust, web

warnings.simplefilter("ignore")       # imágenes enormes, a propósito
CAB=(*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie")
TOPE=5<<20
azar=random.Random(7)


# Imágenes
def foto(w=900,h=700,modo="RGB"):
    """Degradados suaves y figuras de borde nítido, distinta cada vez y sin ninguna simetría."""
    g,r=Image.linear_gradient("L").resize((w,h)),Image.radial_gradient("L").resize((w,h))
    i=Image.merge("RGB",(g,r,g.transpose(1)))
    d=ImageDraw.Draw(i)
    for _ in range(12):
        x,y=azar.randrange(w),azar.randrange(h)
        d.ellipse((x,y,x+w//5,y+h//5),fill=tuple(azar.randrange(256) for _ in "rgb"))
    return i.convert(modo)


def en(i,formato,**k):
    b=io.BytesIO()
    i.save(b,formato,**k)
    return b.getvalue()


def png(w,h,bits,tipo,filas):
    """A mano: Pillow no escribe todos los tipos, ni tamaños que no son."""
    t=lambda n,d: struct.pack(">I",len(d))+n+d+struct.pack(">I",zlib.crc32(n+d))
    return b"\x89PNG\r\n\x1a\n"+t(b"IHDR",struct.pack(">IIBBBBB",w,h,bits,tipo,0,0,0))+t(b"IDAT",zlib.compress(filas))+t(b"IEND",b"")


def png16(tipo,canales):
    return png(320,200,16,tipo,b"".join(b"\0"+b"".join(struct.pack(f">{canales}H",*(x*204,y*327,(x+y)*126,x*200)[:canales]) for x in range(320)) for y in range(200)))


FORMATOS=("PNG","JPEG","WEBP","GIF")

def buenas():
    f=foto()
    a=f.convert("RGBA")
    a.putalpha(Image.radial_gradient("L").resize(f.size))
    p=f.quantize(16)
    for F in FORMATOS:
        yield "normal "+F,en(f,F)
        yield "con basura detrás "+F,en(f,F)+b"basura"*50
        for t in ((2,1),(2,2),(3,2),(16,9),(2,5000),(5000,2),(640,360),(641,361),(5000,3),(16000,1000),(1000,16000),(1280,720)):
            yield f"{t[0]}x{t[1]} {F}",en(foto(*t) if min(t)>20 else foto(200,200).resize(t),F)
        if F!="JPEG":
            yield "transparencia "+F,en(a,F)
            yield "animada "+F,en(f,F,save_all=True,append_images=[foto(),foto()],duration=50)
        if F!="GIF":
            e=Image.Exif()
            e[0x112]=6
            yield "giro EXIF "+F,en(f,F,exif=e)
    yield "gris con transparencia",en(a.convert("LA"),"PNG")
    yield "color del todo transparente",en(Image.merge("RGBA",(*f.split(),Image.new("L",f.size))),"PNG")
    for F in ("PNG","JPEG","GIF"):
        yield "gris "+F,en(f.convert("L"),F)
    yield "blanco y negro",en(f.convert("1"),"PNG")
    yield "256 colores",en(f.convert("P"),"PNG")
    yield "16 colores",en(p,"PNG")
    yield "paleta con un color transparente PNG",en(p,"PNG",transparency=3)
    yield "paleta con un color transparente GIF",en(p,"GIF",transparency=3)
    yield "paleta con transparencias",en(p,"PNG",transparency=bytes(range(16)))
    yield "gris transparente",en(f.convert("L"),"PNG",transparency=100)
    yield "color transparente",en(f,"PNG",transparency=(0,0,0))
    yield "16 bits",png16(2,3)
    yield "16 bits y transparencia",png16(6,4)
    yield "2 bits",png(320,200,2,0,b"".join(b"\0"+bytes((x+y)%256 for x in range(80)) for y in range(200)))
    yield "4 bits",png(320,200,4,0,b"".join(b"\0"+bytes((x+y)%256 for x in range(160)) for y in range(200)))
    yield "CMYK",en(f.convert("CMYK"),"JPEG")
    for n,k in (("4:4:4",dict(subsampling=0)),("4:2:2",dict(subsampling=1)),("progresivo",dict(progressive=True)),("en RGB",dict(keep_rgb=True)),("con reinicios",dict(restart_marker_rows=1))):
        yield "JPEG "+n,en(f,"JPEG",**k)
    yield "miniatura dentro",(lambda j,m: j[:2]+b"\xff\xec"+struct.pack(">H",len(m)+2)+m+j[2:])(en(f,"JPEG"),en(foto(90,70),"JPEG"))
    yield "WEBP sin pérdida",en(f,"WEBP",lossless=True)
    yield "WEBP sin pérdida y transparente",en(a,"WEBP",lossless=True,exact=True)


def malas():
    f=foto()
    for F in FORMATOS:
        z=en(f,F)
        for n in (1,2,8,20,60,200,len(z)//2,len(z)*9//10,len(z)-30):
            yield f"{F} cortada en {n} de {len(z)}",z[:n]
    for k in (False,True):
        z=en(f,"JPEG",progressive=k)
        for n in range(1,14):
            yield f"JPEG {k} sin los últimos {n}",z[:-n]
    z=en(f,"WEBP")
    for n in (1,2,5,12):
        yield f"WEBP sin los últimos {n}",z[:-n]
    for F in ("BMP","TIFF","ICO","PPM","PDF"):
        yield F,en(f,F)
    yield "SVG",b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    yield "nada",b""
    yield "azar",azar.randbytes(100000)
    yield "un píxel de más",png(8000,5001,1,0,bytes(1001*5001))
    yield "bomba",png(30000,30000,1,0,bytes(3751*30000))
    yield "enorme",png(2**31-1,2**31-1,8,6,b"")
    yield "sin alto",png(5,0,8,2,b"")
    b=bytearray(en(f,"GIF"))
    b[6:10]=b"\xff"*4
    yield "GIF de 65535 x 65535",bytes(b)


def distintas():
    """Donde no hacen lo mismo: lo que responde cada uno. Aquí se rechaza lo que está mal aunque se pudiera adivinar."""
    f=foto()
    z=en(f,"PNG")
    for n in (5,8,12,13):
        yield f"PNG sin los últimos {n}",z[:-n],200,400
    yield "PNG con la suma mal",z[:z.index(b"IDAT")-4+8+struct.unpack(">I",z[z.index(b"IDAT")-4:][:4])[0]]+b"\0\0\0\0"+z[-12:],None,400
    yield "PNG sin paleta",png(320,200,8,3,b"".join(b"\0"+bytes(x%256 for x in range(320)) for y in range(200))),200,400
    z=en(f,"GIF")
    yield "GIF sin los últimos 3",z[:-3],400,200
    yield "GIF sin tamaño",z[:6]+bytes(4)+z[10:],200,400


def dibujada(z):
    """Lo que hace Python, antes de comprimirlo."""
    i=Image.open(io.BytesIO(z)).convert("RGB")
    a,b=min(i.width,i.height*16//9),min(i.height,i.width*9//16)
    x,y=(i.width-a)//2,(i.height-b)//2
    return i.crop((x,y,x+a,y+b)).resize((640,360))


def lejos(a,b):
    """Diferencia media por píxel del canal que más se aparta."""
    return max(ImageStat.Stat(ImageChops.difference(a,b)).mean)


def jpeg(b):
    i=Image.open(io.BytesIO(b))
    i.load()
    assert (i.format,i.size,i.mode)==("JPEG",(640,360),"RGB") and not i.getexif() and b.endswith(b"\xff\xd9"),(i.format,i.size,i.mode)
    return i


def parecida(nombre,z,py,rs):
    """El JPEG ya aparta la imagen de la original, y la de Python es la medida: la de Rust no puede apartarse mucho más que ella.
    El margen de 0,7 sobre 255 cubre el redondeo entre las dos pasadas del escalado, que Pillow hace con enteros y se nota en los tramados. Un desplazamiento de tres píxeles se sale."""
    a,b=jpeg(py),jpeg(rs)
    assert a.quantization==b.quantization,nombre        # la misma calidad
    original=dibujada(z)
    d,e=lejos(original,a),lejos(original,b)
    assert e<=d+.7,(nombre,d,e)
    return e-d


# Los dos portales
class Par:
    def __init__(self,cliente,a,original,base,datos,sesiones):
        self.cliente,self.a,self.urls,self.datos,self.sesiones=cliente,a,(original,base),datos,sesiones
        self.carpetas=(a_portadas(a),datos/"portadas")

    async def uno(self,lado,rol,metodo,i,cuerpo=None,**mas):
        url=self.urls[lado]
        cab={"Origin":url,**({"Cookie":"vdi_sesion="+self.sesiones[rol]} if rol else {}),**mas}
        async with self.cliente.request(metodo,URL(f"{url}/api/{i.lstrip(chr(47))}" if "/" in i else f"{url}/api/plantillas/{i}/portada",encoded=True),headers={k:v for k,v in cab.items() if v is not None},
                                        data=cuerpo() if callable(cuerpo) else cuerpo) as r:
            b=await r.read()
            foto=r.content_type=="image/jpeg"
            return r.status,{k:r.headers.getall(k,[]) for k in CAB},b or None if foto else json.loads(b) if b else None

    async def pide(self,*r,estado=None,**mas):
        py,rs=[await self.uno(n,*r,**mas) for n in (0,1)]
        if isinstance(py[2],bytes) and isinstance(rs[2],bytes):
            a,b=jpeg(py[2]),jpeg(rs[2])
            assert lejos(a,b)<3,(r[:3],lejos(a,b))
            assert py[:2]==rs[:2],(r[:3],py[:2],rs[:2])
        else:
            assert py==rs and py[0]!=500,(r[:3],py,rs)
        assert estado in (None,py[0]),(r[:3],py[0],py[2] if py[0]>=400 else "")
        return py

    def sueltos(self,lado=1):
        """Lo que hay sin versión: subidas en curso."""
        return [x.name for x in (self.carpetas[lado]/".provisionales").glob("*") if "." not in x.name]


def a_portadas(a):
    return Path(a.db.execute("PRAGMA database_list").fetchone()[2]).parent/"portadas"


def plantilla(a,i,dueno,estado="lista",con=None,portada=None,**k):
    k=dict(id=i,nombre="P "+i,volumen="vdi-"+i,estado=estado,creado=1,dueno=dueno,portada=portada,**k)
    a.hacer(f"INSERT INTO plantillas({','.join(k)}) VALUES({','.join('?'*len(k))})",*k.values())
    if con:
        a.hacer("INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla',?,?,?)",i,*con)
    if portada:
        (a_portadas(a)/(i+".jpg")).write_bytes(VIEJA)


VIEJA=en(foto(640,360),"JPEG")
TODOS=("alumno","docente","gestor","admin","codo","ajena","libre","examinada","otro")


def iguales(a,datos):
    """Con los dos parados: misma base y los mismos archivos."""
    comparar(a,datos,("SELECT id,estado,dueno,portada IS NULL,portada=1,abs(portada-unixepoch()*1000)<200000 FROM plantillas ORDER BY id","SELECT tipo,objeto,con,valor FROM compartido ORDER BY 1,2,3,4"))
    py,rs=(sorted(x.name for x in c.iterdir() if x.name!=".provisionales") for c in (a_portadas(a),datos/"portadas"))
    assert py==rs,(py,rs)
    assert not list((datos/"portadas/.provisionales").iterdir())


async def con(cliente,preparar,f):
    extra={}
    def antes(a):
        gente(a)
        sesiones_de(a,extra)
        extra["otro"]=a.abrir_sesion(a.crear_persona("otro","Otro","B","docente",categoria="otra",cifrada="externa$$")[0])
        preparar(a)
    async with portales(antes) as (a,original,datos,sesiones):
        sesiones.update(extra)
        shutil.copytree(a_portadas(a),datos/"portadas",dirs_exist_ok=True)
        async with rust(datos) as base:
            await f(Par(cliente,a,original,base,datos,sesiones))
        async with rust(datos):         # al arrancar se coloca lo que esperaba al próximo repaso
            pass
        iguales(a,datos)


CASOS={"mia":dict(dueno=3),"suya":dict(dueno=1),"delgestor":dict(dueno=2),"delcodo":dict(dueno=7),"delotro":dict(dueno=11),"nadie":dict(dueno=None),"oculta":dict(dueno=3,activa=0,con=("todos","")),
       "todos":dict(dueno=3,con=("todos","")),"rol":dict(dueno=1,con=("rol","alumno")),"cat":dict(dueno=1,con=("categoria","otra")),"grupo":dict(dueno=1,con=("grupo","general/A")),"persona":dict(dueno=1,con=("persona","6")),
       "tirada":dict(dueno=3,estado="papelera",con=("todos","")),"convertida":dict(dueno=3,estado="convertida"),"guardando":dict(dueno=3,estado="copiando"),"sin-plantilla":None,"debian13xfce":None,"no-esta":None}


async def permisos(cliente):
    nueva=en(foto(),"PNG")
    def antes(a):
        assert a.uno("SELECT usuario FROM personas WHERE id=11")=={"usuario":"otro"}
        examen(a)
        for i,k in CASOS.items():
            if k:
                plantilla(a,i,portada=1,**k)
                plantilla(a,i+"-sin",**k)
        for n,i in enumerate(("convertida","convertida-sin")):       # sin escritorios se eliminarían solas
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,3,3,?,?,?,1024,1,'aislada','apagado',0)",f"z{n}",f"z{n}",i,f"z{n}",f"vdi-z{n}")
        # El taller que codirige «codo» usa una plantilla ajena: eso no se la da
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES('p1','d1','Pieza','mia',1024,1,'aislada','{}',1)")
        plantilla(a,"perdida",3,portada=5)
        (a_portadas(a)/"perdida.jpg").unlink()
    async def f(p):
        vistos=set()
        for rol in (None,"caducada",*TODOS):
            p.sesiones.setdefault("caducada","x"*43)
            for i in (*CASOS,*(i+"-sin" for i in CASOS),"perdida"):
                for metodo,cuerpo in (("GET",None),("HEAD",None),("PUT",nueva),("GET",None),("PUT",b"mala"),("GET",None)):
                    vistos.add((metodo,(await p.pide(rol,metodo,i,cuerpo))[0]))
                if i!="mia" or rol!="docente":
                    vistos.add(("DELETE",(await p.pide(rol,"DELETE",i))[0]))
                    await p.pide(rol,"GET",i)
        assert {("GET",200),("GET",401),("GET",404),("PUT",200),("PUT",400),("PUT",401),("PUT",403),("PUT",404),("PUT",409),("DELETE",200),("DELETE",401),("DELETE",403),("DELETE",404),("DELETE",409)}<=vistos,vistos
        for rol,i,s in (("alumno","mia",403),("docente","mia",200),("docente","suya",404),("codo","mia",404),("gestor","mia",200),("gestor","suya",404),("gestor","delotro",404),("gestor","nadie",404),("admin","nadie",200),("otro","mia",404),("docente","oculta",200),("docente","tirada",404),("docente","guardando",409),("admin","sin-plantilla",404)):
            await p.pide(rol,"PUT",i,nueva,estado=s)
        for rol,i,s in (("examinada","todos",404),("libre","persona",404),("alumno","mia",404),("docente","mia",200)):
            await p.pide(rol,"GET",i,estado=s)
        for rol,i in (("docente","todos"),("admin","persona"),("admin","cat"),("docente","oculta"),("admin","rol"),("admin","grupo")):
            await p.pide(rol,"PUT",i,nueva,estado=200)
        for rol,i,s in (("examinada","todos",200),("libre","persona",200),("alumno","persona",404),("ajena","cat",200),("alumno","cat",404),("alumno","oculta",200),("otro","rol",404),("alumno","rol",200),("libre","grupo",200),("ajena","grupo",404)):
            await p.pide(rol,"GET",i,estado=s)
        # Origen
        for cab in ({"Origin":None},{"Origin":"http://otra"},{"Origin":"null"},{"Sec-Fetch-Site":"cross-site"},{"Sec-Fetch-Site":"same-site"},{"Sec-Fetch-Site":"same-origin"}):
            for metodo in ("GET","PUT","DELETE"):
                await p.pide("docente",metodo,"mia",nueva if metodo=="PUT" else None,estado=200 if metodo=="GET" and "Origin" in cab or "same-origin" in cab.values() else 403,**cab)
        await p.pide("docente","PUT","mia",nueva,estado=200)
        await p.pide("docente","GET","mia",estado=200)
        await p.pide("docente","GET","plantillas/mia/portada?v=5",estado=200)
    await con(cliente,antes,f)


async def cerrado(cliente):
    """En mantenimiento solo entra administración."""
    def antes(a):
        plantilla(a,"todos",3,con=("todos",""),portada=1)
        a.ajustar("mantenimiento",{"global":True,"categorias":[],"texto":"Vuelve luego"})
    async def f(p):
        for rol in ("alumno","docente","gestor","admin"):
            for metodo in ("GET","PUT","GET","DELETE"):
                r=await p.pide(rol,metodo,"todos",VIEJA if metodo=="PUT" else None)
                assert (r[0]==200)==(rol=="admin"),(rol,metodo,r[0])
    await con(cliente,antes,f)


async def imagenes(cliente,parte=0,de=1):
    a_la_vez=6
    casos=[(n,z,200,200) for n,z in buenas()]+[(n,z,400,400) for n,z in malas()]+list(distintas())
    casos+=[(f"diminuta {w}x{h} {F}",en(Image.new("RGB",(w,h),(200,30,40)),F),200,200) for w,h in ((1,1),(1,2),(1,900),(1,5000)) for F in FORMATOS]
    # Canales de 16 bits en gris: Python los recorta y sale casi todo blanco. Un GIF con el primer cuadro menor que el lienzo: Python rellena con un color de la paleta
    casos+=[("gris de 16 bits",png16(0,1),200,200),("gris de 16 bits y transparencia",png16(4,2),200,200)]
    b=bytearray(en(foto(400,300),"GIF"))
    b[6:10]=struct.pack("<HH",900,700)
    casos.append(("GIF en un lienzo mayor",bytes(b),200,200))
    f=foto()
    for F in FORMATOS:
        z=en(f,F)
        for k in range(60):
            b=bytearray(z)
            for _ in range(azar.choice((1,2,5))):
                b[azar.randrange(len(b)) if k%2 else azar.randrange(400)]=azar.randrange(256)
            casos.append((f"azar {F} {k}",bytes(b),None,None))
    casos=casos[parte::de]
    peor,cuenta=[],[0,0,0]
    def antes(a):
        for n in range(a_la_vez):
            plantilla(a,f"i{n}",3)
    async def f(p):
        async def lote(k):
            for nombre,z,s,t in casos[k::a_la_vez]:
                py,rs=await asyncio.gather(*(p.uno(n,"docente","PUT",f"i{k}",z) for n in (0,1)))
                assert rs[0] in (200,400) and s in (None,py[0]) and t in (None,rs[0]),(nombre,py,rs)
                assert py==rs or py[0]!=rs[0],(nombre,py,rs)
                cuenta[2 if py[0]!=rs[0] else py[0]==400]+=1
                if s is None and py[0]!=rs[0]:
                    print("  distinto:",nombre,py[0],rs[0])
                if rs[0]==200:
                    a,b=[(await p.uno(n,"docente","GET",f"i{k}"))[2] for n in (0,1)]
                    jpeg(b)
                    if s==py[0]==200 and nombre.startswith("diminuta"):
                        # Python recorta a una altura de cero y sale negra. Aquí queda su color.
                        assert jpeg(a).getextrema()==((0,0),)*3 and lejos(jpeg(b),Image.new("RGB",(640,360),(200,30,40)))<3,nombre
                    elif nombre.startswith("gris de 16 bits"):
                        buena=dibujada(en(Image.frombytes("L",(320,1),bytes(x*204>>8 for x in range(320))).resize((320,200)),"PNG"))
                        assert lejos(jpeg(b),buena)<2,(nombre,lejos(jpeg(b),buena))
                    elif s==py[0]==200 and nombre!="GIF en un lienzo mayor":
                        peor.append((await asyncio.to_thread(parecida,nombre,z,a,b),nombre))
        await asyncio.gather(*(lote(k) for k in range(a_la_vez)))
        # Que la tolerancia sirva para algo: girada, en espejo o movida tres píxeles no pasa
        z=en(foto(),"PNG")
        o=dibujada(z)
        for i in (o.transpose(0),o.transpose(1),o.transpose(3),ImageChops.offset(o,3,0),ImageChops.offset(o,0,3),o.convert("L").convert("RGB")):
            try:
                parecida("",z,en(o,"JPEG",quality=84),en(i,"JPEG",quality=84))
            except AssertionError:
                continue
            raise AssertionError("la comparación no distingue")
    await con(cliente,antes,f)
    peor.sort()
    print("imágenes:",cuenta[0],"aceptadas por los dos,",cuenta[1],"rechazadas por los dos,",cuenta[2],"distintas. Lo que más se aparta de Python:",*(f"{n} {d:.2f}" for d,n in peor[-3:]))


def memoria(pid):
    return int([x for x in Path(f"/proc/{pid}/status").read_text().splitlines() if x.startswith("VmHWM")][0].split()[1])//1024


async def abrir(p,lado,i,largo,rol="docente",metodo="PUT"):
    """Una petición a mano, para dejarla a medias o con un camino que aiohttp arreglaría."""
    u=urlsplit(p.urls[lado])
    lee,escribe=await asyncio.open_connection(u.hostname,u.port)
    escribe.write(f"{metodo} /api/plantillas/{i}/portada HTTP/1.1\r\nHost: {u.netloc}\r\nOrigin: {p.urls[lado]}\r\nCookie: vdi_sesion={p.sesiones[rol]}\r\nContent-Length: {largo}\r\n\r\n".encode())
    await escribe.drain()
    return lee,escribe


async def estado(lee):
    return int((await asyncio.wait_for(lee.readline(),30)).split()[1])


async def hasta(f,texto,plazo=10):
    fin=time.monotonic()+plazo
    while time.monotonic()<fin:
        if f():
            return
        await asyncio.sleep(.02)
    raise AssertionError(texto)


async def topes(cliente):
    def antes(a):
        plantilla(a,"t",3)
    async def f(p):
        z=en(foto(),"JPEG")
        justa=z+bytes(TOPE-len(z))
        def trozos(b):
            async def g():
                for n in range(0,len(b),70000):
                    yield b[n:n+70000]
            return g
        for cuerpo in (justa,trozos(justa)):
            await p.pide("docente","PUT","t",cuerpo,estado=200)
        antes_=(await p.uno(1,"docente","GET","t"))[2]
        for cuerpo in (justa+b"x",trozos(justa+b"x"),trozos(justa*3)):
            await p.pide("docente","PUT","t",cuerpo,estado=413)
        await p.pide("docente","PUT","t",trozos(b""),estado=400)
        # Se rechaza por lo que anuncia, sin esperar a que llegue
        lee,escribe=await abrir(p,1,"t",10**15)
        assert await estado(lee)==413
        escribe.close()
        assert (await p.uno(1,"docente","GET","t"))[2]==antes_ and not p.sueltos()
        await p.pide("docente","GET","t",estado=200)
    await con(cliente,antes,f)


def exploraciones(veces):
    """Un JPEG progresivo muy grande con la última exploración repetida miles de veces: ocupa poco y se tardaría minutos."""
    z=en(Image.new("L",(7000,5700)),"JPEG",progressive=True)
    sitios=[n for n in range(len(z)-1) if z[n:n+2]==b"\xff\xda"]
    ultima=z[sitios[-1]:-2]
    return z[:-2]+ultima*min(veces,(TOPE-len(z))//len(ultima))+b"\xff\xd9"


async def carga(cliente):
    """Solo Rust: memoria y tiempo con lo más grande que cabe, muchas a la vez y el portal atendiendo mientras."""
    async with portales(lambda a: [gente(a),*(plantilla(a,f"c{n}",3) for n in range(24))]) as (a,original,datos,sesiones):
        proceso=await arrancar(datos)
        try:
            base=(await proceso.stdout.readline()).decode().split()[-1]
            p=Par(cliente,a,original,base,datos,sesiones)
            # Las estrechas se descodifican enteras y se recortan mucho: sin optimizar, lo lento es escalar
            alta=(2500,16000)
            for nombre,z,s in (("40 millones de 16 bits con transparencia",png(8000,5000,16,6,bytes(64001*5000)),200),("en JPEG",en(foto(250,1600).resize(alta),"JPEG",quality=50,progressive=True),200),("en WEBP",en(Image.new("RGB",alta,(9,99,9)),"WEBP"),200),
                               ("en GIF",en(Image.new("P",alta),"GIF"),200),("miles de exploraciones",exploraciones(10**6),400)):
                assert len(z)<=TOPE,(nombre,len(z))
                t0=time.monotonic()
                tarea=asyncio.create_task(p.uno(1,"docente","PUT","c0",z))
                await asyncio.sleep(.1)
                t1=time.monotonic()
                assert (await p.uno(1,"docente","GET","acceso/sesion"))[0]==200 and time.monotonic()-t1<.5,nombre
                r=await tarea
                print(f"  {nombre}: {len(z)>>10} KB, {time.monotonic()-t0:.1f} s, memoria máxima {memoria(proceso.pid)} MB")
                assert r[0]==s and time.monotonic()-t0<20,(nombre,r)
            assert memoria(proceso.pid)<700,memoria(proceso.pid)
            media=en(foto(2000,1250),"JPEG")
            # Con más de las que caben se rechazan las que sobran, y no queda nada a medias
            res=[r[0] for r in await asyncio.gather(*(p.uno(1,"docente","PUT",f"c{n}",media) for n in range(24)))]
            assert set(res)=={200,429} and res.count(200)>=8,res
            for n,s in enumerate(res):
                assert (await p.uno(1,"docente","GET",f"c{n}"))[0]==(200 if s==200 or n==0 else 404)
            assert (await p.uno(1,"docente","PUT","c1",VIEJA))[0]==200 and not p.sueltos()
            assert memoria(proceso.pid)<700,memoria(proceso.pid)
            # A la misma plantilla: gana una entera, y la versión no se repite
            fotos=[en(Image.new("RGB",(64,36),(n*30,0,255-n*30)),"PNG") for n in range(8)]
            assert [r[0] for r in await asyncio.gather(*(p.uno(1,"docente","PUT","c2",z) for z in fotos))]==[200]*8
            b=jpeg((await p.uno(1,"docente","GET","c2"))[2])
            assert min(lejos(b,Image.new("RGB",(640,360),(n*30,0,255-n*30))) for n in range(8))<3 and not p.sueltos()
        finally:
            proceso.terminate()
            await proceso.wait()
        async with rust(datos):
            assert not list((datos/"portadas/.provisionales").iterdir())


async def cortes(cliente):
    def antes(a):
        for i in ("corte","sale","borra","pierde"):
            plantilla(a,i,3 if i!="sale" else 2,portada=1)
    async def f(p):
        z=en(foto(),"PNG")
        z+=bytes(900000-len(z))
        async def a_medias(i,rol="docente"):
            lee,escribe=await abrir(p,1,i,len(z),rol)
            escribe.write(z[:400000])
            await escribe.drain()
            await hasta(lambda: p.sueltos(),"no empieza")
            return lee,escribe
        for brusco in (True,False):
            _,escribe=await a_medias("corte")
            assert (await asyncio.wait_for(p.uno(1,"docente","GET","corte"),2))[2]==VIEJA
            escribe.transport.abort() if brusco else escribe.close()
            await hasta(lambda: not p.sueltos(),"quedan restos")
            assert (await p.uno(1,"docente","GET","corte"))[2]==VIEJA
        # Al acabar se vuelve a mirar todo. Python solo lo mira al empezar
        async def orden(rol,metodo,ruta,d={}):
            r=await p.uno(1,rol,metodo,ruta,json.dumps(d).encode(),**{"Content-Type":"application/json"})
            assert r[0]==200,r
            return r[2]
        for i,rol,cambio,s in (("sale","gestor",("gestor","POST","/salir"),401),("pierde","docente",("admin","POST","plantillas/pierde/dueno",{"dueno":2}),404),("borra","docente",("docente","DELETE","plantillas/borra"),404)):
            lee,escribe=await a_medias(i,rol)
            await orden(*cambio)
            escribe.write(z[400000:])
            assert await estado(lee)==s,i
            escribe.close()
            await hasta(lambda: not p.sueltos(),"quedan restos")
            assert (await p.uno(1,"admin","GET",i))[2]==VIEJA,i
        # Lo mismo en Python, para comparar al final
        p.a.hacer("DELETE FROM sesiones WHERE huella IN(SELECT huella FROM sesiones WHERE persona=2)")
        for r in (("admin","POST","plantillas/pierde/dueno",b'{"dueno":2}'),("docente","DELETE","plantillas/borra",None)):
            assert (await p.uno(0,*r,**{"Content-Type":"application/json"}))[0]==200
        # En la papelera la conserva
        await p.pide("docente","GET","borra",estado=200)
    await con(cliente,antes,f)


async def caida(cliente):
    """Solo Rust: cierre de golpe en cada momento, base que falla y restos de otras veces."""
    def antes(a):
        gente(a)
        for i in ("t","u","mal","peor","tarde"):
            plantilla(a,i,3,portada=1)
        plantilla(a,"nueva",3)
    async with portales(antes) as (a,original,datos,sesiones):
        carpeta=datos/"portadas"
        shutil.copytree(a_portadas(a),carpeta)
        espera=carpeta/".provisionales"
        def en_base(i):
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                return db.execute("SELECT portada FROM plantillas WHERE id=?",(i,)).fetchone()[0]
        roja,azul=(en(Image.new("RGB",(64,36),c),"PNG") for c in ((255,0,0),(0,0,255)))
        es=lambda b,c: lejos(jpeg(b),Image.new("RGB",(640,360),c))<3
        proceso=await arrancar(datos)
        try:
            p=Par(cliente,a,original,(await proceso.stdout.readline()).decode().split()[-1],datos,sesiones)
            assert (await p.uno(1,"docente","PUT","u",roja))[0]==200 and (await p.uno(1,"docente","PUT","nueva",azul))[0]==200
            _,escribe=await abrir(p,1,"t",10**6)
            escribe.write(b"m"*400000)
            await hasta(lambda: p.sueltos(),"no empieza")
        finally:
            proceso.kill()          # con una a medias y otras dos confirmadas que aún no están en su sitio
            await proceso.wait()
        assert (carpeta/"u.jpg").read_bytes()==VIEJA and not (carpeta/"nueva.jpg").exists() and len(p.sueltos())==1
        # Restos: una foto que no se llegó a confirmar, una plantilla que ya no está, imágenes de escritorios y archivos de otros
        (espera/"t.99").write_bytes(b"sin confirmar")
        (espera/"no-esta.5").write_bytes(b"x")
        for n in ("no-esta.jpg","e.jpg","notas.txt"):
            (carpeta/n).write_bytes(b"x")
        fuera=datos/"fuera"
        fuera.mkdir()
        (fuera/"x.jpg").write_bytes(b"x")
        (carpeta/"enlace.jpg").symlink_to(fuera/"x.jpg")
        async with rust(datos) as base:
            p.urls=(original,base)
            assert not list(espera.iterdir()) and sorted(x.name for x in carpeta.iterdir())==sorted([".provisionales","e.jpg","enlace.jpg","notas.txt",*(i+".jpg" for i in ("mal","nueva","peor","t","tarde","u"))])
            assert es((carpeta/"u.jpg").read_bytes(),(255,0,0)) and es((carpeta/"nueva.jpg").read_bytes(),(0,0,255))
            assert (await p.uno(1,"docente","GET","t"))[2]==VIEJA and es((await p.uno(1,"docente","GET","u"))[2],(255,0,0))
        # La base falla al cambiar la fila, y luego al confirmar, que es cuando la foto nueva ya tiene nombre. Solo se puede escribir en las tablas conocidas: se toma una sin uso
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER uno BEFORE UPDATE OF portada ON plantillas WHEN NEW.id='mal' BEGIN SELECT RAISE(ABORT,'fallo'); END;"
                             "DROP TABLE bienvenidas; CREATE TABLE bienvenidas(x INTEGER REFERENCES personas(id) DEFERRABLE INITIALLY DEFERRED);"
                             "CREATE TRIGGER dos AFTER UPDATE OF portada ON plantillas WHEN NEW.id='peor' BEGIN INSERT INTO bienvenidas VALUES(-9); END;"
                             "UPDATE plantillas SET portada=9000000000000 WHERE id='tarde'")
        async with rust(datos) as base:
            p.urls=(original,base)
            for i in ("mal","peor"):
                for metodo,z in (("PUT",roja),("DELETE",None)):
                    assert (await p.uno(1,"docente",metodo,i,z))[0]==500,(i,metodo)
                    assert (await p.uno(1,"docente","GET",i))[2]==VIEJA and not p.sueltos(),(i,metodo)
            assert [x.name.split(".")[0] for x in espera.iterdir()]==["peor"],"no ha llegado a confirmar"
            r=[await p.uno(1,"docente",*x) for x in (("PUT","t",azul),("DELETE","t"))]
            assert [x[0] for x in r]==[200,200],r
            assert (await p.uno(1,"docente","GET","t"))[0]==404 and not (carpeta/"t.jpg").exists()
            assert not list(espera.iterdir()),"al quitar una se repasan todas"
            assert (carpeta/"peor.jpg").read_bytes()==(carpeta/"mal.jpg").read_bytes()==VIEJA
            assert (await p.uno(1,"docente","PUT","tarde",roja))[0]==200
            # No se puede escribir: se conserva la anterior
            espera.chmod(0o500)
            try:
                if os.geteuid():
                    assert (await p.uno(1,"docente","PUT","u",azul))[0]==500 and es((await p.uno(1,"docente","GET","u"))[2],(255,0,0))
            finally:
                espera.chmod(0o700)
        assert [en_base(i) for i in ("mal","peor","t","tarde")]==[1,1,None,9000000000001]
        async with rust(datos):
            assert es((carpeta/"tarde.jpg").read_bytes(),(255,0,0)) and (fuera/"x.jpg").exists()
        shutil.rmtree(carpeta)
        async with rust(datos) as base:
            p.urls=(original,base)
            assert (await p.uno(1,"docente","GET","u"))[0]==404 and (await p.uno(1,"docente","PUT","u",azul))[0]==200
            assert oct(carpeta.stat().st_mode)[-3:]==oct(espera.stat().st_mode)[-3:]=="700"


async def limpieza(cliente):
    """Al irse la plantilla se va su portada. Si aún puede volver, se queda."""
    def antes(a):
        for i in ("adios","vuelve","fija"):
            plantilla(a,i,3 if i!="adios" else 11,portada=1)
        a.ajustar("papelera",{"horas":168,"categorias":{"otra":0}})
        (a_portadas(a)/"e.jpg").write_bytes(b"de un escritorio")
    async def f(p):
        await p.pide("otro","PUT","adios",VIEJA,estado=200)
        await p.pide("otro","DELETE","plantillas/adios",estado=200)
        await p.pide("docente","DELETE","plantillas/vuelve",estado=200)
        for c in p.carpetas:
            await hasta(lambda: not (c/"adios.jpg").exists(),"no se retira",15)
        await hasta(lambda: not list((p.carpetas[1]/".provisionales").iterdir()),"quedan restos")
        await p.pide("admin","GET","adios",estado=404)
        await p.pide("docente","GET","vuelve",estado=200)
        await p.pide("docente","GET","fija",estado=200)
    await con(cliente,antes,f)


async def denegados(cliente):
    """Una petición denegada no toca el disco, tampoco con una ruta que sale de la carpeta."""
    async with portales(lambda a: [gente(a),plantilla(a,"t",3,portada=1),plantilla(a,"suya",1,portada=1)]) as (a,original,datos,sesiones):
        shutil.copytree(a_portadas(a),datos/"portadas")
        async with rust(datos) as base:
            for f in ("portal.jpg","portadas/portal.jpg.txt",".jpg","x.5"):
                (datos/f).write_bytes(b"intacto")
            p=Par(cliente,a,original,base,datos,{**sesiones,"caducada":"x"*43})
            def disco():
                return sorted((str(x.relative_to(datos)),x.stat().st_mtime_ns,x.stat().st_ino) for x in [datos,*datos.rglob("*")] if not x.name.startswith(("portal.db",".estado.json")) and x!=datos)      # el latido se escribe solo
            antes=disco()
            for metodo in ("GET","PUT","DELETE"):
                for rol in ("alumno","caducada","docente"):
                    for i in ("t","suya","..",".","../portal","../../portal","%2e%2e","..%2fportal","..%2F..%2Fportal","t%00","t/../..","no-esta","","portal.jpg","%2e"):
                        if rol=="docente" and i=="t":
                            continue
                        lee,escribe=await abrir(p,1,i,len(VIEJA) if metodo=="PUT" else 0,rol,metodo)
                        if metodo=="PUT":
                            escribe.write(VIEJA)
                        s=await estado(lee)
                        escribe.close()
                        assert s in (400,401,403,404,405,501),(metodo,rol,i,s)
                        assert disco()==antes,(metodo,rol,i,s)
            # Otra página no puede cambiarla aunque la sesión valga
            for metodo in ("PUT","DELETE"):
                assert (await p.uno(1,"docente",metodo,"t",VIEJA,Origin="http://otra"))[0]==403 and disco()==antes
            assert (await p.uno(1,"docente","GET","t"))[2]==VIEJA and disco()==antes
            assert (await p.uno(1,"docente","PUT","t",VIEJA))[0]==200 and disco()!=antes       # y que la comprobación ve los cambios


async def main(partes):
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def pasa(f):
            t0=time.monotonic()
            await f(cliente)
            print(f"{getattr(f,'__name__','imagenes')}: bien, {time.monotonic()-t0:.1f} s",flush=True)
        if partes:
            # «imagenes/0/3» es el primer tercio: así se reparten entre varios procesos
            return await asyncio.gather(*(pasa(partial(globals()[f],parte=int(n[0]),de=int(n[1])) if n else globals()[f]) for f,*n in (x.split("/") for x in partes)))
        await pasa(carga)               # sola, porque mide tiempos
        await asyncio.gather(*map(pasa,(permisos,cerrado,topes,cortes,caida,limpieza,denegados,imagenes)))


if __name__=="__main__":
    asyncio.run(main(sys.argv[2:]))
