"""El aula en directo frente a Python: las mismas peticiones y las mismas conexiones abiertas en los dos portales a la vez."""
import asyncio
import base64
from contextlib import asynccontextmanager, closing
import json
import os
import socket
import sqlite3
import struct
import sys
import time

import aiohttp
import aula_solo
from aula_solo import AMBITOS, CONSULTAS, comparar, examen, sesiones_de
from solo_base import Falso, igual, portales, rust
from vdi.partes import clase

CERRADA=(aiohttp.WSMsgType.CLOSE,aiohttp.WSMsgType.CLOSING,aiohttp.WSMsgType.CLOSED,aiohttp.WSMsgType.ERROR)
TODOS=("alumno","docente","gestor","admin","codo","ajena","libre","suelto","examinada","vecino")
GRUPO,TALLER=dict(tipo="grupo",valor="general/A"),dict(tipo="despliegue",valor="d1")


# aula_solo para los repasos de la clase en Python. Aquí hace falta el del aula, sin lo que cambia tablas.
async def solo_aula(self):
    self.minutos=time.monotonic()
    self.tarea_aula()

clase.Modulo.tarea=solo_aula


def gente(a):
    """La de aula_solo, con todo en marcha menos «b» y lo que está en la papelera."""
    aula_solo.gente(a)
    a.hacer("UPDATE escritorios SET estado='listo' WHERE estado='apagado' AND id<>'b'")


class ConPantalla(Falso):
    """Las máquinas en marcha son las que la base da por encendidas. Sus pantallas, los enchufes que haya en la carpeta."""
    def pantalla(self,u):
        s=socket.socket(socket.AF_UNIX)
        try:
            s.connect(str(self.carpeta/u))
        except FileNotFoundError:
            s.close()
            return None
        return s.detach()


class Maquina:
    """Servidor RFB de mentira: una pantalla de 4x2 y un punto nuevo cada vez que le piden."""
    def __init__(self):
        self.conexiones,self.abiertas,self.recibido,self.puntos=0,[],bytearray(),asyncio.Queue()

    async def atender(self,lee,escribe):
        self.conexiones+=1
        self.abiertas.append(escribe)
        try:
            escribe.write(b"RFB 003.008\n")
            await lee.readexactly(12)
            escribe.write(b"\x01\x01")
            await lee.readexactly(1)
            escribe.write(bytes(4))
            await lee.readexactly(1)
            escribe.write(struct.pack(">HH16sI",4,2,bytes(16),0))
            ajustes=await lee.readexactly(32)
            assert (ajustes[0],ajustes[20])==(0,2),ajustes
            while pide:=await lee.readexactly(10):
                self.recibido+=pide[:1]
                x,y,w,h=(0,0,4,2) if not pide[1] else await self.puntos.get()
                escribe.write(struct.pack(">BxH4Hi",0,1,x,y,w,h,0)+bytes((40,90,160,0))*(w*h))
        except (asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            self.abiertas.remove(escribe)
            escribe.close()


@asynccontextmanager
async def aulas(cliente,preparar=gente,maquinas=(),motor=None,maquina=Maquina,tablas=CONSULTAS):
    """Los dos portales y una máquina de mentira por lado y por escritorio pedido."""
    motor,extra,caja=motor or ConPantalla(),{},{}
    def inicio(a):
        preparar(a)
        a.crear_persona("vecino","Vecino","","docente",categoria="otra",cifrada="externa$$")
        sesiones_de(a,extra)
        extra["vecino"]=a.abrir_sesion(11)
        motor.vivos|={x["uuid"] for x in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'")}
    motor.carpeta=None
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        sesiones.update(extra)
        motor.carpeta=datos.parent/"pantallas"
        servidores=[]
        for lado,carpeta in ((original,motor.carpeta),("rust",datos/"pantallas")):
            carpeta.mkdir()
            for i in maquinas:
                m=caja[lado,i]=maquina()
                servidores.append(await asyncio.start_unix_server(m.atender,carpeta/i))
        try:
            x=Aulas(cliente,a,original,None,datos,sesiones,{i:(caja[original,i],caja["rust",i]) for i in maquinas})
            async with x.arrancado():
                yield x
        finally:
            for s in servidores:
                s.close()
        comparar(a,datos,tablas)


class Aulas:
    def __init__(self,cliente,a,original,base,datos,sesiones,maquinas):
        self.cliente,self.a,self.datos,self.maquinas=cliente,a,datos,maquinas
        self.urls,self.sesiones,self.propias=(original,base),sesiones,{original:{},base:{}}

    @asynccontextmanager
    async def arrancado(self):
        """El portal en Rust, que se puede parar un momento: mientras funciona, la base es solo suya."""
        self.proceso=rust(self.datos)
        await self.enciende()
        try:
            yield
        finally:
            await self.proceso.__aexit__(None,None,None)

    async def enciende(self):
        self.urls=(self.urls[0],await self.proceso.__aenter__())
        self.propias={u:self.propias.get(u,{}) for u in self.urls}

    async def ambos(self,*ordenes):
        """Cambia las dos bases por debajo. El aula de Python también empieza de nuevo."""
        await self.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.datos/"portal.db")) as db, db:
            for sql,*args in ordenes:
                self.a.hacer(sql,*args)
                db.execute(sql,args)
        self.a.examenes.cargar()
        for x in (self.a.examenes.contado,self.a.clase.bloqueos,self.a.clase.muestras,self.a.clase.modos):
            x.clear()
        self.proceso=rust(self.datos)
        await self.enciende()

    async def pide(self,rol,metodo,ruta,datos=None,estado=None):
        return await igual(self.cliente,*self.urls,self.sesiones,rol,metodo,ruta,datos,estado)

    def cabeceras(self,url,rol):
        ficha=self.propias[url].get(rol) or self.sesiones.get(rol)
        return {"Origin":url,**({"Cookie":"vdi_sesion="+ficha} if ficha else {})}

    async def llama(self,rol,ruta,quita=(),metodo="GET",**pon):
        """La petición de WebSocket hecha a mano, para ver con qué se rechaza. De la que se acepta, sus cabeceras."""
        res=[]
        for url in self.urls:
            h={**self.cabeceras(url,rol),"Upgrade":"websocket","Connection":"Upgrade","Sec-WebSocket-Version":"13","Sec-WebSocket-Key":base64.b64encode(os.urandom(16)).decode()}
            h={k:v for k,v in {**h,**{k.replace("_","-"):v for k,v in pon.items()}}.items() if k not in quita}
            async with self.cliente.request(metodo,url+"/api/escritorios/"+ruta,headers=h) as r:
                cab={k:v for k,v in r.headers.items() if k in ("Content-Security-Policy","X-Frame-Options","Cache-Control","Upgrade")}
                res.append((r.status,cab,await r.json() if r.status>400 and metodo=="GET" else None))
                r.close()
        assert res[0]==res[1],(rol,ruta,quita,pon,res)
        return res[0][0]

    async def abre(self,rol,ruta,**mas):
        par=Par()
        for url in self.urls:
            par.l.append(Canal(await self.cliente.ws_connect(url+"/api/escritorios/"+ruta,headers=self.cabeceras(url,rol),**mas)))
        return par

    async def canal(self,rol,i):
        par=await self.abre(rol,i+"/aula")
        await par.hasta(lambda x: True)
        return par


class Canal:
    def __init__(self,ws):
        self.ws,self.ultimo,self.llegan,self.latidos,self.fin,self.hubo=ws,None,[],[],None,asyncio.Event()
        self.lector=asyncio.create_task(self.leer())

    async def leer(self):
        while (m:=await self.ws.receive()).type not in CERRADA:
            if m.type==aiohttp.WSMsgType.TEXT:
                self.ultimo=json.loads(m.data)
            elif m.type==aiohttp.WSMsgType.PING:
                self.latidos.append(time.monotonic())
            else:
                self.llegan.append((struct.unpack(">6H",m.data[:12]),m.data[12:15]))
            self.hubo.set()
        self.fin=(time.monotonic(),self.ws.close_code)


def sin_hora(x):
    """Las mismas cosas pasan en los dos portales con unas centésimas de diferencia."""
    if isinstance(x,dict):
        return {k:sin_hora(v) for k,v in x.items() if k!="cuando"}
    return [sin_hora(y) for y in x] if isinstance(x,list) else x


async def espera(f,tope,que):
    limite=time.monotonic()+tope
    while not f():
        assert time.monotonic()<limite,que()
        await asyncio.sleep(.01)


class Par:
    """La misma conexión en los dos portales."""
    def __init__(self):
        self.l=[]

    async def hasta(self,vale,tope=5):
        def listo():
            py,rs=(sin_hora(c.ultimo) for c in self.l)
            return py is not None and py==rs and vale(py)
        await espera(listo,tope,lambda: [c.ultimo for c in self.l])
        return self.l[0].ultimo

    async def imagenes(self,n):
        await espera(lambda: all(len(c.llegan)>=n for c in self.l),5,lambda: [c.llegan for c in self.l])
        assert self.l[0].llegan==self.l[1].llegan and all(x[1]==b"\xff\xd8\xff" for x in self.l[1].llegan),[c.llegan for c in self.l]
        return [x[0] for x in self.l[1].llegan]

    async def cerrado(self,tope=6,codigo=1000):
        await espera(lambda: all(c.fin for c in self.l),tope,lambda: [(c.fin,c.ultimo) for c in self.l])
        assert [c.fin[1] for c in self.l]==[codigo]*2,[c.fin for c in self.l]

    def abierto(self):
        return not any(c.fin for c in self.l)

    async def envia(self,m):
        for c in self.l:
            await (c.ws.send_bytes if isinstance(m,bytes) else c.ws.send_str)(m)

    async def cierra(self):
        for c in self.l:
            await c.ws.close()
            await c.lector


async def permisos(cliente):
    """Quién puede pedir qué, con todos los ámbitos y todos los escritorios."""
    def inicio(a):
        gente(a)
        examen(a)
    async with aulas(cliente,inicio) as x:
        for ruta,d in (("modo",dict(escritorio="e",modo="controlar")),("bloquear",dict(ambito=GRUPO)),("soltar",dict(id="nada")),("mostrar",dict(ambito=GRUPO,escritorio="e")),("no-mostrar",dict(id="nada"))):
            for rol,s in ((None,401),("alumno",403),("docente",200),("gestor",200),("admin",200)):
                await x.pide(rol,"POST","aula/"+ruta,d,s)
            await x.pide("codo","POST","aula/"+ruta,{})
        ids=("e","f","g","l","m","o","p","s","x","y","b","nada",None,5,"")
        for rol in TODOS:
            for e in ids:
                for modo in ("controlar","controlar","mirar",None):
                    await x.pide(rol,"POST","aula/modo",dict(escritorio=e,modo=modo))
                await x.pide(rol,"POST","aula/mostrar",dict(escritorio=e,ambito=TALLER))
            for amb in AMBITOS:
                await x.pide(rol,"POST","aula/bloquear",dict(ambito=amb))
                await x.pide(rol,"POST","aula/mostrar",dict(ambito=amb,escritorio="e"))
            for i in (None,5,"",[],"nada"):
                for ruta in ("soltar","no-mostrar"):
                    await x.pide(rol,"POST","aula/"+ruta,dict(id=i))
        await x.pide("vecino","POST","aula/bloquear",dict(ambito=GRUPO),400)
        await x.pide("vecino","POST","aula/modo",dict(escritorio="e",modo="controlar"),404)
        await x.pide("codo","POST","aula/mostrar",dict(escritorio="s",ambito=TALLER),200)
        await x.pide("codo","POST","aula/bloquear",dict(ambito=GRUPO),400)
        await x.pide("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="b"),409)


async def rechazos(cliente):
    """Con qué se rechaza una conexión, y con qué se acepta."""
    def inicio(a):
        gente(a)
        examen(a)
    async with aulas(cliente,inicio) as x:
        await x.pide("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="m"),200)
        vistos={}
        for rol in (None,*TODOS):
            for i in ("e","f","g","l","m","o","p","s","x","y","b","nada"):
                for ruta in ("aula","emision/pantalla"):
                    vistos[rol,i,ruta]=await x.llama(rol,f"{i}/{ruta}")
        esperado={(None,"e"):(401,401),("alumno","e"):(101,101),("alumno","m"):(404,101),("libre","m"):(404,101),("suelto","m"):(404,404),("ajena","e"):(404,404),("codo","s"):(101,101),("codo","l"):(404,404),
                  ("vecino","e"):(404,404),("gestor","e"):(101,101),("admin","g"):(101,101),("admin","b"):(101,409),("alumno","o"):(404,404),("examinada","x"):(101,101),("examinada","y"):(409,409),("alumno","p"):(404,404),("docente","b"):(101,409)}
        assert {k:(vistos[*k,"aula"],vistos[*k,"emision/pantalla"]) for k in esperado}==esperado,[(k,vistos[*k,'aula'],vistos[*k,'emision/pantalla']) for k in esperado]
        for ruta in ("e/aula","e/emision/pantalla"):
            for quita,pon,s in ((("Origin",),{},403),((),dict(Origin="http://otra.es"),403),((),dict(Origin="null"),403),((),dict(Sec_Fetch_Site="cross-site"),403),((),dict(Sec_Fetch_Site="same-site"),403),
                                ((),dict(Sec_Fetch_Site="same-origin"),101),(("Upgrade","Connection"),{},400),(("Upgrade","Connection","Origin"),{},403),((),dict(Sec_WebSocket_Version="5"),400),
                                (("Sec-WebSocket-Version",),{},400),((),dict(Sec_WebSocket_Key="corta"),400),(("Sec-WebSocket-Key",),{},400)):
                assert await x.llama("docente",ruta,quita,**pon)==s,(ruta,quita,pon)
            assert await x.llama("docente",ruta,("Upgrade","Connection"),"HEAD")==400
        assert await x.llama("docente","nada/aula",("Upgrade","Connection"))==404
        assert await x.llama("docente","nada/aula",("Upgrade","Connection","Origin"))==403


def con_tareas(a):
    gente(a)
    for n,(recoge,limite,entrega) in enumerate(((1,None,""),(1,9e9,"hecho"),(0,5e9,""),(1,8e9,"pendiente"),(1,7e9,"vacia"),(1,6.5e9,"error"))):
        a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,limite,recoge,creado,autor,estado) VALUES(?,?,'d',?,?,?,?,3,'activa')",f"t{n}",f"Tarea {n}",f"c{n}",limite,recoge,100+n)
        a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto,entrega) VALUES(?,'e',4,'A','alumno','A',?,?)",f"t{n}","sin" if n==2 else "hecho",entrega)
    a.hacer("UPDATE tarea_para SET reparto_generacion=(SELECT generacion FROM escritorios WHERE id=escritorio)")


async def canales(cliente):
    """Lo que ve cada consola a la vez, y lo que tarda en enterarse."""
    async with aulas(cliente,con_tareas) as x:
        ana,doc,codo,ges,adm,libre,suelto,suyo=(await asyncio.gather(*(x.canal(*q) for q in (("alumno","e"),("docente","e"),("codo","e"),("gestor","e"),("admin","e"),("libre","l"),("suelto","s"),("docente","m")))))
        muchas=await asyncio.gather(*(x.canal("alumno","e") for _ in range(30)))
        r=await ana.hasta(lambda r: r["propia"] and r["vigilada"] and not r["bloqueo"] and r["dentro"]==[])
        assert [t["id"] for t in r["tareas"]]==["t5","t4","t3","t0","t1"],r["tareas"]
        await doc.hasta(lambda r: (r["de"],r["modo"],r["parada"])==("Alumno","mirar",False))
        await suyo.hasta(lambda r: r["propia"] and not r["vigilada"])
        tarda=0
        async def aviso(par,vale,*orden):
            nonlocal tarda
            await x.pide(*orden,estado=200)
            antes=time.monotonic()
            await par.hasta(vale)
            tarda+=time.monotonic()-antes
        await aviso(doc,lambda r: r["modo"]=="controlar","docente","POST","aula/modo",dict(escritorio="e",modo="controlar"))
        await codo.hasta(lambda r: r["modo"]=="mirar")
        await aviso(ana,lambda r: r["bloqueo"]==dict(de="Docente"),"docente","POST","aula/bloquear",dict(ambito=GRUPO))
        await asyncio.gather(*(p.hasta(lambda r: r["bloqueo"]==dict(de="Docente")) for p in (*muchas,libre)))
        await asyncio.gather(*(p.hasta(lambda r: r["parada"]) for p in (doc,codo,ges,adm)))
        await suelto.hasta(lambda r: not r["bloqueo"])
        await aviso(suelto,lambda r: r["bloqueo"]==dict(de="Codo"),"codo","POST","aula/bloquear",dict(ambito=TALLER))
        await ana.hasta(lambda r: r["bloqueo"]==dict(de="Docente"))         # manda el primero
        # A «S» solo se llega como grupo adicional, y cuenta el alcance de quien lo pidió
        await aviso(libre,lambda r: r["muestra"]==dict(escritorio="e",de="Gestor",titular="Alumno",ajena=True),"gestor","POST","aula/mostrar",dict(ambito=dict(tipo="grupo",valor="general/S"),escritorio="e"))
        await ana.hasta(lambda r: r["mostrada"]=="S" and not r["muestra"])
        await aviso(ana,lambda r: r["muestra"]==dict(escritorio="m",de="Docente",titular="Docente",ajena=False),"docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="m"))
        await libre.hasta(lambda r: r["muestra"]["escritorio"]=="m")        # la última
        await suyo.hasta(lambda r: r["mostrada"]=="A" and not r["muestra"])
        await suelto.hasta(lambda r: not r["muestra"])
        # Ayuda y mensajes
        await aviso(ana,lambda r: r["ayuda"] and r["ayuda"]["puesto"]==1,"alumno","POST","ayuda",dict(escritorio="e"))
        await x.pide("libre","POST","ayuda",dict(escritorio="l"),200)
        await libre.hasta(lambda r: r["ayuda"] and r["ayuda"]["puesto"]==2)
        n=(await doc.hasta(lambda r: r["ayuda"]))["ayuda"]["id"]
        await aviso(libre,lambda r: r["ayuda"]["puesto"]==1,"docente","POST",f"ayuda/{n}/atendida",{})
        await ana.hasta(lambda r: r["ayuda"] is None)
        await aviso(ana,lambda r: [m["texto"] for m in r["mensajes"]]==["Hola"],"docente","POST","mensajes",dict(texto="Hola",escritorio="e"))
        for k in range(11):
            await x.pide("codo","POST","mensajes",dict(texto=f"Aviso {k}",ambito=TALLER),200)
        r=await ana.hasta(lambda r: len(r["mensajes"])==10 and r["mensajes"][0]["texto"]=="Aviso 10")
        await aviso(ana,lambda r: [m["texto"] for m in r["mensajes"]]==["Aviso 0","Hola"],"alumno","POST","mensajes/leidos",dict(ids=[m["id"] for m in r["mensajes"]]))
        assert tarda<5,tarda        # sin despertar el canal, cada uno tardaría dos segundos
        # Al parar el escritorio se deja de enseñar, y vuelve lo que se enseñaba antes
        await x.pide("docente","POST","escritorios/m/apagar",{},200)
        await ana.hasta(lambda r: not r["muestra"])
        await libre.hasta(lambda r: r["muestra"]["escritorio"]=="e")
        await x.pide("docente","POST","aula/modo",dict(escritorio="e",modo="mirar"),200)
        await doc.hasta(lambda r: r["modo"]=="mirar")
        # Lo que envía el navegador no se usa, pero tiene límites
        await ana.envia("x"*1023)
        await ana.envia("nada")
        await suelto.envia("x"*1024)
        await libre.envia(b"binario")
        await suelto.cerrado(codigo=1009)
        await libre.cerrado()
        assert ana.abierto() and doc.abierto()
        await asyncio.gather(*(p.cierra() for p in (ana,doc,codo,ges,adm,suyo,*muchas)))


async def emisiones(cliente):
    """Una sola conexión con la máquina, muchos ojos, y quién consta como dentro."""
    async with aulas(cliente,maquinas=("e",)) as x:
        ruta="e/emision/pantalla"
        ana=await x.canal("alumno","e")
        suya=await x.abre("alumno",ruta)
        assert await suya.imagenes(1)==[(4,2,0,0,4,2)]
        await ana.hasta(lambda r: r["dentro"]==[])
        fijas=[await x.abre("docente",ruta) for _ in range(4)]
        await ana.hasta(lambda r: r["dentro"]==[dict(nombre="Docente",modo="mirar")])
        assert await x.llama("docente",ruta)==429
        await fijas.pop().cierra()
        await asyncio.sleep(.3)
        fijas.append(await x.abre("docente",ruta))
        assert await x.llama("docente",ruta)==429
        fijas+=[await x.abre("admin",ruta),await x.abre("gestor",ruta)]
        await ana.hasta(lambda r: [q["nombre"] for q in r["dentro"]]==["Admin","Docente","Gestor"])
        # Ver como otra persona no se oculta a quien está dentro
        for url in x.urls:
            async with cliente.post(url+"/api/personas/4/ver-como",headers=x.cabeceras(url,"admin"),json={}) as r:
                assert r.status==200,await r.text()
                x.propias[url]["suplente"]=r.cookies["vdi_sesion"].value
        otra=await x.abre("suplente",ruta)
        await ana.hasta(lambda r: [q["nombre"] for q in r["dentro"]]==["Admin","Administración","Docente","Gestor"])
        await otra.cierra()
        await ana.hasta(lambda r: len(r["dentro"])==3)
        # A la clase se le enseña sin límite y sin que conste
        assert await x.llama("libre",ruta)==404
        await x.pide("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="e"),200)
        clase_=[await x.abre("libre",ruta) for _ in range(5)]
        for p in (*fijas,*clase_):
            assert (await p.imagenes(1))[0]==(4,2,0,0,4,2)
        await ana.hasta(lambda r: len(r["dentro"])==3 and r["mostrada"]=="A")
        for m in x.maquinas["e"]:
            m.puntos.put_nowait((1,1,1,1))
        for p in (suya,*fijas,*clase_):
            assert (await p.imagenes(2))[1]==(4,2,1,1,1,1)
        for p in clase_[:2]:
            await p.envia("tecla")
            await p.envia(b"\x04\x01\0\0\0\0\0\x61")
        await clase_[2].envia("x"*1024)
        await clase_[2].cerrado(codigo=1009)
        # Cuando se enseña otra cosa, la clase deja de verla. Quien la había fijado, no
        await x.pide("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="m"),200)
        await asyncio.gather(*(p.cerrado() for p in (clase_[0],clase_[1],clase_[3],clase_[4])))
        assert all(p.abierto() for p in (suya,*fijas))
        assert await x.llama("libre","m/emision/pantalla")==101
        for m in x.maquinas["e"]:
            assert m.conexiones==1 and set(m.recibido)=={3},(m.conexiones,m.recibido)
        # Sin pantalla se acepta y se cierra. Con el escritorio parado, ni se acepta
        await (await x.abre("docente","l/emision/pantalla")).cerrado()
        await x.pide("alumno","POST","escritorios/e/apagar",{},200)
        assert await x.llama("docente",ruta)==409
        for m in x.maquinas["e"]:
            for c in list(m.abiertas):
                c.close()
        await asyncio.gather(*(p.cerrado() for p in (suya,*fijas)))
        await ana.hasta(lambda r: r["dentro"]==[])
        await ana.cierra()


async def cierres(cliente):
    """Una conexión abierta no sobrevive a la sesión ni al permiso con el que se abrió."""
    async with aulas(cliente,maquinas=("e","s","l")) as x:
        async def abre(rol,i):
            return [await x.canal(rol,i),await x.abre(rol,i+"/emision/pantalla")]
        ana,doc,codo,sue,libre=[await abre(*q) for q in (("alumno","e"),("docente","e"),("codo","s"),("suelto","s"),("libre","l"))]
        for p in (ana,doc,codo,sue,libre):
            await p[1].imagenes(1)
        async def cortados(p):
            await asyncio.gather(*(c.cerrado(5) for c in p))
        await x.pide("docente","POST","despliegues/d1/codocentes",dict(personas=[]),200)
        await cortados(codo)
        assert sue[0].abierto() and sue[1].abierto()
        await x.pide("admin","POST","personas/bloque",dict(ids=[8],accion="desactivar"),200)
        await cortados(sue)
        await x.pide("docente","POST","despliegues/d1/ver",dict(visible=False),200)
        await cortados(ana)
        assert doc[0].abierto() and doc[1].abierto()
        for url in x.urls:
            async with cliente.post(url+"/api/salir",headers=x.cabeceras(url,"docente"),json={}) as r:
                assert r.status==200
        await cortados(doc)
        assert await x.llama("docente","e/aula")==401
        assert libre[0].abierto() and libre[1].abierto()
        for p in libre:
            await p.cierra()


async def caducan(cliente):
    """La sesión caduca con la conexión abierta. «Controlar» se olvida a los 20 segundos sin consola."""
    def inicio(a):
        gente(a)
        a.corta=time.time()+12
    def corta(a):
        inicio(a)
        abrir=a.abrir_sesion
        def otra(i):
            f=abrir(i)
            if i==6:
                a.hacer("UPDATE sesiones SET caduca=? WHERE persona=6",a.corta)
            return f
        a.abrir_sesion=otra
    async with aulas(cliente,corta,maquinas=("l",)) as x:
        libre,ve,doc=await x.canal("libre","l"),await x.abre("libre","l/emision/pantalla"),await x.canal("docente","e")
        await ve.imagenes(1)
        antes=time.monotonic()        # antes de pedirlo: el plazo empieza dentro de la petición
        await x.pide("docente","POST","aula/modo",dict(escritorio="e",modo="controlar"),200)
        await doc.hasta(lambda r: r["modo"]=="controlar")
        resta=x.a.corta-time.time()
        assert resta>2,resta
        await asyncio.sleep(resta-1)
        assert libre.abierto() and ve.abierto()
        await asyncio.gather(libre.cerrado(6),ve.cerrado(6))
        assert min(c.fin[0] for c in (*libre.l,*ve.l))>=antes+1
        assert doc.l[0].ultimo["modo"]==doc.l[1].ultimo["modo"]=="controlar"
        for c in doc.l:
            c.hubo.clear()
        async def pasa(c):
            await c.hubo.wait()
            assert c.ultimo["modo"]=="mirar"
            return time.monotonic()-antes
        cuanto=await asyncio.wait_for(asyncio.gather(*map(pasa,doc.l)),20)
        assert all(19.9<t<25.5 for t in cuanto),cuanto
        await doc.cierra()


async def latido(cliente):
    """A quien no contesta en diez segundos se le da por ido, y deja de constar como dentro."""
    async with aulas(cliente,maquinas=("e",)) as x:
        ana,mudo,fija=await x.canal("alumno","e"),await x.abre("docente","e/aula",autoping=False),await x.abre("docente","e/emision/pantalla",autoping=False)
        antes=time.monotonic()
        await ana.hasta(lambda r: len(r["dentro"])==1)
        callados=(*mudo.l,*fija.l)
        await espera(lambda: all(c.fin for c in callados),34,lambda: [(c.latidos,c.fin) for c in callados])
        for c in callados:
            assert 19<c.latidos[0]-antes<23 and 9<c.fin[0]-c.latidos[0]<13,(antes,c.latidos,c.fin)
        await ana.hasta(lambda r: r["dentro"]==[])
        await ana.cierra()


async def sin_registro(cliente):
    """Si no se puede apuntar, no queda nada: tampoco en memoria."""
    async with portales(gente) as (_,_,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            def cab(rol): return {"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]}
            ana,doc=[Canal(await cliente.ws_connect(base+"/api/escritorios/e/aula",headers=cab(rol))) for rol in ("alumno","docente")]
            for ruta,d in (("modo",dict(escritorio="e",modo="controlar")),("bloquear",dict(ambito=GRUPO)),("mostrar",dict(ambito=GRUPO,escritorio="m"))):
                async with cliente.post(base+"/api/aula/"+ruta,headers=cab("docente"),json=d) as r:
                    assert r.status==500,(ruta,r.status)
            for _ in range(5):
                try:
                    await cliente.ws_connect(base+"/api/escritorios/e/emision/pantalla",headers=cab("docente"))
                    raise AssertionError("Se ha aceptado sin apuntarlo")
                except aiohttp.WSServerHandshakeError as err:
                    assert err.status==500,err
            await asyncio.sleep(2.5)
            assert (ana.ultimo["bloqueo"],ana.ultimo["muestra"],ana.ultimo["dentro"])==(None,None,[]),ana.ultimo
            assert (doc.ultimo["modo"],doc.ultimo["parada"])==("mirar",False),doc.ultimo
            for c in (ana,doc):
                await c.ws.close()
                await c.lector


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def medir(f):
            antes=time.monotonic()
            await f(cliente)
            print(f.__name__,round(time.monotonic()-antes,1),"s")
        await asyncio.gather(*(medir(f) for f in (permisos,rechazos,canales,emisiones,cierres,caducan,latido,sin_registro) if not sys.argv[2:] or f.__name__ in sys.argv[2:]))


if __name__=="__main__":
    asyncio.run(principal())
