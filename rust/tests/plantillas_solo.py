"""Versiones, copias y conversión de plantillas frente a Python, y el espacio que ocupa cada cosa."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
import random
import re
import sqlite3
from types import SimpleNamespace

import aiohttp
from aiohttp.test_utils import TestServer
from papelera import preparar
from solo_base import Falso, portales, registro, rust, web
from vdi import windows

# Aquí se mira la cola de sobrantes: Rust la vacía a los 10 s si ha cambiado, o sea, con la máquina cargada.
os.environ["VDI_PRUEBA_SIN_ESCOBA"]="1"

# El agente de un Windows preparado contesta siempre
windows.listo=lambda m,u:m.listo(u)
windows.generalizar=lambda m,u:None

EQUIPO=dict(so="win11",firmware="segura",tpm=1,disco_bus="sata",tarjeta_red="e1000e",video="vga")
VISORES='{"navegador": true, "programa": true, "rdp": true, "pantallas": 2, "rdp_usuario": "aula"}'
LINUX=dict(so="linux",firmware="uefi",tpm=0,disco_bus="virtio",tarjeta_red="virtio",video="qxl")
FABRICA="debian13xfce"


class Motor(Falso):
    """Los discos de la simulación de Rust no ocupan nada."""
    def __init__(self,discos=()):
        super().__init__()
        for n in discos:
            self.nuevo(n)
    def volumen(self,n):
        return {**super().volumen(n),"ocupado":0}
    def pozo(self):
        return self
    def listVolumes(self):
        return list(self.discos)
    def storageVolLookupByName(self,n):
        return SimpleNamespace(info=lambda:(0,540672,540672))
    def createXMLFrom(self,xml,_):                        # solo copia las variables UEFI
        self.discos.add(re.search("<name>(.+?)</name>",xml)[1])


def plantilla(a,i,dueno,volumen,estado="lista",**k):
    k=dict(id=i,nombre="P "+i,detalle="De "+i,volumen=volumen,estado=estado,creado=len(i),dueno=dueno,**k)
    a.hacer(f"INSERT INTO plantillas({','.join(k)}) VALUES({','.join('?'*len(k))})",*k.values())


def escritorio(a,i,dueno,base,**k):
    k={**dict(id=i,nombre=i,dueno=dueno,creador=dueno,plantilla=base,uuid="uuid-"+i,volumen="vdi-"+i,ram=1024,cpu=1,red="aislada",estado="apagado",creado=0),**k}
    a.hacer(f"INSERT INTO escritorios({','.join(k)}) VALUES({','.join('?'*len(k))})",*k.values())


def inicio(a):
    preparar(a)
    a.hacer("UPDATE personas SET grupo='A' WHERE id=3")
    a.crear_persona("externo","Externo","B","docente",categoria="otra",cifrada="externa$$")
    plantilla(a,"win",3,"vdi-win",equipo=json.dumps(EQUIPO),nvram="vdi-win-vars.fd",windows=VISORES)
    plantilla(a,"linux",3,"vdi-linux",equipo=json.dumps(LINUX),nvram="vdi-linux-vars.fd")
    plantilla(a,"doc",3,"vdi-doc")
    plantilla(a,"oculta",3,"vdi-doc",activa=0)
    plantilla(a,"tirada",3,"vdi-tirada","papelera")
    plantilla(a,"ajena",7,"vdi-ajena")
    plantilla(a,"nadie",None,"vdi-nadie")
    plantilla(a,"usada",3,"vdi-usada")
    escritorio(a,"t",3,"usada",estado="papelera")
    a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('escritorio','t','t',3,3,'Docente',1,4000000000)")
    a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('plantilla','tirada','P tirada',3,3,'Docente',1,4000000000)")
    escritorio(a,"sinwin",3,"win",estado="apagado",so="win11",edita="win")
    for d,dueno,base in (("d1",3,"doc"),("d2",3,"doc"),("d3",7,"linux")):
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES(?,?,?,'general',1)",d,"Clase "+d,dueno)
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES(?,?,'Pieza',?,1024,1,'aislada','{}',1)","p"+d,d,base)


DISCOS=["vdi-"+n for n in ("base","e","f","g","win","linux","doc","obra","tirada","ajena","nadie","usada","t","sinwin")]


class Par:
    """Los mismos pasos en los dos portales. Los números que inventa cada uno se cambian por un nombre."""
    def __init__(self,cliente,a,original,base,sesiones):
        self.cliente,self.a,self.urls,self.sesiones,self.ids=cliente,a,(original,base),sesiones,({},{})

    def limpio(self,lado,x):
        s=x if isinstance(x,str) else json.dumps(x,sort_keys=True,ensure_ascii=False)
        for k,i in self.ids[lado].items():
            s=s.replace(i,"<"+k+">")
        return re.sub(r"-[0-9a-f]{8}(?=\.qcow2|-vars)","-#",s)

    def fila(self,lado,f):
        return self.limpio(lado,[json.loads(v) if isinstance(v,str) and v[:1]=="{" else v for v in f])

    async def __call__(self,rol,metodo,ruta,d=None,cod=200,nuevo=None):
        res=[]
        for lado,url in enumerate(self.urls):
            r=re.sub(r"<(\w+)>",lambda m:self.ids[lado][m[1]],ruta)
            async with self.cliente.request(metodo,url+"/api/"+r,headers={"Origin":url,"Cookie":"vdi_sesion="+self.sesiones[rol]},json=d) as x:
                cuerpo=await x.json()
                if ruta.endswith("/detalle") and x.status==200:
                    assert not cuerpo.pop("ocupado") and cuerpo.pop("capacidad") in (0,20<<30)      # Rust aún no la mide aquí
                if nuevo and x.status==201:
                    assert re.fullmatch("[0-9a-f]{12}",cuerpo["id"]),cuerpo
                    self.ids[lado][nuevo]=cuerpo["id"]
                res.append((x.status,x.headers["Content-Type"],x.headers["Cache-Control"],self.limpio(lado,cuerpo)))
        assert res[0]==res[1] and (cod is None or res[0][0]==cod),(rol,ruta,d,cod,res)
        return res[0][0],json.loads(res[0][3])

    async def hasta(self,i,*estados):
        i=self.ids[0].get(i,i)
        await hasta(self.a,i,*estados)

    def tablas(self,datos,*consultas):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            for sql in consultas:
                py,rs=(sorted(self.fila(n,f) for f in bd.execute(sql)) for n,bd in enumerate((self.a.db,db)))
                assert py==rs,(sql,[x for x in py if x not in rs],[x for x in rs if x not in py])
            py,rs=([self.limpio(n,list(f)) for f in registro(bd)] for n,bd in enumerate((self.a.db,db)))
            assert py==rs,(py,rs)
            py,rs=({v for v, in bd.execute("SELECT volumen FROM sobrantes")} for bd in (self.a.db,db))
            usan={v for v, in db.execute("SELECT volumen FROM plantillas UNION SELECT nvram FROM plantillas UNION SELECT volumen FROM escritorios UNION SELECT nvram FROM escritorios")}
        # Python borra enseguida lo que ya no usa nadie. Rust lo deja en la cola, sin apuntar nada que se siga usando.
        limpio={self.limpio(0,v) for v in py}
        assert limpio<={self.limpio(1,v) for v in rs},(py,rs)
        assert not [v for v in rs&usan if self.limpio(1,v) not in limpio],(py,rs,usan)
        assert not py-self.motor.discos,(py,self.motor.discos)
        return {self.limpio(1,v) for v in rs}


async def hasta(a,i,*estados):
    for _ in range(400):
        if (a.escritorio(i) or {}).get("estado") in estados and i not in getattr(getattr(a,"servicio",None),"ocupados",()):
            return
        await asyncio.sleep(.02)
    raise AssertionError((i,estados,a.escritorio(i)))


@asynccontextmanager
async def par(cliente,semilla=inicio):
    motor=Motor(DISCOS)
    async with portales(semilla,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Par(cliente,a,original,base,sesiones)
            yield p
        p.motor=motor
        p.sobran=p.tablas(datos,ESCRITORIOS,PLANTILLAS,*OTRAS)
        async with rust(datos):                           # reiniciar no cambia nada
            pass
        assert p.tablas(datos,ESCRITORIOS,PLANTILLAS,*OTRAS)==p.sobran


ESCRITORIOS="SELECT id,nombre,dueno,creador,plantilla,volumen,ram,cpu,red,estado,aviso,generacion,version,edita,tocado IS NULL,encendido IS NULL,so,firmware,tpm,disco_bus,tarjeta_red,video,arranque,disco_gb,temporal,apagar_tras,detalle,nvram,visores,coalesce(windows,'') FROM escritorios"
PLANTILLAS="SELECT id,nombre,detalle,volumen,estado,dueno,activa,version,equipo,coalesce(nvram,''),coalesce(windows,''),portada FROM plantillas"
OTRAS=("SELECT tipo,objeto,nombre,dueno,quien,lote FROM papelera","SELECT * FROM compartido","SELECT escritorio,titulo,persona,ram,cpu,abierto FROM usos",
       "SELECT nombre,clase,dueno,rango FROM redes","SELECT escritorio,numero FROM tarjetas")


async def versiones(cliente):
    async with par(cliente) as p:
        # Permisos
        for ruta in ("plantillas/doc/duplicar","plantillas/doc/abrir","plantillas/doc/convertir","discos/e/publicar"):
            await p("alumno","POST",ruta,{},403)
        for rol,i,cod in (("docente","base",404),("docente","nadie",404),("gestor","nadie",404),("gestor","ajena",404),("admin","sin-plantilla",404),("admin","tirada",404),("admin","no",404)):
            for que in ("abrir","convertir"):
                await p(rol,"POST",f"plantillas/{i}/{que}",{},cod)
        for rol,i in (("docente","base"),("docente","ajena"),("gestor","ajena"),("docente","oculta"),("admin","sin-plantilla"),("docente","tirada"),("admin","no")):
            await p(rol,"POST",f"plantillas/{i}/duplicar",{},400)
        # Duplicar
        for n in (None,5,""," ","a"*41,"a\u200bb"):
            await p("docente","POST","plantillas/win/duplicar",dict(nombre=n),400)
        await p("docente","POST","plantillas/win/duplicar",dict(nombre="  Copia   de aula "),201,"copia")
        await p("admin","POST",f"plantillas/{FABRICA}/duplicar",dict(nombre="Fábrica"),201,"fabrica")
        await p("admin","POST","plantillas/base/compartir",dict(lista=[dict(con="grupo",valor="general/A")]))
        await p("docente","POST","plantillas/base/duplicar",dict(nombre="De la gestión"),201,"suya")
        await p("docente","GET","plantillas/<copia>/detalle")
        # Datos no válidos
        for d in (dict(ram=1000),dict(ram="1024"),dict(ram=True),dict(ram=None),dict(ram=1024.0),dict(cpu=5),dict(cpu=0),dict(cpu=None),dict(cpu=True),dict(ram=1,cpu=9)):
            await p("docente","POST","plantillas/doc/abrir",d,400)
            await p("admin","POST",f"plantillas/{FABRICA}/convertir",d,400)
        azar=random.Random(7)
        campos=dict(ram=(1024,2048,3000),cpu=(1,2,8),temporal=(True,False,1),detalle=("Bien",None,5,"a"*256," "),video=("vga","otra",3),disco_bus=("sata","ide"),
                    tarjeta_red=("e1000e",None),arranque=("cd","red"),apagar_tras=(0,60,5,"60"),apagar_inactivo=(30,-1),parar_solo=("60","x"),so=("win11","",5),
                    disco_gb=(10,500,"9"),visores=({},{"pantallas":9},{"rdp":True},[],{"navegador":False,"programa":False}),red_practicas=(99,"99","x"),nombre=("x",5),dueno=(4,),plantilla=("base",),
                    nombres=(["A"],),encender=(False,True),medio=("iso",))
        # «memoria» se rechaza al final del todo: no se crea nada y se ve cuál de los fallos manda.
        for _ in range(150):
            d={k:azar.choice(v) for k,v in campos.items() if azar.random()<.25}
            ruta=azar.choice(("doc/abrir","linux/abrir","win/abrir","<suya>/convertir"))
            cod,_=await p("docente","POST","plantillas/"+ruta,{**d,"recurso":"memoria"},None)
            assert cod in (400,404,409),(ruta,d,cod)
        # Cambiar la plantilla y publicarla
        await p("docente","POST","plantillas/linux/abrir",dict(ram=1024,cpu=1,red_practicas="personal",detalle="Con cambios",nombre="No cuenta",visores=dict(rdp=True)),201,"obra1")
        await p.hasta("obra1","listo")
        await p("docente","POST","plantillas/linux/abrir",{},409)
        await p("gestor","POST","plantillas/linux/abrir",dict(ram=1024,cpu=1),201,"obra2")
        await p.hasta("obra2","listo")
        await p("docente","POST","discos/e/publicar",{},404)
        await p("docente","POST","discos/<obra2>/publicar",{},404)
        await p("admin","POST","discos/e/publicar",{},404)
        await p("docente","POST","discos/sinwin/publicar",{},409)
        await p("docente","POST","discos/<obra1>/publicar",{},202)
        await p.hasta("obra1","apagado")
        await p("docente","POST","discos/<obra1>/publicar",{},409)
        await p("gestor","POST","discos/<obra2>/publicar",{},202)
        await p.hasta("obra2","apagado")
        # Lo nuevo sale de la versión publicada y lo de antes sigue en la suya hasta que se restaura
        await p("docente","POST","escritorios",dict(nombre="Nuevo",plantilla="linux",ram=1024,cpu=1,red="aislada"),201,"nuevo")
        await p.hasta("nuevo","apagado")
        await p("docente","POST","escritorios/<obra1>/restaurar",{})
        await p.hasta("obra1","apagado")
        # Sin preparar, Windows se queda encendido y dice por qué
        await p("docente","POST","escritorios/sinwin/encender",{})
        await p.hasta("sinwin","listo")
        await p("docente","POST","discos/sinwin/publicar",{},202)
        for _ in range(200):
            if (e:=p.a.escritorio("sinwin"))["estado"]=="listo" and e["aviso"]:
                break
            await asyncio.sleep(.02)
        # Y ya preparado, la plantilla se lleva su cuenta de escritorio remoto
        await p("docente","POST","plantillas/<copia>/abrir",dict(ram=1024,cpu=1),201,"obra3")
        await p.hasta("obra3","listo")
        await p("docente","POST","discos/<obra3>/publicar",{},202)
        await p.hasta("obra3","apagado")
        # La de fábrica también admite versiones. Su disco original no se retira nunca
        await p("admin","POST",f"plantillas/{FABRICA}/abrir",dict(ram=1024,cpu=1,temporal=True),201,"obra4")
        await p.hasta("obra4","listo")
        await p("admin","POST","discos/<obra4>/publicar",{},202)
        await p.hasta("obra4","apagado")
        # Con la plantilla en la papelera, en manos de otra persona o eliminada no se publica
        await p("docente","POST","plantillas/oculta/abrir",dict(ram=1024,cpu=1),201,"obra5")
        await p.hasta("obra5","listo")
        await p("gestor","POST","plantillas/oculta/dueno",dict(dueno=2))
        await p("docente","POST","discos/<obra5>/publicar",{},404)
        await p("docente","POST","escritorios/<obra5>/forzar",{})
        await p.hasta("obra5","apagado")
        await p("gestor","POST","plantillas/oculta/borrar",dict(arrastrar=1))
        await p.hasta("obra5","papelera")
        await p("gestor","POST","discos/<obra5>/publicar",{},404)
        # Convertir
        await p("admin","POST",f"plantillas/{FABRICA}/convertir",{},409)
        await p("docente","POST","plantillas/usada/convertir",{},409)
        await p("docente","POST","plantillas/doc/convertir",{},409)
        await p("docente","POST","plantillas/linux/convertir",{},409)
        await p("docente","POST","plantillas/<suya>/convertir",dict(ram=1024,cpu=1,encender=True),201,"hecho")
        await p.hasta("hecho","apagado")
        await p("docente","GET","plantillas/<suya>/detalle",cod=404)
        await p("docente","POST","plantillas/<suya>/convertir",{},404)
        await p("docente","POST","escritorios/<hecho>/restaurar",{})
        await p.hasta("hecho","apagado")
    assert {"vdi-linux","vdi-linux-vars.fd"}<=p.sobran and not {web.BASE,"vdi-win-vars.fd"}&p.sobran,p.sobran


async def cuotas(cliente):
    def topes(a):
        inicio(a)
        a.hacer("DELETE FROM escritorios WHERE id IN('t','sinwin')")
        a.hacer("DELETE FROM papelera WHERE objeto='t'")
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",json.dumps(dict(plantillas=8,escritorios=1,disco=100)))
        a.hacer("INSERT INTO cuotas VALUES('persona','2',?)",json.dumps(dict(plantillas=0,marcha=0)))
        a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/A',?)",json.dumps(dict(plantillas=8)))
    async with par(cliente,topes) as p:
        poner=lambda ambito,clave,**k: p("admin","POST","cuotas",dict(ambito=ambito,clave=clave,**k))
        copia=lambda cod,rol="docente",i="doc",nuevo=None: p(rol,"POST",f"plantillas/{i}/duplicar",dict(nombre="Otra"),cod,nuevo)
        await copia(409,"gestor","base")
        await copia(201,nuevo="una")
        await copia(409)                                  # una en la papelera también cuenta
        await poner("persona","3",cuota=dict(plantillas=7,escritorios=1,disco=100))
        await copia(409)
        await poner("persona","3",cuota=dict(escritorios=1,disco=100))
        await copia(409)                                  # el grupo
        await poner("grupo","general/A",cuota={},limite={})
        await poner("categoria","general",cuota={},limite=dict(plantillas=3))
        await copia(409)
        await poner("categoria","general",cuota={},limite=dict(plantillas=None))
        await copia(201,nuevo="dos")
        abre=dict(ram=1024,cpu=1)
        await p("docente","POST","plantillas/doc/abrir",{**abre,"so":"linux","disco_gb":101},409)
        await p("docente","POST","plantillas/doc/abrir",abre,201,"obra1")
        await p.hasta("obra1","listo")
        await p("docente","POST","plantillas/linux/abrir",abre,409)
        await p("docente","POST","plantillas/<una>/convertir",abre,409)
        # Se crea, pero no se puede encender: queda parado con el motivo
        await p("gestor","POST","plantillas/linux/abrir",abre,201,"parado")
        await p.hasta("parado","apagado")
        await p("gestor","POST","discos/<parado>/publicar",{},409)
        # Lo convertido desaparece con su último escritorio
        await p("admin","POST","almacenaje/ajustes",dict(horas=0))
        await p("gestor","POST","plantillas/<dos>/convertir",abre,201,"hecho")
        await p.hasta("hecho","apagado")
        await p("gestor","DELETE","escritorios/<hecho>")
        for _ in range(200):
            if not p.a.escritorio(p.ids[0]["hecho"]):
                break
            await asyncio.sleep(.02)
        assert p.a.uno("SELECT estado FROM plantillas WHERE id=?",p.ids[0]["dos"])["estado"]=="convertida"
        for _ in range(3):                                # Python lo mira cada 30 segundos o al vaciar la papelera
            await p("admin","POST","papelera/vaciar",dict(ids=[]))
            await asyncio.sleep(.1)
        assert not p.a.uno("SELECT 1 FROM plantillas WHERE id=?",p.ids[0]["dos"])


def todo(ruta):
    with closing(sqlite3.connect(ruta)) as db:
        nombres=[n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        return {n:db.execute(f'SELECT * FROM "{n}"').fetchall() for n in nombres if n not in ("averias","desuso_usos")}


async def fallo(cliente):
    """Sin registro no hay cambio, tampoco en los discos de la simulación."""
    def listo(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET so='',estado='listo',encendido=1,tocado=1 WHERE id='sinwin'")
    casos=(("plantillas/doc/duplicar",dict(nombre="Otra"),201),("discos/sinwin/publicar",{},202),("plantillas/doc/abrir",dict(ram=1024,cpu=1),201),("plantillas/nueva/convertir",dict(ram=1024,cpu=1),201))
    def nueva(a):
        listo(a)
        plantilla(a,"nueva",3,"vdi-nueva")
    async with portales(nueva,Motor(DISCOS)) as (_,_,datos,sesiones):
        ruta=datos/"portal.db"
        async def pedir(base,r,d,rol="docente"):
            async with cliente.post(base+"/api/"+r,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]},json=d) as x:
                return x.status
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        antes=todo(ruta)
        async with rust(datos) as base:
            for r,d,_ in casos:
                assert await pedir(base,r,d)==500,r
            assert await pedir(base,"almacenaje/huerfanos",dict(volumenes=[]),"admin")==500
        assert todo(ruta)==antes
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("DROP TRIGGER rechazo")
        async with rust(datos) as base:
            for r,d,cod in casos:
                assert await pedir(base,r,d)==cod,r
        assert todo(ruta)!=antes


async def caida(cliente):
    """Una publicación, un guardado y una conversión a medias. Python arranca sobre otra copia."""
    def interrumpir(a):
        inicio(a)
        plantilla(a,"obra",3,"vdi-obra","guardando")
        a.hacer("INSERT INTO compartido VALUES('plantilla','obra','todos','')")
        a.hacer("UPDATE escritorios SET estado='guardando',so='',tocado=1 WHERE id='sinwin'")
        a.hacer("INSERT INTO sobrantes VALUES('vdi-plantilla-win-0a0a0a0a.qcow2')")
        plantilla(a,"vieja",3,"vdi-vieja","convertida")
        plantilla(a,"sigue",3,"vdi-sigue","convertida")
        escritorio(a,"s",3,"sigue")
    extra=["vdi-vieja","vdi-sigue","vdi-s","vdi-plantilla-win-0a0a0a0a.qcow2"]
    async with portales(interrumpir,Motor(DISCOS+extra)) as (a,_,datos,_):
        otra=datos.parent/"otra"
        otra.mkdir()
        with closing(sqlite3.connect(otra/"portal.db")) as db:
            a.db.backup(db)
        motor=Motor(DISCOS+extra)
        motor.encender(dict(volumen="vdi-sinwin",uuid="uuid-sinwin"))
        app=web.montar(otra,motor)
        b=app[web.PORTAL]
        srv=TestServer(app,host="127.0.0.1")
        try:
            await srv.start_server()
            await hasta(b.a,"sinwin","listo")
            await b.por_nombre["almacenaje"].tarea()
            for _ in range(2):                            # repetir el arranque no cambia nada más
                async with rust(datos):
                    pass
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                for sql in ("SELECT id,volumen,estado,version FROM plantillas ORDER BY id","SELECT id,estado,aviso,volumen,edita,encendido IS NULL FROM escritorios ORDER BY id","SELECT * FROM compartido"):
                    py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (b.a.db,db))
                    assert py==rs,(sql,py,rs)
                assert ("obra",) not in db.execute("SELECT id FROM plantillas").fetchall()
                sobran={v for v, in db.execute("SELECT volumen FROM sobrantes")}
                assert sobran=={"vdi-obra","vdi-vieja","vdi-plantilla-win-0a0a0a0a.qcow2"} and not sobran&motor.discos,(sobran,motor.discos)
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            await srv.close()
            b.a.db.close()


async def espacio(cliente):
    """Rust no mide discos en la simulación: se comparan las listas, las capacidades y los permisos."""
    def cosas(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET disco2='vdi-e2',disco2_gb=30 WHERE id='e'")
        for n in ("p1","p2"):
            a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,disco) VALUES(?,'e',?,?,1,'manual',20)",n,n,"vdi-"+n)
        a.hacer("INSERT INTO sobrantes VALUES('vdi-vieja'),('vdi-win')")
        for q,autor,tipo,valor,cat in (("q1",3,"grupo","general/A","general"),("q2",2,"grupo","","general"),("q3",7,"grupo","otra/B","otra"),("q4",3,"despliegue","d1","general"),("q5",3,"moodle","x","general")):
            a.hacer("INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado) VALUES(?,?,?,?,?,'Alguien',?,1)",q,"Entrega "+q,autor,tipo,valor,cat)
            for persona,borrada in ((4,None),(5,9)):
                x=f"{q}-{persona}"
                a.hacer("INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,disco2,equipo,por,solicitada,congelada,viva,huella,huellas,bytes,borrada) "
                        "VALUES(?,?,?,'Nombre','u','A','e','e',?,?,'{}','persona',1,1,0,'','{}',5,?)",x,q,persona,"vdi-x"+x,"vdi-y"+x,borrada)
    entregados=[f"vdi-{l}q{n}-4" for l in "xy" for n in range(1,6)]
    motor=Motor([n for n in DISCOS if n!="vdi-obra"]+["vdi-e2","vdi-p1","vdi-p2","vdi-vieja",*entregados])
    async with portales(cosas,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Par(cliente,a,original,base,sesiones)
            usados=["vdi-e","vdi-e2","vdi-g","vdi-t","vdi-tirada","vdi-p1","vdi-vieja","vdi-xq1-4","vdi-win",web.BASE,"otro","../x",""]
            for rol in ("alumno","docente","gestor"):
                await p(rol,"GET","almacenaje/huerfanos",cod=403)
                await p(rol,"POST","almacenaje/huerfanos",dict(volumenes=usados),403)
            await p("alumno","GET","almacenaje",cod=403)
            largos={}
            for rol in ("docente","gestor","admin"):
                vistas=[]
                for url in p.urls:
                    async with cliente.get(url+"/api/almacenaje",headers={"Cookie":"vdi_sesion="+sesiones[rol]}) as r:
                        vistas.append((r.status,r.headers["Content-Type"],r.headers["Cache-Control"],await r.json()))
                assert vistas[0][3].pop("disco")=={"total":10**12,"libre":10**11}==vistas[1][3].pop("disco")
                assert vistas[0]==vistas[1] and vistas[0][0]==200,(rol,vistas)
                largos[rol]=[len(vistas[0][3][k]) for k in ("escritorios","plantillas","entregas")]
            assert set(vistas[0][3])=={"escritorios","plantillas","entregas","versiones","pupitre"}
            e=next(x for x in vistas[0][3]["escritorios"] if x["id"]=="e")
            assert e["puntos"]==2 and e["capacidad"]==20<<30
            assert any(x["comparte"] for x in vistas[0][3]["plantillas"]) and any(x["papelera"] for x in vistas[0][3]["escritorios"])
            assert largos["docente"]!=largos["gestor"]!=largos["admin"],largos
            assert (await p("admin","GET","almacenaje/huerfanos"))[1]==[]
            for v in (None,5,"vdi-e",{},{"a":1},[1],["vdi-e",None],[["vdi-e"]],[True]):
                await p("admin","POST","almacenaje/huerfanos",dict(volumenes=v),400)
            await p("admin","POST","almacenaje/huerfanos",{},400)
            antes=set(motor.discos)
            for v in ([],usados+usados):                  # nada de lo que se usa se puede borrar, aunque se pida
                assert (await p("admin","POST","almacenaje/huerfanos",dict(volumenes=v)))[1]==dict(hechos=0,quedan=[])
            assert motor.discos==antes
        p.motor=motor
        p.tablas(datos,ESCRITORIOS,PLANTILLAS,*OTRAS,"SELECT volumen FROM puntos","SELECT disco,disco2,borrada FROM maquinas_entregadas","SELECT volumen FROM sobrantes")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(versiones(cliente),cuotas(cliente),fallo(cliente),caida(cliente),espacio(cliente))


if __name__=="__main__":
    asyncio.run(principal())
