"""Alta desde plantilla y medio, con cuotas y recuperación de creaciones interrumpidas."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3
import uuid

import aiohttp
from devolver import devolver
from entregas import copia, peticiones, retirar, sin_segundo_disco, uefi
from solo_base import Falso, igual, portales, registro, rust


class Motor(Falso):
    def disco_vacio(self,n,gib):
        self.nuevo(n,gib=gib)


BASE=dict(nombre="Aula",plantilla="debian13xfce",ram=1024,cpu=1,red="aislada")
ISO=dict(nombre="Windows",so="win11",medio="iso",disco_gb=80,ram=4096,cpu=2,red="internet",firmware="bios",tpm=False)


def preparar(a):
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    a.hacer("INSERT INTO medios(id,nombre,tipo,volumen,estado,dueno,creado,tocado) VALUES('iso','Windows','iso','vdi-iso','listo',2,1,1)")
    a.hacer("INSERT INTO recursos VALUES('lic','Licencia','',1,1,1,1)")
    a.hacer("INSERT INTO compartido VALUES('recurso','lic','todos','')")
    a.hacer("INSERT INTO cuotas VALUES('persona','4',?)",'{"escritorios":2,"marcha":1}')


async def alta(cliente,url,sesiones,datos,rol="alumno"):
    h={"Origin":url,"Cookie":"vdi_sesion="+sesiones[rol]}
    async with cliente.post(url+"/api/escritorios",headers=h,json=datos) as r:
        x=await r.json()
        assert r.status==201 and re.fullmatch("[a-f0-9]{12}",x["id"]),(datos,r.status,x)
        return x["id"]


async def comparar(cliente):
    async with portales(preparar,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def no(d,rol="alumno",cod=400):
                await igual(cliente,original,base,sesiones,rol,"POST","escritorios",d,cod)
            for x in (dict(nombre="  "),dict(plantilla="sin-plantilla"),dict(dueno=True),dict(dueno=2),dict(cpu=0),dict(red="otra"),
                      dict(video="x"),dict(apagar_tras=8),dict(visores=[]),dict(visores=dict(pantallas=5)),dict(visores=dict(rdp_usuario="/")),
                      dict(visores=dict(navegador=False,programa=False)),dict(recurso="memoria")):
                await no({**BASE,**x},"admin" if "recurso" in x else "alumno")
            await no(ISO)
            for x in (dict(medio=3),dict(so=None),dict(disco_gb=0),dict(medios="iso"),dict(medios=["otro"])):
                await no({**ISO,**x},"admin")
            casos=[("alumno",dict(**BASE,encender=True,red_practicas="personal",apagar_tras=60,visores=dict(rdp=True,pantallas=2))),
                   ("alumno",{**BASE,"nombre":"Segundo","encender":True}),("admin",ISO),
                   ("gestor",{**BASE,"nombre":"Clase","dueno":4,"nombres":["A"],"recurso":"lic"})]
            for rol,d in casos:
                i=await alta(cliente,original,sesiones,d,rol)
                await alta(cliente,base,sesiones,d,rol)
                for _ in range(250):
                    if a.escritorio(i)["estado"] in ("listo","apagado"):
                        break
                    await asyncio.sleep(.02)
                else:
                    raise AssertionError(a.escritorio(i))
            await no(BASE,cod=409)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT nombre,dueno,creador,plantilla,ram,cpu,red,estado,aviso,so,firmware,tpm,disco_bus,tarjeta_red,video,arranque,disco_gb,temporal,apagar_tras,apagar_inactivo,detalle,nvram<>'',despliegue IS NOT NULL FROM escritorios ORDER BY nombre",
                        "SELECT nombre,dueno,categoria,rango FROM redes","SELECT orden,numero,mac FROM tarjetas",
                        "SELECT recurso,hasta FROM usa","SELECT nombre,clase FROM despliegues","SELECT medio,orden FROM escritorio_medios"):
                py=[tuple(r) for r in a.db.execute(sql)]
                rs=db.execute(sql).fetchall()
                assert py==rs,(sql,py,rs)
            assert json.loads(db.execute("SELECT visores FROM escritorios WHERE nombre='Aula'").fetchone()[0])["pantallas"]==2
            assert db.execute("SELECT count(*) FROM redes").fetchone()==(1,)
            assert not db.execute("SELECT 1 FROM tarjetas WHERE escritorio NOT IN (SELECT id FROM escritorios)").fetchall()
            for i,u,v in db.execute("SELECT id,uuid,volumen FROM escritorios"):
                assert uuid.UUID(u).version==4 and v==f"vdi-{i}-g1.qcow2"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def ciclo(cliente):
    async with portales(preparar) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            i=await alta(cliente,base,sesiones,{**BASE,"encender":True})
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["alumno"]}
            async def pedir(m,r,d=None,cod=200):
                async with cliente.request(m,base+"/api/"+r,headers=h,json=d) as res:
                    x=await res.json()
                    assert res.status==cod,(r,x)
                    return x
            await pedir("POST",f"escritorios/{i}/apagar",{})
            await pedir("POST",f"discos/{i}/puntos",dict(nombre="Copia"),202)
            await pedir("POST",f"escritorios/{i}/restaurar",{})
            punto=next(x["id"] for x in (await pedir("GET",f"discos/{i}"))["puntos"] if x["tipo"]=="mano")
            await pedir("POST",f"discos/{i}/puntos/{punto}/volver",{},202)
            await pedir("DELETE",f"escritorios/{i}")
            x,=await pedir("GET","papelera")
            await pedir("POST",f"papelera/{x['id']}/restaurar",{})
        ruta=datos/"portal.db"
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT generacion,estado FROM escritorios").fetchone()==(3,"apagado")
            db.execute("UPDATE escritorios SET estado='creando'")
            db.commit()
        async with rust(datos):
            pass
        with closing(sqlite3.connect(ruta)) as db:
            assert db.execute("SELECT estado,aviso FROM escritorios").fetchone()==("apagado","")


async def fallo(cliente):
    async with portales(preparar,Motor()) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            # La respuesta coincide. Rust también debe revertir la red y la tarjeta.
            d={**BASE,"red_practicas":"personal","recurso":"inexistente"}
            await igual(cliente,original,base,sesiones,"alumno","POST","escritorios",d,404)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for tabla in ("escritorios","tarjetas","redes","usa","usos","sobrantes"):
                assert not db.execute("SELECT * FROM "+tabla).fetchall(),tabla
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Crea%' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["alumno"]}
            async with cliente.post(base+"/api/escritorios",headers=h,json={**BASE,"red_practicas":"personal","encender":True}) as r:
                assert r.status==500
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for tabla in ("escritorios","tarjetas","redes","usa","usos","sobrantes"):
                assert not db.execute("SELECT * FROM "+tabla).fetchall(),tabla


async def medios(cliente):
    def usados(a):
        from papelera import preparar as escritorios
        escritorios(a)
        preparar(a)
        a.hacer("UPDATE medios SET dueno=3,origen='https://ejemplo.invalid/privado',archivo='cd.iso'")
        for i in ("e","g"):
            a.hacer("INSERT INTO escritorio_medios VALUES(?,'iso',1)",i)
        for i,dueno,estado in (("otra",5,"listo"),("sin",None,"error"),("baja",3,"borrando")):
            a.hacer("INSERT INTO medios(id,nombre,tipo,volumen,estado,dueno,creado,tocado) VALUES(?,?,'iso',?,?,?,1,1)",i,i,"vdi-"+i,estado,dueno)
    async with portales(usados) as (a,original,datos,sesiones):
        async def ver(rol,i="iso",cod=200):
            return await igual(cliente,original,base,sesiones,rol,"GET","medios/"+i,estado=cod)
        async def cambiar(d,cod=200,accion="editar",rol="docente"):
            return await igual(cliente,original,base,sesiones,rol,"POST","medios/iso/"+accion,d,cod)
        async with rust(datos) as base:
            await ver("alumno",cod=403)
            await ver("admin","baja",404)
            await ver("gestor","otra",404)
            await ver("docente","otra",404)
            await ver("gestor","sin",404)
            assert (await ver("admin","sin"))["dueno_nombre"]=="Cuenta eliminada"
            for rol,otros in (("admin",0),("gestor",1),("docente",2)):
                x=await ver(rol)
                assert x["usos"]==2 and x["otros"]==otros and "volumen" not in x and "origen" not in x,x
            await cambiar({},403,rol="alumno")
            for d in ({},dict(nombre=" "),dict(nombre="x"*61),dict(nombre="M",detalle="x"*256),dict(nombre="M",detalle=True)):
                await cambiar(d,400)
            await cambiar(dict(nombre=" CD   uno ",detalle=False))
            await cambiar(dict(nombre=" CD   dos ",detalle="  Para   clase "))
            await cambiar(dict(lista=[dict(con="todos")]),403,"compartir")
            await cambiar(dict(lista=[dict(con="persona",valor="3")]),200,"compartir","admin")
        async with rust(datos) as base:
            x=await ver("docente")
            assert x["nombre"]=="CD dos" and x["detalle"]=="Para clase" and x["compartido"],x
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))


async def baja_medio(cliente):
    def usados(a):
        from papelera import preparar as escritorios
        escritorios(a)
        preparar(a)
        a.hacer("UPDATE medios SET dueno=3")
        a.hacer("INSERT INTO compartido VALUES('medio','iso','persona','4')")
        for i in ("e","g"):
            a.hacer("INSERT INTO escritorio_medios VALUES(?,'iso',1)",i)

    def activos(a):
        usados(a)
        a.hacer("UPDATE escritorios SET estado='listo'")

    async with portales(activos) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            for rol in ("docente","gestor","admin"):
                await igual(cliente,original,base,sesiones,rol,"DELETE","medios/iso",estado=409)

    for ambito,clave,limite in (("persona","2",0),("limite-grupo","general/A",1),("limite-categoria","general",1)):
        def tope(a):
            usados(a)
            a.hacer("INSERT OR REPLACE INTO cuotas VALUES(?,?,?)",ambito,clave,json.dumps(dict(medios=limite)))
        async with portales(tope) as (_,original,datos,sesiones):
            async with rust(datos) as base:
                await igual(cliente,original,base,sesiones,"admin","POST","medios/iso/dueno",dict(dueno=2),409)

    async with portales(usados) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for rol,dueno in (("admin",4),("admin",True),("gestor",1),("docente",2),("admin",99)):
                await igual(cliente,original,base,sesiones,rol,"POST","medios/iso/dueno",dict(dueno=dueno),400)
            await igual(cliente,original,base,sesiones,"admin","POST","medios/iso/dueno",dict(dueno=2),200)
            await igual(cliente,original,base,sesiones,"docente","DELETE","medios/iso",estado=404)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Elimina el medio%' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            async with cliente.delete(base+"/api/medios/iso",headers=h) as r:
                assert r.status==500,r.status
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT * FROM sobrantes WHERE volumen='vdi-iso'").fetchall()
            db.executescript("DROP TRIGGER rechazo")
        async with rust(datos) as base:
            x=await igual(cliente,original,base,sesiones,"gestor","GET","medios/iso",estado=200)
            assert x["dueno"]==2 and x["usos"]==2 and x["compartido"]
            await igual(cliente,original,base,sesiones,"gestor","DELETE","medios/iso",estado=200)
            await igual(cliente,original,base,sesiones,"admin","DELETE","medios/iso",estado=404)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT * FROM medios","SELECT * FROM escritorio_medios","SELECT * FROM compartido WHERE tipo='medio'","PRAGMA foreign_key_check"):
                assert not db.execute(sql).fetchall(),sql
            assert db.execute("SELECT volumen FROM sobrantes").fetchall()==[("vdi-iso",)]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await medios(cliente)
        await baja_medio(cliente)
        await copia(cliente)
        await uefi(cliente)
        await sin_segundo_disco(cliente)
        await retirar(cliente)
        await peticiones(cliente)
        await devolver(cliente)
        await comparar(cliente)
        await ciclo(cliente)
        await fallo(cliente)


asyncio.run(principal())
