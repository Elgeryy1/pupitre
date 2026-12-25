"""Medios, edición, dueños, portadas y apagado automático frente a Python. Al final se comparan todas las tablas."""
import asyncio
from collections import Counter
from contextlib import closing
import importlib
import io
import json
import mmap
import random
import re
import os
import sqlite3
import time
from xml.etree import ElementTree as ET

import aiohttp
from PIL import Image, ImageChops, ImageStat
from aula_solo import apuntar, examen, gente, quieta, sesiones_de, sin_registro
from solo_base import PROPIAS, portales, rust
from pruebas import test_equipos as doble
from vdi import partes, web
from vdi.motor import CARPETA, xml_dominio
from vdi.partes import equipos

apuntar(equipos.Modulo,"equipos")
# Lo que hacen por su cuenta las demás partes (apagar lo de quien está de baja, comprobaciones…) no es lo que se compara
for n in partes.NOMBRES:
    importlib.import_module("vdi.partes."+n).Modulo.tarea=quieta
equipos.Modulo._limpiar=quieta      # aquí se comparan los sobrantes: no limpia ninguno de los dos
os.environ["VDI_PRUEBA_SIN_ESCOBA"]="1"     # Rust lo haría a los 10 s si la cola ha cambiado, o sea, con la máquina cargada
os.environ["VDI_PRUEBA_CUIDADO_MS"]="86400000"  # y a los 30 s apuntaría «comprobacion» en los ajustes, que aquí se comparan
TODOS=("alumno","docente","gestor","admin","codo","ajena","libre","suelto","examinada")
CABECERAS=(*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie","Location")
ISO=doble.ISO


class Motor(doble.Motor):
    def ruta_disco(self,n): return f"{CARPETA}/{n}"
    def xml(self,e):
        e={**e,"solo_ver":True}
        base=None if e["plantilla"]=="sin-plantilla" else f"{CARPETA}/vdi-base"
        r=ET.fromstring(xml_dominio(e,f"{self.prefijo}-{e['id']}-g{e['generacion']}",self.ruta_disco(e["volumen"]),base))
        for f in self.adornos:
            f(e,r)
        return ET.tostring(r,encoding="unicode")


class Almacen(doble.Almacen):
    def __init__(self,m,firmware):
        super().__init__(m)
        self.firmware=firmware
    def crudo(self,n,tam,lectura=False):
        # Sin ocupar lo que no se escribe: «cupo» apalabra varios discos de 1 GiB, y cada proceso llegaba a 4,5 GB de memoria.
        self.v[n]=mmap.mmap(-1,tam,mmap.MAP_PRIVATE) if tam else bytearray()
        self.m.discos.add(n)


def inicio(a):
    gente(a)
    q=a.equipos
    q.t=Almacen(q.m,q.t.firmware)
    for i,tipo,dueno,estado,origen in (("iso1","iso",3,"listo",""),("iso2","iso",1,"listo",""),("iso3","iso",2,"listo",""),("fd1","disquete",3,"listo",""),("fd2","disquete",3,"listo",""),
            ("fd3","disquete",3,"listo",""),("sube","iso",3,"subiendo",""),("mal","iso",3,"error","https://ejemplo.invalid/a.iso"),("huerfano","iso",None,"listo",""),("vieja","iso",5,"listo","")):
        a.hacer("INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,recibido,estado,origen,archivo,dueno,creado,tocado) VALUES(?,?,'d',?,?,100000,?,?,?,'a.iso',?,1,?)",
                i,"Medio "+i,tipo,"vdi-medio-"+i,0 if estado=="subiendo" else 100000,estado,origen,dueno,time.time())
    for m,con,valor in (("iso1","todos",""),("fd1","grupo","general/A"),("iso2","categoria","otra")):
        a.hacer("INSERT INTO compartido VALUES('medio',?,?,?)",m,con,valor)
    for e,m,n in (("e","iso1",0),("e","iso2",1),("m","fd1",0),("s","iso3",0)):
        a.hacer("INSERT INTO escritorio_medios VALUES(?,?,?)",e,m,n)


def cosas(a):
    """Lo que cuelga de un escritorio y se pierde al cambiar de dueño."""
    a.hacer("UPDATE categorias SET nombre=nombre")
    for n,(e,p) in enumerate((("e",4),("f",4),("m",3),("g",5),("l",6)),1):
        r=a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) VALUES('Red','personal',?,'general',?,1)",p,f"10.9.{n}.0/24").lastrowid
        g=a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,creado) VALUES('Aula','grupo',?,'general','A',?,1)",p,f"10.8.{n}.0/24").lastrowid
        for orden,x in enumerate((r,g)):
            a.hacer("INSERT INTO tarjetas(escritorio,red,orden,numero) VALUES(?,?,?,?)",e,x,orden,orden+2)
            a.hacer("INSERT INTO enchufes VALUES(?,?,?,?)",20000+x,e,x,"52:54:00:00:00:%02x"%x)
        a.hacer("INSERT INTO enlaces VALUES(?,?,0,NULL,1)",e,"huella-"+e)
        a.hacer("INSERT INTO web_compartida VALUES(?,80,1,1)",e)
        a.hacer("INSERT INTO web_puertos VALUES(?,80,?,'s',1)",e,30000+r)
        a.hacer("INSERT INTO usa(escritorio,recurso) VALUES(?,'r')",e)
        a.hacer("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(?,?,?)",p,e,time.time()-7200)
        for quien,objeto in ((p,e),(1,e),(p,"s")):
            a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','r','Aula',?,'general','escritorio',?,1,4000000000,4000000060,1,0)",quien,objeto)
        a.hacer("INSERT INTO tareas(id,titulo,carpeta,autor,creado,recoge) VALUES(?,'T','T',3,?,1)","t"+e,time.time())       # un borrador de más de un día se descarta
        a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES(?,?,?,'N','u','A')","t"+e,e,p)
    a.hacer("UPDATE examen_puestos SET bloqueado=1")


class Par:
    """La misma petición a los dos portales. Los nombres que inventa cada uno se cambian por el de la prueba."""
    def __init__(self,cliente,a,original,base,datos,sesiones):
        self.cliente,self.a,self.datos,self.sesiones=cliente,a,datos,sesiones
        self.urls,self.ids,self.vistos=(original,base),({},{}),Counter()

    def quitar(self,lado,s):
        for nombre,i in self.ids[lado].items():
            s=s.replace(i,f"‹{nombre}›")
        return s

    async def uno(self,lado,rol,metodo,ruta,datos,crudo):
        def poner(s):
            for nombre,i in self.ids[lado].items():
                s=s.replace(f"‹{nombre}›",i)
            return s
        url=self.urls[lado]
        h={"Origin":url,"Cookie":"vdi_sesion="+self.sesiones[rol]}
        if crudo is not None:
            cuerpo=dict(data=crudo)
        elif datos is not None:
            cuerpo=dict(data=poner(json.dumps(datos,ensure_ascii=False)))
            h["Content-Type"]="application/json"
        else:
            cuerpo={}
        async with self.cliente.request(metodo,url+"/api/"+poner(ruta),headers=h,**cuerpo) as r:
            dato=await r.read()
            if r.content_type=="application/json":
                dato=json.loads(self.quitar(lado,dato.decode()))
            return r.status,{k:r.headers.getall(k,[]) for k in CABECERAS},dato

    async def __call__(self,rol,metodo,ruta,datos=None,estado=None,crudo=None,guarda=None,parecido=None):
        py,rs=[await self.uno(n,rol,metodo,ruta,datos,crudo() if callable(crudo) else crudo) for n in (0,1)]
        if guarda and py[0]==rs[0]==201:
            for n,x in ((0,py),(1,rs)):
                self.ids[n][guarda]=x[2].pop("id")
                assert re.fullmatch("[0-9a-f]{12}",self.ids[n][guarda])
        for x in (py[2],rs[2]):
            if isinstance(x,dict) and isinstance(x.get("creado"),float):
                assert x["creado"]==1 or abs(x.pop("creado")-time.time())<60
        if parecido:
            assert py[:2]==rs[:2],(ruta,rol,py[:2],rs[:2])
            parecido(py[2],rs[2])
        else:
            assert py==rs and (py[0]<500 or py[0]==507),(metodo,ruta,rol,datos,py,rs)
        assert not estado or py[0]==estado,(ruta,rol,datos,py)
        self.vistos[py[0]]+=1
        return py[2]

    def tablas(self):
        """Todas, menos las que cada portal escribe por su cuenta. Las horas de ahora mismo solo tienen que serlo."""
        ahora=time.time()
        def valor(lado,x):
            if isinstance(x,(int,float)) and abs(x-ahora)<3600:
                return "ahora"
            return re.sub(r"-d[0-9a-f]{6}\.qcow2","-d‹›.qcow2",self.quitar(lado,x)) if isinstance(x,str) else x
        with closing(sqlite3.connect(self.datos/"portal.db")) as db:
            nombres=[f[0] for f in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT IN('sesiones','accesos','plazos','muestras','cuidado_discos','cuidado_plantillas') ORDER BY 1") if f[0] not in PROPIAS]
            assert len(nombres)>50
            for t in nombres:
                py,rs=([tuple(valor(n,x) for x in f) for f in bd.execute(f"SELECT * FROM {t} ORDER BY rowid")] for n,bd in enumerate((self.a.db,db)))
                if t=="ajustes":    # el puerto del conmutador de cada uno
                    py,rs=([("conmutador","‹›") if f[0]=="conmutador" else f for f in l] for l in (py,rs))
                if t!="registro":
                    py,rs=sorted(py,key=repr),sorted(rs,key=repr)
                assert py==rs,(t,[x for x in zip(py,rs) if x[0]!=x[1]][:3],len(py),len(rs))
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


class abiertos:
    def __init__(self,cliente,preparar):
        self.cliente,self.preparar=cliente,preparar
    async def __aenter__(self):
        extra={}
        def todo(a):
            self.preparar(a)
            sesiones_de(a,extra)
            a.equipos.m.discos|={f[0] for f in a.db.execute("SELECT volumen FROM escritorios UNION SELECT volumen FROM medios UNION SELECT volumen FROM plantillas")}
            a.equipos.m.vivos|={f[0] for f in a.db.execute("SELECT uuid FROM escritorios WHERE estado='listo'")}
        self.p=portales(todo,Motor())
        a,original,datos,sesiones=await self.p.__aenter__()
        sesiones.update(extra)
        self.r=rust(datos)
        self.par=Par(self.cliente,a,original,await self.r.__aenter__(),datos,sesiones)
        return self.par
    async def __aexit__(self,tipo,*x):
        await self.r.__aexit__(None,None,None)
        try:
            if not tipo:
                self.par.tablas()
        finally:
            await self.p.__aexit__(None,None,None)


def sin_borrar(a):
    inicio(a)
    a.hacer("DELETE FROM despliegues WHERE borrando=1")     # Rust lo termina de eliminar al abrir


async def medios(cliente):
    async with abiertos(cliente,sin_borrar) as pide:
        base=dict(nombre="Debian",tipo="iso",tam=len(ISO),archivo="d.iso")
        malos=[dict(nombre=x) for x in ("",None,5,"a"*61,"a\u0007")]+[dict(detalle=x) for x in ("a"*256,5,[],None,"ok")]+[dict(tipo=x) for x in (None,"cd",[],5)]
        malos+=[dict(tam=x) for x in (0,-1,None,"5",True,1.5,40959,40960,2**33*2,12*2**30+1,2**63)]+[dict(tipo="disquete",tam=x) for x in (1474560,1474561,40960)]
        malos+=[dict(url=x) for x in (5,"http://a.es/x","https://127.0.0.1/x","https://a.es:8443/x","https://u@a.es/x","https://10.0.0.1/","https://[::1]/","ftp://x","x"*3000)]+[dict(url=""),dict(archivo=5),dict(archivo="ñ"*300)]
        for n,x in enumerate(malos):
            await pide("docente","POST","medios",{**base,**x},guarda=f"malo{n}")
        await pide("docente","POST","medios",[],estado=400)
        for rol in TODOS:
            await pide(rol,"POST","medios",base,guarda="de-"+rol)
        # Quién los ve y qué puede hacer con ellos
        todos=("iso1","iso2","iso3","fd1","sube","mal","huerfano","vieja","nada","‹de-docente›","‹de-admin›")
        for rol in TODOS:
            for m in todos:
                await pide(rol,"GET","medios/"+m)
                await pide(rol,"PUT",f"medios/{m}/datos?desde=5",crudo=b"x")
                for que,d in (("editar",dict(nombre="Otro "+rol,detalle="z")),("editar",{}),("compartir",dict(lista=[dict(con="grupo",valor="general/A")])),("compartir",dict(lista=5)),
                        ("dueno",dict(dueno=azar.choice((1,2,3,7)))),("dueno",dict(dueno=4)),("dueno",dict(dueno=True)),("detener",{}),("nada",{})):
                    await pide(rol,"POST",f"medios/{m}/{que}",d)
                if m!="mal":
                    await pide(rol,"POST",f"medios/{m}/reintentar",{})
        # Subida por trozos
        async def subir(m,trozos,rol="docente"):
            desde=0
            for t in trozos:
                r=await pide(rol,"PUT",f"medios/‹{m}›/datos?desde={desde}",crudo=t)
                desde=r.get("recibido",desde)
            return r
        for n,(tipo,dato,cortes,queda) in enumerate((("iso",ISO,(),"listo"),("iso",ISO,(1,),"listo"),("iso",ISO,(40959,),"listo"),("iso",ISO,(40960,),"listo"),("iso",ISO,(32770,50000),"listo"),
                ("iso",b"<"*len(ISO),(50000,),""),("iso",b"<"*len(ISO),(100,),""),("iso",b"QFI\xfb"+ISO[4:],(),""),("iso",ISO[:32769]+b"BEA01"+ISO[32774:],(),"listo"),("iso",ISO[:40960],(),"listo"),
                ("iso",ISO+bytes(3*2**20),(2**20,2**21+5),"listo"),("disquete",bytes(1474560),(5,),"listo"),("disquete",b"KDMV"+bytes(1474556),(700000,),""),("disquete",b"conectix"+bytes(163832),(),""))):
            await pide("docente","POST","medios",dict(nombre=f"S{n}",tipo=tipo,tam=len(dato)),guarda=f"s{n}",estado=201)
            c=(0,*cortes,len(dato))
            r=await subir(f"s{n}",[dato[x:y] for x,y in zip(c,c[1:])])
            assert bool(queda)==bool(r.get("listo")),(n,r)
            await pide("docente","GET",f"medios/‹s{n}›",estado=200 if queda else 404)
            await pide("docente","PUT",f"medios/‹s{n}›/datos?desde=0",crudo=dato[:5])
        await pide("docente","POST","medios",dict(nombre="P",tipo="iso",tam=len(ISO)),guarda="p",estado=201)
        for q in ("","?desde=","?desde=-1","?desde=1","?desde=٠","?desde=0000000000000000","?desde=00&desde=5","?desde=+0","?otra=0"):
            await pide("docente","PUT","medios/‹p›/datos"+q,crudo=b"")
            if q!="?desde=00&desde=5":
                await pide("docente","PUT","medios/‹p›/datos"+q,crudo=b"x")
        await pide("docente","PUT","medios/‹p›/datos?desde=0",crudo=ISO+b"x",estado=413)
        async def sin_largo():
            yield b"abc"
        await pide("docente","PUT","medios/‹p›/datos?desde=0",crudo=sin_largo,estado=413)
        # Dos largos a la vez: el servidor HTTP quita el anunciado, así que cuenta como subida sin tamaño
        i,url=pide.ids[1]["p"],pide.urls[1]
        u=aiohttp.client.URL(url)
        lee,escribe=await asyncio.open_connection(u.host,u.port)
        escribe.write(f"PUT /api/medios/{i}/datos?desde=0 HTTP/1.1\r\nHost: {u.authority}\r\nOrigin: {url}\r\nCookie: vdi_sesion={pide.sesiones['docente']}\r\n"
                      "Content-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\na\r\n0123456789\r\n0\r\n\r\n".encode())
        linea=await asyncio.wait_for(lee.readline(),20)
        escribe.close()
        assert linea.split()[1]==b"413",linea
        await pide("docente","PUT","medios/‹p›/datos?desde=0",crudo=ISO[:70000],estado=200)
        await pide("gestor","PUT","medios/‹p›/datos?desde=0",crudo=ISO,estado=409)
        await pide("gestor","PUT","medios/‹p›/datos?desde=70000",crudo=ISO[70000:],estado=200)
        # Descargas: sin red, porque ese nombre no existe
        async def espera(m,estado):
            for lado in (0,1):
                for _ in range(100):
                    x=(await pide.uno(lado,"docente","GET","medios/"+m,None,None))[2]
                    if x["estado"]==estado:
                        break
                    await asyncio.sleep(.05)
                assert x["estado"]==estado,x
        await pide("docente","POST","medios",dict(nombre="De red",tipo="iso",tam="da igual",url="https://ejemplo.invalid/x.iso?a=1",archivo="z"),guarda="red",estado=201)
        await pide("docente","GET","medios/‹red›",estado=200)
        await pide("docente","PUT","medios/‹red›/datos?desde=0",crudo=b"x",estado=409)
        for _ in range(2):
            await pide("docente","POST","medios/‹red›/reintentar",{},estado=409)
            await pide("docente","POST","medios/‹red›/detener",{},estado=200)
            await espera("‹red›","error")
            assert (await pide("docente","GET","medios/‹red›"))["aviso"]=="Descarga detenida."
            await pide("docente","POST","medios/‹red›/reintentar",{},estado=200)
        await pide("docente","POST","medios/mal/reintentar",{})
        for rol in ("alumno","codo","ajena"):
            await pide(rol,"DELETE","medios/‹red›")
        await pide("docente","DELETE","medios/‹red›",estado=200)
        await pide("docente","DELETE","medios/‹red›",estado=404)
        await pide("admin","DELETE","medios/mal")
        for rol in TODOS:
            for m in todos:
                await pide(rol,"DELETE","medios/"+m)
        assert set(pide.vistos)>={200,201,400,403,404,409,413,415},pide.vistos


async def cupo(cliente):
    """Lo que ya está apalabrado cuenta, y las cuotas también."""
    def pocos(a):
        sin_borrar(a)
        a.hacer("UPDATE medios SET tam=70000000000 WHERE id='sube'")
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",'{"medios":10}')
    async with abiertos(cliente,pocos) as pide:
        for n in range(8):
            await pide("docente","POST","medios",dict(nombre="M",tipo="iso",tam=2**30),guarda=f"c{n}")
        await pide("admin","POST","medios",dict(nombre="M",tipo="iso",tam=11*2**30),estado=507)
        for n in range(3):
            await pide("admin","POST",f"medios/iso{n+1}/dueno",dict(dueno=3))
        await pide("docente","POST","medios",dict(nombre="M",tipo="iso",url="https://ejemplo.invalid/"),estado=409)


VALORES=dict(nombre=("Uno","Uno","Dos ñ","",None,5,"a"*40,"a"*41," x "),detalle=("","hola",None,5,"a"*256),ram=(1024,2048,4096,8192,1000,None,"1024"),cpu=(1,2,4,3,0,None,"2"),
    red=("internet","aislada","otra",None,[]),arranque=("disco","cd","red",None),video=("virtio","vga","qxl","x",5),disco_bus=("virtio","sata","ide",[]),tarjeta_red=("virtio","e1000e","e1000",None),
    medios=([],["iso1"],["iso2"],["iso1","fd1"],["fd1","fd2"],["fd1","fd2","fd3"],["iso3"],["iso1","iso1"],["sube"],["nada"],[5],None,"iso1",["iso1","iso2","iso3","fd1","fd2"],["huerfano"],["vieja"]),
    disco2=(0,0,10,20,200,201,-1,None,"5",True,1.0),temporal=(True,False,None,1),servidor=(True,False,0),apagar_tras=(0,10,10080,9,10081,None,"10",30.0,True),apagar_inactivo=(0,15,5,None),otra=(1,))


async def edicion(cliente,semilla):
    azar=random.Random(semilla)
    def listo(a):
        inicio(a)
        examen(a)
        for ambito,clave,d in (("persona","4",dict(disco=60,escritorios=3,temporales=1)),("limite-grupo","general/A",dict(disco=230)),("limite-categoria","otra",dict(temporales=0,escritorios=1))):
            if semilla%2:
                a.hacer("INSERT INTO cuotas VALUES(?,?,?)",ambito,clave,json.dumps(d))
        a.hacer("UPDATE escritorios SET estado='error',encendido=5 WHERE id IN('l','f')")
        a.hacer("UPDATE escritorios SET estado='apagado' WHERE id IN('x','y','m','o')")
        a.hacer("UPDATE escritorios SET disco2='vdi-segundo',disco2_gb=30 WHERE id IN('e','m')")
    async with abiertos(cliente,listo) as pide:
        for rol in TODOS:
            for e in ("e","f","g","l","m","o","p","s","x","y","b","nada"):
                await pide(rol,"POST","equipos/"+e,{})
                await pide(rol,"POST","equipos/"+e,dict(nombre=e+rol,ram=2048))
        for clave,l in VALORES.items():
            for v in l:
                for rol,e in (("docente","m"),("admin","g"),("alumno","e")):
                    await pide(rol,"POST","equipos/"+e,{clave:v})
        for _ in range(900):
            claves=azar.sample(list(VALORES),azar.choice((1,1,2,2,3,5)))
            # Sobre todo valores buenos, que están delante: si no, casi todo se quedaría en el primer error
            d={k:VALORES[k][min(int(azar.expovariate(.6)),len(VALORES[k])-1)] for k in claves}
            await pide(azar.choice(TODOS+("admin","gestor","docente")*3),"POST","equipos/"+azar.choice("efglmosxyb"),d)
        assert pide.vistos[200]>250,pide.vistos


async def duenos(cliente,cuotas):
    def listo(a):
        inicio(a)
        examen(a)
        cosas(a)
        a.hacer("UPDATE escritorios SET estado='apagado' WHERE id IN('m','l')")
        if cuotas:
            for ambito,clave,d in (("persona","6",dict(escritorios=2,disco=70)),("limite-grupo","general/A",dict(escritorios=7,temporales=1)),("rol","docente",dict(escritorios=3)),("limite-categoria","otra",dict(disco=50))):
                a.hacer("INSERT INTO cuotas VALUES(?,?,?)",ambito,clave,json.dumps(d))
            a.hacer("UPDATE escritorios SET disco_gb=30,temporal=(id IN('e','l','g'))")
    async with abiertos(cliente,listo) as pide:
        for rol in TODOS:
            for nuevo in (None,True,"4",0,99,4.0):
                await pide(rol,"POST","equipos/e/dueno",dict(dueno=nuevo))
        azar=random.Random(cuotas)
        for _ in range(350):
            rol,e,nuevo=azar.choice(TODOS+("admin","gestor","docente")*4),azar.choice('efglmosxybp'),azar.randint(1,10)
            if nuevo==9 and e not in "mlbp":        # la 9 está desactivada: Rust pararía lo que tenga en marcha, y aquí Python tiene callada esa parte
                nuevo=10
            await pide(rol,"POST",f"equipos/{e}/dueno",dict(dueno=nuevo))
        assert pide.vistos[200]>60 and pide.vistos[409],pide.vistos


async def apagado(cliente):
    def listo(a):
        inicio(a)
        examen(a)
        t=time.time()
        a.hacer("INSERT INTO apagados VALUES('general',0,30)")
        a.hacer("UPDATE escritorios SET encendido=?",t-7200)
        a.hacer("UPDATE escritorios SET estado='listo',apagar_tras=10 WHERE id IN('e','g','x')")
        a.hacer("UPDATE escritorios SET servidor=1 WHERE id='s'")
        a.equipos.inicio=t
    async with abiertos(cliente,listo) as pide:
        await asyncio.sleep(1)      # la primera vuelta de Rust es al abrir
        pide.a.equipos._apagados()
        def avisos(py,rs):
            assert isinstance(py,dict)
            rs.pop("boton",None); rs.pop("motivo",None)      # solo Rust dice con qué botón o por qué no
            for x in (py,rs):
                if x.get("apaga"):
                    assert abs(x.pop("apaga")-time.time()-300)<30
            assert py==rs,(py,rs)
        vistos=0
        for rol in TODOS:
            for e in ("e","f","g","l","m","o","p","s","x","y","nada"):
                r=await pide(rol,"GET",f"equipos/{e}/aviso",parecido=avisos)
                vistos+=r.get("por")=="tiempo"
        assert vistos>=5,vistos
        for rol in ("alumno","ajena","docente","examinada","codo","gestor","admin"):
            for e in ("e","f","g","l","m","s","x","nada"):
                await pide(rol,"POST",f"equipos/{e}/seguir",{})
                await pide(rol,"GET",f"equipos/{e}/aviso",parecido=avisos)
        v=(0,10,10080,9,10081,None,"10",True,30.0)
        for rol in TODOS:
            for c in ("general","otra","nada",None,5):
                await pide(rol,"POST","apagado",dict(categoria=c,tras=azar.choice(v[:3]),inactivo=azar.choice(v[:3])))
        for x in v:
            await pide("gestor","POST","apagado",dict(categoria="general",tras=x,inactivo=0))
            await pide("gestor","POST","apagado",dict(categoria="general",tras=10,inactivo=x))


async def definiciones(cliente):
    def listo(a):
        inicio(a)
        examen(a)
        cosas(a)
        a.hacer("INSERT OR IGNORE INTO recursos VALUES('grafica','Gráfica','',1,1,1,1)")
        for n,(so,fw) in enumerate((s,f) for s in ("","linux","win10","win11","winserver") for f in ("bios","uefi","segura")):
            i=f"z{n}"
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,firmware,tpm,disco_bus,tarjeta_red,video,arranque,nvram,disco2,disco2_gb,generacion,visores,limites,windows) "
                "VALUES(?,?,?,?,?,?,4096,?,?,'apagado',0,?,?,?,?,?,?,?,?,?,10,?,?,?,?)",i,f"<Z> & «{n}»",n%3+3,("base","sin-plantilla")[n%2],i,"vdi-"+i,n%4+1,("internet","aislada")[n%3==0],so,fw,n%2,
                ("virtio","sata")[n%2],("virtio","e1000e")[n%3>1],("virtio","vga","qxl")[n%3],("disco","cd")[n%2],"vdi-nv" if fw!="bios" else "","vdi-dos" if n%4==0 else "",n,
                json.dumps([{},dict(pantallas=3,rdp=True),dict(programa=False,navegador=False)][n%3]),["",'{"bajada":10,"iops":0}','{"bajada":0}'][n%3],"preparado" if n%5==0 else "")
            for m in (["iso1"],["fd1","iso3","fd2"],["sube","iso2"],[])[n%4]:
                a.hacer("INSERT INTO escritorio_medios VALUES(?,?,(SELECT count(*) FROM escritorio_medios))",i,m)
        a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('z0','grafica')")
        a.ajustar("windows_cd",dict(medio="iso1"))
        a.ajustar("limites",dict(general=dict(bajada=50),categorias=dict(otra=dict(iops=9))))
        a.hacer("UPDATE escritorios SET uuid='abcdef00-0000-4000-8000-'||substr('00000000000'||rowid,-12)")
    def iguales(py,rs):
        if "xml" not in py:
            assert py==rs,(py,rs)
            return
        x,y=(ET.fromstring(d.pop("xml")) for d in (py,rs))
        assert py==rs,(py,rs)
        for z in (x,y):    # cada portal tiene su conmutador, con su puerto
            l=z.findall("devices/interface[@type='udp']/source")
            assert len({o.get("port") for o in l})<2 and all(int(o.get("port"))>0 for o in l),ET.tostring(z,encoding="unicode")
            for o in l:
                o.set("port","el suyo")
        def arbol(e):
            return e.tag,e.attrib,(e.text or "").strip(),[arbol(h) for h in e]
        assert arbol(x)==arbol(y),(ET.tostring(x,encoding="unicode"),ET.tostring(y,encoding="unicode"))
    async with abiertos(cliente,listo) as pide:
        hechas=0
        for i in ("e","f","g","l","m","o","s","x","y","b","p","nada",*(f"z{n}" for n in range(15))):
            r=await pide("admin","GET",f"equipos/{i}/xml",parecido=iguales)
            hechas+="vivo" in r
        assert hechas>20,hechas
        for rol in TODOS:
            await pide(rol,"GET","equipos/e/xml",parecido=iguales)


def imagen(ancho,alto,modo="RGB",formato="PNG",**x):
    """Degradado suave con una mancha: se nota si se recorta, se gira o se mezcla mal."""
    i=Image.merge("RGB",(Image.linear_gradient("L"),Image.linear_gradient("L").rotate(90),Image.radial_gradient("L"))).resize((ancho,alto),Image.Resampling.BICUBIC)
    i.paste((250,20,20),(ancho//8,alto//8,ancho//3,alto//3))
    if modo=="RGBA":
        i.putalpha(Image.linear_gradient("L").resize((ancho,alto)))
    elif modo=="P":
        i=i.quantize(64)
    elif modo!="RGB":
        i=i.convert(modo)
    b=io.BytesIO()
    i.save(b,formato,**x)
    return b.getvalue()


def girada(n):
    x=Image.Exif()
    x[0x112]=n
    return dict(formato="JPEG",quality=95,exif=x)


async def portadas(cliente):
    def parecidas(py,rs):
        assert py[:2]==rs[:2]==b"\xff\xd8"
        x,y=(Image.open(io.BytesIO(d)) for d in (py,rs))
        assert x.size==y.size==(640,360) and x.mode==y.mode=="RGB" and not y.getexif()
        d=ImageStat.Stat(ImageChops.difference(x,y))
        assert max(d.mean)<3,(d.mean,d.extrema)
    def listo(a):
        inicio(a)
        examen(a)
    async with abiertos(cliente,listo) as pide:
        foto=imagen(320,200)
        for rol in TODOS:
            for e in ("e","f","g","l","m","o","p","s","x","nada"):
                await pide(rol,"PUT",f"equipos/{e}/portada",crudo=foto)
        for rol in TODOS:
            for e in ("e","f","g","m","nada"):
                (py,rs)=[await pide.uno(n,rol,"GET",f"equipos/{e}/portada",None,None) for n in (0,1)]
                assert py[:2]==rs[:2],(rol,e,py,rs)
                parecidas(py[2],rs[2]) if py[0]==200 else None
        buenas=[imagen(*t) for t in ((640,360),(2000,300),(300,2000),(1279,721))]+[imagen(500,300,m) for m in ("RGBA","L","P")]
        buenas+=[imagen(700,400,formato="JPEG",quality=95),imagen(400,700,"L","JPEG"),imagen(500,300,"RGB","JPEG",progressive=True)]+[imagen(600,400,**girada(n)) for n in range(1,9)]
        for x in buenas:
            await pide("docente","PUT","equipos/m/portada",crudo=x,estado=200)
            await pide("docente","GET","equipos/m/portada",estado=200,parecido=parecidas)
        for x in (imagen(16,16),imagen(500,300,"1"),imagen(500,300,"I;16")):      # de cerca, medio píxel se nota; Pillow aclara las de 16 bits
            await pide("docente","PUT","equipos/m/portada",crudo=x,estado=200)
        malas=(b"",b"x",b"<svg/>",imagen(15,100),imagen(100,15),foto[:-200],foto[:20],imagen(50,50,formato="GIF"),imagen(50,50,formato="BMP"),imagen(50,50,formato="WEBP"),imagen(5001,5000,"1"))
        for x in malas:
            await pide("docente","PUT","equipos/m/portada",crudo=x,estado=400)
        await pide("docente","PUT","equipos/m/portada",crudo=bytes(5*2**20),estado=400)
        await pide("docente","PUT","equipos/m/portada",crudo=bytes(5*2**20+1),estado=413)
        async def sin_largo():
            for _ in range(0,len(foto),1000):
                yield foto[_:_+1000]
        await pide("docente","PUT","equipos/m/portada",crudo=sin_largo,estado=200)
        await pide("docente","GET","equipos/m/portada",estado=200,parecido=parecidas)
        for rol in TODOS:
            for e in ("e","f","g","l","m","o","p","s","x","nada"):
                await pide(rol,"DELETE",f"equipos/{e}/portada")
        await pide("docente","GET","equipos/m/portada",estado=404)


async def rechazo(cliente):
    """Si no se puede anotar, no queda nada."""
    async with portales(inicio,Motor()) as (_,_,datos,sesiones):
        await sin_registro(cliente,datos,sesiones,("escritorios","escritorio_medios","medios","compartido","sobrantes","apagados","tarjetas"),(
            ("docente","POST","medios",dict(nombre="N",tipo="iso",tam=50000)),("docente","POST","medios/iso1/editar",dict(nombre="N")),("docente","POST","medios/mal/reintentar",{}),
            ("docente","DELETE","medios/fd3",None),("admin","POST","equipos/f",dict(nombre="N",medios=["iso1"],disco2=5)),("admin","POST","equipos/f/dueno",dict(dueno=6)),
            ("gestor","POST","apagado",dict(categoria="general",tras=10,inactivo=10))))


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with asyncio.TaskGroup() as g:
            for x in (medios(cliente),cupo(cliente),edicion(cliente,1),edicion(cliente,2),duenos(cliente,0),duenos(cliente,1),apagado(cliente),definiciones(cliente),portadas(cliente),rechazo(cliente)):
                g.create_task(x)


azar=random.Random(7)
if __name__=="__main__":
    asyncio.run(principal())
