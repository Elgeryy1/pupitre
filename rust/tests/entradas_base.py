"""Los dos portales con las mismas máquinas de mentira: SSH, webs, escritorio remoto y agente. Solo escuchan en 127.0.0.1."""
import asyncio
import base64
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import random
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import aiohttp
import asyncssh
from aula_solo import gente, sesiones_de
from solo_base import Falso, portales, rust, sh_de_la_entrada
from vdi import rdp_web, tunel
from vdi.partes import visores
from vdi.web import WEB

with patch.object(sys,"argv",sys.argv[:1]):         # lee de ahí su puerto
    from pruebas import web_hostil

TODO=dict(ssh=True,web=True,quien={q:[dict(con="rol",valor="alumno")] for q in ("ssh","web")})
LARGO=16                                # puertos de cada portal: uno de SSH, los de las webs y el de RDP
RESERVA=[]


def bloque():
    """Puertos seguidos que nadie usa. El nombre abstracto lo guarda este proceso, así dos pruebas a la vez no eligen los mismos."""
    while True:
        b=random.randrange(10000,32000,2*LARGO)
        s=socket.socket(socket.AF_UNIX)
        try:
            s.bind(f"\0pupitre-pruebas-{b}")
            for p in range(b,b+2*LARGO):
                with socket.socket() as x:
                    x.bind(("127.0.0.1",p))
        except OSError:
            s.close()
            continue
        RESERVA.append(s)
        return b


def certificado(t):
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",t/"c.key","-out",t/"c.pem","-days","2","-subj","/CN=maquina"],check=True,capture_output=True)
    c=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.load_cert_chain(t/"c.pem",t/"c.key")
    return c,ssl.PEM_cert_to_DER_cert((t/"c.pem").read_text())


class Sshd(asyncssh.SSHServer):
    """El servidor SSH que el portal arranca dentro de cada máquina."""
    def __init__(self,casa):
        self.casa=casa
    def connection_made(self,conn):
        self.conn=conn
        self.casa.conexiones.append(conn)
    def begin_auth(self,_):
        return True
    def public_key_auth_supported(self):
        return True
    def validate_public_key(self,usuario,clave):
        return usuario=="ana" and clave.export_public_key().split()[1] in self.casa.claves
    def connection_requested(self,sitio,puerto,*_):
        assert sitio=="localhost",sitio
        self.casa.pedidos.append(puerto)
        if puerto not in self.casa.puertos:
            raise asyncssh.ChannelOpenError(asyncssh.OPEN_CONNECT_FAILED,"nadie")
        return self.conn.forward_connection("127.0.0.1",self.casa.puertos[puerto])


async def programa(p):
    """Lo que se ejecuta dentro."""
    que=(p.command or b"consola").decode() if isinstance(p.command,(bytes,type(None))) else p.command
    if que.startswith("eco "):
        p.stdout.write(que[4:].encode()+b"\xff\0\n")
        p.exit(0)
    elif que=="mal":
        p.stdout.write(b"sale")
        p.stderr.write(b"falla")
        p.exit(3)
    elif que=="cat":
        while d:=await p.stdin.read(65536):
            p.stdout.write(d)
            await p.stdout.drain()
        p.exit(0)
    elif que=="grande":
        for _ in range(64):
            p.stdout.write(bytes(range(256))*256)
            await p.stdout.drain()
        p.exit(0)
    elif que=="muere":
        p.exit_with_signal("KILL",True)
    elif que=="espera":
        p.stdout.write(b"listo\n")
        try:
            await p.stdin.read()
        except asyncssh.SignalReceived as s:
            p.exit_with_signal(s.signal)
    else:
        p.stdout.write(f"{que} {p.term_type} {p.term_size} {sorted((k,v) for k,v in p.env.items() if k.startswith('LC_'))}\n".encode())
        while True:
            try:
                d=await p.stdin.read(65536)
            except asyncssh.TerminalSizeChanged as s:
                p.stdout.write(f"{s.width}x{s.height}\n".encode())
                continue
            if not d or d.startswith(b"fin"):
                return p.exit(7)
            p.stdout.write(b"eco:"+d)


class Maquinas:
    """Todas las máquinas comparten servicios; «rdp» dice cómo se porta el escritorio remoto de cada una y «agente», qué contesta."""
    def __init__(self,t):
        self.t,self.claves,self.conexiones,self.puertos,self.rdp,self.agente,self.servidores,self.pedidos=t,set(),[],{},{},{},[],[]
        self.escuchan=b"0.0.0.0:22\n127.0.0.1:8000\n[::]:8000\n*:3000\n*:10022\nbasura\n*:99999\n"
        self.saludos,self.crudas,self.de_mas,self.dicho=[],{},b"",{}

    async def abrir(self):
        self.tls,self.cert=certificado(self.t)
        self.clave=asyncssh.generate_private_key("ssh-ed25519")
        (self.t/"dentro").mkdir()
        (self.t/"dentro"/"nota.txt").write_bytes(b"hola")
        s=await asyncssh.listen("127.0.0.1",0,server_factory=lambda: Sshd(self),server_host_keys=[self.clave],process_factory=programa,encoding=None,line_editor=False,config=None,max_sessions=100,max_startups=None,
                                sftp_factory=lambda c: asyncssh.SFTPServer(c,chroot=str(self.t/"dentro").encode()))
        self.ssh=s.sockets[0].getsockname()[1]
        self.servidores.append(s)
        self.web=web_hostil.Servidor(("127.0.0.1",0),web_hostil.Web)
        self.web.handle_error=lambda *_: None           # que cuelguen a medias es lo que se prueba
        threading.Thread(target=self.web.serve_forever,args=(.05,),daemon=True).start()
        self.puertos[8000]=self.puertos[80]=self.web.server_address[1]
        self.puertos[9000]=await self.oir(self.cruda)
        self.de_rdp={m: await self.oir(lambda l,e,m=m: self.atender_rdp(m,l,e)) for m in ("tls","nla","sin","rechaza","basura","corta","tarde")}

    async def oir(self,f):
        async def tranquilo(l,e):
            with suppress(OSError,asyncio.IncompleteReadError,asyncio.LimitOverrunError):
                await f(l,e)
            e.close()
        s=await asyncio.start_server(tranquilo,"127.0.0.1",0)
        self.servidores.append(s)
        return s.sockets[0].getsockname()[1]

    async def cerrar(self):
        for s in self.servidores:
            s.close()
        for c in self.conexiones:
            c.abort()
        self.web.shutdown()
        self.web.server_close()

    async def cruda(self,l,e):
        """Contesta los bytes que diga la prueba, sean HTTP o no."""
        cab=await l.readuntil(b"\r\n\r\n")
        self.saludos.append(cab)
        for x in self.crudas[cab.split(b" ")[1].decode()]:
            if isinstance(x,bytes):
                e.write(x)
                await e.drain()
            else:
                await asyncio.sleep(x)

    async def atender_rdp(self,m,l,e):
        cab=await l.readexactly(4)
        pide=cab+await l.readexactly(int.from_bytes(cab[2:4],"big")-4)
        self.saludos.append(pide)
        if m=="corta":
            return
        if m=="basura":
            e.write(b"HTTP/1.1 400 no\r\n\r\n")
            return await e.drain()
        if m=="tarde":
            return await asyncio.sleep(30)
        n={"tls":1,"nla":2,"sin":0,"rechaza":5}[m]
        e.write(bytes([3,0,0,19,14,0xd0,0,0,0x12,0x34,0,3 if m=="rechaza" else 2,0,8,0,n,0,0,0]))
        await e.drain()
        if m in ("sin","rechaza"):
            self.de_mas+=await l.read()
            return
        await e.start_tls(self.tls)
        while d:=await l.read(65536):
            e.write(b"eco:"+d)
            await e.drain()

    # El agente
    def manda(self,u,args):
        assert args[0]=="-c" and args[2]=="pupitre",args
        if u in self.agente:
            return self.agente[u]
        if args[1]==tunel.ESCUCHAN:
            return self.escuchan
        assert args[1]==tunel.ARRANQUE and args[4]=="10022",args
        self.claves.add(args[3].split()[1].encode())
        return b"aviso\nok ana "+b" ".join(self.clave.export_public_key().split()[:2])+b"\n"

    async def hablar(self,u,l,e):
        with suppress(OSError):
            await self.charla(u,l,e)
        e.close()

    async def charla(self,u,l,e):
        while x:=await l.readline():
            o=json.loads(x)
            d=o["arguments"]
            if o["execute"]=="guest-sync":
                r=d["id"]
            elif o["execute"]=="guest-exec":
                assert d["path"]=="/bin/sh" and d["capture-output"] is True
                guion,datos=sh_de_la_entrada(d["arg"],d["input-data"],"pupitre")
                self.dicho[u]=self.manda(u,["-c",guion,"pupitre",*datos])
                r=dict(pid=1)
            else:
                r={"exited":True,"exitcode":0,"out-data":base64.b64encode(self.dicho[u]).decode()}      # por un nodo, cada orden llega en su conexión
            e.write(json.dumps({"return":r}).encode()+b"\n")


class Motor(Falso):
    def orden(self,u,ruta,args=(),espera=5):
        assert ruta=="/bin/sh"
        return (0,self.casa.manda(u,args)) if u in self.vivos else None


def preparar(a):
    """La gente de aula_solo. «e» y «f» son del alumno; «l», de su compañero libre; «g», de otra categoría; «w» es un Windows."""
    gente(a)
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so) VALUES('w','Win',4,4,'base','w','vdi-w',1024,1,'aislada','listo',0,'win11')")
    a.hacer("UPDATE escritorios SET estado='listo' WHERE id IN('e','f','g')")
    a.hacer("UPDATE escritorios SET encendido=5 WHERE estado='listo'")
    a.hacer("UPDATE escritorios SET visores='{\"rdp\":true,\"rdp_usuario\":\"ana\"}' WHERE id IN('e','l','g','w','m','s','b')")


class Pareja:
    def __init__(self,cliente,a,urls,sesiones,m,b):
        self.c,self.a,self.urls,self.sesiones,self.m,self.b=cliente,a,urls,sesiones,m,b
        self.cierra=[]              # lo que la prueba deja abierto

    def igualar(self,k,x):
        """Lo que cambia de un portal a otro: puertos, huella de su clave y billetes."""
        t=json.dumps(x)
        for n in range(LARGO):
            t=re.sub(rf"\b{self.b+LARGO*k+n}\b",str(100000+n),t)
        t=t.replace(self.urls[k],"http://portal")
        return json.loads(re.sub(r'("billete": "|billete=)[\w-]{32,}',r"\1#",re.sub(r'"SHA256:[^"]+"','"H"',t)))

    async def uno(self,k,rol,metodo,ruta,d=None,**cab):
        h={"Origin":self.urls[k],**cab}
        if rol:
            h["Cookie"]="vdi_sesion="+self.sesiones[rol]
        async with self.c.request(metodo,f"{self.urls[k]}/api/{ruta}",headers=h,json=d) as r:
            return r.status,await r.json()

    async def pide(self,rol,metodo,ruta,d=None,estado=None,**cab):
        """La misma petición a los dos. Devuelve lo que ha contestado cada uno."""
        l=await asyncio.gather(*(self.uno(k,rol,metodo,ruta,d,**cab) for k in (0,1)))
        py,rs=(self.igualar(k,x) for k,x in enumerate(l))
        assert py==rs and py[0]!=500,(ruta,rol,d,py,rs)
        assert estado is None or py[0]==estado,(ruta,rol,d,py)
        return [x[1] for x in l]

    async def visita(self,k,rol,i,puerto=8000):
        """Entra en una web y devuelve su dirección y sus galletas."""
        s,d=await self.uno(k,rol,"POST",f"entradas/{i}/web",dict(puerto=puerto))
        assert s==200,(k,rol,i,d)
        async with self.c.get(d["url"],allow_redirects=False) as r:
            assert r.status==200,(r.status,await r.text())
            return d["url"].split("/.pupitre")[0],"; ".join(f"{n}={v.value}" for n,v in r.cookies.items())

    def ssh(self,k,clave,usuario="e",**x):
        return asyncssh.connect("127.0.0.1",self.b+LARGO*k,username=usuario,client_keys=[clave] if clave else [],known_hosts=None,config=None,agent_path=None,**x)

    async def poner_clave(self,rol,clave,estado=201):
        await self.pide(rol,"POST","claves-ssh",dict(clave=clave.export_public_key().decode(),nombre="mía"),estado)


def entorno(b,k,nombre="",webs=6):
    return dict(VDI_PUERTO_SSH=str(b+LARGO*k),VDI_PUERTOS_WEB=f"{b+LARGO*k+1}-{b+LARGO*k+webs}",VDI_PUERTO_RDP=str(b+LARGO*(k+1)-1),VDI_WEB_NOMBRE=nombre)


@asynccontextmanager
async def pareja(cliente,preparar=preparar,activar=TODO,nombre="",webs=6,ironrdp=True,antes=None,portal=rust):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        t=Path(t)
        web=t/"web"
        web.mkdir()
        for x in WEB.iterdir():
            if x.name!="ironrdp":
                (web/x.name).symlink_to(x)
        (t/"ayuda").symlink_to(WEB.parent/"ayuda")
        if ironrdp:
            (web/"ironrdp").mkdir()
        m,b,extra,motor=Maquinas(t),bloque(),{},Motor()
        motor.casa=m
        m.b=b
        await m.abrir()

        @asynccontextmanager
        async def paso_local(_,e,dentro):
            p={10022:m.ssh,3389:m.de_rdp.get(m.rdp.get(e["uuid"],"tls"))}[dentro]
            if e["uuid"] not in motor.vivos:
                raise visores.Problema("El escritorio está apagado.",409)
            yield p

        def todo(a):
            preparar(a)
            sesiones_de(a,extra)
            motor.vivos|={x["uuid"] for x in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'")}
            motor.discos|={x["volumen"] for x in a.todos("SELECT volumen FROM escritorios")}
        try:
            with patch.object(visores.Modulo,"paso_local",paso_local),patch.object(rdp_web,"WEB",web),patch.dict(os.environ,entorno(b,0,nombre,webs)):
                async with portales(todo,motor) as (a,original,datos,sesiones):
                    sesiones.update(extra)
                    for n in ("agentes","pasos"):
                        (datos/n).mkdir()
                    for x in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'"):
                        u=x["uuid"]
                        m.servidores.append(await asyncio.start_unix_server(lambda l,e,u=u: m.hablar(u,l,e),datos/"agentes"/u))
                        (datos/"pasos"/u).write_text(json.dumps({"10022":m.ssh,"3389":m.de_rdp[m.rdp.get(u,"tls")]}))
                    if antes:
                        antes(m,datos)
                    with patch.dict(os.environ,entorno(b,1,nombre,webs)|{"PUPITRE_WEB":str(web)}):
                        async with portal(datos) as base:
                            p=Pareja(cliente,a,(original,base),sesiones,m,b)
                            p.datos=datos
                            if activar:
                                await p.pide("admin","POST","ajustes/entradas",activar,200)
                            try:
                                yield p
                            finally:
                                for f in p.cierra:
                                    f()
        finally:
            await m.cerrar()


async def hasta(f,plazo=10):
    """Espera a que se cumpla algo."""
    fin=time.monotonic()+plazo
    while not (r:=await f() if asyncio.iscoroutinefunction(f) else f()):
        assert time.monotonic()<fin,"no llega"
        await asyncio.sleep(.02)
    return r


def correr(**partes):
    """Cada parte, por su nombre. Sin nombres, todas."""
    async def todas():
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),auto_decompress=False,timeout=aiohttp.ClientTimeout(total=40)) as c:
            for n in sys.argv[2:] or partes:
                await partes[n](c)
    asyncio.run(todas())
