"""Rutas de horarios y lo que el portal hace solo: iniciar, parar y terminar reservas. Frente a Python."""
import asyncio
from contextlib import closing
import datetime
import json
import re
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust
from vdi.partes.examen import PERMISOS


class Motor(Falso):
    def __init__(self):
        super().__init__()
        self.nuevo("vdi-base")


def escritorio(a,i,dueno,estado="listo",visto=1000,**k):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,visto) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,0,'linux',?)",i,i.upper(),dueno,dueno,i,"vdi-"+i,estado,visto)
    for c,v in k.items():
        a.hacer(f"UPDATE escritorios SET {c}=? WHERE id=?",v,i)


def gente(a):
    preparar(a)
    a.hacer("DELETE FROM escritorios")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("mia","Mia","","docente",cifrada="externa$$")
    a.crear_persona("baja","Baja","B","alumno",cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE id=8")


def rutas(a):
    gente(a)
    escritorio(a,"e",4,"apagado")
    escritorio(a,"g",5,"apagado")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d1','Taller',3,'general',1)")
    a.hacer("INSERT INTO codocentes(despliegue,persona) VALUES('d1',7)")
    a.hacer("UPDATE escritorios SET despliegue='d1' WHERE id='g'")


async def http(cliente):
    async with portales(rutas,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol,m,r,d=None,s=200):
                return await igual(cliente,original,base,sesiones,rol,m,r,d,s)
            bueno=dict(nombre=" De  mañana ",ambito="grupo",objeto="general/A",dias=[4,0,0],encender="08:50",apagar="11:00")
            await pedir("alumno","POST","horarios",bueno,403)
            for k in (dict(nombre=""),dict(nombre=None),dict(ambito=None),dict(objeto="general/B"),dict(objeto=None),dict(dias=[]),dict(dias=[7]),dict(dias=[True]),
                      dict(encender="25:00"),dict(encender="8:00"),dict(encender=850),dict(encender="",apagar=None),dict(apagar="08:50")):
                await pedir("docente","POST","horarios",{**bueno,**k},400)
            for k in (dict(ambito="escritorio",objeto="g"),dict(ambito="escritorio",objeto=5),dict(ambito="despliegue",objeto="d2")):
                await pedir("docente","POST","horarios",{**bueno,**k},404)
            for k in ({},dict(ambito="despliegue",objeto="d1",apagar=""),dict(ambito="escritorio",objeto="e",encender=None,activo=False)):
                await pedir("docente","POST","horarios",{**bueno,**k})
            await pedir("admin","POST","horarios",dict(bueno,ambito="escritorio",objeto="g",nombre="Ajeno"))
            for rol in ("docente","gestor","admin"):
                assert len((await pedir(rol,"GET","horarios"))["horarios"])==(4 if rol=="admin" else 3)
            for r,m in (("horarios/4","POST"),("horarios/4","DELETE"),("horarios/4/saltar","POST"),("horarios/99","DELETE")):
                await pedir("docente",m,r,bueno if m=="POST" else None,404)
            await pedir("docente","POST","horarios/1",dict(bueno,nombre="Otro",dias=[1]))
            await pedir("docente","POST","horarios/1",dict(bueno,dias=[9]),400)
            await pedir("docente","POST","horarios/1/saltar",{})
            await pedir("docente","GET","horarios")
            await pedir("docente","POST","horarios/1/saltar",dict(saltar=False))
            await pedir("docente","POST","horarios/2/saltar",dict(saltar=0))
            await pedir("docente","POST","horarios/1/dueno",dict(persona=7),403)
            for q,s in ((7,409),(4,400),(None,400),("7",400),(True,400),(999,400),(2,200),(3,200)):
                await pedir("gestor","POST","horarios/1/dueno",dict(persona=q),s)
            await pedir("gestor","POST","horarios/2/dueno",dict(persona=7))
            for fechas,s in ((["2026-12-24","20261224"],200),(["ayer"],400),(None,400)):
                await pedir("admin","POST","festivos",dict(fechas=fechas),s)
            await pedir("gestor","POST","festivos",dict(fechas=[]),403)
            await pedir("docente","DELETE","horarios/3")
            await pedir("admin","GET","horarios")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            comparar(a,db,"SELECT id,nombre,persona,ambito,objeto,dias,encender,apagar,activo,saltar,hecho_encender,hecho_apagar,resultado FROM horarios ORDER BY id")


def sin_hora(filas):
    return [tuple(re.sub(r"\d\d:\d\d","HH:MM",x) if isinstance(x,str) else x for x in f) for f in filas]


def comparar(a,db,*consultas):
    for sql in consultas:
        py,rs=(sin_hora(bd.execute(sql)) for bd in (a.db,db))
        assert py==rs,(sql,py,rs)


ESTADOS="SELECT id,estado,aviso FROM escritorios ORDER BY id"


async def a_su_hora(cliente):
    """Horarios con la hora recién cumplida. Los dos portales los atienden con su reloj."""
    motor=Motor()
    def inicio(a):
        gente(a)
        ahora=datetime.datetime.now()
        reloj=lambda m: f"{ahora-datetime.timedelta(minutes=m):%H:%M}"
        for i,p,e in (("e",4,"apagado"),("f",4,"listo"),("g",5,"apagado"),("h",5,"listo"),("i",8,"apagado"),("k",6,"error"),("l",6,"apagado")):
            escritorio(a,i,p,e)
            motor.nuevo("vdi-"+i,"vdi-base")
            if e=="listo":
                motor.vivos.add(i)
        a.hacer("UPDATE escritorios SET tocado=1 WHERE id='k'")
        a.ajustar("mantenimiento",{"global":False,"texto":"","categorias":["otra"]})
        hoy=f"{ahora-datetime.timedelta(minutes=3):%Y-%m-%d}"
        for nombre,persona,ambito,objeto,encender,apagar,k in (
                ("Grupo",3,"grupo","general/A",3,None,{}),("Parar",1,"escritorio","h",None,3,{}),("Mantenimiento",1,"escritorio","g",3,None,{}),
                ("Desactivada",1,"escritorio","i",3,None,{}),("Sin grupo",7,"grupo","general/A",None,3,{}),("Hoy no",3,"grupo","general/A",None,3,dict(saltar=hoy)),
                ("Apagado",3,"grupo","general/A",None,3,dict(activo=0)),("Tarde",3,"grupo","general/A",None,40,{}),("Hecho",3,"grupo","general/A",None,3,dict(hecho_apagar=hoy)),
                ("Otro día",3,"grupo","general/A",None,3,dict(dias=str((ahora.weekday()+3)%7)))):
            n=a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,apagar,creado) VALUES(?,?,?,?,'0123456',?,?,0)",nombre,persona,ambito,objeto,*(reloj(m) if m else "" for m in (encender,apagar))).lastrowid
            for c,v in k.items():
                a.hacer(f"UPDATE horarios SET {c}=? WHERE id=?",v,n)
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            await asyncio.sleep(8)
            await igual(cliente,original,base,sesiones,"admin","POST","escritorios/f/encender",{},200)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            # El simulador pasa a listo en el momento. En Python lo hace la conciliación.
            comparar(a,db,ESTADOS,"SELECT nombre,hecho_encender,hecho_apagar,resultado FROM horarios ORDER BY id","SELECT escritorio,persona,abierto FROM usos WHERE escritorio<>'h' ORDER BY n")
            assert sin_hora(registro(db))==sin_hora(registro(a.db)),(registro(db),registro(a.db))
            assert db.execute("SELECT motivo,cuando IS NOT NULL FROM paradas WHERE escritorio='h'").fetchall()==[("horario",1)]
            estados={i:(e,aviso) for i,e,aviso in db.execute(ESTADOS)}
            assert [estados[i][0] for i in "efghl"]==["listo","listo","apagado","apagado","listo"],estados
            res=dict(db.execute("SELECT nombre,resultado FROM horarios"))
            assert ": 3 iniciados" in res["Grupo"] and "mantenimiento" in res["Mantenimiento"] and res["Tarde"]==""


async def fin_de_reservas(cliente):
    motor=Motor()
    def inicio(a):
        gente(a)
        t=time.time()
        a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',9,1,1,5)")
        a.hacer("INSERT INTO recursos VALUES('libre','Opcional','',9,0,1,6)")
        # v vencido, w anulada, x alargada, y opcional, z estorba.
        for i,p,recurso,hasta in (("v",4,"lic",t-200),("w",4,"lic",t+500),("x",6,"lic",t+100),("y",4,"libre",t-200),("z",5,"",0),("s",4,"lic",t-30)):
            escritorio(a,i,p,visto=1 if i=="z" else 1000)
            motor.nuevo("vdi-"+i,"vdi-base")
            motor.vivos.add(i)
            if recurso:
                a.hacer("INSERT INTO usa VALUES(?,?,?)",i,recurso,hasta)
        poner=lambda recurso,persona,ambito,objeto,n,ini,fin,sitio: a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) VALUES('s',?,'R',?,'general',?,?,?,?,?,10,?,0)",recurso,persona,ambito,objeto,n,ini,fin,sitio)
        poner("lic",6,"escritorio","x",1,t-100,t+1000,0)
        poner("lic",6,"escritorio","x",1,t+1030,t+5000,0)
        poner("lic",6,"escritorio","x",1,t+9000,t+9900,0)
        # Quedan cinco en marcha al irse la vencida. La clase necesita que pare una.
        poner("memoria",2,"grupo","general/Z",16384-4*1024,t-10,t+4000,1)
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            await asyncio.sleep(8)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            # Python no llega a parar «z»: compara la hora de aviso con un reloj leído un instante antes.
            assert a.escritorio("z")["estado"]=="listo"
            comparar(a,db,ESTADOS.replace(" ORDER"," WHERE id<>'z' ORDER"),"SELECT escritorio,recurso,hasta FROM usa WHERE escritorio<>'w' ORDER BY 1,2")
            estados={i:(e,aviso) for i,e,aviso in db.execute(ESTADOS)}
            assert [i for i,(e,_) in estados.items() if e=="apagado"]==["v","z"],estados
            assert "Licencias" in estados["v"][1] and "con reserva" in estados["z"][1]
            motivos={i:(m,d) for i,m,d in db.execute("SELECT escritorio,motivo,detalle FROM paradas")}
            assert motivos=={"v":("reserva",estados["v"][1]),"z":("memoria",estados["z"][1])},motivos
            for bd in (a.db,db):
                hasta=bd.execute("SELECT hasta FROM usa WHERE escritorio='w'").fetchone()[0]
                assert abs(hasta-time.time())<20


async def examen_y_corte(cliente):
    """En un examen no se para nada. Si el registro falla, el horario no se da por hecho y se repite."""
    def inicio(a):
        gente(a)
        escritorio(a,"e",4)
        escritorio(a,"f",4)
        reloj=f"{datetime.datetime.now()-datetime.timedelta(minutes=3):%H:%M}"
        a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,apagar,creado) VALUES('Fin',3,'grupo','general/A','0123456',?,0)",reloj)
        # De otro grupo: si fuera del suyo, el reloj del examen metería también a «f»
        columnas={f["name"]:f for f in a.db.execute("PRAGMA table_info(examenes)")}
        valores=dict(id="x1",titulo="Final",autor=3,estado="marcha",tipo="grupo",valor="general/Z",empieza=time.time(),minutos=60,permite=json.dumps(dict.fromkeys(PERMISOS,False)|{"red":"todo"}))
        faltan={c:0 for c,f in columnas.items() if f["notnull"] and f["dflt_value"] is None and c not in valores}
        valores={c:v for c,v in {**faltan,**valores}.items() if c in columnas}
        a.hacer(f"INSERT INTO examenes({','.join(valores)}) VALUES({','.join('?'*len(valores))})",*valores.values())
        columnas={f["name"]:f for f in a.db.execute("PRAGMA table_info(examen_puestos)")}
        valores=dict(examen="x1",escritorio="e",persona=4,fase="dentro",fin=time.time()+3600)
        faltan={c:0 for c,f in columnas.items() if f["notnull"] and f["dflt_value"] is None and c not in valores}
        valores={**faltan,**valores}
        a.hacer(f"INSERT INTO examen_puestos({','.join(valores)}) VALUES({','.join('?'*len(valores))})",*valores.values())
    async with portales(inicio) as (a,original,datos,sesiones):
        def leer(sql):
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                return db.execute(sql).fetchall()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos):
            await asyncio.sleep(6)
        assert leer("SELECT hecho_apagar,resultado FROM horarios")==[("","")]
        assert leer(ESTADOS)==[("e","listo",""),("f","listo","")]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("DROP TRIGGER rechazo")
        async with rust(datos):
            await asyncio.sleep(6)
        assert leer(ESTADOS)==[("e","listo",""),("f","apagado","")],leer(ESTADOS)
        (resultado,),=leer("SELECT resultado FROM horarios")
        assert resultado.endswith(": 1 parados, 1 no. Está en el examen «Final»."),resultado
        async with rust(datos):
            await asyncio.sleep(6)
        assert len(leer("SELECT 1 FROM registro WHERE quien='horario'"))==1


async def inactivas(cliente):
    """Lo de una cuenta desactivada se para solo. Lo demás sigue, y lo de una baja lo lleva la baja."""
    motor=Motor()
    def inicio(a):
        gente(a)
        for i,dueno,estado in (("i",4,"listo"),("j",4,"arrancando"),("k",4,"apagado"),("d",3,"listo"),("b",2,"error")):
            escritorio(a,i,dueno)
            a.hacer("UPDATE escritorios SET estado=? WHERE id=?",estado,i)
            motor.nuevo("vdi-"+i,"vdi-base")
            if estado in ("listo","arrancando"):
                motor.vivos.add(i)
        a.hacer("UPDATE personas SET activa=0 WHERE id IN(2,4)")
    async with portales(inicio,motor) as (a,_,datos,_):
        async with rust(datos):
            await asyncio.sleep(8)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            comparar(a,db,ESTADOS)
            assert dict(f[:2] for f in db.execute(ESTADOS))==dict(i="apagado",j="apagado",k="apagado",d="listo",b="error"),db.execute(ESTADOS).fetchall()


async def uno_que_falla(cliente):
    """Que un escritorio no se pueda parar no deja en marcha a los demás, ni a medias al que falla."""
    def inicio(a):
        gente(a)
        a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',9,1,1,5)")
        for i,p in (("a",4),("b",4),("c",5),("d",5)):
            escritorio(a,i,p)
        for i in "cd":
            a.hacer("INSERT INTO usa VALUES(?,'lic',?)",i,time.time()-200)
        a.hacer("UPDATE personas SET activa=0 WHERE id=4")
    async with portales(inicio) as (_,_,datos,_):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("""CREATE TRIGGER falla BEFORE UPDATE ON usos WHEN NEW.abierto=0 AND NEW.escritorio IN('a','c') BEGIN SELECT RAISE(ABORT,'fallo'); END""")
            for i in "abcd":
                db.execute("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,4,'u','U','alumno','A','general',1024,1,1,1,1)",(i,i))
            db.commit()
        async with rust(datos):
            await asyncio.sleep(8)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert dict(f[:2] for f in db.execute(ESTADOS))==dict(a="listo",b="apagado",c="listo",d="apagado"),db.execute(ESTADOS).fetchall()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await http(cliente)
        await asyncio.gather(a_su_hora(cliente),fin_de_reservas(cliente),examen_y_corte(cliente),inactivas(cliente),uno_que_falla(cliente))


asyncio.run(principal())
