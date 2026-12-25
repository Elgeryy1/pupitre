"""Mudanzas entre cuentas frente a Python: códigos, cuenta anterior, frenos y todas las tablas comparadas al final."""
import asyncio
from contextlib import asynccontextmanager, closing
import random
import re
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import PROPIAS, Falso, portales, registro, rust
from vdi.almacen import cifrar

CLAVE="Contraseña de prueba 🐝"
GUARDADA=cifrar(CLAVE)
LEJOS=4102444800
CON_QUE_SE_ENTRA=("claves_ssh","lti_identidades","lti_miembros","lti_puestos","lti_notas")
SALIDA,MIRAR,ENTRADA,ANTERIOR=("acceso/mudanza/"+x for x in ("salida","mirar","entrada","anterior"))


def poner(a,tabla,/,**k):
    """Rellena lo obligatorio que no se diga."""
    for c in a.todos(f"SELECT * FROM pragma_table_info('{tabla}')"):
        if c["notnull"] and c["dflt_value"] is None and not c["pk"]:
            k.setdefault(c["name"],"x" if c["type"]=="TEXT" else 1)
    return a.hacer(f"INSERT INTO {tabla}({','.join(k)}) VALUES({','.join('?'*len(k))})",*k.values()).lastrowid


def cuenta(a,usuario,rol,grupo="A",categoria="general",**k):
    i=a.crear_persona(usuario,usuario.title(),grupo,rol,categoria=categoria,cifrada=GUARDADA)[0]
    for c,v in k.items():
        a.hacer(f"UPDATE personas SET {c}=? WHERE id=?",v,i)
    return i


def escritorio(a,i,dueno,**k):
    poner(a,"escritorios",**{**dict(id=i,nombre="Mesa "+i,dueno=dueno,creador=dueno,plantilla="base",uuid="u-"+i,volumen="vdi-"+i,ram=1024,cpu=1,red="aislada",estado="apagado"),**k})


@asynccontextmanager
async def par(cliente,montar,vivos=(),al_acabar=None):
    """Los dos portales con los mismos datos. `en` pide lo mismo a ambos; los códigos se guardan por parejas."""
    propias,motor={},Falso()
    motor.vivos|=set(vivos)
    def inicio(a):
        preparar(a)
        a.hacer("UPDATE personas SET clave=?",GUARDADA)
        montar(a)
        for p in a.todos("SELECT id,usuario FROM personas"):
            propias[p["usuario"]]=a.abrir_sesion(p["id"])
    async with portales(inicio,motor) as (a,original,datos,_):
        async with rust(datos) as base:
            async def en(quien,metodo,ruta,d=None,estado=None):
                res=[]
                for n,url in enumerate((original,base)):
                    cuerpo={k:v[n] if isinstance(v,tuple) else v for k,v in d.items()} if isinstance(d,dict) else d
                    h={"Origin":url,**({"Cookie":"vdi_sesion="+propias[quien]} if quien else {})}
                    async with cliente.request(metodo,url+"/api/"+ruta,headers=h,json=cuerpo) as r:
                        res.append((r.status,await r.json()))
                assert res[0][0]<500 and limpio(res[0])==limpio(res[1]),(quien,metodo,ruta,d,res)
                assert estado is None or res[0][0]==estado,(quien,metodo,ruta,d,res)
                return tuple(x[1].get("codigo") for x in res) if res[0][0]==201 else res[0][1]
            yield a,datos,en,base,propias
        if al_acabar:       # con el portal nuevo parado: mientras está en marcha su base no se deja leer
            al_acabar(datos)
        comparar(a,datos)


def limpio(r):
    def quitar(v,k=""):
        if isinstance(v,dict):
            return {k:quitar(x,k) for k,x in v.items()}
        if isinstance(v,list):
            return [quitar(x) for x in v]
        if k=="codigo":
            return re.fullmatch(r"[\w-]{43}",v) is not None
        if k=="error":
            return re.sub(r"Espera \d+ segundos","Espera",v)
        return "ahora" if k in ("creado","caduca","hecha") and v and v>1e9 else v
    return r[0],quitar(r[1])


def comparar(a,datos):
    """Todas las tablas. Las horas pueden diferir en lo que tarda la prueba, y los códigos son al azar."""
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert registro(db)==registro(a.db),(registro(db)[-3:],registro(a.db)[-3:])
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            if t in ("sesiones","plazos","accesos","ajustes","registro","muestras",*PROPIAS):     # «muestras» es la carga del equipo en cada minuto
                continue
            if t=="cuotas":     # el JSON se guarda con otros espacios
                q="SELECT ambito,clave,json(datos) FROM cuotas ORDER BY 1,2"
                assert db.execute(q).fetchall()==[tuple(f) for f in a.db.execute(q)]
                continue
            columnas=[c[1] for c in db.execute(f"SELECT * FROM pragma_table_info('{t}')")]
            azar={"huella","ficha"} if t in ("fichas","mudanzas") else ()
            py,rs=(sorted((tuple(None if c in azar else round(v/600) if isinstance(v,float) and 1e9<v<LEJOS else v for c,v in zip(columnas,f)) for f in bd.execute(f"SELECT * FROM {t}")),key=repr) for bd in (a.db,db))
            if py!=rs:      # la misma hora puede caer a los dos lados de un redondeo
                assert len(py)==len(rs) and all(x==y or isinstance(x,int) and isinstance(y,int) and x>1e6 and abs(x-y)<=1 for f,g in zip(py,rs) for x,y in zip(f,g)),(t,[f for f in py if f not in rs],[f for f in rs if f not in py])
        for sql in ("SELECT persona FROM sesiones ORDER BY 1","SELECT persona,hasta IS NULL FROM accesos ORDER BY n"):
            assert db.execute(sql).fetchall()==[tuple(f) for f in a.db.execute(sql)],sql


def duenos(datos,tabla):
    """De quién es cada fila en la base del portal nuevo."""
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        return [u for u, in db.execute(f"SELECT p.usuario FROM {tabla} t JOIN personas p ON p.id=t.persona ORDER BY 1")]


def lleno(a):
    """Una cuenta docente con algo en cada parte del portal, y otra que ya tiene lo suyo y choca en varias tablas."""
    vieja,nueva=cuenta(a,"vieja","docente"),cuenta(a,"nueva","docente","B",mudar=1.0*LEJOS)
    for i,k in (("m1",{}),("m2",dict(red="internet",red_sitio=4,creador=1)),("m3",dict(estado="papelera",temporal=1)),("m4",dict(estado="error",despliegue="d1"))):
        escritorio(a,i,vieja,creado=ord(i[1]),**k)
    escritorio(a,"n1",nueva,despliegue="d2")
    for i,n in (("t1","T1"),("t2","T2")):
        poner(a,"plantillas",id=i,nombre=n,volumen="vdi-"+i,estado="lista",dueno=vieja)
    a.hacer("UPDATE plantillas SET estado='papelera' WHERE id='t2'")
    poner(a,"papelera",tipo="plantilla",objeto="t2",dueno=vieja,quien=vieja,caduca=LEJOS)
    poner(a,"papelera",tipo="escritorio",objeto="m3",dueno=vieja,quien=1,caduca=LEJOS)
    for o,p in (("a",vieja),("b",vieja),("b",nueva)):
        a.hacer("INSERT INTO compartido VALUES('plantilla',?,'persona',?)",o,str(p))
    for i in ("m1","m2","n1"):
        poner(a,"enlaces",escritorio=i,huella=i)
    # Redes: las dos tienen la personal
    for i,clase,dueno in ((1,"personal",vieja),(2,"personal",nueva),(3,"grupo",vieja)):
        poner(a,"redes",id=i,clase=clase,dueno=dueno,categoria="general",rango=f"10.100.{i}.0/{28 if i==2 else 24}")
    for e,red,orden,numero in (("m1",1,0,100),("m2",3,1,100),("m2",1,2,101),("n1",2,0,5),("m4",3,7,101)):
        poner(a,"tarjetas",escritorio=e,red=red,orden=orden,numero=numero)
    # m1 no puede usar en la otra red la dirección que saldría de su identificador: ya está cogida
    from vdi.redes import mac
    a.hacer("UPDATE tarjetas SET mac=? WHERE escritorio='n1'",mac("u-m1",2))
    poner(a,"enchufes",puerto=20001,escritorio="m1",red=1)
    poner(a,"medios",id="iso",dueno=vieja,estado="listo",tipo="cd",volumen="vdi-iso")
    # Clase
    for i,d in (("d1",vieja),("d2",nueva)):
        poner(a,"despliegues",id=i,dueno=d,categoria="general")
        poner(a,"despliegue_piezas",id="p"+i,despliegue=i,plantilla="base")
    a.hacer("INSERT INTO despliegue_para VALUES('d1','persona',?)",str(vieja))
    a.hacer("INSERT INTO despliegue_ocultos VALUES('pd1',?)",vieja)
    poner(a,"tareas",id="ta",autor=vieja,recoge=0,creado=time.time())      # Python borra los borradores de más de un día
    for e in ("m1","f"):
        poner(a,"tarea_para",tarea="ta",escritorio=e,persona=vieja,reparto="sin")
    # Recursos
    poner(a,"reservas",recurso="memoria",ambito="grupo",objeto="general/A",persona=vieja,inicio=LEJOS,fin=LEJOS+60)
    poner(a,"recados",persona=vieja,cuando=time.time())
    poner(a,"horarios",persona=vieja,activo=0,dias="")
    # Moodle, con filas que chocan
    poner(a,"lti_plataformas",id="mo")
    curso=poner(a,"lti_cursos",id=1,plataforma="mo")
    poner(a,"lti_recursos",id="r1",curso=curso,autor=vieja)
    acti=poner(a,"lti_actividades",id=1,curso=curso,recurso="r1")
    poner(a,"maquinas_pedidas",id="q1",autor=vieja,tipo="moodle")
    poner(a,"maquinas_pedidas",id="q2",autor=1,tipo="moodle")
    for p,quien in ((vieja,"v"),(nueva,"n")):
        poner(a,"examenes",id="x"+quien,autor=p,estado="acabado",permite="{}",al_acabar="{}")
        poner(a,"practica_repartos",id="pr"+quien,autor=p,despliegue="d1",pieza="pd1",practica=None)
        poner(a,"lti_identidades",plataforma="mo",sub=quien,persona=p)
        poner(a,"lti_miembros",curso=curso,persona=p)
        poner(a,"lti_puestos",plataforma="mo",persona=p,tabla="docencia",grupo=quien)
        poner(a,"lti_notas",actividad=acti,persona=p,estado="enviada",autor=vieja)
        poner(a,"lti_entregas",peticion=quien,plataforma="mo",pedida="q1",persona=p)      # sin soltar: las soltadas las borra Rust al arrancar
        poner(a,"practica_alumnos",reparto="prv",persona=p)
        poner(a,"maquinas_entregadas",id="q1"+quien,pedida="q1",persona=p,devuelta=1.0,borrada=1.0)
        poner(a,"examen_extra",examen="xv",persona=p,minutos=p)
        poner(a,"examen_intentos",examen="xv",persona=p,que="crear",veces=p)
        poner(a,"claves_ssh",persona=p,huella=quien)
    poner(a,"practica_alumnos",reparto="prn",persona=vieja)
    poner(a,"practicas",id="pra",autor=vieja)
    poner(a,"maquinas_entregadas",id="q2v",pedida="q2",persona=vieja,devuelta=1.0,borrada=1.0)
    poner(a,"examen_puestos",examen="xv",escritorio="m1",persona=vieja,fase="hecho")
    poner(a,"examen_videos",examen="xv",escritorio="m1",persona=vieja,archivo="a",cerrado=1,hasta=time.time())  # reciente: la limpieza de grabaciones no se la lleva a mitad


async def codigos(cliente):
    def montar(a):
        lleno(a)
        cuenta(a,"otra","docente","C",categoria="otra")
        cuenta(a,"jefa","admin")
        cuenta(a,"externa","alumno",clave="externa$$")
        cuenta(a,"reciente","alumno",clave="externa$$")
        cuenta(a,"temporal","alumno",cambiar=1)
        cuenta(a,"baja","docente")
    def al_acabar(datos):
        # Con un código no pasa con qué se entra: quien lo pide no puede acabar en la cuenta que lo escribe
        for t in CON_QUE_SE_ENTRA:
            assert duenos(datos,t)==["nueva","vieja"],(t,duenos(datos,t))

    async with par(cliente,montar,al_acabar=al_acabar) as (a,datos,en,base,propias):
        for ruta in (SALIDA,MIRAR,ENTRADA,ANTERIOR):
            await en(None,"POST",ruta,{},401)
            await en("temporal","POST",ruta,{},403)
            for rol in ("admin","gestor","docente","alumno"):
                for d in ({},[],None):
                    await en(rol,"POST",ruta,d)
        for rol in (None,"admin","gestor","docente","alumno"):
            await en(rol,"GET","acceso/mudanzas",estado={None:401,"admin":200}.get(rol,403))
            for n in ("1","9"*12,"9"*12):
                await en(rol,"DELETE","acceso/mudanzas/"+n,estado={None:401,"admin":409}.get(rol,403))
        for clave in (None,5,"","mal",[CLAVE]):
            await en("nueva","POST",SALIDA,dict(clave=clave),403)
        await en("nueva","POST",SALIDA,dict(clave=CLAVE),429)
        await en("externa","POST",SALIDA,dict(clave=CLAVE),403)
        # Un código: pedir otro anula el primero, y administración anula el segundo
        k1=await en("vieja","POST",SALIDA,dict(clave="mal"),403) and await en("vieja","POST",SALIDA,dict(clave=CLAVE),201)
        k=await en("vieja","POST",SALIDA,dict(clave=CLAVE,otro=1),201)
        await en("nueva","POST",MIRAR,dict(codigo=k1),404)
        l=await en("admin","GET","acceso/mudanzas",estado=200)
        assert [x["estado"] for x in l["mudanzas"]]==["pedida","anulada"] and [x["usuario"] for x in l["esperan"]]==["nueva"],l
        for rol in ("vieja","gestor"):
            await en(rol,"DELETE","acceso/mudanzas/2",estado=403)
        await en("admin","DELETE","acceso/mudanzas/1",estado=409)
        await en("admin","DELETE","acceso/mudanzas/2",estado=200)
        await en("admin","DELETE","acceso/mudanzas/2",estado=409)
        await en("nueva","POST",ENTRADA,dict(codigo=k),404)
        # Quién puede recibirlo
        k=await en("vieja","POST",SALIDA,dict(clave=CLAVE),201)
        for ruta in (MIRAR,ENTRADA):
            for quien in ("vieja","otra","alumno"):
                await en(quien,"POST",ruta,dict(codigo=k),409)
        jefa=await en("jefa","POST",SALIDA,dict(clave=CLAVE),201)
        await en("docente","POST",MIRAR,dict(codigo=jefa),409)
        alumno=await en("alumno","POST",SALIDA,dict(clave=CLAVE),201)
        assert (await en("gestor","POST",MIRAR,dict(codigo=alumno),200))["escritorios"]==["e","f"]
        # Con espacios vale. El freno cuenta los fallos y no se borra al acertar
        v=await en("nueva","POST",MIRAR,dict(codigo=tuple(f" \n{x}\t" for x in k)),200)
        assert v==dict(nombre="Vieja",usuario="vieja",escritorios=["Mesa m1","Mesa m2","Mesa m3 (en la papelera)","Mesa m4"],plantillas=["T1","T2"]) or sorted(v["plantillas"])==["T1","T2"],v
        assert await en("nueva","POST",ENTRADA,dict(codigo=k),200)==dict(escritorios=4,plantillas=2)
        await en("nueva","POST",ENTRADA,dict(codigo=k),404)
        for _ in range(5):
            await en("nueva","POST",MIRAR,dict(codigo=k))
        await en("nueva","POST",MIRAR,dict(codigo=k),429)
        for x in (None,5,[],"","ñ"*199,"a"*200,"a"*5000):
            await en("gestor","POST",MIRAR,dict(codigo=x))
        await en("gestor","POST",ENTRADA,dict(codigo=alumno),429)
        await en("admin","GET","acceso/mudanzas",estado=200)
        assert a.uno("SELECT COUNT(*) n FROM tarjetas WHERE red=2")["n"]==3


async def anterior(cliente):
    def montar(a):
        lleno(a)
        a.ajustar("condiciones",dict(activas=True,texto="Normas",version=1))
        a.hacer("UPDATE personas SET condiciones=1 WHERE usuario<>'nueva'")
        cuenta(a,"eva","alumno",mudar=1,condiciones=1)
        cuenta(a,"evita","alumno")
        cuenta(a,"cerrada","alumno",activa=0)
        cuenta(a,"lejos","alumno",categoria="otra")
        cuenta(a,"ext","alumno",clave="externa$$")
        cuenta(a,"no","alumno",mudar=1,condiciones=1)
        cuenta(a,"luego","alumno",mudar=1,condiciones=1)
        a.hacer("UPDATE personas SET mudar=1 WHERE usuario='nueva'")
        escritorio(a,"ev",a.uno("SELECT id FROM personas WHERE usuario='evita'")["id"])
        # Con qué se entra: «luego» y «evita» tienen el mismo rol; «profe» y «chico», no
        cuenta(a,"profe","docente",mudar=1,condiciones=1)
        cuenta(a,"chico","alumno")
        for u in ("evita","chico"):
            p=a.uno("SELECT id FROM personas WHERE usuario=?",u)["id"]
            poner(a,"claves_ssh",persona=p,huella=u)
            poner(a,"lti_identidades",plataforma="mo",sub=u,persona=p)
            poner(a,"lti_miembros",curso=1,persona=p)
            poner(a,"lti_puestos",plataforma="mo",persona=p,tabla="docencia",grupo=u)
            poner(a,"lti_notas",actividad=1,persona=p,estado="enviada",autor=1)
            poner(a,"claves_api",persona=p,huella="api-"+u,caduca=LEJOS)
            poner(a,"fichas",persona=p,huella="ficha-"+u,tipo="clave",datos="{}",caduca=LEJOS)
    def al_acabar(datos):
        for t in CON_QUE_SE_ENTRA:
            l=duenos(datos,t)
            assert "luego" in l and "evita" not in l,("mismo rol",t,l)
            assert "chico" in l and "profe" not in l,("otro rol",t,l)
        assert duenos(datos,"claves_ssh")==["chico","luego","nueva","nueva"],duenos(datos,"claves_ssh")
        # En las cuentas que se quedan vacías no queda nada con lo que volver a entrar
        for t in ("claves_api","fichas"):
            assert not {"evita","chico"}&set(duenos(datos,t)),(t,duenos(datos,t))

    async with par(cliente,montar,al_acabar=al_acabar) as (a,datos,en,base,propias):
        # Con la mudanza pendiente no se puede nada más, tampoco pedir un código
        for quien,falta in (("eva","mudanza"),("nueva","condiciones")):
            for metodo,ruta in (("GET","cuota"),("POST",SALIDA),("POST",MIRAR),("POST",ENTRADA)):
                assert (await en(quien,metodo,ruta,{} if metodo=="POST" else None,403))["pendiente"]==falta
        await en("alumno","POST",ANTERIOR,dict(no=True),409)
        await en("eva","POST",ANTERIOR,dict(no=1,luego="x"),403)
        for usuario,clave,estado in (("evita","mal",403),("EVITA ",5,403),("cerrada",CLAVE,409),("lejos",CLAVE,409),("jefa",CLAVE,403),("eva",CLAVE,409),
                                     ("admin",CLAVE,409),("alumno",CLAVE+"x",403),("cerrada",CLAVE,429)):
            await en("eva","POST",ANTERIOR,dict(usuario=usuario,clave=clave),estado)
        await en("no","POST",ANTERIOR,dict(usuario="vieja",clave=CLAVE),409)
        for x in (None,5,True,0,[],{}):
            await en("no","POST",ANTERIOR,dict(usuario=x,clave=CLAVE))
        await en("no","POST",ANTERIOR,dict(luego=True,no=True),200)
        await en("no","GET","cuota",estado=200)
        await en("no","POST",ANTERIOR,dict(no=True),409)
        await en("luego","POST",ANTERIOR,dict(luego=True),200)
        await en("luego","GET","cuota",estado=200)
        await en("luego","POST",ANTERIOR,dict(usuario="Evita",clave=CLAVE),200)
        await en("evita","GET","cuota",estado=401)
        await en("luego","POST",ANTERIOR,dict(usuario="evita",clave=CLAVE),409)
        await en("profe","POST",ANTERIOR,dict(usuario="chico",clave=CLAVE),200)
        # Se puede contestar antes de aceptar las condiciones
        assert await en("nueva","POST",ANTERIOR,dict(usuario="vieja",clave=CLAVE),200)==dict(escritorios=4,plantillas=2)
        await en("admin","GET","acceso/mudanzas",estado=200)


async def cuotas(cliente):
    """El orden y el texto de cada límite, con varios a la vez."""
    def montar(a):
        a.hacer("UPDATE personas SET clave=? WHERE id>0",GUARDADA)
        for i,(n,gb,temporal,creador) in enumerate(((0,10,0,None),(1,0,1,None),(2,5,0,1))):
            escritorio(a,f"c{n}",3,disco_gb=gb,temporal=temporal,estado="papelera" if i==1 else "apagado",**({} if creador is None else dict(creador=creador)))
        for i in range(2):
            poner(a,"plantillas",id=f"k{i}",volumen=f"vdi-k{i}",estado="lista",dueno=3)
        nueva=cuenta(a,"nueva","docente","B")
        cuenta(a,"casa","docente","A")
        poner(a,"plantillas",id="mia",volumen="vdi-mia",estado="papelera",dueno=nueva)
        cuenta(a,"ocupada","docente")
        for i in range(8):
            escritorio(a,f"o{i}",a.uno("SELECT id FROM personas WHERE usuario='ocupada'")["id"],creado=i,estado=("listo","listo","apagado")[i%3])
    async with par(cliente,montar,[f"u-o{i}" for i in range(8) if i%3<2]) as (a,datos,en,base,propias):
        k=await en("docente","POST",SALIDA,dict(clave=CLAVE),201)
        o=await en("ocupada","POST",SALIDA,dict(clave=CLAVE),201)
        assert "Mesa o7" not in (await en("nueva","POST",ENTRADA,dict(codigo=o),409))["error"]
        nueva=str(a.uno("SELECT id FROM personas WHERE usuario='nueva'")["id"])
        azar,vistos=random.Random(3),set()
        campos=dict(escritorios=(0,1,2,3,None),temporales=(0,1,None),disco=(0,9,10,14,15,None),plantillas=(0,1,2,3,None))
        def cuota(n):
            return {c:azar.choice(campos[c]) for c in azar.sample(sorted(campos),n)}
        for n in range(150):
            for ambito,clave in (("persona",nueva),("grupo","general/B"),("categoria","general")):
                d=dict(ambito=ambito,clave=clave,cuota=cuota(azar.choice((0,0,1,2))))
                if ambito!="persona":
                    d["limite"]={c:v and v+(8 if ambito=="categoria" else 0) for c,v in cuota(azar.choice((0,0,1,2))).items()}
                if ambito=="categoria":        # lo último que se mira: así el código no se gasta y se ven todos los avisos
                    d["limite"]["plantillas"]=0
                await en("admin","POST","cuotas",d,200)
            r=await en("nueva","POST",ENTRADA,dict(codigo=k),409)
            vistos.add(re.sub(r"\d+","N",r["error"]))
        assert len(vistos)>=12,(len(vistos),vistos)
        for ambito,clave in (("persona",nueva),("grupo","general/B"),("categoria","general")):
            await en("admin","POST","cuotas",dict(ambito=ambito,clave=clave,cuota={},**({} if ambito=="persona" else dict(limite={}))),200)
        await en("nueva","POST",ENTRADA,dict(codigo=k),200)
        # Dentro del mismo grupo no cuentan sus límites, y otra vuelta deja todo en la tercera cuenta
        await en("admin","POST","cuotas",dict(ambito="grupo",clave="general/A",cuota={},limite=dict(escritorios=0)),200)
        k=await en("nueva","POST",SALIDA,dict(clave=CLAVE),201)
        assert "el grupo A" in (await en("casa","POST",ENTRADA,dict(codigo=k),409))["error"]
        await en("admin","POST",ENTRADA,dict(codigo=k),200)


async def propio(cliente):
    """Lo que depende de la hora, de un fallo a mitad, de pedir muchas cosas a la vez o de un reinicio."""
    propias={}
    def inicio(a):
        lleno_y_base(a)
        cuenta(a,"eva","alumno",mudar=1)
        cuenta(a,"externa","alumno",clave="externa$$")
        for p in a.todos("SELECT id,usuario FROM personas"):
            propias[p["usuario"]]=a.abrir_sesion(p["id"])
        a.hacer("INSERT INTO suplencias(huella,admin,volver) SELECT s.huella,1,(SELECT huella FROM sesiones WHERE persona=1 LIMIT 1) FROM sesiones s JOIN personas p ON p.id=s.persona WHERE p.usuario='alumno' AND s.huella=(SELECT huella FROM sesiones WHERE persona=p.id ORDER BY rowid DESC LIMIT 1)")
        a.hacer("INSERT INTO plazos(huella,fin,abierta) SELECT s.huella,s.caduca,CASE p.usuario WHEN 'externa' THEN unixepoch()-300 END FROM sesiones s JOIN personas p ON p.id=s.persona WHERE s.huella NOT IN(SELECT huella FROM suplencias)")
    async with portales(inicio) as (_,_,datos,_):
        ruta=datos/"portal.db"
        async def pide(base,quien,metodo,r,d=None):
            async with cliente.request(metodo,base+"/api/"+r,headers={"Origin":base,"Cookie":"vdi_sesion="+propias[quien]},json=d) as x:
                return x.status,await x.json()
        async with rust(datos) as base:
            for r in (SALIDA,MIRAR,ENTRADA,ANTERIOR):
                s,v=await pide(base,"alumno","POST",r,{})
                assert s==403 and "como otra persona" in v["error"],v
            s,v=await pide(base,"externa","POST",SALIDA,{})
            assert s==201,v
            s,v=await pide(base,"vieja","POST",SALIDA,dict(clave=CLAVE))
            codigo=v["codigo"]
            # Muchos intentos a la vez no se saltan el freno
            l=await asyncio.gather(*(pide(base,"eva","POST",ANTERIOR,dict(usuario="admin",clave=f"clave {i}")) for i in range(20)))
            assert {s for s,_ in l}<={403,429} and 1<=sum(s==403 for s,_ in l)<=5,[s for s,_ in l]
            l=await asyncio.gather(*(pide(base,"nueva","POST",ENTRADA,dict(codigo="x")) for _ in range(12)))
            assert {s for s,_ in l}<={404,429} and sum(s==404 for s,_ in l)<=5,l
        with closing(sqlite3.connect(ruta)) as db:
            assert codigo not in "\n".join(db.iterdump())
            assert db.execute("SELECT count(*) FROM fichas WHERE tipo='mudanza'").fetchone()==(2,)
            # Se cambia la hora en la que se entró: ya no es reciente
            db.execute("UPDATE plazos SET abierta=unixepoch()-601 WHERE abierta IS NOT NULL")
            db.execute("INSERT INTO proveedores VALUES('ldap','ldap','Centro',1,'{}',0)")
            db.commit()
            antes=list(db.iterdump())
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            assert (await pide(base,"externa","POST",SALIDA,{}))[0]==403
            for quien,metodo,r,d in (("vieja","POST",SALIDA,dict(clave=CLAVE)),("nueva","POST",ENTRADA,dict(codigo=codigo)),("eva","POST",ANTERIOR,dict(no=True)),
                                     ("eva","POST",ANTERIOR,dict(usuario="libre",clave=CLAVE)),("admin","DELETE","acceso/mudanzas/2",None)):
                assert (await pide(base,quien,metodo,r,d))[0]==500,r
            # Con el directorio sin respuesta no se sabe si la cuenta existe: no se dice que no, ni cuenta como fallo
            l=[(await pide(base,"eva","POST",ANTERIOR,dict(usuario="libre",clave="mal")))[0] for _ in range(6)]
            assert set(l)<={502,503},l
        with closing(sqlite3.connect(ruta)) as db:
            db.execute("DROP TRIGGER rechazo")
            distintas=[x for x in set(antes)^set(db.iterdump()) if '"sesiones"' not in x and '"averias"' not in x]
            assert not distintas,distintas
            db.execute("UPDATE fichas SET caduca=unixepoch()-1")
            db.commit()
        async with rust(datos) as base:
            assert (await pide(base,"nueva","POST",MIRAR,dict(codigo=codigo)))[0]==404
            _,v=await pide(base,"admin","GET","acceso/mudanzas")
            assert [x["estado"] for x in v["mudanzas"]]==["pedida","pedida"]
        with closing(sqlite3.connect(ruta)) as db:
            db.execute("UPDATE mudanzas SET caduca=unixepoch()-1 WHERE de='vieja'")
            db.execute("DELETE FROM fichas")
            db.commit()
        async with rust(datos) as base:
            _,v=await pide(base,"admin","GET","acceso/mudanzas")
            assert [x["estado"] for x in v["mudanzas"]]==["caducada","caducada"]


def lleno_y_base(a):
    preparar(a)
    a.hacer("UPDATE personas SET clave=?",GUARDADA)
    lleno(a)
    a.hacer("UPDATE personas SET mudar=0")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(codigos(cliente),anterior(cliente),cuotas(cliente),propio(cliente))


asyncio.run(principal())
