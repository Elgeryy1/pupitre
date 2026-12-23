"""Lo que encontró la auditoría de la clase: asistente a la vista, temporales en un examen, mudanza sin sitio, alta con un dato malo y días sin medianoche."""
import asyncio
from contextlib import closing
import datetime
import hashlib
import json
import os
import sqlite3
import sys
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust
from vdi.historial import medianoche

CLAVE="pup_auditoria_de_clase"


async def asistente(cliente):
    """Quien usa el escritorio ve que el programa de IA de su docente lo está mirando."""
    def inicio(a):
        preparar(a)
        a.hacer("INSERT INTO docencia VALUES(3,'A')")
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e'")
        a.hacer("INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(1,3,'IA',?,'lase','lectura',?,?)",
                hashlib.sha256(("api:"+CLAVE).encode()).hexdigest(),time.time(),time.time()+86400)
    motor=Falso()
    motor.vivos.add("e")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def estado(rol):
                res=[]
                for url in (original,base):
                    async with cliente.get(url+"/api/estado",headers={"Cookie":"vdi_sesion="+sesiones[rol]}) as r:
                        assert r.status==200
                        e=next(e for e in (await r.json())["escritorios"] if e["id"]=="e")
                        res.append((e["mirando"],e.get("dentro") or [],e.get("en_uso") or False))
                assert res[0]==res[1],(rol,res)
                return res[0]
            ws=[await cliente.ws_connect(url+"/api/escritorios/e/aula",headers={"Origin":url,"Cookie":"vdi_sesion="+sesiones["alumno"]}) for url in (original,base)]
            for w in ws:
                assert (await w.receive_json(timeout=5))["dentro"]==[]
            assert await estado("gestor")==(0,[],False)
            for url in (original,base):
                async with cliente.get(url+"/api/escritorios/e/captura",headers={"Authorization":"Bearer "+CLAVE}) as r:
                    assert r.status==200,await r.text()
            ia=[{"nombre":"Docente","modo":"asistente-mira"}]
            for w in ws:
                async with asyncio.timeout(5):
                    while (x:=(await w.receive_json())["dentro"])!=ia:
                        assert x==[],x
            for rol in ("admin","gestor","docente"):
                assert await estado(rol)==(0,ia,False)
            assert (await estado("alumno"))[1]==[]
            for w in ws:
                await w.close()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)


async def examen(cliente):
    """Un temporal que se para en pleno examen queda parado y no se elimina."""
    def inicio(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET temporal=1,estado='listo',encendido=1 WHERE id='e'")
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) VALUES('e','e',4,'alumno','Alumno','alumno','A','general',1024,1,1,2)")
        a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,?,'{}','curso',1)",
                json.dumps(dict(red="todo",archivos=True,cambios=False)))
        a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','e',4,'E',?,'dentro')",time.time()+86400)
        next(x for x in a.servicio.partes if type(x).__module__=="vdi.partes.examen").cargar()
    motor=Falso()
    motor.vivos.add("e")
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"gestor","POST","escritorios/e/forzar",{},200)
            for _ in range(200):
                if a.escritorio("e")["estado"]=="apagado":
                    break
                await asyncio.sleep(.05)
            await asyncio.sleep(3)          # lo que tarda Python en volver a preguntar cómo se apagó
            await igual(cliente,original,base,sesiones,"gestor","DELETE","escritorios/e",None,409)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for sql in ("SELECT estado FROM escritorios WHERE id='e'","SELECT abierto FROM usos","SELECT count(*) FROM papelera"):
                py,rs=(bd.execute(sql).fetchall() for bd in (a.db,db))
                assert [tuple(x) for x in py]==rs,(sql,[tuple(x) for x in py],rs)
            assert db.execute("SELECT estado FROM escritorios WHERE id='e'").fetchone()==("apagado",)
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))


async def mudanza(cliente):
    """Con el disco lleno no llegan plantillas. El código se conserva y luego sirve."""
    def inicio(a):
        preparar(a)
        a.crear_persona("nueva","Nueva","A","docente",cifrada="externa$$")
        a.nueva=a.abrir_sesion(a.uno("SELECT id FROM personas WHERE usuario='nueva'")["id"])
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('d','d',3,3,'base','d','vdi-d',1024,1,'aislada','apagado',0)")
        a.hacer("UPDATE plantillas SET dueno=3 WHERE id='base'")
        for i,p in ((1,3),(2,4)):
            ficha=hashlib.sha256(f"mudanza:codigo{i}".encode()).hexdigest()
            a.hacer("INSERT INTO fichas VALUES(?,'mudanza',?,'{}',?)",ficha,p,time.time()+3000)
            a.hacer("INSERT INTO mudanzas(ficha,de,estado,creado,caduca) SELECT ?,usuario,'pedida',1,? FROM personas WHERE id=?",ficha,time.time()+3000,p)
    motor=Falso()
    async with portales(inicio,motor) as (a,original,datos,sesiones):
        sesiones["nueva"]=a.nueva
        falta=datos.parent/"sin-sitio"
        os.environ["VDI_PRUEBA_LLENO"]=str(falta)
        almacen=next(x for x in a.servicio.partes if hasattr(x,"con_sitio"))
        def disco(lleno):
            falta.touch() if lleno else falta.unlink()
            almacen.libre=motor.libre=4*2**30 if lleno else 10**11
        async with rust(datos) as base:
            async def pide(que,codigo,cod):
                return await igual(cliente,original,base,sesiones,"nueva","POST","acceso/mudanza/"+que,dict(codigo=codigo),cod)
            disco(True)
            await pide("mirar","codigo1",200)
            assert "sin sitio" in (await pide("entrada","codigo1",507))["error"]
            await pide("entrada","codigo2",200)                 # solo escritorios: no gasta
            a.hacer("INSERT INTO cuotas VALUES('limite-categoria','general','{\"plantillas\":0}')")
            with closing(sqlite3.connect(datos/"portal.db",timeout=10)) as db, db:
                db.execute("INSERT INTO cuotas VALUES('limite-categoria','general','{\"plantillas\":0}')")
            await pide("entrada","codigo1",409)                 # la cuota se mira antes
            a.hacer("DELETE FROM cuotas")
            with closing(sqlite3.connect(datos/"portal.db",timeout=10)) as db, db:
                db.execute("DELETE FROM cuotas")
            disco(False)
            await pide("entrada","codigo1",200)
        del os.environ["VDI_PRUEBA_LLENO"]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for sql in ("SELECT id,dueno,creador FROM escritorios ORDER BY id","SELECT id,dueno FROM plantillas ORDER BY id","SELECT de,a,estado FROM mudanzas ORDER BY id"):
                py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
                assert py==rs,(sql,py,rs)
            assert registro(db)==registro(a.db)


async def alta(cliente):
    """Con un tiempo de apagado que no vale no se crea ninguna cuenta."""
    async with portales(None,Falso()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def pide(d,cod):
                return await igual(cliente,original,base,sesiones,"docente","POST","clase",
                                   dict(grupo="1A",nombres=["Ana Gil","Leo Sol"],plantilla="debian13xfce",ram=1024,cpu=1,red="aislada",**d),cod)
            for v in ("5","10081","","-1","123456","mal",30,None,[]):
                await pide(dict(parar_solo=v),400)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for sql in ("SELECT usuario FROM personas ORDER BY id","SELECT persona,grupo FROM docencia","SELECT count(*) FROM escritorios"):
                py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
                assert py==rs,(sql,py,rs)
            assert not db.execute("SELECT 1 FROM personas WHERE usuario='ana.gil'").fetchone()
            assert registro(db)==registro(a.db)


async def horas(cliente):
    """En Chile el 6 de septiembre de 2026 empieza a la una."""
    dia=datetime.date(2026,9,6)
    def inicio(a):
        preparar(a)
        t=medianoche(dia)
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES('e','E',4,'alumno','Alumno','alumno','A','general',1024,1,?,?,0)",t-7200,t+26*3600)
    async with portales(inicio) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for desde,hasta,dias in (("05","07",[7200,23*3600,3*3600]),("06","06",[23*3600]),("05","05",[7200]),("06","07",[23*3600,3*3600])):
                r=await igual(cliente,original,base,sesiones,"gestor","GET",f"uso?desde=2026-09-{desde}&hasta=2026-09-{hasta}",None,200)
                assert [n for _,n in r["dias"]]==dias,r
            for que in ("registro","entradas"):
                await igual(cliente,original,base,sesiones,"admin","GET",que+"?desde=2026-09-06&hasta=2026-09-06",None,200)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        casos=dict(asistente=asistente,examen=examen,mudanza=mudanza,alta=alta,horas=horas)
        fallan=[]
        for n in sys.argv[2:] or casos:
            if n=="horas":
                os.environ["TZ"]="America/Santiago"
                time.tzset()
            try:
                await casos[n](cliente)
                print(n,"bien",flush=True)
            except Exception as e:          # se prueban todos: cada uno es de un arreglo distinto
                import traceback
                traceback.print_exc()
                fallan.append(n)
        assert not fallan,fallan


asyncio.run(principal())
