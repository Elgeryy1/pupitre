"""Moodle por LTI 1.3 y su plugin, frente a Python. Cada portal habla con su propio Moodle de mentira, el de pruebas/test_lti.py. Lo inventado se compara por el orden en que aparece."""
import asyncio
from contextlib import asynccontextmanager, closing
import functools
import hashlib
import hmac
import html
import json
import os
import re
import random
import secrets
import shutil
import socket
import sqlite3
import sys
import time
from urllib.parse import parse_qsl, unquote, urlsplit

import aiohttp
from aiohttp.test_utils import TestServer
import aula_solo
from aula_solo import examen
from copias_solo import disco
import directo_solo
from directo_solo import TODOS, aulas, gente
import jwt
from yarl import URL
from pruebas import test_lti
from pruebas.test_lti import ADMIN, ALUMNO, CLIENTE, DESPLIEGUE, DOCENTE, Aula
from solo_base import Falso, web
from vdi import almacen, lti
from vdi.partes import entregas as de_entregas, moodle

FUERA="http://localhost:18980"
P,Q,R=(f"{n}b0e7d1a-5f64-4c0e-9d5a-0123456789ab" for n in range(3))
TAREA=moodle.Modulo.tarea
aula_solo.apuntar(moodle.Modulo,"moodle")
de_entregas.Modulo.tarea=aula_solo.quieta
FIJAS=("personas","docencia","secundarios","despliegues","despliegue_para","codocentes","practica_repartos","sobrantes","maquinas_pedidas","maquinas_turno")
CONSULTAS={**{t:f"SELECT * FROM {t} ORDER BY rowid" for t in ("lti_plataformas","lti_identidades","lti_cursos","lti_miembros","lti_recursos","lti_actividades","lti_notas","lti_entregas")},
    **{t:f"SELECT * FROM {t}" for t in (*FIJAS,"lti_puestos")},
    "escritorios":"SELECT id,nombre,dueno,creador,plantilla,volumen,disco2,nvram,ram,cpu,red,estado,aviso,despliegue,entrega,temporal FROM escritorios ORDER BY rowid",
    "maquinas_entregadas":"SELECT id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,disco2,nvram,equipo,por,solicitada,viva,corregida,huella,huellas,forzada,numero,borrada FROM maquinas_entregadas ORDER BY rowid",
    "fichas":"SELECT tipo,persona,datos,CAST((caduca-unixepoch()+5)/10 AS INTEGER) FROM fichas WHERE tipo LIKE 'lti%' OR tipo LIKE 'moodle%' ORDER BY rowid",
    "sesiones":"SELECT persona,round((caduca-unixepoch())/300) FROM sesiones WHERE persona>11 ORDER BY rowid","usados":"SELECT count(*) FROM lti_usados",
    "registro":"SELECT quien,que,persona,rol,categoria FROM registro ORDER BY rowid"}
AZAR=re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])|(?<![0-9a-z])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-z])|(?<![0-9a-z])[0-9a-f]{8,64}(?![0-9a-z])|(?<=Persona )[0-9a-f]{5}|(?<=persona\.)[0-9a-f]{5}")


def difieren(a,b,donde=""):
    """Solo lo distinto, con su sitio."""
    if type(a) is type(b) and isinstance(a,dict) and a.keys()==b.keys():
        for k in a:
            yield from difieren(a[k],b[k],f"{donde}.{k}")
    elif type(a) is type(b) and isinstance(a,list) and len(a)==len(b):
        for n,(x,y) in enumerate(zip(a,b)):
            yield from difieren(x,y,f"{donde}[{n}]")
    elif a!=b:
        yield donde,repr(a)[:700],repr(b)[:700]


def galleta(c):
    """El orden de sus partes y las comillas de una vacía no cambian nada."""
    nombre,*mas=[x.strip() for x in c.replace('=""',"=").split(";")]
    return [nombre,*sorted(x for x in mas if x and not x.lower().startswith("expires="))]


async def quieto():
    """La vigilancia de Python, parada: los estados los pone la prueba."""


class MiAula(Aula):
    async def abrir(self,puerto):
        test_lti.TestServer=functools.partial(TestServer,port=puerto)
        return await super().abrir()

    async def poner(self,r):
        """Además de las averías de test_lti: otras respuestas, y colgar sin contestar ni guardar nada."""
        if self.averia not in ("403","404","429","503","mudo"):
            return await super().poner(r)
        self.pedidas.append("nota")
        if self.averia=="mudo":
            r.transport.close()
        return test_lti.aio.Response(status=200 if self.averia=="mudo" else int(self.averia))


class Navegador:
    """Las galletas de una persona en cada portal."""
    def __init__(self): self.g=({},{})


class Dos:
    def __init__(self,x,aulas):
        self.x,self.o,self.vistos=x,aulas,({},{})
        self.a,self.mod=x.a,x.a.moodle

    # Comparar
    def limpia(self,n,v):
        if isinstance(v,bytes):
            v=v.decode()
        if isinstance(v,(list,tuple)):
            return [self.limpia(n,y) for y in v]
        if isinstance(v,dict):
            return {self.limpia(n,k):"#" if k=="bytes" else self.limpia(n,v[k]) for k in sorted(v)}
        if isinstance(v,(int,float)) and not isinstance(v,bool):
            return "T" if v>1.6e9 else float(v)
        if not isinstance(v,str):
            return v
        if v[:1] in ("{","["):
            try:
                return self.limpia(n,json.loads(v))
            except ValueError:
                pass
        v=re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+","JWT",v)
        for y in ("AULA",self.o[n].url),("PORTAL",self.x.urls[n]):
            for f in (lambda s:s,lambda s:s.replace(":","%3A").replace("/","%2F")):
                v=v.replace(f(y[1]),f(y[0]))
        return AZAR.sub(lambda m: self.vistos[n].setdefault(m[0],f"#{len(self.vistos[n])}"),v)

    def iguales(self,par,que):
        py,rs=(self.limpia(n,v) for n,v in enumerate(par))
        assert py==rs,(repr(que)[:700],list(difieren(py,rs))[:4])

    # Pedir
    async def cruda(self,n,quien,metodo,ruta,h=None,**k):
        url=self.x.urls[n]
        h={"Origin":url,**(h or {})}
        g=quien.g[n] if isinstance(quien,Navegador) else {"vdi_sesion":self.x.sesiones[quien]} if quien else {}
        if g:
            h["Cookie"]="; ".join(f"{a}={b}" for a,b in g.items())
        async with self.x.cliente.request(metodo,url+ruta,headers={k:v for k,v in h.items() if v is not None},allow_redirects=False,**k) as r:
            cuerpo=await r.read()
            if r.content_type=="application/json":
                cuerpo=json.loads(cuerpo)
            if isinstance(quien,Navegador):
                for c in r.cookies.values():
                    if c["max-age"]=="0":
                        g.pop(c.key,None)
                    else:
                        g[c.key]=c.value
            cab={k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Location","Allow")}
            cab["Set-Cookie"]=sorted((galleta(c) for c in r.headers.getall("Set-Cookie",[])),key=lambda c:(c[0].split("=")[0] in ("vdi_lti_alta","vdi_sesion"),len(c)))
            return r.status,cab,cuerpo

    async def cada(self,quien,metodo,ruta,k=lambda n:{},estado=None,h=None):
        """k(n): lo que cambia en la petición a cada portal."""
        ruta=ruta if callable(ruta) else (lambda n,r=ruta:r)
        res=[]
        for n in (0,1):
            res.append(await self.cruda(n,quien,metodo,ruta(n),**{"h":h,**k(n)}))
            if not n:
                await self.reposo()
        if res[0][0]==413:          # aiohttp lo dice en inglés y sin JSON
            res=[(r[0],{},None) for r in res]
        self.iguales(res,(quien,metodo,ruta(0),k(0)))
        assert res[0][0]<500 or res[0][0] in (502,503,507),(ruta(0),res[0])
        assert estado is None or res[0][0]==estado,(ruta(0),k(0),res)
        return [r[2] for r in res]

    async def api(self,quien,metodo,ruta,datos=None,estado=None,h=None):
        """datos: lo que se manda, o cómo se hace para cada portal."""
        f=datos if callable(datos) else lambda n:datos
        return await self.cada(quien,metodo,ruta if callable(ruta) else "/api/"+ruta,lambda n:{} if datos is None else {"json":f(n)},estado,h)

    async def reposo(self):
        """Python crea y arranca por detrás. El motor simulado de Rust, al momento."""
        s=self.a.servicio
        for _ in range(2000):
            if not s.ocupados and all(t.done() for t in s.tareas) and not self.mod.envios:
                break
            await asyncio.sleep(.005)
        else:
            raise AssertionError("sigue ocupado")
        self.a.hacer("UPDATE escritorios SET estado='listo' WHERE estado='arrancando'")

    # Las dos bases
    async def ambos(self,*ordenes):
        self.mod.vivas.clear()
        await self.x.ambos(*((o,) if isinstance(o,str) else o for o in ordenes))

    async def tablas(self,salvo=()):
        await self.reposo()
        await self.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(self.x.datos/"portal.db")) as db:
            for t,sql in CONSULTAS.items():
                if t in salvo:
                    continue
                par=[self.limpia(n,[tuple(f) for f in bd.execute(sql)]) for n,bd in enumerate((self.a.db,db))]
                if "ORDER" not in sql:
                    par=[sorted(l,key=repr) for l in par]
                assert par[0]==par[1],(t,[z for z in zip(*par) if z[0]!=z[1]][:3],len(par[0]),len(par[1]))
        self.iguales([o.pedidas for o in self.o],"lo que han recibido los Moodle")
        self.iguales([[(k,[{c:v for c,v in y.items() if c not in ("s","timestamp")} for y in l]) for k,l in o.notas.items()] for o in self.o],"las notas que hay en los Moodle")

    async def vuelve(self,**k):
        """Compara las bases y sigue."""
        await self.tablas(**k)
        self.x.proceso=directo_solo.rust(self.x.datos)
        await self.x.enciende()
        self.mod.vivas.clear()

    def id(self,sub):
        return self.a.uno("SELECT persona FROM lti_identidades WHERE sub=?",sub)["persona"]

    # Moodle
    def cfg(self,n,**x):
        return dict(nombre="Aula",emisor=self.o[n].url,cliente=CLIENTE,despliegue=DESPLIEGUE,docentes=True,**x)

    async def conecta(self,**x):
        self.plat=[d["id"] for d in await self.api("admin","POST","lti/plataformas",lambda n:{**self.cfg(n),**x},201)]

    async def ir(self,c,estado=303,metodo="GET",**x):
        res=[]
        def q(n):
            y={"iss":self.o[n].url,"login_hint":"10","target_link_uri":FUERA+"/","lti_message_hint":'{"cmid":9,"launchid":"a"}',"client_id":CLIENTE,"lti_deployment_id":DESPLIEGUE,**{k:v(n) if callable(v) else v for k,v in x.items()}}
            y={k:v for k,v in y.items() if v is not None}
            return {"params":y} if metodo=="GET" else {"data":y}
        for n in (0,1):
            res.append(await self.cruda(n,c,metodo,"/api/lti/entrar",h={"Origin":self.o[n].url},**q(n)))
        self.iguales(res,("entrar",x))
        assert res[0][0]==estado,(x,res)
        return [dict(parse_qsl(urlsplit((r[1]["Location"] or [""])[0]).query)) for r in res]

    async def volver(self,c,state,ficha,estado=None,**cab):
        return await self.cada(c,"POST","/api/lti/vuelta",lambda n:{"data":{k:v for k,v in (("state",state(n)),("id_token",ficha(n))) if v is not None},"h":{"Origin":self.o[n].url,"Cookie":None,**cab}},estado)

    async def llegar(self,c=None,cab=None,acaba=None,**x):
        """Entrada entera hasta donde deja al navegador."""
        c=c or Navegador()
        q=await self.ir(c)
        fichas=[self.o[n].firma.firmar(60,**self.o[n].datos(FUERA,q[n]["nonce"],**{k:v(n) if callable(v) else v for k,v in x.items()})) for n in (0,1)]
        res=[]
        for n in (0,1):
            r=await self.cruda(n,c,"POST","/api/lti/vuelta",h={"Origin":self.o[n].url,**(cab or {})},data={"state":q[n]["state"],"id_token":fichas[n]})
            res.append([r])
            if r[0]==303:
                res[n].append(await self.cruda(n,c,"GET",r[1]["Location"][0]))
            await self.reposo()
        self.iguales(res,("llegar",x))
        self.iguales([o.pedidas for o in self.o],("lo que ha recibido cada Moodle",x))
        donde=[(l[-1][1]["Location"] or [None])[0] for l in res]
        assert acaba is None or donde[0]==acaba,(x,res)
        return c,donde,[l[-1][2] for l in res]

    async def alta(self,**x):
        c,_,_=await self.llegar(acaba="/#moodle-alta",**x)
        return c,[d["ir"] for d in await self.api(c,"POST","lti/alta",{},200)]

    async def hueco(self,**x):
        c,_,p=await self.llegar(**{**dict(sub="20",rol=DOCENTE,nombre="Pau Docente",elegir=True),**x})
        return c,[re.search(r'data-ficha="([^"]+)"',t.decode())[1] for t in p]

    async def del_hueco(self,f,que,estado=None,**x):
        return await self.api(None,"POST","lti/hueco/"+que,lambda n:dict(ficha=f[n],**{k:v[n] if isinstance(v,list) and v else v for k,v in x.items()}),estado)

    async def enlaza(self,tipo="plantilla",cual="base",curso="5",**x):
        """El docente elige contenido. Lo que Moodle guardará en la actividad."""
        _,f=await self.hueco(curso=curso)
        if (await self.del_hueco(f,"ver",200))[0].get("falta"):
            await self.del_hueco(f,"cuenta",200)
        l=self.leer(await self.del_hueco(f,"elegir",200,**{**dict(tipo=tipo,id=cual,titulo="Mi práctica",ram=1024,cpu=2,red="internet",con_nota=True),**x}))
        l=[y[lti.DL+"content_items"][0]["custom"]["pupitre"] for y in l]
        return lambda n:l[n]

    def leer(self,par):
        l=[jwt.decode(d["jwt"],self.o[n].publica,algorithms=["RS256"],audience=self.o[n].url,issuer=CLIENTE) for n,d in enumerate(par)]
        self.iguales([{k:v for k,v in y.items() if k!="nonce" or len(v)<20} for y in l],"lo que se devuelve a Moodle")
        assert all(d["destino"].startswith(self.o[n].url+"/") for n,d in enumerate(par))
        return l

    # Plugin
    async def conecta_plugin(self,estado=201):
        self.con=await self.api("admin","POST",lambda n:f"/api/lti/plataformas/{self.plat[n]}/plugin",{},estado)

    async def pide(self,que,d=None,estado=None,antes=0,**x):
        """Lo mismo que hace moodle/plugins/assignsubmission_pupitre, firmas incluidas."""
        res=[]
        for n in (0,1):
            y={"secreto":self.con[n]["secreto"],"conexion":self.con[n]["conexion"],"ruta":"/api/moodle/v1/"+que,"pedida":"/api/moodle/v1/"+que,"fecha":int(time.time())-antes,"unica":secrets.token_hex(16),**{k:v(n) if callable(v) else v for k,v in x.items()}}
            cuerpo=json.dumps((d(n) if callable(d) else d) or {}).encode()
            mac=lambda *l: hmac.new(y["secreto"].encode(),"\n".join(["PUPITRE-MOODLE-1",*map(str,l)]).encode(),"sha256").hexdigest()
            cab={"Origin":None,"Content-Type":"application/json","X-Pupitre-Conexion":y["conexion"],"X-Pupitre-Fecha":str(y["fecha"]),"X-Pupitre-Unica":y["unica"],
                 "X-Pupitre-Firma":y.get("firma",mac("peticion",y["conexion"],"POST",y["ruta"],y["fecha"],y["unica"],hashlib.sha256(cuerpo).hexdigest()))}
            async with self.x.cliente.post(URL(self.x.urls[n]+y["pedida"],encoded=True),data=y.get("enviado",cuerpo),headers={k:v for k,v in cab.items() if v is not None}) as r:
                t=await r.read()
                firmada=r.headers.get("X-Pupitre-Firma")==mac("respuesta",y["conexion"],y["unica"],r.status,hashlib.sha256(t).hexdigest())
                assert firmada==(r.status not in (401,429)) and firmada==("X-Pupitre-Firma" in r.headers),(n,que,r.status,t)
                res.append((r.status,{k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie")},json.loads(t)))
            if not y.get("ya"):
                await self.reposo()
        self.iguales(res,(que,d(0) if callable(d) else d,x))
        assert res[0][0]<500 or res[0][0] in (503,507),res
        assert estado is None or res[0][0]==estado,(que,x,[(r[0],r[2]) for r in res])
        return [r[2] for r in res]

    async def guardada(self,peticion,estado="guardada"):
        """Rust guarda por detrás, como Python."""
        for _ in range(100):
            r=await self.cruda_plugin(1,"entrega",dict(peticion=peticion))
            if r.get("estado")!="guardando":
                break
            await asyncio.sleep(.05)
        l=await self.pide("entrega",dict(peticion=peticion),200)
        assert l[0]["estado"]==estado,l
        return l

    async def cruda_plugin(self,n,que,d):
        c,u,f=json.dumps(d).encode(),secrets.token_hex(16),str(int(time.time()))
        ruta,con="/api/moodle/v1/"+que,self.con[n]
        t="\n".join(["PUPITRE-MOODLE-1","peticion",con["conexion"],"POST",ruta,f,u,hashlib.sha256(c).hexdigest()])
        h={"X-Pupitre-Conexion":con["conexion"],"X-Pupitre-Fecha":f,"X-Pupitre-Unica":u,"X-Pupitre-Firma":hmac.new(con["secreto"].encode(),t.encode(),"sha256").hexdigest()}
        async with self.x.cliente.post(self.x.urls[n]+ruta,data=c,headers=h) as r:
            return await r.json()

    def escribe(self,l,dentro):
        """Los mismos bytes en el disco de los dos. l: el escritorio de cada uno."""
        vol=lambda e:f"vdi-{e}-g1.qcow2"
        self.x.motor.dentro[vol(l[0])]=disco(dentro,"vdi-base")
        (self.x.datos/"discos-de-prueba"/vol(l[1])).write_bytes(disco(dentro,"vdi-base"))


def libres():
    """Principio de doscientos puertos sin usar, para que la prueba pueda correr más de una vez a la vez."""
    while True:
        n=random.randrange(12000,32000,200)
        try:
            for k in range(0,200,10):
                for m in (0,1):
                    with socket.socket() as s:
                        s.bind(("127.0.0.1",n+k+m))
            return n
        except OSError:
            pass
PUERTO=libres()


@asynccontextmanager
async def dos(cliente,puerto,mas=lambda a:None,**plat):
    motor=directo_solo.ConPantalla()
    def inicio(a):
        gente(a)
        a.servicio.conciliar=quieto
        a.hacer("DELETE FROM despliegues WHERE id='d3'")
        a.hacer("INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla','base','todos','')")
        motor.nuevo("vdi-base",dentro=disco(b"base"))
        a.hacer("INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('direccion',?)",json.dumps(FUERA))
        a.hacer("CREATE TRIGGER recien AFTER INSERT ON lti_cursos BEGIN UPDATE lti_cursos SET mirado=unixepoch() WHERE id=new.id; END")        # la revisión de cada día, solo en «repaso»
        mas(a)
        assert a.moodle.firma
        datos=a.moodle.acceso.secretos.ruta
        shutil.copy(datos,datos.parent.parent/"rust"/datos.name)
        (datos.parent.parent/"rust"/"discos-de-prueba").mkdir()
        (datos.parent.parent/"rust"/"discos-de-prueba"/"vdi-base").write_bytes(disco(b"base"))
    async with aulas(cliente,inicio,motor=motor,tablas=()) as x:
        x.motor=motor
        l=[await MiAula().abrir(puerto+n) for n in (0,1)]
        try:
            d=Dos(x,l)
            for o in l:
                o.publica=d.mod.firma.publica
            await d.conecta(**plat)
            yield d
        finally:
            for o in l:
                await o.cerrar()


async def plataformas(cliente):
    """Conectar, cambiar, probar y quitar. Solo administración, y nunca con lo que no toca."""
    async with dos(cliente,PUERTO) as x:
        ruta=lambda n,m="":f"/api/lti/plataformas/{x.plat[n]}{m}"
        for rol in (None,*TODOS):
            await x.api(rol,"GET","lti/plataformas")
            if rol!="admin":
                await x.api(rol,"POST","lti/plataformas",lambda n:x.cfg(n))
                for m in ("","/probar","/plugin"):
                    await x.api(rol,"POST",lambda n:ruta(n,m),{})
                for m in ("","/plugin","/cuentas/4"):
                    await x.api(rol,"DELETE",lambda n:ruta(n,m))
        await x.cada(None,"GET","/api/lti/claves",estado=200)
        malos=[[],None,"x",{},*({k:v} for k,l in dict(nombre=("",None,5,"a"*41,"a\n"),emisor=("","ftp://a","http://moodle.test","https://10.0.0.1","https://169.254.169.254","https://u:p@moodle.test","https://moodle.test/#a",5,"x"*501),cliente=("","a"*256,5),despliegue=("",7,"a"*256),
            entrada=("http://moodle.test/a","javascript:x",5),permisos=("https://192.168.1.1/",),claves_url=("https://[::1]/",),claves=("no",5,{"keys":[]},{"keys":[{"kty":"RSA","n":"a","e":"AQAB"}]},[1]),ca=("no",5,"-----BEGIN CERTIFICATE-----\nno\n-----END CERTIFICATE-----"),categoria=("nada",5,[]),otro=(1,)).items() for v in l)]
        for d in malos:
            await x.api("admin","POST","lti/plataformas",lambda n:{**x.cfg(n),"cliente":"nuevo",**d} if isinstance(d,dict) and d else d,h={"X-Prueba":"1"})
        await x.api("admin","POST","lti/plataformas",lambda n:x.cfg(n),409)
        jwk=x.o[0].firma.jwk
        for d in (dict(claves=x.o[0].firma.publica),dict(claves=json.dumps({"keys":[jwk]})),dict(quitar_claves=True),dict(nombre="Otra",docentes=1),dict(activa=False),dict(activa=True,categoria="otra"),dict(emisor="https://moodle.centro.test/"),{}):
            await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),**d})
            await x.api("admin","GET","lti/plataformas",estado=200)
        await x.api("admin","POST","lti/plataformas/nada",lambda n:x.cfg(n),404)
        for averia in (None,"publica"):
            for o in x.o:
                o.publica=x.mod.firma.publica if not averia else x.o[0].firma.publica
            await x.api("admin","POST",lambda n:ruta(n,"/probar"),{},200)
        await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),"claves_url":x.o[n].url+"/salta"},200)
        await x.api("admin","POST",lambda n:ruta(n,"/probar"),{},200)
        await x.api("admin","POST",ruta,lambda n:x.cfg(n),200)
        await x.conecta_plugin()
        antes=x.con
        await x.conecta_plugin()
        assert antes[1]["secreto"]!=x.con[1]["secreto"]
        l=await x.api("admin","GET","lti/plataformas",estado=200)
        assert all(x.con[n]["secreto"] not in json.dumps(l[n]) for n in (0,1))
        for m in ("/probar","/plugin"):
            await x.api("admin","POST","lti/plataformas/nada"+m,{},404)
        for m in ("","/plugin","/cuentas/4"):
            await x.api("admin","DELETE","lti/plataformas/nada"+m,estado=404)
        for _ in range(2):
            await x.api("admin","DELETE",lambda n:ruta(n,"/plugin"))
        await x.alta()
        await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente")
        for d in (dict(categoria="otra"),dict(emisor="https://moodle.centro.test")):
            await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),**d},409)
        for i in ("4","0","999999999999",str(x.id("10")),str(x.id("10"))):
            await x.api("admin","DELETE",lambda n:ruta(n,"/cuentas/"+i))
        await x.vuelve()
        await x.api("admin","DELETE",ruta,estado=200)
        await x.api("admin","DELETE",ruta,estado=404)
        # Sin cifrar y desde fuera no se conecta nada
        for u in ("http://portal.centro.test","https://portal.centro.test"):
            await x.ambos(("UPDATE ajustes SET valor=? WHERE clave='direccion'",json.dumps(u)))
            await x.api("admin","GET","lti/plataformas",estado=200)
            await x.api("admin","POST","lti/plataformas",lambda n:x.cfg(n))
        await x.tablas()


async def ataques(cliente):
    """Nada de esto abre una sesión ni crea una cuenta."""
    async with dos(cliente,PUERTO+10) as x:
        c=Navegador()
        for d in (dict(iss="https://malo.test"),dict(iss=None),dict(login_hint=None),dict(client_id="otro"),dict(client_id=None),dict(lti_deployment_id="9"),dict(lti_deployment_id=None),dict(target_link_uri="https://malo.test/"),dict(target_link_uri=FUERA+"@malo.test/"),
                  dict(target_link_uri=None),dict(login_hint="a"*4097),dict(lti_message_hint=None),dict(login_hint="ñ&=<b>")):
            await x.ir(c,303 if set(d) in ({"client_id"},{"lti_deployment_id"},{"lti_message_hint"},{"login_hint"}) and all(d[k] is None or "ñ" in d[k] for k in d) and d!=dict(login_hint=None) else 403,**d)
        await x.ir(c,metodo="POST")
        otra=lti.Firma(lti.par())
        firmas=lambda n:x.o[n].firma
        b64=test_lti.b64
        cab=lambda n,alg:b64(json.dumps({"alg":alg,"typ":"JWT","kid":firmas(n).jwk["kid"]}).encode())
        cuerpo=lambda d:b64(json.dumps(d).encode())
        def hs(n,d,clave):
            t=cab(n,"HS256")+"."+cuerpo(d)
            return t+"."+b64(hmac.new(clave,t.encode(),hashlib.sha256).digest())
        def cambiada(n,d):
            a,_,s=firmas(n).firmar(60,**d).split(".")
            return ".".join((a,cuerpo({**d,"sub":"1"}),s))
        ya=int(time.time())
        mal=[lambda n,d:jwt.encode(d,otra.k,algorithm="RS256",headers={"kid":firmas(n).jwk["kid"]}),cambiada,lambda n,d:jwt.encode(d,otra.k,algorithm="RS256",headers={"kid":"nueva","jwk":otra.jwk,"jku":x.o[n].url+"/mod/lti/certs.php"}),
             lambda n,d:cab(n,"none")+"."+cuerpo(d)+".",lambda n,d:cab(n,"None")+"."+cuerpo(d)+".",lambda n,d:hs(n,d,firmas(n).publica.encode()),lambda n,d:hs(n,d,firmas(n).jwk["n"].encode()),
             lambda n,d:jwt.encode(d,firmas(n).k,algorithm="RS512",headers={"kid":firmas(n).jwk["kid"]}),lambda n,d:"a.b.c",lambda n,d:"",lambda n,d:None]
        cambios=[{"iss":"https://moodle.malo.test"},{"aud":"otro"},{"aud":[CLIENTE,"otro"]},{"aud":[CLIENTE,"otro"],"azp":CLIENTE},{"azp":"otro"},{"nonce":"repetido"},{"nonce":None},{"iat":ya-400,"exp":ya-300},{"iat":ya+900,"exp":ya+960},{"iat":ya-4000,"exp":ya+9000},{lti.CLAIM+"deployment_id":"4"},{lti.CLAIM+"deployment_id":None},
            {"sub":""},{"sub":5},{"sub":"a"*300},{lti.CLAIM+"version":"1.1"},{lti.CLAIM+"message_type":"LtiSubmissionReviewRequest"},{lti.CLAIM+"target_link_uri":"https://malo.test/"},{lti.CLAIM+"target_link_uri":FUERA+"@malo.test/"},{lti.CLAIM+"roles":ADMIN},
            {lti.CLAIM+"roles":["admin","Administrator",lti.PAPEL+"Administrator","Instructor2"]},{lti.CLAIM+"roles":"x"+DOCENTE},{lti.CLAIM+"roles":None},{lti.CLAIM+"context":None},{lti.CLAIM+"context":[]},{lti.CLAIM+"resource_link":{}}]
        mal+=[(lambda y:lambda n,d:firmas(n).firmar(60,**{**d,**y}))(y) for y in cambios]
        for m in mal:
            c=Navegador()
            q=await x.ir(c)
            f=[m(n,x.o[n].datos(FUERA,q[n]["nonce"])) for n in (0,1)]
            await x.volver(c,lambda n:q[n]["state"],lambda n:f[n])
            await x.volver(c,lambda n:q[n]["state"],lambda n:firmas(n).firmar(60,**x.o[n].datos(FUERA,q[n]["nonce"])),403)
        await x.volver(c,lambda n:"a",lambda n:"a"*300000,413)
        for s in ("inventado",None):
            await x.volver(c,lambda n:s,lambda n:"x",403)
        # Lo que empieza un navegador no lo acaba otro, ni dos veces
        c,otro=Navegador(),Navegador()
        for nav in (otro,c):
            q=await x.ir(c)
            l=[await x.cruda(n,c,"POST","/api/lti/vuelta",h={"Origin":x.o[n].url},data={"state":q[n]["state"],"id_token":firmas(n).firmar(60,**x.o[n].datos(FUERA,q[n]["nonce"]))}) for n in (0,1)]
            x.iguales(l,"vuelta")
            for bien in (nav is c,False):
                await x.cada(nav,"GET",lambda n:l[n][1]["Location"][0],estado=303 if bien else 403)
        for r in ("lti/fin","lti/fin?f=x","lti/fin?f="+"a"*43,"lti/alta"):
            await x.api(None,"GET",r)
        for d in ({},dict(nombre="a"*61),dict(nombre=5),[]):
            await x.api(None,"POST","lti/alta",d)
        await x.tablas()


async def cuentas(cliente):
    """Altas, unir la cuenta que ya se tenía, techos de papel, cursos y grupos."""
    def inicio(a):
        a.hacer("INSERT INTO docencia VALUES(3,'SMX 5')")        # ese grupo ya existe: el curso no lo gana
        a.hacer("UPDATE personas SET clave=? WHERE id IN(1,2,3,5,6)",almacen.cifrar("clave-larga-1"))
    async with dos(cliente,PUERTO+20,inicio) as x:
        c,_,_=await x.llegar(acaba="/#moodle-alta",nombre="")
        await x.api(c,"GET","lti/alta",estado=200)
        for d in (dict(nombre="a"*61),dict(nombre=5),[]):
            await x.api(c,"POST","lti/alta",d,400)
        await x.api(c,"POST","lti/alta",dict(nombre="Ana Pérez"),200)
        await x.api(c,"POST","lti/alta",{},403)
        await x.api(c,"GET","lti/alta",estado=200)
        await x.api(c,"GET","yo",estado=200)
        await x.alta(sub="sin",nombre="",curso="6")
        await x.llegar(c,nombre="Otro nombre")
        await x.llegar(c,curso="6",enlace="78")
        await x.llegar(cab={"Sec-Fetch-Dest":"iframe"})
        # Quien da clase en un curso y estudia en otro
        await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente")
        await x.llegar(sub="20",curso="7")
        await x.llegar(sub="20",curso="5")
        await x.llegar(sub="20",curso="7",rol=DOCENTE)
        await x.llegar(sub="20",curso="5",rol=[ALUMNO,DOCENTE])
        await x.vuelve()
        # La cuenta que ya se tenía
        nueva=Navegador()
        await x.llegar(nueva,sub="30",nombre="Libre",acaba="/#moodle-alta")
        await x.api(nueva,"POST","lti/enlazar",dict(clave="x"),401)
        for rol in ("alumno","docente","gestor","admin","ajena"):
            c,_,_=await x.llegar(sub="31",nombre=rol)
            for n in (0,1):
                c.g[n]["vdi_sesion"]=x.x.sesiones[rol]
            for d in ({},dict(clave="mala"),dict(clave=5),dict(clave="clave-larga-1"),dict(clave="clave-larga-1")):
                await x.api(c,"POST","lti/enlazar",d)
            await x.api(c,"GET","yo")
        async def une(sub,sesion,estado):
            c,_,_=await x.llegar(sub=sub,nombre="libre")
            for n in (0,1):
                c.g[n]["vdi_sesion"]=sesion[n]
            await x.api(c,"POST","lti/enlazar",dict(clave="clave-larga-1"),estado)
            return c
        c=await une("32",[x.x.sesiones["libre"]]*2,200)
        await x.llegar(sub="32",nombre="libre",acaba="/")
        await une("33",[g["vdi_sesion"] for g in c.g],409)
        # Ascendida, de otra categoría, de baja
        i=x.id("10")
        for rol,cat,activa in (("gestor","general",1),("admin","general",1),("docente","general",1),("alumno","otra",1),("alumno","general",0),("alumno","general",1)):
            await x.ambos(("UPDATE personas SET rol=?,categoria=?,activa=? WHERE id=?",rol,cat,activa,i))
            await x.llegar()
        ruta=lambda n:f"/api/lti/plataformas/{x.plat[n]}"
        await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),"docentes":False},200)
        await x.llegar(sub="20",rol=DOCENTE)
        await x.llegar(sub="20")
        await x.llegar(sub="21",rol=DOCENTE,elegir=True)
        await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),"docentes":True},200)
        # Con el portal parado no se entra
        for m in (dict(**{"global":True}),dict(categorias=["general"]),dict(categorias=["otra"]),{}):
            await x.ambos(("INSERT INTO ajustes(clave,valor) VALUES('mantenimiento',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",json.dumps({"global":False,"categorias":[],"texto":"",**m})))
            await x.llegar()
            await x.hueco()
        await x.api("admin","POST",ruta,lambda n:{**x.cfg(n),"activa":False},200)
        await x.ir(Navegador(),403)
        await x.tablas()
        with closing(sqlite3.connect(x.x.datos/"portal.db")) as db, db:       # ese nombre lo inventa cada portal, y ya está comparado
            for y in (x.a.db,db):
                y.execute("DELETE FROM registro WHERE quien LIKE 'persona.%'")


async def cursos(cliente):
    """La lista del curso: bajas, cambios de papel y quién la puede revisar."""
    async with dos(cliente,PUERTO+30) as x:
        pau,_=await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente")
        for s in "abcdefg":
            await x.alta(sub=s,nombre="Persona "+s.upper())
        cur=str(x.a.uno("SELECT id FROM lti_cursos")["id"])
        for lista in ({},{"20":DOCENTE,**{s:ALUMNO for s in "abcdefg"}},{"20":DOCENTE,"a":ALUMNO},{"20":DOCENTE,"b":DOCENTE,"c":ADMIN[0]},{"20":ALUMNO}):
            for o in x.o:
                o.lista=lista
            for rol in (None,*TODOS) if len(lista)>7 else ("admin",):
                await x.api(rol,"POST",f"lti/cursos/{cur}/revisar",{})
            await x.api(pau,"POST",f"lti/cursos/{cur}/revisar",{})
            await x.api("admin","GET","lti/plataformas",estado=200)
        for averia in ("media",None):
            for o in x.o:
                o.averia,o.lista=averia,{"20":DOCENTE,**{s:ALUMNO for s in "abcd"}}
            await x.api("admin","POST",f"lti/cursos/{cur}/revisar",{})
        for s in "ae":
            await x.llegar(sub=s,nombre="Vuelve")
        await x.vuelve()
        for rol in (None,"alumno","docente","gestor"):
            await x.api(rol,"POST","lti/cursos/"+cur,dict(grupo="A"))
        for i,d in ((cur,{}),(cur,dict(grupo="")),(cur,dict(grupo=5)),(cur,dict(grupo="a"*31)),("999",dict(grupo="B")),(cur,dict(grupo="Nuevo")),(cur,dict(grupo="A"))):
            await x.api("admin","POST","lti/cursos/"+i,d)
        for i in ("999","0"):
            await x.api("admin","POST",f"lti/cursos/{i}/revisar",{})
        await x.llegar(sub="b")
        # El grupo se cambia y se borra desde la otra parte
        await x.api("gestor","POST","grupos/editar",dict(categoria="general",nombre="A",nuevo="Zeta"))
        await x.llegar(sub="b")
        await x.ambos("UPDATE lti_cursos SET lista=NULL")
        await x.api("admin","POST",f"lti/cursos/{cur}/revisar",{},409)
        await x.tablas()


async def repaso(cliente):
    """La revisión de cada día y la limpieza, sin que nadie las pida."""
    async with dos(cliente,PUERTO+40) as x:
        await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente")
        for s in "abcdefghij":
            await x.alta(sub=s,nombre="Persona "+s.upper())
        async def pasa(lista,vale):
            for o in x.o:
                o.lista={"20":DOCENTE,**{s:ALUMNO for s in lista}}
            await x.ambos("UPDATE lti_cursos SET mirado=0","INSERT INTO lti_usados VALUES('viejo',1)")
            await TAREA(x.mod)
            for _ in range(150):
                if x.o[1].pedidas==x.o[0].pedidas:
                    break
                await asyncio.sleep(.1)
            # Haber pedido la lista no es haberla aplicado. Se espera a eso; lo que se compara es lo mismo.
            async def como(n):
                d=(await x.cruda(n,"admin","GET","/api/lti/plataformas"))[2]["plataformas"][0]
                return [(c["fallo"],c["personas"]) for c in d["cursos"]],[(c["usuario"],bool(c["baja"])) for c in d["cuentas"]]
            toca=await como(0)
            for _ in range(200):
                if await como(1)==toca:
                    break
                await asyncio.sleep(.1)
            await asyncio.sleep(.3)
            await x.vuelve()
            assert x.a.uno("SELECT fallo<>'' f FROM lti_cursos")["f"]==vale
        await pasa("abcd",1)          # faltan muchas de golpe: no se cambia nada
        await pasa("abcdefgh",0)
        await x.tablas()


async def contenido(cliente):
    """Lo que se elige en Moodle y a dónde lleva al abrirlo."""
    def inicio(a):
        t=time.time()
        a.hacer("INSERT INTO practicas(id,titulo,plantilla,criterios,autor,creado,cambiado) VALUES('pr','Grupos','base',?,3,?,?)",json.dumps([dict(id="c1",texto="Hay grupo",puntos=5,comprobacion=dict(tipo="grupo",grupo="dos"))]),t,t)
        a.hacer("INSERT INTO practicas(id,titulo,plantilla,criterios,autor,creado,cambiado) VALUES('sin','Vacía','base','[]',3,?,?)",t,t)
    async with dos(cliente,PUERTO+50,inicio) as x:
        _,f=await x.hueco()
        await x.del_hueco(f,"ver",200)
        await x.del_hueco(f,"elegir",400,tipo="plantilla",id="base")
        await x.del_hueco(f,"cuenta",200)
        for que in ("ver","otra"):
            await x.del_hueco(f,que)
        base=dict(tipo="plantilla",id="base",ram=1024,cpu=2,red="internet",con_nota=True)
        for d in (dict(id="nada"),dict(tipo="otro"),dict(ram=5),dict(cpu=99),dict(red="x"),dict(ram="1024"),dict(titulo="a"*101),dict(titulo=5),dict(id=None),dict(id=[])):
            await x.del_hueco(f,"elegir",None,**{**base,**d})
        x.leer(await x.del_hueco(f,"nada",200))
        await x.del_hueco(f,"nada",403)
        for d in ({},dict(ficha=5),dict(ficha="x"),[]):
            await x.api(None,"POST","lti/hueco/ver",d)
        rec=await x.enlaza()
        for r in ({},{"sub":"20","rol":DOCENTE}):
            await (x.llegar if r else x.alta)(pupitre=rec,**r)
            await x.llegar(pupitre=rec,**r)
        await x.llegar(pupitre=rec,curso="6",enlace="80")          # el de otro curso no vale
        await x.llegar(pupitre="inventado",enlace="81")
        await x.vuelve()
        # Otra docente del mismo curso ayuda, y no gobierna
        await x.alta(sub="21",rol=DOCENTE,nombre="Quim",pupitre=rec)
        await x.alta(sub="11",nombre="Berta",pupitre=rec)
        # Una práctica, un despliegue que ya existe, uno oculto y uno que ya no está
        await x.ambos(("UPDATE practicas SET autor=?",x.id("20")),("UPDATE despliegues SET dueno=? WHERE id='d1'",x.id("20")))
        pr=await x.enlaza("practica","pr")
        await x.llegar(pupitre=pr,enlace="82")
        await x.llegar(sub="20",rol=DOCENTE,pupitre=pr,enlace="82")
        d1=await x.enlaza("despliegue","d1")
        for s in ("10","11"):
            await x.llegar(sub=s,pupitre=d1,enlace="83")
        await x.ambos("UPDATE despliegues SET visible=0 WHERE id='d1'")
        await x.llegar(pupitre=d1,enlace="83")
        await x.ambos("UPDATE despliegues SET visible=1 WHERE id='d1'",("INSERT INTO despliegue_para VALUES('d1','sin',?)",str(x.id("10"))))
        await x.llegar(pupitre=d1,enlace="83")
        await x.ambos(("UPDATE personas SET activa=0 WHERE id=?",x.id("20")))
        await x.llegar(sub="11",pupitre=d1,enlace="83")
        await x.tablas(salvo=("practica_repartos",))


async def notas(cliente):
    """Lo que se publica llega una vez, y solo cuando se publica."""
    def inicio(a):
        examen(a)
    async with dos(cliente,PUERTO+60,inicio) as x:
        pau,_=await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente",enlace="77")
        ana,_=await x.alta(enlace="77")
        await x.alta(sub="11",nombre="Berta",enlace="77")
        await x.alta(sub="22",rol=DOCENTE,nombre="Otro",curso="6",enlace="90")
        i,j,act=x.id("10"),x.id("11"),str(x.a.uno("SELECT id FROM lti_actividades WHERE enlace='77'")["id"])
        r="lti/actividades/"+act
        async def llega():
            """La cola de los dos, hasta que se vacía."""
            for _ in range(150):
                if x.o[1].pedidas==x.o[0].pedidas:
                    break
                await asyncio.sleep(.04)
            await asyncio.sleep(.05)
            await x.api(pau,"GET",r,estado=200)
        async def pon(nota,com="",publicar=True,quien=pau,p=i,estado=200):
            await x.api(quien,"POST",r+"/notas",dict(publicar=publicar,notas=[dict(persona=p,nota=nota,comentario=com)]),estado)
            await llega()
        # Docente en el portal y alumno en ese curso: no lleva sus notas
        await x.llegar(sub="20",curso="6",enlace="90")
        ajena=str(x.a.uno("SELECT id FROM lti_actividades WHERE enlace='90'")["id"])
        await x.api(pau,"GET","lti/actividades/"+ajena,estado=404)
        await x.api(pau,"GET","lti/actividades",estado=200)
        await x.api(pau,"POST",f"lti/actividades/{ajena}/notas",dict(publicar=True,notas=[dict(persona=x.id("20"),nota=10)]),404)
        for rol in (None,*TODOS,ana):
            for m,ruta,d in (("GET","lti/actividades",None),("GET",r,None),("POST",r+"/notas",dict(notas=[dict(persona=i,nota=1)])),("POST",r+"/reintentar",{}),("GET","lti/actividades/999",None),("GET","estado",None)):
                if ruta=="estado":
                    l=[(await x.cruda(n,rol,m,"/api/estado"))[2] for n in (0,1)]
                    x.iguales([y.get("moodle") for y in l],(rol,"estado"))
                else:
                    await x.api(rol,m,ruta,d)
        # Gestión de otra categoría
        await x.ambos("UPDATE personas SET categoria='otra' WHERE rol='gestor'")
        await x.api("gestor","GET",r,estado=404)
        await x.api("gestor","GET","lti/actividades",estado=200)
        await x.api("gestor","POST",r+"/notas",dict(publicar=True,notas=[dict(persona=i,nota=1)]),404)
        await x.ambos("UPDATE personas SET categoria='general' WHERE rol='gestor'")
        # Administración viendo el portal como otra persona: puede lo de esa persona y nada más
        for p in (x.id("20"),i,x.id("22")):
            c=Navegador()
            for n in (0,1):
                c.g[n]["vdi_sesion"]=x.x.sesiones["admin"]
            await x.api(c,"POST",f"personas/{p}/ver-como",{},200)
            assert c.g[0]["vdi_sesion"]!=x.x.sesiones["admin"]
            for m,ruta,d in (("GET","lti/actividades",None),("GET",r,None),("POST",r+"/notas",dict(notas=[dict(persona=i,nota=2)])),("POST",r+"/reintentar",{}),("GET","lti/plataformas",None),("POST","lti/plataformas",{}),("POST","lti/enlazar",dict(clave="x")),("GET","estado",None)):
                l=[await x.cruda(n,c,m,"/api/"+ruta,**({} if d is None else dict(json=d))) for n in (0,1)]
                x.iguales([(y[0],y[2].get("moodle")) if ruta=="estado" else y for y in l],("ver como",p,m,ruta))
        for l in ([],None,"x",[5],[{}],[dict(persona=True,nota=1)],[dict(persona=4,nota=1)],[dict(persona=x.id("20"),nota=1)],*([dict(persona=i,nota=v)] for v in (-1,10.01,"5",True,None)),[dict(persona=i,nota=5,comentario="a"*5001)],[dict(persona=i,nota=5,comentario="a\0")],[dict(persona=i,nota=5,comentario=5)],[dict(persona=i,nota=5)]*501):
            for publicar in (True,False):
                await x.api(pau,"POST",r+"/notas",dict(publicar=publicar,notas=l))
                await llega()
        await pon(7.456,"  Bien\nhecho 👍 ",False)
        await pon(7.456,"  Bien\nhecho 👍 ")
        await pon(7.456,"Bien\nhecho 👍")
        await pon(0,"",p=j)
        await pon(9,quien="admin")
        await pon(8,quien="gestor")
        await x.vuelve()
        for averia in ("500","cortar","400",None):
            for o in x.o:
                o.averia=averia
            await pon(3 if averia else 4,str(averia))
            for o in x.o:
                o.averia=None
            await x.ambos("UPDATE lti_notas SET proxima=0")        # y además, sobrevive a un reinicio
            await TAREA(x.mod)
            await llega()
            await x.api(pau,"POST",r+"/reintentar",{},200)
            await llega()
        l=[(await x.cruda(n,pau,"GET","/api/estado"))[2] for n in (0,1)]
        x.iguales([y.get("moodle") for y in l],"estado")
        assert l[0]["moodle"]
        # Una nota posterior puesta en Moodle no se pisa
        for o in x.o:
            for k in o.notas:
                o.notas[k].append({**o.notas[k][-1],"scoreGiven":1,"s":time.time()+9999})
        await pon(6)
        await x.api("admin","DELETE",lambda n:f"/api/lti/plataformas/{x.plat[n]}/cuentas/{j}",estado=200)
        await pon(5,p=j,estado=404)
        await x.ambos("UPDATE lti_actividades SET columna=NULL")
        await pon(5,estado=409)
        await x.api(pau,"POST",r+"/reintentar",{},409)
        await pon(5,publicar=False)
        # Llegar desde Moodle mientras se ve el portal como otra persona cierra las dos sesiones
        for n in (0,1):
            c.g[n]["vdi_sesion"]=x.x.sesiones["admin"]
        await x.api(c,"POST",f"personas/{i}/ver-como",{},200)
        await x.llegar(c,sub="11",nombre="Berta",enlace="77")
        await x.api(c,"GET","yo",estado=200)
        await x.api("admin","GET","yo")
        await x.tablas(salvo=("usados",))


yo=lambda i="10",rol="alumno",**x:dict(persona=dict(id=i,rol=rol,nombre="Ana Gil" if rol=="alumno" else "Marta Vidal"),**x)


async def reintentos(cliente):
    """Si Moodle no contesta, la nota se vuelve a enviar sola, cada vez más tarde, y a las doce veces se deja."""
    async with dos(cliente,PUERTO+130,examen) as x:
        pau,_=await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente",enlace="77")
        await x.alta(enlace="77")
        i,act=x.id("10"),str(x.a.uno("SELECT id FROM lti_actividades WHERE enlace='77'")["id"])
        r="lti/actividades/"+act
        def averia(cual):
            for o in x.o:
                o.averia=cual
        def enviadas():
            return [o.pedidas.count("nota") for o in x.o]
        async def van(n):
            for _ in range(250):
                if min(enviadas())>=n:
                    break
                await asyncio.sleep(.04)
            await asyncio.sleep(.15)
            assert enviadas()==[n,n],(n,enviadas())
        async def fila(estado,error=""):
            for d in await x.api(pau,"GET",r,estado=200):
                y=next(a for a in d["alumnos"] if a["id"]==i)
                assert y["estado"]==estado and error in y["error"] and bool(y["error"])==bool(error),(estado,error,y)
            l=[(await x.cruda(n,pau,"GET","/api/estado"))[2]["moodle"] for n in (0,1)]
            x.iguales(l,("estado",estado))
        async def pon(nota):
            await x.api(pau,"POST",r+"/notas",dict(publicar=True,notas=[dict(persona=i,nota=nota,comentario="")]),200)
        async def toca():
            """Llega la hora del siguiente intento. Cada vez se reinicia el portal: la cuenta no se pierde."""
            await x.ambos("UPDATE lti_notas SET proxima=0")
            await TAREA(x.mod)
        async def espera(segundos):
            """La hora apuntada para el siguiente intento, en las dos bases."""
            await x.tablas()
            sql="SELECT proxima FROM lti_notas"
            with closing(sqlite3.connect(x.x.datos/"portal.db")) as db:
                l=[x.a.db.execute(sql).fetchone()[0],db.execute(sql).fetchone()[0]]
            assert all(segundos-20<p-time.time()<=segundos for p in l),(segundos,[p-time.time() for p in l])
            x.x.proceso=directo_solo.rust(x.x.datos)
            await x.x.enciende()
            x.mod.vivas.clear()

        averia("500")
        await pon(7)
        await van(1)
        await fila("espera","No ha llegado")
        # Antes de su hora no se repite
        await TAREA(x.mod)
        await asyncio.sleep(2.5)
        await van(1)
        await espera(30)
        for n in range(2,13):
            await toca()
            await van(n)
            await fila("espera" if n<12 else "fallo","No ha llegado")
            if n in (4,9):
                await espera(min(15*2**n,3600))
        # Dado por perdido: ni llegando la hora
        await toca()
        await asyncio.sleep(2.5)
        await van(12)
        # «Reintentar» lo vuelve a poner en la cola, y la cuenta empieza de nuevo
        averia(None)
        await x.api(pau,"POST",r+"/reintentar",{},200)
        await van(13)
        await fila("enviada")
        n=13
        # Lo que puede ser pasajero se repite sin que nadie pulse nada
        for nota,cual in enumerate(("429","503","mudo"),1):
            averia(cual)
            await pon(nota)
            n+=1
            await van(n)
            await fila("espera","No ha llegado")
            averia(None)
            await toca()
            n+=1
            await van(n)
            await fila("enviada")
        # Lo que Moodle rechaza no se repite solo
        for nota,(cual,dice) in enumerate((("403","no deja poner notas"),("404","ya no existe")),5):
            averia(cual)
            await pon(nota)
            n+=1
            await van(n)
            await fila("fallo",dice)
            averia(None)
            await toca()
            await asyncio.sleep(2.5)
            await van(n)
        await x.tablas()


async def plugin(cliente):
    """Lo que pide Moodle de servidor a servidor, y los pases con que abre los escritorios."""
    async with dos(cliente,PUERTO+70) as x:
        await x.conecta_plugin()
        await x.pide("estado",estado=200)
        await x.pide("plantillas",estado=200)
        await x.pide("escritorios",yo(plantilla=""),200)
        for _ in range(2):
            await x.pide("preparar",yo(plantilla="base"),200)
        for p in ("base","otra","",None,5,[]):
            await x.pide("escritorios",yo(plantilla=p),200)
        for p in ("nada","sin-plantilla",None,5):
            await x.pide("preparar",yo(plantilla=p),404)
        for que in ("entregar","entrega","entrada"):
            for p in ("x",None,5,P,"a"*36):
                await x.pide(que,yo(peticion=p))
        for d in (dict(peticiones=["x"]),dict(peticiones="x"),dict(peticiones=None),{},[],"x"):
            await x.pide("soltar",d,200)
        for que in ("borrar","Estado","%65stado"):
            await x.pide(que)
        for p in (dict(id="10",rol="admin"),dict(id="10",rol="docente"),dict(id=10,rol="alumno"),dict(id="1 OR 1",rol="alumno"),dict(id="1"*19,rol="alumno"),dict(id="١",rol="alumno"),"10",None,[]):
            for que in ("preparar","escritorios","entregar"):
                await x.pide(que,dict(persona=p,plantilla="base"),403)
        # Pases
        await x.pide("preparar",yo("11",plantilla="base"),200)
        l=[d["escritorios"][0]["id"] for d in await x.pide("escritorios",yo(),200)]
        await x.pide("entrada",lambda n:yo("11",escritorio=l[n]),404)
        await x.pide("entrada",yo(escritorio="e"),404)
        async def pase():
            return [d["pase"] for d in await x.pide("entrada",lambda n:yo(escritorio=l[n]),200)]
        f,c=await pase(),Navegador()
        for q in (lambda n:f[n],lambda n:"//malo.test",lambda n:"",lambda n:"a"*31,lambda n:"a"*129,lambda n:"a"*32+"\n"):
            await x.cada(c,"GET","/moodle/entrar",lambda n:{"params":dict(pase=q(n))},303)
        await x.cada(c,"GET","/moodle/entrar",estado=303)
        for _ in range(2):
            await x.api(c,"POST","moodle/pase/ver",lambda n:dict(pase=f[n]),200)
        for r in ("moodle/pase/ver","moodle/pase"):
            await x.api(c,"POST",r,lambda n:dict(pase=f[n]),403,{"Origin":"https://malo.test"})
            for d in ({},dict(pase=5),dict(pase="x"),[]):
                await x.api(c,"POST",r,d)
        await x.api(c,"POST","moodle/pase",lambda n:dict(pase=f[n]),200)
        await x.api(c,"GET","yo",estado=200)
        await x.api(c,"POST","moodle/pase",lambda n:dict(pase=f[n]),403)
        f=await pase()
        assert (await x.api(c,"POST","moodle/pase/ver",lambda n:dict(pase=f[n]),200))[0]["dentro"]
        await x.vuelve()
        i=x.id("10")
        for sql in ("rol='gestor'","rol='docente'","rol='alumno',categoria='otra'","categoria='general',activa=0"):
            await x.ambos(f"UPDATE personas SET {sql} WHERE id={i}")
            for r in ("moodle/pase/ver","moodle/pase"):
                await x.api(c,"POST",r,lambda n:dict(pase=f[n]))
            await x.pide("escritorios",yo())
            f=["x"*43]*2
        await x.ambos(f"UPDATE personas SET activa=1 WHERE id={i}")
        # Un techo de alumnado: quien corrige tiene cuenta de alumno
        await x.api("admin","POST",lambda n:f"/api/lti/plataformas/{x.plat[n]}",lambda n:{**x.cfg(n),"docentes":False},200)
        await x.pide("entrada",yo("20","docente",peticion="x"),404)
        await x.ambos("DELETE FROM compartido","INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla','base','categoria','otra')")
        await x.pide("plantillas",estado=200)
        await x.pide("preparar",yo("30",plantilla="base"),404)
        await x.tablas()


async def firmas(cliente):
    """Sin una firma buena, reciente y sin usar no se contesta nada, y no se dice por qué."""
    async with dos(cliente,PUERTO+80) as x:
        await x.conecta_plugin()
        u=secrets.token_hex(16)
        await x.pide("estado",estado=200,unica=u)
        for d in (dict(unica=u),dict(secreto="x"*43),dict(secreto=""),dict(conexion="moodle-000000000000"),dict(conexion=""),dict(ruta="/api/moodle/v1/plantillas"),dict(enviado=b'{"a":1}'),dict(antes=61),dict(antes=-62),dict(fecha="1e9"),dict(fecha="+5"),dict(unica="a"),dict(unica="A"*32),dict(firma=""),dict(firma="zz"),
                  dict(pedida="/api/moodle/v1/estado?a=1")):
            await x.pide("estado",estado=401,**d)
        await x.pide("estado",estado=200,pedida="/api/moodle/v1/estado?a=%31",ruta="/api/moodle/v1/estado?a=%31")
        await x.ambos("DELETE FROM lti_usados WHERE 0")
        x.mod.p.freno.acierto("ip:plugin:127.0.0.1")
        viejo=[c["secreto"] for c in x.con]
        await x.conecta_plugin()
        await x.pide("estado",estado=401,secreto=lambda n:viejo[n])
        await x.api("admin","POST",lambda n:f"/api/lti/plataformas/{x.plat[n]}",lambda n:{**x.cfg(n),"activa":False},200)
        await x.pide("estado",estado=401)
        await x.api("admin","POST",lambda n:f"/api/lti/plataformas/{x.plat[n]}",lambda n:x.cfg(n),200)
        await x.pide("estado",estado=200)
        await x.api("admin","DELETE",lambda n:f"/api/lti/plataformas/{x.plat[n]}/plugin",estado=200)
        for s in (None,""):
            await x.pide("estado",estado=401,**({} if s is None else dict(secreto=s)))
        for _ in range(40):
            try:
                await x.pide("estado",estado=401)
            except AssertionError as err:
                assert "429" in str(err),err
                break
        else:
            raise AssertionError("no frena")
        await x.tablas(salvo=("usados",))


async def entregar(cliente):
    """La máquina entregada: su recibo, la copia para corregirla, y cuándo se borra."""
    async with dos(cliente,PUERTO+90) as x:
        await x.conecta_plugin()
        for s in ("10","11"):
            await x.pide("preparar",yo(s,plantilla="base"),200)
        l=[d["escritorios"][0]["id"] for d in await x.pide("escritorios",yo(),200)]
        x.escribe(l,b"apuntes")
        ayer=int(time.time())-86400
        d=lambda **m:lambda n:{**yo(peticion=P,escritorio=l[n],titulo="Servidor web",solicitada=ayer),**m}
        await x.pide("entregar",d(**yo("11")),404)
        for _ in range(2):
            # Python copia por detrás: lo que se contesta antes de acabar depende de quién llegue primero
            for n in (0,1):
                r=await x.cruda_plugin(n,"entregar",d()(n))
                assert r["estado"] in ("guardando","guardada"),(n,r)
            await x.reposo()
            r=await x.guardada(P)
        assert len(r[0]["huella"])==64 and r[0]["huella"]==r[1]["huella"] and r[1]["congelada"]>ayer and r[1]["se_borra"]>time.time(),r
        await x.pide("entregar",d(**yo("11")),404)
        await x.vuelve(salvo=("usados",))
        async def da(p,estado="guardada",**m):
            for n in (0,1):
                r=await x.cruda_plugin(n,"entregar",d(peticion=p,**m)(n))
                assert "estado" in r,(n,r)
            await x.reposo()
            return await x.guardada(p,estado)
        x.escribe(l,b"apuntes cambiados")
        assert (await da(Q,tarea="7",intento=1))[1]["huella"]!=r[1]["huella"]
        await da(R,tarea="7",intento=2,titulo=5,solicitada="x")
        # La abre quien corrige, y no se ve de quién es
        c=Navegador()
        for m in (yo("20","docente",peticion=P,rotulo="Participante 7"),yo("20","docente",peticion=P),yo("10","docente",peticion=Q)):
            f=await x.pide("entrada",m,200)
        f=await x.pide("entrada",yo("20","docente",peticion=P,rotulo="<b>"+"a"*70),200)
        await x.api(c,"POST","moodle/pase",lambda n:dict(pase=f[n]["pase"]),200)
        assert b"Ana" not in json.dumps((await x.cruda(1,c,"GET","/api/estado"))[2]["escritorios"]).encode()
        await x.pide("entrada",yo("20","docente",peticion="nada"),404)
        # Otra conexión ni la ve ni la borra
        mia,plat=x.con,x.plat
        await x.conecta(cliente="otro")
        await x.conecta_plugin()
        await x.pide("entrega",dict(peticion=P),404)
        await x.pide("soltar",dict(peticiones=[P]),200)
        x.con,x.plat=mia,plat
        await x.guardada(P)
        await x.vuelve(salvo=("usados",))
        # El mismo sitio: la nueva sustituye a la anterior cuando está guardada
        S=P.replace("0b0e","3b0e")
        await da(S,tarea="7",intento=1)
        await TAREA(x.mod)
        await x.ambos("DELETE FROM lti_usados WHERE 0")       # Rust barre al empezar y cada diez segundos
        for _ in range(130):
            if (await x.cruda_plugin(1,"entrega",dict(peticion=Q))).get("error"):
                break
            await asyncio.sleep(.1)
        for p,s in ((P,200),(Q,404),(R,200),(S,200)):
            await x.pide("entrega",dict(peticion=p),s)
        await x.pide("soltar",dict(peticiones=[P,"x",None,5]),200)
        await x.pide("entrega",dict(peticion=P),404)
        # Encendida: se para, se copia y sigue
        await x.api("admin","POST",lambda n:f"/api/escritorios/{l[n]}/encender",{})
        T=P.replace("0b0e","4b0e")
        await da(T)
        # Lo que no se puede guardar deja el escritorio como estaba
        (x.x.datos/"discos-de-prueba"/f"vdi-{l[1]}-g1.qcow2").unlink()
        x.x.motor.fallar="capa"
        await da(U:=P.replace("0b0e","5b0e"),"fallo")
        x.x.motor.fallar=None
        await x.reposo()
        await x.pide("escritorios",yo(),200)
        # Los discos de lo borrado: Python los quita ya; en Rust los recoge el repaso del almacén, que puede pasar en cualquier momento
        await x.tablas(salvo=("usados","sobrantes"))
        quedan={f for y in x.a.todos("SELECT disco FROM maquinas_entregadas") for f in y.values()}
        assert len(quedan)==3,quedan
        with closing(sqlite3.connect(x.x.datos/"portal.db")) as db:
            todos,de_entregas=db.execute("SELECT count(*),count(CASE WHEN volumen LIKE '%-%-e%' THEN 1 END) FROM sobrantes WHERE volumen NOT IN(SELECT disco FROM maquinas_entregadas)").fetchone()
        # Con dos guiones: el identificador de un escritorio también puede empezar por «e»
        hay=len(list((x.x.datos/"discos-de-prueba").glob("*-*-e*.qcow2")))
        assert todos==de_entregas<=2 and hay==len(quedan)+de_entregas,(todos,de_entregas,hay,quedan)


async def interrumpida(cliente):
    """Lo que quedó a medias al caer el portal se acaba al volver, y con tres caídas se deja. Si falla el apunte, no queda nada."""
    async with dos(cliente,PUERTO+100) as x:
        await x.conecta_plugin()
        await x.pide("preparar",yo(plantilla="base"),200)
        l=[d["escritorios"][0]["id"] for d in await x.pide("escritorios",yo(),200)]
        x.escribe(l,b"apuntes")
        ruta=x.x.datos/"portal.db"
        t=time.time()
        async def a_medias(peticion,intentos,estado,viva):
            await x.x.proceso.__aexit__(None,None,None)
            with closing(sqlite3.connect(ruta)) as db, db:
                db.execute("INSERT INTO maquinas_pedidas(id,titulo,tipo,valor,para,categoria,creado,repetir) VALUES(?,'A','moodle',?,'Aula','general',?,0)",(peticion,peticion,t))
                db.execute("INSERT INTO lti_entregas VALUES(?,?,?,?,'',?,0)",(peticion,x.plat[1],peticion,x.id("10"),t))
                db.execute("INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,viva,intentos) VALUES(?,?,?,'alumno',?,?,?)",(peticion,x.id("10"),l[1],t,viva,intentos))
                db.execute("UPDATE escritorios SET estado=? WHERE id=?",(estado,l[1]))
            x.x.proceso=directo_solo.rust(x.x.datos)
            await x.x.enciende()
            for _ in range(100):
                r=await x.cruda_plugin(1,"entrega",dict(peticion=peticion))
                if r["estado"]!="guardando":
                    return r
                await asyncio.sleep(.05)
        assert (await a_medias(P,1,"copiando",1))["estado"]=="guardada"
        assert (await x.cruda_plugin(1,"escritorios",yo()))["escritorios"][0]["encendido"]        # estaba encendida al entregar
        r=await a_medias(Q,3,"copiando",0)
        assert (r["estado"],r["motivo"])==("fallo","El portal se ha interrumpido varias veces al guardarla. No se ha entregado nada."),r
        # Sin apunte en el registro no hay cambio
        await x.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
            mira=lambda:[db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("lti_plataformas","lti_entregas","maquinas_pedidas","maquinas_turno","personas","escritorios","lti_identidades")]
            antes=mira()
        x.x.proceso=directo_solo.rust(x.x.datos)
        await x.x.enciende()
        for m,r,d in (("POST","lti/plataformas",{**x.cfg(1),"cliente":"nuevo"}),("DELETE",f"lti/plataformas/{x.plat[1]}",None),("DELETE",f"lti/plataformas/{x.plat[1]}/cuentas/{x.id('10')}",None),("POST",f"lti/plataformas/{x.plat[1]}/plugin",{}),("DELETE",f"lti/plataformas/{x.plat[1]}/plugin",None)):
            s=await x.cruda(1,"admin",m,"/api/"+r,json=d)
            assert s[0]==500,(m,r,s)
        for que,d in (("preparar",yo("40",plantilla="base")),("entregar",yo(peticion=R,escritorio=l[1],titulo="A")),("soltar",dict(peticiones=[P]))):
            r=await x.x.cliente.post(x.x.urls[1]+"/api/moodle/v1/"+que,data=b"{}")
            assert r.status==401
            try:
                r=await x.cruda_plugin(1,que,d)
                assert r.get("error") and "pase" not in r,(que,r)
            except aiohttp.ContentTypeError:
                pass
        await x.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(ruta)) as db:
            assert [db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("lti_plataformas","lti_entregas","maquinas_pedidas","maquinas_turno","personas","escritorios","lti_identidades")]==antes
            assert not db.execute("SELECT * FROM lti_entregas WHERE soltada=1").fetchall()


async def practica(cliente):
    """La nota que se publica en «Prácticas» llega a la tarea enlazada, y al retirarla se quita."""
    def inicio(a):
        t=time.time()
        crit=json.dumps([dict(id="c1",texto="Hay grupo",puntos=5,pista="",oculto=False,comprobacion=dict(tipo="grupo",grupo="dos"))])
        for i in ("pr","otra"):
            a.hacer("INSERT INTO practicas(id,titulo,plantilla,criterios,autor,creado,cambiado) VALUES(?,'Grupos','base',?,3,?,?)",i,crit,t,t)
    async with dos(cliente,PUERTO+110,inicio) as x:
        await x.alta(sub="20",rol=DOCENTE,nombre="Pau Docente")
        await x.ambos(("UPDATE practicas SET autor=?",x.id("20")))
        pr=await x.enlaza("practica","pr")
        ana,_=await x.alta(pupitre=pr,enlace="82")
        await x.alta(sub="11",nombre="Berta",pupitre=pr,enlace="82")
        i,j=x.id("10"),x.id("11")
        await x.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(x.x.datos/"portal.db")) as db:
            rep,des=zip(*(tuple(y.execute("SELECT id,despliegue FROM practica_repartos").fetchone()) for y in (x.a.db,db)))
        x.x.proceso=directo_solo.rust(x.x.datos)
        await x.x.enciende()
        r=lambda que:lambda n:f"/api/repartos/{rep[n]}/{que}"
        async def nota(p,v,com=""):
            await x.api("admin","POST",r("aprobar"),dict(persona=p,nota=v,comentario=com),200)
            await publica([p])
        async def publica(l,que="publicar",estado=200,llega=True):
            antes=len(x.o[0].pedidas)
            await x.api("admin","POST",r(que),dict(personas=l),estado)
            await x.reposo()
            assert (len(x.o[0].pedidas)>antes)==llega,(que,l)
            for _ in range(120):
                if len(x.o[1].pedidas)>=len(x.o[0].pedidas):
                    break
                await asyncio.sleep(.05)
            x.iguales([o.pedidas for o in x.o],(que,l))
        await publica([i],estado=409,llega=False)
        await nota(i,7.456," Bien\nhecho ")
        await publica([i],estado=409,llega=False)
        await nota(j,0)
        await nota(i,9)
        await x.api(ana,"GET","repartos/mios",estado=200)
        await publica([i],"retirar")
        await publica([i],"retirar",llega=False)
        assert [[z[-1].get("scoreGiven") for z in o.notas.values()] for o in x.o]==[[None,0]]*2 or [[z[-1].get("scoreGiven") for z in o.notas.values()] for o in x.o]==[[0,None]]*2,[o.notas for o in x.o]
        # Que falle la cola del aula virtual no impide publicarla aquí
        await x.ambos("CREATE TRIGGER rompe BEFORE UPDATE ON lti_notas BEGIN SELECT RAISE(ABORT,'fallo'); END")
        await x.api("admin","POST",r("aprobar"),dict(persona=i,nota=4),200)
        await publica([i],llega=False)
        await x.ambos("DROP TRIGGER rompe")
        # Dos prácticas en el mismo despliegue: no se sabe de cuál es la columna
        await x.vuelve()
        await x.api("admin","POST","practicas/otra/repartir",lambda n:dict(despliegue=des[n]),201)
        await x.api("admin","POST",r("aprobar"),dict(persona=j,nota=3),200)
        await publica([j],llega=False)
        await asyncio.sleep(2.5)
        await x.tablas()


async def real(cliente):
    """Con libvirt de verdad y su controlador de pruebas, que no sabe copiar discos: la máquina se para, no se entrega nada a medias y vuelve a como estaba."""
    os.environ["PUPITRE_LIBVIRT"],os.environ["VDI_PRUEBA_PRISA"]="test:///default","1"
    async with dos(cliente,PUERTO+120) as x:
        await x.conecta_plugin()
        async def pide(que,d):
            return await x.cruda_plugin(1,que,d)
        async def espera(f):
            for _ in range(300):
                if (v:=await f()):
                    return v
                await asyncio.sleep(.05)
            raise AssertionError("no llega")
        e=lambda:pide("escritorios",yo())
        await pide("preparar",yo(plantilla="base"))
        async def parado():
            l=(await x.cruda(1,"admin","GET","/api/estado"))[2]["escritorios"]
            return next((y for y in l if y["id"]==mia and y["estado"]=="apagado"),None)
        mia=(await e())["escritorios"][0]["id"]
        await espera(parado)
        for n,(pet,viva) in enumerate(((P,False),(Q,True))):
            if viva:
                assert (await x.cruda(1,"admin","POST",f"/api/escritorios/{mia}/encender",json={}))[0]==200
                await espera(lambda:enciende(x,mia))
            await pide("entregar",yo(peticion=pet,escritorio=mia,titulo="A"))
            async def acaba():
                z=await pide("entrega",dict(peticion=pet))
                return z if z["estado"]!="guardando" else None
            z=await espera(acaba)
            assert z["estado"]=="fallo" and "como estaba" in z["motivo"],z
            await espera((lambda:enciende(x,mia)) if viva else parado)
        await asyncio.sleep(2)
        assert await enciende(x,mia)
        await x.x.proceso.__aexit__(None,None,None)
        with closing(sqlite3.connect(x.x.datos/"portal.db")) as db:
            assert not db.execute("SELECT * FROM maquinas_entregadas").fetchall()
            with db:                            # Python no ha hecho nada de esto
                db.execute("DELETE FROM registro WHERE quien='ana.gil' OR que LIKE 'Inicia %'")
            assert not db.execute("SELECT * FROM sobrantes WHERE volumen IN(SELECT volumen FROM escritorios)").fetchall()


async def enciende(x,i):
    l=(await x.cruda(1,"admin","GET","/api/estado"))[2]["escritorios"]
    return next((y for y in l if y["id"]==i and y["estado"] in ("arrancando","listo")),None)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        async def medir(f):
            antes=time.monotonic()
            await f(cliente)
            print(f.__name__,round(time.monotonic()-antes,1),"s")
        await asyncio.gather(*(medir(f) for f in (plataformas,ataques,cuentas,cursos,repaso,contenido,notas,reintentos,plugin,firmas,entregar,interrumpida,practica) if not sys.argv[2:] or f.__name__ in sys.argv[2:]))
        if not sys.argv[2:] or "real" in sys.argv[2:]:
            await medir(real)             # aparte: cambia el motor para todo el proceso


if __name__=="__main__":
    asyncio.run(principal())
