"""Recursos, reglas, reservas y recados frente a Python. También prioridades, cambio de hora y reversión."""
import asyncio
from contextlib import closing
import datetime
import os
import random
import sqlite3
import time

os.environ["TZ"]="Europe/Madrid"
time.tzset()
import aiohttp
from papelera import preparar
from solo_base import Falso, portales, registro, rust

DIA=86400


def inicio(a):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios(persona,grupo) VALUES(6,'S')")
    a.hacer("INSERT INTO recursos VALUES('lic','Licencias','Programa',2,1,1,5)")
    a.hacer("INSERT INTO recursos VALUES('viejo','Apagado','',2,1,0,6)")
    for r,con,valor in (("lic","rol","docente"),("lic","categoria","general"),("viejo","todos",""),("memoria","todos","")):
        a.hacer("INSERT INTO compartido VALUES('recurso',?,?,?)",r,con,valor)
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('e','lic')")
    a.hacer("UPDATE escritorios SET estado='listo' WHERE id='f'")


def con_f():
    """La máquina de «f» está en marcha. Si no, Python la da por apagada al segundo y deja de contar su memoria."""
    m=Falso()
    m.vivos.add("f")
    return m


def iguales(x,y):
    """Los instantes tomados al atender cada petición difieren en unos milisegundos."""
    if isinstance(x,float) and isinstance(y,(int,float)):
        return abs(x-y)<20
    if isinstance(x,(list,tuple)):
        return len(x)==len(y) and all(map(iguales,x,y))
    if isinstance(x,dict):
        return isinstance(y,dict) and x.keys()==y.keys() and all(iguales(v,y[k]) for k,v in x.items())
    return type(x)==type(y) and x==y


class Pareja:
    def __init__(self,cliente,original,base,sesiones):
        self.cliente,self.bases,self.sesiones,self.ids=cliente,(original,base),sesiones,{}

    async def __call__(self,rol,metodo,ruta,datos=None,estado=None):
        res=[]
        for n,url in enumerate(self.bases):
            cambio=lambda s: self.ids.get(s,(s,s))[n]
            r="/".join(map(cambio,ruta.split("/"))) if "=" not in ruta else ruta
            d={**datos,"recurso":cambio(datos["recurso"])} if datos and isinstance(datos.get("recurso"),str) else datos
            h={"Origin":url,"Cookie":"vdi_sesion="+self.sesiones[rol]}
            async with self.cliente.request(metodo,url+"/api/"+r,headers=h,json=d) as x:
                res.append((x.status,await x.json()))
        py,rs=res
        if metodo=="POST" and ruta=="recursos" and py[0]==rs[0]==200:
            self.ids["nuevo"]=py[1].pop("id"),rs[1].pop("id")
        for _,x in res:
            for y in x.get("recursos",[x]) if isinstance(x,dict) else ():
                if y.get("id") in self.ids.get("nuevo",()):
                    y["id"]="nuevo"
        assert py[0]<500 and iguales(py,rs),(rol,metodo,ruta,datos,py,rs)
        assert estado is None or py[0]==estado,(rol,metodo,ruta,datos,py)
        return py[1]


def comparar(a,datos):
    """Las series son aleatorias. Se compara qué reservas forman cada una."""
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert registro(db)==registro(a.db),(registro(db),registro(a.db))
        for sql in ("SELECT nombre,detalle,unidades,obligatoria,activo FROM recursos ORDER BY nombre",
                    "SELECT * FROM reglas ORDER BY id","SELECT * FROM usa ORDER BY 1,2",
                    "SELECT tipo,con,valor FROM compartido WHERE tipo IN('recurso','regla') ORDER BY 1,2,3",
                    "SELECT persona,CAST(cuando AS REAL),texto FROM recados ORDER BY id",
                    "SELECT id,(SELECT MIN(id) FROM reservas s WHERE s.serie=r.serie),titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado FROM reservas r ORDER BY id"):
            py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
            assert iguales(py,rs),(sql,[p for p in zip(py,rs) if not iguales(*p)],len(py),len(rs))


def fecha(n):
    return f"{datetime.date.today()+datetime.timedelta(days=n)}"


def pedido(**k):
    return {**dict(recurso="memoria",ambito="grupo",objeto="general/A",puestos=2,ram=1024,fecha=fecha(3),desde="10:00",hasta="11:00"),**k}


async def recursos_y_reglas(cliente):
    async with portales(inicio,con_f()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Pareja(cliente,original,base,sesiones)
            for rol in sesiones:
                await p(rol,"GET","recursos",estado=200)
            bueno=dict(nombre="  Aula   3D ",detalle=" ",unidades=3,con=[dict(con="grupo",valor="general/A")])
            for rol in ("alumno","docente","gestor"):
                for m,r in (("POST","recursos"),("POST","recursos/lic"),("DELETE","recursos/lic"),("POST","reglas"),("DELETE","reglas/1")):
                    await p(rol,m,r,bueno if m=="POST" else None,403)
            await p("admin","POST","recursos",bueno,200)
            for mal in (dict(nombre=None),dict(nombre=" "),dict(nombre="x"*41),dict(nombre="a\u200bb"),dict(detalle=5),dict(detalle="x"*141),
                        dict(unidades=0),dict(unidades=True),dict(unidades=2.0),dict(unidades="2"),dict(unidades=1001),dict(unidades=None)):
                await p("admin","POST","recursos/nuevo",{**bueno,**mal},400)
            for con in (None,{},[1],[dict(con="nadie")],[{}]):
                await p("admin","POST","recursos/nuevo",{**bueno,"con":con},400)
            await p("admin","POST","recursos/noexiste",bueno,404)
            await p("admin","POST","recursos/grafica",dict(nombre="3D",unidades=1,activo=False),200)
            await p("admin","POST","recursos/grafica",dict(nombre="3D",unidades=1))
            await p("admin","POST","recursos/memoria",dict(nombre="Memoria",obligatoria=True,detalle=0),200)
            await p("admin","POST","recursos/nuevo",dict(nombre="Aula",detalle="Con texto",unidades=1,obligatoria=False,activo=False),200)
            for i in ("memoria","grafica"):
                await p("admin","DELETE","recursos/"+i,estado=409)
            for rol in sesiones:
                await p(rol,"GET","recursos",estado=200)
            regla=dict(nombre="Taller",prioridad=20,antelacion=0,duracion=0,maximo=0)
            for k,malos in dict(nombre=(None,""),prioridad=(-1,1001,True),antelacion=(43201,1.5),duracion=(10081,None),maximo=(1001,"1")).items():
                for v in malos:
                    await p("admin","POST","reglas",{**regla,k:v},400)
            await p("admin","POST","reglas/999",regla,404)
            for destino in (dict(con="todos"),dict(con="categoria",valor="general"),dict(con="grupo",valor="general/A"),dict(con="persona",valor=4)):
                r=await p("admin","POST","reglas",{**regla,"nombre":destino["con"],"con":[destino]},200)
                for rol in sesiones:
                    await p(rol,"GET","recursos",estado=200)
            await p("admin","POST",f"reglas/{r['id']}",dict(regla,prioridad=30),200)
            await p("admin","GET","reglas",estado=200)
            for i in (r["id"],999):
                await p("admin","DELETE",f"reglas/{i}",estado=200)
            await p("alumno","GET","recursos",estado=200)
        comparar(a,datos)


async def reservas(cliente):
    async with portales(inicio,con_f()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Pareja(cliente,original,base,sesiones)
            async def reserva(rol,estado=200,**k):
                return await p(rol,"POST","reservas",pedido(**k),estado)
            semana=int(time.time()),int(time.time())+30*DIA
            ver=lambda r="memoria",x=semana: "reservas?recurso=%s&desde=%s&hasta=%s"%(r,*x)
            for mal in (dict(recurso=None),dict(recurso="no"),dict(ambito="escritorio",objeto=None),dict(ambito="escritorio",objeto="g")):
                await reserva("docente",404,**mal)
            await reserva("admin",409,recurso="viejo")
            await reserva("docente",404,recurso="viejo")
            for mal in (dict(titulo=5),dict(titulo="x"*61),dict(ambito=None),dict(objeto="general/B"),dict(objeto="otra/B"),dict(objeto="A"),dict(objeto=3),
                        dict(puestos=0),dict(puestos=501),dict(puestos=None),dict(ram=255),dict(ram=65537),dict(ram=True),
                        dict(fecha=None),dict(fecha="2027-02-30"),dict(fecha="27-02-03"),dict(fecha="2027-1-2-3"),dict(desde="24:00"),dict(desde="1000"),dict(hasta=""),
                        dict(semanas=0),dict(semanas=46),dict(semanas=None),dict(desde="10:00",hasta="10:04"),dict(desde="10:00",hasta="19:00"),
                        dict(fecha=fecha(-2)),dict(fecha=fecha(380)),dict(fecha="1999-01-01")):
                await reserva("docente",400,**mal)
            await reserva("alumno",400)
            await reserva("docente",409,puestos=17)
            for n,titulo in enumerate(("",[],0)):
                await reserva("docente",titulo=titulo,fecha=fecha(20+n),desde="7:05",hasta="8:5")
            # Alumnado: antelación, máximo y escritorio propio.
            pronto=datetime.datetime.now()+datetime.timedelta(minutes=12)
            await reserva("alumno",400,ambito="escritorio",objeto="e",fecha=f"{pronto:%Y-%m-%d}",desde=f"{pronto:%H:%M}",hasta=f"{pronto+datetime.timedelta(minutes=30):%H:%M}")
            await reserva("alumno",400,ambito="escritorio",objeto="f",recurso="lic")
            await reserva("alumno",ambito="escritorio",objeto="e",recurso="lic",titulo="Mía")
            await reserva("alumno",409,ambito="escritorio",objeto="e",recurso="lic")
            await reserva("alumno",ambito="escritorio",objeto="e",fecha=fecha(4),desde="23:30",hasta="00:30")
            await reserva("alumno",409,ambito="escritorio",objeto="e",fecha=fecha(5))
            # Se quita lo de menos prioridad y se avisa. Entre iguales manda quien llegó antes.
            await reserva("docente",puestos=1,recurso="lic")
            r=await reserva("docente",puestos=1,recurso="lic",objeto="general/A",desde="10:30",hasta="11:30",estado=409)
            r=await reserva("gestor",puestos=2,recurso="lic",objeto="general/S")
            assert len(r["sustituye"])==2
            for rol in sesiones:
                await p(rol,"GET",ver("lic"),estado=200)
            await reserva("gestor",puestos=2,recurso="lic",objeto="general/S",sustituir=1)
            await reserva("gestor",puestos=2,recurso="lic",objeto="general/S",sustituir=True,titulo="Examen",semanas=3)
            await reserva("docente",409,puestos=1,recurso="lic")
            await reserva("gestor",sitio=True,puestos=8,desde="12:00",hasta="13:00")
            await reserva("docente",sitio=True,fecha=fecha(6),puestos=8,desde="12:00",hasta="13:00")
            await reserva("docente",409,puestos=1,ram=256,objeto="general/A",desde="12:30",hasta="13:30")
            for rol in sesiones:
                for r in ("lic","memoria","viejo","no"):
                    await p(rol,"GET",ver(r))
            for x in ((5,5),(9,5),(0,46*DIA),("a",5),("",""),(1.5,3)):
                await p("docente","GET",ver(x=x),estado=400)
            await p("docente","GET","reservas?recurso=memoria",estado=400)
            # Bajar las unidades por debajo de lo reservado.
            await p("admin","POST","recursos/lic",dict(nombre="Licencias",unidades=1),409)
            await p("admin","POST","recursos/lic",dict(nombre="Licencias",unidades=2),200)
            lista=(await p("admin","GET",ver("lic")))["reservas"]
            examen=[x["id"] for x in lista if x["titulo"]=="Examen"]
            assert len(examen)==3
            for rol in ("alumno","docente"):
                await p(rol,"DELETE",f"reservas/{examen[0]}",estado=404)
            await p("gestor","DELETE",f"reservas/{examen[1]}?serie=1",estado=200)
            await p("admin","DELETE",f"reservas/{examen[0]}?serie=0",estado=200)
            await p("admin","DELETE",f"reservas/{examen[0]}",estado=404)
            for x in (await p("alumno","GET",ver()))["reservas"]:
                if x["mia"]:
                    await p("docente","DELETE",f"reservas/{x['id']}",estado=200)
            await reserva("docente",puestos=1,recurso="lic",semanas=2)
            await p("admin","DELETE","recursos/lic",estado=200)
            await p("docente","GET",ver("lic"),estado=404)
            suyos=[x[0] for x in a.db.execute("SELECT id FROM recados WHERE persona=4")]
            assert len(suyos)>=2
            await p("docente","DELETE",f"recados/{suyos[0]}",estado=200)
            await p("alumno","DELETE",f"recados/{suyos[1]}",estado=200)
            await p("alumno","DELETE","recados/999",estado=200)
        comparar(a,datos)
        assert suyos[0] in [x[0] for x in a.db.execute("SELECT id FROM recados")]


async def cambio_de_hora(cliente):
    async with portales(inicio,con_f()) as (a,original,datos,sesiones):
        a.hacer("UPDATE personas SET categoria=categoria")
        async with rust(datos) as base:
            p=Pareja(cliente,original,base,sesiones)
            hoy=datetime.date.today()
            dias=[hoy+datetime.timedelta(days=n) for n in range(1,364)]
            desfase=lambda d: datetime.datetime(d.year,d.month,d.day,12).astimezone().utcoffset()
            cambios=[d for d in dias if desfase(d)!=desfase(d-datetime.timedelta(days=1))]
            assert len(cambios)==2
            for d in cambios:
                for desde,hasta in (("02:50","03:05"),("02:10","02:50"),("01:50","02:10"),("01:00","04:00"),("02:30","02:36")):
                    r=await p("admin","POST","reservas",pedido(fecha=str(d),desde=desde,hasta=hasta,puestos=1,titulo=desde))
                    antes=str(d-datetime.timedelta(days=7))
                    await p("admin","POST","reservas",pedido(fecha=antes,desde=desde,hasta=hasta,puestos=1,semanas=2,objeto="general/S"))
        comparar(a,datos)


async def al_azar(cliente):
    """La misma tanda aleatoria en los dos portales, con hueco para que choquen."""
    azar=random.Random(20261223)
    def grupos(a):
        inicio(a)
        for n in range(6):
            a.crear_persona(f"g{n}",f"G{n}",f"G{n}","alumno",cifrada="externa$$")
            a.hacer("INSERT INTO docencia VALUES(3,?)",f"G{n}")
    async with portales(grupos) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            p=Pareja(cliente,original,base,sesiones)
            for i,n in ((1,1000),(2,1000)):
                await p("admin","POST",f"reglas/{i}",dict(nombre="R",prioridad=i*10,antelacion=0,duracion=0,maximo=n),200)
            cuentas=dict(hechas=0,sustituye=0,error=0)
            for _ in range(800):
                rol=azar.choice(list(sesiones))
                if azar.random()<.12 and (ids:=[x[0] for x in a.db.execute("SELECT id FROM reservas")]):
                    await p(rol,"DELETE",f"reservas/{azar.choice(ids)}?serie={azar.randrange(2)}")
                    continue
                grupo=azar.random()<.7 and rol!="alumno"
                h=azar.randrange(8,14)
                r=await p(rol,"POST","reservas",pedido(recurso=azar.choice(("memoria","lic")),ambito="grupo" if grupo else "escritorio",
                    objeto=azar.choice(("general/A","general/S","otra/B",*[f"general/G{n}" for n in range(6)])) if grupo else azar.choice("efg"),puestos=azar.choice((1,1,2,3)),
                    ram=azar.choice((256,1024,2560,4096)),fecha=fecha(azar.randrange(1,6)),desde=f"{h}:{azar.choice(('00','30'))}",
                    hasta=f"{h+azar.randrange(1,4)}:15",semanas=azar.choice((1,1,1,2)),sustituir=azar.random()<.5,titulo=f"T{_}"))
                cuentas[next(k for k in cuentas if k in r)]+=1
            assert min(cuentas.values())>10,cuentas
            for rol in sesiones:
                for r in ("lic","memoria"):
                    await p(rol,"GET",f"reservas?recurso={r}&desde={int(time.time())}&hasta={int(time.time())+20*DIA}")
        comparar(a,datos)


async def reversion(cliente):
    """Con el registro roto no queda nada a medias. La revisión periódica quita lo caducado y deja lo demás."""
    def datos_viejos(a):
        inicio(a)
        t=time.time()
        for n,(objeto,ini,fin) in enumerate((("e",t-100*DIA,t-91*DIA),("e",t-3600,t+3600),("nada",t+DIA,t+2*DIA),("e",t+DIA,t+DIA+3600)),1):
            a.hacer("INSERT INTO reservas VALUES(?,?,'memoria',?,4,'general','escritorio',?,1024,?,?,10,0,?)",n,f"s{n}",f"R{n}",objeto,ini,fin,t)
        a.hacer("INSERT INTO reservas VALUES(5,'s5','memoria','Sin cuenta',99,'general','grupo','general/A',1024,?,?,10,0,?)",t+DIA,t+2*DIA,t)
        a.hacer("INSERT INTO recados VALUES(1,4,?,'Viejo')",t-31*DIA)
        a.hacer("INSERT INTO recados VALUES(2,4,?,'Nuevo')",t)
    async with portales(datos_viejos) as (a,original,datos,sesiones):
        tablas=("reservas","recados","recursos","reglas","compartido","usa","registro")
        def volcar():
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                return {t:db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tablas}
        # La revisión periódica quita lo caducado, lo que no tiene cuenta y lo de un escritorio que ya no existe.
        async with rust(datos) as base:
            async with cliente.post(base+"/api/categorias/otra/borrar",json=dict(confirma="Otra"),headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                assert r.status in (200,202),await r.text()
            await asyncio.sleep(3)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        limpio=volcar()
        assert [x[0] for x in limpio["reservas"]]==[2,4] and [x[0] for x in limpio["recados"]]==[2]
        async with rust(datos) as base:
            for metodo,ruta,d in (("POST","recursos",dict(nombre="N",unidades=1,con=[dict(con="todos")])),("POST","recursos/lic",dict(nombre="N",unidades=9,con=[])),
                    ("DELETE","recursos/lic",None),("POST","reglas",dict(nombre="N",prioridad=1,antelacion=1,duracion=1,maximo=1)),("DELETE","reglas/1",None),
                    ("POST","reservas",pedido()),("DELETE","reservas/2",None),("DELETE","reservas/4?serie=1",None)):
                async with cliente.request(metodo,base+"/api/"+ruta,json=d,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    assert r.status==500,(ruta,r.status,await r.text())
            # Si falla el reparto, tampoco queda el recurso ni la regla. Python los deja creados.
            for ruta,d in (("recursos",dict(nombre="N",unidades=1,con=5)),("reglas",dict(nombre="N",prioridad=1,antelacion=1,duracion=1,maximo=1,con=5))):
                async with cliente.post(base+"/api/"+ruta,json=d,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    assert r.status==400
        assert volcar()==limpio
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("DROP TRIGGER rechazo")
        async with rust(datos) as base:
            async with cliente.delete(base+"/api/reservas/2",headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["alumno"]}) as r:
                assert r.status==200
        # La que estaba en marcha queda anotada hasta ahora.
        fila=[x for x in volcar()["reservas"] if x[0]==2]
        assert len(fila)==1 and abs(fila[0][10]-time.time())<20


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        for prueba in (recursos_y_reglas,reservas,cambio_de_hora,al_azar,reversion):
            await prueba(cliente)


asyncio.run(principal())
