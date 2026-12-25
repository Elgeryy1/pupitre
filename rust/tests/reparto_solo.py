"""Reparto y recogida de los archivos de las tareas frente a Python, con el mismo agente de mentira para los dos.
En Linux se ejecutan de verdad los guiones de sh; los de Windows se reconocen y se imitan."""
import asyncio
import base64
from contextlib import asynccontextmanager, closing
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace

import aiohttp
import libvirt
import libvirt_qemu
from aula_solo import DIA, TAREA, examen, gente, sesiones_de
from solo_base import (PS_ARG, SH_CON_PLAZO, SH_LEE, Falso, arrancar, de_la_entrada, por_la_entrada, portales, ps_de_la_entrada, rust,
                       sh_de_la_entrada)
from vdi import archivos, tareas, windows

# Cuánto se acortan los plazos en el grupo «prisa». El agente de mentira ejecuta los guiones de verdad mientras el portal espera:
# con 20, la orden tenía 0,75 s y la copia entera 6 s, y con el equipo cargado un escritorio sano salía como mudo o lento.
PRISA=5
RAPIDO=len(sys.argv)>2 and sys.argv[2]=="prisa"
FACTOR=PRISA if RAPIDO else 1
CALLA,CORTA=object(),object()
OK=lambda x: {"return":x}
B=lambda b: base64.b64encode(b).decode()


# El agente
def programas(d):
    """Lo que en una máquina de verdad pide ser administrador o tener una cuenta con el número 1000."""
    for nombre,texto in dict(getent='echo "ana:x:1000:1000::$CASA:/bin/sh"',runuser='shift 3; exec "$@"',chown="exit 0",**{"xdg-user-dir":'echo "$HOME/Escritorio"'},
                             df='printf "a\\nb 1 1 $LIBRE 1 /\\n"',find='/usr/bin/find "$@" | sort -z').items():
        (d/nombre).write_text("#!/bin/sh\n"+texto+"\n")
        (d/nombre).chmod(0o755)
    return d


def sin_azar(t):
    return re.sub(r"paso-[0-9a-f]{32}","paso-#",re.sub(r"\.pupitre-\w{8}",".pupitre-#",t))


class Agente:
    """Una máquina: su disco es una carpeta. «trampa» recibe el agente y la orden y puede contestar otra cosa."""
    def __init__(self,casa,win=False,trampa=None,libre=10**9,cola=b"",trozos=0,espera=0):
        self.casa,self.win,self.trampa,self.libre,self.cola,self.trozos,self.espera=casa,win,trampa,libre,cola,trozos,espera
        self.pedido,self.manejos,self.salidas,self.mudo,self.suelta,self.cuando=[],{},{},False,threading.Event(),[]
        self.escritorio=casa/"Users/Ana/Desktop" if win else casa/"Escritorio"
        self.escritorio.mkdir(parents=True)

    def veces(self,orden):
        return sum(x["execute"]==orden for x in self.pedido)

    def contesta(self,texto):
        o=json.loads(texto)
        assert sorted(o)==["arguments","execute"],o
        self.pedido.append(o)
        self.cuando.append(time.monotonic())
        time.sleep(self.espera)
        r=self.trampa and self.trampa(self,o)
        if r is None:
            try:
                r=OK(getattr(self,o["execute"].replace("-","_"))(**{k.replace("-","_"):v for k,v in o["arguments"].items()}))
            except (OSError,KeyError,AssertionError,TypeError) as err:
                r={"error":{"class":"GenericError","desc":repr(err)}}
        return r if r in (CALLA,CORTA) or isinstance(r,bytes) else json.dumps(r).encode()

    def ruta(self,r):
        if self.win:
            assert r.startswith("C:/"),r
            r=str(self.casa/r[3:])
        assert Path(r).is_relative_to(self.casa) and ".." not in r.split("/"),r
        return r

    def guest_exec(self,path,arg,capture_output,input_data=None):
        assert capture_output is True
        # Python manda el guion en los argumentos; que Rust no, lo mira el enchufe.
        if self.win:
            assert path==windows.CONSOLA
            if arg==PS_ARG:
                guion,datos=ps_de_la_entrada(arg,input_data)
            else:
                assert arg[:5]==PS_ARG[:5]
                guion=base64.b64decode(arg[5]).decode("utf-16-le").removeprefix(windows.ENTRADA)
                datos=json.loads(base64.b64decode(input_data,validate=True).decode("ascii"))
            nombre,=(k for k in ("PREPARA","CARPETAS","COLOCA","QUITA","LISTA") if guion==getattr(windows,k))
            r=getattr(self,"win_"+nombre.lower())(*datos)
        else:
            assert path=="/bin/sh"
            if input_data is None:
                assert arg[0]=="-c" and arg[2]=="sh" and arg[1] in windows.IGUAL
            else:
                assert sh_de_la_entrada(arg,input_data)[0] in windows.IGUAL
            x=subprocess.run([path,*arg],input=base64.b64decode(input_data or ""),capture_output=True,
                env={"PATH":f"{PROGRAMAS}:/usr/bin:/bin","CASA":str(self.casa),"LIBRE":str(self.libre)},cwd="/")
            r=x.returncode,x.stdout
        self.salidas[len(self.salidas)+100]=r
        return {"pid":len(self.salidas)+99}

    def guest_exec_status(self,pid):
        cod,sale=self.salidas[pid]
        return {"exited":True,"exitcode":cod,**({"out-data":B(sale)} if sale else {})}

    def guest_file_open(self,path,mode):
        self.manejos[len(self.manejos)+1000]=open(self.ruta(path),mode)
        return len(self.manejos)+999

    def guest_file_write(self,handle,buf_b64):
        dato=base64.b64decode(buf_b64,validate=True)
        assert 0<len(dato)<=48*1024
        return {"count":self.manejos[handle].write(dato),"eof":False}

    def guest_file_read(self,handle,count):
        dato=self.manejos[handle].read(count)
        return {"count":len(dato),"buf-b64":B(dato),"eof":len(dato)<count}

    def guest_file_close(self,handle):
        self.manejos[handle].close()
        return {}

    # Los guiones de PowerShell
    def win_prepara(self,megas):
        if self.libre//1024<int(megas):
            return 6,b""
        paso="C:/ProgramData/Pupitre/paso-"+os.urandom(16).hex()
        (self.casa/paso[3:]).mkdir(parents=True)
        return 0,b"/"+paso.encode()

    def win_carpetas(self,paso,*l):
        for x in l:
            Path(self.ruta(paso[1:]+"/"+x)).mkdir(parents=True,exist_ok=True)
        return 0,b""

    def win_coloca(self,paso,carpeta,dentro):
        d,paso=self.escritorio/carpeta,Path(self.ruta(paso[1:]))
        (d/dentro).mkdir(parents=True,exist_ok=True)
        for x in sorted(paso.rglob("*")):
            y=d/x.relative_to(paso)
            if x.is_dir():
                y.mkdir(exist_ok=True)
            elif not y.exists():
                x.rename(y)
        shutil.rmtree(paso)
        return 0,b""

    def win_quita(self,paso):
        assert re.search("/Pupitre/paso-[0-9a-f]{32}$",paso)
        shutil.rmtree(self.ruta(paso[1:]))
        return 0,b""

    def win_lista(self,carpeta,dentro):
        d=self.escritorio/carpeta/dentro
        if not d.is_dir():
            return 3,b""
        l=[x for x in sorted(d.rglob("*")) if x.is_file() and not x.is_symlink() and x.name not in ("desktop.ini","Thumbs.db")]
        return 0,b"/C:/"+os.fsencode(d.relative_to(self.casa))+b"\0"+b"".join(b"%d "%x.stat().st_size+os.fsencode(x.relative_to(d))+b"\0" for x in l)

    # Lo que ha pasado
    def ordenes(self):
        """Lo que se ha pedido, sin lo que es al azar y sin repetir las consultas de un proceso."""
        res=[]
        for o in map(self.igualada,self.pedido):
            t=json.dumps(o,sort_keys=True)
            if "input-data" in o["arguments"]:
                t+=base64.b64decode(o["arguments"]["input-data"]).decode()
                t=t.replace(o["arguments"]["input-data"],"")
            t=sin_azar(t.replace(str(self.casa),"@"))
            if not (res and res[-1]==t and "status" in t):
                res.append(t)
        return res

    def igualada(self,o):
        """Python manda el guion en los argumentos y Rust por la entrada. Lo de Python, puesto igual que lo de Rust."""
        d=o["arguments"]
        if o["execute"]!="guest-exec":
            return o
        arg=d["arg"]
        if d["path"]==windows.CONSOLA:
            if arg==PS_ARG:
                return o
            guion=base64.b64decode(arg[5]).decode("utf-16-le").removeprefix(windows.ENTRADA)
            datos=json.loads(base64.b64decode(d["input-data"]))
            return {**o,"arguments":{**d,"arg":PS_ARG,"input-data":B(json.dumps([guion,*datos]).encode())}}
        if "input-data" in d:
            return o
        _,guion,_,*datos=arg
        return {**o,"arguments":{**d,"arg":["-c",SH_LEE,"sh"],"input-data":B(por_la_entrada(guion,datos).encode())}}

    def de_rust(self,o):
        """Lo que llega por el enchufe es de Rust: en «arg», solo un arranque fijo."""
        if o["execute"]!="guest-exec":
            return
        d=o["arguments"]
        if d["path"]==windows.CONSOLA:
            ps_de_la_entrada(d["arg"],d["input-data"])
        else:
            assert d["path"]=="/bin/sh" and d["arg"][1] in (SH_LEE,SH_CON_PLAZO),d
            (de_la_entrada if d["arg"][1]==SH_CON_PLAZO else sh_de_la_entrada)(d["arg"],d["input-data"])

    def disco(self):
        return {sin_azar(str(x.relative_to(self.casa))):None if x.is_dir() else x.read_bytes() for x in self.casa.rglob("*") if not x.is_symlink() and (x.is_dir() or x.is_file())}

    def atender(self,ruta):
        """El enchufe que ve Rust. La sincronización la hace libvirt por su cuenta en Python: no se apunta."""
        s=socket.socket(socket.AF_UNIX)
        s.bind(str(ruta))
        s.listen(8)
        def hablar(c):
            with c,c.makefile("rb") as f:
                for l in f:
                    o=json.loads(l)
                    try:
                        self.de_rust(o)
                    except BaseException:          # en un hilo se perdería: que la prueba falle entera
                        traceback.print_exc()
                        os._exit(1)
                    if self.mudo:
                        continue
                    r=json.dumps(OK(o["arguments"]["id"])).encode() if o["execute"]=="guest-sync" else self.contesta(l)
                    if r is CALLA:
                        self.mudo=True
                        continue
                    if r is CORTA:
                        c.sendall(b'{"return": {"pid"')
                        return
                    r+=b"\n"+(self.cola if o["execute"]!="guest-sync" else b"")
                    for n in range(0,len(r),self.trozos or len(r)):
                        c.sendall(r[n:n+(self.trozos or len(r))])
        def oir():
            while True:
                c,_=s.accept()
                threading.Thread(target=lambda: callado(hablar,c),daemon=True).start()
        threading.Thread(target=oir,daemon=True).start()


def callado(f,*a):
    try:
        f(*a)
    except OSError:
        pass                            # Rust ha colgado


class Motor(Falso):
    def __init__(self,agentes):
        super().__init__()
        self.agentes=agentes
    def dominio(self,u):
        return (self,u) if u in self.vivos else None


def qemu(d,texto,espera,_):
    """Lo que hace libvirt: empareja cada orden con su respuesta y, si una se queda sin ella, no manda más hasta que vuelva a contestar."""
    motor,u=d
    x=motor.agentes.get(u)
    if x is None or u not in motor.vivos:
        raise libvirt.libvirtError("Guest agent is not responding")
    r=CALLA if x.mudo else x.contesta(texto)
    if r is CALLA:
        x.suelta.wait((5 if x.mudo else espera)/FACTOR)
        x.mudo=True
    if r in (CALLA,CORTA):
        raise libvirt.libvirtError("Guest agent is not responding")
    try:
        v=json.loads(r)
    except (ValueError,RecursionError):
        raise libvirt.libvirtError("cannot parse json")
    if isinstance(v,dict) and "error" in v:
        raise libvirt.libvirtError("unable to execute QEMU agent command: "+v["error"]["desc"])
    return r.decode()


libvirt_qemu.qemuAgentCommand=qemu
reloj=SimpleNamespace(**{k:getattr(time,k) for k in ("time","localtime","strftime")},monotonic=lambda: time.monotonic()*FACTOR,sleep=lambda n: time.sleep(n/FACTOR))
archivos.time=tareas.time=reloj


# Los dos portales
def tarea(a,i,recoge=1,estado="activa",limite=None,autor=3,archivos=(),creado=None):
    a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,creado,limite,recoge,estado) VALUES(?,?,'',?,?,?,?,?,?)",i,"T "+i,"T "+i,autor,creado or time.time(),limite,recoge,estado)
    d=a.clase.carpeta/i/"archivos"
    d.mkdir(parents=True)
    for n,(ruta,dato) in enumerate(archivos):
        (d/f"f{n}").write_bytes(dato)
        a.hacer("INSERT INTO tarea_archivos VALUES(?,?,?,?)",i,f"f{n}",ruta,len(dato))


def puesto(a,i,so="",dueno=None):
    """Un escritorio encendido con su alumno o alumna."""
    dueno=dueno or a.crear_persona("u"+i,"U "+i,"A","alumno",cifrada="externa$$")[0]
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,encendido) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','listo',0,?,5)",i,i,dueno,dueno,i,"vdi-"+i,so)


def para(a,t,e,entrega=None):
    """Pendiente de repartir o, con «entrega», ya repartida y pendiente de recoger."""
    q=a.uno("SELECT p.*,e.generacion FROM personas p JOIN escritorios e ON e.dueno=p.id WHERE e.id=?",e)
    a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES(?,?,?,?,?,?)",t,e,q["id"],q["nombre"],q["usuario"],q["grupo"])
    if entrega:
        a.hacer("UPDATE tarea_para SET reparto='hecho',reparto_cuando=5,reparto_generacion=?,entrega='pendiente',pide=?,pedida=? WHERE tarea=? AND escritorio=?",q["generacion"],entrega,time.time(),t,e)


HORAS=("reparto_cuando","entrega_cuando","pedida","entrega_pedida","cuando")

class Par:
    def __init__(self,cliente,a,original,datos,sesiones,maquinas,base):
        self.cliente,self.a,self.urls,self.datos,self.sesiones,self.maquinas,self.base=cliente,a,[original,None],datos,sesiones,maquinas,base

    async def uno(self,i,rol,metodo,ruta,d=None,cuerpo=None):
        u=self.urls[i]
        async with self.cliente.request(metodo,f"{u}/api/{ruta}",headers={"Origin":u,"Cookie":"vdi_sesion="+self.sesiones[rol]},**(dict(data=cuerpo) if cuerpo is not None else dict(json=d))) as r:
            return r.status,await r.json()

    async def pide(self,rol,metodo,ruta,d=None,estado=200,cuerpo=None):
        py,rs=[await self.uno(i,rol,metodo,ruta,{} if d is None and metodo=="POST" else d,cuerpo) for i in (0,1)]
        assert py==rs and py[0]==estado,(rol,ruta,py,rs)
        return py[1]

    async def crear(self,titulo,escritorios,archivos=(),**k):
        """La clave es aleatoria. Se iguala en Python para que coincida."""
        d=dict(titulo=titulo,escritorios=escritorios,recoge=True,**k)
        (s,x),(t,y)=[await self.uno(i,"docente","POST","tareas",d) for i in (0,1)]
        assert (s,t)==(201,201),(x,y)
        with self.a.cerrojo:
            for q in ("PRAGMA foreign_keys=OFF",f"UPDATE tareas SET id='{y['id']}' WHERE id='{x['id']}'",f"UPDATE tarea_para SET tarea='{y['id']}' WHERE tarea='{x['id']}'","PRAGMA foreign_keys=ON"):
                self.a.hacer(q)
        (self.a.clase.carpeta/x["id"]).rename(self.a.clase.carpeta/y["id"])
        for n,dato in archivos:
            await self.pide("docente","PUT",f"tareas/{y['id']}/archivos?nombre={aiohttp.helpers.quote(n)}",estado=201,cuerpo=dato)
        return y["id"]

    async def ver(self,i,t):
        s,x=await self.uno(i,"admin","GET","tareas/"+t)
        assert s==200,x
        return {q["escritorio"]:q for q in x["personas"]}

    async def hasta(self,t,vale=lambda x: not {x["reparto"],x["entrega"]}&{"pendiente","copiando"},segundos=30,cuales=(0,1)):
        """Espera a que todos los escritorios de la tarea cumplan algo en los dos portales."""
        fin=time.monotonic()+segundos
        for i in cuales:
            while not all(vale(x) for x in (await self.ver(i,t)).values()):
                assert time.monotonic()<fin,(i,t,[x for x in (await self.ver(i,t)).values() if not vale(x)][:3],[len(m[i].pedido) for m in self.maquinas.values() if m])
                await asyncio.sleep(.05)
        return [await self.ver(i,t) for i in cuales]

    def mismas_ordenes(self,menos=()):
        for u,m in self.maquinas.items():
            if m:
                py,rs=(x.ordenes() for x in m)
                assert py==rs or u in menos,(u,len(py),len(rs),next(((n,x,y) for n,(x,y) in enumerate(zip(py,rs)) if x!=y),(py+rs)[-1]))
                if u!="lento":          # se corta donde haya llegado
                    nombres_iguales(u,*m)


def dejar(maquina,t,**archivos):
    d=maquina.escritorio/t/"Entregar"
    d.mkdir(parents=True,exist_ok=True)
    for n,dato in archivos.items():
        (d/n).write_text(dato)


def nombres_iguales(u,py,rs):
    a,b=py.disco(),rs.disco()
    assert a==b,(u,sorted(a.keys()^b.keys())[:5],[k for k in a.keys()&b.keys() if a[k]!=b[k]][:5])


def tabla(db,carpeta):
    """Lo que ha quedado, con el contenido de cada lote en lugar de su nombre."""
    db.row_factory=sqlite3.Row
    res={}
    for t in ("tareas","tarea_para","entregas","mensajes","registro","tarea_archivos"):
        l=[]
        for f in db.execute(f"SELECT * FROM {t}"):
            f={k:(f[k] is not None if k in HORAS and not (f[k] or 9)<9 else f[k]) for k in f.keys() if k not in ("id","encendido","entrega_encendido") or t=="tareas"}
            f.pop("creado",None)
            if t=="tarea_archivos":
                f["archivo"]=(carpeta/f["tarea"]/"archivos"/f["archivo"]).read_bytes()
            if t=="tarea_para" and f["lote"]:
                f["lote"]={x.name:x.read_bytes() for x in (carpeta/f["tarea"]/"entregas"/f["lote"]).iterdir()}
                assert f["n"]==len(f["lote"]) and f["bytes"]==sum(map(len,f["lote"].values())),f["escritorio"]
            l.append(f)
        res[t]=sorted(l,key=repr)
    lotes={(f["tarea"],f["lote"]) for f in db.execute("SELECT tarea,lote FROM tarea_para WHERE lote IS NOT NULL")}
    assert {(x.parent.parent.name,x.name) for x in carpeta.glob("*/entregas/*")}==lotes,"lotes de más"
    return res


def comparar(p):
    with closing(sqlite3.connect(p.datos/"portal.db")) as db:
        rs=tabla(db,p.datos/"tareas")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    fabrica=p.a.db.row_factory
    py=tabla(p.a.db,p.a.clase.carpeta)
    p.a.db.row_factory=fabrica
    for t in py:
        assert py[t]==rs[t],(t,[x for x in py[t] if x not in rs[t]][:2],[x for x in rs[t] if x not in py[t]][:2])


@asynccontextmanager
async def par(cliente,preparar,maquinas,montar=lambda l: None,al_final=None,menos=()):
    """maquinas: escritorio y cómo es su agente. None si no tiene. «montar» deja las máquinas listas antes de que empiece nada."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        t,extra=Path(t),{}
        l={u:k if k is None else [Agente(t/n/u,**k) for n in "pr"] for u,k in maquinas.items()}
        montar(l)
        motor=Motor({u:x[0] for u,x in l.items() if x})
        motor.vivos=set("msloxy")|set(l)
        def antes(a):
            gente(a)
            sesiones_de(a,extra)
            for u,k in maquinas.items():
                if u!="x":
                    puesto(a,u,"win11" if k and k.get("win") else "")
            preparar(a)
        async with portales(antes,motor) as (a,original,datos,sesiones):
            sesiones.update(extra)
            shutil.copytree(a.clase.carpeta,datos/"tareas")
            (datos/"agentes").mkdir()
            for u,x in l.items():
                if x:
                    x[1].atender(datos/"agentes"/u)
            p=Par(cliente,a,original,datos,sesiones,l,t)
            async def python():
                while True:
                    await TAREA(a.clase)
                    await asyncio.sleep(.3)
            tic=asyncio.create_task(python())
            try:
                async with rust(datos) as base:
                    p.urls[1]=base
                    yield p
            finally:
                tic.cancel()
                for x in l.values():
                    for y in x or ():
                        y.suelta.set()
                for _ in range(500):
                    if not a.clase.copias:
                        break
                    await asyncio.sleep(.02)
            if al_final:
                al_final(p)
            else:
                p.mismas_ordenes(menos)
                comparar(p)


# Casos con los plazos de verdad
NOMBRES=("a.txt","A.TXT","../../../fuera","/etc/passwd","C:\\Windows\\win.ini","CON.txt","x/NUL/y",".oculto","<>:\"|?*","a\nb","a\u202eb","ñ/é.txt","-rf","$(touch x)","`id`","'\"; rm -rf /","%USERPROFILE%","🦊"*40+".ext","\x7f","a b/c d/e")
def bultos():
    return [(n,n.encode()) for n in NOMBRES]+[("cero",b""),*((f"t{n}",os.urandom(n)) for n in (1,48*1024-1,48*1024,48*1024+1,96*1024)),("grande.bin",os.urandom(3<<20))]


async def completo(cliente):
    """Reparto, entrega, otra entrega, carpeta vacía y recogida del docente, en Linux y en Windows."""
    # Más de cien carpetas van en dos órdenes
    async with par(cliente,lambda a: tarea(a,"muchas",recoge=0,archivos=[(f"c{n:03}/x",b"%d"%n) for n in range(130)]),dict(lin={},win=dict(win=True),cola=dict(cola=b'{"return": {"pid": 1, "exited": true, "count": 5}}\n'),trozos=dict(trozos=4001))) as p:
        await p.pide("docente","POST","tareas/muchas/anadir",dict(escritorios=["lin","win"]))
        await p.hasta("muchas",lambda x: x["reparto"]=="hecho")
        todos=["lin","win","cola","trozos"]
        t=await p.crear('Práctica "1"; ñ',todos,bultos())
        # Lo que ya esté en la carpeta no se pisa
        for u in todos:
            for x in p.maquinas[u]:
                d=x.escritorio/"Práctica _1_; ñ"
                d.mkdir()
                (d/"a.txt").write_text("mío")
        assert not any("Práctica" in x for x in p.maquinas["win"][1].ordenes())
        await p.pide("docente","POST",f"tareas/{t}/repartir")
        for x in await p.hasta(t):
            assert {y["reparto"] for y in x.values()}=={"hecho"},x
        p.mismas_ordenes()
        for u in todos:
            d=p.maquinas[u][1].escritorio/"Práctica _1_; ñ"
            assert (d/"a.txt").read_text()=="mío" and (d/"Entregar").is_dir() and (d/"grande.bin").stat().st_size==3<<20,u
        def deja(l,enlaces=True):
            for u in todos:
                for x in p.maquinas[u]:
                    d=x.escritorio/"Práctica _1_; ñ/Entregar"
                    shutil.rmtree(d)
                    d.mkdir()
                    for n,dato in l:
                        f=os.path.join(os.fsencode(d),n)
                        os.makedirs(os.path.dirname(f),exist_ok=True)
                        with open(f,"wb") as s:
                            s.write(dato)
                    if enlaces:
                        (d/"enlace").symlink_to("/etc/passwd")
                        (d/"carpeta").symlink_to("/etc")
                        os.mkfifo(d/"tubo") if u!="win" else None
        crudos=[(os.fsencode(n),n.encode()) for n in ("a.txt","A.TXT","sub/a.txt","CON.txt","fin. .","con\nsalto","con\\barra","a:b","desktop.ini"," ","...","-x","$(id)","🦊.zip")]
        deja([*crudos,(b"mal\xff\xfe",b"no"),(b"cero",b""),*((b"t%d"%n,os.urandom(n)) for n in (128*1024-1,128*1024,128*1024+1)),(b"grande",os.urandom(1<<20))])
        quien=lambda u: p.a.abrir_sesion(p.a.uno("SELECT dueno FROM escritorios WHERE id=?",u)["dueno"])
        await p.pide("alumno","POST",f"tareas/{t}/entregar",dict(escritorio="lin"),404)
        await p.pide("ajena","POST",f"tareas/{t}/recoger",{},403)
        await p.pide("docente","POST",f"tareas/{t}/recoger",{})
        vio=await p.hasta(t)
        for x in vio:
            assert {y["entrega"] for y in x.values()}=={"hecho"} and "fuera" in x["lin"]["entrega_aviso"],x
        p.mismas_ordenes()
        # Una carpeta vacía conserva lo anterior. Después, un solo archivo lo sustituye
        for l,aviso in (([],"Ahora está vacía: se conserva la entrega anterior."),([(b"uno",b"1")],"")):
            deja(l)
            await p.pide("docente","POST",f"tareas/{t}/recoger",{})
            for x in await p.hasta(t):
                assert {(y["entrega"],y["entrega_aviso"],y["n"]==1) for y in x.values()}=={("hecho",aviso,not aviso)},x
        await p.pide("docente","POST","tareas/"+t+"/recoger",dict(escritorio="lin",sustituir=True))
        await p.hasta(t)
        # Sin la carpeta
        for x in p.maquinas["lin"]+p.maquinas["win"]:
            shutil.rmtree(x.escritorio/"Práctica _1_; ñ/Entregar")
        await p.pide("docente","POST",f"tareas/{t}/recoger",{})
        for x in await p.hasta(t):
            assert (x["lin"]["entrega"],x["win"]["entrega_aviso"],x["cola"]["entrega"])==("error","No está la carpeta «Entregar».","hecho"),x


async def alumnado(cliente):
    """Entregar y volver a entregar, vencimiento del plazo y examen."""
    dato=[("lee.txt",b"hola")]
    def antes(a):
        examen(a)
        a.hacer("UPDATE examen_puestos SET fase='dentro'")
        tarea(a,"t",archivos=dato)
        tarea(a,"plazo",limite=time.time()+4,archivos=dato)
        tarea(a,"huerfana",autor=None,archivos=dato)
        tarea(a,"borrador",estado="borrador",archivos=dato)
        for t in ("t","plazo","huerfana","borrador"):
            for e in ("l","x"):
                para(a,t,e)
        tarea(a,"nada",estado="borrador",recoge=0)
        para(a,"nada","l")
    async with par(cliente,antes,dict(x={}),al_final=lambda p: None) as p:
        # «l» no tiene agente; «x» está en un examen que no deja usar archivos: no se le manda nada
        await asyncio.sleep(5)
        for i in (0,1):
            assert (await p.ver(i,"t"))["x"]["reparto"]=="pendiente" and not p.maquinas["x"][i].pedido
            assert (await p.ver(i,"plazo"))["x"]["entrega"]=="",i
    def antes(a):
        examen(a,True)
        tarea(a,"t",archivos=dato)
        tarea(a,"plazo",archivos=dato)
        tarea(a,"huerfana",autor=None,archivos=dato)
        for t in ("t","plazo","huerfana"):
            for e in ("x","w"):
                para(a,t,e)
    async with par(cliente,antes,dict(x={},w=dict(win=True))) as p:
        for t in ("t","plazo","huerfana"):
            await p.hasta(t,lambda x: x["reparto"]=="hecho")
        for u in "xw":
            for x in p.maquinas[u]:
                for t in ("t","plazo"):
                    (x.escritorio/f"T {t}/Entregar/hecho.txt").write_text("v1 "+t)
        await p.pide("examinada","POST","tareas/t/entregar",dict(escritorio="x"),202)
        for x in await p.hasta("t"):
            assert (x["x"]["entrega"],x["x"]["entrega_por"],x["x"]["como"])==("hecho","alumno","a_tiempo"),x
        for x in p.maquinas["x"]:
            (x.escritorio/"T t/Entregar/hecho.txt").write_text("v2")
        await p.pide("examinada","POST","tareas/t/entregar",dict(escritorio="x"),202)
        await p.hasta("t")
        # El plazo se pone ahora: puesto de antemano, con el equipo cargado vencía antes de que hubiera nada que recoger.
        await p.pide("docente","POST","tareas/plazo/editar",dict(limite=time.time()+2))
        for x in await p.hasta("plazo",lambda x: x["entrega"]=="hecho"):
            assert {(y["entrega_por"],y["como"]) for y in x.values()}=={("limite","al_acabar")},x


def para_en(orden,vez,puerta,llega):
    """Se queda a mitad hasta que se abra la puerta."""
    def f(x,o):
        if o["execute"]==orden and x.veces(orden)==vez:
            llega.set()
            assert puerta.wait(40)
    return f


async def muchos(cliente):
    """Varios a la vez, sin pasar de cuatro, y uno atascado no para a los demás. La tarea que se copia no se puede borrar."""
    puertas=[(threading.Event(),threading.Event()) for _ in "pr"]
    ids=[f"n{k}" for k in range(9)]
    maquinas={"atasco":{},**{i:dict(espera=.02,win=k%3==0) for k,i in enumerate(ids)}}
    def antes(a):
        tarea(a,"t",archivos=[("a/b.bin",os.urandom(200000)),("c",b"")])
        for i in ("atasco",*ids):
            para(a,"t",i)
    def montar(l):
        for x,y in zip(l["atasco"],puertas):
            x.trampa=para_en("guest-file-write",1,*y)
    async with par(cliente,antes,maquinas,montar) as p:
        await p.hasta("t",lambda x: x["escritorio"]=="atasco" or x["reparto"]=="hecho")
        for i in (0,1):
            assert (await p.ver(i,"t"))["atasco"]["reparto"]=="copiando",i
            tramos=sorted((x[i].cuando[0],x[i].cuando[-1]) for u,x in p.maquinas.items() if u!="atasco")
            junto=max(sum(a<=c<=b for a,b in tramos) for c,_ in tramos)
            assert junto<=3,(i,junto)       # la cuarta plaza la tiene el atascado
            assert i==0 or junto>1,"no van a la vez"
        assert "copiando" in (await p.pide("docente","DELETE","tareas/t",estado=409))["error"]
        for abre,_ in puertas:
            abre.set()
        await p.hasta("t",lambda x: x["reparto"]=="hecho")
        # En la recogida la consola sabe que se está copiando y tampoco se puede borrar
        await p.pide("docente","POST","tareas/t/recoger",{})
        await p.hasta("t")


async def cambios(cliente):
    """Lo que cambia mientras se copia: apagar, restaurar, pasar a otra persona y eliminar. Lo que ya no toca no se apunta."""
    casos={"apaga":"guest-file-write","restaura":"guest-exec-status","vuelve":"guest-file-read","pasa":"guest-file-write","fuera":"guest-file-read"}
    puertas={i:(threading.Event(),threading.Event()) for i in casos}
    recoge=("vuelve","fuera")
    def antes(a):
        tarea(a,"t",archivos=[("a.txt",b"a"*100)])
        for i in casos:
            para(a,"t",i,"alumno" if i in recoge else None)
    def montar(l):
        for i,orden in casos.items():
            for x in l[i]:
                if i in recoge:
                    dejar(x,"T t",uno="antes")
            l[i][1].trampa=para_en(orden,1,*puertas[i])
    def al_final(p):
        with closing(sqlite3.connect(p.datos/"portal.db")) as db:
            t=tabla(db,p.datos/"tareas")
        x,={tuple(sorted(x["lote"].items())) for x in t["tarea_para"] if x["lote"]}
        assert x==(("0","después".encode()),),x
        assert not [m for m in t["mensajes"] if m["persona"]==4],t["mensajes"]
    async with par(cliente,antes,{i:{} for i in casos},montar,al_final) as p:
        async def mal(rol,metodo,ruta,d=None,estado=200):
            s,x=await p.uno(1,rol,metodo,ruta,d)
            assert s==estado,(ruta,s,x)
        async def cuando(i):
            await asyncio.to_thread(lambda: puertas[i][1].wait(30))
            assert puertas[i][1].is_set(),i
        async def encender(i):
            await mal("admin","POST",f"escritorios/{i}/encender",{})
        async def apaga():
            await cuando("apaga")
            await mal("admin","POST","escritorios/apaga/forzar",{})
        async def restaura():
            await cuando("restaura")
            await mal("admin","POST","escritorios/restaura/forzar",{})
            await mal("admin","POST","escritorios/restaura/restaurar",{})
            await encender("restaura")
        async def vuelve():             # se reinicia a mitad: lo leído antes no vale
            await cuando("vuelve")
            await mal("admin","POST","escritorios/vuelve/forzar",{})
            (p.maquinas["vuelve"][1].escritorio/"T t/Entregar/uno").write_text("después")
            await encender("vuelve")
        async def pasa():
            await cuando("pasa")
            await mal("admin","POST",f"personas/{quien['pasa']}/borrar",dict(destino=4),202)
        async def fuera():
            await cuando("fuera")
            await mal("admin","DELETE","escritorios/fuera")
        quien={i:p.a.uno("SELECT dueno FROM escritorios WHERE id=?",i)["dueno"] for i in casos}
        await asyncio.gather(apaga(),restaura(),vuelve(),pasa(),fuera())
        fin=time.monotonic()+10
        # Nadie espera al agente: lo que ya no vale deja su sitio antes de los 15 s en que vence una orden
        async def como(i,f):
            while time.monotonic()<fin:
                x=(await p.ver(1,"t")).get(i)
                if f(x):
                    return x
                await asyncio.sleep(.05)
            raise AssertionError((i,x))
        assert (await como("apaga",lambda x: x["reparto"]!="copiando"))["reparto"]=="pendiente"
        x=await como("restaura",lambda x: x["reparto"]=="hecho")
        x=await como("vuelve",lambda x: x["entrega"]=="hecho")
        await como("pasa",lambda x: x["reparto"]=="sin")
        await como("fuera",lambda x: x["entrega"]!="copiando")
        n=len(p.maquinas["apaga"][1].pedido)
        for abre,_ in puertas.values():
            abre.set()
        await asyncio.sleep(1)
        assert len(p.maquinas["apaga"][1].pedido)==n,"se sigue hablando con una máquina parada"
        await encender("apaga")
        fin=time.monotonic()+10
        await como("apaga",lambda x: x["reparto"]=="hecho")
        await asyncio.sleep(2.5)
        assert (await p.ver(1,"t"))["pasa"]["reparto"]=="sin"
        assert not list(p.maquinas["pasa"][1].escritorio.iterdir())
        assert not [x for x in p.maquinas["pasa"][1].casa.iterdir() if x.name.startswith(".pupitre")],"restos en el escritorio"


async def caida(cliente):
    """El portal cae a mitad de repartir y de recoger, y después de otra recogida. Al volver acaba solo y no quedan restos."""
    puertas={i:(threading.Event(),threading.Event()) for i in ("rep","rec")}
    def antes(a):
        tarea(a,"t",archivos=[("a.txt",b"a"*100),("b/c.txt",b"")])
        para(a,"t","rep")
        para(a,"t","rec","docente")
    def montar(l):
        for x in l["rec"]:
            dejar(x,"T t",a="a"*9,b="b"*9)
        for i,orden,vez in (("rep","guest-file-write",1),("rec","guest-file-read",2)):
            l[i][1].trampa=para_en(orden,vez,*puertas[i])
    async with par(cliente,antes,dict(rep={},rec={}),montar,lambda p: None) as p:
        for i in puertas:
            await asyncio.to_thread(puertas[i][1].wait,30)
            assert puertas[i][1].is_set(),i
        await p.hasta("t",cuales=(0,))
        lotes=list((p.datos/"tareas/t/entregas").iterdir())
        assert len(lotes)==1 and (lotes[0]/"0").read_text()=="a"*9
        # De golpe, como si se fuera la luz
        for x in Path("/proc").iterdir():
            if x.name.isdigit():
                try:
                    if f"VDI_DATOS={p.datos}\0".encode() in (x/"environ").read_bytes() and (x/"cmdline").read_bytes().startswith(sys.argv[1].encode()):
                        os.kill(int(x.name),signal.SIGKILL)
                except OSError:
                    pass
        for abre,_ in puertas.values():
            abre.set()
        for _ in range(100):            # hasta que suelte la base
            with closing(sqlite3.connect(p.datos/"portal.db",timeout=0)) as db:
                try:
                    estados=db.execute("SELECT reparto,entrega FROM tarea_para ORDER BY escritorio").fetchall()
                    break
                except sqlite3.OperationalError:
                    await asyncio.sleep(.05)
        assert estados==[("hecho","copiando"),("copiando","")],estados
        async with rust(p.datos) as base:
            p.urls[1]=base
            assert not lotes[0].exists()
            await p.hasta("t")
        comparar(p)


async def eterno(cliente):
    """Un archivo que no se acaba nunca se corta en el tope."""
    bloque={"return":{"count":128*1024,"buf-b64":B(bytes(128*1024)),"eof":False}}
    hecho=json.dumps(bloque).encode()
    def antes(a):
        tarea(a,"t")
        para(a,"t","sinfin","docente")
    def montar(l):
        for x in l["sinfin"]:
            dejar(x,"T t",a="a")
    async with par(cliente,antes,dict(sinfin=dict(trampa=lambda x,o: hecho if o["execute"]=="guest-file-read" else None)),montar) as p:
        for x in await p.hasta("t",segundos=120):
            assert (x["sinfin"]["entrega"],x["sinfin"]["entrega_aviso"])==("error","Pesa más de 200 MB."),x


# Casos con prisa: lo que contesta mal, tarde o nunca
def en(orden,r,vez=1,siempre=False):
    return lambda x,o: (r(x,o) if callable(r) else r) if o["execute"]==orden and (siempre or x.veces(orden)==vez) else None
def sale(dato,cod=0,vez=1):
    return en("guest-exec-status",OK({"exited":True,"exitcode":cod,"out-data":B(dato)}),vez)
def siempre(orden,r):
    return en(orden,r,siempre=True)

NADA,NO_CABE="El escritorio no responde.","No cabe en el disco del escritorio."
REPARTO={
    "sin":(None,NADA),
    "bien":({},""),
    "bienw":(dict(win=True),""),
    "lleno":(dict(libre=1000),NO_CABE),
    "llenow":(dict(libre=1000,win=True),NO_CABE),
    "calla":(dict(trampa=en("guest-exec",CALLA)),NADA),
    "callaescribe":(dict(trampa=en("guest-file-write",CALLA,2)),NADA),
    "nunca":(dict(trampa=siempre("guest-exec-status",OK({"exited":False}))),NADA),
    "corta":(dict(trampa=en("guest-exec",CORTA)),""),
    "cortaescribe":(dict(trampa=en("guest-file-write",CORTA,2)),""),
    "cortasiempre":(dict(trampa=siempre("guest-file-open",CORTA)),NADA),
    **{f"basura{n}":(dict(trampa=siempre("guest-exec",r)),NADA) for n,r in enumerate((b"hola",b"",b"[]",b'{"return": null}',b'{"x": 1}',b"["*100000,b"x"*(9<<20),b"\xff\xfe{}",b"5",{"error":{"class":"x","desc":"no"}},
        OK({}),OK([]),OK({"pid":"1"}),OK({"pid":[1]}),OK({"pid":-5}),OK({"pid":2**63-1}),OK({"pid":10**40})))},
    **{f"estado{n}":(dict(trampa=siempre("guest-exec-status",r)),NADA) for n,r in enumerate((OK([]),OK({"exited":True,"exitcode":0,"out-data":"A"}),OK({"exited":True,"exitcode":0,"out-data":5}),OK({"exited":True,"exitcode":[]})))},
    **{f"manejo{n}":(dict(trampa=siempre("guest-file-open",OK(r))),NADA) for n,r in enumerate(("x",{},-1,10**40))},
    "espacio":(dict(trampa=en("guest-file-write",{"error":{"class":"GenericError","desc":"failed to write: No space left on device"}},3)),NO_CABE),
    "cuenta":(dict(trampa=en("guest-file-write",OK({"count":1,"eof":False}))),NO_CABE),
    "sincuenta":(dict(trampa=en("guest-file-write",OK({}))),NO_CABE),
    "cierra":(dict(trampa=en("guest-file-close",{"error":{"desc":"no"}})),""),
    "sincodigo":(dict(trampa=en("guest-exec-status",OK({"exited":True}))),"Este sistema no admite el reparto de archivos."),
    **{f"paso{n}":(dict(trampa=sale(x)),"Este sistema no admite el reparto de archivos.") for n,x in enumerate((b"",b"/",b"relativo",b"/a\nb",b"/a\0b",b"/"+b"x"*301))},
    "cuatro":(dict(trampa=sale(b"/tmp",4)),"Este sistema no admite el reparto de archivos."),
    "carpetas":(dict(trampa=sale(b"",5,2)),"No se han podido crear las carpetas en el escritorio."),
    "coloca":(dict(trampa=sale(b"",5,3)),"No se ha podido crear la carpeta en el escritorio."),
}
# Lo que se lee da igual de dónde diga el agente que sale
def lista(dato,lee=OK({"count":3,"buf-b64":B(b"abc"),"eof":True}),cod=0):
    f=dict(zip(("guest-exec-status","guest-file-open","guest-file-read","guest-file-close"),(OK({"exited":True,"exitcode":cod,"out-data":B(dato)}),OK(7),lee,OK({}))))
    return dict(trampa=lambda x,o: f.get(o["execute"]))
FALTA,NO_ADMITE="No está la carpeta «Entregar».","Este sistema no admite la recogida de archivos."
LEE=lambda x: lista(b"/h\0"+b"3 a\0",x)
ENTREGA={
    "rutas":(lista(b"/h/E\0"+b"".join(b"3 "+n+b"\0" for n in (b"../../../etc/cron.d/x",b"/etc/passwd",b"a.txt",b"A.TXT",b"a/../../b",b"..",b"C:\\x\\y",b"\xff\xfe",b"nul",b"a\nb",b"","/".join("abcdefghijk").encode(),b"y"*3000))+b"no-es-numero x\0"+b"5\0"+b"9 cortado"),"Se han quedado fuera 5 con un nombre no válido."),
    "solomalos":(lista(b"/h\0x y\0"),"Se han quedado fuera 1 con un nombre no válido."),
    "sinnulo":(lista(b"/h"),"La carpeta «Entregar» está vacía."),
    "justos":(lista(b"/h\0"+b"".join(b"3 f%d\0"%n for n in range(500))),""),
    "muchos":(lista(b"/h\0"+b"".join(b"3 f%d\0"%n for n in range(501))),"Hay más de 500 archivos. Pide que los entregue en un zip."),
    "larguisima":(lista(b"/h\0"+b"0 "+b"z"*600000+b"\0"),"La carpeta «Entregar» está vacía."),
    "gordo":(lista(b"/h\0"+b"%d a\0"%(200<<20)+b"1 b\0"),"Pesa más de 200 MB."),
    "enorme":(lista(b"/h\0"+b"9"*25+b" a\0"),"Pesa más de 200 MB."),
    "raro":(lista(b"/h\xff\0"+b"3 a\0"),FALTA),
    "falta":({},FALTA),
    "faltaw":(dict(win=True),FALTA),
    "cuatro":(lista(b"/h\0",cod=4),NO_ADMITE),
    "relativa":(lista(b"h\0"+b"3 a\0"),NO_ADMITE),
    "trozo":(LEE(OK({"buf-b64":B(bytes(128*1024+1)),"eof":True})),"Pesa más de 200 MB."),
    "nulo":(LEE(OK({"buf-b64":None})),""),
    "nada":(LEE(OK({})),""),
    "malbase":(LEE(OK({"buf-b64":"YW=Jj","eof":True})),NADA),
    "numero":(LEE(OK({"buf-b64":5,"eof":True})),NADA),
    "arreglo":(LEE(OK([])),NADA),
    "callalee":(LEE(CALLA),NADA),
}


async def hostiles(cliente):
    """Cada escritorio falla a su manera. Los dos portales acaban diciendo lo mismo y ninguno deja restos."""
    # Un escritorio que no acaba nunca gasta sus seis intentos enteros: 6×60/PRISA y las pausas, unos 90 s.
    ESPERA=200
    maquinas={**{"r"+k:v[0] for k,v in REPARTO.items()},**{"c"+k:v[0] for k,v in ENTREGA.items()},"lento":dict(espera=.6),"vueltas":dict(trampa=en("guest-file-read",CORTA,2))}
    def antes(a):
        tarea(a,"r",archivos=[("a",b"a"*70000),("b/c",b"c"),("d",b"")])
        tarea(a,"c",archivos=[("a",b"a")])
        tarea(a,"l",recoge=0,archivos=[("a",os.urandom(3<<20))])
        tarea(a,"v")
        tarea(a,"k",archivos=[("a",b"a"*70000)])
        for k in REPARTO:
            para(a,"k" if k.startswith("calla") else "r","r"+k)
        for k in ENTREGA:
            para(a,"c","c"+k,"docente")
        para(a,"l","lento")
        para(a,"v","vueltas","alumno")
    # Con un número raro, Python lo devuelve tal cual al agente y Rust ni lo intenta. Si no se puede colocar, solo Rust quita lo suyo
    raros=[f"r{k}" for k in REPARTO if k.startswith(("basura","manejo"))]+["lento","rcoloca"]
    def montar(l):
        for x in l["vueltas"]:
            dejar(x,"T v",a="a",b="b")
    async with par(cliente,antes,maquinas,montar,menos=raros) as p:
        for t,casos,que in (("r",REPARTO,"reparto"),("k",REPARTO,"reparto"),("c",ENTREGA,"entrega")):
            for i,x in enumerate(await p.hasta(t,segundos=ESPERA)):
                for u,y in x.items():
                    k=u[1:]
                    aviso=casos[k][1]
                    assert y[que+"_aviso"]==aviso,(i,k,y[que],y[que+"_aviso"],aviso)
                    assert (y[que]=="error")==(aviso not in ("","La carpeta «Entregar» está vacía.") and "fuera" not in aviso),(i,k,y)
        for x in await p.hasta("l",segundos=ESPERA):
            assert x["lento"]["reparto_aviso"]=="El escritorio responde demasiado despacio.",x
        # Aunque se haya pasado el plazo, no queda la carpeta a medias
        restos=[y.name for y in p.maquinas["lento"][1].casa.iterdir() if y.name.startswith(".pupitre")]
        assert not restos,restos
        for x in await p.hasta("v",segundos=ESPERA):
            assert (x["vueltas"]["entrega"],x["vueltas"]["n"])==("hecho",2),x
        # Volver a intentarlo empieza de cero
        for u in ("rcalla","rcallaescribe"):
            for x in p.maquinas[u]:
                x.mudo,x.trampa=False,None
        await p.pide("docente","POST","tareas/k/reintentar")
        await p.hasta("k",lambda x: x["reparto"]=="hecho",segundos=ESPERA)


NORMALES=(completo,alumnado,muchos,cambios,caida,eterno)

async def principal(elegidas):
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async def medir(f):
            t=time.monotonic()
            await f(cliente)
            print(f"{f.__name__}: {time.monotonic()-t:.1f} s",flush=True)
        await asyncio.gather(*map(medir,elegidas))


if __name__=="__main__":
    if len(sys.argv)<3:
        # Dos procesos: los plazos de Python son de todo el proceso
        l=[subprocess.Popen([sys.executable,"-B",*sys.argv,x]) for x in ("normal","prisa")]
        sys.exit(max(abs(x.wait()) for x in l))
    if RAPIDO:
        os.environ["VDI_PRUEBA_PRISA"]=str(PRISA)
    with tempfile.TemporaryDirectory() as d:
        PROGRAMAS=programas(Path(d))
        asyncio.run(principal([f for f in (*NORMALES,hostiles) if f.__name__ in sys.argv[3:]] or ((hostiles,) if RAPIDO else NORMALES)))
