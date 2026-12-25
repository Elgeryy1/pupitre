"""Fallos encontrados al repasar las entradas: lo que una máquina o una persona de mala fe no puede hacer a las demás."""
import asyncio
import json

import aiohttp
from entradas_base import correr, hasta, pareja
from entradas_rdp import CERRADA, abrir, billete, pide
from entradas_web import ver


async def cabeceras(cliente):
    """Lo que dice la web de la máquina en sus cabeceras."""
    async with pareja(cliente) as x:
        webs=[await x.visita(k,"alumno","e",9000) for k in (0,1)]
        x.m.crudas={"/reto":(b'HTTP/1.1 401 No\r\nConnection: close\r\nContent-Length: 0\r\nWWW-Authenticate: Basic realm="a, b", Negotiate, NTLM\r\n\r\n',)}
        s,h,_=await ver(cliente,webs[1][0]+"/reto",webs[1][1])      # Python solo mira la primera palabra
        assert s==401 and h.getall("WWW-Authenticate")==['Basic realm="a, b"'],h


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
                assert r.status==200 and d["url"].startswith(base+"/")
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


if __name__=="__main__":
    correr(cabeceras=cabeceras,preguntas=preguntas,remoto=remoto,web=web)
