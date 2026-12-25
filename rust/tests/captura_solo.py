"""Capturas de las redes de prácticas: quién puede, el archivo byte a byte y lo que pasa cuando algo cambia."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
from pathlib import Path
import random
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import tempfile
import time

import aiohttp
from papelera import preparar
from solo_base import arrancar, portales

# Para leer y tocar la base con el portal en marcha
os.environ["VDI_PRUEBA_COMPARTIDA"]="1"
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"
LOCAL="127.0.0.1"
AJENA="En esta red hay máquinas de otras personas: solo la puede capturar quien la gobierna."


def tramo():
    """Un trozo de puertos libres ahora mismo, al azar: el conmutador y las tarjetas saldrán de ahí."""
    while True:
        primero=random.randrange(21000,27900)
        abiertos=[]
        try:
            for p in range(primero,primero+40):
                abiertos.append(socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
                abiertos[-1].bind((LOCAL,p))
            return primero
        except OSError:
            pass
        finally:
            for s in abiertos:
                s.close()


os.environ["VDI_PRUEBA_PUERTOS"]=str(tramo())


def inicio(a):
    preparar(a)     # «e» y «f» del alumno 4
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('h','h',6,6,'base','h','vdi-h',1024,1,'aislada','apagado',0)")
    for i,nombre,clase,dueno in ((1,"Clase de redes","grupo",3),(2,"Red personal","personal",4),(3,"Pareja","grupo",3)):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,?,?,?,'general','A',?,1,0,1,1)",i,nombre,clase,dueno,f"10.100.{i}.0/24")
    for i in (1,3):
        a.hacer("INSERT INTO compartido VALUES('red',?,'grupo','general/A')",str(i))
    for e,red,numero in (("e",1,100),("h",1,101),("e",2,101),("f",2,100),("e",3,101),("f",3,100)):
        a.hacer("INSERT INTO tarjetas VALUES(?,?,?,?,'')",e,red,red,numero)


def bd(datos,sql,*a):
    with closing(sqlite3.connect(datos/"portal.db",timeout=10)) as db:
        r=db.execute(sql,a).fetchall()
        db.commit()
        return r


async def hasta(cosa,plazo=10,que=""):
    fin=time.monotonic()+plazo
    while not (r:=await cosa()):
        assert time.monotonic()<fin,que
        await asyncio.sleep(.1)
    return r


class Tarjeta:
    """Hace de la tarjeta de red de una máquina: manda y recibe tramas por su puerto."""
    def __init__(self,datos,escritorio,red):
        (puerto,mac),=bd(datos,"SELECT puerto,mac FROM enchufes WHERE escritorio=? AND red=?",escritorio,red)
        (numero,),=bd(datos,"SELECT numero FROM tarjetas WHERE escritorio=? AND red=?",escritorio,red)
        self.ip=bytes([10,100,red,numero])      # la suya: con otra, el conmutador no la deja pasar
        self.mac=bytes.fromhex(mac.replace(":",""))
        self.conmutador=int(json.loads(bd(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")[0][0]))
        self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.s.bind((LOCAL,puerto))
        self.s.settimeout(1)

    def vaciar(self):
        self.s.setblocking(False)
        while True:
            try:
                self.s.recv(65535)
            except (BlockingIOError,TimeoutError):
                break
        self.s.settimeout(1)

    def mandar(self,trama):
        self.s.sendto(trama,(LOCAL,self.conmutador))


def ping(de,a,n,tipo=8):
    ip=bytes([0x45,0,0,28,0,0,0,0,64,1,0,0])+de.ip+a.ip
    return a.mac+de.mac+b"\x08\x00"+ip+struct.pack("!BBHHH",tipo,0,0,1,n)


def bloques(datos):
    """Comprueba la forma del archivo entero y devuelve (hora, trama, largo, comentario) de cada trama."""
    cabeza=(struct.pack("<IIIHHqI",0x0A0D0D0A,28,0x1A2B3C4D,1,0,-1,28)+struct.pack("<IIHHII",1,20,1,0,2048,20))
    assert datos[:48]==cabeza,datos[:48].hex()
    res,i=[],48
    while i<len(datos):
        tipo,largo=struct.unpack_from("<II",datos,i)
        assert tipo==6 and largo%4==0 and i+largo<=len(datos) and struct.unpack_from("<I",datos,i+largo-4)[0]==largo
        interfaz,alta,baja,dentro,original=struct.unpack_from("<IIIII",datos,i+8)
        assert interfaz==0 and dentro==min(original,2048)
        trama=datos[i+28:i+28+dentro]
        j=i+28+(dentro+3&~3)
        texto=""
        if j<i+largo-4:
            codigo,n=struct.unpack_from("<HH",datos,j)
            assert codigo==1 and datos[j+4+(n+3&~3):i+largo-4]==bytes(4)
            texto=datos[j+4:j+4+n].decode()
        res.append((((alta<<32)|baja)/1e6,trama,original,texto))
        i+=largo
    return res


def con_wireshark(datos,cuantas):
    """Solo si el equipo ya tiene las herramientas."""
    with tempfile.TemporaryDirectory() as t:
        f=Path(t)/"c.pcapng"
        f.write_bytes(datos)
        for orden in (["capinfos","-c","-M",str(f)],["tshark","-r",str(f),"-T","fields","-e","frame.number"]):
            if not shutil.which(orden[0]):
                print(f"Sin {orden[0]}: no se comprueba con él.")
                continue
            r=subprocess.run(orden,capture_output=True,text=True,check=True)
            n=len(r.stdout.split()) if orden[0]=="tshark" else int(r.stdout.split()[-1])
            assert n==cuantas,(orden,r.stdout)


@asynccontextmanager
async def portal(datos):
    p=await arrancar(datos)
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),10)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"),(linea,await p.stderr.read())
        yield p,linea.removeprefix("Pupitre en ")
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


def hijos(pid):
    res=[]
    for x in Path("/proc").iterdir():
        try:
            if x.name.isdigit() and int((x/"stat").read_text().rsplit(")",1)[1].split()[1])==pid:
                res.append(int(x.name))
        except (FileNotFoundError,ProcessLookupError):
            pass
    return res


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(inicio) as (a,_,datos,sesiones):
        sesiones["libre"]=a.abrir_sesion(6)
        fila=a.db.execute("SELECT * FROM sesiones WHERE persona=6").fetchone()
        bd(datos,f"INSERT INTO sesiones VALUES({','.join('?'*len(fila))})",*fila)

        async with portal(datos) as (proceso,base):
            def cabeceras(rol):
                return {"Origin":base,**({"Cookie":"vdi_sesion="+sesiones[rol]} if rol else {})}
            async def pedir(rol,metodo,ruta,cuerpo=None,cod=200):
                if metodo=="POST":
                    cuerpo=cuerpo or {}
                async with cliente.request(metodo,f"{base}/api/{ruta}",json=cuerpo,headers=cabeceras(rol)) as r:
                    d=await r.json()
                    assert r.status==cod,(rol,metodo,ruta,r.status,d)
                    return d
            async def archivo(rol,i,cod=200):
                async with cliente.get(f"{base}/api/capturas/{i}/archivo",headers=cabeceras(rol)) as r:
                    assert r.status==cod,(rol,r.status,await r.read())
                    if cod==200:
                        assert r.content_type=="application/x-pcapng" and r.headers["Cache-Control"]=="no-store"
                        assert r.headers["Content-Disposition"].startswith('attachment; filename="captura-')
                    return await r.read()
            async def empezar(rol,red,cod=200):
                d=await pedir(rol,"POST",f"redes/{red}/captura",cod=cod)
                return d["captura"]["id"] if cod==200 else d
            async def mirar(rol,red,cod=200):
                return await pedir(rol,"GET",f"redes/{red}/captura",cod=cod)
            async def capturadas(rol):
                e=(await pedir(rol,"GET","estado"))["escritorios"]
                return {x["id"]:x["capturada"] for x in e if "capturada" in x}

            # Quién puede
            await pedir(None,"GET","redes/2/captura",cod=401)
            await pedir(None,"POST","redes/2/captura",cod=401)
            x=await mirar("alumno",1)
            assert not x["puede"] and x["motivo"]==AJENA and x["capturas"]==[],x
            assert (await empezar("alumno",1,403))["error"]==AJENA
            for rol,red,cod in (("libre",2,404),("docente",2,404),("libre",3,404),("alumno",99,404)):
                await mirar(rol,red,cod)
                await empezar(rol,red,cod)
            for rol,red in (("alumno",2),("alumno",3),("docente",1),("docente",3),("gestor",2),("admin",2)):
                assert (await mirar(rol,red))["puede"],(rol,red)

            # Máquinas en marcha y la primera captura
            for rol,i in (("alumno","e"),("alumno","f"),("libre","h")):
                await pedir(rol,"POST",f"escritorios/{i}/encender")
            async def listas():
                return len(bd(datos,"SELECT * FROM enchufes"))==6
            await hasta(listas,que="sin enchufes")
            e,f=Tarjeta(datos,"e",2),Tarjeta(datos,"f",2)
            async def pasa():
                e.mandar(ping(e,f,0))
                try:
                    return f.s.recv(65535)
                except TimeoutError:
                    return False
            await hasta(pasa,que="el conmutador no une las tarjetas")
            assert await capturadas("alumno")=={}
            # Con un enlace directo, sin cuenta, también se sabe
            ficha=(await pedir("docente","POST","visores/f/enlace",cod=201))["ruta"].split("#")[1]
            assert (await pedir(None,"POST","enlace/ver",{"ficha":ficha})).get("capturada") is None
            uno=await empezar("alumno",2)
            assert (await pedir(None,"POST","enlace/ver",{"ficha":ficha}))["capturada"]==["Red personal"]
            assert (await empezar("alumno",2,409))["error"]=="Ya se está capturando esta red."
            assert await capturadas("alumno")=={"e":["Red personal"],"f":["Red personal"]}
            assert await capturadas("libre")=={}
            await asyncio.sleep(.3)
            e.vaciar(); f.vaciar()
            enviadas=[ping(e,f,1),ping(f,e,1,0)]
            antes=time.time()
            e.mandar(enviadas[0]); assert f.s.recv(65535)==enviadas[0]
            f.mandar(enviadas[1]); assert e.s.recv(65535)==enviadas[1]
            # Tramas rotas: ni paran nada ni estropean el archivo
            for mala in (b"",b"x",bytes(13),f.mac+e.mac,f.mac+e.mac+b"\x08\x00\x4f",bytes(9100)):
                e.mandar(mala)
            f.s.settimeout(.3)
            try:
                while True:
                    f.s.recv(65535)
            except TimeoutError:
                pass
            f.s.settimeout(1)
            # A tope: la red no pierde ninguna mientras se captura
            llegan=0
            for tanda in range(20):
                for n in range(100):
                    e.mandar(ping(e,f,n))
                for n in range(100):
                    assert f.s.recv(65535)==ping(e,f,n),(tanda,n)
                    llegan+=1
            assert llegan==2000
            async def contadas():
                c=(await mirar("alumno",2))["capturas"][0]
                return c if c["tramas"]+c["perdidas"]>=2003 else None
            c=await hasta(contadas,que="no cuenta")

            # La vista rápida, sin contenido
            v=await pedir("alumno","GET",f"capturas/{uno}/tramas?protocolo=icmp")
            assert len(v["tramas"])==100 and v["total"]>=100 and {t["protocolo"] for t in v["tramas"]}=={"icmp"},v["total"]
            assert set(v["tramas"][0])=={"hora","maquina","origen","destino","protocolo","capa","resumen"}
            assert (await pedir("alumno","GET",f"capturas/{uno}/tramas?protocolo=arp"))["tramas"]==[]
            # La descarga es de quien la hizo
            for rol,cod in (("docente",404),("gestor",404),("admin",404),("libre",404),(None,401)):
                await archivo(rol,uno,cod)
                await pedir(rol,"GET",f"capturas/{uno}/tramas",cod=cod)
                await pedir(rol,"DELETE",f"capturas/{uno}",cod=cod)
            await pedir("libre","POST",f"capturas/{uno}/parar",cod=404)
            await pedir("docente","POST",f"capturas/{uno}/parar",cod=404)     # no gobierna esa red
            await pedir("alumno","POST",f"capturas/{uno}/parar")
            assert await capturadas("alumno")=={}
            await asyncio.sleep(.3)
            e.mandar(ping(e,f,999)); assert f.s.recv(65535)==ping(e,f,999)
            await asyncio.sleep(.2)
            d=await archivo("alumno",uno)
            l=bloques(d)
            assert len(l)==c["tramas"] and len(l)+c["perdidas"]>=2003,(len(l),c)
            i=next(i for i,x in enumerate(l) if x[1]==enviadas[0])
            assert [(x[1],x[2],x[3]) for x in l[i:i+2]]==[(enviadas[0],len(enviadas[0]),"e"),(enviadas[1],len(enviadas[1]),"f")]
            assert antes-1<l[i][0]<time.time()+1 and ping(e,f,999) not in [x[1] for x in l]
            assert all(14<=len(x[1])<=2048 for x in l)
            con_wireshark(d,len(l))
            assert (datos/"tramas"/f"{uno}.pcapng").stat().st_mode&0o777==0o600

            # Dos a la vez, y quien gobierna una red con máquinas de otras personas
            dos=await empezar("alumno",2)
            bd(datos,"UPDATE escritorios SET nombre='Debian de clase' WHERE id IN('e','h')")
            clase=await empezar("docente",1)
            assert await capturadas("alumno")=={"e":["Red personal","Clase de redes"],"f":["Red personal"]} or await capturadas("alumno")=={"e":["Clase de redes","Red personal"],"f":["Red personal"]}
            assert await capturadas("libre")=={"h":["Clase de redes"]}
            x=await mirar("alumno",1)
            assert x["ocupada"] and x["otra"] is None and x["capturas"]==[],x
            assert (await mirar("gestor",1))["otra"]["por"]=="Docente"
            h,e1=Tarjeta(datos,"h",1),Tarjeta(datos,"e",1)
            await asyncio.sleep(.3)
            suya=h.mac+e1.mac+b"\x88\xb5solo en clase"
            e1.mandar(suya); assert h.s.recv(65535)==suya
            await asyncio.sleep(.3)
            (dueno,),=bd(datos,"SELECT p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id='e'")
            assert {x[3] for x in bloques(await archivo("docente",clase)) if x[1]==suya}=={f"Debian de clase ({dueno})"}
            assert suya in [x[1] for x in bloques(await archivo("docente",clase))]
            assert suya not in [x[1] for x in bloques(await archivo("alumno",dos))]
            await archivo("alumno",clase,404)
            await pedir("gestor","POST",f"capturas/{clase}/parar")
            assert (await mirar("docente",1))["capturas"][0]["motivo"]=="La ha parado quien gobierna la red."
            await pedir("alumno","POST",f"capturas/{dos}/parar")

            # Entra una máquina de otra persona: la del alumno se para sola
            tres=await empezar("alumno",3)
            await pedir("docente","POST","redes/3/conectar",{"escritorios":["h"]})
            c=(await mirar("alumno",3))["capturas"][0]
            assert c["id"]==tres and c["acabada"] and c["motivo"]=="Ha entrado en la red una máquina de otra persona.",c
            assert await capturadas("libre")=={}
            await empezar("alumno",3,403)
            bloques(await archivo("alumno",tres))      # lo anterior sigue siendo suyo
            await pedir("docente","POST","redes/3/conectar",{"escritorios":["h"],"quitar":True})

            # Examen: ni el alumnado empieza ni sigue ni descarga; quien da clase, sí
            cuatro=await empezar("alumno",2)
            bd(datos,"INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,600,'{}','{}','curso',1)")
            bd(datos,"INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e',4,'E',?,'dentro')",time.time()+86400)
            c=(await mirar("alumno",2))["capturas"][0]
            assert c["id"]==cuatro and c["motivo"]=="Ha empezado un examen.",c
            await empezar("alumno",2,403)
            await archivo("alumno",cuatro,403)
            await pedir("alumno","GET",f"capturas/{cuatro}/tramas",cod=403)
            await pedir("docente","POST",f"capturas/{await empezar('docente',1)}/parar")
            bd(datos,"DELETE FROM examen_puestos")
            bd(datos,"DELETE FROM examenes")
            await archivo("alumno",cuatro)

            # Se borra de verdad y se guardan pocas
            await pedir("alumno","DELETE",f"capturas/{cuatro}")
            await archivo("alumno",cuatro,404)
            assert not (datos/"tramas"/f"{cuatro}.pcapng").exists()
            for _ in range(4):
                await pedir("alumno","POST",f"capturas/{await empezar('alumno',2)}/parar")
            assert len((await mirar("alumno",2))["capturas"])<=3

            # Muere el conmutador: ninguna sigue
            cinco=await empezar("alumno",2)
            pid,=hijos(proceso.pid)
            os.kill(pid,signal.SIGKILL)
            async def cortada():
                c=(await mirar("alumno",2))["capturas"][0]
                return c if c["id"]==cinco and c["acabada"] else None
            assert (await hasta(cortada,20,"no se entera"))["motivo"]=="Se ha reiniciado la red."
            async def vuelve():
                return len(hijos(proceso.pid))==1
            await hasta(vuelve,20,"no vuelve el conmutador")
            assert await capturadas("alumno")=={}
            seis=await empezar("alumno",2)

            apuntes=[x[0] for x in bd(datos,"SELECT que FROM registro")]
            for que in ("Empieza a capturar el tráfico de la red «Red personal»","Descarga una captura de la red «Red personal»",
                        "Para la captura de la red «Pareja» de alumno: Ha entrado en la red una máquina de otra persona."):
                assert any(x.lower()==que.lower() for x in apuntes),(que,apuntes)
            e.s.close(); f.s.close(); h.s.close(); e1.s.close()

        # Al reiniciar el portal no queda ninguna
        async with portal(datos) as (_,base):
            x=await mirar("alumno",2)
            assert x["puede"] and x["capturas"]==[] and not x["ocupada"],x
            assert await capturadas("alumno")=={} and not list((datos/"tramas").iterdir())
            await archivo("alumno",seis,404)
    print("Capturas: bien.")


asyncio.run(principal())
