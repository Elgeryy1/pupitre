"""Apertura de copias de una entrega en dos almacenes de prueba."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3

from solo_base import Falso, igual, portales, registro, rust

RUTA="entregas/maquinas/000000000001/abrir"


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    equipo=dict(plantilla="Base",so="linux",firmware="bios",tpm=0,disco_bus="virtio",tarjeta_red="virtio",video="vga",ram=1024,cpu=2,disco2_gb=2)
    for n,grupo in enumerate(("general/A","otra/A","general/A"),1):
        a.hacer("""INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
                   VALUES(?,'Redes',3,'grupo',?,'grupo','general',1,4000000000)""",str(n),grupo)
        a.hacer("""INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,disco2,equipo,por,
                   solicitada,congelada,viva,huella,huellas,bytes,borrada) VALUES(?,?,4,'Alumno','alumno','A','e','PC',?,?,?,'alumno',20,30,0,'huella','{}',500,?)""",
                f"{n:012}",str(n),f"vdi-origen{n}",f"vdi-extra{n}",json.dumps(equipo),10 if n==3 else None)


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
            assert len({v for r in db.execute("SELECT volumen,disco2 FROM escritorios UNION ALL SELECT disco,disco2 FROM maquinas_entregadas WHERE pedida='1'") for v in r})==6
            db.execute("UPDATE escritorios SET estado='creando',encendido=NULL WHERE dueno=3")
            db.execute("UPDATE escritorios SET estado='creando',encendido=NULL,disco2='vdi-extra1' WHERE dueno=2")
            db.commit()
        async with rust(datos) as base:
            i=await abrir(base,"docente",{})
        with closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("SELECT id,estado FROM escritorios WHERE dueno=3").fetchall()==[(i,"apagado")]
            assert db.execute("SELECT estado FROM escritorios WHERE dueno=2").fetchone()==("error",)
            assert db.execute("SELECT disco,disco2 FROM maquinas_entregadas WHERE pedida='1'").fetchone()==("vdi-origen1","vdi-extra1")
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def uefi(cliente):
    def arranque(a):
        preparar(a)
        a.hacer("""UPDATE maquinas_entregadas SET nvram='vdi-variables',equipo=json_set(equipo,'$.firmware','uefi','$.tpm',1) WHERE pedida='1'""")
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
                assert db.execute("SELECT nvram FROM maquinas_entregadas WHERE pedida='1'").fetchone()==("vdi-variables",)
