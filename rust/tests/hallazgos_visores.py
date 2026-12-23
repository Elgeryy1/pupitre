"""Hallazgos de la revisión de asistente, Windows, invitado y reparto. A MEDIAS: escrita y sin ejecutar. No está en solo.rs: falla mientras quede alguno.
Uso, desde rust/: python -B tests/hallazgos_visores.py target/debug/pupitre"""
import asyncio
import base64
from contextlib import closing
import hashlib
import json
import socket
import sqlite3
import sys
import threading
import time

import aiohttp
import libvirt
import libvirt_qemu
from solo_base import Falso, portales, rust, web
from vdi.partes.examen import PERMISOS

APPS,montar=[],web.montar
def apuntar(*x):
    APPS.append(montar(*x))
    return APPS[-1]
web.montar=apuntar

CLAVE="pup_hallazgos_asistente"
HALLAZGOS=[]


def anota(nombre,py,rs):
    print(("IGUAL   " if py==rs else "DISTINTO"),nombre,"\n    Python:",py,"\n    Rust:  ",rs,flush=True)
    if py!=rs:
        HALLAZGOS.append(nombre)


class Agente:
    """Habla como qemu-ga. «para» es la orden cuya primera respuesta se retiene hasta soltarla."""
    def __init__(self,ruta,para=None,error=None):
        self.para,self.error,self.llega,self.sigue=para,error,threading.Event(),threading.Event()
        self.ordenes,self.guiones,self.abiertos,self.pids=[],[],set(),{}
        s=socket.socket(socket.AF_UNIX)
        s.bind(str(ruta))
        s.listen(8)
        def oir():
            while True:
                c,_=s.accept()
                threading.Thread(target=self.hablar,args=(c,),daemon=True).start()
        threading.Thread(target=oir,daemon=True).start()

    def hablar(self,c):
        try:
            with c,c.makefile("rb") as f:
                for l in f:
                    o=json.loads(l)
                    c.sendall(json.dumps(self.contesta(o["execute"],o["arguments"])).encode()+b"\n")
        except OSError:
            pass                        # Rust ha colgado

    def contesta(self,que,a):
        if que=="guest-sync":
            return {"return":a["id"]}
        self.ordenes.append(que)
        if self.error:
            return {"error":{"class":"GenericError","desc":self.error}}
        r={}
        if que=="guest-exec":
            g=a["arg"][1]
            nombre=next((n for n,x in dict(PREPARA="mktemp",COLOCA="cp -aln",QUITA='rm -rf -- "$1"',LISTA="find .").items() if x in g),"ORDEN")
            self.guiones.append(nombre)
            pid=100+len(self.pids)
            self.pids[pid]={"PREPARA":b"/home/ana/.pupitre-abcdefgh","ORDEN":b"hecho"}.get(nombre,b"")
            r={"pid":pid}
        elif que=="guest-exec-status":
            r={"exited":True,"exitcode":0,"out-data":base64.b64encode(self.pids[a["pid"]]).decode()}
        elif que=="guest-file-open":
            r=1000+len(self.ordenes)
            self.abiertos.add(r)
        elif que=="guest-file-write":
            r={"count":len(base64.b64decode(a["buf-b64"])),"eof":False}
        elif que=="guest-file-close":
            self.abiertos.discard(a["handle"])
        if que==self.para and not self.llega.is_set():
            self.llega.set()
            self.sigue.wait(30)
        return {"return":r}


class Motor(Falso):
    def dominio(self,u):
        return u if u in self.vivos else None


PYTHON=[]
def qemu(d,texto,*_):
    PYTHON.append((d,json.loads(texto)["execute"]))
    raise libvirt.libvirtError("unable to execute QEMU agent command: No space left on device")
libvirt_qemu.qemuAgentCommand=qemu


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(11,3,'Claude',?,'ente','asistente',?,?)",
            hashlib.sha256(("api:"+CLAVE).encode()).hexdigest(),time.time(),time.time()+9*86400)
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible) VALUES('d','Taller',3,'general',1,1)")
    for i,dueno,so,estado in (("doc",3,"linux","listo"),("exa",3,"linux","listo"),("win",4,"win11","apagado")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,encendido) VALUES(?,?,?,?,'sin-plantilla',?,?,1024,1,'aislada',?,10,?,5)",i,i,dueno,dueno,i,"vdi-"+i,estado,so)
    # Dos en examen: uno con Linux en marcha y otro con Windows parado
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,?,'{}','curso',1)",
            json.dumps({**dict.fromkeys(PERMISOS,False),"red":"todo"}))
    for i,dueno in (("exa",3),("win",4)):
        a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q',?,?,'E',?,'dentro')",i,dueno,time.time()+86400)
    a.hacer("INSERT INTO medios(id,nombre,tipo,volumen,estado,dueno,creado,tocado) VALUES('cd','CD','iso','vdi-medio-cd.iso','listo',1,1,1)")
    a.ajustar("windows_cd",{"medio":"cd","huella":"h"})
    # Tarea de administración en un despliegue que lleva el docente
    a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,recoge,estado,creado,despliegue) VALUES('ajena','T','','T',1,1,'borrador',10,'d')")
    a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES('ajena','win',4,'Alumno','alumno','A')")


def reparto(a):
    a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,recoge,estado,creado) VALUES('t','T','','T',3,0,'activa',10)")
    a.hacer("INSERT INTO tarea_archivos(tarea,ruta,archivo,tamano) VALUES('t','a.txt','f0',5)")
    for i in ("prepara","escribe"):
        q=a.crear_persona("u"+i,i.title(),"A","alumno",cifrada="externa$$")[0]
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,encendido) VALUES(?,?,?,?,'sin-plantilla',?,?,1024,1,'aislada','listo',10,'linux',5)",i,i,q,q,i,"vdi-"+i)
        a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES('t',?,?,?,?,'A')",i,q,i,"u"+i)


async def pedir(cliente,url,metodo,ruta,datos=None,sesion=None):
    h={"Cookie":"vdi_sesion="+sesion,"Origin":url} if sesion else {"Authorization":"Bearer "+CLAVE}
    async with cliente.request(metodo,url+"/api/"+ruta,headers=h,json=datos) as r:
        x=await r.json()
        return r.status,x.get("error") if isinstance(x,dict) and "error" in x else x


async def permisos(cliente):
    m=Motor()
    for i in ("doc","exa","win"):
        m.nuevo("vdi-"+i)
    m.vivos|={"doc","exa"}
    async with portales(preparar,m) as (a,original,datos,sesiones):
        APPS[-1][web.PORTAL].por_nombre["examen"].cargar()       # Python los tiene en memoria
        (datos/"agentes").mkdir()
        doc=Agente(datos/"agentes"/"doc",error="No space left on device")
        exa=Agente(datos/"agentes"/"exa")
        async with rust(datos) as base:
            async def dos(*x,**k):
                return [await pedir(cliente,u,*x,**k) for u in (original,base)]
            r=await dos("POST","ordenes/exa",{"orden":"id","root":True})
            anota("órdenes del asistente durante un examen",(r[0],[x for x in PYTHON if x[0]=="exa"]),(r[1],[("exa",x) for x in exa.ordenes]))
            r=await dos("POST","ordenes/doc",{"orden":"id"})
            anota("orden sin sitio en el disco",*r)
            r=await dos("GET","windows/win",sesion=sesiones["alumno"])
            assert r[0]==r[1]==(200,{"paso":"","cd":False}),r
            r=await dos("POST","windows/win/cd",{},sesion=sesiones["alumno"])
            anota("alumnado conecta el CD durante su examen",*r)
            r=await dos("POST","windows/win/cd",{},sesion=sesiones["docente"])
            anota("docente conecta el CD durante un examen",*r)
            # El portal sí le deja ver esa tarea en los dos
            r=await dos("GET","tareas/ajena",sesion=sesiones["docente"])
            assert r[0][0]==r[1][0]==200,r
            r=await dos("POST","asistente/peticiones",{"accion":"repartir","tarea":"ajena"})
            anota("repartir una tarea de un despliegue propio",*[(s,x if s!=201 else x["titulo"]) for s,x in r])
        py=[tuple(x) for x in a.db.execute("SELECT escritorio,medio FROM escritorio_medios")],a.db.execute("SELECT count(*) FROM examen_intentos").fetchone()[0]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            rs=db.execute("SELECT escritorio,medio FROM escritorio_medios").fetchall(),db.execute("SELECT count(*) FROM examen_intentos").fetchone()[0]
        anota("medios conectados e intentos apuntados en el examen",py,rs)


async def restos(cliente):
    """El escritorio cambia de dueño a mitad del reparto y sigue en marcha."""
    async with portales(reparto) as (a,_,datos,sesiones):
        (datos/"tareas/t/archivos").mkdir(parents=True)
        (datos/"tareas/t/archivos/f0").write_bytes(b"hola\n")
        (datos/"agentes").mkdir()
        l={"prepara":Agente(datos/"agentes"/"prepara","guest-exec-status"),"escribe":Agente(datos/"agentes"/"escribe","guest-file-write")}
        async with rust(datos) as base:
            for i,x in l.items():
                assert await asyncio.to_thread(x.llega.wait,15),(i,x.ordenes)
                q=a.uno("SELECT dueno FROM escritorios WHERE id=?",i)["dueno"]
                r=await pedir(cliente,base,"POST",f"personas/{q}/borrar",{"destino":4},sesiones["admin"])
                assert r[0]==202,r
            await asyncio.sleep(5)
            for x in l.values():
                x.sigue.set()
            await asyncio.sleep(3)
            print("    guiones:",{i:x.guiones for i,x in l.items()},flush=True)
            anota("carpeta temporal quitada si se cancela al prepararla",True,"QUITA" in l["prepara"].guiones)
            assert "QUITA" in l["escribe"].guiones,l["escribe"].guiones      # aquí sí limpia
            anota("archivos que se quedan abiertos en el agente",0,len(l["escribe"].abiertos))


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await permisos(cliente)
        await restos(cliente)
    print(len(HALLAZGOS),"hallazgos")
    sys.exit(bool(HALLAZGOS))


asyncio.run(principal())
