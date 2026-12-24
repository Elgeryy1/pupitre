"""Apertura de copias de una entrega en dos almacenes de prueba."""
import asyncio
from contextlib import closing
import json
import re
import resource
import sqlite3

from solo_base import retener, Falso, igual, portales, registro, rust

RUTA="entregas/maquinas/000000000001/abrir"


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    equipo=dict(plantilla="Base",so="linux",firmware="bios",tpm=0,disco_bus="virtio",tarjeta_red="virtio",video="vga",ram=1024,cpu=2,disco2_gb=2)
    for n,grupo in enumerate(("general/A","otra/A","general/A"),1):
        a.hacer("""INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
                   VALUES(?,'Redes',3,'grupo',?,'grupo','general',1,4000000000)""",f"{n:012}",grupo)
        a.hacer("""INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,disco2,equipo,por,
                   solicitada,congelada,viva,huella,huellas,bytes,borrada) VALUES(?,?,4,'Alumno','alumno','A','e','PC',?,?,?,'alumno',20,30,0,'huella','{}',500,?)""",
                f"{n:012}",f"{n:012}",f"vdi-origen{n}",f"vdi-extra{n}",json.dumps(equipo),10 if n==3 else None)


async def copia(cliente):
    def sin_cuota(a):
        preparar(a)
        a.hacer("INSERT INTO cuotas VALUES('persona','3',?)",'{"escritorios":0,"temporales":2}')
    def sin_memoria(a):
        preparar(a)
        for i in ("a","b"):
            a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
                       VALUES(?,?,1,1,'sin-plantilla',?,?,8192,1,'aislada','listo',0)""",i,i,i,"vdi-"+i)
    for inicio in (sin_cuota,sin_memoria):
        async with portales(inicio) as (_,original,datos,sesiones):
            async with rust(datos) as base:
                await igual(cliente,original,base,sesiones,"docente","POST",RUTA,dict(temporal=True),409)
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                assert not db.execute("SELECT id FROM escritorios WHERE entrega<>''").fetchall()
    motor=Falso()
    motor.nuevo("vdi-origen1",dentro=b"original")
    motor.nuevo("vdi-extra1",dentro=b"segundo",gib=2)
    async with portales(preparar,motor) as (a,original,datos,sesiones):
        async def abrir(url,rol,d):
            h={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]}
            async with cliente.post(url+"/api/"+RUTA,headers=h,json=d) as r:
                x=await r.json()
                assert r.status==202 and re.fullmatch("[0-9a-f]{12}",x["id"]),x
                return x["id"]
        async with rust(datos) as base:
            async def no(cod,d,rol="docente",ruta=RUTA):
                await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,cod)
            await no(403,{},"alumno")
            for n,cod in ((2,404),(3,409),(4,404)):
                await no(cod,{},ruta=RUTA.replace("1/",str(n)+"/"))
            for red in ([],None,"personal"):
                await no(400,dict(red=red))
            for rol,d in (("docente",{}),("gestor",dict(red="internet"))):
                for url in (original,base):
                    i=await abrir(url,rol,d)
                    assert i==await abrir(url,rol,d)
                await no(409,dict(red="aislada" if d else "internet"),rol)
            for _ in range(250):
                if a.uno("SELECT count(*) n FROM escritorios WHERE estado='listo'")["n"]==2:
                    break
                await asyncio.sleep(.02)
            else:
                raise AssertionError(a.todos("SELECT estado,aviso FROM escritorios"))
        dbfile=datos/"portal.db"
        with closing(sqlite3.connect(dbfile)) as db:
            sql="""SELECT nombre,dueno,creador,plantilla,ram,cpu,red,estado,entrega,temporal,apagar_inactivo,so,firmware,tpm,disco_bus,
                   tarjeta_red,video,disco2_gb,detalle FROM escritorios ORDER BY dueno"""
            assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],db.execute(sql).fetchall()
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            assert len({v for r in db.execute("SELECT volumen,disco2 FROM escritorios UNION ALL SELECT disco,disco2 FROM maquinas_entregadas WHERE pedida='000000000001'") for v in r})==6
            db.execute("UPDATE escritorios SET estado='creando',encendido=NULL WHERE dueno=3")
            db.execute("UPDATE escritorios SET estado='creando',encendido=NULL,disco2='vdi-extra1' WHERE dueno=2")
            db.commit()
        async with rust(datos) as base:
            i=await abrir(base,"docente",{})
        with closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("SELECT id,estado FROM escritorios WHERE dueno=3").fetchall()==[(i,"apagado")]
            assert db.execute("SELECT estado FROM escritorios WHERE dueno=2").fetchone()==("error",)
            assert db.execute("SELECT disco,disco2 FROM maquinas_entregadas WHERE pedida='000000000001'").fetchone()==("vdi-origen1","vdi-extra1")
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def sin_segundo_disco(cliente):
    """El segundo disco nace con el primer encendido: puede no estar en la entrega. Y sin sitio no se copia nada."""
    def inicio(a):
        preparar(a)
        a.hacer("UPDATE maquinas_entregadas SET disco2='' WHERE id='000000000001'")
    async with portales(inicio) as (_,_,datos,sesiones):
        discos=datos/"discos-de-prueba"
        discos.mkdir()
        (discos/"vdi-origen1").write_bytes(b"original")
        async def abrir(base,rol="docente"):
            async with cliente.post(base+"/api/"+RUTA,headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]},json={}) as r:
                return r.status,await r.json()
        async with rust(datos) as base:
            cod,x=await abrir(base)
            assert cod==202,x
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT id,estado,disco2<>'' FROM escritorios WHERE entrega<>''").fetchall()==[(x["id"],"listo",1)]
        (discos/"vdi-origen1").unlink()
        with open(discos/"vdi-origen1","xb") as f:
            f.truncate(98*10**9)        # hueco: no ocupa nada de verdad
        # Si fallara lo que se prueba, el portal no podría escribir el hueco entero en el disco
        antes=resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE,(64*2**20,antes[1]))
        try:
            async with rust(datos) as base:
                cod,x=await abrir(base,"gestor")
                assert cod==507 and "No queda sitio" in x["error"],(cod,x)
                assert (await abrir(base,"alumno"))[0]==403
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE,antes)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT 1 FROM escritorios WHERE entrega<>'' AND dueno=2").fetchall()


async def uefi(cliente):
    def arranque(a):
        preparar(a)
        a.hacer("""UPDATE maquinas_entregadas SET nvram='vdi-variables',equipo=json_set(equipo,'$.firmware','uefi','$.tpm',1) WHERE pedida='000000000001'""")
    async with portales(arranque) as (_,_,datos,sesiones):
        ruta=datos/"portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Abre una copia%' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        for cod in (500,202):
            async with rust(datos) as base:
                h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["docente"]}
                async with cliente.post(base+"/api/"+RUTA,headers=h,json={}) as r:
                    assert r.status==cod,r.status
            with closing(sqlite3.connect(ruta)) as db:
                if cod==500:
                    for tabla in ("escritorios","usos","sobrantes"):
                        assert not db.execute("SELECT * FROM "+tabla).fetchall()
                    db.executescript("DROP TRIGGER rechazo")
                else:
                    i,v,firmware,tpm,estado=db.execute("SELECT id,nvram,firmware,tpm,estado FROM escritorios").fetchone()
                    assert v.startswith("vdi-"+i+"-") and (firmware,tpm,estado)==("uefi",1,"listo")
                assert db.execute("SELECT nvram FROM maquinas_entregadas WHERE pedida='000000000001'").fetchone()==("vdi-variables",)


async def retirar(cliente):
    maquina=RUTA.removesuffix("/abrir")
    peticion=maquina.replace("maquinas/","")
    def inicio(a):
        preparar(a)
        a.hacer("INSERT INTO lti_entregas VALUES('p','sitio','000000000001',4,'aula',1,0)")
        a.hacer("UPDATE maquinas_entregadas SET nvram='vdi-variables' WHERE id='000000000001'")
    for completa in (True,False):
        async with portales(inicio) as (a,original,datos,sesiones):
            ruta=datos/"portal.db"
            async def quitar(r,cod,rol="docente"):
                await igual(cliente,original,base,sesiones,rol,"DELETE",r,estado=cod)
            async with rust(datos) as base:
                for r in (maquina,peticion):
                    await quitar(r,403,"alumno")
                    await quitar(r[:-1]+"2",404)
                    await quitar(r[:-1]+"4",404)
                for dias,cod in ((6,400),(1096,400),(True,400),("7",400),(1095,200),(7,200)):
                    await igual(cliente,original,base,sesiones,"admin","POST","entregas/ajustes",dict(dias=dias),cod)
                await igual(cliente,original,base,sesiones,"gestor","POST","entregas/ajustes",dict(dias=7),403)
                x=await igual(cliente,original,base,sesiones,"alumno","GET",maquina,estado=200)
                assert x["se_borra"]==4000000000+7*86400,x
                for extra in ("","?maquinas=0","?maquinas=0&maquinas=1"):
                    await quitar(peticion+extra,409)
            destino=peticion+"?maquinas=1" if completa else maquina
            with closing(sqlite3.connect(ruta)) as db:
                db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
            async with rust(datos) as base:
                h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["docente"]}
                async with cliente.delete(base+"/api/"+destino,headers=h) as r:
                    assert r.status==500,r.status
            with closing(sqlite3.connect(ruta)) as db:
                assert not db.execute("SELECT * FROM sobrantes").fetchall()
                assert db.execute("SELECT pedida FROM lti_entregas").fetchall()==[("000000000001",)]
                db.executescript("DROP TRIGGER rechazo")
            async with rust(datos) as base:
                await igual(cliente,original,base,sesiones,"alumno","GET",maquina,estado=200)
                await quitar(destino,200)
                if not completa:
                    await quitar(maquina,409)
                    await igual(cliente,original,base,sesiones,"docente","POST",RUTA,{},409)
                    for url in (original,base):
                        h={"Cookie":"vdi_sesion="+sesiones["alumno"]}
                        async with cliente.get(url+"/api/"+maquina,headers=h) as r:
                            y=await r.json()
                            assert r.status==200 and y["borrada"]>0 and y=={**x,"borrada":y["borrada"],"se_borra":None},y
                    await quitar(peticion,200)
                await igual(cliente,original,base,sesiones,"alumno","GET",maquina,estado=404)
            with closing(sqlite3.connect(ruta)) as db:
                assert registro(db)==registro(a.db),(registro(db),registro(a.db))
                assert not db.execute("SELECT * FROM lti_entregas").fetchall()
                assert {r[0] for r in db.execute("SELECT volumen FROM sobrantes")}=={"vdi-origen1","vdi-extra1","vdi-variables"}
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
    def en_curso(a):
        inicio(a)
        a.hacer("INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada) VALUES('000000000001',4,'e','alumno',1)")
    async with portales(en_curso) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"docente","DELETE",peticion+"?maquinas=1",estado=409)


async def peticiones(cliente):
    import time
    def grupos(a):
        preparar(a)
        for i in ("d","oculto","baja"):
            a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,borrando) VALUES(?,?,2,'general',1,?)",i,i,int(i=="baja"))
        a.hacer("INSERT INTO codocentes VALUES('d',3)")
        retener(a,"baja")
        a.hacer("UPDATE maquinas_pedidas SET cerrada=1,limite=10 WHERE id='000000000001'")
        a.hacer("UPDATE maquinas_entregadas SET avisada=20 WHERE pedida='000000000001'")
        a.hacer("INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,aviso) VALUES('000000000001',4,'e','alumno',1,'fallo')")
    futuro=int(time.time())+3600
    nueva=dict(titulo="  Redes   locales ",ambito=dict(tipo="grupo",valor="general/A"),limite=futuro)
    editar="entregas/000000000001/editar"
    async with portales(grupos) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def post(ruta,d,cod=400,rol="docente"):
                return await igual(cliente,original,base,sesiones,rol,"POST",ruta,d,cod)
            await post("entregas",nueva,403,"alumno")
            for mal in (dict(titulo=""),dict(titulo="x"*61),dict(detalle="a"*501),dict(limite=1),dict(limite=True),dict(limite="mañana"),
                        dict(limite=futuro+733*86400),dict(recoger=1),dict(tardias=None),dict(repetir="sí"),dict(ambito=None),
                        dict(ambito=dict(tipo="grupo",valor="general/B")),dict(limite=None,tardias=True),dict(limite=None,recoger=True)):
                await post("entregas",{**nueva,**mal})
            for i,cod,rol in (("oculto",404,"docente"),("baja",409,"admin"),("no",404,"admin")):
                await post("entregas",{**nueva,"ambito":dict(tipo="despliegue",valor=i)},cod,rol)
            await post(editar.replace("1/","2/"),{},404)
            await post(editar,{},403,"alumno")
            await post(editar,dict(limite=11))
            await post(editar,dict(titulo=" Antes ",limite=10),200)
            await post(editar,dict(limite=futuro,recoger=True,conservar=True,detalle="  Revisa   el DNS  "),200)
            await post(editar,dict(limite=None))
            for d in (nueva,{**nueva,"ambito":dict(tipo="despliegue",valor="d"),"limite":None,"repetir":False}):
                for url in (original,base):
                    h={"Origin":url,"Cookie":"vdi_sesion="+sesiones["docente"]}
                    async with cliente.post(url+"/api/entregas",headers=h,json=d) as r:
                        x=await r.json()
                        assert r.status==201 and re.fullmatch("[0-9a-f]{12}",x.pop("id")) and x=={"bytes":0,"cabe":True},x
        async with rust(datos):
            pass
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT titulo,detalle,autor,tipo,valor,para,categoria,limite,tardias,repetir,recoger,cerrada,conservar IS NOT NULL FROM maquinas_pedidas ORDER BY rowid",
                        "SELECT avisada FROM maquinas_entregadas ORDER BY id","SELECT * FROM maquinas_turno"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql
            assert not db.execute("SELECT * FROM maquinas_turno").fetchall()
            assert db.execute("SELECT cerrada,conservar FROM maquinas_pedidas WHERE id='000000000001'").fetchone()[1]>0
