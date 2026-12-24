"""Prácticas frente a Python: editor, repartos, correcciones dentro de escritorios de mentira, notas, alumnado y claves de API.
En los de Linux los guiones se ejecutan de verdad, sin privilegios; en los de Windows se contesta lo previsto."""
import asyncio
import base64
from contextlib import asynccontextmanager, closing
import grp
import hashlib
import http.server
import json
import os
from pathlib import Path
import pwd
import random
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import aiohttp
from aula_solo import apuntar, examen, gente, quieta, sesiones_de, sin_registro
from reparto_solo import CALLA, CORTA, FACTOR, OK, PRISA, Agente, B, Motor, reloj
from solo_base import portales, registro, rust
from vdi import comprobaciones, windows
from vdi.partes import practicas

apuntar(practicas.Modulo,"practicas")
practicas.Modulo.tarea=quieta                   # el repaso lo damos nosotros: así se puede parar
RAPIDO=len(sys.argv)>2 and sys.argv[2]=="prisa"
if RAPIDO:
    comprobaciones.time=reloj
HORAS={"creado","cambiado","cuando","aprobada","comprobada","ms"}
EN_MARCHA={"encender","encendiendo","espera","corrigiendo"}


def libre():
    """Por debajo de los que el sistema reparte: si no, otra prueba podría cogerlo antes."""
    while True:
        n=random.randrange(12000,32000)
        try:
            socket.create_server(("127.0.0.1",n)).close()
            return n
        except OSError:
            continue


PUERTO=libre()
ROLES=("admin","gestor","docente","alumno","codo","ajena","libre","suelto","vecino","examinada")


def crit(i,tipo,puntos=1,**x):
    fuera={k: x.pop(k) for k in ("oculto","pista","tiempo","texto") if k in x}
    return {"id":f"crit{i:04}","texto":f"Criterio {i}","puntos":puntos,**fuera,"comprobacion":{"tipo":tipo,**x}}


def llano(x):
    """Sin horas ni lo que tarda: solo si hay."""
    if isinstance(x,dict):
        return {k: v is not None if k in HORAS and not isinstance(v,(dict,list)) else llano(v) for k,v in x.items()}
    return [llano(v) for v in x] if isinstance(x,list) else re.sub(r"(Espera|after) \d+ (segundos|ms)",r"\1 # \2",x) if isinstance(x,str) else x


DE_LA_ENTRADA="""exec timeout -k 2 "$1" /bin/sh -c 'g=$(cat); exec </dev/null; eval "$g"'"""


class Casa(Agente):
    """Ejecuta lo que le pidan. En Windows, «contesta» recibe el guion y los datos."""
    def __init__(self,casa,responde=None,**k):
        super().__init__(casa,**k)
        self.responde,self.procesos,self.entorno=responde,{},{}

    def igualada(self,o):
        """Rust manda el guion y sus datos por la entrada, para que no queden en el diario de la máquina. Lo de Python, puesto igual."""
        d=o["arguments"]
        if self.win or o["execute"]!="guest-exec" or "input-data" in d:
            return o
        _,_,_,plazo,sh,c,guion,_,*datos=d["arg"]
        assert (sh,c)==("/bin/sh","-c"),d
        entrada="set --"+"".join(" '"+x.replace("'","'\\''")+"'" for x in datos)+"\n"+guion
        return {**o,"arguments":{**d,"arg":["-c",DE_LA_ENTRADA,"sh",plazo],"input-data":B(entrada.encode())}}

    def guest_exec(self,path,arg,capture_output,input_data=None):
        assert capture_output is True
        n=len(self.procesos)+100
        if self.win:
            assert path==windows.CONSOLA and arg[:5]==["-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-EncodedCommand"]
            datos=json.loads(base64.b64decode(input_data,validate=True).decode("ascii"))
            self.procesos[n]=self.responde(base64.b64decode(arg[5]).decode("utf-16-le"),datos)
        else:
            # El agente apunta los argumentos en el diario de la máquina: en Rust, ahí solo va el plazo.
            assert path=="/bin/sh" and (input_data is None or len(arg)==4 and arg[3].isdigit()),arg
            # Con SSH_CLIENT, bash lee .bashrc y ensucia la salida: el agente nunca viene de una sesión SSH.
            entorno={k:x for k,x in os.environ.items() if not k.startswith("SSH_")}
            p=subprocess.Popen([path,*arg],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.PIPE,cwd="/",env=entorno)
            with p.stdin:
                p.stdin.write(base64.b64decode(input_data or "",validate=True))
            p.sale=b""
            def leer(): p.sale=p.stdout.read()
            p.hilo=threading.Thread(target=leer,daemon=True)
            p.hilo.start()
            self.procesos[n]=p
        return {"pid":n}

    def guest_exec_status(self,pid):
        p=self.procesos[pid]
        if isinstance(p,tuple):
            return {"exited":True,"exitcode":p[0],**({"out-data":B(p[1])} if p[1] else {})}
        if p.poll() is None:
            return {"exited":False}
        p.hilo.join(5)
        return {"exited":True,**({"signal":-p.returncode} if p.returncode<0 else {"exitcode":p.returncode}),**({"out-data":B(p.sale)} if p.sale else {})}


def poner(a,i,dueno,so="",estado="listo",despliegue="d1",pieza="z1",preparado="preparado"):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,windows,encendido,despliegue,pieza) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada',?,0,?,?,5,?,?)",
            i,i.upper(),dueno,i,"vdi-"+i,estado,so,preparado if so else "",despliegue,pieza)


def practica(a,i,autor,criterios,plantilla="base",revisar=0,enunciado="Haz\nesto"):
    a.hacer("INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado,revisar) VALUES(?,?,?,?,?,?,?,?,?)",i,"Práctica "+i,enunciado,plantilla,json.dumps(comprobaciones.revisar(criterios)),autor,100+len(i),1234.5,revisar)


def reparto(a,i,de,despliegue="d1",pieza="z1",autor=3,ver=1,comprobar=1,por=3,creado=200):
    a.hacer("INSERT INTO practica_repartos SELECT ?,id,titulo,enunciado,criterios,?,?,?,?,?,?,? FROM practicas WHERE id=?",i,despliegue,pieza,autor,creado,ver,comprobar,por,de)


def base(a):
    """d1 es de docente (3) con codo; dentro, alumno (4), libre (6), suelto (8) y examinada (10). d2, de administración y oculto. d4, de otra categoría."""
    gente(a)
    a.hacer("DELETE FROM despliegue_para WHERE con='sin'")
    a.hacer("DELETE FROM despliegues WHERE id='d3'")
    a.hacer("UPDATE plantillas SET dueno=3")
    for z,d in (("z1","d1"),("z2","d1"),("z3","d2"),("z4","d4")):
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES(?,?,?,'base',1024,1,'aislada',?)",z,d,"Pieza "+z,int(z[1]))


class Dos:
    def __init__(self,cliente,a,original,datos,sesiones,maquinas,comun):
        self.cliente,self.a,self.original,self.datos,self.sesiones,self.maquinas,self.comun=cliente,a,original,datos,sesiones,maquinas,comun
        self.base,self.quieto=None,False

    @asynccontextmanager
    async def arrancado(self):
        self.proceso=rust(self.datos)
        self.base=await self.proceso.__aenter__()
        try:
            yield
        finally:
            await self.proceso.__aexit__(None,None,None)

    async def ambos(self,*ordenes,crudo=False):
        """Cambia las dos bases por debajo, con los dos portales volviendo a arrancar."""
        self.quieto=True
        await self.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.datos/"portal.db")) as db, db:
            for sql,*args in ordenes:
                self.a.hacer(sql,*args)
                db.execute(sql,args)
        m=self.a.practicas
        for x in (m.pruebas,m.veces,m.desde):
            x.clear()
        await m.abrir()
        self.proceso=rust(self.datos)
        self.base=await self.proceso.__aenter__()
        self.quieto=False

    async def crudo(self,i,rol,metodo,ruta,d=None,llave=None,**mas):
        u=(self.original,self.base)[i]
        h={"Authorization":"Bearer "+llave} if llave else {"Origin":u,**({"Cookie":"vdi_sesion="+self.sesiones[rol]} if rol else {})}
        async with self.cliente.request(metodo,f"{u}/api/{ruta}",headers=h,json=d,**mas) as r:
            return r.status,{k:r.headers.getall(k,[]) for k in ("Content-Type","Content-Disposition","Cache-Control","Set-Cookie")},await r.read()

    async def pide(self,rol,metodo,ruta,d=None,estado=None,llave=None):
        """Lo mismo a los dos. «d» puede ser una función: recibe el lado."""
        if metodo=="POST" and d is None:
            d={}
        l=await asyncio.gather(*(self.crudo(i,rol,metodo,ruta,d(i) if callable(d) else d,llave) for i in (0,1)))
        py,rs=[(s,c,json.loads(x)) for s,c,x in l]
        assert (py[0],py[1],llano(py[2]))==(rs[0],rs[1],llano(rs[2])),(rol,metodo,ruta,d,py,rs)
        assert py[0]<500 and (estado is None or py[0]==estado),(rol,metodo,ruta,d,py)
        self.ultimas=py[2],rs[2]
        return py[2]

    async def nace(self,tabla,rol,ruta,d,estado=201,llave=None):
        """La clave es aleatoria. Se iguala en Python para que coincida."""
        (s,_,x),(t,_,y)=[await self.crudo(i,rol,"POST",ruta,d,llave) for i in (0,1)]
        x,y=json.loads(x),json.loads(y)
        assert s==t==estado,(ruta,s,x,t,y)
        viejo,nuevo=x.pop("id"),y.pop("id")
        assert x==y and re.fullmatch("[0-9a-f]{12}",nuevo),(x,y)
        self.renombra(tabla,viejo,nuevo)
        return nuevo,x

    def renombra(self,tabla,viejo,nuevo):
        otras={"practicas":(("practica_repartos","practica"),("practica_propuestas","practica")),"practica_repartos":(("practica_alumnos","reparto"),("practica_propuestas","reparto")),"practica_propuestas":(),
               "despliegues":(("despliegue_piezas","despliegue"),("despliegue_para","despliegue"),("escritorios","despliegue"),("practica_repartos","despliegue")),"despliegue_piezas":(("escritorios","pieza"),("practica_repartos","pieza"))}[tabla]
        with self.a.cerrojo:
            self.a.hacer("PRAGMA foreign_keys=OFF")
            for t,c in ((tabla,"id"),*otras):
                self.a.hacer(f"UPDATE {t} SET {c}=? WHERE {c}=?",nuevo,viejo)
            self.a.hacer("PRAGMA foreign_keys=ON")

    async def ids_iguales(self,i):
        """Los criterios que llegaron sin clave llevan una al azar: se cambian las de Python por las de Rust."""
        x,y=[json.loads((await self.crudo(k,"admin","GET","practicas/"+i))[2])["criterios"] for k in (0,1)]
        t=self.a.uno("SELECT criterios FROM practicas WHERE id=?",i)["criterios"]
        for a,b in zip(x,y,strict=True):
            t=t.replace(f'"{a["id"]}"',f'"{b["id"]}"')
        self.a.hacer("UPDATE practicas SET criterios=? WHERE id=?",t,i)

    async def calma(self,r,segundos=60,vale=None):
        """Espera a que la clase esté corregida en los dos y compara la tabla entera."""
        vale=vale or (lambda x: not {q["estado"] for q in x["personas"]}&EN_MARCHA and not {q["escritorio_estado"] for q in x["personas"]}&{"apagando","arrancando"})
        fin=time.monotonic()+segundos
        for i in (0,1):
            while True:
                s,_,x=await self.crudo(i,"admin","GET","repartos/"+r)
                assert s==200,(i,s,x)
                if vale(json.loads(x)):
                    break
                assert time.monotonic()<fin,(i,[(q["usuario"],q["estado"],q["escritorio_estado"]) for q in json.loads(x)["personas"]])
                await asyncio.sleep(.05)
        return {q["usuario"]: q for q in (await self.pide("admin","GET","repartos/"+r))["personas"]}

    async def quieta_propia(self,rol,r,segundos=60):
        fin=time.monotonic()+segundos
        for i in (0,1):
            while any(x.get("comprobando") for x in json.loads((await self.crudo(i,rol,"GET","repartos/mios"))[2]) if x["id"]==r):
                assert time.monotonic()<fin,i
                await asyncio.sleep(.05)
        return next(x for x in await self.pide(rol,"GET","repartos/mios") if x["id"]==r)

    async def prueba(self,i,segundos=60):
        fin=time.monotonic()+segundos
        for k in (0,1):
            while json.loads((await self.crudo(k,"docente","GET",f"practicas/{i}/prueba"))[2])["estado"]=="probando":
                assert time.monotonic()<fin,k
                await asyncio.sleep(.05)
        return await self.pide("docente","GET",f"practicas/{i}/prueba")

    async def parados(self,*cuales,segundos=30):
        """Los escritorios encendidos para corregir se vuelven a parar en los dos."""
        fin=time.monotonic()+segundos
        while True:
            suyos=[json.loads((await self.crudo(i,"admin","GET","estado"))[2])["escritorios"] for i in (0,1)]
            l=[{e["id"]: e["estado"] for e in s if e["id"] in cuales} for s in suyos]
            if all(len(x)==len(cuales) and set(x.values())=={"apagado"} for x in l):
                return
            assert time.monotonic()<fin,l
            await asyncio.sleep(.1)

    def ordenes(self,*cuales):
        for u in cuales or self.maquinas:
            if self.maquinas[u]:
                py,rs=(x.ordenes() for x in self.maquinas[u])
                assert py==rs,(u,len(py),len(rs),next(((n,x,y) for n,(x,y) in enumerate(zip(py,rs)) if x!=y),(py+rs)[-1:]))

    def comparar(self):
        with closing(sqlite3.connect(self.datos/"portal.db")) as db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert registro(db)==registro(self.a.db),[x for x in zip(registro(self.a.db),registro(db)) if x[0]!=x[1]][:3] or (len(registro(self.a.db)),len(registro(db)))
            for t in ("practicas","practica_repartos","practica_alumnos","practica_propuestas","mensajes","despliegues","despliegue_piezas","despliegue_para"):
                py,rs=[],[]
                for l,bd in ((py,self.a.db),(rs,db)):
                    c=bd.execute(f"SELECT * FROM {t}")
                    for f in c.fetchall():
                        f=dict(zip([x[0] for x in c.description],f))
                        if t=="mensajes":
                            f.pop("id")
                        for k in ("criterios","pasadas","resultados","publicado","propia","datos"):
                            if f.get(k):
                                f[k]=json.loads(f[k])
                        l.append(llano(f))
                py,rs=sorted(py,key=repr),sorted(rs,key=repr)
                # Mismo texto en la base, no solo los mismos valores: los dos portales leen lo que escribe el otro
                assert [json.dumps(x,sort_keys=True) for x in py]==[json.dumps(x,sort_keys=True) for x in rs],(t,[x for x in zip(py,rs) if x[0]!=x[1]][:1],len(py),len(rs))


@asynccontextmanager
async def dos(cliente,preparar,maquinas={},al_final=True):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        t,extra=Path(t),{}
        t.chmod(0o755)
        comun=t/"comun"
        comun.mkdir()
        l={u:k if k is None else [Casa(t/n/u,**k) for n in "pr"] for u,k in maquinas.items()}
        motor=Motor({u:x[0] for u,x in l.items() if x})
        def antes(a):
            base(a)
            a.crear_persona("vecino","Vecino","","docente",categoria="otra",cifrada="externa$$")
            preparar(a,comun)
            sesiones_de(a,extra)
            extra["vecino"]=a.abrir_sesion(11)
            motor.discos|={x["volumen"] for x in a.todos("SELECT volumen FROM escritorios UNION SELECT volumen FROM plantillas")}
            for d in motor.discos:
                motor.dentro.setdefault(d,b"")
                motor.gib.setdefault(d,20)
            motor.vivos|={x["uuid"] for x in a.todos("SELECT uuid FROM escritorios WHERE estado IN('listo','arrancando')")}
        async with portales(antes,motor) as (a,original,datos,sesiones):
            sesiones.update(extra)
            (datos/"agentes").mkdir()
            for u,x in l.items():
                if x:
                    x[1].atender(datos/"agentes"/u)
            p=Dos(cliente,a,original,datos,sesiones,l,comun)
            async def python():
                while True:
                    if not p.quieto:
                        a.practicas.despachar()
                    await asyncio.sleep(.2)
            tic=asyncio.create_task(python())
            try:
                async with p.arrancado():
                    yield p
            finally:
                tic.cancel()
            if al_final:
                p.comparar()


# Quién puede qué
SECRETO=crit(3,"orden",2,orden="echo SECRETO-ORDEN",salida="x",oculto=True,texto="SECRETO")
TRES=[crit(1,"grupo",6,grupo="root",pista="Mira addgroup"),crit(2,"grupo",2.25,grupo="noexiste99",pista="PISTA"),SECRETO]
RESULTADOS=[dict(id="crit0001",pasa=True,dice="Existe.",salida="root:x:0:",ms=3),dict(id="crit0002",pasa=False,dice="No existe.",salida="",ms=3),dict(id="crit0003",pasa=None,dice="Nada",salida="<b>SALIDA</b>",ms=3)]


def hechos(a,comun=None):
    practica(a,"pdoc",3,TRES)
    practica(a,"padm",1,TRES[:2],plantilla=None)
    practica(a,"pvec",11,TRES)
    practica(a,"psin",None,TRES)
    practica(a,"pvacia",3,[])
    practica(a,"prev",3,TRES,revisar=1)
    for i,(p,d,z,autor) in {"rdoc":("pdoc","d1","z1",3),"rcodo":("pdoc","d1","z2",7),"radm":("padm","d2","z3",1),"rvec":("pvec","d4","z4",11),"rnada":("pdoc","fuera","z9",3),"rciego":("pdoc","d1","z1",3)}.items():
        reparto(a,i,p,d,z,autor,ver=i!="rciego")
    for i,dueno in (("a4",4),("a6",6),("a8",8)):
        poner(a,i,dueno,estado="apagado" if i=="a8" else "listo")
    poner(a,"b4",4,pieza="z2")
    poner(a,"c4",4,despliegue="d2",pieza="z3")
    poner(a,"suyo",3,despliegue=None,pieza=None)
    for r,q,estado,nota,publicado in (("rdoc",4,"hecha",7.75,None),("rdoc",6,"hecha",None,None),("rcodo",4,"error",3,dict(nota=3.0,comentario="Bien\nhecho",criterios=[],otros=None,cuando=5.5)),("rnada",4,"hecha",9,dict(nota=9,comentario="",criterios=[],otros=None,cuando=5)),("rnada",9,"",None,None),("rciego",4,"hecha",5,None)):
        a.hacer("INSERT INTO practica_alumnos(reparto,persona,nombre,usuario,grupo,escritorio,estado,cuando,resultados,nota,comentario,aprobada,publicado,propia,intentos) SELECT ?,id,nombre,usuario,grupo,'a4',?,50.5,?,?,?,?,?,?,2 FROM personas WHERE id=?",
                r,estado,json.dumps(RESULTADOS),nota,"=1+1\nmal" if nota else "",60.5 if nota else None,publicado and json.dumps(publicado),json.dumps(dict(cuando=7.5,pasa=dict(crit0001=True,crit0002=False))) if q==4 else None,q)
    for i,p,r,q,datos in (("sp","pdoc",None,None,dict(criterios=[TRES[0]])),("sr",None,"rdoc",4,dict(comentario="Repasa",nota=6)),("sv","pvec",None,None,dict(criterios=[TRES[0]]))):
        a.hacer("INSERT INTO practica_propuestas VALUES(?,?,?,?,'Agente','docente','Falta',?,9)",i,p,r,q,json.dumps(datos))
    for k in ("lectura","asistente","todo"):
        for i,rol in ((3,"docente"),(1,"admin")):
            f=f"pup_prueba_{rol}_{k}"
            a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,permiso) VALUES(?,?,?,?,1,?,?)",hashlib.sha256(("api:"+f).encode()).hexdigest(),k,f[-4:],i,time.time()+9999,k)


async def quien(cliente):
    async with dos(cliente,hechos) as p:
        pracs,reps,props=("pdoc","padm","pvec","psin","pvacia","prev","nada","%00","Pdoc"),("rdoc","rcodo","radm","rvec","rnada","rciego","nada"),("sp","sr","sv","nada")
        for rol in (*ROLES,None):
            lee=lambda ruta: p.pide(rol,"GET",ruta)
            for r in ("practicas","practicas/tipos","repartos/mios",*(f"practicas/{i}{s}" for i in pracs for s in ("","/exportar","/prueba")),*(f"repartos/{i}{s}" for i in reps for s in ("","/personas/4","/personas/6","/personas/999"))):
                if r.endswith("/exportar"):
                    await archivo(p,rol,r)
                else:
                    await lee(r)
        for r in ("repartos/rdoc/personas/x","repartos/rdoc/personas/1234567890123","repartos/rdoc/personas/-4"):
            x=[(await p.crudo(i,"docente","GET",r))[0] for i in (0,1)]
            assert x==[404,501],(r,x)           # en Rust, una ruta que no existe es una que aún no se atiende
        # Lo que cambia: a quien no puede, lo mismo que en Python y sin tocar nada
        for rol in ("alumno","vecino","codo","gestor",None):
            for i in ("pvec","padm","nada") if rol in ("gestor","vecino") else ("pdoc","padm","pvec"):
                if (rol,i)==("vecino","pvec"):
                    continue
                for s,d in (("",dict(titulo="X",criterios=TRES)),("/duplicar",{}),("/revisada",{}),("/probar",dict(escritorio="suyo")),("/repartir",dict(despliegue="d1")),("/propuestas",dict(de="Yo",criterios=TRES))):
                    await p.pide(rol,"POST",f"practicas/{i}{s}",d)
                await p.pide(rol,"DELETE",f"practicas/{i}")
        for rol in ("alumno","vecino","ajena",None):
            for i in ("rdoc","radm","nada"):
                for s in ("corregir","parar","opciones","actualizar","propuestas","aprobar","publicar","retirar"):
                    x=await p.pide(rol,"POST",f"repartos/{i}/{s}",dict(personas=[4],persona=4,nota=5,comentario="x",de="Yo"))
                    assert "error" in x
                await p.pide(rol,"DELETE",f"repartos/{i}")
            for i in props:
                for s in ("aceptar","descartar"):
                    if (rol,i)!=("vecino","sv"):
                        assert "error" in await p.pide(rol,"POST",f"propuestas/{i}/{s}")
        # El alumnado no ve lo que no debe
        for rol in ("alumno","libre","suelto"):
            s=json.dumps(await p.pide(rol,"GET","repartos/mios"),ensure_ascii=False)
            for x in ("SECRETO","SALIDA","Mira addgroup","comprobacion","addgroup","7.75","Repasa"):
                assert x not in s,(rol,x,s)
        mios={x["id"]: x for x in await p.pide("alumno","GET","repartos/mios")}
        assert set(mios)=={"rdoc","rcodo","rnada","rciego"} and [c.get("pista") for c in mios["rdoc"]["criterios"]]==[None,"PISTA"] and mios["rciego"]["criterios"]==[] and mios["rnada"]["publicado"]["nota"]==9,mios
        # Viendo el portal como otra persona no se comprueba
        ficha=[json.loads((await p.crudo(i,"admin","POST","personas/4/ver-como",{}))[2]) for i in (0,1)]
        assert ficha[0].keys()==ficha[1].keys(),ficha


async def archivo(p,rol,ruta,llave=None):
    """Descargas: los mismos bytes, menos la hora de la corrección. El orden de las claves de lo exportado no cuenta."""
    l=[]
    for i in (0,1):
        s,c,x=await p.crudo(i,rol,"GET",ruta,llave=llave)
        if s==200 and ruta.endswith("exportar"):
            t=x.decode()
            x=json.loads(t)
            assert t.startswith('{\n  "') and "\\u" not in t,t[:200]
        elif s==200:
            x=x.decode("utf-8-sig") and re.sub(rb"\d\d/\d\d/\d{4} \d\d:\d\d",b"HORA",x)
        else:
            x=json.loads(x)
        l.append((s,c,x))
    assert l[0]==l[1],(rol,ruta,l)
    return l[0]


# El editor
RAROS=[None,{},7,"x",dict(texto="x",puntos=1),dict(texto="x",puntos=1,comprobacion=[]),dict(texto="x",puntos=1,comprobacion=dict(tipo=5)),
       crit(9,"nada"),crit(9,"archivo",ruta="relativa"),crit(9,"archivo",ruta="/a\x07b"),crit(9,"archivo"),crit(9,"archivo",ruta="~/ñandú/"+"a"*400),crit(9,"archivo",ruta=7),crit(9,"archivo",ruta="/a",contiene="b\nc"),
       crit(9,"paquete",paquete="a; id"),crit(9,"paquete",paquete="-W"),crit(9,"paquete",paquete="a\n"),crit(9,"servicio",servicio="--now"),crit(9,"servicio",servicio="x",arranque=1),crit(9,"servicio",servicio="x",arranque=True),
       *(crit(9,"puerto",puerto=x) for x in (0,True,"80",80.0,65536,-1,None,10**30)),crit(9,"puerto",puerto=1,protocolo="sctp"),crit(9,"puerto",puerto=1,protocolo=None),
       crit(9,"web",puerto=80,camino="sin"),crit(9,"web",puerto=80,camino="/a b"),crit(9,"web",puerto=80,camino="/\u00f1"),crit(9,"web",puerto=80,sitio="a\r\nX: y"),crit(9,"web",puerto=80,sitio=None,camino=None,contiene=None),
       crit(9,"usuario",usuario="a b"),crit(9,"usuario",usuario="a",grupo="-x"),crit(9,"permisos",ruta="/a"),crit(9,"permisos",ruta="/a",modo="999"),crit(9,"permisos",ruta="/a",modo="0750"),crit(9,"permisos",ruta="/a",modo=750),
       crit(9,"orden",orden=""),crit(9,"orden",orden="a\0b"),crit(9,"orden",orden="a",como="otro"),*(crit(9,"orden",orden="a",codigo=x) for x in (256,-1,"0",None,"",True,1.5)),crit(9,"orden",orden="a"*4001),crit(9,"orden",orden=" a\r\nb\tc "),
       crit(9,"orden",orden="a",salida="x"*3000),crit(9,"orden",orden="a",compara="igual",salida=" a  b "),crit(9,"orden",orden="a",compara="otra"),
       *(crit(9,"grupo",x,grupo="a") for x in (0,-1,101,100,0.001,0.005,0.015,2.675,1.005,"1",True,None,1e300)),*(crit(9,"grupo",grupo="a",tiempo=x) for x in (0,61,60,1.0,"5",True,None)),
       *(crit(9,"grupo",grupo="a",texto=x) for x in ("",None,7,"  dos  \n palabras ","x"*201,"ñ"*200,"a\u200bb","a\u202eb")),*(crit(9,"grupo",grupo="a",pista=x) for x in (None,"",0,7,"x"*301,[])),*(crit(9,"grupo",grupo="a",oculto=x) for x in (1,"si",True)),
       {**crit(9,"grupo",grupo="a"),"de_mas":1}]


async def editor(cliente):
    def antes(a,comun):
        hechos(a)
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,activa) VALUES('otra','Otra','vdi-otra','lista',5,11,1),('mala','Mala','vdi-mala','creando',5,3,1)")
    async with dos(cliente,antes) as p:
        nueva=lambda d,estado=201: p.nace("practicas","docente","practicas",d,estado)
        # Cada criterio raro se mira al cambiar una que ya existe: así no hay clave que igualar
        for n,x in enumerate(RAROS):
            await p.pide("docente","POST","practicas/pvacia",dict(titulo=f"T {n}",criterios=[x]))
            await p.pide("docente","GET","practicas/pvacia")
        for l in ("x",{},None,0,"",[crit(n,"grupo",grupo="a") for n in range(31)],[crit(n,"grupo",grupo="a") for n in range(30)],[crit(n,"grupo",grupo="a",tiempo=60) for n in range(6)],[crit(n,"grupo",grupo="a",tiempo=60) for n in range(5)],
                  [crit(n,"orden",orden="ñ"*4000) for n in range(6)]):
            await p.pide("docente","POST","practicas/pvacia",dict(titulo="Lista",criterios=l))
            await p.pide("docente","GET","practicas/pvacia")
        for k,l in dict(titulo=("",None,7,"x"*60,"x"*61," a \n b ","\u202e"),enunciado=(None,"",7,[],"x"*20000,"x"*20001,"a\r\nb\t\n\n\n c \n","a\x07b","a\u200bb"),plantilla=(None,"","base","otra","mala","nada",7,[],{}),cambiado=(None,1234.5,5,"5",True,1e300)).items():
            for x in l:
                await p.pide("docente","POST","practicas/pvacia",{**dict(titulo="Vale",criterios=TRES),k:x})
                await p.pide("docente","GET","practicas/pvacia")
        for x in ([],"x",7,None):
            await p.pide("docente","POST","practicas",x if x is not None else {})
        # Sin clave o repetida se pone una nueva
        repe=dict(titulo="Claves",criterios=[dict(crit(1,"grupo",grupo="a"),id=x) for x in ("abcdefgh","abcdefgh","ABCDEFGH","corta",None,7,"abcdefg\n")])
        await p.pide("docente","POST","practicas/pvacia",repe,200)
        l=[json.loads((await p.crudo(i,"docente","GET","practicas/pvacia"))[2])["criterios"] for i in (0,1)]
        assert all(x[0]["id"]=="abcdefgh" and len({y["id"] for y in x})==7 and all(re.fullmatch("[a-z0-9]{8}",y["id"]) for y in x) for x in l),l
        await p.ids_iguales("pvacia")
        # Crear, copiar, exportar e importar
        i,_=await nueva(dict(titulo="Con órdenes ¿/? «x»",enunciado="Haz",plantilla="base",criterios=TRES))
        s,c,d=await archivo(p,"docente",f"practicas/{i}/exportar")
        assert s==200 and [set(x) for x in d["criterios"]]==[{"texto","puntos","oculto","pista","tiempo","comprobacion"}]*3,d
        copia,_=await p.nace("practicas","docente",f"practicas/{i}/duplicar",{})
        assert (await p.pide("docente","GET","practicas/"+copia))["titulo"].endswith(" (copia)")
        n,x=await p.nace("practicas","docente","practicas/importar",d)
        await p.ids_iguales(n)
        assert x["aviso"]=="" and (await p.pide("docente","GET","practicas/"+n))["revisar"]==1
        for camino in ("repartir",):
            await p.pide("docente","POST",f"practicas/{n}/{camino}",dict(despliegue="d1"),409)
        otra,_=await p.nace("practicas","docente",f"practicas/{n}/duplicar",{})
        assert (await p.pide("docente","GET","practicas/"+otra))["revisar"]==1
        await p.pide("docente","POST",f"practicas/{n}/revisada",{},200)
        assert (await p.pide("docente","GET","practicas/"+n))["revisar"]==0
        for plantilla in ("La de otro centro","Otra","Mala","x"*90,None,7):
            n,x=await p.nace("practicas","docente","practicas/importar",{**d,"plantilla":plantilla,"criterios":d["criterios"][:1]})
            await p.ids_iguales(n)
            assert (await p.pide("docente","GET","practicas/"+n))["revisar"]==0
        for mal in (dict(formato="x"),dict(version=2),dict(version="1"),dict(version=True),dict(version=1.0),dict(version=0),dict(version=None),dict(criterios=[{"texto":"x"}]),dict(titulo=7),dict(enunciado="x"*30000)):
            await p.pide("docente","POST","practicas/importar",{**d,**mal},400)
        # Dos personas a la vez
        await p.pide("docente","POST",f"practicas/{i}",lambda k: dict(titulo="Vale",criterios=TRES,cambiado=p.ultimas[k].get("cambiado",1)),409)
        await p.pide("docente","GET",f"practicas/{i}")
        await p.pide("docente","POST",f"practicas/{i}",lambda k: dict(titulo="Vale",criterios=TRES,cambiado=p.ultimas[k]["cambiado"]),200)
        # Propuestas
        for d in ({},dict(de="A"),dict(de="A",criterios=[]),dict(de="A",criterios=[RAROS[7]]),dict(de="",criterios=TRES),dict(de="x"*41,criterios=TRES),dict(de="A",motivo="x"*1001,criterios=TRES),dict(de="A",motivo=7,criterios=TRES)):
            await p.pide("docente","POST",f"practicas/{i}/propuestas",d,400)
        for persona,mas in ((4,{}),(4,dict(comentario="")),(4,dict(comentario="x",nota=11)),(4,dict(comentario="x",nota="5")),(4,dict(comentario="x",nota=True)),(4,dict(comentario="x"*2001)),(999,dict(comentario="x")),("4",dict(comentario="x")),(True,dict(comentario="x")),(None,dict(comentario="x"))):
            await p.pide("docente","POST","repartos/rdoc/propuestas",dict(de="A",persona=persona,**mas))
        s,_=await p.nace("practica_propuestas","docente",f"practicas/{i}/propuestas",dict(de=" Agente ",motivo="Falta\nuno",criterios=[crit(7,"orden",orden="id")]))
        r,_=await p.nace("practica_propuestas","codo","repartos/rdoc/propuestas",dict(de="Agente",persona=6,comentario="Repasa\n\nel segundo",nota=6.255))
        await p.pide("docente","GET","practicas/"+i)
        await p.pide("docente","GET","repartos/rdoc/personas/6")
        await p.pide("docente","POST",f"propuestas/{r}/aceptar",{},409)
        await p.pide("codo","POST",f"propuestas/{r}/descartar",{},200)
        await p.pide("codo","POST",f"propuestas/{s}/aceptar",{},404)
        await p.pide("docente","POST",f"propuestas/{s}/aceptar",{},200)
        await p.ids_iguales(i)
        assert len((await p.pide("docente","GET","practicas/"+i))["criterios"])==4
        for _ in range(20):
            await p.nace("practica_propuestas","docente",f"practicas/{i}/propuestas",dict(de="A",criterios=TRES[:1]))
        await p.pide("docente","POST",f"practicas/{i}/propuestas",dict(de="A",criterios=TRES[:1]),409)
        await p.pide("docente","GET","practicas")
        await p.pide("docente","DELETE","practicas/"+i,estado=200)
        await p.pide("docente","DELETE","practicas/"+i,estado=404)
        await p.pide("docente","DELETE","practicas/pdoc",estado=200)       # lo repartido se queda
        await p.pide("docente","GET","repartos/rdoc",estado=200)
        await p.pide("docente","POST","repartos/rdoc/actualizar",{},404)


async def con_llave(cliente):
    """Con una clave de API se propone; decidir es cosa de una persona."""
    async with dos(cliente,hechos) as p:
        for rol in ("docente","admin"):
            for k in ("lectura","asistente","todo"):
                llave=f"pup_prueba_{rol}_{k}"
                for r in ("practicas","practicas/tipos","practicas/pdoc","practicas/pvec","practicas/pdoc/prueba","repartos/rdoc","repartos/rdoc/personas/4","repartos/mios"):
                    await p.pide(None,"GET",r,llave=llave)
                for r in ("practicas/pdoc/exportar","repartos/rdoc/notas.csv"):
                    await archivo(p,None,r,llave)
                for r,d in (("propuestas/sp/aceptar",{}),("repartos/rdoc/aprobar",dict(persona=4,nota=9)),("repartos/rdoc/publicar",dict(personas=[4])),("repartos/rdoc/retirar",dict(personas=[4])),("practicas/prev/revisada",{})):
                    await p.pide(None,"POST",r,d,403,llave)
                if k!="todo":
                    await p.pide(None,"POST","practicas",dict(titulo="x"),403,llave)
        llave="pup_prueba_docente_todo"
        i,_=await p.nace("practicas",None,"practicas",dict(titulo="De un agente",plantilla="base",criterios=TRES),llave=llave)
        assert (await p.pide("docente","GET","practicas/"+i))["revisar"]==1
        await p.pide(None,"POST",f"practicas/{i}/repartir",dict(despliegue="d1"),409,llave)
        # Sin órdenes nuevas no hay nada que revisar; con una nueva, sí
        await p.pide(None,"POST","practicas/pdoc",dict(titulo="Igual",criterios=TRES[::-1]),200,llave)
        assert (await p.pide("docente","GET","practicas/pdoc"))["revisar"]==0
        await p.pide(None,"POST","practicas/pdoc",dict(titulo="Otra",criterios=[*TRES,crit(8,"orden",orden="id")]),200,llave)
        assert (await p.pide("docente","GET","practicas/pdoc"))["revisar"]==1
        await p.nace("practica_propuestas",None,"practicas/pdoc/propuestas",dict(de="Agente",criterios=TRES[:1]),llave=llave)
        await p.pide(None,"POST","propuestas/sr/descartar",{},200,llave)
        await p.pide(None,"POST","repartos/rdoc/opciones",dict(ver_criterios=False,comprobar=True,por_minuto=1),200,llave)
        await p.pide(None,"DELETE","repartos/rdoc",None,200,llave)


# Corregir
class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        t=("Tienda " if self.headers["Host"]=="tienda.local" else "Otra ")+self.path
        self.send_response(404 if self.path=="/no" else 200)
        self.send_header("X-Pista","solo en la cabecera")
        self.end_headers()
        self.wfile.write(t.encode())
    def log_message(self,*_): pass
    def version_string(self): return "x"
    def date_time_string(self,timestamp=None): return "hoy"


def servir():
    s=http.server.ThreadingHTTPServer(("127.0.0.1",PUERTO),Web)
    threading.Thread(target=s.serve_forever,daemon=True).start()
    return s


def variados(d):
    f,g=d/"con espacio; touch x",d/"grande"
    f.write_text("Hola\n  $(id)   mundo\n")
    f.chmod(0o640)
    g.write_bytes(b"a"*comprobaciones.LEIDO*2+b"fin")
    # Quien ejecuta las pruebas no tiene por qué ser root.
    quien,suyo=pwd.getpwuid(f.stat().st_uid).pw_name,grp.getgrgid(f.stat().st_gid).gr_name
    (d/"raro").write_bytes(b"\x1b[31mrojo\x1b[0m \x07\x00 \xff\xfe \xe2\x80\xae<img src=x>\r\n"+b"linea\n"*500)
    casos=[("archivo",dict(ruta=str(f))),("archivo",dict(ruta=str(f),contiene="hola")),("archivo",dict(ruta=str(f),contiene="$(id) mundo")),("archivo",dict(ruta=str(d/"nada"))),("archivo",dict(ruta=str(d),contiene="x")),("archivo",dict(ruta=str(g),contiene="fin")),("archivo",dict(ruta=str(d/"raro"),contiene="rojo")),("archivo",dict(ruta="~/nada")),
           ("permisos",dict(ruta=str(f),modo="0640",dueno=quien,grupo=suyo)),("permisos",dict(ruta=str(f),modo="600",dueno="nadie")),("permisos",dict(ruta=str(d/"no"),modo="640")),
           ("usuario",dict(usuario="root",grupo="root")),("usuario",dict(usuario="root",grupo="ventas")),("usuario",dict(usuario="noexiste99")),("grupo",dict(grupo="root")),("grupo",dict(grupo="noexiste99")),("paquete",dict(paquete="bash")),("paquete",dict(paquete="noexiste99")),("servicio",dict(servicio="noexiste99",arranque=True)),
           ("puerto",dict(puerto=PUERTO)),("puerto",dict(puerto=1,protocolo="udp")),("web",dict(puerto=PUERTO,contiene="Otra /")),("web",dict(puerto=PUERTO,sitio="tienda.local",contiene="Tienda")),("web",dict(puerto=PUERTO,contiene="solo en la cabecera")),("web",dict(puerto=PUERTO,camino="/no")),("web",dict(puerto=1))]
    ordenes=[dict(orden="echo uno; echo dos >&2; exit 3",codigo=3,salida="uno dos"),dict(orden="false"),dict(orden="echo a b",codigo=None,salida="a",compara="igual"),dict(orden="echo 'a   b'",salida="a b",compara="igual"),dict(orden="[[ a == a ]] && exit 124",codigo=124),dict(orden="kill -9 $$"),dict(orden="id",como="persona"),dict(orden="pwd; echo $HOME $USER",salida="/root")]
    todos=[(t,x,{}) for t,x in casos]+[("orden",x,{}) for x in ordenes]
    return [crit(n,t,1+n%3,oculto=n%5==4,**x,**m) for n,(t,x,m) in enumerate(todos)]


LENTOS=[crit(1,"orden",orden="echo empieza; while :; do sleep 0.1; done",tiempo=1),crit(2,"grupo",grupo="root"),crit(3,"orden",orden="yes",codigo=None,tiempo=1),crit(4,"orden",orden="(sleep 30) & echo ya",salida="ya",tiempo=9)]


async def tipos(cliente):
    """Todas las comprobaciones, con los guiones de verdad y las mismas órdenes al agente."""
    def antes(a,comun):
        l=variados(comun)
        practica(a,"uno",3,l[:18])
        practica(a,"dos",3,l[18:])
        practica(a,"lentos",3,LENTOS)
        for i in ("uno","dos","lentos"):
            poner(a,"l"+i,4 if i=="uno" else 6 if i=="dos" else 8,pieza="z-"+i)
            a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES(?,'d1','P','base',1024,1,'aislada',9)","z-"+i)
            reparto(a,"r"+i,i,pieza="z-"+i)
    async with dos(cliente,antes,{"luno":{},"ldos":{},"llentos":{}}) as p:
        for i in ("uno","dos","lentos"):
            assert (await p.pide("docente","POST",f"repartos/r{i}/corregir",{},202))=={"hechos":1,"parados":0}
        for i,q in (("uno",4),("dos",6),("lentos",8)):
            t=await p.calma("r"+i)
            quien=next(x for x in t.values() if x["persona"]==q)
            assert quien["estado"]=="hecha",quien
            x=await p.pide("docente","GET",f"repartos/r{i}/personas/{q}")
            if i=="uno":
                assert [y["pasa"] for y in x["resultados"]]==[True,False,True,False,False,None,True,False,True,False,False,True,False,False,True,False,True,False],x
            if i=="lentos":
                assert [y["pasa"] for y in x["resultados"]]==[None,True,None,True] and "empieza" in x["resultados"][0]["salida"],x
            if i=="dos":
                # Sin ser root no se puede entrar como otra persona: ahí falla la orden en vez de quedarse sin saber.
                persona=None if os.geteuid()==0 else False
                assert [y["pasa"] for y in x["resultados"]][1:]==[True,False,True,True,False,False,False,True,False,False,True,True,False,persona,True],x
        p.ordenes()


async def clase(cliente):
    """Una clase entera: corregir, aprobar, publicar, volver a corregir y lo que ve cada cual."""
    def antes(a,comun):
        (comun/"e").write_text("nada")
        hechos(a)
        practica(a,"p",3,[crit(1,"archivo",6,ruta=str(comun/"si"),pista="Créalo"),crit(2,"archivo",2,ruta=str(comun/"e"),contiene="bien",pista="Escribe bien"),crit(3,"orden",2.5,orden=f"cat {comun}/e",salida="bien",oculto=True)])
        (comun/"si").write_text("")
        reparto(a,"r","p",creado=300)
        a.hacer("DELETE FROM practica_repartos WHERE id IN('rdoc','rciego')")
        poner(a,"a10",10,estado="papelera")
        poner(a,"mio",3,despliegue=None,pieza=None)
    async with dos(cliente,antes,{"a4":{},"a6":{},"a8":{},"mio":{}}) as p:
        for d in (dict(personas=[]),dict(personas="x"),dict(personas=[True]),dict(personas=[1]*501),dict(personas=["4"]),dict(personas=[4.0])):
            await p.pide("docente","POST","repartos/r/corregir",d,400)
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[999]),202)
        x=await p.pide("codo","POST","repartos/r/corregir",{},202)
        assert x=={"hechos":2,"parados":1},x
        t=await p.calma("r")
        assert [(t[u]["estado"],t[u]["propuesta"]) for u in ("alumno","libre","suelto")]==[("hecha",5.71),("hecha",5.71),("apagado",None)],t
        await p.pide("docente","GET","repartos/r/personas/4")
        await p.pide("docente","POST","repartos/r/publicar",dict(personas=[4,6]),409)
        for d in (dict(persona=4,nota=11),dict(persona=4,nota=-1),dict(persona=4,nota=True),dict(persona=4,nota="5"),dict(persona=4),dict(persona=4,nota=5,comentario="x"*2001),dict(persona=4,nota=5,comentario=7),dict(persona=3,nota=5),dict(persona="4",nota=5),dict(persona=True,nota=5),dict(persona=4,nota=5,cuando=1),dict(persona=4,nota=5,cuando=None)):
            assert "error" in await p.pide("docente","POST","repartos/r/aprobar",d)
        await p.pide("docente","GET","repartos/r/personas/4")
        await p.pide("docente","POST","repartos/r/aprobar",lambda i: dict(persona=4,nota=6.255,comentario="Te falta\nel segundo",cuando=p.ultimas[i]["cuando"]),200)
        await p.pide("docente","POST","repartos/r/aprobar",dict(persona=8,nota=0),200)
        await p.pide("docente","POST","repartos/r/aprobar",dict(persona=10,nota=10,comentario="=1+1"),200)
        assert "publicado" not in next(x for x in await p.pide("alumno","GET","repartos/mios") if x["id"]=="r")
        assert (await p.pide("docente","POST","repartos/r/publicar",dict(personas=[4,6,8]),200))=={"hechos":2}
        x=next(x for x in await p.pide("alumno","GET","repartos/mios") if x["id"]=="r")
        assert [c["pasa"] for c in x["publicado"]["criterios"]]==[True,False] and x["publicado"]["otros"]=={"puntos":0,"maximo":2.5},x
        s,c,x=await archivo(p,"docente","repartos/r/notas.csv")
        assert s==200 and "Te falta el segundo" in x.decode("utf-8-sig"),x
        for i in ("rcodo","rnada","radm"):
            await archivo(p,"docente",f"repartos/{i}/notas.csv")
        # Cambiarla después no se ve hasta volver a publicar
        await p.pide("docente","POST","repartos/r/aprobar",dict(persona=4,nota=3),200)
        assert (await p.calma("r"))["alumno"]["sin_publicar"]
        await p.pide("alumno","GET","repartos/mios")
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[4]),202)
        assert (await p.calma("r"))["alumno"]["aprobada"]                       # ha salido lo mismo
        (p.comun/"e").write_text("muy bien")
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[4]),202)
        t=await p.calma("r")
        assert (t["alumno"]["aprobada"],t["alumno"]["propuesta"],t["alumno"]["publicada"])==(None,10,True),t
        assert (await p.pide("docente","POST","repartos/r/retirar",dict(personas=[4,6,6,999]),200))=={"hechos":1}
        assert (await p.pide("docente","POST","repartos/r/retirar",dict(personas=[4]),200))=={"hechos":0}
        # El alumnado comprueba lo suyo: solo lo que ve, y con tope por minuto
        antes=[len(x.pedido) for x in p.maquinas["a4"]]
        await p.pide("alumno","POST","repartos/r/comprobar",{},202)
        x=await p.quieta_propia("alumno","r")
        assert [c["pasa"] for c in x["criterios"]]==[True,True],x
        # Se mira también lo que va por la entrada, y que así se vería si estuviera
        dicho=lambda m,n: b"".join(base64.b64decode(m.igualada(o)["arguments"].get("input-data","")) for o in m.pedido[n:])
        suya=f"cat {p.comun}/e".encode()
        assert all(suya in dicho(m,0) and suya not in dicho(m,n) for m,n in zip(p.maquinas["a4"],antes))
        (p.comun/"e").write_text("mal")
        for _ in range(2):
            await p.pide("alumno","POST","repartos/r/comprobar",{},202)
            x=await p.quieta_propia("alumno","r")
        assert x["criterios"][1]["pista"]=="Escribe bien",x
        await p.pide("alumno","POST","repartos/r/comprobar",{},429)
        await p.pide("libre","POST","repartos/r/comprobar",{},202)
        await p.quieta_propia("libre","r")
        await p.pide("suelto","POST","repartos/r/comprobar",{},409)
        await p.pide("examinada","POST","repartos/r/comprobar",{},404)
        await p.pide("ajena","POST","repartos/r/comprobar",{},404)
        await p.pide("docente","POST","repartos/r/comprobar",{},404)
        for d in (dict(por_minuto=0),dict(por_minuto=11),dict(por_minuto=True),dict(por_minuto="3"),dict(por_minuto=None)):
            await p.pide("docente","POST","repartos/r/opciones",d,400)
        for d,cod in ((dict(comprobar=False),403),(dict(ver_criterios=False,comprobar=True),403)):
            await p.pide("docente","POST","repartos/r/opciones",d,200)
            await p.pide("libre","POST","repartos/r/comprobar",{},cod)
            await p.pide("libre","GET","repartos/mios")
        # Apagados: se inician por turnos y se vuelven a parar
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[8],encender=True),202)
        t=await p.calma("r")
        assert t["suelto"]["estado"]=="hecha",t
        await p.parados("a8")
        # Llevar al reparto lo que ahora tiene la práctica
        await p.pide("docente","POST","repartos/rcodo/actualizar",{},200)
        await p.pide("docente","POST","practicas/p",dict(titulo="Nueva",enunciado="Otro",criterios=[crit(1,"archivo",6,ruta=str(p.comun/"si"))]),200)
        assert (await p.pide("docente","GET","repartos/r"))["atrasada"]
        await p.pide("docente","POST","repartos/r/actualizar",{},200)
        assert not (await p.pide("docente","GET","repartos/r"))["atrasada"]
        await p.pide("docente","POST","practicas/p",dict(titulo="Nueva"),200)
        await p.pide("docente","POST","repartos/r/actualizar",{},409)
        await p.pide("docente","POST","repartos/r/parar",{},200)
        # Probarla antes de repartir
        await p.pide("docente","POST","practicas/p/probar",dict(escritorio="mio"),409)
        l=[crit(1,"archivo",ruta=str(p.comun/"si")),crit(2,"grupo",grupo="noexiste99")]
        await p.pide("docente","POST","practicas/p",dict(titulo="Nueva",criterios=l),200)
        for d in (dict(escritorio="a4"),dict(escritorio="nada"),{},dict(escritorio=7),dict(escritorio="mio",pasada="x"),dict(escritorio="mio",pasada=None),dict(escritorio="mio",pasada=[])):
            assert "error" in await p.pide("docente","POST","practicas/p/probar",d)
        for pasada in ("vacia","resuelta"):
            await p.pide("docente","POST","practicas/p/probar",dict(escritorio="mio",pasada=pasada),202)
            x=await p.prueba("p")
            assert x["estado"]=="hecha" and x["propuesta"]==5,x
        l[1]["comprobacion"]["grupo"]="root"
        await p.pide("docente","POST","practicas/p",dict(titulo="Nueva",criterios=l),200)
        x=await p.pide("docente","GET","practicas/p")
        assert {k: len(v["criterios"]) for k,v in x["pasadas"].items()}=={"vacia":1,"resuelta":1},x
        # Repartida otra vez donde ya estaba, o donde no toca
        for d in (dict(despliegue="d1"),dict(despliegue="d1",pieza="z3"),dict(despliegue="d1",pieza=7),dict(despliegue="d2"),dict(despliegue="d3"),dict(despliegue="nada"),dict(despliegue=7),dict(despliegue="d1",pieza="z2",por_minuto=0),{}):
            assert "error" in await p.pide("docente","POST","practicas/p/repartir",d),d
        n,x=await p.nace("practica_repartos","docente","practicas/p/repartir",dict(despliegue="d1",pieza="z2",comprobar=True,por_minuto=10))
        assert x=={"hechos":0,"fallos":[]},x
        await p.pide("docente","GET","repartos/"+n)
        await p.pide("docente","GET","practicas")
        await p.pide("docente","DELETE","repartos/r",estado=200)
        await p.pide("docente","DELETE","repartos/r",estado=404)
        p.ordenes()


async def turnos(cliente):
    """Más gente que turnos, todos parados: se inician de cuatro en cuatro y se quedan como estaban."""
    quienes=[f"t{n}" for n in range(9)]
    def antes(a,comun):
        practica(a,"p",3,[crit(1,"grupo",grupo="root"),crit(2,"orden",orden="sleep .3; echo a",salida="a")])
        reparto(a,"r","p")
        for u in quienes:
            i=a.crear_persona(u,"T "+u,"A","alumno",cifrada="externa$$")[0]
            poner(a,u,i,estado="apagado")
    async with dos(cliente,antes,{u:{} for u in quienes}) as p:
        x=await p.pide("docente","POST","repartos/r/corregir",dict(encender=True),202)
        assert x["hechos"]==9,x
        visto=0
        while True:
            s,_,x=await p.crudo(1,"docente","GET","repartos/r")
            l=[q["estado"] for q in json.loads(x)["personas"]]
            visto=max(visto,sum(e in ("encendiendo","corrigiendo") for e in l))
            if not set(l)&EN_MARCHA:
                break
            await asyncio.sleep(.02)
        assert 1<=visto<=4,visto
        t=await p.calma("r")
        assert all(t[u]["estado"]=="hecha" and t[u]["propuesta"]==10 for u in quienes),t
        await p.parados(*quienes)
        # Parar lo que no ha empezado
        for i in (0,1):
            assert (await p.crudo(i,"docente","POST","repartos/r/corregir",dict(encender=True)))[0]==202
            await asyncio.sleep(.2)          # Python deja encendido el que se para mientras aún se está pidiendo que arranque
            assert (await p.crudo(i,"docente","POST","repartos/r/parar",{}))[0]==200
        t=await p.calma("r")
        assert all(t[u]["estado"]=="hecha" for u in quienes),t
        await p.parados(*quienes)
        for u in quienes:           # cuántas dio tiempo a hacer depende de cada portal
            assert all(1<=sum(o["execute"]=="guest-exec" for o in m.pedido)<=4 for m in p.maquinas[u]),u
            assert all("input-data" in o["arguments"] for o in p.maquinas[u][1].pedido if o["execute"]=="guest-exec"),u
    # el registro lleva el mismo número en los dos y se ha comparado al salir


async def caida(cliente):
    """Al volver se retoma lo que quedó a medias, y lo que ya no tiene escritorio se dice."""
    def antes(a,comun):
        practica(a,"p",3,[crit(1,"grupo",grupo="root")])
        reparto(a,"r","p")
        for i,q in (("a4",4),("a6",6),("a8",8),("a10",10)):
            poner(a,i,q,estado="apagado" if i=="a8" else "listo")
    fila=lambda q,e,estado,encendido=0: ("INSERT OR REPLACE INTO practica_alumnos(reparto,persona,nombre,usuario,grupo,escritorio,estado,encendido) VALUES('r',?,'N','u'||?,'A',?,?,?)",q,q,e,estado,encendido)
    async with dos(cliente,antes,{"a4":{},"a6":{},"a8":{},"a10":{}}) as p:
        await p.ambos(fila(4,"a4","corrigiendo"),fila(6,"nada","espera"),fila(8,"a8","encendiendo",1),fila(10,"a4","corrigiendo"))
        t={x["persona"]: x for x in (await p.calma("r")).values()}
        assert [t[q]["estado"] for q in (4,6,8,10)]==["hecha","error","error","error"],t
        assert t[6]["aviso"]=="Su escritorio ya no está." and t[8]["aviso"]=="Su escritorio no ha arrancado.",t
        await p.ambos(fila(4,"a4","corrigiendo",1),fila(8,"a8","espera",0),fila(6,"a6","encender"),fila(10,"a10","encendiendo"))
        t={x["persona"]: x for x in (await p.calma("r")).values()}
        assert [t[q]["estado"] for q in (4,6,8,10)]==["hecha","hecha","apagado","hecha"],t
        await p.parados("a4","a8")
        p.ordenes()


async def despliegue(cliente):
    """Repartirla creando los escritorios. Claves y volúmenes son al azar en cada lado."""
    async with dos(cliente,hechos) as p:
        d=dict(para=[dict(con="grupo",valor="general/A")],ram=1024,cpu=1,red="aislada",encender=False,comprobar=True)
        for mal in (dict(para=[]),dict(para=None),dict(ram=1),dict(cpu="x"),dict(red="nada"),dict(por_minuto=99)):
            assert "error" in await p.pide("docente","POST","practicas/pdoc/repartir",{**d,**mal}),mal
        await p.pide("docente","POST","practicas/pvacia/repartir",d,409)
        await p.pide("docente","POST","practicas/prev/repartir",d,409)
        await p.pide("admin","POST","practicas/padm/repartir",d,409)
        x=[json.loads((await p.crudo(i,"docente","POST","practicas/pdoc/repartir",d))[2]) for i in (0,1)]
        assert {**x[0],"id":0}=={**x[1],"id":0} and x[0]["hechos"]>1,x
        p.renombra("practica_repartos",x[0]["id"],x[1]["id"])
        r=x[1]["id"]
        l=[json.loads((await p.crudo(i,"docente","GET","repartos/"+r))[2]) for i in (0,1)]
        p.renombra("despliegues",l[0]["despliegue"],l[1]["despliegue"])
        for i,y in enumerate(l):
            y.pop("despliegue")
            for q in y["personas"]:
                assert q.pop("escritorio")
        assert llano(l[0])==llano(l[1]),l
        s,_,x=await p.crudo(1,"admin","GET","estado")
        # La pieza no se enseña en ninguna respuesta: se iguala con la base de Rust parada
        await p.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(p.datos/"portal.db")) as db:
            nueva,=db.execute("SELECT pieza FROM practica_repartos WHERE id=?",(r,)).fetchone()
        p.renombra("despliegue_piezas",p.a.uno("SELECT pieza FROM practica_repartos WHERE id=?",r)["pieza"],nueva)
        p.proceso=rust(p.datos)
        p.base=await p.proceso.__aenter__()


async def rechazo(cliente):
    """Si no se puede anotar no queda nada, ni en la base ni pendiente de comprobar."""
    async with dos(cliente,hechos,{"suyo":{}},al_final=False) as p:
        await p.proceso.__aexit__(None,None,None)
        peticiones=[("docente","POST","practicas",dict(titulo="X",criterios=TRES)),("docente","POST","practicas/pdoc",dict(titulo="X",criterios=TRES)),("docente","DELETE","practicas/pdoc",None),("docente","POST","practicas/pdoc/duplicar",{}),("docente","POST","practicas/prev/revisada",{}),
                    ("docente","POST","practicas/importar",dict(formato="pupitre-practica",version=1,titulo="X",criterios=TRES)),("docente","POST","practicas/pdoc/probar",dict(escritorio="suyo")),("docente","POST","practicas/pvacia",dict(titulo="X")),
                    ("docente","POST","practicas/pdoc/repartir",dict(para=[dict(con="grupo",valor="general/A")],ram=1024,cpu=1,red="aislada")),("docente","POST","repartos/rdoc/corregir",dict(encender=True)),("docente","DELETE","repartos/rdoc",None),("docente","POST","repartos/rdoc/opciones",{}),("docente","POST","repartos/rdoc/actualizar",{}),
                    ("docente","POST","repartos/rdoc/aprobar",dict(persona=4,nota=5)),("docente","POST","repartos/rdoc/publicar",dict(personas=[4])),("docente","POST","repartos/rcodo/retirar",dict(personas=[4])),("docente","POST","propuestas/sp/aceptar",{}),("docente","GET","repartos/rdoc/notas.csv",None)]
        await sin_registro(cliente,p.datos,p.sesiones,("practicas","practica_repartos","practica_alumnos","practica_propuestas","mensajes","despliegues","escritorios"),peticiones)
        assert not p.maquinas["suyo"][1].pedido
        p.proceso=rust(p.datos)
        p.base=await p.proceso.__aenter__()


def ventana(guion,datos):
    """Un Windows que contesta según lo que se le pregunta."""
    dato=json.dumps(datos)
    for x in datos:                             # una orden suelta va otra vez codificada
        if re.fullmatch("[A-Za-z0-9+/=]{100,}",str(x)):
            dato+=base64.b64decode(x).decode("utf-16-le")
    for busca,r in (("web-",(0,b"HTTP/1.1 200 OK\r\n\r\nHola")),("mal-",(1,b"")),("nunca",(3,b"")),("tarde",(124,b"a medias"))):
        if busca in dato or busca in guion:
            return r
    return 0,b"active\nenabled\nok installed"


async def ventanas(cliente):
    l=[crit(1,"archivo",ruta="C:/hay"),crit(2,"archivo",ruta="C:/nunca",contiene="x"),crit(3,"paquete",paquete="mal-1"),crit(4,"servicio",servicio="W32Time",arranque=True),crit(5,"puerto",puerto=80),crit(6,"web",puerto=80,camino='/web-"x"',contiene="Hola"),
       crit(7,"usuario",usuario="ana",grupo="ventas"),crit(8,"grupo",grupo="nunca"),crit(9,"permisos",ruta="C:/x",modo="750"),crit(10,"orden",orden="Get-Date",como="admin"),crit(11,"orden",orden="Get-Date",como="persona"),crit(12,"orden",orden="tarde ñ €",tiempo=2),crit(13,"archivo",ruta="~/ñ",contiene="€")]
    def antes(a,comun):
        practica(a,"p",3,l)
        reparto(a,"r","p")
        poner(a,"w4",4,"win11")
        poner(a,"w6",6,"win11",preparado="")
    async with dos(cliente,antes,{"w4":dict(win=True,responde=ventana),"w6":dict(win=True,responde=ventana)}) as p:
        await p.pide("docente","POST","repartos/r/corregir",{},202)
        t=await p.calma("r")
        assert (t["alumno"]["estado"],t["libre"]["estado"])==("hecha","error") and "CD" in t["libre"]["aviso"],t
        x=await p.pide("docente","GET","repartos/r/personas/4")
        assert len(x["resultados"])==13 and x["resultados"][11]["pasa"] is None,x
        p.ordenes()


# Con prisa: agentes que no contestan o contestan cualquier cosa
def siempre(que,orden="guest-exec-status"):
    return lambda yo,o: (que if isinstance(que,(bytes,dict)) or que in (CALLA,CORTA) else OK(que)) if o["execute"]==orden else None


CASOS={"nulo":siempre([]),"vacio":siempre({}),"nosale":siempre({"exited":False}),"base64":siempre({"exited":True,"exitcode":0,"out-data":"%%%"}),"enorme":siempre({"exited":True,"exitcode":10**30}),"texto":siempre({"exited":True,"exitcode":"x"}),"negativo":siempre({"exited":True,"exitcode":-1}),
       "numero":siempre({"exited":True,"exitcode":0,"out-data":7}),"senal":siempre({"exited":True,"signal":9}),"error":siempre({"error":{"class":"GenericError","desc":"no"}}),"basura":siempre(b"{no"),"sinpid":siempre({},"guest-exec"),"noarranca":siempre({"error":{"class":"GenericError","desc":"no"}},"guest-exec"),
       "corta":siempre(CORTA),"calla":siempre(CALLA,"guest-exec"),"hondo":siempre(b'{"return":'+b"["*5000)}


async def hostiles(cliente):
    def antes(a,comun):
        practica(a,"p",3,[crit(n,"grupo",grupo="root",tiempo=5,oculto=n==4) for n in range(1,5)])
        reparto(a,"r","p")
        for u in (*CASOS,"sinagente"):
            poner(a,u,a.crear_persona("u"+u,"U "+u,"A","alumno",cifrada="externa$$")[0])
    maquinas={**{u:dict(trampa=k) for u,k in CASOS.items()},"sinagente":None}
    async with dos(cliente,antes,maquinas) as p:
        await p.pide("docente","POST","repartos/r/corregir",{},202)
        t=await p.calma("r",150)
        for u in maquinas:
            x=t["u"+u]
            await p.pide("docente","GET",f"repartos/r/personas/{x['persona']}")
            assert u=="senal" or x["estado"]=="error" and x["aviso"],(u,x)
            assert True not in x["pasa"].values(),(u,x)
        # Lo que ya valía no se tapa cuando deja de responder
        for x in p.maquinas["nulo"]:
            x.trampa=None
        quien=t["unulo"]["persona"]
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[quien]),202)
        assert (await p.calma("r"))["unulo"]["propuesta"]==10
        for x in p.maquinas["nulo"]:
            x.trampa=CASOS["nulo"]
        await p.pide("docente","POST","repartos/r/corregir",dict(personas=[quien]),202)
        x=(await p.calma("r"))["unulo"]
        assert x["estado"]=="error" and x["propuesta"]==10,x


NORMALES=(quien,editor,con_llave,tipos,clase,turnos,caida,despliegue,rechazo,ventanas)

async def principal(elegidas):
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async def medir(f):
            t=time.monotonic()
            try:
                await f(cliente)
            except Exception as err:
                raise AssertionError(f.__name__) from err
            print(f"{f.__name__}: {time.monotonic()-t:.1f} s",flush=True)
        await asyncio.gather(*map(medir,elegidas))


if __name__=="__main__":
    if len(sys.argv)<3:
        # Dos procesos: los plazos de Python son de todo el proceso
        l=[subprocess.Popen([sys.executable,"-B",*sys.argv,x]) for x in ("normal","prisa")]
        sys.exit(max(abs(x.wait()) for x in l))
    if RAPIDO:
        os.environ["VDI_PRUEBA_PRISA"]=str(PRISA)
    elegidas=[f for f in (*NORMALES,hostiles) if f.__name__ in sys.argv[3:]] or ((hostiles,) if RAPIDO else NORMALES)
    if {tipos}&set(elegidas):
        servir()
    asyncio.run(principal(elegidas))
