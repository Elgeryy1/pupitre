"""Con qué se abre cada escritorio y los enlaces directos, frente a Python. Las fichas las inventa cada portal: se piden por parejas."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3
import sys
import time

import aiohttp
from aula_solo import DIA, examen
from directo_solo import GRUPO, TALLER, TODOS, ConPantalla, aulas, gente
from solo_base import web
from vdi.partes.examen import PERMISOS

IDS=("e","f","g","l","m","o","p","s","x","y","b","nada")
CAMPOS=("navegador","programa","rdp","sonido","usb","enlaces")


class Dominio:
    def __init__(self,motor,u): self.motor,self.u=motor,u
    def reset(self,_): self.motor.reinicios.append(self.u)


class Motor(ConPantalla):
    def __init__(self):
        super().__init__()
        self.reinicios=[]
    def dominio(self,u): return Dominio(self,u) if u in self.vivos else None


class Portales:
    """Lo de Aulas, y las fichas de cada portal con el mismo nombre."""
    def __init__(self,x):
        self.x,self.fichas=x,{}
        self.pide=x.pide

    async def ambos(self,*ordenes):
        await self.x.ambos(*((o,) if isinstance(o,str) else o for o in ordenes))

    async def cada(self,rol,metodo,ruta,datos=lambda n: None,h=None):
        res=[]
        for n,url in enumerate(self.x.urls):
            c={**(self.x.cabeceras(url,rol) if rol else {"Origin":url}),**(h or {})}
            async with self.x.cliente.request(metodo,url+ruta,headers=c,json=datos(n)) as r:
                cab={k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie","Location","Allow")}
                res.append((r.status,cab,await (r.json() if r.content_type=="application/json" else r.read())))
        return res

    async def enlaza(self,rol,e,nombre,datos=None,estado=None):
        py,rs=await self.cada(rol,"POST",f"/api/visores/{e}/enlace",lambda _: datos or {})
        if py[0]==rs[0]==201:
            pares=[re.fullmatch(r"/enlace#([\w-]{43})",x[2].pop("ruta"))[1] for x in (py,rs)]
            assert pares[0]!=pares[1]
            self.fichas[nombre]=pares
        assert py==rs and (not estado or py[0]==estado),(rol,e,datos,py,rs)
        return py[0]

    async def libre(self,que,nombre,estado=None):
        """nombre: el de una ficha guardada, o lo que se manda tal cual."""
        f=self.fichas.get(nombre) if isinstance(nombre,str) else None
        py,rs=await self.cada(None,"POST","/api/enlace/"+que,lambda n: {"ficha":f[n] if f else nombre})
        assert py==rs and py[0]<500 or py==rs and py[0]==503,(que,nombre,py,rs)
        assert not estado or py[0]==estado,(que,nombre,py)
        if que!="ver" and py[0]==200:        # el motor simulado de Rust arranca al momento
            self.x.a.hacer("UPDATE escritorios SET estado='listo' WHERE estado='arrancando'")
        return py[2]

    async def estados(self):
        for rol in TODOS:
            l=[]
            for s,_,d in await self.cada(rol,"GET","/api/estado"):
                assert s==200,d
                l.append((d["visores"],{e["id"]:(e["visores"],e.get("enlace") and {"caduca":e["enlace"]["caduca"] and round(e["enlace"]["caduca"]-time.time(),-2)}) for e in d["escritorios"]}))
            assert l[0]==l[1],(rol,l)

    async def revisa(self,rol,e):
        py,rs=await self.cada(rol,"GET","/api/visores/"+e)
        for x in (py,rs):
            if x[0]==200 and x[2]["enlace"]:
                assert abs(x[2]["enlace"]["creado"]-time.time())<60
                x[2]["enlace"]={"caduca":x[2]["enlace"]["caduca"] and round(x[2]["enlace"]["caduca"]-time.time(),-2)}
        assert py==rs and py[0]<500,(rol,e,py,rs)
        return py

    async def tablas(self):
        await self.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.x.datos/"portal.db")) as db:
            for sql in ("SELECT id,visores,estado FROM escritorios ORDER BY id","SELECT escritorio,round(caduca-creado),quien,abs(creado-unixepoch())<300 FROM enlaces ORDER BY 1",
                        "SELECT examen,persona,que,veces,abs(ultimo-unixepoch())<300 FROM examen_intentos ORDER BY 1,2,3","SELECT examen,escritorio,tipo,texto,abs(cuando-unixepoch())<300 FROM examen_marcas ORDER BY rowid",
                        "SELECT valor FROM ajustes WHERE clave='visores'"):
                py,rs=[[tuple(json.loads(v) if isinstance(v,str) and v.startswith('{"') else v for v in f) for f in bd.execute(sql)] for bd in (self.x.a.db,db)]
                assert py==rs,(sql,[p for p in zip(py,rs) if p[0]!=p[1]],len(py),len(rs))


async def quieto():
    """La vigilancia de Python, parada: los estados los pone la prueba."""


async def formas(cliente):
    """Quién ve y quién cambia con qué se abre, y lo que administración permite en todo el portal."""
    def inicio(a):
        gente(a)
        a.servicio.conciliar=quieto
        examen(a)
        a.hacer("UPDATE escritorios SET visores='{roto' WHERE id='f'")
        a.hacer("UPDATE escritorios SET creador=3 WHERE id IN('g','s')")
    async with aulas(cliente,inicio,motor=Motor()) as x:
        p=Portales(x)
        await p.estados()
        malos=[[],dict(otro=True),dict(navegador=1),dict(navegador=None),dict(programa="si"),dict(pantallas=0),dict(pantallas=5),dict(pantallas=True),dict(pantallas=2.0),dict(pantallas="1"),
               dict(rdp_usuario=5),dict(rdp_usuario="a/b"),dict(rdp_usuario="ñ"*64),dict(rdp_usuario="a"*65),dict(rdp_usuario="a\n"),dict(navegador=False,programa=False),
               dict(navegador=False,programa=False,rdp=True),dict(pantallas=4,rdp_usuario="AULA\\ana.b-c_1@x y"),{},{}]
        for d in malos:
            await p.pide("docente","POST","visores/e",d)
            await p.revisa("docente","e")
        for rol in (None,*TODOS):
            for e in IDS:
                await p.revisa(rol,e)
                await p.pide(rol,"POST","visores/"+e,dict(rdp=True))
                await p.pide(rol,"POST","visores/"+e,dict(pantallas=9))
        for rol in (None,"alumno","docente","gestor"):
            await p.pide(rol,"POST","ajustes/visores",dict(usb=False),None if not rol else 403)
        for d in ([],dict(otro=1),*({k:v} for k in CAMPOS for v in (0,1,None,"x")),*(dict(rdp_certificado=v) for v in (-1,3,True,"1",1.0,2**70)),{k:False for k in CAMPOS},
                  dict(rdp_certificado=0),dict(rdp=False,usb=False),dict(navegador=False),dict(programa=False),dict(rdp=True,navegador=False),{}):
            await p.pide("admin","POST","ajustes/visores",d)
            await p.estados()
            for e in ("e","f","m"):
                await p.revisa("docente",e)
        await p.tablas()


async def enlaces(cliente):
    """El enlace vale mientras valgan su dueño y quien lo creó."""
    def inicio(a):
        gente(a)
        a.servicio.conciliar=quieto
        a.hacer("UPDATE escritorios SET creador=3 WHERE id='g'")
    motor=Motor()
    async with aulas(cliente,inicio,motor=motor) as x:
        p=Portales(x)
        py,rs=await p.cada(None,"GET","/enlace")
        assert py==rs and py[0]==200,(py,rs)
        py,rs=await p.cada(None,"POST","/enlace",lambda _: {})
        assert py[0]==rs[0]==405,(py,rs)
        for d in (0,366,-1,True,1.0,"5",[],2**70):
            await p.enlaza("alumno","e","mal",dict(dias=d),400)
        for rol in TODOS:
            for e in IDS:
                await p.enlaza(rol,e,f"{rol}-{e}")
        for nombre in ("e",None,5,[],{},"","a"*99,"a"*100,"ñ"*99,*p.fichas):
            for que in ("ver","encender","reiniciar"):
                await p.libre(que,nombre)
        await p.estados()
        # Uno nuevo anula el anterior
        await p.enlaza("alumno","e","primero",dict(dias=1),201)
        await p.enlaza("docente","e","segundo",dict(dias=365),201)
        await p.libre("ver","primero",404)
        assert (await p.libre("ver","segundo",200))["nombre"]
        await p.estados()
        for rol in TODOS:
            await p.revisa(rol,"e")
        # Quien lo creó deja de llegar, o está de baja
        await p.enlaza("docente","e","de-docente",{},201)
        await p.ambos("UPDATE personas SET activa=0 WHERE id=3")
        await p.libre("ver","de-docente",404)
        await p.ambos("UPDATE personas SET activa=1 WHERE id=3")
        await p.libre("ver","de-docente",200)
        await p.ambos("UPDATE personas SET activa=0 WHERE id=4")
        await p.libre("ver","de-docente",404)
        await p.ambos("UPDATE personas SET activa=1 WHERE id=4")
        # Si la vigilancia de cuentas desactivadas ha pasado justo entonces, solo un portal le ha parado lo suyo.
        await p.ambos("UPDATE escritorios SET estado='listo',aviso='' WHERE dueno IN(3,4) AND estado IN('apagando','apagado')")
        await p.enlaza("ajena","f","de-ajena")
        await p.libre("ver","de-ajena")
        # Caducado, desactivados y con el portal parado
        await p.ambos("UPDATE enlaces SET caduca=1 WHERE escritorio='e'")
        await p.libre("ver","de-docente",404)
        await p.revisa("alumno","e")
        await p.enlaza("alumno","e","vale",{},201)
        await p.pide("admin","POST","ajustes/visores",dict(enlaces=False),200)
        await p.libre("ver","vale",404)
        await p.enlaza("alumno","e","no",{},403)
        await p.revisa("alumno","e")
        await p.estados()
        await p.pide("admin","POST","ajustes/visores",dict(enlaces=True,sonido=False,navegador=False),200)
        assert (await p.libre("ver","vale",200))["visores"]==[]
        await p.pide("admin","POST","ajustes/visores",dict(navegador=True),200)
        await p.enlaza("admin","m","de-admin",{},201)
        for m in (dict(**{"global":True}),dict(**{"global":True},texto="Hoy no."),dict(categorias=["general"]),dict(categorias=["otra"]),{}):
            await p.ambos(("INSERT INTO ajustes(clave,valor) VALUES('mantenimiento',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",json.dumps({"global":False,"categorias":[],"texto":"",**m})))
            for que in ("ver","encender","reiniciar"):
                await p.libre(que,"vale")
                await p.libre(que,"de-admin")
        # La clase parada
        await p.pide("docente","POST","aula/bloquear",dict(ambito=GRUPO),200)
        assert (await p.libre("ver","vale",200))["parada"]
        await p.libre("reiniciar","vale",409)
        await p.libre("encender","vale",200)
        # Las demás las arregla Rust al empezar, que es lo que hace falta para cambiarlas desde fuera
        for e in ("apagado","arrancando","apagando","error","papelera"):
            await p.ambos(("UPDATE escritorios SET estado=? WHERE id='m'",e))
            await p.libre("ver","de-admin")
            await p.libre("reiniciar","de-admin")
            if e in ("arrancando","apagando","papelera"):
                await p.libre("encender","de-admin")
        await p.ambos("UPDATE escritorios SET estado='listo' WHERE id='m'")
        for rol in TODOS:
            for e in ("nada","p","m","g","e","e"):
                await p.pide(rol,"DELETE",f"visores/{e}/enlace")
        await p.libre("ver","vale",404)
        # Cambiar de dueño también lo quita
        await p.ambos("UPDATE escritorios SET estado='listo' WHERE id NOT IN('b','p')")     # «b» es de una cuenta desactivada: se lo paran
        await p.tablas()


async def en_examen(cliente):
    """Lo que quita cada examen, y lo que queda apuntado de lo que se intenta."""
    def inicio(a):
        gente(a)
        a.servicio.conciliar=quieto
        examen(a)
        a.hacer("UPDATE escritorios SET despliegue='' WHERE id='x'")        # si no, d3 se termina de eliminar al acabar
    async with aulas(cliente,inicio,motor=Motor()) as x:
        p=Portales(x)
        for grabar,visto in ((0,None),(1,None),(1,5.0)):
            for fase,bloqueado in (("dentro",0),("cerrando",0),("hecho",1),("hecho",0)):
                for si in ((),PERMISOS,("enlace",),("otros","programa","sonido")):
                    await p.ambos(("UPDATE examenes SET grabar=?,permite=? WHERE id='q'",grabar,json.dumps({**dict.fromkeys(PERMISOS,False),**dict.fromkeys(si,True),"red":"todo"})),
                                  ("UPDATE examen_puestos SET fase=?,bloqueado=?,visto=? WHERE examen='q'",fase,bloqueado,visto),"DELETE FROM enlaces","UPDATE escritorios SET estado='listo' WHERE id IN('x','y')")
                    for rol in ("docente","examinada"):
                        for e in ("x","y"):
                            await p.revisa(rol,e)
                            await p.pide(rol,"POST","visores/"+e,dict(rdp=True))
                            await p.pide(rol,"DELETE",f"visores/{e}/enlace")
                            await p.enlaza(rol,e,rol+e)
                            for que in ("ver","encender","reiniciar"):
                                await p.libre(que,rol+e)
                    await p.pide("examinada","POST","escritorios",dict(nombre="Otro"))
                    await p.estados()
        await p.tablas()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def medir(f):
            antes=time.monotonic()
            await f(cliente)
            print(f.__name__,round(time.monotonic()-antes,1),"s")
        await asyncio.gather(*(medir(f) for f in (formas,enlaces,en_examen) if not sys.argv[2:] or f.__name__ in sys.argv[2:]))


if __name__=="__main__":
    asyncio.run(principal())
