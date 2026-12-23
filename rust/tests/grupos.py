"""Administración por categoría, reparto docente y referencias de un grupo."""
import asyncio
from contextlib import closing
import json
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.almacen import EXTERNA


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.crear_persona("ajena","Ajena","A","docente",categoria="otra",cifrada=EXTERNA)
    a.hacer("INSERT INTO grupos VALUES('otra','A','Fuera')")
    a.hacer("INSERT INTO docencia VALUES(5,'A')")
    a.hacer("INSERT INTO docencia_externa VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios VALUES(4,'Otra materia')")
    a.hacer("INSERT INTO compartido VALUES('plantilla','prueba','grupo','general/A')")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/A',?)",'{"personas":5}')
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/Lleno',?)",'{"personas":0}')
    a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,creado,activo) VALUES('Horario',1,'grupo','general/A','[]',1,0)")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,clase) VALUES('d','Clase',1,'general',1,'general/A/p')")
    a.hacer("INSERT INTO despliegue_para VALUES('d','grupo','general/A')")
    a.hacer("INSERT INTO maquinas_pedidas(id,titulo,tipo,valor,para,categoria,creado) VALUES('m','Trabajo','grupo','general/A','A','general',1)")
    a.hacer("INSERT INTO examenes(id,titulo,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado) VALUES('e','E','Jefa','grupo','general/A','A',9999999999,60,'{}','nada',1)")
    a.hacer("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,autor,creado) VALUES('prueba','general','A','alumno',9999999999,5,1,1)")
    a.hacer("INSERT INTO lti_plataformas(id,nombre,activa,emisor,cliente,ajustes,categoria,creado) VALUES('p','Centro',0,'emisor','cliente','{}','general',1)")
    a.hacer("INSERT INTO lti_cursos(plataforma,contexto,nombre,grupo) VALUES('p','1','Clase','A')")
    a.hacer("INSERT INTO lti_puestos VALUES('p',4,'secundarios','A')")
    a.hacer("INSERT INTO lti_identidades(plataforma,sub,persona,creada,cuando) VALUES('p','alumna',4,1,1)")
    a.hacer("INSERT INTO lti_miembros VALUES(1,4,'alumno')")
    a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,creado) VALUES('Red','grupo',4,'general','A','prueba',1)")
    a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,creado,activo) VALUES('Grupo',4,'grupo','general/A','[]',1,0)")
    a.hacer("INSERT INTO compartido VALUES('plantilla','otra','persona','4')")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','base','lista',0)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue,pieza) VALUES('e','E',4,'base','u','antes',1024,1,'aislada','apagado',0,'d','p')")
    a.hacer("INSERT INTO codocentes VALUES('d',4)")
    a.hacer("INSERT INTO tareas(id,titulo,carpeta,autor,despliegue,creado,limite,recoge) VALUES('t','Título','Carpeta',4,'d',4000000000,100,1)")
    a.hacer("INSERT INTO despliegue_para VALUES('d','persona','4')")
    a.hacer("UPDATE despliegues SET dueno=4")
    for inicio in (1,4000000000,4000086400):
        a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','r','Aula',4,'general','grupo','general/A',1,?,?,1,0)",inicio,inicio+60)
    for i,atributo in enumerate(("", "varias")):
        ajustes=dict(categoria="general",categoria_atributo=atributo,grupo="a",reglas=[dict(grupo="Á"),dict(grupo="B")])
        a.hacer("INSERT INTO proveedores VALUES(?,'ldap','Prueba',0,?,1)",str(i),json.dumps(ajustes))


async def prueba(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(ruta,d,estado=200,rol="gestor"):
                return await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,estado)
            await post("categorias",dict(nombre="Nuevo"),403)
            await post("categorias",dict(nombre="Institut Ñ",detalle="Turno"),201,"admin")
            await post("categorias",dict(nombre="Institut n"),409,"admin")
            await post("categorias/institut-n",dict(nombre="Institut Nou"),200,"admin")
            await post("categorias",dict(nombre="Institut Ñ"),201,"admin")
            await post("grupos",dict(nombre="A",categoria="otra"),404)
            await post("grupos",dict(nombre="Robótica",detalle="Tardes"),201)
            await post("grupos",dict(nombre="robotica"),409)
            await post("grupos",dict(nombre="Otra materia"),409)
            await post("grupos/docentes",dict(nombre="A",personas=[3,3]))
            for ids in ([4],[5],[True],[3,5],None,[3]*501):
                await post("grupos/docentes",dict(nombre="A",personas=ids),400)
            await post("grupos/docentes",dict(nombre="A",personas=[]),403,"docente")
            await post("grupos/editar",dict(nombre="A",nuevo="robotica"),409)
            await post("grupos/editar",dict(nombre="A",nuevo="Música 1A"))
            await post("grupos/mover",dict(nombre="Música 1A",destino="Lleno"),409)
            for ruta,rol in (("categorias","gestor"),("categorias","admin"),("grupos","admin"),("personas","docente")):
                await igual(cliente,original,base,sesiones,rol,"GET",ruta,estado=200)
            await post("grupos/mover",dict(nombre="Música 1A",destino="robotica"))
            await igual(cliente,original,base,sesiones,"admin","GET","grupos",estado=200)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            for tabla in ("categorias","grupos","personas","docencia","docencia_externa","secundarios","accesos",
                          "horarios","cuotas","inscripciones","compartido","despliegues","despliegue_para",
                          "lti_cursos","lti_puestos","examenes","maquinas_pedidas"):
                sql=f"SELECT * FROM {tabla} ORDER BY rowid"
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],tabla
            def reglas(bd):
                return [json.loads(r[0]) for r in bd.execute("SELECT ajustes FROM proveedores ORDER BY id")]
            assert reglas(db)==reglas(a.db)
            assert db.execute("SELECT grupo FROM personas WHERE id=5").fetchone()==("A",)
            assert db.execute("SELECT grupo FROM personas WHERE id=4").fetchone()==("Robótica",)
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


async def editar(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def cambiar(pid,d,cod=200,rol="gestor"):
                await igual(cliente,original,base,sesiones,rol,"POST",f"personas/{pid}",d,cod)
            await cambiar(4,{},403,"docente")
            await cambiar(4,dict(nombre="  Ana  Gil ",rol="docente",docencia=["a","B","B"],secundarios=["A","Otra materia"]))
            for pid,d,cod in [(1,{},404),(2,{},409),(5,{},404),(4,dict(rol="gestor"),403),
                              (4,dict(categoria="otra"),403),(4,dict(clave="x"),400),(4,dict(activa="no"),400),
                              (4,dict(rol=["admin"]),403),(4,dict(grupo=7),400),(4,dict(grupo="Lleno"),409),
                              (4,dict(docencia=["x"]*31),400),(4,dict(secundarios=[""]),400)]:
                await cambiar(pid,d,cod)
            await cambiar(4,dict(categoria="otra",docencia=[""]),400,"admin")
            await igual(cliente,original,base,sesiones,"admin","GET","personas",estado=200)
            await cambiar(4,dict(categoria="otra",rol="alumno"),200,"admin")
            await cambiar(4,{},404)
            await cambiar(4,dict(activa=False),200,"admin")
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=401)
            await cambiar(4,dict(activa=True,grupo="a"),200,"admin")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for tabla in ("personas","docencia","secundarios","compartido","redes","horarios","escritorios","codocentes","tareas","despliegue_para","despliegues","reservas","lti_miembros","lti_puestos","lti_identidades"):
                sql=f"SELECT * FROM {tabla} ORDER BY 1,2"
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],tabla
            assert db.execute("SELECT dueno FROM redes").fetchone()==(2,)
            assert db.execute("SELECT dueno,despliegue,pieza FROM escritorios").fetchone()==(4,None,None)
            assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


async def quitar(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(d,cod,rol="gestor"):
                await igual(cliente,original,base,sesiones,rol,"POST","grupos/borrar",d,cod)
            await post(dict(nombre="A"),403,"docente")
            await post(dict(nombre="A",categoria="otra"),404)
            await post(dict(nombre="A",cuentas=True),400)
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            async with cliente.post(base+"/api/grupos/borrar",headers=h,json=dict(nombre="A",cuentas=True,confirma="A")) as r:
                assert r.status==501
            await post(dict(nombre="A"),202)
            await post(dict(nombre="A"),404)
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"admin","GET","grupos",estado=200)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            for tabla in ("personas","escritorios","redes","grupos","docencia","docencia_externa","secundarios","cuotas",
                          "horarios","reservas","examenes","compartido","despliegues","despliegue_para","lti_puestos",
                          "lti_cursos","inscripciones","maquinas_pedidas","proveedores"):
                sql=f"SELECT * FROM {tabla} ORDER BY rowid"
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],tabla
            sql="SELECT persona,texto FROM recados ORDER BY id"
            assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)]
            assert db.execute("SELECT COUNT(*) FROM recados").fetchone()==(1,)
            assert db.execute("SELECT grupo FROM personas WHERE id=4").fetchone()==("",)
            assert db.execute("SELECT dueno FROM escritorios").fetchone()==(4,)


async def fallo(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            async with cliente.post(base+"/api/grupos/editar",headers=h,json=dict(nombre="A",nuevo="Otro")) as r:
                assert r.status==500
            async with cliente.post(base+"/api/grupos/borrar",headers=h,json=dict(nombre="A")) as r:
                assert r.status==500
            h["Cookie"]="vdi_sesion="+sesiones["admin"]
            async with cliente.post(base+"/api/personas/4",headers=h,json=dict(categoria="otra")) as r:
                assert r.status==500
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"admin","GET","grupos",estado=200)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT dueno FROM redes").fetchone()==(4,)
            assert db.execute("SELECT COUNT(*) FROM reservas").fetchone()==(3,)
            assert db.execute("SELECT COUNT(*) FROM recados").fetchone()==(0,)
            assert db.execute("SELECT despliegue FROM escritorios").fetchone()==("d",)
            assert db.execute("SELECT persona FROM lti_miembros").fetchone()==(4,)
            assert db.execute("SELECT categoria FROM personas WHERE id=4").fetchone()==("general",)
            assert db.execute("SELECT clase FROM despliegues").fetchone()==("general/A/p",)
            assert db.execute("SELECT nombre FROM examenes").fetchone()==("A",)
            assert registro(db)==registro(a.db)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
        await editar(cliente)
        await quitar(cliente)
        await fallo(cliente)


asyncio.run(principal())
