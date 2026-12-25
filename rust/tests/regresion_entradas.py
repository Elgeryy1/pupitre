"""Fallos encontrados al repasar las entradas: lo que una máquina o una persona de mala fe no puede hacer a las demás."""
import asyncio
import json

import aiohttp
from entradas_base import correr, pareja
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


if __name__=="__main__":
    correr(cabeceras=cabeceras,preguntas=preguntas,remoto=remoto)
