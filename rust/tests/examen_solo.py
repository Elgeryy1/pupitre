"""El modo examen frente a Python: las 14 rutas, el ciclo de cada examen, los cortes y la grabación. Los dos portales reciben lo mismo a la vez."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
import random
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time

import aiohttp
from solo_base import registro,rust
from vdi.partes import examen as examenes

TAREA=examenes.Modulo.tarea             # aula_solo la para. Aquí hace falta
from aula_solo import AMBITOS, sin_registro
from directo_solo import ConPantalla, Maquina, aulas, espera, gente
from vdi.partes.examen import PERMISOS
from vdi.tareas import Tareas

del os.environ["VDI_PRUEBA_SIN_REPASOS"]
Tareas.despachar=lambda self: None      # las copias necesitan el agente de una máquina
TODOS=(None,"alumno","docente","gestor","admin","codo","ajena","libre","suelto","examinada","vecino")
GRUPO,TALLER=dict(tipo="grupo",valor="general/A"),dict(tipo="despliegue",valor="d1")
NADA={**dict.fromkeys(PERMISOS,False),"red":"nada"}
TODO={**dict.fromkeys(PERMISOS,True),"red":"todo"}
ORDEN=dict(examenes="titulo,creado",examen_extra="persona,minutos",examen_puestos="examen_,escritorio",examen_intentos="persona,que",examen_marcas="escritorio,cuando",examen_videos="escritorio,desde",
           puntos="escritorio,creado",ajustes="clave",mensajes="id")


def datos_de(**x):
    return {**dict(titulo="Final",detalle="Lee bien\nlas preguntas",ambito=GRUPO,minutos=30,permite=NADA,al_acabar="bloquear",encender=False,grabar=False),**x}


def parecido(py,rs,donde=""):
    """Iguales, salvo unos segundos en las horas y el minuto de los textos."""
    if isinstance(py,dict) and isinstance(rs,dict):
        assert list(py)==list(rs) or sorted(py)==sorted(rs),(donde,sorted(set(py)^set(rs)))
        for k in py:
            parecido(py[k],rs[k],f"{donde}.{k}")
    elif isinstance(py,(list,tuple)) and isinstance(rs,(list,tuple)):
        assert len(py)==len(rs),(donde,py,rs)
        for i,(a,b) in enumerate(zip(py,rs)):
            parecido(a,b,f"{donde}[{i}]")
    elif donde.endswith(".libre"):
        assert abs(py-rs)<1<<30,(donde,py,rs)       # el sitio del disco cambia de una petición a la siguiente
    elif type(py) in (int,float) and type(rs) in (int,float) and py>1e9 and rs>1e9 and py<1e10:
        assert abs(py-rs)<6,(donde,py,rs,py-rs)
    elif isinstance(py,str) and isinstance(rs,str) and py!=rs:
        h=re.compile(r"\b(\d\d):(\d\d)\b")
        assert h.sub("",py)==h.sub("",rs),(donde,py,rs)
        for a,b in zip(h.findall(py),h.findall(rs)):
            d=abs(int(a[0])*60+int(a[1])-int(b[0])*60-int(b[1]))
            assert min(d,1440-d)<2,(donde,py,rs)
    else:
        assert type(py)==type(rs) and py==rs,(donde,py,rs)


class Par:
    """Las mismas órdenes en los dos portales. «{final}» es el examen que se guardó con ese nombre."""
    def __init__(self,x):
        self.x,self.a,self.ids,self.cliente,self.sin_borra=x,x.a,{},x.cliente,False

    async def bucle(self):
        while True:
            await TAREA(self.a.examenes)
            await asyncio.sleep(.5)

    def texto(self,s,lado):
        for n,par in self.ids.items():
            s=s.replace("{"+n+"}",par[lado])
        return s

    def sin_ids(self,x,lado):
        s=json.dumps(x)
        for n,par in self.ids.items():
            s=s.replace(par[lado],"{"+n+"}")
        return json.loads(s)

    async def crudo(self,rol,metodo,ruta,datos=None,nombre=None):
        res=[]
        for lado,url in enumerate(self.x.urls):
            async with self.cliente.request(metodo,url+"/api/"+self.texto(ruta,lado),headers=self.x.cabeceras(url,rol),json=datos) as r:
                cab={k:r.headers.getall(k,[]) for k in ("Content-Type","Cache-Control","Content-Security-Policy","X-Frame-Options","Set-Cookie","Content-Disposition")}
                tipo=r.headers.get("Content-Type","")
                cuerpo=await (r.json() if "json" in tipo and metodo!="HEAD" else r.read())
                res.append([r.status,cab,cuerpo])
        if nombre:
            assert [r[0] for r in res]==[201,201],res
            self.ids[nombre]=[r[2]["id"] for r in res]
        for lado,r in enumerate(res):
            if ruta=="estado" and r[0]==200 and metodo=="GET":
                r[2]={**{k:r[2].get(k) for k in ("examenes","grabaciones","examen","proximos")},"escritorios":[{k:e.get(k) for k in ("id","estado","examen","no_abre")} for e in r[2]["escritorios"]]}
            if self.sin_borra and r[0]==200 and ruta in ("estado","examenes"):
                for u in [u for x in (r[2] if ruta=="examenes" else r[2]["examenes"] or ()) for u in x["puestos"]]:
                    (u["video"] or {}).pop("borra",None)
            if not isinstance(r[2],bytes):
                r[2]=self.sin_ids(r[2],lado)
        return res

    async def __call__(self,rol,metodo,ruta,datos=None,estado=None,nombre=None):
        py,rs=await self.crudo(rol,metodo,ruta,datos,nombre)
        try:
            parecido(py,rs)
        except AssertionError as err:
            raise AssertionError((rol,metodo,ruta,datos,*err.args,py[0],rs[0],str(py[2])[:300],str(rs[2])[:300])) from None
        assert py[0]<500 and (estado is None or py[0]==estado),(rol,metodo,ruta,datos,py)
        return py[2]

    async def como_alumno(self):
        """Administración ve el portal como el alumno: es «suplente»."""
        for url in self.x.urls:
            async with self.cliente.post(url+"/api/personas/4/ver-como",headers=self.x.cabeceras(url,"admin"),json={}) as r:
                assert r.status==200,await r.text()
                self.x.propias[url]["suplente"]=r.cookies["vdi_sesion"].value

    async def nuevo(self,nombre="final",rol="docente",**d):
        return await self(rol,"POST","examenes",datos_de(**d),201,nombre)

    async def hasta(self,vale,rol="docente",ruta="examenes",tope=15):
        """Cada portal hace sus repasos cuando le toca: se espera a que los dos digan lo mismo y valga."""
        limite,err=time.monotonic()+tope,None
        while time.monotonic()<limite:
            py,rs=await self.crudo(rol,"GET",ruta)
            try:
                parecido(py,rs)
                if vale(py[2]):
                    return py[2]
                err=("no vale",py[2])
            except AssertionError as e:
                err=e.args
            await asyncio.sleep(.15)
        raise AssertionError((rol,ruta,str(err)[:3000]))

    async def mira(self,*roles):
        """Lo que ve cada cual, con los dos portales parados en el mismo punto."""
        for rol in roles or TODOS[1:]:
            await self.hasta(lambda _: True,rol,"estado")
            if rol not in ("alumno","ajena","libre","suelto","examinada"):
                await self.hasta(lambda _: True,rol)

    async def ambos(self,*ordenes):
        await self.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.x.datos/"portal.db")) as db, db:
            for sql,*args in ordenes:
                self.a.hacer(self.texto(sql,0),*args)
                db.execute(self.texto(sql,1),args)
        self.a.examenes.cargar()
        self.a.examenes.contado.clear()
        await self.otro()

    async def otro(self):
        self.x.proceso=rust(self.x.datos)
        await self.x.enciende()

    def tabla(self,db,lado,t):
        db.row_factory=sqlite3.Row
        filas=[dict(f) for f in db.execute(f"SELECT * FROM {t}")]
        if t=="examen_marcas":              # aquí solo se reinicia el de Rust
            filas=[f for f in filas if f["tipo"]!="portal"]
        for f in filas:
            if t=="ajustes" and f["clave"]!="examen_video":
                f.clear()
            for k in ("id",) if t!="examenes" else ():
                f.pop(k,None)
            for k in ("volumen","archivo"):
                if k in f:
                    f[k]=len(f[k])
            for k in ("permite","activo","valor"):
                if t!="examenes" and k=="valor" and t!="ajustes" or k not in f:
                    continue
                f[k]=json.loads(f[k]) if k!="valor" or t=="ajustes" else f[k]
        filas=self.sin_ids([f for f in filas if f],lado)
        return sorted(filas,key=lambda f:[str(f.get(k,f.get("examen"))) if k not in ("cuando","desde","creado") else f.get(k,0) for k in ORDEN[t].split(",")])

    async def tablas(self,orden=True,menos=(),tope=12):
        """Lo que depende del siguiente repaso, como devolver la red, puede ir unos segundos por detrás."""
        limite=time.monotonic()+tope
        while True:
            try:
                return await self.compara(orden,menos)
            except AssertionError:
                await self.otro()
                if time.monotonic()>limite:
                    raise
                await asyncio.sleep(3)

    async def compara(self,orden,menos):
        """Para el de Rust un momento, que tiene la base para él solo, y compara las dos."""
        await self.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.x.datos/"portal.db")) as db:
            uno,otro=registro(self.a.db),registro(db)
            if not orden:
                uno,otro=sorted(uno,key=str),sorted(otro,key=str)
            parecido(uno,otro,"registro")
            for t in ORDEN:
                if t not in menos:
                    parecido(self.tabla(Copia(self.a),0,t),self.tabla(db,1,t),t)
            estados="SELECT id,estado,temporal,aviso,despliegue FROM escritorios ORDER BY id"
            assert [tuple(f) for f in self.a.db.execute(estados)]==[tuple(f) for f in db.execute(estados)],([tuple(f) for f in self.a.db.execute(estados)],[tuple(f) for f in db.execute(estados)])
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
        await self.otro()


class Copia:
    """La base de Python sin cambiarle cómo devuelve las filas."""
    def __init__(self,a):
        self.a=a

    def execute(self,sql):
        return self.a.todos(sql)


class ConCables(ConPantalla):
    def dominio(self,u):
        return None


@asynccontextmanager
async def dos(cliente,preparar=gente,maquinas=(),maquina=Maquina,ciclo=True):
    motor=ConCables()
    for i in "efgmslboxy":
        motor.nuevo("vdi-"+i)
    def inicio(a):
        preparar(a)
        a.hacer("DELETE FROM despliegues WHERE id='d3'")         # a medio eliminar: Rust lo termina al arrancar
    async with aulas(cliente,inicio,maquinas,motor,maquina,()) as x:
        p=Par(x)
        p.motor=motor
        t=asyncio.create_task(p.bucle()) if ciclo else None
        try:
            await espera(lambda: p.a.examenes.video.carpeta.is_dir(),5,lambda: "sin carpeta")
            yield p
        finally:
            if t:
                t.cancel()
                await asyncio.gather(t,return_exceptions=True)


async def permisos(cliente):
    """Las 14 rutas con cada papel, en exámenes de cuatro autores."""
    async with dos(cliente) as p:
        luego=time.time()+7200
        await p.nuevo("a",ambito=TALLER,rol="codo",empieza=luego)
        await p.nuevo("b",ambito=dict(tipo="grupo",valor="otra/B"),rol="admin",empieza=luego+9000)
        await p.nuevo("c",rol="gestor",empieza=luego+20000,extra=[dict(persona=4,minutos=9)])
        await p.nuevo("d",permite=TODO)
        for rol in TODOS:
            for r in ("examenes","examenes/hora","examenes/grabaciones"):
                await p(rol,"GET",r)
            for i in ("e","g","x","y","nada","a%2Fb"):
                await p(rol,"GET","examenes/escritorio/"+i)
                await p(rol,"POST",f"examenes/escritorio/{i}/enterado",{})
            await p(rol,"GET","examenes/grabacion/"+"a"*32+"/1")
            for i in ("{a}","{b}","{c}","{d}","nada"):
                for e in ("e","s","nada"):
                    await p(rol,"GET",f"examenes/{i}/grabacion/{e}")
                    await p(rol,"GET",f"examenes/{i}/grabacion/{e}/descarga")
                    for d in ({},dict(conservar="x"),dict(borrar=True)):
                        await p(rol,"POST",f"examenes/{i}/grabacion/{e}",d)
                await p(rol,"POST",f"examenes/{i}/bailar",{})
                await p(rol,"POST",f"examenes/{i}",{})
                await p(rol,"POST",f"examenes/{i}/tiempo",dict(minutos=1))
                await p(rol,"POST",f"examenes/{i}/desbloquear",{})
            for m,r in (("DELETE","examenes/hora"),("POST","examenes/hora"),("GET","examenes/{a}/grabacion/a%2Fb"),("HEAD","examenes"),("HEAD","examenes/hora"),("HEAD","examenes/grabaciones")):
                await p(rol,m,r,{} if m=="POST" else None)
        await p.mira()
        # Ver como otra persona no confirma por ella
        await p.como_alumno()
        for r in ("estado","examenes","examenes/escritorio/e"):
            await p("suplente","GET",r)
        await p("suplente","POST","examenes/escritorio/e/enterado",{})
        await p("suplente","POST","examenes/{d}/terminar",{})
        for rol in ("alumno","vecino","codo","docente","gestor"):
            await p(rol,"DELETE","examenes/{a}")
            await p(rol,"DELETE","examenes/{d}")
            await p(rol,"DELETE","examenes/{c}")
        await p("admin","DELETE","examenes/{b}",None,200)
        await p.mira("docente","admin")
        await p.tablas()


RAROS=(None,True,0,-1,1.5,"5","",[],{},10**30,601,600,1)

async def datos(cliente):
    """Lo que llega mal a cada ruta que escribe."""
    azar=random.Random(7)
    async with dos(cliente) as p:
        luego=time.time()+7200
        await p.nuevo("a",empieza=luego)
        async def prueba(d,rol="docente"):
            return await p(rol,"POST","examenes/{a}",d)
        for d in (None,[],"x",5,{}):
            await p("docente","POST","examenes",d)
            await prueba(d)
            await p("docente","POST","examenes/{a}/tiempo",d)
            await p("admin","POST","examenes/grabaciones",d)
        for k in datos_de():
            for v in RAROS:
                if k!="ambito":
                    await prueba(datos_de(**{k:v}))
            x=datos_de()
            del x[k]
            await prueba(x)
        for rol in ("docente","codo","gestor","vecino"):
            for amb in AMBITOS:
                d=datos_de(ambito=amb,empieza=luego)
                await p(rol,"POST","examenes",{**d,"titulo":""})
                await prueba(d,rol)
        for t in ("a"*50,"a"*51,"ñ"*50," a  b\n","a\u200bb","a\x07b","\u00a0","<b>"):
            await prueba(datos_de(titulo=t))
            await prueba(datos_de(detalle=t))
        for t in ("a"*1000,"a"*1001,"a\r\nb\u2028c\x0bd\n\n","\n\n x\n","ñ"*999+"\n"):
            await prueba(datos_de(detalle=t))
        for v in (*RAROS,time.time()-61,time.time()+366*86400+99,time.time()+365*86400,int(luego)):
            await prueba(datos_de(empieza=v))
        for red in ("todo","practicas","nada","otra",None,5,[]):
            await prueba(datos_de(permite={**NADA,"red":red}))
        for q in PERMISOS:
            for v in (True,1,None,"x"):
                await prueba(datos_de(permite={**NADA,q:v}))
            await prueba(datos_de(permite={**TODO,q:False}))
            await prueba(datos_de(permite={k:v for k,v in NADA.items() if k!=q}))
        await prueba(datos_de(permite={**NADA,"mas":True}))
        for q in ("programa","rdp","enlace"):
            await prueba(datos_de(grabar=True,permite={**TODO,**dict.fromkeys(("rdp","enlace","programa"),False),q:True}))
        for pl in ("base","otra",5,None,[]):
            await prueba(datos_de(plantilla=pl))
        for l in ([dict(persona=4,minutos=5)],[dict(persona=4,minutos=5),dict(persona=4,minutos=7),dict(persona=10,minutos=600)],[dict(persona=5,minutos=5)],[dict(persona=True,minutos=5)],[dict(persona=4)],[5],[None],{},"x",5,
                  [dict(persona=4,minutos=5)]*200,[dict(persona=4,minutos=5)]*201,[dict(persona=4,minutos=601)],[dict(persona=4.0,minutos=1)]):
            await prueba(datos_de(extra=l))
        for v in RAROS:
            await p("docente","POST","examenes/{a}/tiempo",dict(minutos=v))
            await p("docente","POST","examenes/{a}/tiempo",dict(minutos=1,persona=v))
            await p("docente","POST","examenes/{a}/tiempo",dict(minutos=1,persona=4,tenia=v))
            await p("docente","POST","examenes/{a}/tiempo",dict(minutos=1,tenia=v))
            for accion in ("terminar","anular","desbloquear"):
                await p("docente","POST","examenes/{a}/"+accion,dict(persona=v))
            for k in ("dias","tope","fps","juntas"):
                await p("admin","POST","examenes/grabaciones",{k:v})
        for d in (dict(dias=90,tope=500,fps=2,juntas=200),dict(dias=91),dict(tope=501),dict(juntas=201),dict(fps=3),dict(otra=5),dict(dias=1,tope=1,fps=1,juntas=1)):
            await p("admin","POST","examenes/grabaciones",d)
        for _ in range(120):
            d=datos_de(empieza=luego+azar.randrange(9**5),minutos=azar.choice((1,30,600)),al_acabar=azar.choice(("bloquear","parar")),encender=azar.choice((True,False,1)),grabar=azar.random()<.3,ambito=azar.choice((GRUPO,TALLER)),
                       plantilla=azar.choice(("","base",None)),permite={**{k:azar.random()<.6 for k in PERMISOS},"red":azar.choice(("todo","practicas","nada"))})
            await prueba(d)
        # Lo último: con la hora recién pasada empieza solo, y cada portal se entera en su repaso. Lo que se pidiera después
        # recibiría «ya ha empezado» en uno y otra cosa en el otro.
        await prueba(datos_de(empieza=time.time()-30))
        await p.hasta(lambda l: any(x["estado"]=="marcha" for x in l))     # ha empezado en los dos
        await p.mira("docente","alumno","gestor")
        await p.tablas()


async def gestion(cliente):
    """De prepararlo a quitarlo, con dos docentes, tiempo extra, choques, personas sueltas y desbloqueo."""
    async with dos(cliente) as p:
        ahora=time.time()
        await p.nuevo("b",ambito=TALLER,rol="codo",empieza=ahora+3600,extra=[dict(persona=8,minutos=15)])
        await p.nuevo("a",extra=[dict(persona=4,minutos=10)])
        await p.mira()
        for rol in ("docente","gestor"):                    # se pisan: la misma gente a la vez
            await p(rol,"POST","examenes",datos_de(),409)
            await p(rol,"POST","examenes",datos_de(empieza=ahora+1200),409)
        await p("docente","POST","examenes",datos_de(ambito=TALLER,empieza=ahora+3500),409)
        await p.nuevo("c",empieza=ahora+9000,titulo="Otro")
        await p("docente","POST","examenes/{c}",datos_de(titulo="Otro",empieza=ahora+3000,minutos=20),409)
        await p("docente","POST","examenes/{c}",datos_de(titulo="Cambiado",empieza=ahora+9500,permite=TODO,al_acabar="parar"),200)
        await p("docente","POST","examenes/{c}/empezar",{},409)
        await p("docente","DELETE","examenes/{a}",None,409)
        await p("docente","POST","examenes/{a}",datos_de(),409)
        await p("docente","POST","examenes/{a}/empezar",{},409)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=5,tenia=30),200)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=5,tenia=30),409)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=5,persona=4,tenia=10),200)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=5,persona=10),200)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=5,persona=5),404)
        for _ in range(3):
            await p("docente","POST","examenes/{a}/tiempo",dict(minutos=600))
        await p.mira()
        await p.tablas()
        # Lo que el examen no deja, y lo que cuenta como intento
        for _ in range(2):
            for m,r,d in (("POST","escritorios/e/restaurar",{}),("POST","escritorios/x/encender",{}),("DELETE","escritorios/e",None),("POST","escritorios",dict(nombre="N",plantilla="base")),("POST","escritorios/e/apagar",{})):
                await p("alumno",m,r,d)
        await p("docente","POST","escritorios/e/restaurar",{})
        await p("examinada","GET","examenes/escritorio/x",None,200)
        await p.hasta(lambda l: any(u["intentos"] for x in l for u in x["puestos"]))
        # Uno acaba antes. Luego vuelve a entrar con más tiempo
        await p("docente","POST","examenes/{a}/terminar",dict(persona=4),200)
        def fase(quien,que):
            return lambda l: [u["fase"] for x in l if x["id"]=="{a}" for u in x["puestos"] if u["persona"]==quien]==[que]*{4:3,10:2}[quien]
        await p.hasta(fase(4,"hecho"),tope=30)
        await p.mira()
        await p("alumno","POST","escritorios/e/encender",{},409)
        await p("docente","DELETE","examenes/{a}",None,409)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=3,persona=4),200)
        await p.hasta(fase(4,"dentro"))
        await p("docente","POST","examenes/{a}/terminar",{},200)
        await p("docente","POST","examenes/{a}/anular",{},409)
        await p("docente","POST","examenes/{a}/tiempo",dict(minutos=3),409)
        await p.hasta(lambda l: next(x for x in l if x["id"]=="{a}")["estado"]=="acabado",tope=40)
        await p.mira()
        await p("docente","DELETE","examenes/{a}",None,409)
        await p("docente","POST","examenes/{a}/desbloquear",dict(persona=4),200)
        await p("docente","POST","examenes/{a}/desbloquear",{},200)
        await p.mira("alumno","docente","libre")
        await p.tablas(orden=False)
        await p.hasta(lambda _: True)
        async def quita(n,rol="docente"):
            await asyncio.sleep(3)              # los cables ya están devueltos en los dos
            await p(rol,"DELETE","examenes/{"+n+"}",None,200)
        await quita("a")
        await p("docente","POST","examenes/{c}/empezar",{},200)
        await p("docente","POST","examenes/{c}/anular",{},200)
        await p("docente","POST","examenes/{c}/anular",{},409)
        await p.mira("alumno","docente","examinada")
        await quita("c")
        await p("codo","DELETE","examenes/{b}",None,200)
        await p.tablas(orden=False)


async def ciclo(cliente):
    """Empieza y acaba a su hora, tarde o con el portal parado. Quien llega después, quien viene de otro examen y lo que no se puede guardar."""
    async with dos(cliente) as p:
        t=time.time()
        await p.nuevo("a",empieza=t+4,minutos=5,encender=True,al_acabar="parar")
        await p.nuevo("viejo",ambito=TALLER,rol="codo",empieza=t+9000)
        await p.hasta(lambda l: any(x["estado"]=="marcha" for x in l))
        await p.hasta(lambda l: l["escritorios"],"alumno","estado")
        await p.ambos(("UPDATE examenes SET empieza=? WHERE id='{viejo}'",t-3600),("UPDATE escritorios SET temporal=1 WHERE id='e'",),("UPDATE personas SET grupo='A',categoria='general' WHERE id=8",))
        await p.hasta(lambda l: any(x["id"]=="{viejo}" and x["estado"]=="acabado" for x in l),"codo")
        await p.hasta(lambda l: any(u["persona"]==8 for x in l if x["id"]=="{a}" for u in x["puestos"]))       # ha llegado al grupo
        await p.mira("docente","suelto","alumno")
        # Otro examen para quien aún está en este: espera
        await p.nuevo("b",ambito=TALLER,rol="codo",empieza=t+9*3600,titulo="Segundo")
        await p.ambos(("UPDATE examenes SET empieza=? WHERE id='{b}'",time.time()-1))
        await p.hasta(lambda l: any(x["id"]=="{b}" and x["aviso"].startswith("Falta") for x in l),"codo")
        # Se acaba el tiempo mientras el portal está parado
        fin=time.time()-5
        await p.ambos(("UPDATE examen_puestos SET fin=? WHERE examen='{a}'",fin),("UPDATE examenes SET empieza=? WHERE id='{a}'",fin-300),("UPDATE examenes SET empieza=empieza-600 WHERE id='{b}'",))
        await p.hasta(lambda l: any(x["id"]=="{a}" and x["estado"]=="acabado" for x in l),tope=40)
        await p.hasta(lambda l: any(x["id"]=="{b}" and any(u["persona"]==8 and u["fase"]=="dentro" for u in x["puestos"]) and not x["aviso"] for x in l),"codo")
        await p.mira()
        await p.tablas(orden=False)
        # El despliegue desaparece a mitad: sigue siendo de quien lo puso
        await p.ambos(("DELETE FROM codocentes WHERE despliegue='d1'",),("UPDATE escritorios SET despliegue='' WHERE despliegue='d1'",),("DELETE FROM despliegue_para WHERE despliegue='d1'",),("DELETE FROM despliegues WHERE id='d1'",))
        await p.mira("codo","docente","admin","suelto")
        await p("codo","POST","examenes/{b}/terminar",{},200)
        await p.hasta(lambda l: any(x["id"]=="{b}" and x["estado"]=="acabado" for x in l),"codo",tope=40)
        await p.tablas(orden=False)


async def sin_punto(cliente):
    """Si no se puede guardar, se prueba tres veces y se dice. Si el escritorio ya no está, también. Lo que se entrega queda marcado o cuenta como intento."""
    async with dos(cliente) as p:
        await p.ambos(("CREATE TRIGGER lleno BEFORE INSERT ON puntos WHEN NEW.escritorio IN('e','x') BEGIN SELECT RAISE(ABORT,'lleno'); END",))
        await p.nuevo("a")
        await p.ambos(("INSERT INTO tareas(id,titulo,carpeta,autor,creado,recoge,estado) VALUES('t','T','T',3,1,1,'activa')",),
                      *(("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto) VALUES('t',?,4,'A','alumno','A','hecho')",e) for e in "ef"))
        for archivos in (False,True):
            await p.ambos(("UPDATE examenes SET grabar=1,permite=? WHERE id='{a}'",json.dumps({**TODO,"archivos":archivos})),("UPDATE examen_puestos SET visto=CASE WHEN escritorio='f' THEN NULL ELSE 5 END",))
            for e in ("e","f","x"):
                await p("alumno","POST","tareas/t/entregar",dict(escritorio=e),404 if e=="x" else 202 if archivos else 409)
        await p.hasta(lambda l: any(i["que"]=="Entregar archivos" for x in l for u in x["puestos"] for i in u["intentos"]))
        await p.tablas(orden=False,menos=("examen_videos",))
        await p.ambos(("UPDATE examenes SET grabar=0",),("UPDATE escritorios SET estado='papelera' WHERE id='f'",))
        await p("docente","POST","examenes/{a}/terminar",{},200)
        def uno(l,e):
            return next(u for u in l[0]["puestos"] if u["escritorio"]==e)
        await p.hasta(lambda l: uno(l,"f")["aviso"]=="El escritorio ya no existe.")
        await p.hasta(lambda l: uno(l,"e")["aviso"].startswith("Sin punto guardado.") and uno(l,"e")["fase"]=="cerrando")
        await p.hasta(lambda l: [(uno(l,e)["fase"],uno(l,e)["guardado"],uno(l,e)["bloqueado"]) for e in "exl"]==[("hecho",False,True)]*2+[("hecho",True,True)],tope=45)
        await p.mira("docente","alumno","examinada")
        await p.tablas(orden=False,menos=("examen_videos",))


async def abiertas(cliente):
    """Lo que ya estaba abierto se corta, se apunta quién entra y sale, y nadie está delante sin leer el aviso."""
    async with dos(cliente,maquinas=("e","x")) as p:
        x=p.x
        ruta="e/pantalla"
        antes=[await x.abre("alumno",ruta),await x.abre("docente",ruta),await x.abre("examinada","x/pantalla")]
        await p.nuevo("a",permite={**TODO,"otros":False})
        await asyncio.sleep(1)
        assert antes[0].abierto() and antes[1].abierto()
        def de(l,quien,e):
            return next(u for ex in l if ex["id"]=="{a}" for u in ex["puestos"] if (u["persona"],u["escritorio"])==(quien,e))
        await p.hasta(lambda l: de(l,4,"e")["conectado"] and de(l,4,"e")["entro"])
        otra=await x.abre("alumno",ruta)
        await antes[0].cierra()
        await asyncio.sleep(.3)
        await p.hasta(lambda l: de(l,4,"e")["conectado"] and not de(l,4,"e")["cortes"])
        await otra.cierra()
        await p.hasta(lambda l: de(l,4,"e")["cortes"]==1 and de(l,4,"e")["salio"] and not de(l,4,"e")["conectado"])
        # Quien mira como esa persona no cuenta como ella
        await p.como_alumno()
        falsa=await x.abre("suplente",ruta)
        await asyncio.sleep(.5)
        await p.hasta(lambda l: not de(l,4,"e")["conectado"] and de(l,4,"e")["salio"])
        await falsa.cierra()
        await asyncio.sleep(.3)
        await p.hasta(lambda l: de(l,4,"e")["cortes"]==1)
        vuelve=await x.abre("alumno",ruta)
        await p.hasta(lambda l: de(l,4,"e")["conectado"] and not de(l,4,"e")["salio"])
        await p("docente","POST","examenes/{a}/terminar",dict(persona=4),200)
        await vuelve.cerrado()
        assert antes[1].abierto() and antes[2].abierto()
        assert await x.llama("alumno",ruta)==409
        await p.hasta(lambda l: de(l,4,"e")["fase"]=="hecho",tope=30)
        await p("docente","POST","examenes/{a}/anular",{},200)
        assert antes[2].abierto()
        for c in antes[1:]:
            await c.cierra()
        await p.tablas(orden=False)
        # Con grabación no se entra sin leer
        suya=await x.abre("examinada","x/pantalla")
        if await puede(p):
            await p.nuevo("g",grabar=True)
            await suya.cerrado()
            assert await x.llama("examinada","x/pantalla")==409
            await p.mira("examinada","docente")
        else:
            await suya.cierra()


async def puede(p):
    x=await p.hasta(lambda _: True,"docente","estado")
    return x["grabaciones"]["puede"]


def ffmpeg(ruta,segundos,fps=1):
    subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",f"testsrc=size=64x48:rate={fps}:duration={segundos}","-c:v","libvpx","-deadline","realtime","-f","webm",str(ruta)],check=True)


async def video(cliente):
    """Quién ve una grabación, conservar, borrar, descargar, ajustes y limpieza, con vídeos de verdad."""
    async with dos(cliente) as p:
        t=time.time()
        await p.hasta(lambda e: e["grabaciones"]["puede"],"docente","estado")
        await p.nuevo("a",grabar=True,empieza=t+4000)
        await p.nuevo("b",ambito=TALLER,rol="codo",grabar=True,empieza=t+90000,titulo="Raro/ «ñ»: 100%")
        carpetas=(p.a.examenes.video.carpeta,p.x.datos/"videos")
        with tempfile.TemporaryDirectory() as d:
            for n in (1,2):
                ffmpeg(f"{d}/{n}",3*n)
            tam=[os.path.getsize(f"{d}/{n}") for n in (1,2)]
            nombres=[f"{n:040x}.webm" for n in range(5)]
            await p.x.proceso.__aexit__(None,None,None)
            for c in carpetas:
                for i,n in enumerate(nombres):
                    shutil.copy(f"{d}/{1+i%2}",c/n)
                (c/"suelto.webm").write_bytes(b"x")
            await p.otro()
        ordenes=[("UPDATE examenes SET estado='acabado',acabado=?,empieza=? WHERE id IN('{a}','{b}')",t-50,t-4000)]
        for ex,e,quien in (("a","e",4),("a","x",10),("a","f",4),("b","s",8)):
            ordenes.append((f"INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase,entro,visto,cerrado,guardado) VALUES('{{{ex}}}',?,?,'Pérez, Ana',?,'hecho',?,?,?,1)",e,quien,t-100,t-900,t-950,t-60))
        for i,(ex,e,quien,desde) in enumerate((("a","e",4,t-900),("a","e",4,t-890),("a","x",10,t-900),("b","s",8,t-31*86400),("b","s",8,t-800))):
            ordenes.append((f"INSERT INTO examen_videos(id,examen,escritorio,persona,archivo,desde,hasta,bytes,fps,activo,cerrado) VALUES(?,'{{{ex}}}',?,?,?,?,?,?,1,'[0, 2.5]',1)",i+1,e,quien,nombres[i],desde,desde+3*(1+i%2),tam[i%2]))
        for tipo,texto in (("entra","Entró"),("video","Se cortó la grabación"),("corte","Perdió la conexión")):
            ordenes.append(("INSERT INTO examen_marcas VALUES('{a}','e',?,?,?)",t-880,tipo,texto))
        await p.ambos(*ordenes)
        # Rust limpia al arrancar y cada poco. En Python se le pide
        p.a.examenes.video.podar()
        await espera(lambda: all(len(list(c.glob("*")))==4 and not (c/"suelto.webm").exists() for c in carpetas),15,lambda: [sorted(f.name for f in c.glob("*")) for c in carpetas])
        await p.mira()
        for rol in TODOS:
            for ex,e in (("a","e"),("a","f"),("a","x"),("b","s"),("a","nada")):
                fichas=await p.crudo(rol,"GET",f"examenes/{{{ex}}}/grabacion/{e}")
                pases=[f[2].pop("pase",None) if isinstance(f[2],dict) else None for f in fichas]
                parecido(*fichas,donde=f"{rol} {ex} {e}")
                assert (fichas[0][0]==200)==all(pases) and pases[0]!=pases[1] or pases==[None,None],pases
                if not all(pases):
                    continue
                p.ids["pase"]=pases
                for n in [x["n"] for x in fichas[0][2]["trozos"]]+[99,3]:
                    await p(rol,"GET",f"examenes/grabacion/{{pase}}/{n}")
                await p("gestor" if rol!="gestor" else "docente","GET","examenes/grabacion/{pase}/1",None,404)
                for lado,url in enumerate(p.x.urls):
                    async with cliente.get(url+"/api/examenes/grabacion/"+pases[lado]+f"/{fichas[0][2]['trozos'][0]['n']}",headers={**p.x.cabeceras(url,rol),"Range":"bytes=5-14"}) as r:
                        assert (r.status,len(await r.read()),r.headers["Content-Range"].split("/")[0])==(206,10,"bytes 5-14"),(url,r.status)
                del p.ids["pase"]
        # La descarga: un solo vídeo que dura lo mismo
        for rol,ex,e in (("docente","a","e"),("admin","b","s"),("docente","b","s"),("codo","b","s"),("docente","a","f"),("alumno","a","e")):
            py,rs=await p.crudo(rol,"GET",f"examenes/{{{ex}}}/grabacion/{e}/descarga")
            assert (py[0],py[1])==(rs[0],rs[1]),(rol,py[:2],rs[:2])
            if py[0]==200:
                duran=[]
                for i,b in enumerate((py[2],rs[2])):
                    with tempfile.NamedTemporaryFile(suffix=".webm") as f:
                        f.write(b)
                        f.flush()
                        duran.append(float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",f.name])))
                assert abs(duran[0]-duran[1])<1.1,duran
            else:
                parecido(py[2],rs[2])
        assert all(len(list(c.glob("*")))==4 for c in carpetas),"quedan archivos de la descarga"
        for rol in ("alumno","docente","codo","gestor","admin","vecino"):
            for d in ({},dict(conservar="Reclamación  de\nnota"),dict(conservar="a"*201),dict(conservar=5),dict(borrar=1),dict(conservar="a\x07")):
                await p(rol,"POST","examenes/{a}/grabacion/e",d)
        await p.mira("docente","gestor","codo")
        await p("docente","POST","examenes/{a}/grabacion/e",dict(conservar=""),200)
        await p("gestor","POST","examenes/{a}/grabacion/x",dict(conservar="Queda"),200)
        await p("codo","DELETE","examenes/{a}")
        # Solo un día: se va todo menos lo que alguien conserva
        await p.ambos(("UPDATE examen_videos SET desde=desde-200000,hasta=hasta-200000",))
        await p("admin","POST","examenes/grabaciones",dict(dias=1),200)
        await espera(lambda: all([f.name for f in c.glob("*")]==[nombres[2]] for c in carpetas),15,lambda: [sorted(f.name for f in c.glob("*")) for c in carpetas])
        await p.mira("docente","admin")
        def ajustes(x):
            return x["usado"]==tam[0]
        py,rs=await p.crudo("admin","GET","examenes/grabaciones")
        assert ajustes(py[2]) and ajustes(rs[2]) and py[2].pop("libre") and rs[2].pop("libre"),(py,rs)
        parecido(py,rs)
        await p("docente","POST","examenes/{a}/grabacion/x",dict(borrar=True),200)
        await espera(lambda: all(not list(c.glob("*")) for c in carpetas),5,lambda: "quedan")
        await p("docente","DELETE","examenes/{a}",None,200)
        await p.tablas()


class Tele(Maquina):
    """Una pantalla que se puede grabar: cambia de color cada poco, y obedece lo que se le pide."""
    async def atender(self,lee,escribe):
        self.conexiones+=1
        try:
            escribe.write(b"RFB 003.008\n")
            await lee.readexactly(12)
            escribe.write(b"\x01\x01")
            await lee.readexactly(1)
            escribe.write(bytes(4))
            await lee.readexactly(1)
            an,al=160,120
            escribe.write(struct.pack(">HH16sI",an,al,bytes(16),0))
            await lee.readexactly(32)
            n=0
            while True:
                await lee.readexactly(10)
                if n:
                    await asyncio.sleep(.4)
                n+=1
                escribe.write(struct.pack(">BxH4Hi",0,1,0,0,an,al,0)+bytes([(n*60)%256])*(an*al*4))
                await escribe.drain()
        except (asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            escribe.close()


async def graba(cliente):
    """Graba de verdad en los dos portales: empieza al leer el aviso, aguanta un reinicio, respeta el límite y se puede ver al acabar."""
    async with dos(cliente,maquinas=("e","x"),maquina=Tele) as p:
        await p.hasta(lambda e: e["grabaciones"]["puede"],"docente","estado")
        p.sin_borra=True            # al acabar alguien, Python apunta que su vídeo termina en 1970. Aquí, cuándo termina de verdad
        await p("admin","POST","examenes/grabaciones",dict(juntas=1),200)
        await p.nuevo("a",grabar=True,al_acabar="parar",minutos=9)
        await p.mira("docente","alumno","examinada")
        def va(l,e):
            return next((u["video"] or {}).get("va") for x in l for u in x["puestos"] if u["escritorio"]==e)
        await p.hasta(lambda l: va(l,"e")=="espera")
        await p.como_alumno()
        for rol,e,cod in (("suplente","e",404),("examinada","e",404),("docente","e",404),("alumno","e",200),("alumno","e",200)):
            await p(rol,"POST",f"examenes/escritorio/{e}/enterado",{},cod)
        await p.hasta(lambda l: va(l,"e")=="graba",tope=20)
        await p("examinada","POST","examenes/escritorio/x/enterado",{},200)
        await p.hasta(lambda l: va(l,"x")=="cortada",tope=20)
        await p.mira("alumno","examinada","docente")
        await asyncio.sleep(4)
        await p("admin","POST","examenes/grabaciones",dict(juntas=9),200)
        await p.hasta(lambda l: va(l,"x")=="graba",tope=25)
        await asyncio.sleep(3)
        await p("docente","POST","examenes/{a}/grabacion/e",dict(borrar=True),409)
        await p("docente","POST","examenes/{a}/terminar",dict(persona=4),200)
        await p.hasta(lambda l: next(u for x in l for u in x["puestos"] if u["escritorio"]=="e")["fase"]=="hecho",tope=30)
        fichas=[]
        async def ficha(e):
            fichas[:]=await p.crudo("docente","GET","examenes/{a}/grabacion/"+e)
            return all(f[0]==200 for f in fichas)
        for _ in range(60):
            if await ficha("e"):
                break
            await asyncio.sleep(.2)
        py,rs=(f[2] for f in fichas)
        assert set(py)==set(rs) and py["nombre"]==rs["nombre"] and not rs["en_marcha"],(py,rs)
        for f in (py,rs):
            assert len(f["trozos"])==1 and f["bytes"]>500 and f["trozos"][0]["activo"],f
        assert 5<rs["trozos"][0]["hasta"]-rs["trozos"][0]["desde"]<40 and abs(rs["trozos"][0]["hasta"]-time.time())<15,rs
        assert [(m["tipo"],m["texto"]) for m in py["marcas"]]==[(m["tipo"],m["texto"]) for m in rs["marcas"]],(py["marcas"],rs["marcas"])
        for lado,url in enumerate(p.x.urls):
            f=fichas[lado][2]
            async with cliente.get(f"{url}/api/examenes/grabacion/{f['pase']}/{f['trozos'][0]['n']}",headers=p.x.cabeceras(url,"docente")) as r:
                b=await r.read()
                assert r.status==200 and b[:4]==b"\x1a\x45\xdf\xa3",(r.status,b[:9])
        # Reinicio de Rust a mitad de grabación: el trozo se recupera y sigue
        await p.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(p.x.datos/"portal.db")) as db:
            assert db.execute("SELECT COUNT(*) FROM examen_videos WHERE escritorio='x'").fetchone()[0]==1
        await p.otro()
        await asyncio.sleep(6)
        await p("docente","POST","examenes/{a}/terminar",{},200)
        await p.hasta(lambda l: l[0]["estado"]=="acabado",tope=30)
        await asyncio.sleep(2)
        assert await ficha("x"),fichas
        f=fichas[1][2]
        assert len(f["trozos"])==2,f
        assert "portal" in [m["tipo"] for m in f["marcas"]] and f["trozos"][0]["hasta"]<=f["trozos"][1]["desde"],f
        # Los dos discos: solo lo apuntado, y con permisos cerrados
        for c in (p.a.examenes.video.carpeta,p.x.datos/"videos"):
            assert c.stat().st_mode&0o777==0o700 and all(a.stat().st_mode&0o777==0o600 for a in c.glob("*")),c


async def sin_apuntar(cliente):
    """Si no se puede apuntar en el registro, no cambia nada."""
    async with dos(cliente,ciclo=False) as p:
        luego=time.time()+7200
        await p.nuevo("a",permite=TODO)
        await p.nuevo("b",ambito=TALLER,rol="codo",empieza=luego)
        await p.x.proceso.__aexit__(None,None,None)
        a,b=p.ids["a"][1],p.ids["b"][1]
        with closing(sqlite3.connect(p.x.datos/"portal.db")) as db, db:
            db.execute("UPDATE examenes SET grabar=1 WHERE id=?",(a,))
            db.execute("UPDATE examen_puestos SET cortada=0")
            db.execute("INSERT INTO examen_videos(examen,escritorio,persona,archivo,desde,hasta,fps,cerrado) VALUES(?,'e',4,'v.webm',1e9,2e9,1,1)",(b,))
            db.execute("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase,conservar) VALUES(?,'e',4,'A',1,'hecho','si')",(b,))
        (p.x.datos/"videos"/"v.webm").write_bytes(b"x")
        await sin_registro(cliente,p.x.datos,p.x.sesiones,("examenes","examen_extra","examen_puestos","examen_videos","ajustes"),(
            ("docente","POST","examenes",datos_de(ambito=dict(tipo="grupo",valor="general/A"),empieza=luego+90000)),("codo","POST",f"examenes/{b}",datos_de(ambito=TALLER,empieza=luego+99)),
            ("codo","DELETE",f"examenes/{b}",None),("docente","POST",f"examenes/{a}/tiempo",dict(minutos=5)),("docente","POST",f"examenes/{a}/terminar",{}),("docente","POST",f"examenes/{a}/anular",{}),
            ("docente","POST",f"examenes/{a}/desbloquear",{}),("admin","POST","examenes/grabaciones",dict(dias=3)),("alumno","POST","examenes/escritorio/e/enterado",{}),
            ("codo","POST",f"examenes/{b}/grabacion/e",dict(conservar="x")),("codo","POST",f"examenes/{b}/grabacion/e",dict(borrar=True)),("codo","GET",f"examenes/{b}/grabacion/e",None)))
        assert (p.x.datos/"videos"/"v.webm").exists()
        await p.otro()


async def practicas(cliente):
    """Lo repartido se sigue viendo durante un examen, y cada escritorio se prueba con los mismos límites que en Python."""
    import practicas_solo as de
    def con(a):
        gente(a)
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('zp','d1','Pieza','base',1024,1,'aislada',1)")
        a.hacer("UPDATE escritorios SET despliegue='d1',pieza='zp' WHERE id='e'")
        # Con alguien de otra categoría la gestión ya no gobierna el despliegue aquí, y la comparación es sobre lo que sí comparten.
        a.hacer("DELETE FROM despliegue_para WHERE despliegue='d1' AND con='persona' AND valor='5'")
        de.practica(a,"pr",3,[de.crit(1,"archivo",ruta="/etc/hosts")])
        de.reparto(a,"r1","pr",pieza="zp")
    async with dos(cliente,con) as p:
        async def todo(dentro):
            for rol in TODOS:
                for r in ("practicas","practicas/pr","practicas/pr/prueba","repartos/mios","repartos/r1","repartos/r1/personas/4"):
                    await p(rol,"GET",r)
                for i in ("e","f","g","x"):
                    await p(rol,"POST","practicas/pr/probar",dict(escritorio=i,pasada="nada"))
                # Se acepta y se comprueba después: sin esperar a los dos portales, uno ya cuenta el intento y el otro aún no.
                if rol not in ("alumno","examinada") and await p(rol,"POST","repartos/r1/comprobar",{})=={"ok":True}:
                    await p.hasta(lambda l: not any(x.get("comprobando") for x in l),rol,"repartos/mios")
        await todo(False)
        await p.nuevo("a")
        # También quien da clase puede estar en uno. A su papel no se le cierran los demás.
        await p.ambos(("UPDATE escritorios SET dueno=3 WHERE id IN('e','g')",),("UPDATE examen_puestos SET persona=3 WHERE escritorio='e'",))
        await p("docente","POST","practicas/pr/probar",dict(escritorio="e",pasada="nada"),400)
        await p("docente","POST","practicas/pr/probar",dict(escritorio="g",pasada="nada"),400)
        await todo(True)
        await p.tablas(menos=("puntos",))


PARTES=(permisos,datos,gestion,ciclo,sin_punto,abiertas,video,graba,practicas,sin_apuntar)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        for f in PARTES:
            if not sys.argv[2:] or f.__name__ in sys.argv[2:]:
                antes=time.monotonic()
                await f(cliente)
                print(f.__name__,round(time.monotonic()-antes,1),"s",flush=True)


if __name__=="__main__":
    asyncio.run(principal())
