"""Un centro entero a la vez: 300 sesiones, 600 escritorios, 200 WebSocket y clientes que se portan mal.

A MEDIAS: escrita y sin ejecutar nunca. Sin más, la parte «aguanta». Con «comparar», las mismas peticiones a Python.
Faltan el corte por descriptores, el apagado con todo abierto y registrarla en solo.rs."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
from pathlib import Path
import random
import resource
import shutil
import signal
import socket
import sqlite3
import struct
import sys
import tempfile
import time

import aiohttp
from solo_base import MARCA, Falso, otro_puerto, web

ALUMNOS,DOCENTES,GESTORES=270,25,4
SESIONES=ALUMNOS+DOCENTES+GESTORES+1
OYENTES=200
VENTANA=8192                # lo que admite sin leer quien se porta mal
azar=random.Random(5)
yo=[sys.argv[1]]


# Datos
def centro(a):
    """Doce grupos en dos categorías, 600 escritorios, la mitad en marcha, y algo de cada parte para que el estado no salga vacío."""
    ahora=time.time()
    n,persona=0,[]
    def gente(rol,cuantos,grupo):
        nonlocal n
        for i in range(cuantos):
            n+=1
            persona.append((n,f"{rol}{i}",f"{rol.title()} {i}",grupo(i),rol,"externa$$",ahora,"general" if i%2==0 else "otra"))
    gente("admin",1,lambda i: "")
    gente("gestor",GESTORES,lambda i: "")
    gente("docente",DOCENTES,lambda i: "")
    gente("alumno",ALUMNOS,lambda i: f"G{i%12}")
    ids={p[1]: p[0] for p in persona}
    with a.db:
        db=a.db
        db.execute("INSERT INTO categorias VALUES('otra','Otra','')")
        db.executemany("INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado,categoria) VALUES(?,?,?,?,?,?,?,?)",persona)
        for i in range(DOCENTES):
            db.executemany("INSERT INTO docencia VALUES(?,?)",[(ids[f"docente{i}"],f"G{(i+k)%12}") for k in (0,2)])
        db.execute("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,2)")
        db.execute("INSERT OR IGNORE INTO compartido VALUES('plantilla','base','todos','')")
        for d in range(12):
            db.execute("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES(?,?,?,?,1)",(f"d{d}",f"Taller {d}",ids[f"docente{d}"],"general" if d%2==0 else "otra"))
            db.execute("INSERT INTO despliegue_para VALUES(?,'grupo',?)",(f"d{d}",("general" if d%2==0 else "otra")+f"/G{d}"))
            db.execute("INSERT INTO tareas(id,titulo,carpeta,autor,creado,recoge,estado) VALUES(?,?,'Tarea',?,1,0,'activa')",(f"t{d}",f"Tarea {d}",ids[f"docente{d}"]))
        db.execute("INSERT INTO redes(id,nombre,clase,dueno,categoria,rango,creado) VALUES(1,'Aula','grupo',2,'general','10.80.0.0/22',1)")
        for i in range(2*SESIONES):
            quien=persona[i%SESIONES]
            db.execute("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue)
                VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,?,?)""",(f"e{i}",f"Escritorio {i}",quien[0],quien[0],f"e{i}",f"vdi-e{i}","listo" if i<SESIONES else "apagado",i,
                f"d{quien[3][1:]}" if quien[4]=="alumno" and i<SESIONES else None))
            db.execute("INSERT INTO tarjetas(escritorio,red,orden,numero) VALUES(?,1,0,?)",(f"e{i}",i+1))
            if quien[4]=="alumno" and i<SESIONES:
                db.execute("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto) VALUES(?,?,?,?,?,?,'hecho')",(f"t{quien[3][1:]}",f"e{i}",quien[0],quien[2],quien[1],quien[3]))
    a.ajustar("papelera",{"horas":0})           # así borrar es borrar
    # abrir_sesion guarda una a una
    return [(quien[4],a.abrir_sesion(quien[0]),f"e{i}") for i,quien in enumerate(persona)]


def crear_base(carpeta):
    app=web.montar(carpeta/"origen",Falso())
    a=app[web.PORTAL].a
    a.servicio=app[web.PORTAL].s
    sesiones=centro(a)
    datos=carpeta/"rust"
    datos.mkdir()
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        a.db.backup(db)
        db.execute(f"PRAGMA application_id={MARCA}")
        otro_puerto(db)
    a.db.close()
    return datos,sesiones


def servidor_python(datos):
    """El portal de Python en su propio proceso, con las mismas máquinas de mentira."""
    motor=Falso()
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        motor.discos|={"vdi-base",*(x for x, in db.execute("SELECT volumen FROM escritorios"))}
        motor.vivos|={x for x, in db.execute("SELECT uuid FROM escritorios WHERE estado='listo'")}
    s=socket.create_server(("127.0.0.1",0),backlog=1024)
    print(f"Pupitre en http://127.0.0.1:{s.getsockname()[1]}",flush=True)
    async def app():
        web.con_hilos()
        return web.montar(datos,motor,ram_max=10**7)
    web.web.run_app(app(),sock=s,access_log=None,print=None,shutdown_timeout=5)


# Portal
class Portal:
    def __init__(self,proceso,url,datos):
        self.proceso,self.url,self.datos,self.puerto=proceso,url,datos,int(url.rsplit(":",1)[1])

    def medidas(self):
        raiz=Path(f"/proc/{self.proceso.pid}")
        estado=dict(l.split(":",1) for l in (raiz/"status").read_text().splitlines())
        return dict(mb=int(estado["VmRSS"].split()[0])/1024,maximo=int(estado["VmHWM"].split()[0])/1024,hilos=int(estado["Threads"]),fds=len(os.listdir(raiz/"fd")))

    def candado(self):
        try:
            return json.loads((self.datos/"candado.json").read_text())
        except (FileNotFoundError,ValueError):
            return {}


@asynccontextmanager
async def portal(datos,python=False,descriptores=(1024,resource.getrlimit(resource.RLIMIT_NOFILE)[1]),**entorno):
    """Con los mismos descriptores que da systemd si no se le dice nada."""
    orden=[sys.executable,"-B",__file__,yo[0],"servidor-python",str(datos)] if python else [yo[0]]
    antes=lambda: resource.setrlimit(resource.RLIMIT_NOFILE,descriptores)
    with open(datos/"errores.txt","ab") as errores:
        p=await asyncio.create_subprocess_exec(*orden,preexec_fn=antes,stdout=asyncio.subprocess.PIPE,stderr=errores,env={**os.environ,"VDI_PUERTO":"0","VDI_ESCUCHA":"127.0.0.1",
            "VDI_DATOS":str(datos),"PUPITRE_MODO":"solo","PUPITRE_PUERTO_PYTHON":"0","VDI_RAM_MAX":"10000000","VDI_PRUEBA_CANDADO":str(datos/"candado.json"),**entorno})
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),30)).decode().strip()
        assert linea.startswith("Pupitre en http://"),(linea,(datos/"errores.txt").read_text()[-2000:])
        yield Portal(p,linea.removeprefix("Pupitre en "),datos)
    finally:
        if p.returncode is None:
            p.kill()
        await p.wait()


# Clientes. A mano: con 300 sesiones por segundo, lo que se mide es el portal y no la biblioteca
async def respuesta(lee):
    cabeza=await lee.readuntil(b"\r\n\r\n")
    cod,largo=int(cabeza[9:12]),0
    for l in cabeza.lower().split(b"\r\n"):
        if l.startswith(b"content-length:"):
            largo=int(l[15:])
    return cod,await lee.readexactly(largo) if largo else b""


class Cliente:
    def __init__(self,p,ficha):
        self.p,self.ficha,self.lee,self.escribe=p,ficha,None,None

    async def pedir(self,metodo,ruta,datos=None):
        cuerpo=json.dumps(datos).encode() if datos is not None else b""
        cabeza=f"{metodo} {ruta} HTTP/1.1\r\nHost: {self.p.url[7:]}\r\nOrigin: {self.p.url}\r\nCookie: vdi_sesion={self.ficha}\r\n"
        if datos is not None:
            cabeza+=f"Content-Type: application/json\r\nContent-Length: {len(cuerpo)}\r\n"
        while True:
            nueva=not self.escribe
            if nueva:
                self.lee,self.escribe=await asyncio.open_connection("127.0.0.1",self.p.puerto,limit=1<<22)
            try:
                self.escribe.write(cabeza.encode()+b"\r\n"+cuerpo)
                return await asyncio.wait_for(respuesta(self.lee),60)
            except (ConnectionError,asyncio.IncompleteReadError):
                self.cerrar()
                if nueva:       # una conexión guardada puede haberse cerrado; una recién hecha, no
                    raise

    def cerrar(self):
        if self.escribe:
            self.escribe.close()
        self.escribe=None


def percentil(l,p):
    l=sorted(l)
    return l[min(len(l)-1,int(len(l)*p))] if l else 0


class Carga:
    """Las sesiones, cada una con su conexión, y lo que tarda cada petición."""
    def __init__(self,p,sesiones):
        self.p,self.sesiones,self.tiempos,self.fallos,self.saltadas=p,sesiones,{},[],0

    def apuntar(self,que,t0,cod,espera=(200,)):
        self.tiempos.setdefault(que,[]).append((time.monotonic()-t0)*1000)
        if cod not in espera:
            self.fallos.append((que,cod))

    async def sesion(self,rol,ficha,fin):
        """Una petición por segundo. Si el portal no da abasto, las que no caben se cuentan aparte."""
        c=Cliente(self.p,ficha)
        toca=time.monotonic()+azar.random()
        while toca<fin:
            await asyncio.sleep(max(0,toca-time.monotonic()))
            t0=time.monotonic()
            cod,_=await c.pedir("GET","/api/estado")
            self.apuntar("estado "+("alumnado" if rol=="alumno" else "resto"),t0,cod)
            toca+=1
            while toca<time.monotonic():
                toca+=1
                self.saltadas+=1
        c.cerrar()

    async def obras(self,rol,ficha,fin):
        """Crea, inicia, para y borra sin descanso."""
        c=Cliente(self.p,ficha)
        async def orden(que,m,ruta,d=None,espera=(200,202)):
            t0=time.monotonic()
            cod,x=await c.pedir(m,ruta,d)
            self.apuntar(que,t0,cod,espera)
            return cod,json.loads(x)
        while time.monotonic()<fin:
            cod,x=await orden("crear","POST","/api/escritorios",dict(nombre="Prueba",plantilla="base",ram=1024,cpu=1,red="aislada"),(201,))
            if cod!=201:
                await asyncio.sleep(.2)
                continue
            i=x["id"]
            for _ in range(200):        # Python lo termina en segundo plano
                cod,_x=await c.pedir("POST",f"/api/escritorios/{i}/encender",{})
                if cod!=409:
                    break
                await asyncio.sleep(.05)
            self.apuntar("iniciar",time.monotonic(),cod,(200,202))
            for que,m,ruta in (("forzar","POST",f"/api/escritorios/{i}/forzar"),("borrar","DELETE",f"/api/escritorios/{i}")):
                for _ in range(200):
                    t0=time.monotonic()
                    cod,_x=await c.pedir(m,ruta,{} if m=="POST" else None)
                    if cod!=409:
                        break
                    await asyncio.sleep(.05)
                self.apuntar(que,t0,cod,(200,202))
            await asyncio.sleep(.1)
        c.cerrar()

    def resumen(self,titulo):
        print(f"  {titulo}: {len(self.fallos)} fallos, {self.saltadas} sin hacer a tiempo")
        for que,l in sorted(self.tiempos.items()):
            print(f"    {que}: {len(l)} veces, p50 {percentil(l,.5):.1f} ms, p99 {percentil(l,.99):.1f} ms, máximo {max(l):.1f} ms")


def lo_mas_largo(candado,cuantos=8):
    total=sum(x["dentro"] for x in candado.values())
    print(f"    con el estado cogido, {total:.0f} ms en total")
    for k,x in sorted(candado.items(),key=lambda x: -x[1]["dentro"])[:cuantos]:
        print(f"      {k.split('solo/')[-1]}: {x['veces']} veces, {x['dentro']/x['veces']:.2f} ms de media, {x['maximo']:.1f} de máximo; esperando {x['espera']/x['veces']:.2f} y {x['espera_maxima']:.1f}")


class Oyentes:
    """Los WebSocket de la consola. Se miden los avisos: cuánto tarda en llegar a todos lo que hace un docente."""
    def __init__(self,p,sesiones):
        self.p,self.sesiones,self.ws,self.tareas,self.mensajes=p,[x for x in sesiones if x[0]=="alumno"][:OYENTES],[],[],0
        self.avisados,self.cerrados=[],0

    async def abrir(self):
        self.cliente=aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(limit=0))
        async def uno(rol,ficha,e):
            ws=await self.cliente.ws_connect(self.p.url.replace("http","ws",1)+f"/api/escritorios/{e}/aula",headers={"Origin":self.p.url,"Cookie":"vdi_sesion="+ficha})
            self.ws.append(ws)
            self.tareas.append(asyncio.create_task(self.oir(ws)))
        await asyncio.gather(*(uno(*x) for x in self.sesiones))

    async def oir(self,ws):
        async for m in ws:
            self.mensajes+=1
            if json.loads(m.data).get("bloqueo"):
                self.avisados.append(time.monotonic())
        self.cerrados+=1

    async def parar_clase(self,admin):
        """Bloquea la clase entera de un grupo y espera a que se entere. Devuelve cuánto ha tardado el último, en ms."""
        c=Cliente(self.p,admin)
        self.avisados.clear()
        t0=time.monotonic()
        cod,x=await c.pedir("POST","/api/aula/bloquear",{"ambito":{"tipo":"grupo","valor":"general/G0"}})
        assert cod==200,x
        cuantos=sum(1 for i,_ in enumerate(self.sesiones) if i%12==0)
        while len(self.avisados)<cuantos and time.monotonic()-t0<10:
            await asyncio.sleep(.01)
        assert len(self.avisados)>=cuantos,(len(self.avisados),cuantos)
        ultimo=(max(self.avisados)-t0)*1000
        for b in json.loads((await c.pedir("GET","/api/estado"))[1])["bloqueos"]:
            assert (await c.pedir("POST","/api/aula/soltar",{"id":b["id"]}))[0]==200
        c.cerrar()
        return ultimo

    async def cerrar(self):
        await asyncio.gather(*(ws.close() for ws in self.ws))
        for t in self.tareas:
            await t
        await self.cliente.close()


# Clientes que se portan mal
class Malos:
    def __init__(self,p,sesiones):
        self.p,self.admin,self.alumno,self.abiertas=p,sesiones[0][1],sesiones[-1][1],[]
        self.cab=f"Host: {p.url[7:]}\r\nOrigin: {p.url}\r\nCookie: vdi_sesion={self.admin}\r\n".encode()

    async def conectar(self,ventana=0):
        s=socket.socket()
        s.setblocking(False)
        if ventana:
            s.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,ventana)
        await asyncio.get_running_loop().sock_connect(s,("127.0.0.1",self.p.puerto))
        self.abiertas.append(s)
        return s

    async def enviar(self,s,b):
        await asyncio.get_running_loop().sock_sendall(s,b)

    async def leer(self,s,n=65536):
        return await asyncio.wait_for(asyncio.get_running_loop().sock_recv(s,n),20)

    async def calla(self):
        await self.conectar()

    async def gota_a_gota(self):
        """Envía la petición byte a byte. Tarda, pero acaba bien."""
        s=await self.conectar()
        for b in b"GET /api/yo HTTP/1.1\r\nHost: "+self.p.url[7:].encode()+b"\r\n\r\n":
            await self.enviar(s,bytes([b]))
            await asyncio.sleep(.005)
        assert (await self.leer(s)).startswith(b"HTTP/1.1 200")

    async def lee_despacio(self,fin):
        s=await self.conectar(VENTANA)
        await self.enviar(s,b"GET /api/estado HTTP/1.1\r\n"+self.cab+b"\r\n")
        while time.monotonic()<fin:
            assert await self.leer(s,1)
            await asyncio.sleep(.02)

    async def no_lee(self):
        """Pide muchas veces lo más grande y no recoge nada."""
        s=await self.conectar(VENTANA)
        await self.enviar(s,(b"GET /api/estado HTTP/1.1\r\n"+self.cab+b"\r\n")*20)

    async def corta(self):
        """Se va a mitad del cuerpo, y otra vez a mitad de la respuesta, sin despedirse."""
        for peticion in (b"POST /api/festivos HTTP/1.1\r\n"+self.cab+b"Content-Type: application/json\r\nContent-Length: 1000\r\n\r\n{",b"GET /api/estado HTTP/1.1\r\n"+self.cab+b"\r\n"):
            s=await self.conectar(VENTANA)
            await self.enviar(s,peticion)
            await asyncio.sleep(.05)
            s.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack("ii",1,0))
            self.abiertas.remove(s)
            s.close()

    async def a_medias(self):
        """Se queda a mitad de la cabecera, y otra a mitad del cuerpo."""
        await self.enviar(await self.conectar(),b"GET /api/yo HTTP/1.1\r\nHos")
        await self.enviar(await self.conectar(),b"POST /api/festivos HTTP/1.1\r\n"+self.cab+b"Content-Type: application/json\r\nContent-Length: 1000\r\n\r\n{")

    async def enorme(self):
        """Cabeceras y cuerpos que no caben: se rechazan sin leerlos enteros."""
        async def hasta_el_fin(cabeza,trozo,veces):
            s=await self.conectar()
            enviado=0
            try:
                await self.enviar(s,cabeza)
                for _ in range(veces):
                    await asyncio.wait_for(self.enviar(s,trozo),20)
                    enviado+=len(trozo)
            except ConnectionError:
                pass
            try:
                return await self.leer(s),enviado
            except ConnectionError:
                return b"",enviado
        inicio=b"GET /api/yo HTTP/1.1\r\nHost: "+self.p.url[7:].encode()+b"\r\n"
        for cabeza,trozo,veces in ((inicio,b"".join(b"X-%d: a\r\n"%i for i in range(400)),50),(inicio+b"X-Larga: ",b"a"*65536,400)):
            r,_=await hasta_el_fin(cabeza,trozo,veces)
            assert not r or r[9:12] in (b"400",b"431"),r[:200]
        post=b"POST /api/festivos HTTP/1.1\r\n"+self.cab+b"Content-Type: application/json\r\n"
        for cabeza,trozo in ((post+b"Content-Length: 90000000\r\n\r\n",b"x"*65536),(post+b"Transfer-Encoding: chunked\r\n\r\n",b"10000\r\n"+b"x"*65536+b"\r\n")):
            r,enviado=await hasta_el_fin(cabeza,trozo,1300)
            assert (not r or r[9:12]==b"413") and enviado<50<<20,(r[:200],enviado)

    async def todos(self,fin):
        await asyncio.gather(*(self.calla() for _ in range(100)),*(self.gota_a_gota() for _ in range(20)),*(self.lee_despacio(fin) for _ in range(10)),
                             *(self.no_lee() for _ in range(10)),*(self.corta() for _ in range(20)),*(self.a_medias() for _ in range(10)),self.enorme())

    def cerrar(self):
        for s in self.abiertas:
            s.close()
        self.abiertas.clear()


async def ronda(p,sesiones,segundos,malos=True,oyentes=True):
    """Todo a la vez durante unos segundos. Al acabar no queda nada abierto."""
    c,o,m=Carga(p,sesiones),Oyentes(p,sesiones),Malos(p,sesiones)
    if oyentes:
        await o.abrir()
    fin=time.monotonic()+segundos
    avisos,alto=[],{}
    async def clase():
        while oyentes and time.monotonic()<fin-1:
            avisos.append(await o.parar_clase(sesiones[0][1]))
            await asyncio.sleep(1)
    async def vigilar():
        while time.monotonic()<fin:
            for k,v in p.medidas().items():
                alto[k]=max(alto.get(k,0),v)
            await asyncio.sleep(.2)
    await asyncio.gather(*(c.sesion(rol,ficha,fin) for rol,ficha,_ in sesiones),*(c.obras(*x[:2],fin) for x in [x for x in sesiones if x[0]=="docente"][:6]),clase(),vigilar(),*[m.todos(fin)]*malos)
    m.cerrar()
    if oyentes:
        assert not o.cerrados,(o.cerrados,"cortados")
        await o.cerrar()
    if avisos:
        print(f"    avisos a la clase: el último en {percentil(avisos,.5):.0f} ms de media y {max(avisos):.0f} como mucho, {o.mensajes} mensajes")
    print("    lo más alto: "+", ".join(f"{k} {v:.0f}" for k,v in alto.items()))
    c.avisos,c.alto=avisos,alto
    return c


async def calma(p,fds,plazo=8):
    """Espera a que se cierre lo de quien ya se ha ido."""
    fin=time.monotonic()+plazo
    while (m:=p.medidas())["fds"]>fds and time.monotonic()<fin:
        await asyncio.sleep(.1)
    return m


# Partes
async def aguanta(datos,sesiones,segundos=6,vueltas=2):
    async with portal(datos) as p:
        await Cliente(p,sesiones[0][1]).pedir("GET","/api/estado")
        reposo=p.medidas()
        print(f"  en reposo: {reposo}")
        memoria=[]
        for n in range(vueltas):
            c=await ronda(p,sesiones,segundos)
            m=await calma(p,reposo["fds"]+5)
            c.resumen(f"ronda {n+1}")
            print(f"    después: {m}")
            memoria.append(m["mb"])
            assert not c.fallos,c.fallos[:20]
            assert m["fds"]<=reposo["fds"]+5,(reposo,m)
        lo_mas_largo(p.candado())
    return memoria


async def comparar(datos,sesiones,segundos=30):
    """Las mismas peticiones a los dos, sin clientes raros."""
    for python in (False,True):
        copia=datos.with_name("python" if python else "copia")
        shutil.copytree(datos,copia)
        async with portal(copia,python) as p:
            c=await ronda(p,sesiones,segundos,malos=False)
            c.resumen("Python" if python else "Rust")
            if not python:
                lo_mas_largo(p.candado())


PARTES=dict(aguanta=aguanta,comparar=comparar)

async def probar(partes):
    with tempfile.TemporaryDirectory() as t:
        origen,sesiones=crear_base(Path(t))
        for parte in partes:
            nombre,_,args=parte.partition("=")
            datos=Path(t)/"datos"
            shutil.copytree(origen,datos)
            print(nombre,flush=True)
            await PARTES[nombre](datos,sesiones,*map(int,args.split(",")) if args else ())
            shutil.rmtree(datos)


if sys.argv[2:3]==["servidor-python"]:
    servidor_python(Path(sys.argv[3]))
else:
    resource.setrlimit(resource.RLIMIT_NOFILE,(min(65536,resource.getrlimit(resource.RLIMIT_NOFILE)[1]),)*2)
    asyncio.run(probar(sys.argv[2:] or ["aguanta"]))
