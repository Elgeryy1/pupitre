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


if __name__=="__main__":
    correr(cabeceras=cabeceras)
