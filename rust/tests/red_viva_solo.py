"""Red viva: quién puede ver cada mapa, cortar y conectar cables de verdad en el conmutador, y mirar el tráfico sin contenido."""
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

# Para leer y tocar la base con el portal en marcha
os.environ["VDI_PRUEBA_COMPARTIDA"]="1"
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"
tramo_de_puertos()
LOCAL="127.0.0.1"
SECRETO=b"contrasena-que-no-debe-salir"


def inicio(a):
    preparar(a)     # «e» y «f» del alumno 4, «g» de la 5, que es de otra categoría
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('h','h',6,6,'base','h','vdi-h',1024,1,'aislada','apagado',0)")
    for i,nombre,clase,dueno in ((1,"Clase","grupo",3),(2,"Red personal","personal",4),(3,"De gestión","grupo",2),(4,"Del alumno con ajenas","grupo",4)):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,?,?,?,'general','A',?,1,0,1,1)",i,nombre,clase,dueno,f"10.100.{i}.0/24")
    for i in (1,3):
        a.hacer("INSERT INTO compartido VALUES('red',?,'grupo','general/A')",str(i))
    for e,red,numero in (("e",1,100),("h",1,101),("g",1,102),("f",2,100),("e",2,101),("h",4,100)):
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
        await asyncio.sleep(.1)
    return r


class Tarjeta:
    """Hace de la tarjeta de red de una máquina: manda y recibe tramas por su puerto."""
    def __init__(self,datos,escritorio,red):
        (puerto,mac,uuid),=bd(datos,"SELECT n.puerto,n.mac,n.escritorio FROM enchufes n WHERE escritorio=? AND red=?",escritorio,red)
        self.mac=bytes.fromhex(mac.replace(":",""))
        self.conmutador=int(json.loads(bd(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")[0][0]))
        self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.s.bind((LOCAL,puerto))
        self.s.settimeout(.25)

    def mandar(self,a,carga):
        self.s.sendto(a.mac+self.mac+carga,(LOCAL,self.conmutador))

    def llega(self,de):
        """Lo que mande la otra, en poco rato."""
        while True:
            try:
                self.s.recv(65535)
            except (TimeoutError,BlockingIOError):
                break
        de.mandar(self,b"\x08\x00hola")
        try:
            return self.s.recv(65535)[6:12]==de.mac
        except TimeoutError:
            return False


def tcp(puerto):
    ip=bytes([0x45,0,0,0,0,0,0,0,64,6,0,0,10,100,1,100,10,100,1,101])
    return b"\x08\x00"+ip+(40000).to_bytes(2,"big")+puerto.to_bytes(2,"big")+SECRETO


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente, portales(inicio) as (a,_,datos,sesiones):
        # La copia para Rust ya está hecha: la sesión que falta se apunta en ella.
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
            async def cable(rol,red,escritorio,cortar,cod=200):
                return await pedir(rol,"POST",f"red-viva/{red}/cable",{"escritorio":escritorio,"cortar":cortar},cod)
            async def mapa(rol,red):
                return await pedir(rol,"GET",f"red-viva/{red}")
            def nodo(m,i):
                return next(n for n in m["nodos"] if n["id"]==i)

            # Quién ve qué
            await pedir(None,"GET","red-viva",cod=401)
            ids=lambda l: sorted(x["id"] for x in l)
            assert ids(await pedir("alumno","GET","red-viva"))==[2]
            assert ids(await pedir("docente","GET","red-viva"))==[1]
            assert ids(await pedir("libre","GET","red-viva"))==[]
            assert ids(await pedir("gestor","GET","red-viva"))==[1,2,3,4]
            for rol,red,cod in (("alumno",1,403),("alumno",4,403),("alumno",3,403),("libre",2,404),("docente",3,403),("docente",2,403),("alumno",99,404)):
                await pedir(rol,"GET",f"red-viva/{red}",cod=cod)
                await pedir(rol,"POST",f"red-viva/{red}/trafico",{},cod)
                await cable(rol,red,"e",True,cod)
            assert not bd(datos,"SELECT * FROM red_cortes")
            m=await mapa("docente",1)
            assert [n["id"] for n in m["nodos"]]==["e","h"] and m["otros"]==1 and m["prueba"] is True,m
            assert nodo(m,"e")["ip"]=="10.100.1.100" and not nodo(m,"e")["unido"]
            assert (await pedir("alumno","GET","red-viva/avisos"))=={"cortes":[],"miran":[],"mapas":True}
            assert (await pedir("libre","GET","red-viva/avisos"))["mapas"] is False
            assert (await pedir("docente","GET","red-viva/avisos"))["mapas"] is True

            await cable("docente",1,"f",True,404)
            await cable("docente",1,"g",True,404)       # de otra categoría
            await pedir("docente","POST","red-viva/1/cable",{"escritorio":"e"},400)
            await pedir("docente","POST","red-viva/1/cable",{"cortar":True},400)

            # Máquinas en marcha, con tráfico de verdad por el conmutador
            await pedir("alumno","POST","escritorios/e/encender",{})
            await pedir("libre","POST","escritorios/h/encender",{})
            async def listas():
                return len(bd(datos,"SELECT * FROM enchufes WHERE red=1"))==2
            await hasta(listas,que="sin enchufes")
            e,h=Tarjeta(datos,"e",1),Tarjeta(datos,"h",1)
            async def pasa():
                return h.llega(e)
            await hasta(pasa,que="el conmutador no une las tarjetas")
            assert nodo(await mapa("docente",1),"e")["unido"]

            async def contado():
                e.mandar(h,tcp(80))
                e.mandar(h,b"\x08\x06resto")
                t=await pedir("docente","POST","red-viva/1/trafico",{})
                return t if not t["prueba"] else None
            t=await hasta(contado,que="no se cuenta")
            hay={(f["de"],f["a"],f["tipo"],f["puerto"]) for f in t["flujos"]}
            assert ("e","h","tcp",80) in hay,t
            assert SECRETO.decode() not in json.dumps(t)
            assert all(set(f)=={"de","a","tipo","puerto","tramas","octetos"} and f["octetos"]>0 for f in t["flujos"]),t

            # Quienes están en la red lo saben; los demás, no
            for rol in ("alumno","libre"):
                x=await pedir(rol,"GET","red-viva/avisos")
                assert [(y["red"],y["quienes"]) for y in x["miran"]]==[(1,["Docente"])],(rol,x)
            assert (await pedir("docente","GET","red-viva/avisos"))["miran"]==[]
            assert (await pedir("alumno","GET","red-viva/escritorio/e"))["miran"]
            await pedir("libre","GET","red-viva/escritorio/e",cod=404)
            assert (await mapa("docente",1))["miran"]==["Docente"]
            assert [x[0] for x in bd(datos,"SELECT que FROM registro WHERE que LIKE 'Mira%'")]==["Mira el tráfico de la red «Clase»"]

            # Cortar y conectar, al momento
            await cable("alumno",1,"e",True,403)
            await cable("docente",1,"e",True)
            await cable("docente",1,"e",True)       # repetirlo no cambia nada
            await asyncio.sleep(.3)
            assert not h.llega(e) and not e.llega(h)
            n=nodo(await mapa("docente",1),"e")
            assert n["cortado"]["por"]=="Docente" and n["puede"] and n["unido"],n
            for rol in ("alumno","docente"):
                assert [(x["escritorio"],x["red"],x["por"]) for x in (await pedir(rol,"GET","red-viva/avisos"))["cortes"]]==[("e",1,"Docente")]
            assert (await pedir("libre","GET","red-viva/avisos"))["cortes"]==[]
            ficha=await pedir("alumno","GET","recursos/escritorio/e")
            assert [t.get("cortada",False) for t in ficha["tarjetas"]]==[True,False],ficha
            assert bd(datos,"SELECT que FROM registro WHERE que LIKE 'Corta%' LIMIT 1")[0][0]=="Corta el cable de «e» de alumno en la red «Clase»"

        e.s.close(); h.s.close()
        # El corte sigue tras reiniciar el portal
        async with rust(datos) as base:
            assert nodo(await mapa("docente",1),"e")["cortado"]
            e,h=Tarjeta(datos,"e",1),Tarjeta(datos,"h",1)
            await asyncio.sleep(.3)
            assert not h.llega(e)

            # En un examen manda el examen: ni se corta ni se conecta, y el corte de antes espera
            bd(datos,"INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,600,'{}','{}','curso',1)")
            bd(datos,"INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e',4,'E',?,'dentro')",time.time()+86400)
            await cable("docente",1,"e",False,409)
            await cable("docente",1,"e",True,409)
            await pedir("alumno","POST","red-viva/2/trafico",{},409)
            await cable("alumno",2,"e",True,409)
            await cable("docente",1,"h",True)       # otro cambio: se vuelve a mandar la configuración
            await cable("docente",1,"h",False)
            async def pasa():
                return h.llega(e)
            await hasta(pasa,que="el corte no espera al examen")
            n=nodo(await mapa("docente",1),"e")
            assert n["examen"] and not n["puede"],n
            assert (await pedir("alumno","GET","red-viva/avisos"))["cortes"]==[]
            bd(datos,"DELETE FROM examen_puestos")
            bd(datos,"DELETE FROM examenes")
            await cable("docente",1,"e",False)
            await hasta(pasa,que="no vuelve al conectarlo")
            assert not bd(datos,"SELECT * FROM red_cortes")

            # La red propia: la dueña corta y conecta, pero no lo que haya cortado quien da clase
            await cable("alumno",2,"f",True)
            await cable("alumno",2,"f",False)
            await cable("gestor",2,"f",True)
            assert nodo(await mapa("alumno",2),"f")["puede"] is False
            await cable("alumno",2,"f",False,403)
            await cable("alumno",2,"f",True)        # sigue siendo de la gestión
            await cable("alumno",2,"f",False,403)
            await cable("gestor",2,"f",False)
            # Si quien da clase corta lo que ya estaba cortado, pasa a ser suyo
            await cable("alumno",2,"f",True)
            await cable("gestor",2,"f",True)
            await cable("alumno",2,"f",False,403)
            await cable("gestor",2,"f",False)

            # Sin tráfico, con el motor de pruebas, un ejemplo y dicho; y sin preguntar se deja de mirar
            await asyncio.sleep(6.5)
            t=await pedir("alumno","POST","red-viva/2/trafico",{})
            assert t["prueba"] is True and {f["de"] for f in t["flujos"]}<= {"e","f","todos","servicio"},t
            assert (await pedir("libre","GET","red-viva/avisos"))["miran"]==[]

            # Al quitar la máquina de la red o borrar la red, el corte se va con ella
            await cable("docente",1,"e",True)
            await cable("docente",1,"h",True)
            await pedir("docente","POST","redes/1/conectar",{"escritorios":["e"],"quitar":True})
            assert bd(datos,"SELECT escritorio FROM red_cortes")==[("h",)]
            await pedir("docente","DELETE","redes/1")
            assert not bd(datos,"SELECT * FROM red_cortes")
        e.s.close(); h.s.close()
    print("Red viva: bien.")


asyncio.run(principal())
