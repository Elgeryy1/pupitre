"""Red paso a paso con el conmutador de verdad y tramas inventadas: quién puede, ARP y ping uno a uno,
abandono, topes, otra red sin afectar, una máquina ajena que entra, examen y reinicio."""
import asyncio
from contextlib import closing
import json
import os
import socket
import sqlite3
import time

import aiohttp
from papelera import preparar
from solo_base import portales, rust, tramo_de_puertos

os.environ["VDI_PRUEBA_COMPARTIDA"]="1"
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"
tramo_de_puertos()
LOCAL="127.0.0.1"
SECRETO=b"contrasena-que-no-debe-salir"
TODAS=b"\xff"*6


def inicio(a):
    preparar(a)     # «e» y «f» del alumno 4, «g» de la 5, que es de otra categoría
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('h','h',6,6,'base','h','vdi-h',1024,1,'aislada','apagado',0)")
    for i,nombre,clase,dueno in ((1,"Clase","grupo",3),(2,"Del alumno","grupo",4)):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,?,?,?,'general','A',?,1,0,1,1)",i,nombre,clase,dueno,f"10.100.{i}.0/24")
    a.hacer("INSERT INTO compartido VALUES('red','1','grupo','general/A')")
    for e,red,numero in (("e",1,100),("h",1,101),("f",2,100),("e",2,101)):
        a.hacer("INSERT INTO tarjetas VALUES(?,?,?,?,'')",e,red,1 if red==1 else 2,numero)


def bd(datos,sql,*a):
    with closing(sqlite3.connect(datos/"portal.db",timeout=10)) as db:
        r=db.execute(sql,a).fetchall()
        db.commit()
        return r


async def hasta(cosa,plazo=10,que=""):
    fin=time.monotonic()+plazo
    while not (r:=await cosa()):
        assert time.monotonic()<fin,que
        await asyncio.sleep(.15)
    return r


class Tarjeta:
    """Hace de la tarjeta de red de una máquina: manda y recibe tramas por su puerto."""
    def __init__(self,datos,escritorio,red):
        (puerto,mac),=bd(datos,"SELECT puerto,mac FROM enchufes WHERE escritorio=? AND red=?",escritorio,red)
        self.mac=bytes.fromhex(mac.replace(":",""))
        self.conmutador=int(json.loads(bd(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")[0][0]))
        self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.s.bind((LOCAL,puerto))
        self.s.settimeout(.3)

    def mandar(self,destino,tipo,carga):
        self.s.sendto(destino+self.mac+tipo+carga,(LOCAL,self.conmutador))

    def recibe(self):
        """Lo que haya llegado, en poco rato."""
        l=[]
        while True:
            try:
                l.append(self.s.recv(65535))
            except (TimeoutError,BlockingIOError):
                return l


def arp(operacion,de,ip_de,ip_a):
    return bytes([0,1,8,0,6,4,0,operacion])+de+bytes([10,100,1,ip_de])+bytes(6)+bytes([10,100,1,ip_a])


def ping(vez):
    icmp=bytes([8,0,0,0,0,1,0,vez])+SECRETO
    return bytes([0x45,0,0,20+len(icmp),0,0,0,0,64,1,0,0,10,100,1,100,10,100,1,101])+icmp


ARP,IP=b"\x08\x06",b"\x08\x00"


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(inicio) as (a,_,datos,sesiones):
        sesiones["libre"]=a.abrir_sesion(6)
        fila=a.db.execute("SELECT * FROM sesiones WHERE persona=6").fetchone()
        bd(datos,f"INSERT INTO sesiones VALUES({','.join('?'*len(fila))})",*fila)

        async with rust(datos) as base:
            async def pedir(rol,metodo,ruta,cuerpo=None,cod=200):
                h={"Origin":base}
                if rol:
                    h["Cookie"]="vdi_sesion="+sesiones[rol]
                async with cliente.request(metodo,f"{base}/api/{ruta}",json=cuerpo,headers=h) as r:
                    d=await r.json()
                    assert r.status==cod,(rol,metodo,ruta,cuerpo,r.status,d)
                    return d
            async def paso(rol,red,accion="",cod=200,**mas):
                return await pedir(rol,"POST",f"red-viva/{red}/paso",{"accion":accion,**mas},cod)
            async def empezar(rol,red,modo="paso",tipos=("arp","icmp","tcp"),cod=200,**mas):
                return await paso(rol,red,"empezar",cod,modo=modo,tipos=list(tipos),**mas)
            async def cuando(rol,red,cumple,que):
                async def mira():
                    x=await paso(rol,red)
                    assert x["activa"],(que,x)
                    return x["estado"] if x["estado"] and cumple(x["estado"]) else None
                return await hasta(mira,que=que)

            # Quién puede
            await empezar(None,1,cod=401)
            for rol,red,cod in (("alumno",1,403),("libre",2,404),("docente",2,403),("alumno",99,404)):
                await empezar(rol,red,cod=cod)
                await paso(rol,red,cod=cod)
            await empezar("docente",1,tipos=(),cod=400)
            await empezar("docente",1,tipos=("inventado",),cod=400)
            await empezar("docente",1,entre=["e","e"],cod=400)
            await empezar("docente",1,entre=["e","f"],cod=400)

            for rol,e in (("alumno","e"),("alumno","f"),("libre","h")):
                await pedir(rol,"POST",f"escritorios/{e}/encender",{})
            async def listas():
                return len(bd(datos,"SELECT * FROM enchufes"))==4
            await hasta(listas,que="sin enchufes")
            e,h=Tarjeta(datos,"e",1),Tarjeta(datos,"h",1)
            e2,f=Tarjeta(datos,"e",2),Tarjeta(datos,"f",2)
            async def pasa():
                e.mandar(h.mac,IP,b"hola")
                return h.recibe()
            await hasta(pasa,que="el conmutador no une las tarjetas")

            def llega(a,b):
                b.recibe()
                a.mandar(b.mac,IP,ping(9))
                return bool(b.recibe())

            # ARP y ping, uno a uno
            x=await empezar("docente",1)
            assert x["activa"] and not x["grabar"],x
            await cuando("docente",1,lambda s: s["detener"],"no empieza")
            assert [y[0] for y in bd(datos,"SELECT que FROM registro WHERE que LIKE 'Paso%'")]==["Paso a paso en la red «Clase»"]
            for rol in ("alumno","libre"):
                avisos=await pedir(rol,"GET","red-viva/avisos")
                assert [(y["red"],y["grabar"],y["quien"]) for y in avisos["pasos"]]==[(1,False,"Docente")],(rol,avisos)
            assert (await pedir("alumno","GET","red-viva/escritorio/e"))["pasos"]
            await empezar("gestor",1,cod=409)
            assert (await paso("gestor",1))=={"activa":False,"motivo":None,"lleva":"Docente"}
            await paso("gestor",1,"salir")

            e.recibe(); h.recibe()
            e.mandar(TODAS,ARP,arp(1,e.mac,100,101))
            assert not h.recibe()
            s=await cuando("docente",1,lambda s: s["cola"]==1,"no espera el ARP")
            p=s["pasos"][-1]
            assert (p["de"],p["a"],p["tipo"],p["titulo"])==("e","todos","arp","¿Quién tiene 10.100.1.101?"),p
            assert s["actual"]==p["n"] and 100<s["quedan"]<=120,s
            # La otra red va como siempre
            assert llega(e2,f) and llega(f,e2)
            await paso("docente",1,"siguiente",n=p["n"])
            assert len(h.recibe())==1
            h.mandar(e.mac,ARP,arp(2,h.mac,101,100))
            assert not e.recibe()
            s=await cuando("docente",1,lambda s: s["cola"]==1,"no espera la respuesta")
            assert s["pasos"][-1]["titulo"]=="10.100.1.101 la tengo yo" and s["pasos"][-1]["de"]=="h",s
            await paso("docente",1,"siguiente",n=s["actual"])
            assert len(e.recibe())==1
            for vez in (1,2):
                e.mandar(h.mac,IP,ping(vez))
            s=await cuando("docente",1,lambda s: s["cola"]==2,"no esperan los ping")
            assert not h.recibe() and s["pasos"][-1]["tipo"]=="icmp",s
            assert SECRETO.decode() not in json.dumps(s)
            await paso("docente",1,"siguiente",n=s["actual"])
            await paso("docente",1,"siguiente",n=s["actual"])      # pulsar dos veces no suelta dos
            assert len(h.recibe())==1
            await paso("docente",1,"pasar")
            assert len(h.recibe())==1
            await cuando("docente",1,lambda s: not s["detener"],"no deja pasar")
            assert llega(e,h)

            # La puerta de enlace la contesta el conmutador: se ven la pregunta y la respuesta
            await paso("docente",1,"detener")
            await cuando("docente",1,lambda s: s["detener"],"no vuelve a detener")
            e.recibe()
            e.mandar(TODAS,ARP,arp(1,e.mac,100,254))
            s=await cuando("docente",1,lambda s: s["cola"]==1,"no espera la pregunta")
            assert s["pasos"][-1]["a"]=="servicio",s
            await paso("docente",1,"siguiente",n=s["actual"])
            s=await cuando("docente",1,lambda s: s["pasos"][-1]["de"]=="servicio","sin respuesta")
            assert not e.recibe()
            await paso("docente",1,"siguiente",n=s["actual"])
            assert len(e.recibe())==1

            # Un cable cortado sigue cortado
            e.mandar(h.mac,IP,ping(3))
            s=await cuando("docente",1,lambda s: s["cola"]==1,"no espera")
            await pedir("docente","POST","red-viva/1/cable",{"escritorio":"h","cortar":True})
            await paso("docente",1,"siguiente",n=s["actual"])
            assert not h.recibe()
            await pedir("docente","POST","red-viva/1/cable",{"escritorio":"h","cortar":False})

            # Abandono: sin preguntar, en segundos sigue todo
            e.mandar(h.mac,IP,ping(4))
            await cuando("docente",1,lambda s: s["cola"]==1,"no espera")
            antes=time.monotonic()
            async def sale():
                return h.recibe()
            await hasta(sale,plazo=10,que="se queda detenido al irse")
            assert time.monotonic()-antes<8.5
            assert llega(e,h)
            x=await paso("docente",1)
            assert not x["activa"] and "dejado de mirar" in x["motivo"],x
            assert "pasos" not in await pedir("alumno","GET","red-viva/avisos")

            # Salir suelta lo que espera
            await empezar("docente",1,tipos=("icmp",),entre=["e","h"])
            await cuando("docente",1,lambda s: s["detener"],"no empieza")
            e.mandar(TODAS,ARP,arp(1,e.mac,100,101))
            assert len(h.recibe())==1       # no está en los tipos elegidos
            for vez in range(40):
                e.mandar(h.mac,IP,ping(vez))
            s=await cuando("docente",1,lambda s: s["cola"]==32 and s["llenas"]==8,"sin tope de cola")
            assert len(h.recibe())==8
            await paso("docente",1,"salir")
            assert len(h.recibe())==32

            # Grabar no detiene
            await empezar("alumno",2,"grabar")
            await cuando("alumno",2,lambda s: s["grabando"],"no graba")
            assert llega(e2,f)
            s=await cuando("alumno",2,lambda s: s["pasos"],"no apunta")
            assert s["cola"]==0 and s["pasos"][0]["de"]=="e" and s["pasos"][0]["a"]=="f",s
            await paso("alumno",2,"parar")
            await cuando("alumno",2,lambda s: not s["grabando"],"no para de grabar")
            await paso("alumno",2,"salir")

            # Entra una máquina de otra persona en la red de quien es de alumnado
            await empezar("alumno",2)
            await cuando("alumno",2,lambda s: s["detener"],"no empieza")
            f.recibe()
            e2.mandar(f.mac,IP,ping(5))
            await cuando("alumno",2,lambda s: s["cola"]==1,"no espera")
            await pedir("gestor","POST","redes/2/conectar",{"escritorios":["h"]})
            assert len(f.recibe())==1
            x=await paso("alumno",2,cod=403)
            assert llega(e2,f)
            await pedir("gestor","POST","redes/2/conectar",{"escritorios":["h"],"quitar":True})
            x=await paso("alumno",2)
            assert not x["activa"] and "otra persona" in x["motivo"],x

            # En examen no, y si empieza uno se suelta
            await empezar("docente",1)
            await cuando("docente",1,lambda s: s["detener"],"no empieza")
            h.recibe()
            e.mandar(h.mac,IP,ping(6))
            await cuando("docente",1,lambda s: s["cola"]==1,"no espera")
            bd(datos,"INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,600,'{}','{}','curso',1)")
            bd(datos,"INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e',4,'E',?,'dentro')",time.time()+86400)
            await pedir("alumno","GET","red-viva/avisos")      # cualquier petición lo vuelve a mirar
            assert len(h.recibe())==1
            await empezar("docente",1,cod=409)
            await empezar("alumno",2,cod=409)
            bd(datos,"DELETE FROM examen_puestos")
            bd(datos,"DELETE FROM examenes")

            await empezar("docente",1)
            await cuando("docente",1,lambda s: s["detener"],"no empieza")
            e.mandar(h.mac,IP,ping(7))
            await cuando("docente",1,lambda s: s["cola"]==1,"no espera")
        for t in (e,h,e2,f):
            t.s.close()

        # Tras reiniciar el portal no queda nada detenido
        async with rust(datos) as base:
            x=await paso("docente",1)
            assert x=={"activa":False,"motivo":None,"lleva":None},x
            e,h=Tarjeta(datos,"e",1),Tarjeta(datos,"h",1)
            async def pasa():
                e.mandar(h.mac,IP,ping(8))
                return h.recibe()
            await hasta(pasa,que="algo sigue detenido")
        e.s.close(); h.s.close()
    print("Red paso a paso: bien.")


asyncio.run(principal())
