"""El conmutador del portal sin Python: puertos al encender, configuración enviada, tráfico, caídas y cierre."""
import asyncio
from contextlib import asynccontextmanager, closing
import datetime
import json
import logging
import os
from pathlib import Path
import signal
import socket
import sqlite3
import sys
import tempfile
import time
from xml.etree import ElementTree

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, web

logging.getLogger("vdi").setLevel(logging.CRITICAL)      # los fallos de Python son a propósito
BIN=Path(sys.argv[1]).resolve()
LOCAL="127.0.0.1"
AVISO="Para e inicia el escritorio para recuperar la red de prácticas."
TODOS=b"\xff"*6
# Apunta lo que recibe y se lo pasa al de verdad
ESPIA="""#!{python}
import subprocess,sys
with open({apuntes!r},"a") as f, subprocess.Popen([{real!r},*sys.argv[1:]],stdin=-1,text=True) as p:
    for l in sys.stdin:
        f.write(l); f.flush()
        p.stdin.write(l); p.stdin.flush()
"""


class Motor(Falso):
    """Prepara las tarjetas como al definir la máquina de verdad."""
    reset=Falso.reiniciar

    def __init__(self,discos=("e","f","g","h","i","d1","d2","t")):
        super().__init__()
        self.nuevo("vdi-base")
        for i in discos:
            self.nuevo("vdi-"+i,"vdi-base")

    def dominio(self,_):        # los límites de internet y disco necesitan libvirt
        return None

    def encender(self,e):
        raiz=ElementTree.fromstring("<domain><devices><interface type='network'/></devices></domain>")
        MODULOS[id(self)].redes.dominio(e,raiz)
        super().encender(e)


MODULOS={}
montar=web.montar
def apuntar(datos,motor):
    app=montar(datos,motor)
    MODULOS[id(motor)]=app[web.PORTAL].por_nombre["recursos"]
    return app
web.montar=apuntar


def escritorio(a,i,dueno,estado="apagado",**k):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada',?,0,'linux')",i,i.upper(),dueno,i,k.pop("volumen","vdi-"+i),estado)
    for c,v in k.items():
        a.hacer(f"UPDATE escritorios SET {c}=? WHERE id=?",v,i)


def inicio(a):
    preparar(a)     # «e» y «f» del alumno 4, «g» de la 5, que es de otra categoría
    a.hacer("UPDATE escritorios SET so='linux'")
    a.hacer("UPDATE escritorios SET red='internet',red_sitio=1,limites='{\"practicas\": 7}' WHERE id='e'")
    a.hacer("UPDATE escritorios SET limites='{\"practicas\": 0}' WHERE id='f'")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('dep','Dep',3,'general',1)")
    escritorio(a,"h",6)
    escritorio(a,"i",6,red="internet")
    for i in ("d1","d2"):
        escritorio(a,i,3 if i=="d1" else 2,despliegue="dep")          # cada alumno puede tener dos en marcha
    escritorio(a,"t",3,temporal=1)
    for i,nombre,clase,dueno,rango,dhcp,falsear,proteger in ((1,"Uno","grupo",3,"10.100.1.0/24",1,0,1),(2,"Dos","grupo",3,"10.100.2.0/25",0,1,1),
                                                             (3,"Tres","grupo",3,"192.168.7.0/27",1,0,0),(4,"Red personal","personal",4,"10.100.5.0/24",1,1,1)):
        a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,?,?,?,'general','A',?,?,?,?,1)",i,nombre,clase,dueno,rango,dhcp,falsear,proteger)
    for t in (("e",1,2,100,""),("e",2,0,42,""),("e",3,3,10,""),("f",1,2,101,""),("f",4,1,100,""),("g",3,1,11,""),("h",1,1,103,"52:54:01:aa:bb:cc"),("d1",1,1,104,""),("d2",3,1,12,""),("t",2,1,50,"")):
        a.hacer("INSERT INTO tarjetas VALUES(?,?,?,?,?)",*t)
    a.ajustar("limites",{"general":{"practicas":500},"categorias":{"otra":{"practicas":20}}})


@asynccontextmanager
async def carpeta(conmutador="real"):
    """Una copia del programa con el conmutador que toque al lado."""
    with tempfile.TemporaryDirectory(dir=BIN.parent,prefix="enchufes-") as t:
        t=Path(t)
        os.link(BIN,t/"pupitre")
        if conmutador=="real":
            os.link(BIN.with_name("conmutador"),t/"conmutador")
        elif conmutador:
            (t/"conmutador").write_text(conmutador.format(python=sys.executable,real=str(BIN.with_name("conmutador")),apuntes=str(t/"apuntes")))
            (t/"conmutador").chmod(0o755)
        yield t


class Portal:
    def __init__(self,proceso,base,errores):
        self.proceso,self.base,self.pid,self.errores=proceso,base,proceso.pid,errores

    async def pedir(self,cliente,sesion,metodo,ruta,datos=None,estado=200):
        async with cliente.request(metodo,f"{self.base}/api/{ruta}",json=datos,headers={"Origin":self.base,"Cookie":"vdi_sesion="+sesion}) as r:
            d=await r.json()
            assert r.status==estado,(ruta,r.status,d)
            return d


@asynccontextmanager
async def portal(donde,datos,fin=signal.SIGTERM):
    """Al salir no puede quedar ningún conmutador, se cierre como se cierre."""
    with open(donde/"errores","a+") as errores:
        p=await asyncio.create_subprocess_exec(donde/"pupitre",stdout=-1,stderr=errores,
            env={**os.environ,"VDI_PUERTO":"0","VDI_ESCUCHA":LOCAL,"VDI_DATOS":str(datos),"PUPITRE_MODO":"solo"})
        try:
            linea=(await asyncio.wait_for(p.stdout.readline(),20)).decode().strip()
            assert linea.startswith("Pupitre en http://"),(linea,(donde/"errores").read_text())
            yield Portal(p,linea.removeprefix("Pupitre en "),donde/"errores")
        finally:
            suyos=hijos(p.pid)
            if p.returncode is None:
                p.send_signal(fin)
            await p.wait()
        await hasta(lambda: not any(map(vivo,suyos)),2,"queda un conmutador")


def ficha(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()
    except (FileNotFoundError,ProcessLookupError):
        return ["X","0"]

def vivo(pid):
    return ficha(pid)[0] not in "XZ"

def hijos(pid):
    return [int(x) for x in os.listdir("/proc") if x.isdigit() and (f:=ficha(x))[1]==str(pid) and f[0]!="Z"]

def puerto_de(pid):
    """El que tiene de verdad: si el pedido estaba ocupado, es otro."""
    suyos={os.readlink(x) for x in Path(f"/proc/{pid}/fd").iterdir()}
    l=[x.split() for x in Path("/proc/net/udp").read_text().splitlines()[1:]]
    return next(int(x[1].split(":")[1],16) for x in l if f"socket:[{x[9]}]" in suyos)

def apuntadas(donde):
    """Líneas completas: la última puede estar escribiéndose."""
    return (donde/"apuntes").read_text().split("\n")[:-1]

async def hasta(cosa,plazo,que):
    fin=time.monotonic()+plazo
    while not (r:=cosa()):
        assert time.monotonic()<fin,que() if callable(que) else que
        await asyncio.sleep(.02)
    return r

async def esperar(a,i,*estados):
    await hasta(lambda: (a.escritorio(i) or {}).get("estado") in estados,10,lambda: (i,estados,a.escritorio(i)))

def leer(datos,sql):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        return db.execute(sql).fetchall()


# Lo mismo que Python
def normal(linea):
    """Sin los puertos, que dependen de lo que esté libre en cada momento."""
    d=json.loads(linea or '{"redes": [], "tarjetas": []}')
    assert list(d)==["redes","tarjetas"]
    assert all(list(x)==["id","falsear","servidor","prefijo","dadas"] for x in d["redes"]) and all(list(x)==["puerto","red","mac","ip","mbps"] for x in d["tarjetas"]),d
    puertos=[x["puerto"] for x in d["tarjetas"]]
    assert len(set(puertos))==len(puertos) and all(20000<=p<28000 for p in puertos),puertos
    return sorted(d["redes"],key=lambda x:x["id"]),sorted(({k:v for k,v in x.items() if k!="puerto"} for x in d["tarjetas"]),key=lambda x:(x["red"],x["mac"]))


async def paridad(cliente):
    motor=Motor()
    async with portales(inicio,motor) as (a,original,datos,sesiones), carpeta(ESPIA) as donde:
        redes=MODULOS[id(motor)].redes
        lineas=lambda: apuntadas(donde)
        ultima=lambda: next((l for l in reversed(lineas()) if "redes" in l),None)
        async with portal(donde,datos) as p:
            async def misma(que=""):
                await hasta(lambda: normal(ultima())==normal(redes.enviado),5,lambda: (que,normal(redes.enviado),normal(ultima())))
                for rol in ("docente","admin"):       # conectados o no, según cada portal
                    await igual(cliente,original,p.base,sesiones,rol,"GET","redes",None,200)
            async def pedir(rol,metodo,ruta,d=None,estado=200):
                r=await igual(cliente,original,p.base,sesiones,rol,metodo,ruta,d,estado)
                await misma((rol,metodo,ruta,d))
                return r
            async def quieto(*x):
                """No cambia nada de lo que usa el conmutador: no se le manda otra vez."""
                antes=len([l for l in lineas() if "redes" in l])
                await pedir(*x)
                assert len([l for l in lineas() if "redes" in l])==antes,x
            async def encender(rol,i):
                await igual(cliente,original,p.base,sesiones,rol,"POST",f"escritorios/{i}/encender",{},200)
                await esperar(a,i,"listo")
                await misma(i)
            await hasta(lambda: (donde/"apuntes").exists() and ultima(),5,"sin configuración inicial")
            await misma()
            # Encender: permitido y denegado
            await quieto("alumno","POST","escritorios/g/encender",{},404)
            await quieto("docente","POST","escritorios/g/encender",{},404)
            await encender("alumno","e")
            assert len(json.loads(ultima())["tarjetas"])==3
            for rol,i in (("docente","f"),("admin","g"),("gestor","h"),("docente","i")):
                await encender(rol,i)
            por_red={x["red"]:x for x in normal(ultima())[1] if x["mac"]=="52:54:01:aa:bb:cc"}
            assert por_red[1]["mbps"]==500 and {x["mbps"] for x in normal(ultima())[1]}=={7,10000,20,500}
            await quieto("alumno","POST","escritorios/e/encender",{})
            for orden in ("reiniciar","reset"):
                await igual(cliente,original,p.base,sesiones,"alumno","POST",f"escritorios/e/{orden}",{},200)
                await esperar(a,"e","listo")
                await misma(orden)
            # Redes en marcha
            for d in (dict(proteger=False),dict(proteger=True),dict(dhcp=False),dict(dhcp=True),dict(falsear=True),dict(rango="10.100.9.0/26")):
                await pedir("docente","POST","redes/1",d)
            await quieto("docente","POST","redes/1",dict(nombre="Otra"))
            await quieto("docente","POST","redes/1",dict(rango="8.8.8.0/24"),400)
            await quieto("alumno","POST","redes/1",dict(dhcp=False),404)
            await pedir("alumno","POST","redes/4",dict(dhcp=False))
            await pedir("docente","POST","redes/1/conectar",dict(escritorios=["d2"]))        # parado: solo cambian las direcciones dadas
            await quieto("docente","POST","redes/2/conectar",dict(escritorios=["h"]))       # en marcha: vale desde el siguiente encendido
            await pedir("docente","POST","redes/1/conectar",dict(escritorios=["f"],quitar=True))       # el cable se corta ya
            await pedir("admin","POST","recursos/escritorio/e/redes",dict(redes=[3,0,1]))
            # Límites, también en marcha
            await pedir("docente","POST","recursos/escritorio/e/limites",dict(limites=dict(practicas=3)))
            await quieto("docente","POST","recursos/escritorio/e/limites",dict(limites=dict(practicas=501)),403)
            await quieto("alumno","POST","recursos/escritorio/e/limites",dict(limites=dict(practicas=1)),403)
            await quieto("docente","POST","recursos/escritorio/e/limites",dict(limites=dict(practicas=3,bajada=5)))
            await pedir("docente","POST","recursos/escritorio/e/limites",dict(limites={}))
            await pedir("admin","POST","limites",dict(limites=dict(practicas=80)))
            await pedir("admin","POST","limites",dict(limites=dict(practicas=90),categoria="general"))
            await pedir("admin","POST","limites",dict(limites=dict(practicas=0),categoria="otra"))
            await quieto("gestor","POST","limites",dict(limites=dict(practicas=1)),403)
            # Despliegues y paradas
            for orden,estado in (("encender","listo"),("apagar","apagado"),("encender","listo"),("forzar","apagado")):
                await igual(cliente,original,p.base,sesiones,"docente","POST",f"despliegues/dep/{orden}",{},200)
                for i in ("d1","d2"):
                    await esperar(a,i,estado)
                await misma(("despliegue",orden))
            for rol,i,orden in (("alumno","f","apagar"),("gestor","h","forzar")):
                await igual(cliente,original,p.base,sesiones,rol,"POST",f"escritorios/{i}/{orden}",{},200)
                await esperar(a,i,"apagado")
                await misma((i,orden))
            await encender("gestor","h")        # ahora con la red que se conectó en marcha
            assert {x["red"] for x in normal(ultima())[1] if x["mac"]=="52:54:01:aa:bb:cc"}=={1} and len(normal(ultima())[1])==5
            # Un temporal se va al parar
            await encender("docente","t")
            await igual(cliente,original,p.base,sesiones,"docente","POST","escritorios/t/apagar",{},200)
            await hasta(lambda: not a.escritorio("t"),5,"sigue el temporal")
            redes.sincronizar()
            await misma("temporal")
            # Restaurar para la máquina y la vuelve a iniciar
            await igual(cliente,original,p.base,sesiones,"docente","POST","escritorios/h/restaurar",{})
            await esperar(a,"h","listo","apagado")
            await misma("restaurar")
            await pedir("docente","DELETE","redes/3")
            await pedir("admin","POST","almacenaje/ajustes",dict(horas=0))
            await igual(cliente,original,p.base,sesiones,"gestor","DELETE","escritorios/h",None,200)
            await hasta(lambda: not a.escritorio("h"),5,"no se borra")
            # Python no se lo dice al conmutador hasta el siguiente cambio. Rust, al confirmar.
            assert normal(redes.enviado)!=normal(json.dumps(redes.configuracion()))
            redes.sincronizar()
            await misma("borrar")
            # A la papelera. Python deja sus puertos cogidos hasta que se recupera o se borra. Aquí se sueltan al parar.
            await pedir("admin","POST","almacenaje/ajustes",dict(horas=5))
            await encender("alumno","f")
            await igual(cliente,original,p.base,sesiones,"admin","DELETE","escritorios/e",None,200)
            await esperar(a,"e","papelera")
            assert a.todos("SELECT 1 FROM enchufes WHERE escritorio='e'") and len(json.loads(redes.enviado)["tarjetas"])==2
            await hasta(lambda: len(json.loads(ultima())["tarjetas"])==1,5,"sigue el de la papelera")
        sql="SELECT escritorio,red,mac FROM enchufes WHERE escritorio<>'e' ORDER BY escritorio,puerto"
        assert leer(datos,sql)==[tuple(x) for x in a.db.execute(sql)]!=[],leer(datos,sql)
        py,rs=({k:json.loads(v) for k,v in l} for l in (a.db.execute("SELECT clave,valor FROM ajustes"),leer(datos,"SELECT clave,valor FROM ajustes")))
        py.pop("comprobacion",None)    # lo apunta Python a los 30 segundos: solo sale si el equipo va cargado
        assert {type(x.pop("conmutador")) for x in (py,rs)}=={int} and py==rs,(py,rs)
        assert not leer(datos,"SELECT 1 FROM escritorios WHERE aviso<>''"),"no ha cambiado de puerto"
        sql="SELECT escritorio,red,orden,numero,mac FROM tarjetas ORDER BY 1,2"
        assert leer(datos,sql)==[tuple(x) for x in a.db.execute(sql)]


async def reservado_de_verdad(cliente):
    """El puerto que se da al encender es el que recibe."""
    async with portales(inicio,Motor()) as (_,_,datos,sesiones), carpeta(ESPIA) as donde:
        async with portal(donde,datos) as p:
            for _ in range(5):
                for i in ("f","h"):
                    await p.pedir(cliente,sesiones["admin"],"POST",f"escritorios/{i}/encender",{})
                await hasta(lambda: len(json.loads(apuntadas(donde)[-1])["tarjetas"])==3,5,"faltan")
                l={x["mac"]:x["puerto"] for x in json.loads(apuntadas(donde)[-1])["tarjetas"] if x["red"]==1}
                s={}
                try:
                    for mac,puerto in l.items():
                        s[mac]=enchufe(puerto)
                    break
                except OSError:         # otro programa se lo ha quedado entre medias
                    for x in s.values():
                        x.close()
                    for i in ("f","h"):
                        await p.pedir(cliente,sesiones["admin"],"POST",f"escritorios/{i}/apagar",{})
            real=hijos(hijos(p.pid)[0])[0]
            puerto=puerto_de(real)
            x,y=(bytes.fromhex(m.replace(":","")) for m in s)
            uno,otro=s.values()
            with uno,otro:
                await pasa(uno,otro,puerto,TODOS+x)
                await pasa(otro,uno,puerto,x+y)


# Tráfico
def enchufe(puerto=0):
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1<<20)
    s.setblocking(False)
    try:
        s.bind((LOCAL,puerto))
    except OSError:
        s.close()
        raise
    return s

def recoger(s):
    l=[]
    while True:
        try:
            l.append(s.recvfrom(65535))
        except BlockingIOError:
            return l

async def pasa(de,a,puerto,cabeza,plazo=1):
    """Repite: nada más volver a iniciarse puede no tener aún la configuración."""
    recoger(a)
    trama=cabeza+b"\x88\xb5"+os.urandom(40)
    fin=time.monotonic()+plazo
    while (trama,(LOCAL,puerto)) not in (l:=recoger(a)):
        assert time.monotonic()<fin,(cabeza.hex(),l)
        de.sendto(trama,(LOCAL,puerto))
        await asyncio.sleep(.02)

async def rafaga(de,a,puerto,cabeza,n=100):
    recoger(a)
    for _ in range(n):
        de.sendto(cabeza+b"\x88\xb5"+bytes(986),(LOCAL,puerto))
    await asyncio.sleep(.2)
    return len(recoger(a))


async def trafico(cliente):
    """Reinicio del portal con máquinas enchufadas, tráfico, límites en marcha, caída del proceso y puerto ocupado."""
    macs={i:bytes.fromhex("5254020000")+bytes([n]) for n,i in enumerate(("e","f","g","i"))}
    s={i:enchufe() for i in macs}
    with enchufe() as x:
        fijo=x.getsockname()[1]
    def enchufados(a):
        inicio(a)
        a.hacer("UPDATE redes SET dhcp=0,falsear=0")
        a.hacer("DELETE FROM tarjetas")
        a.hacer("UPDATE escritorios SET estado='listo',limites='' WHERE id IN('e','f','g','i')")
        a.ajustar("conmutador",fijo)
        for n,(i,red) in enumerate((("e",1),("f",1),("g",3),("i",1))):
            mac=macs[i].hex(":")
            a.hacer("INSERT INTO tarjetas VALUES(?,?,1,?,?)",i,red,10+n,mac)
            a.hacer("INSERT INTO enchufes VALUES(?,?,?,?)",s[i].getsockname()[1],i,red,mac)
    async with portales(enchufados,Motor()) as (_,_,datos,sesiones), carpeta() as donde:
        antes=leer(datos,"SELECT * FROM enchufes ORDER BY 1")
        async def pasan(puerto,plazo=1):
            await pasa(s["e"],s["f"],puerto,TODOS+macs["e"],plazo)
            await pasa(s["f"],s["e"],puerto,macs["e"]+macs["f"])
        async with portal(donde,datos,signal.SIGKILL) as p:
            admin=lambda *x: p.pedir(cliente,sesiones["admin"],*x)
            await pasan(fijo)
            assert len(recoger(s["i"]))==1 and not recoger(s["g"]),"otra red, o unicast que no era suyo"
            s["e"].sendto(TODOS+macs["f"]+b"\x88\xb5"+bytes(40),(LOCAL,fijo))        # dice ser otra
            await asyncio.sleep(.1)
            assert not recoger(s["f"]) and not recoger(s["i"])
            uno=next(x for x in await admin("GET","redes") if x["id"]==1)
            assert {x["id"]: x["octetos"]>0 for x in uno["escritorios"]}=={"e":True,"f":True,"i":False} and all(x["unido"] for x in uno["escritorios"]),uno
            # Límites en marcha: por escritorio, por categoría y sin ninguno
            await admin("POST","recursos/escritorio/e/limites",dict(limites=dict(practicas=1)))
            await asyncio.sleep(.1)
            assert 25<=await rafaga(s["e"],s["f"],fijo,macs["f"]+macs["e"])<=50
            assert await rafaga(s["f"],s["e"],fijo,macs["e"]+macs["f"])==100
            await admin("POST","recursos/escritorio/e/limites",dict(limites={}))
            await asyncio.sleep(.1)
            assert await rafaga(s["e"],s["f"],fijo,macs["f"]+macs["e"])==100
            await admin("POST","limites",dict(limites=dict(practicas=1),categoria="general"))
            await asyncio.sleep(.1)
            assert 25<=await rafaga(s["f"],s["e"],fijo,macs["e"]+macs["f"])<=50
            await admin("POST","limites",dict(limites={},categoria="general"))
            # Cae y vuelve con el mismo puerto
            c,=hijos(p.pid)
            os.kill(c,signal.SIGKILL)
            otro=(await hasta(lambda: [x for x in hijos(p.pid) if x!=c],8,"no vuelve"))[0]
            await pasan(fijo,3)
            # Se corta el cable sin parar la máquina
            await admin("POST","redes/1/conectar",dict(escritorios=["i"],quitar=True))
            await asyncio.sleep(.3)    # el conmutador lo recibe justo después de la respuesta
            recoger(s["i"])
            await pasan(fijo)
            assert not recoger(s["i"])
        await asyncio.sleep(.1)
        quedan=[x for x in antes if x[1]!="i"]
        assert leer(datos,"SELECT * FROM enchufes ORDER BY 1")==quedan
        assert leer(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")==[(str(fijo),)] and not leer(datos,"SELECT 1 FROM escritorios WHERE aviso<>''")
        assert "Se vuelve a iniciar" in (donde/"errores").read_text() and not vivo(otro)
        # El puerto lo tiene otro programa: elige uno y avisa solo a los enchufados
        with enchufe(fijo):
            async with portal(donde,datos):
                pass
            nuevo=int(leer(datos,"SELECT valor FROM ajustes WHERE clave='conmutador'")[0][0])
            assert nuevo!=fijo
            assert leer(datos,"SELECT id,aviso FROM escritorios WHERE aviso<>'' ORDER BY id")==[(i,AVISO) for i in "efg"]
            async with portal(donde,datos):
                await pasan(nuevo)
            assert leer(datos,"SELECT * FROM enchufes ORDER BY 1")==quedan
    for x in s.values():
        x.close()


async def sin_conmutador(cliente):
    def estreno(a):
        inicio(a)
        a.hacer("DELETE FROM ajustes WHERE clave='conmutador'")      # nunca ha arrancado: nadie sabe su puerto
    async with portales(estreno,Motor()) as (_,_,datos,sesiones), carpeta(None) as donde:
        async with portal(donde,datos) as p:
            await p.pedir(cliente,sesiones["alumno"],"POST","escritorios/e/encender",{})
            await p.pedir(cliente,sesiones["docente"],"GET","redes")
            await asyncio.sleep(6)
            assert p.errores.read_text().count("No se ha podido iniciar el conmutador")==1,p.errores.read_text()
            os.link(BIN.with_name("conmutador"),donde/"conmutador")
            await hasta(lambda: hijos(p.pid),8,"no lo inicia al aparecer")
            fin=time.monotonic()+8                 # la base es solo del portal mientras vive: se le pregunta a él
            while AVISO not in str(await p.pedir(cliente,sesiones["admin"],"GET","estado")):
                assert time.monotonic()<fin,"no avisa de que ha cambiado el puerto"
                await asyncio.sleep(.05)
        assert leer(datos,"SELECT id,estado,aviso FROM escritorios WHERE aviso<>''")==[("e","listo",AVISO)]
        assert leer(datos,"SELECT count(*) FROM enchufes")==[(3,)]


async def atascado(cliente):
    """No dice su puerto, o deja de leer: el portal atiende igual y lo cambia por otro."""
    async with portales(inicio,Motor()) as (_,_,datos,sesiones), carpeta("#!{python}\nimport sys\nsys.stdin.read()\n") as donde:
        t=time.monotonic()
        async with portal(donde,datos) as p:
            print("DIAG tardo",time.monotonic()-t,repr(p.errores.read_text()),file=sys.stderr,flush=True)
            assert time.monotonic()-t<12 and "No ha dicho su puerto" in p.errores.read_text()
            (donde/"conmutador").unlink()
            os.link(BIN.with_name("conmutador"),donde/"conmutador")
            pedir=lambda *x: p.pedir(cliente,sesiones["admin"],*x)
            await hasta(lambda: any(os.readlink(f"/proc/{x}/exe")==str(donde/"conmutador") for x in hijos(p.pid) if vivo(x)),12,"no inicia el bueno")
            c,=hijos(p.pid)
            # Que ya haya abierto su puerto y lo haya dicho. Antes de eso se cambia por otro motivo.
            await hasta(lambda: any(os.readlink(x).startswith("socket:") for x in Path(f"/proc/{c}/fd").iterdir()),5,"no abre su puerto")
            await asyncio.sleep(.5)
            os.kill(c,signal.SIGSTOP)
            for i in ("e","f","h","d1","d2","g"):
                await pedir("POST",f"escritorios/{i}/encender",{})
            for n in range(400):
                await pedir("POST","redes/1",dict(falsear=bool(n%2)))
                if not vivo(c):
                    break
            await hasta(lambda: not vivo(c),2,"sigue atascado")
            await hasta(lambda: hijos(p.pid),8,"no vuelve")


async def fallos(cliente):
    """Lo que no se confirma no reserva ni se manda. Tampoco un encendido que falla."""
    motor=Motor()
    ya=datetime.datetime.now()-datetime.timedelta(minutes=2)
    def preparado(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='f'")
        escritorio(a,"z",6,volumen="vdi-f")         # su disco lo tiene otra máquina
        a.hacer("INSERT INTO tarjetas VALUES('z',1,1,120,'')")
        a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,creado) VALUES('Z',1,'escritorio','z','0123456',?,0)",f"{ya:%H:%M}")
    async with portales(preparado,motor) as (_,_,datos,sesiones), carpeta(ESPIA) as donde:
        async with portal(donde,datos) as p:
            await p.pedir(cliente,sesiones["admin"],"POST","escritorios/z/encender",{},500)
            await asyncio.sleep(7)
        assert leer(datos,"SELECT resultado FROM horarios")!=[("",)],leer(datos,"SELECT * FROM horarios")
        assert not leer(datos,"SELECT * FROM enchufes") and leer(datos,"SELECT estado FROM escritorios WHERE id='z'")==[("apagado",)]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with portal(donde,datos) as p:
            await p.pedir(cliente,sesiones["admin"],"POST","escritorios/e/encender",{},500)
            await p.pedir(cliente,sesiones["admin"],"POST","redes/1",dict(dhcp=False),500)
        assert not leer(datos,"SELECT * FROM enchufes")
        assert {l for l in apuntadas(donde)}=={'{"redes":[],"tarjetas":[]}'}


async def sin_puertos(cliente):
    motor=Motor()
    def lleno(a):
        inicio(a)
        with a.cerrojo:
            a.db.executemany("INSERT INTO enchufes VALUES(?,'otro',99,'')",((n,) for n in range(20000,28000) if n!=25000))
    texto="No quedan puertos para las redes de prácticas."
    async with portales(lleno,motor) as (a,original,datos,sesiones), carpeta() as donde:
        async with portal(donde,datos) as p:
            # Con uno libre no basta para tres tarjetas. Python lo acepta y falla después.
            assert (await p.pedir(cliente,sesiones["alumno"],"POST","escritorios/e/encender",{},409))["error"]==texto
            await p.pedir(cliente,sesiones["admin"],"POST","escritorios/i/encender",{})        # sin redes de prácticas no necesita ninguno
        async with cliente.post(original+"/api/escritorios/e/encender",json={},headers={"Origin":original,"Cookie":"vdi_sesion="+sesiones["alumno"]}) as r:
            assert r.status==200
        await esperar(a,"e","error")
        assert a.escritorio("e")["aviso"]==texto
        assert leer(datos,"SELECT estado FROM escritorios WHERE id='e'")==[("apagado",)] and not leer(datos,"SELECT 1 FROM enchufes WHERE escritorio='e'")


async def principal():
    t=time.monotonic()
    async def medir(x):
        await x(cliente)
        print(f"{x.__name__}: {time.monotonic()-t:.1f} s",file=sys.stderr)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with asyncio.TaskGroup() as g:
            for x in (paridad,reservado_de_verdad,trafico,sin_conmutador,atascado,fallos,sin_puertos):
                if len(sys.argv)<3 or x.__name__ in sys.argv[2:]:
                    g.create_task(medir(x))
    assert time.monotonic()-t<60


asyncio.run(principal())
