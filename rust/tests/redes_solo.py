"""Redes de prácticas y ficha del escritorio frente a Python. Las tablas se comparan al final y también tras un fallo del registro."""
import asyncio
from contextlib import closing
import json
import os
import random
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust, web
from vdi.partes import examen as examenes_py


async def quieta(_):
    """Aquí se mira qué deja cambiar un examen en cada fase. Su reloj la cambiaría a mitad: se para en los dos."""


examenes_py.Modulo.tarea=quieta
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"

ROLES=("alumno","docente","gestor","admin")
TABLAS={"redes":"id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,abs(creado-unixepoch())<600","tarjetas":"*","enchufes":"*","usa":"*",
        "compartido":"*","escritorios":"id,red,red_sitio,limites"}


class Motor(Falso):
    def __init__(self):
        super().__init__()
        self.vivos={"f","n0"}

    def dominio(self,_):        # los límites en caliente quedan fuera
        return None


APPS=[]
montar=web.montar
def apuntar(*x):
    APPS.append(montar(*x))
    return APPS[-1]
web.montar=apuntar


def inicio(a):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO docencia VALUES(3,'vacio')")
    a.hacer("INSERT INTO secundarios(persona,grupo) VALUES(6,'S')")
    a.crear_persona("cinco","Cinco","5","alumno",cifrada="externa$$")
    def escritorio(i,dueno,creador,red="aislada",estado="apagado"):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,?,'base',?,?,1024,1,?,?,0)",
                i,i.upper(),dueno,creador,i,"vdi-"+i,red,estado)
    a.hacer("UPDATE escritorios SET estado='listo',red='internet' WHERE id='f'")
    a.hacer("UPDATE escritorios SET red='internet',limites='{\"bajada\": 9}' WHERE id='e'")
    escritorio("p",4,4,estado="papelera")
    escritorio("t",4,4,estado="error")
    escritorio("d",3,3,"internet")
    escritorio("o",4,2)                     # lo oculta su despliegue
    escritorio("c",5,3)                     # de otra categoría, pero de un despliegue del docente
    escritorio("x",6,2)                     # en un examen
    for n in range(4):
        escritorio(f"n{n}",6,6 if n%2 else None,("aislada","internet")[n//2],"listo" if n==0 else "apagado")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,visible,creado) VALUES('oculto','Oculto',2,'general',0,0)")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('suyo','Suyo',3,'general',0)")
    a.hacer("UPDATE escritorios SET despliegue='oculto' WHERE id='o'")
    a.hacer("UPDATE escritorios SET despliegue='suyo' WHERE id='c'")
    # Ocultos para su dueño, salvo si gobierna el despliegue
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,visible,creado) VALUES('comun','Común',1,'general',0,0)")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,visible,creado) VALUES('codo','Codocentes',1,'general',0,0)")
    a.hacer("INSERT INTO codocentes VALUES('codo',3)")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('pieza','suyo','P','base',1024,1,'aislada',0)")
    a.hacer("INSERT INTO despliegue_ocultos VALUES('pieza',4)")
    for i,dueno,despliegue in (("q",2,"comun"),("r",3,"comun"),("s",3,"codo"),("u",4,"suyo"),("w",1,"comun")):
        escritorio(i,dueno,1)
        a.hacer("UPDATE escritorios SET despliegue=?,pieza=? WHERE id=?",despliegue,"pieza" if i=="u" else None,i)
    def red(i,nombre,clase,dueno,rango,grupo="",dhcp=1,categoria="general"):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,creado) VALUES(?,?,?,?,?,?,?,?,unixepoch())",i,nombre,clase,dueno,categoria,grupo,rango,dhcp)
    red(1,"Del docente","grupo",3,"10.100.2.0/24","A")
    red(2,"De la gestión","grupo",2,"10.100.2.0/25","A",0)
    red(3,"De administración","grupo",1,"192.168.7.0/27")
    red(4,"De otra","grupo",5,"10.101.0.0/16","B",categoria="otra")
    red(5,"Red personal","personal",4,"10.100.6.0/24")
    red(6,"De antes","grupo",3,"10.77.0.0/24","A")
    red(7,"Red personal","personal",3,"10.100.8.0/24")
    for r,con,valor in ((1,"grupo","general/A"),(2,"rol","alumno"),(3,"todos",""),(4,"categoria","otra"),(6,"persona","4")):
        a.hacer("INSERT INTO compartido VALUES('red',?,?,?)",str(r),con,valor)
    for t in (("e",1,2,100,""),("e",5,1,85,""),("f",2,1,42,""),("f",3,1,10,""),("n0",1,1,101,"52:54:01:aa:bb:cc"),("d",7,1,85,""),("g",4,1,100,""),("p",1,1,102,"")):
        a.hacer("INSERT INTO tarjetas VALUES(?,?,?,?,?)",*t)
    a.hacer("INSERT INTO enchufes VALUES(27001,'f',2,'52:54:01:00:00:61')")
    a.hacer("INSERT INTO enchufes VALUES(27002,'n0',1,'52:54:01:aa:bb:cc')")
    a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',2,1,1,5)")
    a.hacer("INSERT INTO recursos VALUES('otro','Otro','',2,1,1,6)")
    a.hacer("INSERT INTO recursos VALUES('viejo','Apagado','',2,1,0,7)")
    for r in ("lic","viejo","memoria"):
        a.hacer("INSERT INTO compartido VALUES('recurso',?,'todos','')",r)
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('f','lic')")
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('e','otro')")
    a.hacer("INSERT INTO ajustes VALUES('limites','{\"general\": {\"subida\": 0}, \"categorias\": {\"general\": {\"bajada\": 40}}}') ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor")


def examen(a,persona,escritorio,fase="dentro",bloqueado=0):
    a.hacer("INSERT INTO examenes(id,titulo,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado,estado) VALUES('ex','Final','D','grupo','general/A','A',1,60,?,'nada',1,'marcha')",
            json.dumps({k:False for k in ("portapapeles","archivos","sonido","usb","programa","rdp","enlace","otros")}|{"red":"todo"}))
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase,bloqueado) VALUES('ex',?,?,'x',4000000000,?,?)",escritorio,persona,fase,bloqueado)


def volcar(db):
    res={}
    for t,campos in TABLAS.items():
        l=sorted((tuple(f) for f in db.execute(f"SELECT {campos} FROM {t}")),key=repr)
        res[t]=[(*f[:3],json.loads(f[3] or "{}")) for f in l] if t=="escritorios" else l
    return res


def comparar(a,datos):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        py,rs=volcar(a.db),volcar(db)
        for t in TABLAS:
            assert py[t]==rs[t],(t,[x for x in py[t] if x not in rs[t]],[x for x in rs[t] if x not in py[t]])
        assert registro(db)==registro(a.db),[p for p in zip(registro(a.db),registro(db)) if p[0]!=p[1]][:3]


class Par:
    """Python deja a medias lo que falla tras empezar a escribir y Rust lo revierte. Se repone Python para seguir comparando."""
    DESHACER=("redes","tarjetas","sqlite_sequence")

    def __init__(self,a,cliente,original,base,sesiones):
        self.a,self.args,self.medias=a,(cliente,original,base,sesiones),0

    async def __call__(self,rol,metodo,ruta,datos=None,estado=None):
        foto=lambda: {t:[tuple(f) for f in self.a.db.execute(f"SELECT * FROM {t}")] for t in self.DESHACER}
        antes=foto()
        res=await igual(*self.args,rol,metodo,ruta,datos,estado)
        if isinstance(res,dict) and "error" in res and foto()!=antes:
            self.medias+=1
            for t,filas in antes.items():
                self.a.hacer(f"DELETE FROM {t}")
                for f in filas:
                    self.a.hacer(f"INSERT INTO {t} VALUES({','.join('?'*len(f))})",*f)
        return res

    async def todo(self,escritorios="efgdocxptqrsuw"):
        for rol in ROLES:
            await self(rol,"GET","redes")
            for e in (*escritorios,"n0","nada"):
                await self(rol,"GET",f"recursos/escritorio/{e}")


RANGOS=(None,"",0,False,[],{},5,True,["10.1.0.0/24"],"hola","10.1.0.0","10.1.0.0/24"," 192.168.10.0/24\n","10.1.0.5/24","10.1.0.0/15","10.0.0.0/8","10.1.0.0/16","172.31.0.0/16","172.32.0.0/16","10.1.0.0/27","10.1.0.0/28",
        "10.1.0.0/024","10.1.0.0/+24","10.1.0.0/ 24","10.1.0.0/","10.1.0.0/33","10.1.0.0/24/1","/24","10.1.0.0/255.255.255.0","10.1.0.0/0.0.0.255","10.1.0.0/255.0.255.0","10.1.0.0/0.0.0.0","0.0.0.0/0.0.0.0","010.1.0.0/24","10.1.0/24","10.1.0.256/24",
        "8.8.8.0/24","10.77.0.0/16","10.77.0.0/24","10.77.0.128/25","10.78.5.0/24","10.0.2.0/27","10.0.0.0/16","10.0.3.0/24","fd00::/64","fd00::1/64","::1","fe80::%eth0/64","fe80::%/64","fd00::/129","fd00::/x","fd00::/ffff::","::ffff:10.1.0.0/120")


async def casos(cliente):
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Par(a,cliente,original,base,sesiones)
            await p.todo()
            # Quién llega a cada ruta
            for rol in ROLES:
                for i in (*range(1,8),99,999999999999):
                    await p(rol,"POST",f"redes/{i}",{})
                    await p(rol,"POST",f"redes/{i}",dict(rango="8.8.8.0/24"))
                    await p(rol,"POST",f"redes/{i}/conectar",dict(quitar=True))
                    await p(rol,"POST",f"redes/{i}/conectar",dict(escritorios=["nada"]),403 if rol=="alumno" else 404)
                    await p(rol,"POST",f"redes/{i}/compartir",{})
                for que in ("redes","usos","limites"):
                    for e in "efgdocxptqrsuwz":
                        await p(rol,"POST",f"recursos/escritorio/{e}/{que}",{que:"mal"})
            for ruta in ("redes","redes-personales"):
                await p("alumno","POST",ruta,{},403)
            await p("alumno","GET","redes",estado=403)
            await p("alumno","DELETE","redes/5",estado=403)
            for i in (2,4,99):
                await p("docente","DELETE",f"redes/{i}",estado=404 if i!=2 else None)
            # Alta
            nueva=lambda **k: {**dict(nombre="  Red   A ",grupo="A"),**k}
            for d in (dict(nombre=None),dict(nombre=5),dict(nombre=" "),dict(nombre="x"*41),dict(nombre="a\u200bb"),dict(grupo=None),dict(grupo=""),dict(grupo="B"),dict(grupo="vacio"),dict(grupo="A/B"),
                      dict(grupo="S"),dict(grupo="5"),dict(grupo=5),dict(grupo=1.5),dict(categoria="otra"),dict(categoria="otra",grupo="B"),dict(categoria=[]),dict(categoria="nada"),dict(nombre="",grupo="B",rango="x"),dict(grupo="B",rango="x"),
                      dict(dhcp=False,falsear=True,proteger=False),dict(dhcp=0,falsear=1,proteger=None),dict(dhcp=None,falsear="si",proteger=0)):
                for rol in ROLES[1:]:
                    await p(rol,"POST","redes",nueva(**d))
            for x in RANGOS:
                await p("docente","POST","redes",nueva(rango=x))
                await p("docente","POST","redes/1",dict(rango=x))
            await p("docente","POST","redes/1",dict(rango="10.100.2.0/24"),200)
            # Cambios
            for k in ("dhcp","falsear","proteger"):
                for v in (False,True,0,1,None,"","x",[],[0],{},0.0):
                    await p("docente","POST","redes/1",{k:v},200)
                    await p("docente","GET","redes")
            for v in ("Otra"," ",None,5,"x"*41):
                await p("docente","POST","redes/1",dict(nombre=v,rango="mal" if v=="Otra" else ""))
                await p("alumno","POST","redes/5",dict(nombre=v),200)
            await p("docente","POST","redes/6",dict(rango="10.77.0.0/24",nombre="De antes 2"),200)
            await p("alumno","POST","redes/5",dict(rango="10.100.2.0/24"),200)
            await p.todo("ef")
            await p("alumno","POST","redes/5",dict(rango="10.100.6.0/24"),200)
            # Reparto
            for i in (1,3,5):
                for con in (None,{},5,[],[5],[{}],[dict(con="todos")],[dict(con="grupo",valor="general/A")],[dict(con="grupo",valor="otra/B")],[dict(con="persona",valor=4)],[dict(con="persona",valor=5)]):
                    for rol in ROLES[1:]:
                        await p(rol,"POST",f"redes/{i}/compartir",dict(con=con))
                        await p(rol,"GET","redes")
            await p("docente","POST","redes/1/compartir",dict(con=[dict(con="grupo",valor="general/A")]),200)
            # Conectar varios
            for d in ({},dict(escritorios=5),dict(escritorios=[]),dict(escritorios=[1,None]),dict(escritorios=["e","g"]),dict(escritorios=["p"]),dict(escritorios=[*[1]*500,"e"]),dict(escritorios=["e",5,"e","f"]),
                      dict(escritorios=["d","c"]),dict(escritorios=["t"]),dict(grupo="general/B"),dict(grupo="general/vacio"),dict(grupo="A"),dict(grupo=5),dict(grupo=["general/A"]),dict(grupo=0,escritorios=["e"]),
                      dict(grupo="general/A"),dict(grupo="general/S"),dict(grupo="otra/B"),dict(grupo="general/A",quitar=1),dict(grupo="general/A",quitar=True),dict(escritorios=["e","e"],quitar=True)):
                for rol in ROLES[1:]:
                    for i in (1,2,5):
                        await p(rol,"POST",f"redes/{i}/conectar",d)
                    if "grupo" in d:
                        await p(rol,"POST","redes-personales",d)
            await p.todo()
            # Ficha
            for rol,e in (("alumno","e"),("alumno","f"),("docente","e"),("docente","c"),("admin","g"),("docente","n0")):
                for ids in (None,{},"0",[],[0],["0"],[True],[1.0],[None],[1,1],[0,1,2,3,5,6],[99],[-1],[10**15],[2,0],[0,2],[1,2,0],["personal"],["personal",0],[0,"personal","personal"],[0,1,2,3,5],[4],[0]):
                    await p(rol,"POST",f"recursos/escritorio/{e}/redes",dict(redes=ids))
                    await p(rol,"GET",f"recursos/escritorio/{e}")
                for usos in (None,{},[],["lic"],["lic","lic"],["otro"],["viejo"],["nada"],["memoria"],["lic",5],["lic"]*21,["lic"]*20,[]):
                    await p(rol,"POST",f"recursos/escritorio/{e}/usos",dict(usos=usos))
                for lim in (None,[],{},dict(bajada=40),dict(bajada=41),dict(bajada=0),dict(subida=0),dict(subida=10001),dict(iops="",lectura=5),dict(lectura=True),dict(otra=5),dict(escritura=1.0)):
                    await p(rol,"POST",f"recursos/escritorio/{e}/limites",dict(limites=lim))
                    await p(rol,"GET",f"recursos/escritorio/{e}")
            for i in (1,7):
                await p("docente","DELETE",f"redes/{i}",estado=200)
                await p("docente","DELETE",f"redes/{i}",estado=404)
            await p("gestor","DELETE","redes/5",estado=200)
            await p.todo()
            assert p.medias
        comparar(a,datos)


async def llenar(cliente):
    """Lo que no cabe: redes por persona, direcciones de un rango y conexiones de un escritorio. También las MAC repetidas."""
    from vdi.redes import mac
    def lleno(a):
        inicio(a)
        for n in range(58):
            a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,creado) VALUES(?,'grupo',3,'general','A','192.168.9.0/27',1)",f"R{n}")
        for n in range(20):
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,6,'base',?,?,1024,1,'aislada','apagado',0)",f"z{n}",f"Z{n}",4 if n%3 else 6,f"z{n}",f"vdi-z{n}")
        # Las dos primeras que le tocarían a «z1» en la red 8 ya las tienen otros
        a.hacer("INSERT INTO tarjetas VALUES('g',8,1,10,?)",mac("z1",8))
        a.hacer("INSERT INTO tarjetas VALUES('d',8,1,12,?)",mac("z1","8/1"))
        a.hacer("UPDATE escritorios SET uuid='m23012884' WHERE id='z2'")          # le tocaría la MAC del DHCP
        assert mac("m23012884",8)=="52:54:01:00:00:01"
    async with portales(lleno,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Par(a,cliente,original,base,sesiones)
            await p("docente","POST","redes",dict(nombre="N",grupo="A",rango="mal"),400)
            await p("docente","POST","redes",dict(nombre="N",grupo="A"),409)
            await p("docente","DELETE","redes/9",estado=200)
            await p("docente","POST","redes",dict(nombre="N",grupo="A"),200)
            zs=[f"z{n}" for n in range(20)]
            await p("docente","POST","redes/8/conectar",dict(escritorios=zs[:17]),200)
            await p("docente","POST","redes/8",dict(rango="192.168.8.0/27"),200)
            await p("docente","POST","redes/8/conectar",dict(escritorios=["z17"]),200)
            await p("docente","POST","redes/8",dict(rango="192.168.9.0/27"),409)
            await p("docente","POST","redes/8/conectar",dict(escritorios=zs[18:]),409)
            await p("docente","POST","redes/8/conectar",dict(escritorios=["z17","z16"],quitar=True),200)
            await p("docente","POST","redes/10/conectar",dict(grupo="general/A"),409)
            await p("docente","POST","redes/1/conectar",dict(escritorios=zs),200)
            for r in ("10.1.0.0/27","10.1.0.0/26","10.1.0.0/16","192.168.9.0/27"):
                await p("docente","POST","redes/1",dict(rango=r))
                await p("docente","GET","redes",estado=200)
            for r in (10,11,12,13):
                await p("docente","POST",f"redes/{r}/conectar",dict(escritorios=["z1","z2"]))
            await p("admin","POST","redes-personales",dict(grupo="general/S"))
            await p("alumno","POST","recursos/escritorio/e/redes",dict(redes=[0,1,2,3,5]),200)
            # Cambiar internet por una quinta red falla en los dos: se cuenta la conexión que se va a quitar
            await p("alumno","POST","recursos/escritorio/e/redes",dict(redes=[1,2,3,5,6]),400)
            assert p.medias
        comparar(a,datos)


async def examenes(cliente):
    for puesto in ((6,"x","dentro",0),(4,"e","dentro",0),(4,"e","cerrando",0),(4,"e","hecho",1),(4,"f","dentro",0)):
        def en_examen(a):
            inicio(a)
            examen(a,*puesto)
            next(x for x in APPS if x[web.PORTAL].a is a)[web.PORTAL].por_nombre["examen"].cargar()     # Python los tiene en memoria
        async with portales(en_examen,Motor()) as (a,original,datos,sesiones):
            async with rust(datos) as base:
                p=Par(a,cliente,original,base,sesiones)
                for rol in ROLES:
                    for e in "efx":
                        await p(rol,"GET",f"recursos/escritorio/{e}")
                        for que,d in (("redes",[0]),("usos",[]),("limites",{})):
                            await p(rol,"POST",f"recursos/escritorio/{e}/{que}",{que:d})
                        await p(rol,"POST","redes/3/conectar",dict(escritorios=[e]))
                    await p(rol,"POST","redes/3/conectar",dict(grupo="general/A"))
                    await p(rol,"POST","redes-personales",dict(grupo="general/A"))
            comparar(a,datos)


async def al_azar(cliente):
    """La misma tanda en los dos portales, para que se mezclen altas, cambios, conexiones y bajas."""
    azar=random.Random(20261223)
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Par(a,cliente,original,base,sesiones)
            hechas=dict(bien=0,mal=0)
            pocos=lambda l,n: azar.sample(l,azar.randint(0,n))
            for n in range(900):
                rol=azar.choice(ROLES)
                redes=[x[0] for x in a.db.execute("SELECT id FROM redes")]+[99]
                i,e,rangos=azar.choice(redes),azar.choice(("e","f","g","d","c","n0","n1","n2","n3")),("10.100.2.0/24","192.168.7.0/27","10.5.0.0/26","10.5.0.0/16","10.77.0.0/24","mal","")
                metodo,ruta,d=azar.choice((
                    ("POST","redes",dict(nombre=f"N{n}",grupo=azar.choice(("A","A","S","B")),rango=azar.choice(rangos),dhcp=azar.random()<.8)),
                    ("POST",f"redes/{i}",dict(azar.choice(((("nombre",f"C{n}"),),(("rango",azar.choice(rangos)),),(("dhcp",azar.random()<.7),),(("proteger",1),("falsear",1)))))),
                    ("GET","redes",None),
                    ("POST",f"redes/{i}/conectar",dict(grupo=azar.choice(("general/A","general/S")),quitar=azar.random()<.3)),
                    ("POST",f"redes/{i}/conectar",dict(escritorios=pocos(["e","f","g","d","c","n0","n1","n2","n3"],3),quitar=azar.random()<.2)),
                    ("POST",f"redes/{i}/compartir",dict(con=pocos([dict(con="grupo",valor="general/A"),dict(con="persona",valor="6"),dict(con="todos",valor="")],2))),
                    ("POST","redes-personales",dict(grupo=azar.choice(("general/A","general/S")))),
                    ("GET",f"recursos/escritorio/{e}",None),
                    *[("POST",f"recursos/escritorio/{e}/redes",dict(redes=pocos([0,"personal",*redes],5)))]*3,
                    ("POST",f"recursos/escritorio/{e}/usos",dict(usos=pocos(["lic","otro"],2))),
                    ("POST",f"recursos/escritorio/{e}/limites",dict(limites=dict(bajada=azar.choice((0,5,40,50,None))))),
                    ("DELETE",f"redes/{i}",None) if azar.random()<.4 else ("GET","redes",None)))
                r=await p(rol,metodo,ruta,d)
                hechas["mal" if "error" in r else "bien"]+=1
            assert min(hechas.values())>200,hechas
            await p.todo()
        comparar(a,datos)


async def reversion(cliente):
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
            antes=list(db.iterdump())
        async with rust(datos) as base:
            async def pedir(metodo,ruta,d,estado):
                async with cliente.request(metodo,base+"/api/"+ruta,json=d,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    assert r.status==estado,(ruta,r.status,await r.text())
            for x in (("POST","redes",dict(nombre="N",grupo="A")),("POST","redes/1",dict(nombre="N",rango="10.9.0.0/24")),("DELETE","redes/1",None),("POST","redes/3/conectar",dict(grupo="general/A")),
                      ("POST","redes/1/conectar",dict(escritorios=["e","n0"],quitar=True)),("POST","redes-personales",dict(grupo="general/A")),("POST","recursos/escritorio/n1/redes",dict(redes=["personal",0,2])),
                      ("POST","recursos/escritorio/e/usos",dict(usos=["lic"])),("POST","recursos/escritorio/e/limites",dict(limites=dict(bajada=1)))):
                await pedir(*x,500)
            # Un fallo a mitad tampoco deja nada. Python conserva la red personal y las conexiones ya hechas.
            await pedir("POST","recursos/escritorio/n1/redes",dict(redes=["personal",99]),404)
            await pedir("POST","redes/5/conectar",dict(escritorios=["f","n1"]),400)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            distintas=[x for x in set(antes)^set(db.iterdump()) if any(f'"{t}"' in x for t in (*TABLAS,"registro","sqlite_sequence"))]
            assert not distintas,distintas


async def principal():
    t=time.time()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(*(x(cliente) for x in (casos,llenar,examenes,al_azar,reversion)))
    assert time.time()-t<60


asyncio.run(principal())
