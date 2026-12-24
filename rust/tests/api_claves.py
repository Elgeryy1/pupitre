"""Claves de API frente a Python: cada ruta con cada permiso, cada estado de la cuenta, lo que cambian y lo que queda abierto. Claves ficticias."""
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

import aiohttp
from aula_solo import comparar, gente as vecinos
from directo_solo import aulas
from pantalla_solo import CERRADA, HOLA, Cruda, Motor, espera
from solo_base import Falso, igual, portales, rust, web
from vdi.acceso_cuentas import huella

SIN_PERMISO="Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso."
EN_PERSONA="Esto solo se puede hacer desde el portal, no con una clave de API."
SIN_MANDO="Con una clave de API solo se crean cuentas de alumnado y docentes."
AJENO="Es el escritorio de otra persona: con esta clave solo se puede mirar y encender. Hace falta un permiso, que se da en el portal."
PERMISOS=("lectura","asistente","todo")


def clave(nombre): return "pup_prueba_"+nombre


def poner(a,nombre,persona,permiso="todo",caduca=3600,usada=None):
    f=clave(nombre)
    a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,usada,permiso) VALUES(?,?,?,?,1,?,?,?)",huella("api",f),nombre,f[-4:],persona,time.time()+caduca,usada,permiso)


async def pedir(cliente,url,nombre,metodo,ruta,datos=None,**mas):
    """Como lo haría un programa: sin origen, sin galletas y, si no hay nada que decir, sin cuerpo."""
    h={**({"Authorization":"Bearer "+clave(nombre)} if nombre else {}),**{k.replace("_","-"):v for k,v in mas.items()}}
    async with cliente.request(metodo,url+"/api/"+ruta,headers=h,**(dict(data=datos) if isinstance(datos,bytes) else dict(json=datos) if datos is not None else {})) as r:
        cuerpo=await r.read()
        dice=json.loads(cuerpo) if cuerpo and r.content_type=="application/json" else None
        return r.status,dice,r.headers.getall("Set-Cookie",[])


FUERA=Path(__file__).parents[1]/"src/bin/pupitre/solo/referencia_fuera.txt"


def rutas():
    """Las de Python, con unos valores que no existen pero que casan."""
    with tempfile.TemporaryDirectory() as t:
        app=web.montar(t,Falso())
        try:
            fichas=[x for x in json.loads((FUERA.parent/"referencia_api.json").read_text()) if not x.get("solo_rust")]
            sabidas=[(x["metodo"],x["ruta"]) for x in fichas]+[tuple(x.split(" ")) for x in FUERA.read_text().splitlines()]
            de_python=[(x.method,x.resource.canonical) for x in app.router.routes() if x.resource and x.resource.canonical.startswith("/api/") and x.method!="HEAD"]
            assert sorted(sabidas)==sorted(set(de_python)),set(sabidas)^set(de_python)
            for x in app.router.routes():
                ruta=x.resource.canonical if x.resource else ""
                if not ruta.startswith("/api/") or x.method=="HEAD":
                    continue
                trozos=ruta.split("/")
                def pon(valor,accion): return "/".join(accion if y=="{accion}" else valor if y.startswith("{") else y for y in trozos)
                hechas=[p for v in ("nada","99999","aaaaaaaaaaaa") for p in [pon(v,"encender")] if x.resource._match(p) is not None]
                for p in ([hechas[0],pon("nada","apagar"),pon("nada","reiniciar")] if "{accion}" in trozos else hechas[:1]):
                    yield x.method,p[5:],getattr(x.handler,"rol",None)
        finally:
            app[web.PORTAL].a.db.close()


async def matriz(cliente):
    """Todas las rutas del portal con cada permiso y cada tipo de cuenta. Con «nada» detrás, aquí solo se mira quién pasa."""
    todas=list(dict.fromkeys(rutas()))
    assert len(todas)>300,len(todas)
    def preparar(a):
        for p in PERMISOS:
            for i,rol in enumerate(("admin","gestor","docente"),1):
                poner(a,rol+"-"+p,i,p)
    async with portales(preparar) as (a,original,datos,_):
        async with rust(datos) as base:
            cuenta,faltan,distintas={},set(),[]
            for quien in (r+"-"+p for r in ("docente","gestor","admin") for p in PERMISOS):
                for metodo,ruta,_ in todas:
                    if quien=="admin-todo" and ruta in ("windows/controladores","cuidado/comprobar"):
                        continue            # las dejaría en marcha: una descarga de internet y un escritorio de prueba
                    for cuerpo in ((None,{}) if metodo=="POST" and quien.endswith("todo") else (None,)):
                        rs=await pedir(cliente,base,quien,metodo,ruta,cuerpo)
                        if rs[0]==501:              # lo que Rust aún no hace no se prueba en Python: podría hacerlo de verdad
                            faltan.add((metodo,ruta))
                            continue
                        py=await pedir(cliente,original,quien,metodo,ruta,cuerpo)
                        dice=(rs[1] or {}).get("error") if rs[0]>=400 and isinstance(rs[1],dict) else None
                        if (metodo,ruta) in (("POST","clave"),("POST","personas/99999/ver-como")):          # aquí Rust es más estricto a propósito
                            assert rs[0]==403 and dice in (EN_PERSONA,SIN_PERMISO,"No tienes permiso."),(quien,rs)
                            continue
                        # Sin datos, Python a veces mira antes si existe. Y con el motor falso no sabe contar cómo está el servidor.
                        antes=cuerpo is None and rs[0]==400 and dice=="Petición no válida." and py[0]==404 or ruta=="servidor" and rs[0]==200 and py[0]==500
                        if not antes and (py[0]!=rs[0] or rs[0]>=400 and py[1] is not None and py[1]!=rs[1]):
                            distintas.append((quien,metodo,ruta,cuerpo,py[:2],rs[:2]))
                        k="permiso" if dice==SIN_PERMISO else "persona" if dice==EN_PERSONA else rs[0]
                        cuenta.setdefault(quien,{}).setdefault(k,0)
                        cuenta[quien][k]+=1
            assert not distintas,"\n".join(map(str,distintas))
            for quien,n in cuenta.items():
                print(quien,dict(sorted(n.items(),key=str)))
                assert (n.get("permiso",0)>150)==(not quien.endswith("todo")) and (n.get("persona",0)>5)==quien.endswith("todo"),(quien,n)
            print(len(todas),"rutas,",len(faltan),"sin hacer en Rust")
            assert len(faltan)<100,sorted(faltan)


REPRESENTAN=(("GET","estado",None),("GET","acceso/rutas",None),("GET","docentes",None),("GET","acceso/condiciones",None),("GET","acceso/cuenta",None),("GET","discos/m",None),("GET","personas/csv",None),
    ("GET","acceso/sesion",None),("POST","acceso/sesion",None),("POST","acceso/sesion/seguir",{}),("GET","tareas/nada",None),("GET","papelera",None),("GET","recursos",None),("GET","redes",None),("GET","copias",None),
    ("POST","escritorios/nada/encender",None),("POST","escritorios/nada/apagar",{}),("POST","escritorios",{}),("DELETE","escritorios/nada",None),("POST","grupo",{}),("POST","personas/bloque",{}),("POST","tareas",{}),
    ("PUT","tareas/nada/archivos?nombre=a",b"hola"),("POST","plantillas",{}),("POST","discos/nada/puntos",{}),("POST","acceso/avisos",{}),("POST","aula/bloquear",{}),("POST","horarios",{}),
    ("POST","acceso/claves",{}),("POST","acceso/condiciones",{"version":1}),("POST","acceso/cuenta/correo",{"correo":""}),("POST","acceso/cuenta/correo/luego",None),("POST","acceso/mudanza/anterior",{"no":True}),
    ("POST","acceso/ajustes/local",{}),("GET","acceso/entrada",None),("GET","yo",None))
CUENTAS={"bien":"","cambiar":"cambiar=1,motivo_clave='pedida'","condiciones":"condiciones=0","mudar":"mudar=1,correo_pedido=1,correo_luego=0","inactiva":"activa=0","alumna":"rol='alumno'","cerrada":"categoria='otra'"}


async def cuentas(cliente):
    """Lo que le falta o le pasa a la cuenta de quien lleva la clave."""
    def preparar(a):
        a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
        for nombre,pon in CUENTAS.items():
            i=a.crear_persona(nombre,nombre.title(),"","docente",cifrada="externa$$")[0]
            a.hacer("UPDATE personas SET condiciones=1"+(","+pon if pon else "")+" WHERE id=?",i)
            for p in PERMISOS:
                poner(a,nombre+"-"+p,i,p)
        poner(a,"caducada",i,caduca=-1)
        poner(a,"larga"+"x"*100,1)
        poner(a,"jefa",1)
        a.ajustar("condiciones",{"activas":True,"texto":"Condiciones","version":1})
        a.ajustar("mantenimiento",{"global":False,"texto":"Volvemos pronto.","categorias":["otra"]})
        a.ajustar("correo",{"servidor":"localhost","puerto":9,"seguridad":"ninguna","usuario":"","de":"a@b.es"})
        a.ajustar("direccion","https://pupitre.example.test")
        a.ajustar("correo_obligatorio",["docente"])
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            vistos={}
            nombres=[c+"-"+p for c in CUENTAS for p in PERMISOS]+["caducada","larga"+"x"*100,"no-existe","jefa"]
            for quien in nombres:
                for metodo,ruta,cuerpo in REPRESENTAN:
                    rs=await pedir(cliente,base,quien,metodo,ruta,cuerpo)
                    if rs[0]==501:
                        continue
                    py=await pedir(cliente,original,quien,metodo,ruta,cuerpo)
                    assert py[0]==rs[0] and (rs[0]<400 and ruta!="yo" or py[1]==rs[1] or py[1] is None),(quien,metodo,ruta,py,rs)
                    assert ruta!="yo" or not rs[2] and "marca" not in rs[1],rs
                    vistos[quien,ruta]=rs[0]
            ve=lambda q: [vistos[q,r] for r in ("docentes","escritorios/nada/encender","acceso/condiciones")]
            assert ve("bien-todo")==ve("mudar-todo")==[200,404,200] and ve("bien-lectura")==[403]*3,ve("bien-todo")
            assert ve("cambiar-todo")==[403]*3 and ve("condiciones-todo")[:2]==[403,403] and ve("cerrada-lectura")==ve("cerrada-todo")==[503]*3
            assert all(ve(q)==[401]*3 for q in ("inactiva-todo","alumna-todo","caducada","no-existe"))
            # La clave va antes que la galleta y nunca se mezclan, aunque la clave no valga.
            galleta="vdi_sesion="+sesiones["admin"]
            for url in (original,base):
                for quien,estado in (("no-existe",401),("bien-lectura",403),("bien-todo",200),(None,200)):
                    assert (await pedir(cliente,url,quien,"GET","docentes",Cookie=galleta))[0]==estado,(url,quien)
                for mal,estado in (("Bearer",200),("Bearer otra",401),("bearer pup_"+"x"*100,401)):       # «Bearer» a secas no es una clave
                    assert (await pedir(cliente,url,None,"GET","docentes",Cookie=galleta,Authorization=mal))[0]==estado,(url,mal)
                s,yo,_=await pedir(cliente,url,"bien-todo","GET","yo",Cookie=galleta)
                assert yo["persona"]["usuario"]=="bien" and "marca" not in yo and "otra" not in yo
                # Sin clave, la galleta sigue pidiendo el origen y JSON.
                for tipo in ({},{"Authorization":"Basic YTpi"}):
                    assert (await pedir(cliente,url,None,"POST","acceso/sesion",{},Cookie=galleta,**tipo))[1]=={"error":"Origen no permitido."}
                    assert (await pedir(cliente,url,None,"POST","acceso/sesion",b"{}",Cookie=galleta,Origin=url,Content_Type="text/plain",**tipo))[0]==415
                    assert (await pedir(cliente,url,None,"POST","acceso/sesion",{},Cookie=galleta,Origin=url,**tipo))[0]==200
            # Python cierra con una clave la sesión de la galleta que llegue al lado. Rust no toca la que no se ha usado.
            for quien,sigue in (("bien-todo",200),(None,401)):
                s,d,c=await pedir(cliente,base,quien,"POST","salir",{},Cookie=galleta,Origin=base)
                assert s==200 and d=={"ok":True} and c
                assert (await pedir(cliente,base,None,"GET","docentes",Cookie=galleta))[0]==sigue
        # Solo cuenta como usada la que vale, aunque después se le diga que no.
        db=sqlite3.connect(datos/"portal.db")
        usadas=[{n:u is not None for n,u in x.execute("SELECT nombre,usada FROM claves_api")} for x in (a.db,db)]
        db.close()
        assert usadas[0]==usadas[1] and usadas[0]["bien-lectura"] and usadas[0]["cerrada-todo"] and not any(usadas[0][x] for x in ("caducada","inactiva-todo","alumna-lectura")),usadas


async def efectos(cliente):
    """Lo que se hace con cada clave, y cómo queda apuntado."""
    def preparar(a):
        vecinos(a)
        a.crear_persona("jefa","Jefa","","docente",cifrada="externa$$")
        a.hacer("INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla','base','todos','')")
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e'")
        for p in PERMISOS:
            poner(a,p,3,p,usada=time.time()-61)
        poner(a,"otra-ia",3,"asistente")
        poner(a,"gestora",2)
        poner(a,"jefa",1)
    motor=Falso()
    async with portales(preparar,motor) as (a,original,datos,sesiones):
        motor.vivos|={x["uuid"] for x in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'")}
        for v in {x["volumen"] for t in ("escritorios","plantillas") for x in a.todos(f"SELECT volumen FROM {t}")}-motor.discos:
            motor.nuevo(v,dentro=b"x")
        async with rust(datos) as base:
            async def quieto():
                """Python hace lo pedido por detrás. Hasta que los dos enseñen lo mismo."""
                limite=time.monotonic()+10
                while True:
                    l=[]
                    for url in (original,base):
                        d=(await pedir(cliente,url,"jefa","GET","estado"))[1]
                        l.append(sorted((e["nombre"],e["dueno"],e["estado"]) for e in d["escritorios"])+sorted((t["nombre"],t["estado"]) for t in d["plantillas"]))
                    if l[0]==l[1] and not any(x[-1] in ("creando","guardando","arrancando","parando","apagando") for x in l[0]):
                        return
                    assert time.monotonic()<limite,[z for z in zip(*l) if z[0]!=z[1]] or l[0]
                    await asyncio.sleep(.02)

            async def haz(quien,metodo,ruta,datos,estado,error=None,**mas):
                l=[await pedir(cliente,url,quien,metodo,ruta,datos,**mas) for url in (original,base)]
                assert l[0][0]==l[1][0]==estado and (estado<400 or l[0][1]==l[1][1]),(quien,metodo,ruta,datos,l)
                assert error is None or l[1][1]["error"]==error,l[1]
                await quieto()
                return [x[1] for x in l]
            nuevo=dict(nombre="Con clave",plantilla="base",ram=1024,cpu=1,red="aislada")
            await haz("lectura","POST","escritorios",nuevo,403,SIN_PERMISO)
            await haz("asistente","POST","escritorios",dict(nuevo,dueno=4),403,"Con esta clave solo se crean escritorios propios. Para el alumnado, prepara la clase y apruébala en el portal.")
            await haz("asistente","POST","escritorios",dict(nuevo,dueno=999),400)
            await haz("asistente","POST","escritorios",dict(nuevo,nombre=""),400)
            mio=await haz("asistente","POST","escritorios",nuevo,201)
            await haz("todo","POST","escritorios",dict(nuevo,nombre="Para otro",dueno=4),201)
            for i,(que,datos_) in enumerate((("encender",None),("apagar",b""),("encender",b"esto no es JSON"),("apagar",{"da":"igual"}))):
                for url,x in zip((original,base),mio):
                    s=await pedir(cliente,url,"asistente","POST",f"escritorios/{x['id']}/{que}",datos_)
                    assert s[0]==200,(i,url,s)
                await quieto()
            # Lo de otra persona: mirar y encender
            ajeno=await haz("asistente","POST","escritorios/e/apagar",None,403,AJENO)
            assert ajeno[1]["falta_permiso"]=="e",ajeno
            await haz("asistente","POST","plantillas",dict(escritorio="e",nombre="Robada"),403,AJENO)
            await haz("asistente","POST","discos/e/puntos",dict(nombre="Punto"),403,AJENO)
            await haz("asistente","POST","discos/e/puntos",b"roto",403,AJENO)
            # Con el permiso que se da en el portal, esa clave y ninguna otra, solo en ese escritorio y hasta que se retira
            for url in (original,base):
                en_persona=dict(Cookie="vdi_sesion="+sesiones["docente"],Origin=url)
                st,x,_=await pedir(cliente,url,"asistente","POST","asistente/peticiones",dict(accion="ordenes",escritorio="e",minutos=5))
                assert st==201,(url,x)
                assert (await pedir(cliente,url,"asistente","POST",f"asistente/peticiones/{x['id']}/aprobar",{}))[0]==403
                assert (await pedir(cliente,url,None,"POST",f"asistente/peticiones/{x['id']}/aprobar",{},**en_persona))[0]==200
            await haz("otra-ia","POST","discos/e/puntos",dict(nombre="Punto"),403,AJENO)
            await haz("asistente","POST","discos/e/puntos",b"roto",400,"Petición no válida.")
            await haz("asistente","POST","plantillas",dict(escritorio="e",nombre=""),400)
            await haz("asistente","POST","escritorios/e/apagar",None,200)
            await haz("asistente","POST","escritorios/e/encender",None,200)
            for url in (original,base):
                assert (await pedir(cliente,url,None,"DELETE","asistente/permisos/e",Cookie="vdi_sesion="+sesiones["docente"],Origin=url))[0]==200
            await haz("asistente","POST","escritorios/e/apagar",None,403,AJENO)
            await haz("asistente","POST","escritorios/nada/apagar",None,404)
            await haz("asistente","POST","escritorios/p/apagar",None,404)
            await haz("todo","POST","escritorios/e/apagar",None,200)
            await haz("asistente","POST","escritorios/e/encender",None,200)
            for que in ("reiniciar","forzar","restaurar","otra"):
                await haz("asistente","POST","escritorios/m/"+que,None,403,SIN_PERMISO)
            await haz("asistente","DELETE","escritorios/m",None,403,SIN_PERMISO)
            await haz("asistente","POST","plantillas",dict(escritorio="m",nombre="Con mi clave"),202)
            await haz("asistente","POST","plantillas",b"roto",400,"Petición no válida.")
            tarea=await haz("asistente","POST","tareas",dict(titulo="Con clave",carpeta="Clave",escritorios=["e"]),201)
            for url,x in zip((original,base),tarea):
                s=await pedir(cliente,url,"asistente","PUT",f"tareas/{x['id']}/archivos?nombre=hoja.txt",b"hola")
                assert s[0]==201,(url,s)
                assert (await pedir(cliente,url,"lectura","GET",f"tareas/{x['id']}"))[1]["titulo"]=="Con clave"
                assert (await pedir(cliente,url,"asistente","DELETE",f"tareas/{x['id']}"))[1]=={"error":SIN_PERMISO}
            # Cuentas
            for quien,rol,estado,dice in (("todo","alumno",403,"No tienes permiso."),("gestora","docente",201,None),("gestora","gestor",403,"No puedes crear ese tipo de cuenta."),("jefa","gestor",403,SIN_MANDO),("jefa","admin",403,SIN_MANDO),("jefa","alumno",201,None)):
                await haz(quien,"POST","personas",dict(usuario=quien+"."+rol,nombre="Nueva "+quien,grupo="",rol=rol),estado,dice)
            await haz("jefa","POST","personas/bloque",dict(ids=[4],accion="claves"),403,"Las contraseñas solo se renuevan desde el portal, no con una clave de API.")
            await haz("jefa","POST","personas/4/clave",None,403,EN_PERSONA)
            await haz("todo","POST","personas/4/sesiones",None,200)
            await haz("jefa","POST","personas/4",dict(nombre="Alumno de siempre",rol="docente"),200)
            await haz("jefa","POST","personas/2",dict(nombre="Quien ya gestionaba",rol="gestor"),200)
            await haz("jefa","POST","acceso/avisos",dict(texto="Con clave",nivel="info",para="todos"),400)
            await haz("jefa","POST","volver",None,409)
            await haz("todo","POST","acceso/sesion",None,409,"Una clave de API no tiene sesión que alargar.")
            for quien in ("todo","jefa"):
                await haz(quien,"POST","acceso/claves",dict(nombre="Otra",dias=9,permiso="todo"),403,EN_PERSONA)
            # Tampoco se asciende a quien se ha creado con ella: por ahí se colaba una cuenta que manda.
            for ruta,datos_ in (("personas/11",dict(rol="gestor")),("personas/11",dict(rol="admin"))):
                await haz("jefa","POST",ruta,datos_,403,SIN_MANDO)
            for ruta,datos_ in (("personas/csv",dict(texto="nombre;usuario;tipo\nIntrusa;intrusa;gestor\n",crear=True)),("personas/csv/cambios",dict(texto="usuario;tipo\njefa;gestor\n",aplicar=True))):
                for url in (original,base):
                    s,d,_=await pedir(cliente,url,"jefa","POST",ruta,datos_)
                    assert s in (200,201) and [f["error"] for f in d["fallos"]]==[SIN_MANDO] and not d.get("creadas") and not d.get("hechos"),(url,d)
            await igual(cliente,original,base,sesiones,"admin","POST","personas/11",dict(rol="gestor"),200)
            # Si el escritorio cambia de manos, la clave limitada deja de valer para él.
            await haz("asistente","POST","escritorios/m/encender",None,200)
        with sqlite3.connect(datos/"portal.db") as db:
            con=[db.execute("SELECT count(*) FROM registro WHERE llave IS NOT NULL").fetchone()[0],db.execute("SELECT DISTINCT llave FROM registro WHERE llave IS NOT NULL ORDER BY 1").fetchall()]
        db.close()
        assert con[0]>12 and [x[0] for x in con[1]]==["asistente (…ente)","gestora (…tora)","jefa (…jefa)","todo (…todo)"],con
        comparar(a,datos,("SELECT nombre,dueno,creador,estado FROM escritorios ORDER BY nombre,dueno","SELECT nombre,dueno,estado FROM plantillas ORDER BY nombre","SELECT id,usuario,nombre,rol,activa FROM personas ORDER BY id",
                          "SELECT nombre,final,persona,permiso,usada>unixepoch()-60 FROM claves_api ORDER BY nombre","SELECT titulo,autor FROM tareas ORDER BY titulo","SELECT ruta,tamano FROM tarea_archivos ORDER BY ruta",
                          "SELECT persona,count(*) FROM sesiones GROUP BY persona ORDER BY persona"))


async def abiertas(cliente):
    """Con una clave también se abren la pantalla, el sonido y los avisos, y se cortan si la clave deja de valer."""
    def preparar(a):
        vecinos(a)
        for n in ("revocada","degradada","cuenta","sana"):
            i=3 if n in ("revocada","sana") else a.crear_persona(n,n.title(),"","gestor",cifrada="externa$$")[0]
            poner(a,n,i,usada=time.time()-(58 if n=="sana" else 61))       # la sana se apunta otra vez por seguir abierta
        for p in PERMISOS[:2]:
            poner(a,p,3,p)
        poner(a,"breve",3,caduca=6)
    async with aulas(cliente,preparar,("e","m"),Motor(),Cruda,("SELECT persona,escritorio FROM conexiones ORDER BY id","SELECT nombre,usada>unixepoch()-30 FROM claves_api ORDER BY nombre")) as x:
        def ficha(n): return {"Authorization":"Bearer "+clave(n)}

        async def abre(n,i,que,**h):
            return [await cliente.ws_connect(url+f"/api/escritorios/{i}/{que}",headers={**ficha(n),**({"Origin":url} if h.get("origen") else {})}) for url in x.urls]

        async def niega(n,i,que,estado,**h):
            for url in x.urls:
                try:
                    await cliente.ws_connect(url+f"/api/escritorios/{i}/{que}",headers={**ficha(n),**{k:v.format(url) for k,v in h.items()}})
                    raise AssertionError((n,i,que,url))
                except aiohttp.WSServerHandshakeError as e:
                    assert e.status==estado,(n,i,que,url,e.status)
        # La pantalla no pide origen. El sonido y los avisos, sí: así los hizo Python.
        for n in PERMISOS[:2]:
            for que in ("pantalla","sonido","aula"):
                await niega(n,"m",que,403,Origin="{}")
        for que in ("sonido","aula"):
            await niega("sana","m",que,403)
            await niega("sana","m",que,403,Origin="http://ajeno.test")
        await niega("no-existe","m","pantalla",401,Cookie="vdi_sesion="+x.sesiones["docente"])
        await niega("sana","nada","pantalla",404)
        vivas={}
        for n in ("breve","revocada","degradada","cuenta","sana"):
            vivas[n,"pantalla"]=await abre(n,"e","pantalla")
            for ws in vivas[n,"pantalla"]:
                await ws.send_bytes(HOLA)
            if n in ("sana","revocada"):
                vivas[n,"aula"]=await abre(n,"m","aula",origen=True)
        vivas["sana","sonido"]=await abre("sana","m","sonido",origen=True)
        cerradas={}
        async def oye(k,ws):
            while (await ws.receive()).type not in CERRADA:
                pass
            cerradas.setdefault(k,[]).append(ws.close_code)
        oyentes=[asyncio.create_task(oye(k,ws)) for k,l in vivas.items() for ws in l]
        await x.pide("docente","DELETE",f"acceso/claves/{1}",None,200)
        await x.pide("admin","POST","personas/11",dict(rol="alumno"),200)
        await x.pide("admin","POST","personas/12",dict(activa=False),200)
        caen={(n,"pantalla") for n in ("breve","revocada","degradada","cuenta")}|{("revocada","aula")}
        await espera(lambda: all(len(cerradas.get(k,()))==2 for k in caen),14,lambda: cerradas)
        assert set(cerradas)==caen,cerradas
        for n in ("breve","revocada","degradada","cuenta"):
            await niega(n,"e","pantalla",401)
        async def apuntada():
            limite=time.monotonic()+8
            while True:
                l=[(await pedir(cliente,url,None,"GET","acceso/claves",Cookie="vdi_sesion="+x.sesiones["docente"]))[1] for url in x.urls]
                if all(any(k["nombre"]=="sana" and time.time()-k["usada"]<30 for k in (y["claves"] if isinstance(y,dict) else y)) for y in l):
                    return
                assert time.monotonic()<limite,l
                await asyncio.sleep(.1)
        await apuntada()
        for k in set(vivas)-caen:
            for ws in vivas[k]:
                await ws.close()
        await asyncio.gather(*oyentes)
        assert [f["llave"] for f in x.a.todos("SELECT llave FROM registro WHERE que LIKE 'Abre la pantalla%' ORDER BY rowid")]==["breve (…reve)","revocada (…cada)","degradada (…dada)","cuenta (…enta)","sana (…sana)"]


async def limpieza(cliente):
    """Las claves caducadas hace más de un mes y las fichas caducadas se van solas, como en Python."""
    dia=86400
    def preparar(a):
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('p','P','vdi-p','lista',0)")
        for nombre,caduca in (("vale",dia),("reciente",-29*dia),("vieja",-31*dia)):
            poner(a,nombre,3,"todo",caduca)
        for nombre,caduca in (("vale",dia),("vieja",-1)):
            a.hacer("INSERT INTO fichas VALUES(?,'clave',4,'{}',?)",nombre,time.time()+caduca)
    async with portales(preparar) as (a,_,datos,sesiones):
        a.hacer("DELETE FROM fichas WHERE caduca<?",time.time())        # lo que hace `tarea` de vdi/partes/acceso.py
        a.hacer("DELETE FROM claves_api WHERE caduca<?",time.time()-30*dia)
        quedan=["SELECT nombre FROM claves_api ORDER BY 1","SELECT huella FROM fichas ORDER BY 1"]
        py=[[f[0] for f in a.db.execute(q)] for q in quedan]
        assert py==[["reciente","vale"],["vale"]],py
        async with rust(datos) as base:
            # Eliminar algo adelanta el repaso, que si no pasa cada medio minuto.
            async with cliente.delete(base+"/api/plantillas/p",headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                assert r.status==200,await r.text()
            limite=time.monotonic()+40
            while True:
                _,l,_=await pedir(cliente,base,None,"GET","acceso/claves",Cookie="vdi_sesion="+sesiones["docente"])
                l=l["claves"] if isinstance(l,dict) else l
                if sorted(k["nombre"] for k in l)==py[0]:
                    break
                assert time.monotonic()<limite,l
                await asyncio.sleep(.1)
        db=sqlite3.connect(datos/"portal.db")          # la de Rust se lee una vez parado
        try:
            assert [[f[0] for f in db.execute(q)] for q in quedan]==py
        finally:
            db.close()


PARTES=(matriz,cuentas,efectos,abiertas,limpieza)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0)) as cliente:
        for f in PARTES:
            if not sys.argv[2:] or f.__name__ in sys.argv[2:]:
                antes=time.monotonic()
                await f(cliente)
                print(f.__name__,round(time.monotonic()-antes,1),"s")


if __name__=="__main__":
    asyncio.run(principal())
