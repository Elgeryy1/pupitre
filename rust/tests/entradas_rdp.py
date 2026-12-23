"""El escritorio remoto en el navegador frente a Python: quién entra, el billete, el saludo y lo que cruza."""
import asyncio
import json

import aiohttp
from entradas_base import correr, pareja, preparar
from vdi import rdp_web

X224=bytes.fromhex("030000130ee000000000000100080003000000")
CERRADA=(aiohttp.WSMsgType.CLOSE,aiohttp.WSMsgType.CLOSING,aiohttp.WSMsgType.CLOSED,aiohttp.WSMsgType.ERROR)


def pide(billete,x=X224,version=rdp_web.VERSION,sitio=b"10.77.0.1:22"):
    d=rdp_web.der
    return d(0x30,d(0xA0,rdp_web.entero(version))+d(0xA2,d(12,sitio))+d(0xA3,d(12,billete.encode()))+d(0xA6,d(4,x)))


async def abrir(x,k,rol,i,**cab):
    h={"Origin":x.urls[k],**cab}
    if rol:
        h["Cookie"]="vdi_sesion="+x.sesiones[rol]
    try:
        return await x.c.ws_connect(f"{x.urls[k]}/api/entradas/{i}/rdp",headers={a:b for a,b in h.items() if b})
    except aiohttp.WSServerHandshakeError as err:
        return err.status


async def billete(x,k,rol="alumno",i="e"):
    s,d=await x.uno(k,rol,"POST",f"entradas/{i}/rdp",{})
    assert s==200,(k,i,d)
    return d["billete"]


async def charla(ws,*manda):
    """Lo que contesta hasta que cierra, o un mensaje por cada envío."""
    res=[]
    for d in manda:
        await (ws.send_str if isinstance(d,str) else ws.send_bytes)(d)
        m=await ws.receive(timeout=20)
        res.append("cierra" if m.type in CERRADA else m.data)
    await ws.close()
    return res


async def permisos(cliente):
    async with pareja(cliente) as x:
        for rol,i,s in ((None,"e",401),("alumno","e",200),("alumno","f",403),("alumno","l",404),("alumno","p",404),("alumno","nada",404),("libre","l",200),("libre","e",404),("ajena","g",200),
                        ("docente","m",200),("docente","e",409),("gestor","e",409),("admin","b",409),("suelto","s",200),("alumno","w",200)):
            r=await x.pide(rol,"POST",f"entradas/{i}/rdp",{},s)
            if s==200:
                assert r[1]["nla"] is False and r[1]["usuario"]=="ana" and r[1]["propio"] is True and r[1]["windows"]==(i=="w") and len(r[1]["billete"])>=32,r
            l=[await abrir(x,k,rol,i) for k in (0,1)]
            for ws in l:
                if not isinstance(ws,int):
                    await ws.close()
            assert [ws if isinstance(ws,int) else 200 for ws in l]==[s,s],(rol,i,l)
        for cab in (dict(Origin="http://otra.example"),dict(Origin="null"),dict(Origin=""),{"Sec-Fetch-Site":"cross-site"}):
            assert [await abrir(x,k,"alumno","e",**cab) for k in (0,1)]==[403,403],cab
        for cab in (dict(Origin="http://otra.example"),{"Sec-Fetch-Site":"cross-site"}):
            await x.pide("alumno","POST","entradas/e/rdp",{},403,**cab)
        # Quien mira y toma el control entra. Al soltarlo, no
        await x.pide("docente","POST","aula/bloquear",dict(ambito=dict(tipo="grupo",valor="general/A")),200)
        await x.pide("alumno","POST","entradas/e/rdp",{},409)
        assert [await abrir(x,k,"alumno","e") for k in (0,1)]==[409,409]
        await x.pide("admin","POST","ajustes/entradas",dict(ssh=False,web=False),200)          # el escritorio remoto no depende de ellos
        await x.pide("libre","POST","entradas/l/rdp",{},409)
        await x.pide("suelto","POST","entradas/s/rdp",{},200)
    async with pareja(cliente,ironrdp=False,activar=None) as x:
        r=await x.pide("alumno","POST","entradas/e/rdp",{},409)
        assert "instalar.sh" in r[1]["error"]
        assert [await abrir(x,k,"alumno","e") for k in (0,1)]==[409,409]


def variadas(a):
    preparar(a)
    a.hacer("""UPDATE escritorios SET visores='{"rdp":true}' WHERE id='f'""")


async def cruza(cliente):
    async with pareja(cliente,variadas) as x:
        async def cada(f):
            py,rs=await asyncio.gather(f(0),f(1))
            assert py==rs,(py,rs)
            return rs
        async def buena(k):
            ws=await abrir(x,k,"alumno","e")
            return await charla(ws,pide(await billete(x,k)),b"\3\0hola",b"otra")
        primera,hola,otra=await cada(buena)
        (_,dentro),=rdp_web.leer(primera)
        campos=dict(rdp_web.leer(dentro))
        assert x.m.cert in campos[0xA7] and campos[0xA6][2:]==bytes([3,0,0,19,14,0xd0,0,0,0x12,0x34,0,2,0,8,0,1,0,0,0]),campos
        assert (hola,otra)==(b"eco:\3\0hola",b"eco:otra")
        # A la máquina solo le llega qué seguridad admite la página: ni destino, ni galleta, ni billete
        x.m.saludos.clear()
        async def lleno(k):
            b=await billete(x,k)
            raro=b"\3\0\0\x2e\x29\xe0\0\0\0\0\0Cookie: mstshash=ana\r\n"
            raro+=bytes([1,0,8,0,2,0,0,0])
            raro=raro[:2]+len(raro).to_bytes(2,"big")+raro[4:]
            return (await charla(await abrir(x,k,"alumno","e"),pide(b,raro)))[0]
        await cada(lleno)
        assert sorted(x.m.saludos)==sorted([bytes([3,0,0,19,14,0xe0,0,0,0,0,0,1,0,8,0,n,0,0,0]) for n in (3,3,2,2)]),x.m.saludos
        # Mucho y a trozos, en los dos sentidos
        async def mucho(k):
            ws=await abrir(x,k,"alumno","e")
            await ws.send_bytes(pide(await billete(x,k)))
            await ws.receive(timeout=10)
            manda=[bytes([n])*30000 for n in range(40)]
            async def ida():
                for d in manda:
                    await ws.send_bytes(d)
            async def vuelta():
                r=b""
                while len(r.replace(b"eco:",b""))<1200000:
                    r+=(await ws.receive(timeout=10)).data
                return r.replace(b"eco:",b"")==b"".join(manda)
            r=(await asyncio.gather(ida(),vuelta()))[1]
            await ws.close()
            return r
        assert await cada(mucho) is True
        # Lo que no vale: la máquina ni se entera
        antes=len(x.m.saludos)
        for malo in (b"",b"\x30",b"\x30\x84\xff\xff\xff\xff",b"GET / HTTP/1.1","texto",pide("#",version=1),pide("#",X224[:5]),pide("#",b"\3\0\0\x20"+X224[4:]),pide("no-vale"),pide(""),pide("x"*5000)):
            async def mala(k):
                return await charla(await abrir(x,k,"alumno","e"),malo)
            assert await cada(mala)==["cierra"],malo
        assert len(x.m.saludos)==antes
        # El billete: de una persona, de un escritorio y de un uso
        async def ajeno(k):
            b=await billete(x,k,"alumno","f")
            r=[(await charla(await abrir(x,k,rol,i),pide(b)))[0]=="cierra" for rol,i in (("libre","l"),("alumno","e"),("alumno","f"),("alumno","f"))]
            l=[await billete(x,k) for _ in range(7)]
            r+=[(await charla(await abrir(x,k,"alumno","e"),pide(b)))[0]=="cierra" for b in l]
            return r
        assert await cada(ajeno)==[True,True,False,True]+[True,True]+[False]*5


async def raras(cliente):
    """Escritorios remotos que no cifran, rechazan, contestan otra cosa o se callan."""
    async with pareja(cliente) as x:
        def pon(i,m):
            x.m.rdp[i]=m
            (x.datos/"pasos"/i).write_text(json.dumps({"10022":x.m.ssh,"3389":x.m.de_rdp[m]}))
        pon("e","nla")
        assert (await x.pide("alumno","POST","entradas/e/rdp",{},200))[1]["nla"] is True
        for m in ("sin","rechaza","corta","basura","tarde"):
            pon("e","tls")
            l=[await billete(x,k) for k in (0,1)]
            pon("e",m)
            await x.pide("alumno","POST","entradas/e/rdp",{},409)
            async def falla(k):
                return await charla(await abrir(x,k,"alumno","e"),pide(l[k]))
            py,rs=await asyncio.gather(falla(0),falla(1))
            assert py==rs==[rdp_web.fallo(rdp_web.NO_RESPONDE)],(m,py,rs)
            assert not x.m.de_mas,(m,x.m.de_mas)         # a quien no cifra no se le dice nada más


if __name__=="__main__":
    correr(permisos=permisos,cruza=cruza,raras=raras)
