"""Fallos encontrados al repasar las entradas: lo que una máquina o una persona de mala fe no puede hacer a las demás."""
import asyncio

import aiohttp
from entradas_base import correr, pareja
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


if __name__=="__main__":
    correr(cabeceras=cabeceras,preguntas=preguntas)
