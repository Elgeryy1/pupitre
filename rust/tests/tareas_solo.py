"""Tareas y su reparto frente a Python. Ninguno de los dos copia archivos: lo pedido queda en espera en ambos."""
import asyncio
from contextlib import closing
import random
import sqlite3
import time

import aiohttp
from aula_solo import DIA, TAREA, comparar, examen, gente, repaso, sesiones_de, sin_registro
from solo_base import Falso, igual, portales, rust
from vdi.tareas import Tareas

Tareas.despachar=lambda self: None      # las copias necesitan el agente de una máquina

def motor():
    """Con todo en marcha: si no, el repaso de Python lo da por apagado."""
    m=Falso()
    m.vivos=set("egmslxyo")
    return m


CONSULTAS=("SELECT titulo,detalle,carpeta,autor,despliegue,abs(creado-unixepoch())<120,limite,recoge,estado,cerrada FROM tareas ORDER BY rowid",
           "SELECT t.titulo,x.escritorio,x.persona,x.nombre,x.usuario,x.grupo,x.reparto,x.reparto_aviso,x.reparto_cuando,x.entrega,x.entrega_aviso,x.entrega_cuando,x.entrega_por,x.pide,"
           "x.n,x.bytes,x.lote,CASE WHEN abs(x.pedida-unixepoch())<120 THEN 'ahora' ELSE x.pedida END,x.reparto_generacion FROM tarea_para x JOIN tareas t ON t.id=x.tarea ORDER BY t.rowid,x.escritorio",
           "SELECT * FROM tarea_archivos ORDER BY 1,2","SELECT * FROM entregas ORDER BY 1,2,3")


def tarea(a,i,autor=3,despliegue=None,limite=None,recoge=1,estado="activa",cerrada=0,creado=None):
    a.hacer("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge,estado,cerrada) VALUES(?,?,'',?,?,?,?,?,?,?,?)",i,"T "+i,"T "+i,autor,despliegue,creado or time.time(),limite,recoge,estado,cerrada)


def para(a,t,e,reparto="hecho",entrega="",por=None,lote=None,cuando=5,persona=None):
    q=a.uno("SELECT p.*,e.generacion FROM personas p JOIN escritorios e ON e.dueno=p.id WHERE e.id=?",e)
    a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto,entrega,entrega_por,lote,reparto_cuando,reparto_generacion,entrega_cuando,entrega_pedida) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            t,e,persona or q["id"],q["nombre"],q["usuario"],q["grupo"],reparto,entrega,por,lote,cuando,q["generacion"],*(6,5) if lote else (None,None))


def inicio(a):
    gente(a)
    examen(a)
    a.hacer("UPDATE escritorios SET estado='listo' WHERE id IN('e','g')")
    tarea(a,"abierta",limite=time.time()+DIA)
    tarea(a,"vencida",limite=time.time()-DIA,cerrada=1)
    tarea(a,"libre")
    tarea(a,"borrador",estado="borrador")
    tarea(a,"vacia",estado="borrador",recoge=0)
    tarea(a,"llena",estado="borrador",recoge=0)
    tarea(a,"solo",recoge=0)
    tarea(a,"admin",autor=1)
    tarea(a,"huerfana",autor=None)
    tarea(a,"taller",autor=1,despliegue="d1")
    tarea(a,"perdida",autor=None,despliegue="nada")
    a.hacer("INSERT INTO tarea_archivos VALUES('llena','x','a.txt',5),('llena','y','b.txt',6),('abierta','z','c.txt',7)")
    for t in ("abierta","vencida","libre","admin","taller"):
        para(a,t,"e",por="alumno",lote="l1",entrega="hecho")
        para(a,t,"f","error")
        para(a,t,"g",por="docente",lote="l2",entrega="hecho")
        para(a,t,"l",entrega="vacia")
        para(a,t,"s",por="docente",lote="l3",entrega="hecho")
        para(a,t,"m",entrega="pendiente")
        para(a,t,"x")
        para(a,t,"y","pendiente",cuando=None)
        para(a,t,"o")
        para(a,t,"p")
        para(a,t,"b",persona=4)
        a.hacer("INSERT INTO entregas VALUES(?,'e','q','r.txt')",t)


LIMITES=(None,0,-1,5,True,False,"","mañana",[],1e300,*(int(time.time()+n*DIA) for n in (-1,1,2,731,733)))
TITULOS=("Tema 1: redes"," dos \n palabras ","a/b\\c:d",":","...","?","con","CON.txt","Com9","com10","LPT0","nul.a.b","...x","x. . ","<a>|*\"","é e\u0301","","  ",None,5,[],"a"*60,"a"*61,
         "🦊"*60,"🦊"*40+".extension","🦊"*50+".unaextensionlarga",".oculto","Ñandú","ñandú","ÑANDÚ","informe.pdf","Informe.PDF","a\u200bb","İ","T abierta","t ABIERTA")
GRUPOS=(None,[],"e",["e"],["e","e","f"],["g"],["e","g"],["s"],["l","m"],["p"],["o"],["b"],["nada"],["e","nada"],[5],["e",None],["e"]*200,["e"]*201,{"e":1})
DESPLIEGUES=(None,"",0,False,"d1","d2","d3","d4","nada",5,[1])


async def rutas(cliente):
    extra={}
    async with portales(lambda a: (inicio(a),sesiones_de(a,extra)),motor()) as (a,original,datos,sesiones):
        sesiones.update(extra)
        async with rust(datos) as base:
            pide=lambda *r,**k: igual(cliente,original,base,sesiones,*r,**k)
            async def crear(rol,d):
                """La clave es aleatoria: se devuelve la de cada portal."""
                res=[]
                for url in (original,base):
                    async with cliente.post(url+"/api/tareas",headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]},json=d) as r:
                        x=await r.json()
                        res.append((r.status,x if "id" not in x else len(x["id"]),x.get("id")))
                assert res[0][:2]==res[1][:2] and res[0][0]<500,(rol,d,res)
                return res[0][0]
            todos=("alumno","docente","gestor","admin","codo","ajena","libre","examinada")
            tareas=("abierta","vencida","libre","borrador","vacia","llena","solo","admin","huerfana","taller","perdida","nada")
            # Entregar, antes de que nadie cambie nada
            for rol in todos:
                for t in tareas:
                    for e in ("e","f","g","l","m","o","p","x","y","nada",None,5):
                        await pide(rol,"POST",f"tareas/{t}/entregar",dict(escritorio=e))
                await pide(rol,"POST","tareas/abierta/entregar",{},estado=404)
            await pide("alumno","POST","tareas/abierta/entregar",dict(escritorio="e"),estado=409)
            await pide("alumno","POST","tareas/vencida/entregar",dict(escritorio="e"),estado=409)
            await pide("examinada","POST","tareas/abierta/entregar",dict(escritorio="x"),estado=409)
            # Crear
            bueno=dict(titulo="Práctica",detalle="Lee esto",escritorios=["e"],recoge=True)
            for rol in todos:
                assert await crear(rol,bueno)==(201 if rol in ("docente","gestor","admin","codo") else 403)
                for x in GRUPOS:
                    await crear(rol,{**bueno,"escritorios":x})
                for x in DESPLIEGUES:
                    await crear(rol,{**bueno,"despliegue":x})
            for campo,valores in dict(titulo=TITULOS,limite=LIMITES,recoge=(None,False,1,"si"),detalle=(None,0,False,"","  ",5,[1],[],"a"*500,"a"*501," a \n b ")).items():
                for x in valores:
                    await crear("docente",{**bueno,campo:x})
                    await crear("docente",{**bueno,"recoge":False,"limite":None,campo:x})
            await crear("docente",{})
            for _ in range(300):
                d=dict(titulo=azar.choice(TITULOS),detalle=azar.choice(("",5,"Vale")),limite=azar.choice(LIMITES),recoge=azar.choice((True,False,1)),despliegue=azar.choice(DESPLIEGUES),escritorios=azar.choice(GRUPOS))
                for k in azar.sample(sorted(d),azar.randint(0,6)):
                    d[k]={**bueno,"limite":None,"despliegue":None}[k]
                await crear(azar.choice(todos),d)
            # Un plazo vencido se puede conservar, con todos sus decimales
            for t in ("vencida","abierta"):
                await pide("docente","POST",f"tareas/{t}/editar",dict(detalle="Igual",limite=a.uno("SELECT limite FROM tareas WHERE id=?",t)["limite"]),estado=200)
            await pide("docente","POST","tareas/vencida/editar",dict(limite=a.uno("SELECT limite FROM tareas WHERE id='vencida'")["limite"]-1),estado=400)
            await pide("docente","POST","tareas/vencida/recoger",dict(escritorio="e"),estado=409)
            await pide("docente","POST","tareas/vencida/recoger",dict(escritorio="e",sustituir=True),estado=200)
            # Acciones: cada rol, cada tarea y cada estado
            for rol in ("alumno","codo","docente","gestor","admin"):
                for t in tareas:
                    for x in (None,"e","g","l","m","s","x","y","p","b","nada",5,"",[]):
                        await pide(rol,"POST",f"tareas/{t}/recoger",dict(escritorio=x,sustituir=azar.choice((None,1,False,True))))
                    for accion in ("nada","archivos","entregas","reintentar"):
                        await pide(rol,"POST",f"tareas/{t}/{accion}",{})
                    for x in GRUPOS:
                        await pide(rol,"POST",f"tareas/{t}/anadir",dict(escritorios=x))
                    for l in LIMITES:
                        await pide(rol,"POST",f"tareas/{t}/editar",dict(detalle=azar.choice(("","Otro",5,None)),limite=l))
                    guardado=a.uno("SELECT limite FROM tareas WHERE id=?",t)
                    await pide(rol,"POST",f"tareas/{t}/editar",dict(detalle="Igual",limite=guardado and guardado["limite"]))
                    if t in ("borrador","vacia","llena"):
                        await pide(rol,"POST",f"tareas/{t}/repartir",{},estado={"alumno":403,"codo":404}.get(rol) or (400 if t=="vacia" else 200 if rol=="docente" else 409))
                    if rol!="alumno":
                        await pide(rol,"GET",f"tareas/{t}")
            await pide("docente","POST","tareas/abierta/repartir",{},estado=409)
            # Entregar con otros datos ya cambiados
            for rol in todos:
                for t in tareas:
                    await pide(rol,"POST",f"tareas/{t}/entregar",dict(escritorio="e"))
            for rol,t,s in (("alumno","abierta",403),("codo","abierta",404),("codo","taller",200),("docente","admin",404),("docente","huerfana",404),("docente","llena",200),("docente","llena",404),
                            ("gestor","abierta",200),("admin","huerfana",200),("admin","perdida",200)):
                await pide(rol,"DELETE","tareas/"+t,estado=s)
        comparar(a,datos,CONSULTAS)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("UPDATE tareas SET estado='borrador' WHERE id='borrador'")
            db.commit()
        await sin_registro(cliente,datos,sesiones,("tareas","tarea_para","entregas"),(("docente","DELETE","tareas/vencida",None),("docente","POST","tareas/borrador/repartir",{}),("docente","POST","tareas/vencida/editar",{}),
            ("docente","POST","tareas/vencida/anadir",dict(escritorios=["m"])),("docente","POST","tareas/vencida/recoger",{})))


async def permitido(cliente):
    """Un examen que deja usar archivos permite entregar. Con otro disco hay que esperar a que la carpeta vuelva."""
    extra={}
    def antes(a):
        gente(a)
        examen(a,True)
        sesiones_de(a,extra)
        tarea(a,"t")
        for e in "xl":
            para(a,"t",e)
    async with portales(antes,motor()) as (a,original,datos,sesiones):
        sesiones.update(extra)
        async with rust(datos) as base:
            for rol,e in (("examinada","x"),("libre","l")):
                for s in (202,409):
                    await igual(cliente,original,base,sesiones,rol,"POST","tareas/t/entregar",dict(escritorio=e),estado=s)
        comparar(a,datos,CONSULTAS)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("UPDATE tarea_para SET entrega=''")
            db.commit()
        async with rust(datos) as base:
            for ruta,s in (("escritorios/l/forzar",200),("escritorios/l/restaurar",200),("escritorios/l/encender",200),("tareas/t/entregar",409)):
                async with cliente.post(f"{base}/api/{ruta}",headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["libre"]},json=dict(escritorio="l")) as r:
                    x=await r.json()
                    assert r.status==s,(ruta,x)
            assert "aún está llegando" in x["error"],x
            await repaso(cliente,base,sesiones["admin"])
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT escritorio,reparto FROM tarea_para ORDER BY 1").fetchall()==[("l","pendiente"),("x","hecho")]


async def arranque(cliente):
    """Al arrancar, lo interrumpido vuelve a la espera. El repaso vence los plazos y descarta los borradores de ayer."""
    def antes(a):
        gente(a)
        t=time.time()
        tarea(a,"plazo",limite=t-5)
        tarea(a,"otra",limite=t-5,autor=None)
        tarea(a,"ajena",limite=t-5,autor=5)
        tarea(a,"cerrada",limite=t-5,cerrada=1)
        tarea(a,"futura",limite=t+DIA)
        tarea(a,"nueva",estado="borrador")
        tarea(a,"vieja",estado="borrador",creado=t-DIA-9)
        for i in ("plazo","otra","ajena","cerrada","futura"):
            para(a,i,"e")
            para(a,i,"f","copiando",cuando=None)
            para(a,i,"l",entrega="copiando")
            para(a,i,"m",lote="x",por="docente",entrega="hecho")
            para(a,i,"g")
            para(a,i,"s",entrega="error")
        para(a,"vieja","e")
    async with portales(antes,motor()) as (a,original,datos,sesiones):
        a.clase.abrir_tareas()
        async with rust(datos):
            pass
        comparar(a,datos,CONSULTAS)
        for _ in range(2):              # repetirlo no cambia nada
            async with rust(datos) as base:
                await igual(cliente,original,base,sesiones,"admin","POST","papelera/vaciar",dict(ids=[999]),estado=200)
                await asyncio.sleep(3)      # adelanta el repaso
            await TAREA(a.clase)
            comparar(a,datos,CONSULTAS)
            assert a.uno("SELECT COUNT(*) n FROM registro WHERE quien='portal'")["n"]==2


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(rutas(cliente),permitido(cliente),arranque(cliente))


azar=random.Random(7)
asyncio.run(principal())
