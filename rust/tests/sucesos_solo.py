"""Sucesos en directo: a quién se le pueden provocar, que se notan en el conmutador de verdad, que se deshacen y terminan solos, y
que no queda nada puesto después de matar el portal."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
import socket
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import arrancar, portales, tramo_de_puertos

# Para leer y tocar la base con el portal en marcha. Con prisa, quien no pregunta en 5 s ya no está.
os.environ["VDI_PRUEBA_COMPARTIDA"]="1"
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"
os.environ["VDI_PRUEBA_PRISA"]="20"
tramo_de_puertos()
LOCAL="127.0.0.1"
CLASE={"tipo":"grupo","valor":"general/A"}


def inicio(a):
    preparar(a)     # «e» y «f» del alumno 4, «g» de la 5, que es de otra categoría
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('h','h',6,6,'base','h','vdi-h',1024,1,'aislada','apagado',0)")
    a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(1,'Clase','grupo',3,'general','A','10.100.1.0/24',1,0,1,1)")
    a.hacer("INSERT INTO compartido VALUES('red','1','grupo','general/A')")
    for e,numero in (("e",100),("h",101),("f",102),("g",103)):
        a.hacer("INSERT INTO tarjetas VALUES(?,1,1,?,'')",e,numero)


def bd(datos,sql,*a):
    with closing(sqlite3.connect(datos/"portal.db",timeout=10)) as db:
        r=db.execute(sql,a).fetchall()
        db.commit()
        return r


class Tarjeta:
    """Hace de la tarjeta de red de una máquina: manda y recibe tramas por su puerto."""
    def __init__(self,datos,escritorio):
        (puerto,mac),=bd(datos,"SELECT puerto,mac FROM enchufes WHERE escritorio=?",escritorio)
        self.mac=bytes.fromhex(mac.replace(":",""))
        self.conmutador=int(json.loads(bd(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")[0][0]))
        self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.s.bind((LOCAL,puerto))

    def llega(self,de,espera=1.5):
        """Cuánto tarda en llegar lo que mande la otra, o nada."""
        self.s.settimeout(0)
        while True:
            try:
                self.s.recv(65535)
            except BlockingIOError:
                break
        antes=time.monotonic()
        de.s.sendto(self.mac+de.mac+b"\x08\x00hola",(LOCAL,de.conmutador))
        self.s.settimeout(espera)
        try:
            assert self.s.recv(65535)[6:12]==de.mac
        except TimeoutError:
            return None
        return time.monotonic()-antes


@asynccontextmanager
async def portal(datos):
    """Como «rust», pero se puede matar a mitad."""
    p=await arrancar(datos)
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),PLAZO_ARRANQUE)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"),(linea,await p.stderr.read())
        yield linea.removeprefix("Pupitre en "),p
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(inicio) as (a,_,datos,sesiones):
        for rol,persona in (("libre",6),("ajena",5)):
            sesiones[rol]=a.abrir_sesion(persona)
            fila=a.db.execute("SELECT * FROM sesiones WHERE persona=?",(persona,)).fetchone()
            bd(datos,f"INSERT INTO sesiones VALUES({','.join('?'*len(fila))})",*fila)
        base=""

        async def pedir(rol,metodo,ruta,cuerpo=None,cod=200):
            h={"Origin":base}
            if rol:
                h["Cookie"]="vdi_sesion="+sesiones[rol]
            async with cliente.request(metodo,f"{base}/api/{ruta}",json=cuerpo,headers=h) as r:
                d=await r.json()
                assert r.status==cod,(rol,metodo,ruta,cuerpo,r.status,d)
                return d

        async def lanzar(tipo,cod=200,rol="docente",**x):
            return await pedir(rol,"POST","sucesos",{"ambito":CLASE,"tipo":tipo,"escritorios":"todos",**x},cod)

        async def deshacer(lote,rol="docente",cod=200):
            return await pedir(rol,"POST",f"sucesos/{lote}/deshacer",{},cod)

        def fases(lote):
            return dict((e,(f,m)) for e,f,m in bd(datos,"SELECT escritorio,fase,aviso FROM sucesos WHERE lote=?",lote))

        async def hasta(cosa,que="",plazo=12,docente=True):
            fin=time.monotonic()+plazo
            while not cosa():
                assert time.monotonic()<fin,(que,bd(datos,"SELECT escritorio,tipo,fase,aviso FROM sucesos"))
                if docente:
                    await pedir("docente","GET","estado")   # sigue ahí
                await asyncio.sleep(.2)

        async def todos(lote,fase,motivo=None,**x):
            await hasta(lambda: all(f==fase and (motivo is None or motivo in m) for f,m in fases(lote).values()),(fase,motivo),**x)

        async def encender():
            for rol,e in (("alumno","e"),("libre","h"),("ajena","g")):
                await pedir(rol,"POST",f"escritorios/{e}/encender",{})
            await hasta(lambda: len(bd(datos,"SELECT * FROM enchufes"))==3 and {x for x, in bd(datos,"SELECT estado FROM escritorios WHERE id IN('e','h','g')")}=={"listo"},"encender")

        async def pasa(si=True):
            await hasta(lambda: (h.llega(e,.3) is not None)==si,"pasa" if si else "cortado")

        async with portal(datos) as (base,_):
            await encender()
            e,h=Tarjeta(datos,"e"),Tarjeta(datos,"h")
            await pasa()

            # Quién puede, y a quién
            await pedir(None,"GET","sucesos",cod=401)
            await lanzar("cable",403,rol="alumno")
            assert (await pedir("alumno","GET","sucesos"))=={"preparados":False}
            await pedir("docente","POST","sucesos",{"ambito":{"tipo":"grupo","valor":"otra/B"},"tipo":"cable","escritorios":"todos"},404)
            await pedir("docente","POST","sucesos",{"ambito":{"tipo":"despliegue","valor":"nada"},"tipo":"cable","escritorios":"todos"},404)
            for ids in (["g"],["e","g"],["nada"]):
                await lanzar("cable",404,escritorios=ids)
            await lanzar("cable",400,escritorios=[])
            await lanzar("fuego",400)
            await lanzar("cable",400,minutos=0)
            await lanzar("cable",400,minutos=61)
            await lanzar("cable",400,en=121)
            await lanzar("lenta",400,retardo=0,perdida=0)
            await lanzar("lenta",400,retardo=9999)
            await lanzar("cable",409,escritorios=["f"])     # parado
            assert not bd(datos,"SELECT * FROM sucesos")

            # Cable cortado a toda la clase: el parado se salta y se dice
            x=await lanzar("cable")
            assert x["hechos"]==2 and [(s["escritorio"],s["motivo"]) for s in x["saltados"]]==[("f","El escritorio no está encendido.")],x
            lote=x["lote"]
            await pasa(False)
            assert (await pedir("alumno","GET","sucesos"))=={"preparados":True}
            assert (await pedir("libre","GET","sucesos"))=={"preparados":True}
            assert (await pedir("ajena","GET","sucesos"))=={"preparados":False}
            # El alumnado no lo ve en su mapa ni en sus avisos
            assert (await pedir("alumno","GET","red-viva/avisos"))["cortes"]==[]
            l=(await pedir("docente","GET","sucesos"))["sucesos"]
            assert [(y["tipo"],y["mio"],sorted(p["escritorio"] for p in y["puestos"])) for y in l]==[("cable",True,["e","h"])],l
            await lanzar("cable",409)       # ya lo tienen
            await deshacer(lote,"alumno",403)
            await deshacer("nada",cod=404)
            await deshacer(lote)
            await pasa()
            assert (await pedir("alumno","GET","sucesos"))=={"preparados":False}
            await deshacer(lote)            # repetirlo no hace nada
            assert bd(datos,"SELECT count(*) FROM registro WHERE que LIKE 'Deshace%'")==[(1,)]

            # Red lenta: retraso medido, y sin él al deshacer
            normal=h.llega(e)
            x=await lanzar("lenta",escritorios=["e"],retardo=300,perdida=0)
            await asyncio.sleep(.5)
            lento=h.llega(e)
            assert normal<.1 and lento is not None and .28<lento<.8,(normal,lento)
            await deshacer(x["lote"],"gestor")
            await asyncio.sleep(.5)
            assert h.llega(e)<.1

            # Preparado para luego: nada hasta su hora, y entonces solo
            x=await lanzar("cable",en=1,escritorios=["e","f"])
            lote=x["lote"]
            assert x["hechos"]==2 and fases(lote)["e"][0]=="preparado"
            await asyncio.sleep(1.5)
            assert h.llega(e) is not None
            assert (await pedir("alumno","GET","sucesos"))=={"preparados":True}
            bd(datos,"UPDATE sucesos SET empieza=0 WHERE lote=?",lote)
            await hasta(lambda: fases(lote)=={"e":("puesto",""),"f":("fin","El escritorio no está encendido.")},"empieza")
            await pasa(False)
            # Termina solo al cumplirse su tiempo
            bd(datos,"UPDATE sucesos SET acaba=? WHERE lote=? AND fase='puesto'",time.time(),lote)
            await hasta(lambda: fases(lote)["e"]==("fin","Cumplió su tiempo."),"tiempo")
            await pasa()

            # Disco que falla
            x=await lanzar("disco",escritorios=["e","h"])
            await todos(x["lote"],"puesto")
            await deshacer(x["lote"])
            await todos(x["lote"],"fin","Se deshizo")

            # Ni en examen ni con una entrega en curso; si empiezan, se quita
            x=await lanzar("cable",escritorios=["e"])
            await pasa(False)
            bd(datos,"INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,600,'{}','{}','curso',1)")
            bd(datos,"INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e',4,'E',?,'dentro')",time.time()+86400)
            await todos(x["lote"],"fin","examen")
            await pasa()
            y=await lanzar("disco",escritorios=["e","h"])
            assert y["hechos"]==1 and y["saltados"][0]["motivo"]=="Está en un examen.",y
            await deshacer(y["lote"])
            await lanzar("lenta",409,escritorios=["e"],en=5)
            bd(datos,"DELETE FROM examen_puestos")
            bd(datos,"DELETE FROM examenes")
            await todos(y["lote"],"fin")
            bd(datos,"INSERT INTO tareas(id,titulo,carpeta,creado,recoge,estado) VALUES('t','T','T',0,0,'borrador')")
            bd(datos,"INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,entrega) VALUES('t','e',4,'a','a','A','pendiente')")
            await lanzar("cable",409,escritorios=["e"])
            bd(datos,"DELETE FROM tarea_para")
            bd(datos,"DELETE FROM tareas")

            # Al pararse el escritorio se acaba
            x=await lanzar("cable",escritorios=["h"])
            await pedir("docente","POST","escritorios/h/forzar",{})
            await todos(x["lote"],"fin","parado")
            await pedir("libre","POST","escritorios/h/encender",{})
            await hasta(lambda: bd(datos,"SELECT estado FROM escritorios WHERE id='h'")==[("listo",)] and len(bd(datos,"SELECT * FROM enchufes"))==3,"encender h")
            h.s.close()
            h=Tarjeta(datos,"h")
            await pasa()

            # Si quien da clase se va, se acaba la clase
            x=await lanzar("cable",escritorios=["e"])
            await pasa(False)
            await asyncio.sleep(2)
            assert fases(x["lote"])["e"][0]=="puesto"
            await todos(x["lote"],"fin","La clase ha terminado",docente=False)
            await hasta(lambda: h.llega(e,.3) is not None,"vuelve",docente=False)

        e.s.close(); h.s.close()
        # Matar el portal a mitad: con cortes, discos puestos, uno a medio poner y otro preparado
        async with portal(datos) as (base,p):
            await asyncio.sleep(.5)
            cable=(await lanzar("cable",escritorios=["e"]))["lote"]
            lenta=(await lanzar("lenta",escritorios=["h"],en=30))["lote"]
            disco=(await lanzar("disco",escritorios=["e","h"]))["lote"]
            await todos(disco,"puesto")
            p.kill()
            await p.wait()
        bd(datos,"UPDATE sucesos SET fase='poniendo' WHERE lote=? AND escritorio='h'",disco)
        assert fases(cable)["e"][0]=="puesto"
        async with portal(datos) as (base,_):
            # Ya al arrancar no queda nada de red, antes de ninguna vuelta del repaso
            assert fases(cable)["e"]==("fin","El portal se reinició."),fases(cable)
            assert fases(lenta)["h"]==("fin","El portal se reinició."),fases(lenta)
            e,h=Tarjeta(datos,"e"),Tarjeta(datos,"h")
            await pasa()
            assert h.llega(e)<.1
            await todos(disco,"fin","El portal se reinició")
        print("Sucesos en directo: bien.")


asyncio.run(principal())
