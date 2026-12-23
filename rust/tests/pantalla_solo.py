"""La pantalla y el sonido por WebSocket frente a Python: qué llega a la máquina, qué vuelve, quién consta y cuándo se corta."""
import asyncio
import base64
from contextlib import closing
import json
import os
import random
import re
import sqlite3
import struct
import sys
import time

import aiohttp
from aula_solo import examen
from directo_solo import CERRADA, GRUPO, TODOS, Canal, ConPantalla, Maquina, Par, aulas, espera, gente
from solo_base import portales, rust
from vdi.partes.examen import PERMISOS

IDS=("e","f","g","l","m","o","p","s","x","y","b","nada")
AMPLIADO=struct.unpack(">i",b"\xc0\xa1\xe5\xce")[0]
HOLA=b"RFB 003.008\n\x01\x01"
OIR=struct.pack(">BBHBBI",255,1,2,3,2,48000)+struct.pack(">BBH",255,1,0)
TABLAS=("SELECT id,persona,escritorio,abs(inicio-unixepoch())<300,fin>=inicio FROM conexiones ORDER BY id","SELECT id,visto IS NULL OR abs(visto-unixepoch())<300 FROM escritorios ORDER BY id",
        "SELECT escritorio,persona,abs(entro-unixepoch())<300,salio IS NULL,cortes,aviso FROM examen_puestos ORDER BY 1","SELECT examen,escritorio,tipo,texto FROM examen_marcas ORDER BY rowid",
        "SELECT examen,persona,que,veces FROM examen_intentos ORDER BY 1,2,3","SELECT escritorio,quien FROM enlaces ORDER BY 1")


def tecla(n,baja=1): return struct.pack(">BBxxI",4,baja,n)
def raton(b,x,y): return struct.pack(">BBHH",5,b,x,y)
def texto(t): return struct.pack(">Bxxxi",6,len(t))+t
def formatos(*l): return struct.pack(f">BxH{len(l)}i",2,len(l),*l)


class Tubo:
    """Un dominio de libvirt con una sola pantalla VNC, que es la que oye el sonido."""
    def __init__(self,motor,u): self.motor,self.u=motor,u
    def XMLDesc(self): return "<domain><devices>"+"<graphics type='vnc'/>"*(self.u not in self.motor.ciegas)+"</devices></domain>"
    def openGraphicsFD(self,n,_): return self.motor.pantalla(self.u)
    def reset(self,_): pass


class Motor(ConPantalla):
    ciegas=("f",)
    def dominio(self,u): return Tubo(self,u) if u in self.vivos else None


class Cruda(Maquina):
    """Entiende lo que llega como lo haría QEMU y lo guarda tal cual, conexión por conexión."""
    def __init__(self):
        super().__init__()
        self.flujos,self.salidas,self.fines=[],[],[]

    async def atender(self,lee,escribe):
        flujo,n=bytearray(),len(self.flujos)
        self.flujos.append(flujo)
        self.salidas.append(escribe)
        self.fines.append(False)
        async def toma(k):
            d=await lee.readexactly(k)
            flujo.extend(d)
            return d
        try:
            for dice,k in ((b"RFB 003.008\n",12),(b"\x01\x01",1),(bytes(4),1)):
                escribe.write(dice)
                await toma(k)
            escribe.write(struct.pack(">HH16sI",4,2,bytes(16),4)+b"QEMU")
            while t:=await toma(1):
                t=t[0]
                if t in (0,3,4,5,250):
                    d=await toma({0:19,3:9,4:7,5:5,250:3}[t])
                    if t==3:
                        x,y,w,h=(0,0,4,2) if not d[0] else await self.puntos.get()
                        escribe.write(struct.pack(">BxH4Hi",0,1,x,y,w,h,0)+bytes((40,90,160,0))*(w*h))
                elif t==2:
                    await toma(4*struct.unpack(">xH",await toma(3))[0])
                elif t==6:
                    await toma(abs(struct.unpack(">xxxi",await toma(7))[0]))
                elif t==251:
                    await toma(16*(await toma(7))[5])
                elif t==255:
                    if (await toma(1))[0]==0:
                        await toma(10)
                    elif struct.unpack(">H",await toma(2))[0]==2:
                        await toma(6)
                else:
                    raise AssertionError(t)
        except (asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            self.fines[n]=True
            escribe.close()


class Cruce(Canal):
    """Lo que llega al navegador, seguido: cada portal lo parte como quiere."""
    def __init__(self,ws):
        self.dato,self.trozos=bytearray(),[]
        super().__init__(ws)

    async def leer(self):
        while (m:=await self.ws.receive()).type not in CERRADA:
            if m.type==aiohttp.WSMsgType.BINARY:
                self.dato+=m.data
                self.trozos.append(m.data)
        self.fin=(time.monotonic(),self.ws.close_code)


class Todo:
    """Lo de Aulas y las fichas de enlace de cada portal con el mismo nombre."""
    def __init__(self,x): self.x,self.fichas,self.pide,self.solas=x,{},x.pide,True

    def ruta(self,i,que): return f"/api/escritorios/{i}/{que}" if i else "/api/enlace/"+que

    async def enlaza(self,rol,i,nombre):
        l=[]
        for url in self.x.urls:
            async with self.x.cliente.post(url+f"/api/visores/{i}/enlace",headers=self.x.cabeceras(url,rol),json={}) as r:
                assert r.status==201,await r.text()
                l.append(re.fullmatch(r"/enlace#([\w-]{43})",(await r.json())["ruta"])[1])
        self.fichas[nombre]=l

    async def abre(self,rol,i,que="pantalla",enlace=None,saluda=True,**mas):
        par=Par()
        for n,url in enumerate(self.x.urls):
            pon=dict(protocols=("binary","ficha."+self.fichas[enlace][n])) if enlace else {}
            ws=await self.x.cliente.ws_connect(url+self.ruta(i,que),headers=self.x.cabeceras(url,rol),**pon,**mas)
            assert ws.protocol==("binary" if enlace else None),ws.protocol
            par.l.append(Cruce(ws))
        if que=="pantalla" and saluda:
            await par.envia(HOLA)
        return par

    async def llama(self,rol,i,que="pantalla",quita=(),enlace=None,protocolo=None,**pon):
        """La petición a mano, para ver con qué se rechaza. La que se acepta se cierra enseguida."""
        res=[]
        for n,url in enumerate(self.x.urls):
            h={**self.x.cabeceras(url,rol),"Upgrade":"websocket","Connection":"Upgrade","Sec-WebSocket-Version":"13","Sec-WebSocket-Key":base64.b64encode(os.urandom(16)).decode()}
            if enlace or protocolo is not None:
                h["Sec-WebSocket-Protocol"]=protocolo if protocolo is not None else "ficha."+self.fichas[enlace][n]
            h={k:v for k,v in {**h,**{k.replace("_","-"):v for k,v in pon.items()}}.items() if k not in quita}
            async with self.x.cliente.get(url+self.ruta(i,que),headers=h) as r:
                cab={k:v for k,v in r.headers.items() if k in ("Content-Security-Policy","X-Frame-Options","Cache-Control","Upgrade","Sec-WebSocket-Protocol")}
                res.append((r.status,cab,await r.json() if r.status>400 else None))
                r.close()
        assert res[0]==res[1],(rol,i,que,quita,enlace,protocolo,pon,res)
        if que=="pantalla" and res[0][0]==101 and self.solas:      # cada portal tarda lo suyo en apuntar que se ha cerrado
            await self.nadie()
        return res[0][0],(res[0][2] or {}).get("error")

    async def nadie(self):
        """Hasta que ya no conste nadie en ninguno de los dos."""
        await self.estado("admin",lambda l: not any(e["dentro"] or e["en_uso"] for e in l.values()))

    async def estado(self,rol,vale=lambda l: True,tope=5):
        limite=time.monotonic()+tope
        while True:
            l=[]
            for url in self.x.urls:
                async with self.x.cliente.get(url+"/api/estado",headers=self.x.cabeceras(url,rol)) as r:
                    d=await r.json()
                    assert r.status==200,d
                    l.append({e["id"]:{"dentro":e.get("dentro") or [],"en_uso":e.get("en_uso") or False,"mirando":e.get("mirando")} for e in d["escritorios"]})
            if l[0]==l[1] and vale(l[0]):
                return l[0]
            assert time.monotonic()<limite,(rol,[p for p in zip(l[0].items(),l[1].items()) if p[0]!=p[1]] or l[0])
            await asyncio.sleep(.02)

    async def llega(self,i,n,final,tope=5):
        """Lo mismo en las dos máquinas por su conexión n, acabado en eso."""
        maquinas=self.x.maquinas[i]
        def listo():
            l=[bytes(m.flujos[n]) if len(m.flujos)>n else None for m in maquinas]
            return l[0] is not None and l[0]==l[1] and l[0].endswith(final)
        await espera(listo,tope,lambda: [(len(m.flujos),bytes(m.flujos[n][-80:]) if len(m.flujos)>n else None) for m in maquinas])
        return bytes(maquinas[0].flujos[n])

    async def suelta(self,i,n=None,tope=5):
        """Las máquinas se quedan sin esa conexión, o sin ninguna."""
        await espera(lambda: all(all(m.fines) if n is None else m.fines[n] for m in self.x.maquinas[i]),tope,lambda: [m.fines for m in self.x.maquinas[i]])

    def dice(self,i,n,dato):
        for m in self.x.maquinas[i]:
            m.salidas[n].write(dato)

    async def lee(self,par,vale,tope=5):
        await espera(lambda: par.l[0].dato==par.l[1].dato and vale(par.l[0].dato),tope,lambda: [(len(c.dato),bytes(c.dato[-60:]),c.fin) for c in par.l])


def abiertas(cliente,preparar=gente,maquinas=("e",),motor=None):
    return aulas(cliente,preparar,maquinas,motor or Motor(),Cruda,TABLAS)


async def rechazos(cliente):
    """Quién puede ver y oír qué, y con qué se le dice que no."""
    def inicio(a):
        gente(a)
        examen(a)
        a.hacer("UPDATE escritorios SET visores='{\"navegador\":false,\"programa\":true}' WHERE id='g'")
    async with abiertas(cliente,inicio,("e","g","l","m","o","s","x")) as x:
        t,vistos=Todo(x),{}
        for rol in (None,*TODOS):
            for i in IDS:
                for que in ("pantalla","sonido"):
                    vistos[rol,i,que]=(await t.llama(rol,i,que))[0]
        await t.nadie()
        esperado={(None,"e"):(401,401),("alumno","e"):(101,101),("ajena","g"):(403,403),("docente","e"):(101,409),("ajena","e"):(404,404),("codo","s"):(101,409),("admin","y"):(409,409),
                  ("suelto","s"):(101,101),("libre","l"):(101,101),("examinada","x"):(101,409),("examinada","y"):(409,409),("alumno","p"):(404,404),("alumno","o"):(404,404),("docente","m"):(101,101)}
        assert {k:(vistos[*k,"pantalla"],vistos[*k,"sonido"]) for k in esperado}==esperado,[(k,vistos[*k,"pantalla"],vistos[*k,"sonido"]) for k in esperado]
        ws=("Upgrade","Connection")
        for i,que in (("e","pantalla"),("e","sonido"),("nada","pantalla"),("nada","sonido"),("b","pantalla"),("g","sonido")):
            for quita,pon in ((("Origin",),{}),((),dict(Origin="http://otra.es")),((),dict(Origin="null")),((),dict(Sec_Fetch_Site="cross-site")),((),dict(Sec_Fetch_Site="same-origin")),(ws,{}),((*ws,"Origin"),{}),
                              ((),dict(Sec_WebSocket_Version="5")),(("Sec-WebSocket-Version",),{}),((),dict(Sec_WebSocket_Key="corta")),(("Sec-WebSocket-Key",),{})):
                for rol in (None,"alumno"):
                    await t.llama(rol,i,que,quita,**pon)
        # Los enlaces
        for rol,i in (("alumno","e"),("docente","m"),("libre","l"),("ajena","g"),("suelto","s")):
            await t.enlaza(rol,i,i)
        for que in ("pantalla","sonido"):
            for i in t.fichas:
                await t.llama(None,"",que,enlace=i)
                await t.llama("docente","",que,enlace=i)
                await t.llama(None,"",que,("Origin",),enlace=i)
                await t.llama(None,"",que,ws,enlace=i)
            for p in ("","binary","ficha.","ficha.nada","binary, ficha."+"a"*43,"otra,ficha.ñ".encode().decode("latin1"),"ficha."+"a"*200):
                await t.llama(None,"",que,protocolo=p)
            await t.llama(None,"",que)
        await t.nadie()
        # Sin sonido, y sin navegador, en todo el portal
        for d in (dict(sonido=False),dict(navegador=False),dict(navegador=True,enlaces=False)):
            await t.pide("admin","POST","ajustes/visores",d,200)
            for que in ("pantalla","sonido"):
                for rol,i in (("alumno","e"),("docente","e"),("docente","m"),("admin","x"),("examinada","x")):
                    await t.llama(rol,i,que)
                for i in ("e","m"):
                    await t.llama(None,"",que,enlace=i)
        await t.nadie()
        await asyncio.gather(*(t.suelta(i) for i in x.maquinas))


async def puente(cliente):
    """Lo que escribe el navegador, mirado mensaje a mensaje, y lo que contesta la máquina, tal cual."""
    async with abiertas(cliente) as x:
        t,azar=Todo(x),random.Random(7)
        ana=await t.abre("alumno","e")
        await t.llega("e",0,HOLA)
        await t.lee(ana,lambda d: d.endswith(b"QEMU"))
        ajuste=struct.pack(">BxxxBBBBHHHBBBxxx",0,32,24,0,1,255,255,255,16,8,0)
        await ana.envia(ajuste+formatos(0,-316,AMPLIADO,-308))
        assert (await t.llega("e",0,formatos(0,AMPLIADO,-308)))==HOLA+ajuste+formatos(0,AMPLIADO,-308)
        # A trozos de cualquier tamaño
        cosas=[tecla(97),tecla(97,0),raton(1,3,1),raton(0,4,2),texto(b"hola"),struct.pack(">BBHII",255,0,1,65,30),struct.pack(">BBHII",255,0,0,65,30),struct.pack(">BxHHBxIHHHHI",251,800,600,1,0,0,0,800,600,0),
               struct.pack(">BBHBBI",255,1,2,3,2,48000),struct.pack(">BBH",255,1,1),formatos(-308,0),struct.pack(">BB2x",250,1)]
        todo=b"".join(azar.choice(cosas) for _ in range(600))+raton(0,9,9)
        k=0
        while k<len(todo):
            n=azar.choice((1,2,3,7,50,900))
            await ana.envia(todo[k:k+n])
            k+=n
        await t.llega("e",0,raton(0,9,9))
        # De la máquina al navegador, sin tocar
        sale=azar.randbytes(700_000)
        t.dice("e",0,sale)
        await t.lee(ana,lambda d: d.endswith(sale[-50:]))
        # El mensaje más grande que cabe, y uno que no
        grande=texto(bytes(2**20))+tecla(98)+tecla(98,0)
        grande+=raton(0,1,1)*((2**21-1-len(grande))//6)
        await ana.envia(grande+raton(0,1,1)[:2**21-1-len(grande)])
        await espera(lambda: all(len(m.flujos[0])>2_000_000 for m in x.maquinas["e"]),20,lambda: [len(m.flujos[0]) for m in x.maquinas["e"]])
        await t.llega("e",0,raton(0,1,1),20)
        assert ana.abierto()
        await ana.cierra()
        await t.suelta("e")
        n=1
        for malo,codigo in ((bytes(2**21),1009),(b"\x07",1000),(b"\xff\x02",1000),(struct.pack(">Bxxxi",6,2**20+1),1000),("texto",1000),(b"RFB",None)):
            par=await t.abre("alumno","e")
            await t.llega("e",n,HOLA)
            await par.envia(tecla(65)+raton(3,7,8))
            await t.llega("e",n,raton(3,7,8))
            await par.envia(malo)
            if codigo:
                await par.cerrado(codigo=codigo)
            else:
                await asyncio.sleep(.2)
                await par.cierra()
            await t.suelta("e",n)
            # Al irse no queda nada pulsado
            if codigo:
                await t.llega("e",n,tecla(65,0)+raton(0,7,8))
            n+=1
        for malo in (b"RFB 003.003\n",b"RFB 003.008\n\x02",b"GET / HTTP/1.1\r\n"):
            par=await t.abre("alumno","e",saluda=False)
            await par.envia(malo)
            await par.cerrado()
            await t.suelta("e",n)
            await t.llega("e",n,b"")
            n+=1
        # La máquina se para, o cierra el navegador sin despedirse
        par=await t.abre("alumno","e")
        await t.llega("e",n,HOLA)
        for m in x.maquinas["e"]:
            m.salidas[n].close()
        await par.cerrado()
        n+=1
        par=await t.abre("alumno","e")
        await par.envia(tecla(66))
        await t.llega("e",n,tecla(66))
        for c in par.l:
            c.ws._response.connection.transport.abort()
        await t.suelta("e",n)
        await t.llega("e",n,tecla(66)+tecla(66,0))
        await t.nadie()


async def mando(cliente):
    """Quién teclea: su dueño salvo con la clase parada, y quien ha pulsado «Controlar»."""
    async with abiertas(cliente) as x:
        t=Todo(x)
        ana=await t.abre("alumno","e")
        await t.llega("e",0,HOLA)
        doc=await t.abre("docente","e")
        await t.llega("e",1,HOLA)
        canal=await x.canal("alumno","e")
        await canal.hasta(lambda r: r["dentro"]==[dict(nombre="Docente",modo="mirar")])
        await doc.envia(formatos(0,AMPLIADO)+tecla(97)+raton(1,2,2)+texto(b"no")+struct.pack(">BxHHBxIHHHHI",251,8,6,1,0,0,0,8,6,0)+formatos(1,AMPLIADO))
        assert await t.llega("e",1,formatos(1))==HOLA+formatos(0)+formatos(1)
        await x.pide("docente","POST","aula/modo",dict(escritorio="e",modo="controlar"),200)
        await t.llega("e",1,formatos(1,AMPLIADO))
        await canal.hasta(lambda r: r["dentro"]==[dict(nombre="Docente",modo="controlar")])
        await doc.envia(tecla(97)+raton(1,2,2)+texto(b"si")+struct.pack(">BxHHBxIHHHHI",251,8,6,1,0,0,0,8,6,0)+tecla(98))
        await t.llega("e",1,raton(1,2,2)+texto(b"si")+tecla(98))
        await x.pide("docente","POST","aula/modo",dict(escritorio="e",modo="mirar"),200)
        await t.llega("e",1,tecla(98)+tecla(97,0)+tecla(98,0)+raton(0,2,2)+formatos(1))
        # La clase parada quita el teclado a su dueño, no a quien da la clase
        await ana.envia(tecla(99)+raton(4,5,6))
        await t.llega("e",0,raton(4,5,6))
        r=await x.pide("docente","POST","aula/bloquear",dict(ambito=GRUPO),200)
        await t.llega("e",0,raton(4,5,6)+tecla(99,0)+raton(0,5,6))
        await ana.envia(tecla(100)+tecla(100,0)+formatos(7))
        await t.llega("e",0,raton(0,5,6)+formatos(7))
        await x.pide("docente","POST","aula/soltar",{},None)
        ids=[]
        for url in x.urls:
            async with cliente.get(url+"/api/estado",headers=x.cabeceras(url,"docente")) as r:
                ids.append((await r.json())["bloqueos"][0]["id"])
        for url,i in zip(x.urls,ids):
            async with cliente.post(url+"/api/aula/soltar",headers=x.cabeceras(url,"docente"),json=dict(id=i)) as r:
                assert r.status==200,await r.text()
        await asyncio.sleep(.2)
        await ana.envia(tecla(101))
        await t.llega("e",0,formatos(7)+tecla(101))
        # Viendo como otra persona se mira, pero no se toca
        for url in x.urls:
            async with cliente.post(url+"/api/personas/4/ver-como",headers=x.cabeceras(url,"admin"),json={}) as r:
                assert r.status==200,await r.text()
                x.propias[url]["suplente"]=r.cookies["vdi_sesion"].value
        sup=await t.abre("suplente","e")
        await sup.envia(tecla(102)+formatos(3,AMPLIADO))
        await t.llega("e",2,HOLA+formatos(3))
        await canal.hasta(lambda r: [q["nombre"] for q in r["dentro"]]==["Administración","Docente"])
        await t.estado("docente",lambda l: len(l["e"]["dentro"])==2)
        for rol in TODOS:
            await t.estado(rol)
        for p in (sup,doc,ana,canal):
            await p.cierra()
        await t.nadie()


async def topes(cliente):
    """Seis pantallas y seis sonidos por escritorio. El sonido de otra persona, solo con su pantalla abierta."""
    async with abiertas(cliente,maquinas=("e","m")) as x:
        t=Todo(x)
        t.solas=False
        l=[await t.abre("alumno","e") for _ in range(4)]+[await t.abre("docente","e")]
        await t.enlaza("alumno","e","suyo")
        l.append(await t.abre(None,"","pantalla","suyo"))
        for rol,i,k in (("alumno","e",None),("admin","e",None),(None,"","suyo")):
            assert (await t.llama(rol,i,enlace=k))[0]==429
        assert (await t.llama("docente","m"))[0]==101
        await t.pide(None,"GET","estado",estado=401)
        await t.estado("docente",lambda r: r["e"]["en_uso"] or r["e"]["dentro"])
        assert (await t.llama("admin","e","sonido"))[0]==409
        oye=[await t.abre("docente","e","sonido"),await t.abre(None,"","sonido","suyo")]+[await t.abre("alumno","e","sonido") for _ in range(4)]
        for rol,i,k in (("alumno","e",None),(None,"","suyo")):
            assert (await t.llama(rol,i,"sonido",enlace=k))[0]==429
        await oye.pop().cierra()
        limite=time.monotonic()+5
        while (await t.llama("alumno","e","sonido"))[0]!=101:
            assert time.monotonic()<limite
        await l.pop(0).cierra()
        await asyncio.sleep(.3)
        l.append(await t.abre("gestor","e"))
        assert (await t.llama("alumno","e"))[0]==429
        # Al cerrar la pantalla, quien no es su dueño deja de oír
        await l.pop(3).cierra()
        await oye[0].cerrado(7)
        assert all(p.abierto() for p in (*l,*oye[1:]))
        for p in (*l,*oye):
            await p.cierra()
        await t.nadie()


async def sonido(cliente):
    """Sale lo que suena, calla con el silencio y no hace caso de lo que llega."""
    async with abiertas(cliente,maquinas=("e",)) as x:
        t=Todo(x)
        ana=await t.abre("alumno","e","sonido")
        await t.llega("e",0,HOLA+formatos(0,-259)+OIR)
        def suena(d): t.dice("e",0,struct.pack(">BBHI",255,1,2,len(d))+d)
        t.dice("e",0,struct.pack(">BxH4Hi",0,1,0,0,0,0,-259)+struct.pack(">BBH",255,1,1)+b"\x02"+struct.pack(">Bxxxi",3,4)+b"nada")
        for k in range(12):
            suena(bytes([k+1])*400)
            await asyncio.sleep(.005)
        await t.lee(ana,lambda d: len(d)==4800)
        assert [c.trozos for c in ana.l][0]==[c.trozos for c in ana.l][1]
        for _ in range(80):
            suena(bytes(10))
            await asyncio.sleep(.003)
        suena(b"\x05"*10)
        await t.lee(ana,lambda d: d.endswith(b"\x05"*10))
        assert [len(c.trozos) for c in ana.l]==[12+49+1]*2,[len(c.trozos) for c in ana.l]
        await ana.envia("nada")
        await ana.envia(b"nada")
        await ana.envia("x"*1023)
        suena(b"\x06"*10)
        await t.lee(ana,lambda d: d.endswith(b"\x06"*10))
        await ana.envia("x"*1024)
        await ana.cerrado(codigo=1009)
        await t.suelta("e",0)
        for n,malo in enumerate((b"\x09",struct.pack(">BBH",255,2,0),struct.pack(">BxH4Hi",0,1,0,0,1,1,5),struct.pack(">Bxxxi",3,2**22)),1):
            par=await t.abre("alumno","e","sonido")
            await t.llega("e",n,OIR)
            t.dice("e",n,malo)
            await par.cerrado()
            await t.suelta("e",n)
        # Si se quita el sonido del portal, sigue quien ya oía; si pierde la sesión, no
        par=await t.abre("alumno","e","sonido")
        await x.pide("admin","POST","ajustes/visores",dict(sonido=False),200)
        await asyncio.sleep(5.5)
        assert par.abierto()
        await x.pide("admin","POST","ajustes/visores",dict(navegador=False),200)
        await par.cerrado(7)


async def dentro(cliente):
    """Quién consta, en el estado y en el canal del aula. Y el puntero, en lo que se enseña a la clase."""
    async with abiertas(cliente,maquinas=("e","l")) as x:
        t=Todo(x)
        canal,otro=await x.canal("alumno","e"),await x.canal("docente","e")
        ana=await t.abre("alumno","e")
        await otro.hasta(lambda r: r["dentro"]==[] or r["dentro"])
        await t.estado("docente",lambda l: l["e"]["en_uso"] or l["e"]["mirando"] or l["e"]["dentro"])
        for rol in TODOS:
            await t.estado(rol)
        doc,adm=await t.abre("docente","e"),await t.abre("admin","e")
        await t.enlaza("alumno","e","suyo")
        await t.enlaza("docente","e","suyo")
        libre=await t.abre(None,"","pantalla","suyo")
        await canal.hasta(lambda r: len(r["dentro"])>=3)
        for rol in TODOS:
            await t.estado(rol)
        await x.pide("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="e"),200)
        ve=Par()
        for url in x.urls:
            ve.l.append(Canal(await cliente.ws_connect(url+"/api/escritorios/e/emision/pantalla",headers=x.cabeceras(url,"libre"))))
        await ve.imagenes(1)
        await ana.envia(raton(0,2,1))
        await ve.hasta(lambda r: r=={"x":2,"y":1})
        await ana.envia(raton(0,0,1))
        await ve.hasta(lambda r: r=={"x":0,"y":1})
        await doc.envia(raton(0,3,1))
        await ana.cierra()
        await x.pide("docente","POST","aula/modo",dict(escritorio="e",modo="controlar"),200)
        await libre.envia(raton(0,1,1))
        await ve.hasta(lambda r: r=={"x":1,"y":1})
        # Un enlace nuevo corta el anterior
        await t.enlaza("alumno","e","nuevo")
        await libre.cerrado(6)
        await canal.hasta(lambda r: len(r["dentro"])==2)
        await ve.hasta(lambda r: r=={})
        await doc.envia(raton(0,3,1))
        await ve.hasta(lambda r: r=={"x":3,"y":1})
        for p in (ve,doc,adm,canal,otro):
            await p.cierra()
        await t.nadie()


async def cortes(cliente):
    """Una pantalla abierta no sobrevive a la sesión, al permiso ni al enlace con los que se abrió."""
    async with abiertas(cliente,maquinas=("e","s","l","m")) as x:
        t=Todo(x)
        await t.enlaza("alumno","e","suyo")
        await t.enlaza("docente","m","de-doc")
        async def abre(rol,i,**k): return [await t.abre(rol,i,q,**k) for q in ("pantalla","sonido")]
        ana,doc,codo,sue,libre,suyo,dem=[await abre(rol,i,**k) for rol,i,k in (("alumno","e",{}),("docente","e",{}),("codo","s",{}),("suelto","s",{}),("libre","l",{}),(None,"",dict(enlace="suyo")),(None,"",dict(enlace="de-doc")))]
        async def cortados(p):
            await asyncio.gather(*(c.cerrado(7) for c in p))
        await ana[0].envia(tecla(70))
        await t.llega("e",0,tecla(70))
        await x.pide("docente","POST","despliegues/d1/codocentes",dict(personas=[]),200)
        await cortados(codo)
        assert all(c.abierto() for c in (*sue,*ana,*suyo))
        await x.pide("admin","POST","personas/bloque",dict(ids=[8],accion="desactivar"),200)
        await cortados(sue)
        await x.pide("docente","POST","despliegues/d1/ver",dict(visible=False),200)
        await cortados(ana)
        await cortados(suyo)
        await t.llega("e",0,tecla(70)+tecla(70,0))
        assert all(c.abierto() for c in (*doc,*dem,*libre))
        for url in x.urls:
            async with cliente.post(url+"/api/salir",headers=x.cabeceras(url,"docente"),json={}) as r:
                assert r.status==200
        await cortados(doc)
        assert all(c.abierto() for c in (*dem,*libre))
        await x.pide("admin","DELETE","visores/m/enlace",estado=200)
        await cortados(dem)
        await x.pide("admin","POST","ajustes/visores",dict(navegador=False),200)
        # Sin el navegador, quien ya tiene la pantalla abierta la conserva; el sonido no
        await libre[1].cerrado(7)
        assert libre[0].abierto()
        await x.pide("libre","POST","escritorios/l/apagar",{},200)
        await libre[0].cierra()
        await asyncio.gather(*(t.suelta(i) for i in x.maquinas))
        await t.nadie()


async def dueno(cliente):
    """Al cambiar de manos, la pantalla abierta con las anteriores se cierra."""
    async with abiertas(cliente,maquinas=("e","l")) as x:
        t=Todo(x)
        l=[await t.abre("alumno","e"),await t.abre("docente","e")]
        await x.pide("docente","POST","equipos/e/dueno",dict(dueno=6),200)
        await l[0].cerrado(7)
        for p in l[1:]:
            await p.cierra()
        await t.nadie()


async def en_examen(cliente):
    """Lo que queda apuntado al entrar y al perder la conexión, y lo que el examen no deja."""
    for permite,grabar,visto in (((),0,None),(("portapapeles","sonido"),0,None),(PERMISOS,1,None),((),1,5.0)):
        def inicio(a):
            gente(a)
            examen(a)
            a.hacer("UPDATE escritorios SET despliegue='' WHERE id='x'")
            a.hacer("UPDATE examenes SET grabar=?,permite=? WHERE id='q'",grabar,json.dumps({**dict.fromkeys(PERMISOS,False),**dict.fromkeys(permite,True),"red":"todo"}))
            a.hacer("UPDATE examen_puestos SET visto=? WHERE examen='q'",visto)
            a.examenes.cargar()
        async with abiertas(cliente,inicio,("x","y")) as x:
            t=Todo(x)
            for rol in ("examinada","docente"):
                for i in ("x","y"):
                    for que in ("pantalla","sonido"):
                        await t.llama(rol,i,que)
            await t.nadie()
            if (await t.llama("examinada","x"))[0]!=101:
                assert grabar and not visto
                continue
            await t.nadie()
            n=len(x.maquinas["x"][0].flujos)
            una=await t.abre("examinada","x")
            await una.envia(formatos(0,AMPLIADO)+texto(b"copia")+tecla(80))
            await t.llega("x",n,tecla(80))
            pega=bytes(x.maquinas["x"][1].flujos[n])
            assert (b"copia" in pega)==("portapapeles" in permite),pega
            dos,doc=await t.abre("examinada","x"),await t.abre("docente","x")
            await una.cierra()
            await dos.cierra()
            await t.estado("docente",lambda l: len(l["x"]["dentro"])<=1)
            await doc.cierra()
            await t.nadie()


async def sin_registro(cliente):
    """Si no se puede apuntar que se entra, no se entra."""
    async with portales(gente) as (_,_,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END; CREATE TRIGGER otro BEFORE INSERT ON conexiones BEGIN SELECT RAISE(ABORT,'fallo'); END")
        (datos/"pantallas").mkdir()
        m=Cruda()
        s=await asyncio.start_unix_server(m.atender,datos/"pantallas"/"e")
        async with s,rust(datos) as base:
            for rol in ("alumno","docente")*4:
                try:
                    await cliente.ws_connect(base+"/api/escritorios/e/pantalla",headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]})
                    raise AssertionError("Se ha aceptado sin apuntarlo")
                except aiohttp.WSServerHandshakeError as err:
                    assert err.status==500,err
            await espera(lambda: len(m.fines)==8 and all(m.fines),5,lambda: m.fines)
            async with cliente.get(base+"/api/estado",headers={"Cookie":"vdi_sesion="+sesiones["docente"]}) as r:
                assert not any(e.get("dentro") or e.get("en_uso") for e in (await r.json())["escritorios"])
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT * FROM conexiones").fetchall()


PARTES=(rechazos,puente,mando,topes,sonido,dentro,cortes,dueno,en_examen,sin_registro)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def medir(f):
            antes=time.monotonic()
            await f(cliente)
            print(f.__name__,round(time.monotonic()-antes,1),"s")
        await asyncio.gather(*(medir(f) for f in PARTES if not sys.argv[2:] or f.__name__ in sys.argv[2:]))


if __name__=="__main__":
    asyncio.run(principal())
