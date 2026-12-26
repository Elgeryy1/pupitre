"""Despliegues: crear, órdenes en bloque, visibilidad, personas, equipos y borrado, frente a Python."""
import asyncio
from contextlib import closing
import gc
import json
import re
import sqlite3

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust
from vdi.partes.examen import PERMISOS, Modulo as Examen

DE_PASO="('creando','arrancando','restaurando','borrando','apagando','desechando','esperando')"
PIEZA=dict(nombre="Aula",plantilla="debian13xfce",ram=1024,cpu=1,red="aislada")
GRUPO=dict(con="grupo",valor="general/A")
FICHA=re.compile(r"/enlace#[\w-]{43}")


class Motor(Falso):
    def __init__(self):
        super().__init__()
        self.nuevo("vdi-base")


def persona(n):
    return dict(con="persona",valor=n)


def gente(a):
    preparar(a)     # 5 ajena, de otra categoría, y 6 libre, del grupo A
    a.hacer("DELETE FROM escritorios")
    a.hacer("UPDATE personas SET grupo='' WHERE id=3")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("mia","Mia","","docente",cifrada="externa$$")          # 7
    a.crear_persona("sec","Sec","C","alumno",cifrada="externa$$")          # 8, con A de secundario
    a.crear_persona("baja","Baja","A","alumno",cifrada="externa$$")        # 9
    a.hacer("INSERT INTO secundarios(persona,grupo) VALUES(8,'A')")
    a.hacer("UPDATE personas SET activa=0 WHERE id=9")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")


def despliegue(a,i,dueno=3,para=(("grupo","general/A"),),piezas=("z",),codocentes=(),categoria="general"):
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES(?,?,?,?,1)",i,i.upper(),dueno,categoria)
    for con,valor in para:
        a.hacer("INSERT INTO despliegue_para VALUES(?,?,?)",i,con,valor)
    for n,z in enumerate(piezas):
        a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES(?,?,?,'debian13xfce',1024,1,'aislada',?)",i+z,i,(i+z).upper(),n)
    for q in codocentes:
        a.hacer("INSERT INTO codocentes VALUES(?,?)",i,q)


def escritorio(a,i,dueno,d,z,estado="apagado"):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,despliegue,pieza) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada',?,0,'linux',?,?)",
            i,i,dueno,i,"vdi-"+i,estado,d,z)


def meter(a,tabla,**valores):
    """Una fila con cero en lo obligatorio que no se dice."""
    for f in a.db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if f["notnull"] and f["dflt_value"] is None:
            valores.setdefault(f["name"],0)
    a.hacer(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?'*len(valores))})",*valores.values())


async def quieto(a):
    """Python termina después de responder."""
    for _ in range(600):
        if not a.servicio.ocupados and not a.uno(f"SELECT 1 FROM escritorios WHERE estado IN{DE_PASO} UNION SELECT 1 FROM despliegues WHERE borrando=1"):
            return
        await asyncio.sleep(.02)
    raise AssertionError(a.todos("SELECT id,estado,aviso FROM escritorios"))


TABLAS=("SELECT d.nombre,d.detalle,d.dueno,d.categoria,d.visible,d.restaurable,d.borrando,d.clase,d.borra FROM despliegues d ORDER BY d.nombre",
    "SELECT d.nombre,z.nombre,z.plantilla,z.ram,z.cpu,z.red FROM despliegue_piezas z JOIN despliegues d ON d.id=z.despliegue ORDER BY 1,z.creado",
    "SELECT d.nombre,x.con,x.valor FROM despliegue_para x JOIN despliegues d ON d.id=x.despliegue ORDER BY 1,2,3",
    "SELECT d.nombre,x.persona FROM codocentes x JOIN despliegues d ON d.id=x.despliegue ORDER BY 1,2",
    "SELECT z.nombre,z.despliegue IS NULL,o.persona FROM despliegue_ocultos o JOIN despliegue_piezas z ON z.id=o.pieza ORDER BY 1,3",
    "SELECT d.nombre,z.nombre,e.nombre,e.dueno,e.creador,e.plantilla,e.ram,e.cpu,e.red,e.estado,e.aviso,e.generacion,e.apagar_tras,e.detalle,e.encendido IS NULL,e.tocado IS NULL FROM escritorios e LEFT JOIN despliegues d ON d.id=e.despliegue LEFT JOIN despliegue_piezas z ON z.id=e.pieza ORDER BY 1,2,3,4,e.estado",
    "SELECT tipo,nombre,dueno,quien,quien_nombre FROM papelera ORDER BY 1,2,3",
    "SELECT ambito,objeto,persona FROM horarios ORDER BY id",
    "SELECT persona,titulo,abierto FROM usos ORDER BY 1,2,3",
    "SELECT e.nombre,e.dueno,l.quien,l.caduca IS NULL FROM enlaces l JOIN escritorios e ON e.id=l.escritorio ORDER BY 1,2")


def mismas(a,datos):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        for sql in TABLAS:
            py,rs=[tuple(f) for f in a.db.execute(sql)],db.execute(sql).fetchall()
            assert py==rs,(sql,py,rs)
        assert registro(db)==registro(a.db),[x for x in zip(registro(a.db),registro(db)) if x[0]!=x[1]]
        py,rs=([json.loads(x) for x, in d.execute("SELECT datos FROM despliegue_piezas ORDER BY nombre,creado")] for d in (a.db,db))
        assert py==rs,(py,rs)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def crudo(cliente,url,sesiones,rol,m,r,d=None):
    async with cliente.request(m,url+"/api/"+r,headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]},json=d) as x:
        return x.status,await x.json()


async def crear(cliente,original,base,sesiones,rol,d):
    """Las claves son al azar: se devuelven las dos y se compara el resto."""
    (e,py),(f,rs)=[await crudo(cliente,u,sesiones,rol,"POST","despliegues",d) for u in (original,base)]
    assert e==f==201,(d,e,py,f,rs)
    ids=py.pop("id"),rs.pop("id")
    assert all(re.fullmatch("[a-f0-9]{12}",i) for i in ids) and py==rs,(d,py,rs)
    return ids,py


async def altas(cliente):
    """Crear: destinatarios, datos no válidos y cuotas."""
    def inicio(a):
        gente(a)
        a.hacer("INSERT INTO docencia VALUES(3,'C')")
        a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/C',?)",'{"escritorios":0}')
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",'{"despliegues":3,"en_despliegue":4,"gente_despliegue":3}')
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            bueno=dict(nombre=" Taller  uno ",detalle="Para  hoy",para=[GRUPO],piezas=[PIEZA])
            async def no(d,s=400,rol="docente"):
                return await igual(cliente,original,base,sesiones,rol,"POST","despliegues",d,s)
            await no(bueno,403,"alumno")
            await igual(cliente,original,base,sesiones,None,"POST","despliegues",bueno,401)
            for x in ({},dict(nombre=None),dict(nombre=" "),dict(nombre=5),dict(nombre="a"*51),dict(detalle=5),dict(detalle="a"*201),dict(para=[]),dict(para=None),dict(para=[GRUPO]*201),
                      *(dict(para=[y]) for y in (None,"x",[],{},dict(con="sin",valor="4"),dict(con="grupo",valor="general/B"),dict(con="grupo",valor="otra/A"),dict(con="grupo",valor="general/"),
                                                dict(con="grupo",valor="general"),dict(con="grupo",valor=4),persona("x"),persona("5"),persona(7),persona(999),persona(-4),persona("4"*12),persona(None),persona(True))),
                      dict(para=[GRUPO,persona(5)]),dict(piezas=None),dict(piezas=[]),dict(piezas=[PIEZA]*7),dict(piezas=["x"]),
                      *(dict(piezas=[PIEZA,{**PIEZA,**y}]) for y in (dict(ram=1000),dict(ram="1024"),dict(cpu=0),dict(cpu=5),dict(red="otra"),dict(red=None),dict(plantilla=None),dict(plantilla="nada"),
                                                                     dict(plantilla="base"),dict(plantilla="sin-plantilla"),dict(nombre="a"*41),dict(nombre=7),dict(detalle="ñ"*3400))),
                      # Varios a la vez: manda el primero que se comprueba.
                      dict(nombre="",para=[],piezas=[]),dict(detalle=5,para=[]),dict(para=[],piezas=[]),dict(piezas=[{**PIEZA,"ram":1,"plantilla":"nada","nombre":"a"*41}]),
                      dict(piezas=[{**PIEZA,"plantilla":"nada","nombre":"a"*41}])):
                await no({} if x=={} else {**bueno,**x})
            _,x=await crear(cliente,original,base,sesiones,"docente",bueno)
            assert x["hechos"]==2 and len(x["fallos"])==1,x        # el grupo C, el de sec, no admite más
            await quieto(a)
            await no({**bueno,"piezas":[PIEZA]*2},409)             # seis escritorios
            await crear(cliente,original,base,sesiones,"docente",dict(nombre="Solo una",para=[persona("4"),persona(4)],visible=False,restaurable=False,encender=True,
                piezas=[{**PIEZA,"nombre":"","ram":1024.0,"apagar_tras":60,"detalle":"Aquí"},{**PIEZA,"nombre":"Otro","cpu":2,"dueno":1,"grupo":"X","nombres":["a"]}]))
            await quieto(a)
            _,x=await crear(cliente,original,base,sesiones,"docente",{**bueno,"nombre":"Vacío","detalle":None,"para":[persona(8)],"visible":0})
            assert x["hechos"]==0,x
            await no(bueno,409)                                    # el cuarto
            await crear(cliente,original,base,sesiones,"gestor",dict(nombre="De gestión",para=[GRUPO,persona(7)],piezas=[{**PIEZA,"plantilla":"base"}]))
            await no(dict(nombre="x",para=[persona(5)],piezas=[PIEZA]),400,"gestor")
            await crear(cliente,original,base,sesiones,"admin",dict(nombre="De otra",para=[dict(con="grupo",valor="otra/B")],piezas=[PIEZA]))
            await crear(cliente,original,base,sesiones,"admin",dict(nombre="Mezcla",para=[persona(5),persona(4)],piezas=[PIEZA]))
            await quieto(a)
        mismas(a,datos)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT categoria FROM despliegues WHERE nombre='De otra'").fetchone()==("otra",)
            # Lo que no se pudo dar no deja restos.
            for tabla in ("tarjetas","usa"):
                assert not db.execute(f"SELECT 1 FROM {tabla} WHERE escritorio NOT IN(SELECT id FROM escritorios)").fetchall(),tabla


def montaje(a):
    gente(a)
    despliegue(a,"d1",piezas=("z","y"),codocentes=(7,))
    despliegue(a,"d2",dueno=7,para=(("persona","4"),))
    despliegue(a,"d3",dueno=2,para=(("persona","4"),),codocentes=(3,))
    despliegue(a,"d4",dueno=1,para=(("grupo","otra/B"),),categoria="otra")
    despliegue(a,"d5",para=(("persona","4"),))
    despliegue(a,"d6",para=(("persona","4"),("persona","5")))              # con gente de otra: gestión no llega
    escritorio(a,"mezcla",5,"d6","d6z")
    a.hacer("UPDATE despliegues SET visible=0 WHERE id='d5'")
    a.hacer("INSERT INTO horarios(nombre,ambito,objeto,persona,encender,apagar,dias,activo,creado) VALUES('h','despliegue','d1',3,'','23:59','0',0,0),('h','despliegue','d1',2,'','23:59','0',0,0)")


async def acciones(cliente):
    async with portales(montaje,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol,r,d=None,s=200):
                x=await igual(cliente,original,base,sesiones,rol,"POST","despliegues/"+r,{} if d is None else d,s)
                await quieto(a)
                return x
            # Quién llega
            for rol,r,s in (("alumno","d1/faltan",403),("docente","d2/faltan",404),("docente","d4/editar",404),("gestor","d4/faltan",404),("gestor","d6/faltan",404),
                            ("docente","nada/faltan",404),("docente","d1/nada",404),("docente","d2/nada",404),("docente","d3/codocentes",403),("docente","d3/dueno",403),("docente","d2/dueno",404)):
                await pedir(rol,r,s=s)
            for rol,i,s in (("alumno","d1",403),("docente","d2",404),("docente","d3",403),("gestor","d6",404),("admin","nada",404)):
                await igual(cliente,original,base,sesiones,rol,"DELETE","despliegues/"+i,None,s)
            for rol in ("docente","gestor","admin"):
                assert len((await pedir(rol,"d1/faltan",dict(ver=True)))["faltan"])==6
            # Crear los que faltan y órdenes en bloque
            assert (await pedir("docente","d1/faltan"))["hechos"]==6
            assert (await pedir("docente","d1/faltan",dict(encender=True)))["hechos"]==0
            assert (await pedir("docente","d3/faltan",dict(encender=True)))["hechos"]==1       # como codocente
            for que in ("encender","apagar","forzar","restaurar"):
                for q,s in ((4,200),(5,404),("4",404),(True,404),(None,404),(999,404)):
                    await pedir("docente","d1/"+que,dict(persona=q),s)
            for que in ("encender","encender","restaurar","apagar","apagar","encender","forzar","restaurar"):
                await pedir("docente","d1/"+que)
            # Visibilidad
            for d,s in ((dict(visible=False),200),(dict(visible=True,persona=4),200),(dict(visible=True),200),(dict(visible=False,persona=6,pieza="d1y"),200),
                        (dict(visible=False,persona=8),200),(dict(visible=True,pieza="d1y"),200),(dict(visible=False,persona=4,pieza="otra"),200),
                        (dict(visible=False,persona=5),404),(dict(visible=1),200),(dict(visible=False,persona="4"),404)):
                await pedir("docente","d1/ver",d,s)
            await pedir("docente","d5/ver",dict(visible=True,persona=4))
            await pedir("docente","d1/encender")
            assert (await pedir("docente","d1/ver",dict(visible=False,persona=4,pieza="d1z",parar=True)))["hechos"]==1
            assert (await pedir("docente","d1/ver",dict(visible=False,parar=True)))["hechos"]==4       # el sexto no llegó a iniciarse: dos en marcha por persona
            # Datos
            for d,s in ((dict(nombre=""),400),(dict(nombre="x",detalle=4),400),(dict(nombre="",detalle=4),400),(dict(nombre="D1  bis",detalle=" Uno "),200),(dict(nombre="D1",restaurable=True),200)):
                await pedir("docente","d1/editar",d,s)
            # Enlaces
            for d,s in ((dict(dias=0),400),(dict(dias="7"),400),(dict(dias=True),400),(dict(dias=366),400)):
                await pedir("docente","d1/enlaces",d,s)
            for d,n in ((dict(nuevos=True,dias=7),6),(dict(nuevos=True),0),({},6)):
                res=[await crudo(cliente,u,sesiones,"docente","POST","despliegues/d1/enlaces",d) for u in (original,base)]
                for _,x in res:
                    assert len(x["filas"])==n==len({f["enlace"] for f in x["filas"]}) and all(FICHA.fullmatch(f.pop("enlace")) for f in x["filas"]),x
                    x["filas"].sort(key=lambda f:sorted(f.items()))
                assert res[0]==res[1],res
            # Personas
            for d in ({},dict(para=[persona(5)]),dict(para=[dict(con="grupo",valor="general/C")])):
                await pedir("docente","d1/anadir",d,400)
            for q,s in ((6,200),(6,200),(None,404),("4",404),(5,404)):
                await pedir("docente","d1/quitar",dict(persona=q),s)
            assert (await pedir("docente","d1/faltan"))["hechos"]==0
            assert (await pedir("docente","d1/anadir",dict(para=[GRUPO])))["hechos"]==0
            assert (await pedir("docente","d1/anadir",dict(para=[persona(6)])))["hechos"]==2
            assert (await pedir("gestor","d2/anadir",dict(para=[GRUPO],encender=True)))["hechos"]==2
            # Codocentes y dueño
            for d,s in (({},400),(dict(personas="7"),400),(dict(personas=[True]),400),(dict(personas=[7]*31),400),(dict(personas=[4]),400),(dict(personas=[5]),400),(dict(personas=[999]),400),
                        (dict(personas=[7,7,3]),200),(dict(personas=[]),200),(dict(personas=[2,7]),200)):
                await pedir("docente","d1/codocentes",d,s)
            for rol,q,s in (("docente",4,400),("docente",None,400),("docente","7",400),("docente",True,400),("docente",999,400),("docente",7,200),("docente",3,404),("gestor",3,200)):
                await pedir(rol,"d1/dueno",dict(persona=q),s)
            await pedir("admin","d4/dueno",dict(persona=3))
            # Al nuevo dueño no le llega el grupo de otra categoría
            await pedir("docente","d4/faltan")
            # Equipos
            for x in (dict(ram=5),dict(plantilla="base"),dict(nombre="a"*41)):
                await pedir("docente","d1/pieza",{**PIEZA,**x},400)
            await pedir("docente","d1/pieza",{**PIEZA,"nombre":"Tercero"})
            await pedir("docente","d1/encender",dict(persona=4))
            for d,s in ((dict(id="nada"),404),(dict(id=5),404),(dict(PIEZA,id="d1z"),409)):
                await pedir("docente","d1/pieza",d,s)
            await pedir("docente","d1/forzar")
            for x,s in ((dict(ram=5,nombre=""),400),(dict(nombre=""),400),(dict(nombre=None),400),(dict(nombre="Cambiado",ram=2048,cpu=2,red="internet"),200)):
                await pedir("docente","d1/pieza",{**PIEZA,**x,"id":"d1z"},s)
            for z,s in (("nada",404),(None,404),("d1y",200),("d1y",404)):
                await pedir("docente","d1/quitar-pieza",dict(pieza=z),s)
            await pedir("docente","d5/quitar-pieza",dict(pieza="d5z"),409)
            # Borrar
            await igual(cliente,original,base,sesiones,"docente","DELETE","despliegues/d1",None,202)
            await quieto(a)
            await pedir("docente","d1/faltan",s=404)
            await igual(cliente,original,base,sesiones,"admin","DELETE","despliegues/d6",None,202)
            await quieto(a)
        mismas(a,datos)


async def limites(cliente):
    """Lo que se niega a mitad: mantenimiento, examen, cuotas, docente sin el grupo y plantilla oculta."""
    def inicio(a):
        montaje(a)
        for i,q in (("uno",4),("dos",6),("tres",8)):
            escritorio(a,i,q,"d1","d1z")
        a.hacer("UPDATE escritorios SET tocado=1")
        a.hacer("INSERT INTO cuotas VALUES('persona','6',?)",'{"marcha":0}')
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",'{"en_despliegue":5}')
        despliegue(a,"d7",para=(("grupo","general/B"),))
        a.hacer("UPDATE personas SET grupo='B' WHERE id=9")
        a.hacer("UPDATE personas SET activa=1 WHERE id=9")
        despliegue(a,"d8",para=(("persona","4"),))
        a.hacer("UPDATE despliegue_piezas SET plantilla='base' WHERE id='d8z'")
        a.hacer("UPDATE plantillas SET activa=0 WHERE id='base'")
        despliegue(a,"d9",para=(("persona","4"),))
        escritorio(a,"roto",4,"d9","d9z","error")                          # no llegó a crearse: se repite desde ahí
        a.hacer("UPDATE escritorios SET plantilla='debian13xfce'")
        a.ajustar("mantenimiento",{"global":False,"texto":"","categorias":["otra"]})
        meter(a,"examenes",id="x1",titulo="Final",autor=3,estado="programado",empieza=4e9,tipo="grupo",valor="general/A",permite=json.dumps(dict.fromkeys(PERMISOS,False)|{"red":"todo"}))
        meter(a,"examen_puestos",examen="x1",escritorio="tres",persona=8,fase="dentro",fin=4e9)
        # Python lo consulta en memoria.
        next(x for x in gc.get_objects() if isinstance(x,Examen) and x.a is a).cargar()
    motor=Motor()
    for i in ("uno","dos","tres","mezcla"):
        motor.nuevo("vdi-"+i,"vdi-base")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol,r,d=None,s=200):
                x=await igual(cliente,original,base,sesiones,rol,"POST","despliegues/"+r,{} if d is None else d,s)
                await quieto(a)
                return x
            assert len((await pedir("docente","d1/encender"))["fallos"])==1
            assert (await pedir("docente","d7/faltan"))["hechos"]==0
            assert (await pedir("gestor","d7/faltan"))["hechos"]==1
            assert (await pedir("docente","d8/faltan"))["hechos"]==0
            await pedir("docente","d1/faltan",s=409)                      # serían seis
            await pedir("docente","d1/pieza",dict(PIEZA,nombre="No cabe"),409)
            assert "mantenimiento" in (await pedir("admin","d6/encender"))["fallos"][0]
            assert (await pedir("docente","d9/encender"))["hechos"]==1
            # El de un examen no se toca, y con él no se elimina ninguno.
            await pedir("docente","d1/apagar",dict(persona=8))
            assert any("examen «Final»" in x for x in (await pedir("docente","d1/restaurar"))["fallos"])
            await pedir("docente","d1/quitar",dict(persona=8),409)
            await pedir("docente","d1/quitar-pieza",dict(pieza="d1z"),409)
        mismas(a,datos)


async def corte(cliente):
    """Si falla el registro no queda nada. Un borrado a medias se termina al arrancar."""
    def inicio(a):
        montaje(a)
        escritorio(a,"uno",4,"d1","d1z")
        escritorio(a,"dos",6,"d1","d1z")
        escritorio(a,"cinco",4,"d5","d5z","listo")
        a.hacer("UPDATE despliegues SET borrando=1,borra=3 WHERE id='d5'")
    async with portales(inicio) as (_,_,datos,sesiones):
        ruta=datos/"portal.db"
        todas=(*TABLAS,"SELECT * FROM sobrantes","SELECT * FROM redes","SELECT * FROM tarjetas")
        def foto():
            with closing(sqlite3.connect(ruta)) as db:
                return [db.execute(s).fetchall() for s in todas]
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert not db.execute("SELECT 1 FROM despliegues WHERE id='d5'").fetchall()
            assert db.execute("SELECT estado,despliegue,pieza FROM escritorios WHERE id='cinco'").fetchone()==("papelera",None,None)
            assert db.execute("SELECT quien,quien_nombre FROM papelera").fetchall()==[(3,"Docente")]
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        antes=foto()
        async with rust(datos) as base:
            for r,d in (("",dict(nombre="N",para=[GRUPO],piezas=[PIEZA],encender=True)),("/d1/faltan",{}),("/d1/encender",{}),("/d1/ver",dict(visible=False)),("/d1/editar",dict(nombre="Otro")),
                        ("/d2/anadir",dict(para=[GRUPO])),("/d1/quitar",dict(persona=4)),("/d1/codocentes",dict(personas=[])),("/d1/dueno",dict(persona=7)),
                        ("/d1/pieza",PIEZA),("/d1/pieza",dict(PIEZA,id="d1z")),("/d1/quitar-pieza",dict(pieza="d1z")),("/d1/enlaces",{})):
                s,x=await crudo(cliente,base,sesiones,"gestor","POST","despliegues"+r,d)
                assert s==500,(r,s,x)
            assert (await crudo(cliente,base,sesiones,"gestor","DELETE","despliegues/d1"))[0]==500
        assert foto()==antes,[x for x in zip(antes,foto()) if x[0]!=x[1]]
        with closing(sqlite3.connect(ruta)) as db:
            db.execute("DROP TRIGGER rechazo")
        # La petición funciona y sobrevive al reinicio.
        async with rust(datos) as base:
            assert (await crudo(cliente,base,sesiones,"docente","POST","despliegues/d1/faltan",{}))[1]["hechos"]==4
        despues=foto()
        async with rust(datos) as base:
            assert (await crudo(cliente,base,sesiones,"docente","POST","despliegues/d1/faltan",dict(ver=True)))[1]=={"faltan":[]}
        assert foto()==despues


async def vuelta(cliente):
    """Lo que vuelve de la papelera recupera su sitio, salvo que no exista, se quitara a la persona o lo ocupe otro."""
    casos=(("cabe",4,"d1z",True),("ocupado",6,"d1z",False),("quitada",8,"d1y",False),("sin-pieza",4,"nada",False),("suelto",4,None,False))
    def inicio(a):
        montaje(a)
        a.hacer("INSERT INTO despliegue_para VALUES('d1','sin','8')")
        escritorio(a,"otro",6,"d1","d1z")
        for n,(i,q,z,_) in enumerate(casos,1):
            escritorio(a,i,q,"d1" if z else None,z,"papelera")
            a.hacer("INSERT INTO papelera VALUES(?,'escritorio',?,?,?,2,'Gestor',1,4000000000,'')",n,i,i,q)
    async with portales(inicio,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for n,(i,*_) in enumerate(casos,1):
                await igual(cliente,original,base,sesiones,"gestor","POST",f"papelera/{n}/restaurar",{})
        mismas(a,datos)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for i,_,z,sigue in casos:
                assert db.execute("SELECT despliegue,pieza FROM escritorios WHERE id=?",(i,)).fetchone()==(("d1",z) if sigue else (None,None)),i


async def sin_docente(cliente):
    def inicio(a):
        gente(a)
        a.hacer("INSERT INTO docencia VALUES(7,'A')")
        despliegue(a,"huerfano")
        despliegue(a,"ocupado")
        a.hacer("UPDATE personas SET activa=0 WHERE id=3")
        a.hacer("UPDATE despliegues SET dueno=7 WHERE id='ocupado'")
    async with portales(inicio,Motor()) as (a,_,datos,sesiones):
        sesiones["nuevo"] = a.abrir_sesion(7)
        async with rust(datos) as base:
            async def pedir(rol,ruta):
                return await crudo(cliente,base,sesiones,rol,"POST",ruta,{})
            s,x=await crudo(cliente,base,sesiones,"nuevo","GET","estado?pagina=despliegues")
            assert s==200 and any(d["id"]=="huerfano" for d in x["despliegues"]),x
            assert (await pedir("alumno","despliegues/huerfano/llevar"))[0]==404
            assert (await pedir("nuevo","despliegues/ocupado/llevar"))[0]==404
            resultados=await asyncio.gather(pedir("nuevo","despliegues/huerfano/llevar"),pedir("nuevo","despliegues/huerfano/llevar"))
            assert sorted(s for s,_ in resultados)==[200,404],resultados
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT dueno FROM despliegues WHERE id='huerfano'").fetchone()==(7,)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await sin_docente(cliente)
        await altas(cliente)
        await acciones(cliente)
        await limites(cliente)
        await vuelta(cliente)
        await corte(cliente)


if __name__=="__main__":
    asyncio.run(principal())
