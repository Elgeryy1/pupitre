"""Ayuda, mensajes y asistencia frente a Python. Las tablas se comparan al final y también tras un fallo del registro."""
import asyncio
from contextlib import closing
import json
import os
import random
import sqlite3
import time
from urllib.parse import urlencode

import aiohttp
from papelera import preparar
from solo_base import igual, portales, registro, rust
from vdi.partes import clase, examen as examenes
from vdi.partes.examen import PERMISOS

DIA=86400


# Python consulta los exámenes en memoria. Sus repasos periódicos se paran para que las dos bases cambien solo con las peticiones.
async def quieta(self):
    pass


def apuntar(parte,nombre):
    iniciar=parte.__init__
    def nuevo(self,portal):
        iniciar(self,portal)
        setattr(portal.a,nombre,self)
    parte.__init__,parte.tarea=nuevo,quieta


os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"          # los de exámenes, tampoco en Rust
TAREA=clase.Modulo.tarea
apuntar(clase.Modulo,"clase")
apuntar(examenes.Modulo,"examenes")


def gente(a):
    """4 alumno (general/A), 5 ajena (otra/B), 6 libre (general/A, S), 7 docente que solo codirige, 8 sin grupo asignado, 9 de baja, 10 en examen."""
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios(persona,grupo) VALUES(6,'S')")
    a.crear_persona("codo","Codo","","docente",cifrada="externa$$")
    a.crear_persona("suelto","Suelto","B","alumno",cifrada="externa$$")
    a.crear_persona("baja","Baja","A","alumno",cifrada="externa$$")
    a.crear_persona("examinada","Examinada","A","alumno",cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE usuario='baja'")
    for i,dueno,estado in (("m",3,"listo"),("s",8,"listo"),("l",6,"listo"),("b",9,"apagado"),("p",4,"papelera"),("o",4,"listo"),("x",10,"listo"),("y",10,"listo")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,0)",i,i.upper(),dueno,dueno,i,"vdi-"+i,estado)
    for d,dueno,visible,borrando in (("d1",3,1,0),("d2",1,0,0),("d3",3,1,1),("d4",5,1,0)):
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible,borrando) VALUES(?,?,?,'general',1,?,?)",d,"Taller "+d,dueno,visible,borrando)
    a.hacer("INSERT INTO codocentes(despliegue,persona) VALUES('d1',7)")
    for e,d in (("s","d1"),("g","d1"),("e","d1"),("o","d2")):
        a.hacer("UPDATE escritorios SET despliegue=? WHERE id=?",d,e)
    for d,con,valor in (("d1","grupo","general/A"),("d1","persona","5"),("d1","persona","8"),("d1","persona","9"),("d1","sin","6"),("d4","grupo","general/S")):
        a.hacer("INSERT INTO despliegue_para VALUES(?,?,?)",d,con,valor)


def examen(a,archivos=False):
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,?,'{}','curso',1)",
            json.dumps({**dict.fromkeys(PERMISOS,False),"archivos":archivos,"red":"todo"}))
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','x',10,'E',?,'dentro')",time.time()+9*DIA)
    a.hacer("UPDATE escritorios SET despliegue='d3' WHERE id='x'")        # mientras dure, d3 no se termina de eliminar
    a.examenes.cargar()


def inicio(a):
    gente(a)
    examen(a)
    a.hacer("INSERT INTO ayudas VALUES(50,5,'g',5,NULL,NULL),(51,4,'p',5,NULL,NULL),(52,4,'nada',5,6,'x'),(53,6,'l',5,6,'otro')")
    a.hacer("UPDATE ayudas SET cuando=?",time.time()-60)
    t=time.time()
    a.hacer("INSERT INTO mensajes(id,persona,de,texto,cuando,leido) VALUES(100,4,'D','a',?1,NULL),(101,5,'D','b',?1,NULL),(102,4,'D','c',?1,7)",t)
    for p,ini,fin in ((4,1000.5,2000),(4,1500,2500.25),(4,5000,5000),(6,100,900),(6,1200,99999),(5,1000,1001),(8,1,10**6),(9,1000,2000),(10,1999.5,2002)):
        a.hacer("INSERT INTO conexiones(persona,escritorio,inicio,fin) VALUES(?,'e',?,?)",p,t-10*DIA+ini,t-10*DIA+fin)
    a.origen=t-10*DIA


CONSULTAS=("SELECT id,persona,escritorio,abs(cuando-unixepoch())<120,atendida IS NULL,por FROM ayudas ORDER BY id",
           "SELECT id,persona,de,texto,abs(cuando-unixepoch())<120,leido IS NULL,leido=7 FROM mensajes ORDER BY id","SELECT * FROM conexiones ORDER BY id")


def comparar(a,datos,consultas=CONSULTAS):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert registro(db)==registro(a.db),(registro(db),registro(a.db))
        for sql in consultas:
            py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
            assert py==rs,(sql,[x for x in zip(py,rs) if x[0]!=x[1]],len(py),len(rs))
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def sesiones_de(a,sesiones):
    """Además de los cuatro roles, quien codirige, otra categoría y quien está en un examen."""
    for i,nombre in ((5,"ajena"),(6,"libre"),(7,"codo"),(8,"suelto"),(10,"examinada")):
        sesiones[nombre]=a.abrir_sesion(i)


async def sin_registro(cliente,datos,sesiones,tablas,peticiones):
    """Si no se puede anotar, no queda nada."""
    def filas():
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            return {t:db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in (*tablas,"registro")}
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
    antes=filas()
    async with rust(datos) as base:
        for rol,metodo,ruta,d in peticiones:
            async with cliente.request(metodo,base+"/api/"+ruta,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]},json=d) as r:
                assert r.status==500,(ruta,r.status,await r.text())
    assert filas()==antes


AMBITOS=(None,[],"x",{},dict(tipo="grupo"),dict(tipo="grupo",valor=None),dict(tipo="grupo",valor="general/A"),dict(tipo="grupo",valor="general/B"),dict(tipo="grupo",valor="general/S"),
         dict(tipo="grupo",valor="otra/B"),dict(tipo="grupo",valor="general/"),dict(tipo="grupo",valor="general"),dict(tipo="grupo",valor="a/b/"),dict(tipo="grupo",valor="a/b/c"),dict(tipo="grupo",valor=5),
         *(dict(tipo="despliegue",valor=d) for d in ("d1","d2","d3","d4","nada",None,5)),dict(tipo=5,valor="d1"),dict(valor="d1"))
TEXTOS=("Hola"," dos \n palabras ","","  ",None,5,[],"a"*300,"a"*301,"ñ"*300,"a\u200bb","a\u00a0b","a\u0007b")


async def aula(cliente):
    extra={}
    async with portales(lambda a: (inicio(a),sesiones_de(a,extra))) as (a,original,datos,sesiones):
        sesiones.update(extra)
        async with rust(datos) as base:
            pide=lambda *r,**k: igual(cliente,original,base,sesiones,*r,**k)
            todos=("alumno","docente","gestor","admin","codo","ajena","libre","suelto","examinada")
            # Pedir y retirar ayuda. «o» está oculto, «p» en la papelera y «x» es el del examen
            for rol in todos:
                for e in ("e","f","g","l","m","o","p","s","x","y","nada",None,5):
                    await pide(rol,"POST","ayuda",dict(escritorio=e))
                    await pide(rol,"POST","ayuda",dict(escritorio=e,pedir=azar.choice((True,None,0,"",False))))
                await pide(rol,"POST","ayuda",{},estado=404)
            await pide("alumno","POST","ayuda",dict(escritorio="e",pedir=False),estado=200)
            await pide("alumno","POST","ayuda",dict(escritorio="e"),estado=200)
            await pide("alumno","POST","ayuda",dict(escritorio="f"),estado=200)
            await pide("alumno","POST","ayuda",dict(escritorio="o"),estado=404)
            await pide("examinada","POST","ayuda",dict(escritorio="y"),estado=409)
            await pide("examinada","POST","ayuda",dict(escritorio="x"),estado=200)
            for rol in ("alumno","docente","codo","gestor","admin"):
                for n in (*range(1,30),50,51,52,53,999999999999999):
                    await pide(rol,"POST",f"ayuda/{n}/atendida",{})
            # Mensajes
            for rol in todos:
                for e in ("e","g","l","m","o","p","s","x","nada",0,"",5,[]):
                    await pide(rol,"POST","mensajes",dict(texto="Hola "+rol,escritorio=e))
                for x in AMBITOS:
                    await pide(rol,"POST","mensajes",dict(texto="A todos",ambito=x))
            for t in TEXTOS:
                await pide("docente","POST","mensajes",dict(texto=t,ambito=dict(tipo="grupo",valor="general/A")))
                await pide("docente","POST","mensajes",dict(texto=t,escritorio="nada"))
                await pide("docente","POST","mensajes",dict(texto=t,ambito=None))
            await pide("docente","POST","mensajes",{},estado=400)
            for ids in (None,[],{}, "1",[True],[1.0],[0],[-1],["1"],[2**53],[2**53-1],[2**70],[1]*100,[1]*101,[100,101,102,999],[1,2,None],list(range(1,60))):
                for rol in ("alumno","ajena","docente"):
                    await pide(rol,"POST","mensajes/leidos",dict(ids=ids))
            await pide("alumno","POST","mensajes/leidos",{},estado=400)
            # Asistencia
            t=a.origen
            horas=((t+1000,t+2600),(t+1,t+10**5),(t+1600.25,t+1700.5),(t+5000,t+5001),(t-DIA,t-1),("",""),("x",5),(5,"x"),(0,5),(-5,5),(5,5),(6,5),(1,1+366*DIA),(1,2+366*DIA),("nan",5),(5,"nan"),(5,"inf"),("1e3","2e3"),(" 5","6 "),(".5","5."))
            for rol in ("alumno","docente","codo","gestor","admin"):
                for x in AMBITOS:
                    q={k:str(v) for k,v in x.items()} if isinstance(x,dict) else {}
                    await pide(rol,"GET","asistencia?"+urlencode({"desde":t+1000,"hasta":t+2600,**q}))
                for d,h in horas:
                    for x in (dict(tipo="grupo",valor="general/A"),dict(tipo="despliegue",valor="d1"),dict(tipo="nada")):
                        await pide(rol,"GET","asistencia?"+urlencode(dict(desde=d,hasta=h,**x)))
            await pide("admin","GET","asistencia",estado=400)
            r=await pide("docente","GET","asistencia?"+urlencode(dict(desde=t+1000,hasta=t+2600,tipo="grupo",valor="general/A")),estado=200)
            assert {x["usuario"]:x["segundos"] for x in r["filas"]}==dict(alumno=1500,libre=1400,examinada=2),r
        comparar(a,datos)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("DELETE FROM ayudas; INSERT INTO ayudas(id,persona,escritorio,cuando) SELECT 900,6,'l',unixepoch()")
        await sin_registro(cliente,datos,sesiones,("ayudas","mensajes"),(("alumno","POST","ayuda",dict(escritorio="e")),("docente","POST","ayuda/900/atendida",{}),
            ("docente","POST","mensajes",dict(texto="No",ambito=dict(tipo="grupo",valor="general/A")))))


async def suplente(cliente):
    """Administración, viendo el portal como otra persona, no pide ayuda, marca mensajes ni entrega por ella."""
    async with portales(inicio) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            for url in (original,base):
                h={"Origin":url,"Cookie":"vdi_sesion="+sesiones["admin"]}
                async with cliente.post(url+"/api/personas/4/ver-como",headers=h,json={}) as r:
                    assert r.status==200,await r.text()
                    h["Cookie"]="vdi_sesion="+r.cookies["vdi_sesion"].value
                for ruta,d in (("ayuda",dict(escritorio="e")),("mensajes/leidos",dict(ids=[100])),("tareas/t/entregar",dict(escritorio="e"))):
                    async with cliente.post(url+"/api/"+ruta,headers=h,json=d) as r:
                        assert r.status==403 and "como otra persona" in await r.text(),(url,ruta)


async def repaso(cliente,base,ficha):
    """El repaso es cada 30 segundos. Vaciar la papelera, aunque no haya nada, lo adelanta."""
    async with cliente.post(base+"/api/papelera/vaciar",headers={"Origin":base,"Cookie":"vdi_sesion="+ficha},json=dict(ids=[999])) as r:
        assert r.status==200,await r.text()
    await asyncio.sleep(3)


async def limpieza(cliente):
    """El repaso retira lo antiguo."""
    def viejo(a):
        gente(a)
        t=time.time()
        a.hacer("INSERT INTO ayudas VALUES(1,4,'e',?,NULL,NULL),(2,6,'l',?,NULL,NULL)",t-6*3600-9,t-6*3600+600)
        a.hacer("INSERT INTO mensajes(id,persona,de,texto,cuando) VALUES(1,4,'D','a',?),(2,4,'D','b',?)",t-30*DIA-9,t-30*DIA+600)
        a.hacer("INSERT INTO conexiones VALUES(1,4,'e',5,?),(2,4,'e',5,?)",t-365*DIA-9,t-365*DIA+600)
    async with portales(viejo) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            await repaso(cliente,base,sesiones["admin"])
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT id,por FROM ayudas WHERE atendida IS NOT NULL").fetchall()==[(1,"portal")]
            for t in ("mensajes","conexiones"):
                assert db.execute(f"SELECT id FROM {t}").fetchall()==[(2,)],t


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(aula(cliente),suplente(cliente),limpieza(cliente))


azar=random.Random(7)
if __name__=="__main__":
    asyncio.run(principal())
