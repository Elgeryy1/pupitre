"""Lo que clase, recursos y almacenaje añaden a GET /api/estado, frente a Python: la respuesta entera de cada persona, antes y después de cada orden."""
import asyncio
from contextlib import asynccontextmanager
import datetime
import json
import random
import re
import sys
import time

import aiohttp
import copias_solo
import directo_solo
from aula_solo import DIA, examen
from despliegues import DE_PASO, GRUPO as PARA_A, PIEZA
from directo_solo import GRUPO, TALLER, TODOS, aulas, espera, gente
from solo_base import igual, portales, rust, web
from vdi.tareas import Tareas

Tareas.despachar=lambda self: None      # las copias necesitan el agente de una máquina
CADA=5                                  # segundos entre dos repasos de lo que se va a parar, en los dos portales


class Motor(directo_solo.ConPantalla):
    def __init__(self):
        super().__init__()
        self.nuevo("vdi-base")
        for i in "efgmslbpoxy":
            self.nuevo("vdi-"+i,"vdi-base")

directo_solo.ConPantalla=Motor

# Lo que Python añade desde partes que el portal autónomo aún no tiene. Todo lo demás se compara, y lo que sobre también falla.
AJENAS=dict(portal={"moodle","practicas"},escritorios=set())
# Horas que cada portal toma de su reloj
HORAS={"creado","cuando","desde","visto","ultimo"}


async def quieto(a):
    """Python termina después de responder. «d3» se está eliminando y no acaba: alguien está dentro de un examen."""
    for _ in range(600):
        a.clase.seguir_borrando()       # aula_solo para los repasos de la clase
        if not a.servicio.ocupados and not a.uno(f"SELECT 1 FROM escritorios WHERE estado IN{DE_PASO} UNION SELECT 1 FROM despliegues WHERE borrando=1 AND id<>'d3'"):
            return
        await asyncio.sleep(.02)
    raise AssertionError(a.todos("SELECT id,estado,aviso FROM escritorios"))


def como_json(x):
    return json.dumps(x,sort_keys=True)


def distintos(py,rs,ids,camino=()):
    """En qué se diferencian. `ids` lleva cada clave al azar de Rust a la de Python."""
    if isinstance(py,dict) and isinstance(rs,dict):
        res=[]
        fuera=AJENAS["portal"] if not camino else AJENAS["escritorios"] if len(camino)==2 and camino[0]=="escritorios" else ()
        if len(camino)==2 and camino[0]=="escritorios" and py.get("dentro")==[] and "dentro" not in rs:
            # Python sigue diciendo «nadie» cuando se va quien miraba. Rust deja de ponerlo y para la página es lo mismo.
            assert py["en_uso"] is False,py
            py={k:v for k,v in py.items() if k not in ("dentro","en_uso")}
        for k in sorted(py.keys()|rs.keys()):
            if k in py and k in rs:
                res+=distintos(py[k],rs[k],ids,(*camino,k))
            elif k=="motivo_parada" and k in rs and camino[0]=="escritorios":
                continue        # solo lo dice Rust: se comprueba en paradas.py
            elif k not in py or k not in fuera:
                res.append((*camino,k,"solo Python" if k in py else "solo Rust",py.get(k,rs.get(k))))
        return res
    if isinstance(py,list) and isinstance(rs,list):
        if len(py)!=len(rs):
            return [(*camino,"largo",py,rs)]
        if camino[-1] in ("para","codocentes") or camino[0]=="escritorios" and camino[-1]=="recursos":      # Python no fija su orden
            py,rs=sorted(py,key=como_json),sorted(rs,key=como_json)
        return [d for n,(x,y) in enumerate(zip(py,rs)) for d in distintos(x,y,ids,(*camino,n))]
    if camino[-1] in HORAS and all(isinstance(x,(int,float)) and x>10**9 for x in (py,rs)):
        return [] if abs(py-rs)<5 else [(*camino,py,rs)]
    return [] if type(py)==type(rs) and py==ids.get(rs,rs) else [(*camino,py,rs)]


class Estados:
    """Los dos portales con la misma gente, y lo que ve cada persona."""
    def __init__(self,x):
        self.x,self.a,self.ids,self.cual=x,x.a,{},({},{})

    async def lee(self,lado,rol,metodo="GET"):
        url=self.x.urls[lado]
        async with self.x.cliente.request(metodo,url+"/api/estado",headers=self.x.cabeceras(url,rol)) as r:
            cab={k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie")}
            return r.status,cab,await r.json() if metodo=="GET" else await r.read()

    async def aprende(self):
        """Lo creado por la API tiene una clave al azar en cada portal. Se emparejan por lo demás, según lo que ve administración."""
        for lado in (0,1):
            _,_,s=await self.lee(lado,"admin")
            c={}
            for d in s["despliegues"]:
                c["d",d["nombre"]]=d["id"]
                c|={("z",d["nombre"],z["nombre"]):z["id"] for z in d["piezas"]}
            nombres={d["id"]:d["nombre"] for d in s["despliegues"]}
            for t in s["tareas"]:
                c["t",t["titulo"]]=t["id"]
            for e in s["escritorios"]:
                if e.get("despliegue"):
                    c["e",nombres.get(e["despliegue"]),e["dueno"],e["nombre"]]=e["id"]
            for que in ("bloqueos","muestras"):
                for b in s[que]:
                    assert re.fullmatch("[a-f0-9]{8}",b["id"]),b
                    c[que,b["persona"],b["ambito"]["tipo"],b["ambito"]["valor"]]=b["id"]
            self.cual[lado].clear()
            self.cual[lado].update(c)
        assert self.cual[0].keys()==self.cual[1].keys(),self.cual[0].keys()^self.cual[1].keys()
        self.ids={self.cual[1][k]:v for k,v in self.cual[0].items()}

    def solo_los_suyos(self,estado):
        """Diferencia a propósito: aquí la gestión no ve nombrada a gente de otra categoría ni gobierna lo que le llega a ella."""
        suyos={x["id"] for x in self.a.todos("SELECT id FROM personas WHERE categoria='general'")}
        for d in estado["despliegues"]:
            suya=[g for g in d["gente"] if g["id"] in suyos]
            if len(suya)<len(d["gente"]):
                d["gente"],d["mio"]=suya,False

    async def comparar(self,roles=TODOS,tope=0):
        """Todas las personas. Lo que cada portal hace por su cuenta tiene hasta `tope` segundos para igualarse."""
        limite=time.monotonic()+tope
        while True:
            await self.aprende()
            l=await asyncio.gather(*(self.lee(lado,rol) for rol in roles for lado in (0,1)))
            mal=[]
            self.ve={}
            for rol,py,rs in zip(roles,l[::2],l[1::2]):
                assert py[:2]==rs[:2] and py[0]==200,(rol,py[:2],rs[:2])
                assert rs[2].pop("taller") is True,rol          # solo lo tiene Rust
                self.ve[rol]=rs[2]
                if rol=="gestor":
                    self.solo_los_suyos(py[2])
                mal+=[(rol,*d) for d in distintos(py[2],rs[2],self.ids)]
            if not mal:
                return self.ve
            assert time.monotonic()<limite,mal[:6]
            await asyncio.sleep(.1)

    async def orden(self,rol,metodo,ruta,datos=None,estado=None):
        """La misma orden en los dos. Una tupla es algo con clave propia en cada portal."""
        def pon(x,lado):
            if isinstance(x,tuple):
                return self.cual[lado][x]
            return {k:pon(v,lado) for k,v in x.items()} if isinstance(x,dict) else [pon(v,lado) for v in x] if isinstance(x,list) else x
        res=[]
        for lado,url in enumerate(self.x.urls):
            r="/".join(pon(p,lado) for p in (ruta if isinstance(ruta,list) else [ruta]))
            async with self.x.cliente.request(metodo,url+"/api/"+r,headers=self.x.cabeceras(url,rol),json=pon(datos,lado)) as q:
                res.append((q.status,await q.json()))
            if not lado:
                await quieto(self.a)        # Python termina después de responder
        assert res[0][0]==res[1][0]<500 and (not estado or res[0][0]==estado),(rol,ruta,datos,res)
        self.ultimas=[d for _,d in res]
        return res[1][1]

    async def suplente(self,n,nombre):
        """Administración viendo el portal como otra persona."""
        for url in self.x.urls:
            async with self.x.cliente.post(url+f"/api/personas/{n}/ver-como",headers=self.x.cabeceras(url,"admin"),json={}) as r:
                assert r.status==200,await r.text()
                self.x.propias[url][nombre]=r.cookies["vdi_sesion"].value


@asynccontextmanager
async def estados(cliente,preparar,maquinas=()):
    async with aulas(cliente,preparar,maquinas) as x:
        x.a.db.execute("PRAGMA foreign_keys=1")
        yield Estados(x)


def nombres(l):
    return {x["nombre"] for x in l}


def sembrar(a):
    """Lo que no se crea por la API: exámenes, enlaces, ayudas de otras partes, recursos y avisos."""
    gente(a)
    examen(a)
    a.db.execute("PRAGMA foreign_keys=0")                        # la persona 11 llega después
    a.hacer("UPDATE despliegues SET creado=creado+rowid")        # Python solo ordena por la hora
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z1','d1','Uno','base',1024,1,'aislada',1),('z2','d1','Dos','nada',2048,2,'internet',2)")
    a.hacer("UPDATE escritorios SET pieza='z1' WHERE despliegue='d1'")
    # Grupos que lleva, o no, quien responde: docente, nadie, docente de otra categoría y un alumno
    a.hacer("INSERT INTO despliegue_para VALUES('d1','grupo','general/B'),('d1','grupo','otra/B'),('d2','grupo','general/A'),('d3','grupo','general/A'),('d3','grupo','general/Z')")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d5','Sin nadie',NULL,'general',50),('d6','De otra',11,'otra',60)")
    a.hacer("INSERT INTO despliegue_para VALUES('d5','grupo','general/A'),('d6','grupo','otra/B'),('d6','persona','5')")
    a.hacer("INSERT INTO docencia VALUES(11,'B')")
    a.hacer("INSERT INTO codocentes VALUES('d1',3),('d5',7)")
    a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',9,0,1,5),('otro','De otros','',9,0,1,6),('viejo','Retirado','',9,0,0,7),('suyo','De Alumno','',9,0,1,8)")
    a.hacer("INSERT INTO compartido VALUES('recurso','lic','todos',''),('recurso','viejo','todos',''),('recurso','otro','categoria','otra'),('recurso','suyo','persona','4')")
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('e','suyo'),('e','lic'),('g','otro')")
    for i,nombre,clase,dueno,cat,grupo in ((1,"Del docente","grupo",3,"general","A"),(2,"De gestión","grupo",2,"general","A"),(3,"De otra","grupo",11,"otra","B"),(4,"Red personal","personal",4,"general",""),(5,"De libre","grupo",6,"general","S")):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,creado) VALUES(?,?,?,?,?,?,?,1,1)",i,nombre,clase,dueno,cat,grupo,f"10.100.{i}.0/24")
    a.hacer("INSERT INTO compartido VALUES('red','1','grupo','general/A'),('red','2','rol','alumno'),('red','3','categoria','otra'),('red','4','todos','')")
    for t in (("e",4,2),("e",1,1),("g",3,1),("f",2,1)):
        a.hacer("INSERT INTO tarjetas VALUES(?,?,?,?,'')",*t,100)
    a.hacer("INSERT INTO recados(id,persona,texto,cuando) SELECT value,4,'Recado '||value,unixepoch() FROM json_each('[1,2,3,4,5,6,7]')")
    a.hacer("INSERT INTO recados(id,persona,texto,cuando) VALUES(8,3,'Al docente',unixepoch())")
    for t,autor,despliegue,estado in (("de-doc",3,None,"activa"),("de-admin",1,"d1","activa"),("borrador",3,None,"borrador"),("de-otra",11,None,"activa"),("sin-autor",None,None,"activa")):
        a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge,estado) VALUES(?,?,'d',?,?,?,?,NULL,1,?)",t,"T "+t,t,autor,despliegue,100+len(t)*7+(autor or 0),estado)
        for e,p in (("e",4),("g",5),("o",4),("x",10),("l",6)):
            a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto,entrega) VALUES(?,?,?,'N','u','A',?,?)",t,e,p,"error" if e=="l" else "hecho","pendiente" if e=="g" else "")
    a.hacer("INSERT INTO tarea_archivos VALUES('de-doc','z','a.txt',5)")


async def recorrido(cliente):
    """Cada orden de clase, y qué cambia para cada cual."""
    async with estados(cliente,sembrar,maquinas=("e",)) as x:
        async def paso(*o,estado=200):
            r=await x.orden(*o,estado=estado)
            await x.comparar(tope=3)
            return r
        # Sin sesión, HEAD y peticiones de otra web
        for rol in (*TODOS,None):
            assert await x.lee(0,rol,"HEAD")==await x.lee(1,rol,"HEAD"),rol
        (py,rs)=[await x.lee(lado,None) for lado in (0,1)]
        assert py==rs and py[0]==401
        v=await x.comparar(tope=CADA)
        # Que la semilla sirve: cada alcance tiene a quién dejar pasar y a quién no
        assert {rol:{d["id"] for d in v[rol]["despliegues"]} for rol in ("docente","codo","gestor","admin","vecino")}==dict(
            docente={"d1","d3"},codo={"d1","d5"},gestor={"d1","d2","d3","d4","d5"},admin={"d1","d2","d3","d4","d5","d6"},vecino={"d6"})
        d1={rol:next(d for d in v[rol]["despliegues"] if d["id"]=="d1") for rol in ("docente","codo","gestor")}
        assert [d1[r]["mio"] for r in d1]==[True,False,False] and d1["docente"]["sin_docente"]==["B","B"],d1      # hay gente de otra categoría: gestión no llega
        assert {d["id"]:d["mio"] for d in v["gestor"]["despliegues"]}==dict(d1=False,d2=True,d3=True,d4=True,d5=True),v["gestor"]["despliegues"]
        assert {rol:{t["id"] for t in v[rol]["tareas"]} for rol in ("alumno","docente","codo","gestor","admin","vecino")}==dict(
            alumno={"de-doc","de-admin","de-otra","sin-autor"},docente={"de-doc","de-admin"},codo={"de-admin"},gestor={"de-doc"},admin={"de-doc","de-admin","de-otra","sin-autor"},vecino={"de-otra"}),{r:[t["id"] for t in v[r]["tareas"]] for r in v}
        assert {t["escritorio"] for t in v["alumno"]["tareas"]}=={"e"}                      # «o» está oculto
        assert nombres(v["alumno"]["reservables"])>={"Licencias","De Alumno"} and "Retirado" not in nombres(v["admin"]["reservables"])
        assert nombres(v["alumno"]["redes_usables"])=={"Del docente","De gestión"} and nombres(v["ajena"]["redes_usables"])=={"De gestión","De otra"},(v["alumno"]["redes_usables"],v["ajena"]["redes_usables"])
        assert [r["id"] for r in v["alumno"]["recados"]]==[7,6,5,4,3] and not v["libre"]["recados"]
        assert v["docente"]["recursos"]["disco_libre"]==10**11>>30<<30 and "copias" in v["admin"] and "copias" not in v["gestor"]
        for rol in ("alumno","ajena","libre","suelto","examinada"):
            assert not {"despliegues","ayudas","bloqueos","muestras","enlaces","copias","recursos"}&v[rol].keys(),rol
        # Ayuda
        await paso("alumno","POST","ayuda",dict(escritorio="e"))
        await paso("ajena","POST","ayuda",dict(escritorio="g"))
        await paso("libre","POST","ayuda",dict(escritorio="l"))
        cuantas={rol:len(x.ve[rol]["ayudas"]) for rol in ("docente","codo","gestor","admin","vecino")}
        assert cuantas==dict(docente=3,codo=2,gestor=2,admin=3,vecino=1),cuantas
        n=x.ve["docente"]["ayudas"][0]["id"]
        await paso("docente","POST",f"ayuda/{n}/atendida",{})
        assert n not in {q["id"] for q in x.ve["admin"]["ayudas"]}
        # Mensajes
        await paso("docente","POST","mensajes",dict(texto="Hola",escritorio="e"))
        for k in range(12):
            await x.orden("codo","POST","mensajes",dict(texto=f"Aviso {k}",ambito=TALLER),200)
        await x.comparar()
        l=x.ve["alumno"]["mensajes"]
        assert len(l)==10 and l[0]["texto"]=="Aviso 11" and not x.ve["libre"]["mensajes"],l
        await paso("alumno","POST","mensajes/leidos",dict(ids=[m["id"] for m in l]))
        assert [m["texto"] for m in x.ve["alumno"]["mensajes"]]==["Aviso 1","Aviso 0","Hola"]
        # Parar la clase y soltarla con el número que da el estado
        await paso("docente","POST","aula/bloquear",dict(ambito=GRUPO))
        await paso("codo","POST","aula/bloquear",dict(ambito=TALLER))
        await paso("admin","POST","aula/bloquear",dict(ambito=dict(tipo="grupo",valor="otra/B")))
        quien={rol:{(b["de"],b["ambito"]["valor"]) for b in x.ve[rol]["bloqueos"]} for rol in ("docente","codo","gestor","admin","vecino")}
        assert quien==dict(docente={("Docente","general/A"),("Codo","d1")},codo={("Codo","d1")},gestor={("Docente","general/A")},
                           admin={("Docente","general/A"),("Codo","d1"),("Admin","otra/B")},vecino={("Admin","otra/B")}),quien
        suyo=("bloqueos",3,"grupo","general/A")
        for rol,s in (("vecino",400),("codo",400),("alumno",403)):
            await x.orden(rol,"POST","aula/soltar",dict(id=suyo),s)
        await paso("gestor","POST","aula/soltar",dict(id=suyo))
        assert [b["de"] for b in x.ve["docente"]["bloqueos"]]==["Codo"]
        await paso("codo","POST","aula/soltar",dict(id=("bloqueos",7,"despliegue","d1")))
        assert not x.ve["docente"]["bloqueos"] and len(x.ve["admin"]["bloqueos"])==1
        # Enseñar una pantalla y dejar de enseñarla
        await paso("docente","POST","aula/mostrar",dict(ambito=GRUPO,escritorio="m"))
        await paso("codo","POST","aula/mostrar",dict(ambito=TALLER,escritorio="e"))
        assert x.ve["libre"]["muestra"]==dict(escritorio="m",de="Docente",titular="Docente",ajena=False)
        assert (x.ve["suelto"]["muestra"]["escritorio"],x.ve["suelto"]["muestra"]["ajena"])==("e",True) and x.ve["examinada"]["muestra"]["escritorio"]=="m"
        assert len(x.ve["docente"]["muestras"])==2 and len(x.ve["codo"]["muestras"])==1 and not x.ve["vecino"]["muestras"]
        # Una emisión: quién mira
        ruta="e/emision/pantalla"
        uno=await x.x.abre("docente",ruta)
        otro=await x.x.abre("gestor",ruta)
        await uno.imagenes(1)
        await otro.imagenes(1)
        await x.comparar(tope=3)
        e=next(e for e in x.ve["admin"]["escritorios"] if e["id"]=="e")
        assert nombres(e["dentro"])=={"Docente","Gestor"} and e["en_uso"] is False and not any("dentro" in e for e in x.ve["alumno"]["escritorios"]),e
        await uno.cierra()
        await otro.cierra()
        for _ in range(50):
            await x.comparar(tope=3)
            if not any("dentro" in e for e in x.ve["admin"]["escritorios"]):
                break
        else:
            raise AssertionError("Sigue constando quien ya se ha ido")
        for m in x.x.maquinas["e"]:             # la de mentira solo ve que se han ido al enviar algo
            for _ in m.abiertas:
                m.puntos.put_nowait((0,0,1,1))
        await espera(lambda: not any(m.abiertas for m in x.x.maquinas["e"]),5,lambda: "Sigue abierta la conexión con la máquina")
        await paso("codo","POST","aula/no-mostrar",dict(id=("muestras",7,"despliegue","d1")))
        await paso("docente","POST","escritorios/m/apagar",{})
        assert not x.ve["docente"]["muestras"] and x.ve["libre"]["muestra"] is None
        # Quien ya no codirige deja de verlo todo, aunque la clase siga parada
        await paso("codo","POST","aula/bloquear",dict(ambito=TALLER))
        await paso("docente","POST","despliegues/d1/codocentes",dict(personas=[]))
        assert {d["id"] for d in x.ve["codo"]["despliegues"]}=={"d5"} and not x.ve["codo"]["tareas"] and not x.ve["codo"]["ayudas"]
        # Ver como otra persona: lo suyo, ni más ni menos
        await x.suplente(4,"como alumno")
        await x.suplente(3,"como docente")
        v=await x.comparar((*TODOS,"como alumno","como docente"))
        def fijo(d):
            return {k:q for k,q in d.items() if k in ("despliegues","ayudas","bloqueos","muestras","mensajes","muestra","tareas","reservables","recados","redes_usables","copias")}
        for rol in ("alumno","docente"):
            assert fijo(v[rol])==fijo(v["como "+rol]),rol


async def clase(cliente):
    """Despliegues, tareas y redes creados por la API, con claves distintas en cada portal."""
    def antes(a):
        gente(a)
        examen(a)
        a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
        a.hacer("UPDATE despliegues SET creado=creado+rowid")
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",'{"en_despliegue":60}')
    async with estados(cliente,antes) as x:
        async def paso(*o,estado=200):
            r=await x.orden(*o,estado=estado)
            await x.comparar(tope=4)
            return r
        d=("d","Taller nuevo")
        await paso("docente","POST","despliegues",dict(nombre=d[1],para=[PARA_A],piezas=[PIEZA,{**PIEZA,"nombre":"Otro"}],detalle="Uno"),estado=201)
        nuevo=lambda rol: next((q for q in x.ve[rol]["despliegues"] if q["nombre"]==d[1]),None)
        assert len(nuevo("docente")["piezas"])==2 and nombres(nuevo("docente")["gente"])=={"Alumno","Libre","Examinada"} and not nuevo("codo")
        await paso("docente","POST",["despliegues",d,"codocentes"],dict(personas=[7]))
        assert not nuevo("codo")["mio"] and nuevo("docente")["codocentes"]==[dict(id=7,nombre="Codo")]
        ve=lambda rol: {e["nombre"] for e in x.ve[rol]["escritorios"] if e.get("despliegue_nombre")==d[1]}
        assert len(ve("alumno"))==2,x.ve["alumno"]["escritorios"]
        # Con el despliegue oculto no se ven ni sus escritorios ni sus tareas
        aula=("e",d[1],4,"Aula")
        if aula not in x.cual[0]:
            aula=next(k for k in x.cual[0] if k[0]=="e" and k[1:3]==(d[1],4))
        await paso("docente","POST","tareas",dict(titulo="Práctica",detalle="Lee",escritorios=[aula,"e","f"],recoge=False),estado=201)
        t=("t","Práctica")
        assert t not in x.cual[0]                               # sin repartir no la ve nadie
        for lado in (0,1):
            x.cual[lado][t]=x.ultimas[lado]["id"]
        for lado,url in enumerate(x.x.urls):
            async with cliente.put(f"{url}/api/tareas/{x.cual[lado][t]}/archivos?nombre=a.txt",headers=x.x.cabeceras(url,"docente"),data=b"hola") as r:
                assert r.status in (200,201),await r.text()
        await paso("docente","POST",["tareas",t,"repartir"],{})
        assert next(q for q in x.ve["docente"]["tareas"] if q["titulo"]==t[1])["archivos"]==1 and len(x.ve["alumno"]["tareas"])==3 and not x.ve["codo"]["tareas"]
        await paso("docente","POST",["despliegues",d,"ver"],dict(visible=False))
        assert not ve("alumno") and len(ve("docente"))>=2 and len(x.ve["alumno"]["tareas"])==2
        await paso("docente","POST",["despliegues",d,"ver"],dict(visible=False,persona=4,pieza=("z",d[1],"Otro")))
        await paso("docente","POST",["despliegues",d,"ver"],dict(visible=True))
        await paso("docente","POST",["despliegues",d,"editar"],dict(nombre=d[1],detalle="Dos",restaurable=True))
        # Una tarea del despliegue la ven también sus codocentes. La clave de este es distinta en cada portal
        await paso("codo","POST","tareas",dict(titulo="Del taller",detalle="",despliegue="d1",escritorios=["e","s"],recoge=True),estado=201)
        await paso("alumno","POST","aula/bloquear",dict(ambito=GRUPO),estado=403)
        await paso("docente","DELETE",["tareas",t])
        assert not {q["titulo"] for q in x.ve["alumno"]["tareas"]}&{"Práctica"}
        # Redes
        await paso("docente","POST","redes",dict(nombre="Prácticas",grupo="A"))
        r=next(q["id"] for q in x.ve["docente"]["redes_usables"] if q["nombre"]=="Prácticas")
        await paso("docente","POST",f"redes/{r}/conectar",dict(escritorios=["e","f"]))
        await paso("docente","POST",f"redes/{r}/compartir",dict(con=[dict(con="grupo",valor="general/A")]))
        assert "Prácticas" in nombres(x.ve["libre"]["redes_usables"]) and "Prácticas" not in nombres(x.ve["suelto"]["redes_usables"])
        await paso("docente","POST","redes-personales",dict(grupo="general/A"))
        e=next(e for e in x.ve["alumno"]["escritorios"] if e["id"]=="e")
        assert {q["clase"] for q in e["redes"]}=={"grupo","personal"},e["redes"]
        await paso("docente","DELETE",f"redes/{r}")
        # Quitar un equipo y eliminarlo todo
        await paso("docente","POST",["despliegues",d,"quitar"],dict(persona=6))
        await paso("docente","DELETE",["despliegues",d],estado=202)
        assert not nuevo("admin")


def con_fines(a):
    """Un horario y una reserva que se acercan, con distinto trato según quién mire."""
    gente(a)
    t=time.time()
    pronto=datetime.datetime.now()+datetime.timedelta(minutes=6)
    tarde=pronto+datetime.timedelta(hours=2)
    for n,(ambito,objeto,cuando,activo) in enumerate((("escritorio","e",pronto,1),("grupo","general/A",pronto+datetime.timedelta(minutes=1),1),("escritorio","g",tarde,1),("escritorio","s",pronto,0),("escritorio","x",pronto,1),("despliegue","d1",pronto+datetime.timedelta(minutes=2),1)),1):
        a.hacer("INSERT INTO horarios(id,nombre,persona,ambito,objeto,dias,encender,apagar,activo,creado) VALUES(?,'H',1,?,?,'0123456','',?,?,0)",n,ambito,objeto,f"{cuando:%H:%M}",activo)
    a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',9,1,1,5),('libre','Opcional','',9,0,1,6)")
    a.hacer("INSERT INTO compartido VALUES('recurso','lic','todos','')")
    for e,recurso,falta in (("e","lic",100),("l","lic",800),("m","lic",700),("g","lic",5000),("s","libre",300),("x","lic",400)):
        a.hacer("INSERT INTO usa VALUES(?,?,?)",e,recurso,t+falta)
        if recurso=="lic":
            a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','lic','R',2,'general','escritorio',?,1,?,?,10,0)",e,t-100,t+falta)
    examen(a)


async def fines(cliente):
    """Lo que se va a parar, y por qué. Cada portal lo repasa cada cinco segundos."""
    async with estados(cliente,con_fines) as x:
        v=await x.comparar(tope=CADA+3)
        fin={rol:{e["id"]:e["fin"] and (e["fin"]["por"],e["fin"]["horario"]) for e in v[rol]["escritorios"]} for rol in v}
        # Manda lo primero que llegue, y el número del horario es de quien lo gobierna
        assert {k:fin["docente"][k] for k in "eflgms"}==dict(e=("reserva",0),f=("horario",2),l=("horario",2),g=("horario",6),m=("reserva",0),s=("horario",6)),fin
        assert fin["alumno"]["f"]==("horario",0)==fin["libre"]["l"] and fin["examinada"]["x"] is None,fin
        # Una reserva nueva, por la API
        manana=f"{datetime.date.today()+datetime.timedelta(days=1)}"
        await x.orden("admin","POST","reservas",dict(recurso="lic",titulo="Clase",ambito="grupo",objeto="general/A",puestos=2,fecha=manana,desde="10:00",hasta="11:00"),200)
        await x.orden("docente","POST","horarios",dict(nombre="Nuevo",ambito="escritorio",objeto="m",dias=list(range(7)),encender="",apagar=f"{datetime.datetime.now()+datetime.timedelta(minutes=5):%H:%M}"),200)
        while next(e for e in (await x.comparar(tope=CADA+3))["docente"]["escritorios"] if e["id"]=="m")["fin"]["por"]!="horario":
            await asyncio.sleep(.2)
        # Al alargar o anular una reserva, su hora cambia. Lo parado sigue teniendo horario.
        await x.orden("admin","DELETE","reservas/3",estado=200)
        await x.orden("docente","POST","escritorios/m/apagar",{},200)
        await x.comparar(tope=CADA+3)


async def sitio(cliente):
    """Una clase con reserva de memoria necesita sitio: avisa a quien estorba antes de que empiece."""
    def antes(a):
        gente(a)
        examen(a)
        t=time.time()
        a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) VALUES('s','memoria','R',2,'general','grupo','otra/B',?,?,?,10,1,0)",16384-3*1024,t+200,t+4000)
        for n,e in enumerate("egmslxyof"):
            a.hacer("UPDATE escritorios SET visto=? WHERE id=?",100+n,e)
    async with estados(cliente,antes) as x:
        v=await x.comparar(tope=CADA+3)
        l={e["id"] for e in v["admin"]["escritorios"] if e["fin"] and e["fin"]["por"]=="sitio"}
        assert l and l<set("emslxyof"),l


async def copias(cliente):
    """El aviso de las copias solo lo recibe administración. Con una en marcha, los dos lo dicen."""
    casos=dict(nada={},activa=dict(copias=dict(activa=True,desde=time.time()-3*DIA,cada="dia")),semana=dict(copias=dict(activa=True,desde=time.time()-3*DIA,cada="semana")),
               vieja=dict(copias=dict(activa=True,desde=5,cada="semana"),copias_ultima=dict(ok=True,cuando=time.time()-10*DIA,texto="")),
               reciente=dict(copias=dict(activa=True,desde=5),copias_ultima=dict(ok=True,cuando=time.time()-DIA,texto="")),
               mal=dict(copias=dict(activa=True,desde=5),copias_ultima=dict(ok=False,cuando=time.time(),texto="No hay sitio.")))
    async def pedir(url,ficha):
        async with cliente.get(url+"/api/estado",headers={"Cookie":"vdi_sesion="+ficha}) as r:
            return (await r.json()).get("copias")
    async def caso(ajustes):
        def antes(a):
            for k,v in ajustes.items():
                a.ajustar(k,v)
        async with portales(antes) as (_,original,datos,sesiones):
            async with rust(datos) as base:
                py,rs=[await pedir(u,sesiones["admin"]) for u in (original,base)]
                assert py==rs and py,(ajustes,py,rs)
                assert [await pedir(u,sesiones["gestor"]) for u in (original,base)]==[None,None]
                return rs["aviso"]
    async def en_marcha():
        m=copias_solo.almacen("vdi-g")
        m.nuevo("vdi-g","vdi-base",copias_solo.disco(random.Random(2).randbytes(48<<20),"vdi-base"))
        async with copias_solo.dos(cliente,m) as (py,rs,_,_,sesiones,_):
            for lado in (py,rs):
                assert not (await pedir(lado.url,sesiones["admin"]))["trabajando"]
                await lado("POST","copias",cod=202)
                assert (await pedir(lado.url,sesiones["admin"]))["trabajando"] is True,lado.url
                await lado.fin()
                assert await pedir(lado.url,sesiones["admin"])==dict(aviso="",trabajando=False)
    *l,_=await asyncio.gather(*map(caso,casos.values()),en_marcha())
    avisos=dict(zip(casos,l))
    assert not avisos["nada"] and avisos["activa"]==avisos["vieja"]!="" and not avisos["semana"] and not avisos["reciente"] and "No hay sitio" in avisos["mal"],avisos


async def al_azar(cliente,semilla):
    """Órdenes al azar de cualquiera. Tras cada una, el estado de todas las personas es el mismo en los dos portales."""
    azar=random.Random(semilla)
    ids=("e","f","g","l","m","o","s","x","y","b","nada")
    ambitos=(GRUPO,TALLER,dict(tipo="grupo",valor="general/S"),dict(tipo="grupo",valor="otra/B"),dict(tipo="despliegue",valor="d2"),dict(tipo="grupo",valor="general/B"))
    async with estados(cliente,sembrar) as x:
        await x.comparar(tope=CADA)
        hechas=0
        def una():
            e,amb,q=azar.choice(ids),azar.choice(ambitos),azar.choice((True,False))
            llaves=[k for k in x.cual[0] if k[0] in ("bloqueos","muestras")] or ["nada"]
            tareas=[k for k in x.cual[0] if k[0]=="t"] or ["nada"]
            t=azar.choice(tareas)
            return azar.choices((
                ("POST","ayuda",dict(escritorio=e,pedir=q)),
                ("POST",f"ayuda/{azar.randint(1,30)}/atendida",{}),
                ("POST","mensajes",dict(texto=f"M {azar.random()}",**azar.choice((dict(escritorio=e),dict(ambito=amb))))),
                ("POST","mensajes/leidos",dict(ids=azar.sample(range(1,200),60))),
                ("POST","aula/bloquear",dict(ambito=amb)),
                ("POST","aula/mostrar",dict(ambito=amb,escritorio=e)),
                ("POST",azar.choice(("aula/soltar","aula/no-mostrar")),dict(id=azar.choice(llaves))),
                ("POST",f"escritorios/{e}/{azar.choice(('encender','apagar','forzar'))}",{}),
                ("POST","tareas",dict(titulo=f"T {azar.random()}",detalle="",escritorios=azar.sample(("e","f","l","m","g","s"),2),recoge=True,despliegue=azar.choice((None,"d1")))),
                ("POST",["tareas",t,"entregar"],dict(escritorio=e)),
                ("DELETE",["tareas",t],None),
                ("POST",f"despliegues/{azar.choice(('d1','d2','d5'))}/ver",dict(visible=q,**azar.choice(({},dict(persona=azar.choice((4,5,6,8))))))),
                ("POST",f"despliegues/{azar.choice(('d1','d2'))}/codocentes",dict(personas=azar.choice(([],[7],[3,7],[2])))),
                ("POST",f"recursos/escritorio/{e}/redes",dict(redes=azar.sample((0,1,2,5),2))),
                ("POST",f"recursos/escritorio/{e}/usos",dict(usos=azar.sample(("lic","suyo","otro"),azar.randint(0,2)))),
                ("DELETE",f"recados/{azar.randint(1,8)}",None),
            ),(4,2,3,1,3,3,4,3,2,1,1,2,1,2,2,1))[0]
        for n in range(90):
            rol,o=azar.choices(TODOS,(3,5,3,5,2,1,2,1,1,1))[0],una()
            r=await x.orden(rol,*o)
            hechas+=not (isinstance(r,dict) and "error" in r)
            try:
                await x.comparar(tope=4)
            except AssertionError as err:
                raise AssertionError(semilla,n,rol,o) from err
        assert hechas>25,hechas


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async def uno(f,*mas):
            antes=time.monotonic()
            await f(cliente,*mas)
            if "-v" in sys.argv:
                print(f.__name__,*mas,round(time.monotonic()-antes,1))
        await asyncio.gather(uno(recorrido),uno(clase),uno(fines),uno(sitio),uno(copias),*(uno(al_azar,n) for n in (1,2,3)))


if __name__=="__main__":
    asyncio.run(principal())
