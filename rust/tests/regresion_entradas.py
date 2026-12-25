"""Fallos encontrados al repasar las entradas: lo que una máquina o una persona de mala fe no puede hacer a las demás."""
import asyncio
import json
import socket
import time

import aiohttp
import asyncssh
from entradas_base import correr, hasta, pareja
from entradas_rdp import CERRADA, abrir, billete, pide
from entradas_web import ver

LLEVA=b"HTTP/1.1 302 Found\r\nConnection: close\r\nContent-Length: 0\r\n"


async def cabeceras(cliente):
    """Lo que dice la web de la máquina en sus cabeceras."""
    async with pareja(cliente) as x:
        webs=[await x.visita(k,"alumno","e",9000) for k in (0,1)]
        x.m.crudas={"/reto":(b'HTTP/1.1 401 No\r\nConnection: close\r\nContent-Length: 0\r\nWWW-Authenticate: Basic realm="a, b", Negotiate, NTLM\r\n\r\n',),
                    "/lejos":(LLEVA+"Location: https://ñ.example/x\r\n\r\n".encode(),)}
        s,h,_=await ver(cliente,webs[1][0]+"/reto",webs[1][1])      # Python solo mira la primera palabra
        assert s==401 and [v for n,v in h if n=="www-authenticate"]==['Basic realm="a, b"'],h
        l=[await ver(cliente,b+"/lejos",g) for b,g in webs]
        assert l[0][0]==l[1][0] and l[0][2]==l[1][2] and "location" not in dict(l[1][1]) and l[1][2],l


async def preguntas(cliente):
    """Una máquina cuyo agente no contesta no deja sin sitio a las demás."""
    async with pareja(cliente) as x:
        charla=x.m.charla
        async def muda(u,l,e):
            await (asyncio.sleep(300) if u=="e" else charla(u,l,e))
        x.m.charla=muda
        l=[asyncio.create_task(x.uno(1,"alumno","GET","entradas/e/puertos")) for _ in range(15)]
        try:
            await asyncio.sleep(1)
            r=await asyncio.wait_for(x.uno(1,"libre","GET","entradas/l/puertos"),5)
            assert r[0]==200,r
            assert [t.result()[0] for t in l if t.done()]==[429]*13
        finally:
            for t in l:
                t.cancel()


async def remoto(cliente):
    """Un escritorio remoto que no recoge lo que se le manda se suelta. Tarda medio minuto: no va con las demás."""
    async with pareja(cliente) as x:
        async def mudo(l,e):
            cab=await l.readexactly(4)
            await l.readexactly(int.from_bytes(cab[2:4],"big")-4)
            e.write(bytes([3,0,0,19,14,0xd0,0,0,0x12,0x34,0,2,0,8,0,1,0,0,0]))
            await e.drain()
            await e.start_tls(x.m.tls)
            await asyncio.sleep(300)
        (x.datos/"pasos"/"e").write_text(json.dumps({"3389":await x.m.oir(mudo)}))
        ws=await abrir(x,1,"alumno","e")
        x.cierra.append(ws._response.close)
        await ws.send_bytes(pide(await billete(x,1)))
        assert (await ws.receive(timeout=10)).type==aiohttp.WSMsgType.BINARY
        async def manda():
            while True:
                await ws.send_bytes(b"x"*30000)
        t=asyncio.create_task(manda())
        try:
            async with asyncio.timeout(45):
                while (await ws.receive()).type not in CERRADA:
                    pass
        finally:
            t.cancel()
            await asyncio.gather(t,return_exceptions=True)


async def web(cliente):
    """Sin permiso se dice con su página, y volver a entrar no pone a cero las peticiones a la vez."""
    async with pareja(cliente) as x, aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0),cookie_jar=aiohttp.DummyCookieJar()) as c:
        async def muchas(k):
            base,g=await x.visita(k,"alumno","e")
            l=await asyncio.gather(*(c.get(base+"/gota",headers={"Cookie":g}) for _ in range(60)))
            x.cierra+=[r.close for r in l]
            assert {r.status for r in l}=={200}
            uno=(await ver(cliente,base+"/",g))[0]
            d=(await x.uno(k,"alumno","POST","entradas/e/web",dict(puerto=8000)))[1]
            async with cliente.get(d["url"],headers={"Cookie":g},allow_redirects=False) as r:
                assert r.status in (200,303) and d["url"].startswith(base+"/"),r.status
                g="; ".join(f"{n}={v.value}" for n,v in r.cookies.items()) or g
            dos=(await ver(cliente,base+"/",g))[0]
            for r in l:
                r.close()
            async def libre():
                return (await ver(cliente,base+"/",g))[0]==200
            return uno,dos,await hasta(libre)
        assert await asyncio.gather(muchas(0),muchas(1))==[(429,429,True)]*2
        webs=[await x.visita(k,"libre","l") for k in (0,1)]
        await x.pide("admin","POST","ajustes/entradas",dict(quien=dict(web=[])),200)
        for _ in range(3):
            l=[await ver(cliente,b+"/",g) for b,g in webs]
            assert [r[0] for r in l]==[403,403] and l[0][2]==l[1][2],l


async def vigia(cliente):
    """Una máquina que deja de leer no para al que retira permisos a todo el mundo."""
    async with pareja(cliente) as x:
        sigue=asyncio.Event()
        sigue.set()
        async def pasa(l,e,espera):
            while True:
                if espera:
                    await sigue.wait()
                d=await l.read(4096)
                if not d:
                    return e.close()
                e.write(d)
                await e.drain()
        async def relevo(l,e):
            l2,e2=await asyncio.open_connection("127.0.0.1",x.m.ssh)
            await asyncio.gather(pasa(l,e2,True),pasa(l2,e,False))
        z=socket.socket()
        z.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,8192)
        z.bind(("127.0.0.1",0))
        x.m.servidores.append(await asyncio.start_server(relevo,sock=z,limit=4096))
        (x.datos/"pasos"/"e").write_text(json.dumps({"10022":z.getsockname()[1]}))
        k=asyncssh.generate_private_key("ssh-ed25519")
        await x.poner_clave("alumno",k)
        s=await x.ssh(1,k)
        x.cierra.append(s.abort)
        p=await s.create_process(term_type="xterm",encoding=None)
        await p.stdout.readline()
        cats=[await s.create_process("cat",encoding=None) for _ in range(8)]
        base,g=await x.visita(1,"libre","l")
        r=await cliente.get(base+"/gota",headers={"Cookie":g})
        x.cierra.append(r.close)
        sigue.clear()
        for c in cats:
            c.stdin.write(b"x"*1500000)
        await asyncio.sleep(2)
        for n in range(6000):
            p.change_terminal_size(80+n%50,24)
        await asyncio.sleep(2)
        assert (await x.uno(1,"alumno","POST","escritorios/e/apagar",{}))[0]==200
        await asyncio.sleep(4)
        assert (await x.uno(1,"libre","POST","escritorios/l/apagar",{}))[0]==200
        antes=time.monotonic()
        try:
            async with asyncio.timeout(7):
                while await r.content.readany():
                    pass
        except aiohttp.ClientError:
            pass
        except TimeoutError:
            raise AssertionError("nadie retira ya los permisos") from None
        print("cortada en %.2f s"%(time.monotonic()-antes))


async def tuneles(cliente):
    """Cerrar un túnel lo cierra también dentro, aunque lo de dentro no haga caso. Y quien solo deja de enviar sigue oyendo."""
    async with pareja(cliente) as x:
        async def sordo(l,e):
            await asyncio.sleep(300)
        async def cuenta(l,e):
            n=len(await l.read())
            await asyncio.sleep(.2)
            e.write(b"%d"%n+b"."*300000)
            await e.drain()
        x.m.puertos|={7000:await x.m.oir(sordo),7001:await x.m.oir(cuenta)}
        k=asyncssh.generate_private_key("ssh-ed25519")
        await x.poner_clave("alumno",k)
        async def prueba(n):
            async with x.ssh(n,k) as s:
                l,e=await s.open_connection("localhost",7001,encoding=None)
                e.write(b"a"*200000)
                e.write_eof()
                assert await asyncio.wait_for(l.read(),10)==b"200000"+b"."*300000
                async def abre():
                    try:
                        _,e=await s.open_connection("localhost",7000,encoding=None)
                    except asyncssh.ChannelOpenError:
                        return False
                    e.write(b"x")
                    e.close()
                    return True
                for _ in range(130):
                    await hasta(abre)
        await asyncio.gather(prueba(0),prueba(1))


async def memoria(cliente):
    """Las variables de un canal esperan en memoria: con doce megas se corta."""
    async with pareja(cliente) as x:
        k=asyncssh.generate_private_key("ssh-ed25519")
        await x.poner_clave("alumno",k)
        async with x.ssh(1,k) as s:
            r=await s.run("eco 1",env={"LC_A":"x"*200000},encoding=None)
            assert r.exit_status==0
        try:
            async with x.ssh(1,k) as s:
                await s.run("eco 1",env={f"LC_{n}":"x"*200000 for n in range(60)},encoding=None,check=True)
        except (asyncssh.Error,OSError):
            pass
        else:
            raise AssertionError("se lo queda todo")
        async with x.ssh(1,k) as s:
            assert (await s.run("eco 1",encoding=None)).exit_status==0


if __name__=="__main__":
    correr(cabeceras=cabeceras,preguntas=preguntas,remoto=remoto,web=web,vigia=vigia,tuneles=tuneles,memoria=memoria)
