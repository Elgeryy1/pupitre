"""Los programas de escritorio (SPICE y RDP) frente a Python: qué archivo se descarga, quién entra con él, qué llega a la máquina y cuándo se corta."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import json
import os
import random
import re
import socket
import struct
import sys
import threading
import time

import aiohttp
import solo_base
from api_claves import clave, poner
from aula_solo import examen
from directo_solo import GRUPO, TODOS, ConPantalla, espera, gente
from pantalla_solo import IDS, TABLAS, Cruda, Todo, abiertas
from solo_base import sh_de_la_entrada, web
from vdi.partes import visores
from vdi.partes.examen import PERMISOS

PRINCIPAL,VIDEO,ENTRADAS,SONIDO,MICRO,USB=1,2,3,5,6,9
PIDE=struct.pack("<BBHI",1,0,8,3)
RESPONDE=struct.pack(">BBHBBHHB",3,0,19,14,0xD0,0,0x1234,0)+struct.pack("<BBHI",2,0,8,1)
REGISTRO="SELECT quien,que,persona,rol,categoria FROM registro ORDER BY rowid"
RUST={}         # los puertos y las prisas de cada portal en Rust, por su carpeta
prisa=ContextVar("prisa",default=None)
puertos=ContextVar("puertos")      # los de Python: cada prueba, los suyos
MODULOS={}


def libres():
    """Por debajo de los que el sistema reparte a las conexiones: si no, otra prueba podría cogerlos antes."""
    res=[]
    while len(res)<2:
        n=random.randrange(12000,32000)
        try:
            socket.create_server(("127.0.0.1",n)).close()
        except OSError:
            continue
        res.append(n)
    return dict(zip(("VDI_PUERTO_SPICE","VDI_PUERTO_RDP"),map(str,res)))


arrancar=solo_base.arrancar
async def con_puertos(datos,*mas,**otros):
    os.environ.pop("VDI_PRUEBA_PRISA",None)
    if prisa.get():
        os.environ["VDI_PRUEBA_PRISA"]=str(prisa.get())
    if datos not in RUST:
        RUST[datos]=libres()
    os.environ.update(RUST[datos])      # se copian antes de ceder el paso a otra prueba
    return await arrancar(datos,*mas,**otros)
solo_base.arrancar=con_puertos

de_fabrica=visores.Modulo.__init__
def apuntado(self,portal):
    os.environ.update(puertos.get())
    de_fabrica(self,portal)
    MODULOS[id(portal.a)]=self
visores.Modulo.__init__=apuntado


# La máquina
class Dominio:
    """Las pantallas de una máquina son los enchufes que tenga en la carpeta."""
    def __init__(self,motor,u): self.motor,self.u=motor,u
    def tipos(self): return [t for t,fin in (("vnc",""),("spice","-spice")) if (self.motor.carpeta/(self.u+fin)).exists()]
    def XMLDesc(self): return "<domain><devices>"+"".join(f"<graphics type='{t}'/>" for t in self.tipos())+"</devices></domain>"
    def openGraphicsFD(self,n,_): return self.motor.pantalla(self.u+("-spice" if self.tipos()[n]=="spice" else ""))
    def reset(self,_): pass


class Motor(ConPantalla):
    def __init__(self):
        super().__init__()
        self.ordenes=[]
    def dominio(self,u): return Dominio(self,u) if u in self.vivos else None
    def orden(self,u,ruta,args,espera=0): self.ordenes.append((u,ruta,args))


def monitor(d,que,_):
    """Lo que hace QEMU con hostfwd_add, con el escritorio remoto en un enchufe de la carpeta."""
    m=re.fullmatch(r"hostfwd_add rdp tcp:127\.0\.0\.1:(\d+)-:3389",que)
    if not m:
        assert re.fullmatch(r"hostfwd_remove rdp tcp:127\.0\.0\.1:\d+",que),que
        return ""
    sitio=d.motor.carpeta/(d.u+"-rdp")
    if not sitio.exists():
        return "invalid host forwarding rule"
    s=socket.create_server(("127.0.0.1",int(m[1])))
    def pasar(a,b):
        try:
            while x:=a.recv(65536):
                b.sendall(x)
        except OSError:
            pass
        for y in (a,b):
            try:
                y.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    def une():
        with s:
            fuera,_=s.accept()
        dentro=socket.socket(socket.AF_UNIX)
        dentro.connect(str(sitio))
        threading.Thread(target=pasar,args=(dentro,fuera),daemon=True).start()
        pasar(fuera,dentro)
    threading.Thread(target=une,daemon=True).start()
    return ""
visores.libvirt_qemu.qemuMonitorCommand=monitor


def enlace(cuerpo): return b"REDQ"+struct.pack("<III",2,2,len(cuerpo))+cuerpo
def saludo(tipo,mini=True): return enlace(struct.pack("<IBBIII",0,tipo,0,1,0,18)+struct.pack("<I",9 if mini else 1))
def mensaje(tipo,d=b""): return struct.pack("<HI",tipo,len(d))+d
def al_agente(tipo,d): return mensaje(107,struct.pack("<IIQI",1,tipo,0,len(d))+d)
def monitores(*l): return al_agente(2,struct.pack("<II",len(l),0)+b"".join(struct.pack("<IIIii",h,w,32,x,y) for w,h,x,y in l))
CLAVE=struct.pack("<I",1)+b"c"*128
SERVIDOR=enlace(struct.pack("<I162xIII",0,1,0,178)+struct.pack("<I",9))
INICIO=mensaje(103,struct.pack("<8I",7,1,2,2,0,0,5,6))


class Conexion:
    def __init__(self,escribe): self.escribe,self.tipo,self.llega,self.fin=escribe,None,bytearray(),False


class Qemu:
    """El lado SPICE de una máquina: saluda y guarda lo que le llega por cada canal."""
    def __init__(self): self.l=[]
    def saludan(self):
        """Al descargar el archivo se prueba la pantalla sin llegar a saludar: esas no cuentan."""
        return [c for c in self.l if c.tipo is not None]
    async def atender(self,lee,escribe):
        c=Conexion(escribe)
        self.l.append(c)
        try:
            cab=await lee.readexactly(16)
            cuerpo=await lee.readexactly(struct.unpack("<I",cab[12:])[0])
            c.tipo=cuerpo[4]
            escribe.write(SERVIDOR)
            assert await lee.readexactly(132)==CLAVE
            escribe.write(bytes(4)+(INICIO if c.tipo==PRINCIPAL else b""))
            while d:=await lee.read(65536):
                c.llega+=d
        except (asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            c.fin=True
            escribe.close()


class Remoto(Qemu):
    """El 3389 de una máquina."""
    contesta=RESPONDE
    async def atender(self,lee,escribe):
        c=Conexion(escribe)
        self.l.append(c)
        try:
            c.llega+=await lee.readexactly(4)
            c.llega+=await lee.readexactly(struct.unpack(">H",c.llega[2:4])[0]-4)
            escribe.write(self.contesta)
            while d:=await lee.read(65536):
                c.llega+=d
        except (asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            c.fin=True
            escribe.close()


async def agente(ordenes,lee,escribe):
    """El agente de QEMU de las máquinas de Rust."""
    try:
        while l:=await lee.readline():
            o=json.loads(l)
            a=o["arguments"]
            if o["execute"]=="guest-exec":
                guion,datos=sh_de_la_entrada(a["arg"],a["input-data"])
                ordenes.append((a["path"],["-c",guion,"sh",*datos]))
            r={"guest-sync":a.get("id"),"guest-exec":{"pid":5}}.get(o["execute"],{"exited":True,"exitcode":0})
            escribe.write(json.dumps({"return":r}).encode()+b"\n")
    except ConnectionError:
        pass
    finally:
        escribe.close()


# Los programas
class Lado:
    """Una conexión con uno de los portales."""
    @classmethod
    async def nuevo(cls,puerto,desde="127.0.0.1"):
        x=cls()
        x.lee,x.escribe=await asyncio.open_connection("127.0.0.1",puerto,local_addr=(desde,0))
        x.dato,x.fin=bytearray(),False
        x.tarea=asyncio.create_task(x.leer())
        return x
    async def leer(self):
        try:
            while d:=await self.lee.read(65536):
                self.dato+=d
        except ConnectionError:
            pass
        self.fin=True


class Dos:
    """La misma conexión en los dos portales."""
    def __init__(self,l): self.l=l
    def envia(self,d):
        for x in self.l:
            x.escribe.write(d)
    async def lee(self,d,tope=5):
        """Hasta que hayan recibido justo eso."""
        await espera(lambda: all(x.dato==d for x in self.l),tope,lambda: (d[-90:],[(len(x.dato),bytes(x.dato[-90:]),x.fin) for x in self.l]))
    async def cortado(self,tope=6):
        await espera(lambda: all(x.fin for x in self.l),tope,lambda: [(x.fin,bytes(x.dato[-60:])) for x in self.l])
        assert self.l[0].dato==self.l[1].dato,[bytes(x.dato) for x in self.l]
        self.cierra()
        return bytes(self.l[0].dato)
    def abierto(self): return not any(x.fin for x in self.l)
    def cierra(self):
        for x in self.l:
            x.escribe.close()


class Programas(Todo):
    def __init__(self,x,spice,rdp,motor):
        super().__init__(x)
        self.spice,self.rdp,self.motor,self.ordenes=spice,rdp,motor,[]
        self.modulo=MODULOS[id(x.a)]
        self.puertos=[{"programa":a["programa"],"rdp":a["rdp"]} for a in (self.modulo.puertos,{"programa":int(RUST[x.datos]["VDI_PUERTO_SPICE"]),"rdp":int(RUST[x.datos]["VDI_PUERTO_RDP"])})]

    async def archivo(self,rol,i,visor,estado=None,host=None,cuerpo=None,**pon):
        """Lo que se descarga. Devuelve las dos fichas, o el error."""
        res,fichas=[],[]
        for n,url in enumerate(self.x.urls):
            h={**(self.x.cabeceras(url,rol) if rol else {"Origin":url}),**pon}
            if host is not None:
                h.update(Host=host,Origin="http://"+host)
            async with self.x.cliente.post(url+f"/api/visores/{i}/{visor}",headers=h,json={} if cuerpo is None else cuerpo) as r:
                d=await r.json()
                cab={k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie")}
                if r.status==200:
                    f=set(re.findall(r"pupitre-([0-9a-f]{48})",d["contenido"]))
                    assert len(f)==1 and str(self.puertos[n][visor]) in d["contenido"],d
                    fichas+=f
                    d["contenido"]=d["contenido"].replace(fichas[-1],"FICHA").replace(f":{self.puertos[n][visor]}",":PUERTO")
                res.append((r.status,cab,d))
        assert res[0]==res[1] and res[0][0]<500,(rol,i,visor,host,pon,res)
        assert not estado or res[0][0]==estado,(rol,i,visor,res[0])
        self.ultimo=res[0][2]
        return fichas or res[0][2]["error"]

    async def reanuda(self):
        """Cada portal tiene su número para la clase parada."""
        for url in self.x.urls:
            h=self.x.cabeceras(url,"docente")
            async with self.x.cliente.get(url+"/api/estado",headers=h) as r:
                l=(await r.json())["bloqueos"]
            assert len(l)==1,l
            async with self.x.cliente.post(url+"/api/aula/soltar",headers=h,json=dict(id=l[0]["id"])) as r:
                assert r.status==200

    async def conecta(self,visor,desde="127.0.0.1"):
        return Dos([await Lado.nuevo(p[visor],desde) for p in self.puertos])

    async def entra(self,fichas,desde="127.0.0.1"):
        """Por el proxy, hasta que contesta."""
        par=await self.conecta("programa",desde)
        for f,x in zip(fichas,par.l):
            x.escribe.write(f"CONNECT pupitre-{f}:5900 HTTP/1.0\r\nHost: x\r\n\r\n".encode())
        await espera(lambda: all(x.dato.endswith(b"\r\n\r\n") or x.fin for x in par.l),5,lambda: [bytes(x.dato) for x in par.l])
        return par

    async def canal(self,fichas,tipo,i="e",mini=True,vale=True):
        """Un canal SPICE ya en marcha en los dos lados."""
        n=[len(m.saludan()) for m in self.spice[i]]
        par=await self.entra(fichas)
        par.envia(saludo(tipo,mini))
        bien=b"HTTP/1.0 200 OK\r\n\r\n"
        if not vale:
            assert await par.cortado()==bien
            assert [len(m.saludan()) for m in self.spice[i]]==n
            return None
        await par.lee(bien+SERVIDOR)
        par.envia(CLAVE)
        par.antes=bien+SERVIDOR+bytes(4)
        if tipo==PRINCIPAL:
            par.antes+=INICIO[:22]+struct.pack("<II",1,10)+INICIO[30:] if mini else INICIO
        await par.lee(par.antes)
        par.m=[m.saludan()[k] for m,k in zip(self.spice[i],n)]
        assert [c.tipo for c in par.m]==[tipo]*2,(tipo,n,[[c.tipo for c in m.l] for m in self.spice[i]])
        return par

    async def remoto(self,fichas,i="e",pide=PIDE,vale=True):
        n=[len(m.l) for m in self.rdp[i]]
        par=await self.conecta("rdp")
        for f,x in zip(fichas,par.l):
            x.escribe.write(peticion(f,pide))
        if not vale:
            assert await par.cortado()==b""
            assert [len(m.l) for m in self.rdp[i]]==n
            return None
        await par.lee(RESPONDE)
        par.m=[m.l[k] for m,k in zip(self.rdp[i],n)]
        await self.recibe(par,struct.pack(">BBHBBHHB",3,0,11+len(pide),6+len(pide),0xE0,0,0,0)+pide)
        return par

    async def recibe(self,par,d,tope=5):
        """Lo que ha llegado a las dos máquinas por ese canal."""
        await espera(lambda: all(c.llega==d for c in par.m),tope,lambda: (d,[bytes(c.llega) for c in par.m]))
    async def libre(self,par,tope=5):
        """La máquina se queda sin esa conexión."""
        await espera(lambda: all(c.fin for c in par.m),tope,lambda: [c.fin for c in par.m])


def peticion(ficha,pide=PIDE,antes=b"Cookie: msts=pupitre-"):
    d=antes+ficha.encode()+b"\r\n"+pide
    return struct.pack(">BBHBBHHB",3,0,11+len(d),6+len(d),0xE0,0,0,0)+d


@asynccontextmanager
async def programas(cliente,preparar=gente,maquinas=("e",),remotos=None,tablas=(*TABLAS,REGISTRO)):
    """Los dos portales con sus puertos, y en cada lado las pantallas de esas máquinas."""
    motor,ordenes=Motor(),[]
    def inicio(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET visores='{\"rdp\":true}' WHERE visores='' OR visores IS NULL")
    puertos.set(libres())
    async with aulas_con(cliente,inicio,maquinas,motor,tablas) as x:
        l,caja=[],{"-spice":{},"-rdp":{}}
        carpetas=(motor.carpeta,x.datos/"pantallas")
        for i in maquinas:
            for fin,clase in (("-spice",Qemu),("-rdp",Remoto)):
                if fin=="-rdp" and i not in (maquinas if remotos is None else remotos):
                    continue
                caja[fin][i]=[clase() for _ in carpetas]
                for m,c in zip(caja[fin][i],carpetas):
                    l.append(await asyncio.start_unix_server(m.atender,c/(i+fin)))
        (x.datos/"agentes").mkdir()
        for i in maquinas:
            l.append(await asyncio.start_unix_server(lambda a,b: agente(ordenes,a,b),x.datos/"agentes"/i))
        try:
            t=Programas(x,caja["-spice"],caja["-rdp"],motor)
            t.ordenes=ordenes
            yield t
        finally:
            for s in l:
                s.close()

def aulas_con(cliente,inicio,maquinas,motor,tablas):
    from directo_solo import aulas
    return aulas(cliente,inicio,maquinas,motor,Cruda,tablas)


# Las pruebas
async def archivos(cliente):
    """Quién puede descargar qué, y lo que dice cada archivo."""
    def inicio(a):
        gente(a)
        examen(a)
        a.hacer("UPDATE escritorios SET visores='{\"programa\":false}' WHERE id='g'")
        a.hacer("UPDATE escritorios SET nombre=? WHERE id='l'","  Año_1: «ñ»/..\u202e\u00a0²Ⅷ·"+"largo "*20)
        a.hacer("UPDATE escritorios SET nombre='../' WHERE id='s'")
        a.hacer("UPDATE escritorios SET visores=? WHERE id='l'",json.dumps(dict(rdp=True,rdp_usuario="AULA\\ana")))
    async with programas(cliente,inicio,("e","l","s","x","m"),("e","l","s")) as t:
        vistos={}
        for rol in (None,*TODOS):
            for i in IDS:
                for visor in ("programa","rdp"):
                    f=await t.archivo(rol,i,visor)
                    vistos[rol,i,visor]=f if isinstance(f,str) else 200
        assert vistos["alumno","e","programa"]==vistos["alumno","e","rdp"]==vistos["libre","l","rdp"]==200,vistos
        assert vistos["docente","m","rdp"].startswith("Para el escritorio"),vistos["docente","m","rdp"]
        assert "Controlar" in vistos["docente","e","programa"],vistos["docente","e","programa"]
        for host in ("Aula.es:8080","[::1]:80","10.0.0.5","a_b","x"*253,"x"*254):
            for visor in ("programa","rdp"):
                await sin_apuntar(t,host,visor)
        await t.archivo("alumno","e","programa",Origin="http://otra.es")
        await t.archivo("alumno","e","programa",200,cuerpo=dict(algo=1))
        for d in (dict(usb=False,rdp_certificado=0),dict(usb=True,rdp_certificado=1),dict(rdp=False),dict(rdp=True,programa=False)):
            await t.pide("admin","POST","ajustes/visores",d,200)
            for rol,i in (("alumno","e"),("libre","l"),("docente","e")):
                for visor in ("programa","rdp"):
                    await t.archivo(rol,i,visor)
        await t.pide("admin","POST","ajustes/visores",dict(programa=True),200)
        await t.pide("docente","POST","aula/modo",dict(escritorio="e",modo="controlar"),200)
        assert "ha parado" not in str(await t.archivo("docente","e","programa"))
        await t.pide("docente","POST","aula/bloquear",dict(ambito=GRUPO))
        for rol in TODOS:
            await t.archivo(rol,"e","programa")
        await t.reanuda()
        # El escritorio remoto que no contesta bien
        for m in (b"",b"\x03\0\0\x06"+bytes(9),b"\x04"+RESPONDE[1:],b"\x03\0\x04\x01"+bytes(1100)):
            for r in t.rdp["l"]:
                r.contesta=m
            if m:
                aviso=await t.archivo("libre","l","rdp",409)
                assert "no responde" in aviso,(m[:9],aviso)


async def sin_apuntar(t,host,visor):
    """Con una dirección que no vale Python ya lo ha apuntado y ha dado la ficha: aquí no."""
    vale=re.fullmatch(r"[\w.-]{1,253}(:\d+)?|\[::1\]:80",host) and "_" not in host
    if vale:
        await t.archivo("alumno","e",visor,200,host)
        return
    antes=t.x.a.uno("SELECT max(rowid) n FROM registro")["n"]
    await t.archivo("alumno","e",visor,400,host)
    t.x.a.hacer("DELETE FROM registro WHERE rowid>?",antes)


async def rechazos(cliente):
    """Lo que no trae una ficha que valga no llega a ninguna parte."""
    async with programas(cliente) as t:
        f=await t.archivo("alumno","e","programa",200)
        g=await t.archivo("alumno","e","rdp",200)
        no=b"HTTP/1.0 403 Forbidden\r\n\r\n"
        for linea in ("CONNECT 10.0.0.5:22 HTTP/1.0","GET http://10.0.0.5/ HTTP/1.0","CONNECT pupitre-"+"0"*48+":5900 HTTP/1.0","CONNECT pupitre-%s: HTTP/1.0","CONNECT pupitre-%s:1 HTTP/1.2",
                      "CONNECT pupitre-%s0:1 HTTP/1.1","connect pupitre-%s:1 HTTP/1.1"," CONNECT pupitre-%s:1 HTTP/1.1","CONNECT pupitre-%s:1 HTTP/1.1 ",""):
            par=await t.conecta("programa")
            for x,ficha in zip(par.l,f):
                x.escribe.write((linea.replace("%s",ficha)+"\r\n\r\n").encode())
            assert await par.cortado()==no,linea
        # La ficha de un visor no vale en el otro
        par=await t.entra(g)
        assert await par.cortado()==no
        await t.remoto(f,vale=False)
        for d in (b"\x04\0\0\x13"+bytes(15),b"\x03\0\0\x0a"+bytes(6),b"\x03\0\x04\x01"+bytes(1021),b"\x03\0\0\x13"+bytes(15)):
            par=await t.conecta("rdp")
            par.envia(d)
            assert await par.cortado()==b""
        for d in (b"NADA"+bytes(12),b"REDQ"+struct.pack("<III",2,2,17)+bytes(17),b"REDQ"+struct.pack("<III",2,2,4097)):
            par=await t.entra(f)
            par.envia(d)
            assert await par.cortado()==b"HTTP/1.0 200 OK\r\n\r\n"
        # Se empieza por el canal principal
        await t.canal(f,ENTRADAS,vale=False)
        # La ficha ya es de esta dirección
        par=await t.entra(f,"127.0.0.2")
        assert await par.cortado()==no
        p=await t.canal(f,PRINCIPAL)
        p.cierra()
        await t.libre(p)
        await t.nadie()
        par=await t.entra(f)
        assert await par.cortado()==no
        # Quien no enseña nada tiene un cupo
        l=[await t.conecta("programa") for _ in range(31)]
        assert await l.pop().cortado()==b"" and all(c.abierto() for c in l)
        otro=await t.conecta("programa","127.0.0.3")
        await asyncio.sleep(.2)
        assert otro.abierto()
        for c in (*l,otro):
            c.cierra()
        await asyncio.sleep(.2)
        h=await t.archivo("alumno","e","programa",200)
        p=await t.canal(h,PRINCIPAL)
        p.cierra()
        await t.nadie()


async def spice(cliente):
    """Los canales de un programa SPICE: lo que pasa, lo que se filtra y lo que se corta con el principal."""
    def inicio(a):
        gente(a)
        a.hacer("UPDATE escritorios SET visores='{\"pantallas\":3}' WHERE id='e'")
    async with programas(cliente,inicio) as t:
        f=await t.archivo("alumno","e","programa",200)
        p=await t.canal(f,PRINCIPAL)
        await t.canal(f,PRINCIPAL,vale=False)
        for rol in ("docente","alumno"):
            await t.estado(rol,lambda l: l["e"]["en_uso"] or l["e"]["dentro"] or l["e"]["mirando"])
        p.envia(mensaje(1,b"hola"))
        await t.recibe(p,mensaje(1,b"hola"))
        v,k=await t.canal(f,VIDEO),await t.canal(f,ENTRADAS)
        await t.canal(f,ENTRADAS,vale=False)
        s,u=await t.canal(f,SONIDO),await t.canal(f,USB)
        v.envia(b"x"*100000)
        await t.recibe(v,b"x"*100000)
        for c in v.m:
            c.escribe.write(b"imagen"*50000)
        await v.lee(v.antes+b"imagen"*50000)
        baja,raton=mensaje(101,struct.pack("<I",0x1E)),mensaje(112,struct.pack("<IIHB",3,1,0,0))
        k.envia(baja+raton)
        await t.recibe(k,baja+raton)
        # El agente: el portapapeles y las pantallas
        p.envia(mensaje(106,struct.pack("<I",10))+monitores((1280,800,0,0),(1027,768,1280,-5)))
        await espera(lambda: len(t.motor.ordenes)==len(t.ordenes)==1,5,lambda: (t.motor.ordenes,t.ordenes))
        assert t.motor.ordenes[0][1:]==t.ordenes[0] and t.ordenes[0][1][-16:]==["1280","800","0","0","1024","768","1280","0",*"00000000"],(t.motor.ordenes,t.ordenes)
        await espera(lambda: p.l[0].dato==p.l[1].dato and len(p.l[0].dato)>len(p.antes)+60,5,lambda: [bytes(x.dato[-200:]) for x in p.l])
        mide=struct.pack(">BxHHBx",251,1280,800,1)
        await espera(lambda: all(any(mide in y for y in m.flujos) for m in t.x.maquinas["e"]),5,lambda: [m.flujos for m in t.x.maquinas["e"]])
        # Sin el mando se suelta la tecla y se cierra el USB
        await t.pide("docente","POST","aula/bloquear",dict(ambito=GRUPO),200)
        suelta=mensaje(102,struct.pack("<I",0x9E))
        await t.recibe(k,baja+raton+suelta,7)
        await u.cortado()
        await t.canal(f,USB,vale=False)
        k.envia(baja+raton)
        await t.recibe(k,baja+raton+suelta+raton)
        await t.reanuda()
        await asyncio.sleep(4.5)
        k.envia(baja)
        await t.recibe(k,baja+raton+suelta+raton+baja)
        # Al irse el principal se va todo, y las pantallas de más se apagan
        assert all(c.abierto() for c in (p,v,k,s))
        p.cierra()
        await asyncio.gather(*(c.cortado() for c in (v,k,s)))
        await asyncio.gather(*(t.libre(c) for c in (p,v,k,s,u)))
        await espera(lambda: len(t.motor.ordenes)==len(t.ordenes)==2,5,lambda: (t.motor.ordenes,t.ordenes))
        assert t.motor.ordenes[1][1:]==t.ordenes[1] and t.ordenes[1][1][-16:]==["0"]*16
        await t.suelta("e")
        await t.nadie()


async def examen_a_medias(cliente):
    """Un examen que deja el programa pero no el sonido ni el USB corta la sesión ya abierta, para que se vuelva a entrar."""
    async with programas(cliente) as t:
        f=await t.archivo("alumno","e","programa",200)
        p=await t.canal(f,PRINCIPAL)
        s,u=await t.canal(f,SONIDO),await t.canal(f,USB)
        permite={**dict.fromkeys(PERMISOS,False),"programa":True,"red":"todo"}
        d=dict(titulo="Final",detalle="",ambito=GRUPO,minutos=30,permite=permite,al_acabar="bloquear",encender=False,grabar=False)
        for url in t.x.urls:        # cada portal da su identificador: no se comparan
            async with t.x.cliente.post(url+"/api/examenes",headers=t.x.cabeceras(url,"docente"),json=d) as r:
                assert r.status==201,await r.text()
        await asyncio.gather(*(c.cortado() for c in (p,s,u)))
        await asyncio.gather(*(t.libre(c) for c in (p,s,u)))


async def canales(cliente):
    """Cuántos caben, y un programa antiguo, sin cabeceras cortas."""
    async with programas(cliente) as t:
        f=await t.archivo("alumno","e","programa",200)
        l=[await t.canal(f,PRINCIPAL)]+[await t.canal(f,VIDEO) for _ in range(11)]
        par=await t.entra(f)
        assert await par.cortado()==b"HTTP/1.0 403 Forbidden\r\n\r\n"
        l.pop().cierra()
        await asyncio.sleep(.3)
        l.append(await t.canal(f,VIDEO))
        # Si la máquina corta el principal, se acaba
        for c in l[0].m:
            c.escribe.close()
        await asyncio.gather(*(c.cortado() for c in l))
        await t.nadie()
        # Seis pantallas a la vez, cuenten como cuenten
        l=[await t.abre("alumno","e") for _ in range(5)]
        f=await t.archivo("alumno","e","programa",200)
        g=await t.archivo("alumno","e","programa",200)
        p=await t.canal(f,PRINCIPAL)
        par=await t.entra(g)
        par.envia(saludo(PRINCIPAL))
        await par.cortado()
        assert p.abierto()
        p.cierra()
        for c in l:
            await c.cierra()
        await t.nadie()


async def rdp(cliente):
    """El escritorio remoto: solo le llega qué seguridad se admite, y se puede cortar y volver."""
    async with programas(cliente) as t:
        f=await t.archivo("alumno","e","rdp",200)
        p=await t.remoto(f)
        await t.estado("docente",lambda l: l["e"]["en_uso"] or l["e"]["dentro"])
        antes=bytes(p.m[0].llega)
        p.envia(b"\x16\x03\x01cifrado")
        await t.recibe(p,antes+b"\x16\x03\x01cifrado")
        for c in p.m:
            c.escribe.write(b"s"*200000)
        await p.lee(RESPONDE+b"s"*200000)
        otra=await t.remoto(f,pide=b"")
        p.cierra()
        await otra.cortado()
        await asyncio.gather(t.libre(p),t.libre(otra))
        await t.nadie()
        p=await t.remoto(f,pide=PIDE+b"\r\nmas")
        # Quien deja de mandar se queda sin conexión, y con su ficha puede volver
        await t.pide("docente","POST","aula/bloquear",dict(ambito=GRUPO),200)
        await p.cortado(7)
        await t.nadie()
        await t.reanuda()
        p=await t.remoto(f)
        for c in p.m:
            c.escribe.close()
        await p.cortado()
        await t.nadie()


async def cortes(cliente):
    """Un programa abierto no sobrevive a la sesión ni al permiso con los que se descargó el archivo."""
    async with programas(cliente,maquinas=("e","s","l","m")) as t:
        async def abre(rol,i):
            f,g=await t.archivo(rol,i,"programa",200),await t.archivo(rol,i,"rdp",200)
            return await t.canal(f,PRINCIPAL,i),await t.remoto(g,i),await t.archivo(rol,i,"programa",200),i
        async def cortados(x):
            await asyncio.gather(x[0].cortado(7),x[1].cortado(7))
            par=await t.entra(x[2])         # tampoco vale lo que no se había usado
            assert await par.cortado()==b"HTTP/1.0 403 Forbidden\r\n\r\n"
        ana,sue,libre,doc=[await abre(*x) for x in (("alumno","e"),("suelto","s"),("libre","l"),("docente","m"))]
        await t.pide("admin","POST","personas/bloque",dict(ids=[8],accion="desactivar"),200)
        await cortados(sue)
        await t.pide("docente","POST","despliegues/d1/ver",dict(visible=False),200)
        await cortados(ana)
        for url in t.x.urls:
            async with cliente.post(url+"/api/salir",headers=t.x.cabeceras(url,"docente"),json={}) as r:
                assert r.status==200
        await cortados(doc)
        assert libre[0].abierto() and libre[1].abierto()
        await t.pide("admin","POST","ajustes/visores",dict(rdp=False),200)
        await libre[1].cortado(7)
        assert libre[0].abierto()
        await t.pide("admin","POST","ajustes/visores",dict(programa=False),200)
        await libre[0].cortado(7)
        await t.nadie()


async def con_clave(cliente):
    """Con una clave de API también se descarga, y al anularla se corta."""
    def inicio(a):
        gente(a)
        poner(a,"doc",3)
        poner(a,"mira",3,"lectura")
    async with programas(cliente,inicio,("m",)) as t:
        async def baja(nombre,visor):
            fichas,res=[],[]
            for n,url in enumerate(t.x.urls):
                async with cliente.post(url+f"/api/visores/m/{visor}",headers={"Authorization":"Bearer "+clave(nombre)}) as r:
                    d=await r.json()
                    if r.status==200:
                        fichas+=set(re.findall(r"pupitre-([0-9a-f]{48})",d["contenido"]))
                        d["contenido"]=d["contenido"].replace(fichas[-1],"").replace(str(t.puertos[n][visor]),"")
                    res.append((r.status,d))
            assert res[0]==res[1],res
            return fichas or res[0][0]
        assert await baja("mira","programa")==await baja("mira","rdp")==403 and await baja("nada","rdp")==401
        p,r=await t.canal(await baja("doc","programa"),PRINCIPAL,"m"),await t.remoto(await baja("doc","rdp"),"m")
        otra=await baja("doc","programa")
        await t.pide("docente","DELETE","acceso/claves/1",None,200)
        await asyncio.gather(p.cortado(7),r.cortado(7))
        par=await t.entra(otra)
        assert await par.cortado()==b"HTTP/1.0 403 Forbidden\r\n\r\n"
        await t.nadie()


async def caducan(cliente):
    """Un archivo vale 90 segundos. En las pruebas, tres."""
    prisa.set(30)
    async with programas(cliente) as t:
        def tres():
            for x in t.modulo.pasos.values():
                x.caduca=min(x.caduca,time.monotonic()+3)
        f,g,h=await t.archivo("alumno","e","programa",200),await t.archivo("alumno","e","rdp",200),await t.archivo("alumno","e","programa",200)
        tres()
        p,r=await t.canal(f,PRINCIPAL),await t.remoto(g)
        await asyncio.sleep(3.3)
        par=await t.entra(h)
        assert await par.cortado()==b"HTTP/1.0 403 Forbidden\r\n\r\n"
        v=await t.canal(f,VIDEO)            # con la sesión en marcha ya no cuenta
        r.cierra()
        await t.libre(r)
        await asyncio.sleep(.2)
        tres()
        r=await t.remoto(g)
        r.cierra()
        await t.libre(r)
        await asyncio.sleep(.2)
        tres()
        await asyncio.sleep(3.3)
        await t.remoto(g,vale=False)
        assert p.abierto() and v.abierto()
        p.cierra()
        await v.cortado()
        await t.nadie()


async def en_examen(cliente):
    """Lo que no deja un examen, y el aviso de que se graba en el título."""
    for permite,grabar,visto in (((),0,None),(("programa","rdp"),0,None),(PERMISOS,1,5.0),(("programa",),1,None)):
        def inicio(a):
            gente(a)
            examen(a)
            a.hacer("UPDATE escritorios SET despliegue='' WHERE id='x'")
            a.hacer("UPDATE examenes SET grabar=?,permite=? WHERE id='q'",grabar,json.dumps({**dict.fromkeys(PERMISOS,False),**dict.fromkeys(permite,True),"red":"todo"}))
            a.hacer("UPDATE examen_puestos SET visto=? WHERE examen='q'",visto)
            a.examenes.cargar()
        async with programas(cliente,inicio,("x","y")) as t:
            for rol in ("examinada","docente"):
                for i in ("x","y"):
                    for visor in ("programa","rdp"):
                        await t.archivo(rol,i,visor)
            f=await t.archivo("examinada","x","programa")
            if isinstance(f,str):
                continue
            assert not grabar or "Este examen graba tu pantalla" in t.ultimo["contenido"],t.ultimo
            p=await t.canal(f,PRINCIPAL,"x")
            for tipo,que in ((SONIDO,"sonido"),(USB,"usb"),(MICRO,"sonido")):
                c=await t.canal(f,tipo,"x",vale=que in permite)
                if c:
                    c.cierra()
            p.cierra()
            await t.nadie()


async def ocupado(cliente):
    """El puerto que no se puede usar se queda sin ofrecer, y el resto funciona."""
    with socket.create_server(("127.0.0.1",0)) as s:
        puertos.set(dict(VDI_PUERTO_SPICE=str(s.getsockname()[1]),VDI_PUERTO_RDP="0"))
        async with solo_base.portales() as (a,original,datos,sesiones):
            RUST[datos]=puertos.get()
            async with solo_base.rust(datos) as base:
                l=[]
                for url in (original,base):
                    async with cliente.get(url+"/api/estado",headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                        l.append((await r.json())["visores"])
                assert l[0]==l[1] and l[1]["puede_programa"] is False and l[1]["puede_rdp"] is False,l


PARTES=(archivos,rechazos,spice,canales,examen_a_medias,rdp,cortes,con_clave,caducan,en_examen,ocupado)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def medir(f):
            antes=time.monotonic()
            await f(cliente)
            print(f.__name__,round(time.monotonic()-antes,1),"s")
        await asyncio.gather(*(medir(f) for f in PARTES if not sys.argv[2:] or f.__name__ in sys.argv[2:]))


if __name__=="__main__":
    asyncio.run(principal())
