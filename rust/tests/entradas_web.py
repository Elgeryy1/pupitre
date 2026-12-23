"""Las webs de los escritorios frente a Python: permisos, billetes, qué cruza en cada sentido, WebSocket y webs que contestan mal."""
import asyncio
from contextlib import suppress
import hashlib
import json
import re
import ssl
from urllib.parse import quote

import aiohttp
from yarl import URL
from entradas_base import correr, hasta, pareja
from https_externo import portal
from https_recarga import escribir_atomico, par_externo
from vdi.tls import Propia


async def permisos(cliente):
    async with pareja(cliente) as x:
        for rol,i,s in ((None,"e",401),("alumno","e",200),("alumno","l",404),("alumno","g",404),("alumno","p",404),("alumno","nada",404),("alumno","w",409),("docente","e",200),("docente","g",200),("docente","b",409),
                        ("gestor","e",200),("gestor","g",404),("admin","g",200),("codo","s",200),("codo","l",404),("admin","b",409),("libre","e",404)):
            await x.pide(rol,"POST",f"entradas/{i}/web",dict(puerto=8000),s)
            await x.pide(rol,"GET",f"entradas/{i}")
            await x.pide(rol,"GET",f"entradas/{i}/puertos",estado=s)
        assert (await x.pide("alumno","GET","entradas/e/puertos",estado=200))[1]==[dict(puerto=22,que="",web=False),dict(puerto=3000,que="Node o similar",web=True),dict(puerto=8000,que="Django o Python",web=True)]
        for malo in (0,65536,"8000",True,None,-1,80.5,[],{}):
            await x.pide("alumno","POST","entradas/e/web",dict(puerto=malo),400)
        for d,s in ((None,415),([],400),({},400)):
            await x.pide("alumno","POST","entradas/e/web",d,s)
        for cab in (dict(Origin="http://otra.example"),dict(Origin="null"),{"Sec-Fetch-Site":"cross-site"}):
            await x.pide("alumno","POST","entradas/e/web",dict(puerto=8000),403,**cab)
        # La clase entera
        for ruta in ("clase?tipo=grupo&valor=general/A","clase/8000?tipo=grupo&valor=general/A","clase/81?tipo=grupo&valor=general/A"):
            for rol,s in (("alumno",403),("docente",200),("admin",200)):
                await x.pide(rol,"GET","entradas/"+ruta,estado=s)
        # Una máquina que no contesta, o que miente
        for dicho in (b"",b"\xff"*5000,b"*:0\n*:8000;ls\n",b"".join(b"*:%d\n"%n for n in range(1,999))):
            x.m.agente["e"]=dicho
            await x.pide("alumno","GET","entradas/e/puertos",estado=200)
        # Compartidas: solo esa, solo ese puerto y solo su clase
        x.m.agente.clear()
        await x.pide("docente","POST","entradas/compartir",dict(escritorios=["e"],puerto=8000),200)
        for rol,puerto,s in (("libre",8000,200),("libre",22,404),("ajena",8000,404),("suelto",8000,404)):
            await x.pide(rol,"POST","entradas/e/web",dict(puerto=puerto),s)
        for rol in ("alumno","libre","ajena"):
            await x.pide(rol,"GET","entradas/companeros",estado=200)
            estados=await x.pide(rol,"GET","ajustes/entradas",estado=403)
            assert estados
        await x.pide("libre","GET","entradas/e",estado=200)
        await x.pide("libre","GET","entradas/e/puertos",estado=404)
        await x.pide("docente","POST","entradas/compartir",dict(escritorios=["e"],puerto=None),200)
        await x.pide("libre","POST","entradas/e/web",dict(puerto=8000),404)
        # Con la clase parada no entra quien la recibe, pero sí quien la da
        await x.pide("docente","POST","aula/bloquear",dict(ambito=dict(tipo="grupo",valor="general/A")),200)
        await x.pide("alumno","POST","entradas/e/web",dict(puerto=8000),409)
        await x.pide("docente","POST","entradas/e/web",dict(puerto=8000),200)


async def ver(cliente,url,galletas="",metodo="GET",datos=None,**cab):
    async with cliente.request(metodo,URL(url,encoded=True),headers={"Cookie":galletas,**cab} if galletas else cab,data=datos,allow_redirects=False,skip_auto_headers=("User-Agent","Content-Type")) as r:
        return r.status,[(k.lower(),v) for k,v in r.headers.items()],await r.read()


def sin_sitio(x,k,base,v):
    """Las direcciones de cada portal, con el mismo nombre."""
    if isinstance(v,bytes):
        return v.replace(base.encode(),b"http://web").replace(base[7:].encode(),b"web")
    return v.replace(base,"http://web").replace(base[4:],"://web").replace(base[7:],"web")


async def cruza(cliente):
    async with pareja(cliente) as x:
        webs=[await x.visita(k,"alumno","e") for k in (0,1)]
        async def iguales(ruta,mas="",estado=None,**o):
            res=[]
            for k,(base,g) in enumerate(webs):
                cab={n:v.replace("BASE",base) for n,v in o.items() if n not in ("metodo","datos")}
                s,h,d=await ver(cliente,base+ruta,g+mas,o.get("metodo","GET"),o.get("datos"),**cab)
                # aiohttp añade su fecha, su nombre y cómo parte el envío; ninguno viene de la web
                h=sorted((a,sin_sitio(x,k,base,b)) for a,b in h if a not in ("date","server","transfer-encoding","content-length","connection"))
                d=sin_sitio(x,k,base,d)
                if ruta.startswith("/eco") and s==200:
                    d=json.loads(d)
                    # Hop a hop, cada cliente a su manera
                    d["cabeceras"]=sorted([a.lower(),b] for a,b in d["cabeceras"] if a.lower() not in ("connection","accept","user-agent"))
                res.append((s,h,d))
            assert res[0]==res[1],(ruta,o,*res)
            assert estado is None or res[1][0]==estado,(ruta,res[1])
            return res[1]
        s,h,d=await iguales("/",estado=200)
        assert b"Hola, soy la web de ana" in d
        # Nada de aquí llega a la máquina
        robo={"Authorization":"Bearer pup_secreta","X-Pupitre-Sesion":"secreta","X-Forwarded-For":"1.1.1.1","X-Forwarded-Raro":"1","X-Real-Ip":"1.1.1.1","Forwarded":"for=1.1.1.1","CF-Connecting-IP":"1.1.1.1",
              "Referer":"BASE/a?b=1#c","Origin":"BASE","Accept-Encoding":"br, gzip","X-Propia":"pasa"}
        s,h,d=await iguales("/eco?a=%2F%20&b=//x","; vdi_sesion=secreta; otra=secreta; VDI_x=secreta; pupitre_web_1=secreta",estado=200,**robo)
        assert "secreta" not in json.dumps(d),d
        c=dict(d["cabeceras"])
        assert d["ruta"]=="/eco?a=%2F%20&b=//x" and c["host"]=="localhost:8000" and c["referer"]=="http://localhost:8000/a?b=1" and c["origin"]=="http://localhost:8000",d
        assert c["x-propia"]=="pasa" and c["accept-encoding"]=="gzip, deflate" and not {"cookie","authorization","x-forwarded-raro"}&set(c),c
        for a in ("Basic YTpi","bearer otra"):
            await iguales("/eco",Authorization=a)
        s,_,d=await ver(cliente,webs[1][0]+"/eco",webs[1][1],Authorization="BEARER   PUP_secreta")      # Python solo mira si hay un espacio
        assert s==200 and b"secreta" not in d
        s,_,d=await ver(cliente,webs[1][0]+"/eco",webs[1][1],Connection="close, X-Salto")               # Python la quita; Rust no la admite
        assert s==400
        for ref in ("http://otra.example/a","BASE","BASE.otra.example/x","nada"):
            await iguales("/eco",Referer=ref)
        for m,datos in (("POST",b"a"*100000),("PUT",b""),("DELETE",None),("OPTIONS",None),("HEAD",None)):
            if m!="HEAD":
                s,h,d=await iguales("/eco",metodo=m,datos=datos,Origin="BASE")
                assert d["suma"]==hashlib.sha256(datos or b"").hexdigest()
            else:
                assert (await iguales("/",metodo=m,estado=200))[2]==b""
        async def trozos():
            for _ in range(20):
                yield b"x"*5000
        for k,(base,g) in enumerate(webs):
            s,_,d=await ver(cliente,base+"/eco",g,"POST",trozos(),Origin=base)
            assert json.loads(d)["cuerpo"]==100000,k
        # Nada de la máquina cambia el navegador
        s,h,d=await iguales("/limpia",estado=200)
        nombres=[a for a,_ in h]
        assert not {"clear-site-data","strict-transport-security","access-control-allow-origin","refresh","alt-svc","service-worker-allowed","server"}&set(nombres) and ("x-propia","si") in h,h
        assert "frame-ancestors 'self'" in dict(h)["content-security-policy"] and "http:" not in dict(h)["content-security-policy"],h
        assert [b for a,b in (await iguales("/reto",estado=401))[1] if a=="www-authenticate"]==['Basic realm="x"']
        for a in ("/a","a?b","//sitio.example/x","/\\sitio.example","http://localhost:8000/x?y","http://localhost:22/","http://127.0.0.1:8000//sitio.example","https://localhost:8000/","http://10.77.0.1/",
                  "http://localhost:8000@sitio.example/","javascript:alert(1)","data:text/html,<script>1</script>","/%0d%0aSet-Cookie:a=1","?x","/%09/sitio.example"):
            s,h,d=await iguales("/va?a="+quote(a,safe="%"),estado=None)
            assert s in (200,302) and b"<script>" not in d,(a,s,d)
            if s==302:
                assert re.match(r"(/(?!/)|[\w?])",dict(h)["location"]) and ":" not in dict(h)["location"],(a,h)
        # Galletas: las del portal no se pueden poner, y las HttpOnly se quedan aquí
        s,h,d=await iguales("/entrar",estado=200)
        puestas=[b for a,b in h if a=="set-cookie"]
        assert [p.split("=")[0] for p in puestas]==["lejos","tema"] and not any("omain" in p for p in puestas),puestas
        s,h,d=await iguales("/eco","; tema=oscuro; sesion=robada; ajena=1",estado=200)
        assert set(dict(d["cabeceras"])["cookie"].split("; "))=={"sesion=secreto-de-ana","tema=oscuro"},d
        # Quién pregunta
        for metodo,cab in (("POST",{"Origin":"http://127.0.0.1:1"}),("POST",{"Origin":"null"}),("GET",{"Origin":"http://127.0.0.1:1"}),("POST",{"Sec-Fetch-Site":"same-site"}),("GET",{"Sec-Fetch-Site":"same-site"}),
                           ("GET",{"Sec-Fetch-Site":"cross-site","Sec-Fetch-Mode":"no-cors"}),("GET",{"Service-Worker":"script"}),("GET",{"Sec-Fetch-Dest":"serviceworker"})):
            assert "http-equiv" not in str((await iguales("/sw.js",metodo=metodo,estado=403,**cab))[2])
        await iguales("/",estado=200,**{"Sec-Fetch-Site":"cross-site","Sec-Fetch-Mode":"navigate"})
        for ruta,s in (("/.pupitre/estilo.css",200),("/.pupitre/limpia.js",200),("/.pupitre/nada",404),("/.pupitre/",404),("/.pupitre/entrar",403),("/.pupitre/entrar?billete=x",403)):
            await iguales(ruta,estado=s)
            await iguales(ruta,metodo="POST",estado=405)
        # Sin la galleta de esta web no se entra, ni con la sesión del portal
        antes=len(x.m.pedidos)
        for k,(base,g) in enumerate(webs):
            for mala in ("",f"vdi_sesion={x.sesiones['alumno']}",g.replace("=","=x"),g.split(";")[1]):
                s,h,d=await ver(cliente,base+"/eco",mala)
                assert s==403 and "Abre esta web desde Pupitre" in d.decode(),(k,mala,s)
        assert len(x.m.pedidos)==antes
        # La sesión del portal no sale de él: la de una web no vale en el portal
        for k,(base,g) in enumerate(webs):
            async with cliente.get(x.urls[k]+"/api/estado",headers={"Cookie":g.replace("pupitre_web_","vdi_sesion=1; x")}) as r:
                assert r.status==401
        (s,h,d),=[await iguales("/grande",estado=200)]
        assert len(d)==30*2**20
        # Un puerto en el que no escucha nadie, y la máquina sin su programa
        for k in (0,1):
            webs[k]=await x.visita(k,"alumno","e",5000)
        assert "no contesta ninguna web" in (await iguales("/",estado=502))[2].decode()


async def billetes(cliente):
    async with pareja(cliente,webs=2) as x:
        for k in (0,1):
            s,d=await x.uno(k,"alumno","POST","entradas/e/web",dict(puerto=8000))
            url=d["url"]
            async with cliente.get(url,allow_redirects=False) as r:
                h=r.headers.getall("Set-Cookie")
                assert r.status==200 and "limpia.js" in await r.text() and len(h)==2,(k,h)
                assert all(re.fullmatch(r"pupitre_(web|sena)_\d+=[\w-]+; HttpOnly; Max-Age=43200; Path=/; SameSite=Lax",v) for v in h),h
                assert r.headers["Cache-Control"]=="no-store" and r.headers["Referrer-Policy"]=="no-referrer"
                g="; ".join(v.split(";")[0] for v in h)
            assert (await ver(cliente,url))[0]==403                         # de un solo uso
            url=(await x.uno(k,"alumno","POST","entradas/e/web",dict(puerto=8000)))[1]["url"]
            s,h,_=await ver(cliente,url,g)
            assert (s,dict(h)["location"])==(303,"/"),(k,s,h)               # la misma web: directo
            # El billete de una web no abre otra
            otra=(await x.uno(k,"alumno","POST","entradas/f/web",dict(puerto=8000)))[1]["url"]
            assert otra.split("/.")[0]!=url.split("/.")[0]
            assert (await ver(cliente,url.split("/.")[0]+"/."+otra.split("/.",1)[1]))[0]==403
            url=(await x.uno(k,"alumno","POST","entradas/e/web",dict(puerto=8000)))[1]["url"]
            assert (await ver(cliente,url,g.replace("sena","otra")))[0]==200 # sin la señal, se limpia antes
            for raro in ("a; script-src *","a b","a/b","a@b","<x>"):
                assert (await ver(cliente,url.split("/.")[0]+"/",g,Host=raro))[0]==400,raro
        # No quedan puertos: los dos lo dicen igual
        await x.pide("alumno","POST","entradas/e/web",dict(puerto=9000),503)
    for nombre,sale in (("webs.example","webs.example"),("*.webs.example","web{}.webs.example")):
        async with pareja(cliente,nombre=nombre) as x:
            for k in (0,1):
                url=(await x.uno(k,"alumno","POST","entradas/e/web",dict(puerto=8000)))[1]["url"]
                puerto=url.split("/")[2].rsplit(":",1)[1]
                assert url.startswith(f"http://{sale.format(puerto)}:{puerto}/.pupitre/entrar?billete="),url
                # En un nombre que comparten todas, las galletas de otra web no llegan a esta
                async with cliente.get(f"http://127.0.0.1:{puerto}/{url.split('/',3)[3]}",allow_redirects=False) as r:
                    g="; ".join(f"{n}={v.value}" for n,v in r.cookies.items())
                _,_,d=await ver(cliente,f"http://127.0.0.1:{puerto}/eco",g+"; de_otra=secreta")
                llega=b"secreta" in d
                assert llega==(k==0 or "*" in nombre),(k,nombre)            # con un nombre fijo, Python sí las pasa


async def enchufe(cliente):
    async with pareja(cliente) as x:
        webs=[await x.visita(k,"alumno","e") for k in (0,1)]
        async def conversa(k):
            base,g=webs[k]
            res=[]
            async with cliente.ws_connect(base+"/ws",headers={"Cookie":g+"; vdi_sesion=secreta"},origin=base,max_msg_size=0) as ws:
                for d in ("hola","ñ"*70000,""):
                    await ws.send_str(d)
                    res.append((await ws.receive()).data)
                for d in (b"\0\xff",b"x"*(4*2**20-10),b""):
                    await ws.send_bytes(d)
                    res.append((await ws.receive()).data)
                await ws.close(code=3001)
            async with cliente.ws_connect(base+"/ws",headers={"Cookie":g},origin=base) as ws:
                with suppress(ConnectionError):         # demasiado grande: se corta, a veces antes de acabar de enviarlo
                    await ws.send_bytes(b"x"*(4*2**20+1))
                m=await ws.receive(timeout=10)
                res.append(m.type in (aiohttp.WSMsgType.CLOSE,aiohttp.WSMsgType.CLOSED,aiohttp.WSMsgType.ERROR))
            return res
        py,rs=await asyncio.gather(conversa(0),conversa(1))
        assert py==rs and py[0]=="eco:hola" and py[-1] is True,[str(v)[:30] for v in (*py,*rs)]
        visto=[v for v in x.m.web.RequestHandlerClass.todo.__globals__["visto"] if v["ruta"]=="/ws"]
        assert visto and "secreta" not in json.dumps(visto)
        async def llama(k,ruta="/ws",galleta=True,**cab):
            base,g=webs[k]
            try:
                async with cliente.ws_connect(base+ruta,headers={**({"Cookie":g} if galleta else {}),**{n:v.replace("BASE",base) for n,v in cab.items()}}):
                    return 101
            except aiohttp.WSServerHandshakeError as err:
                return err.status
        for cab,s in ((dict(Origin="BASE"),101),({},101),(dict(Origin="http://127.0.0.1:1"),403),(dict(Origin="null"),403),({"Sec-Fetch-Site":"same-site"},403),(dict(Origin="BASE",galleta=False),403),
                      (dict(Origin="BASE",ruta="/nada"),502),(dict(Origin="BASE",ruta="/"),502)):
            assert [await llama(k,**cab) for k in (0,1)]==[s,s],(cab,s,[await llama(k,**cab) for k in (0,1)])


SI=b"HTTP/1.1 200 OK\r\n"
MALAS={                                 # lo que contesta la web y, si no coinciden, qué dice Rust: el envío lo mide siempre él
    "/nada":((b"",),None),"/basura":((b"\0\1\2\r\n\r\n",),None),"/media":((SI+b"X-A: b",),None),"/salto":((b"HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\nGET /",),None),
    "/cien":((b"HTTP/1.1 100 Continue\r\n\r\n"+SI+b"Content-Length: 2\r\n\r\nok",),None),"/viejo":((b"HTTP/1.0 200 OK\r\n\r\nhasta el final",),None),
    "/dos":((SI+b"Content-Length: 2\r\n\r\nokHTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nmala",),None),
    "/largo":((SI+b"Content-Length: 5\r\nContent-Length: 50\r\n\r\nhola!",),502),"/ambas":((SI+b"Content-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nhola\r\n0\r\n\r\n",),200),
    "/enorme":((SI+b"X-A: "+b"a"*20000+b"\r\n\r\n",),502),"/frase":((b"HTTP/1.1 200 \xc3\xb1<script>\r\nContent-Length: 0\r\n\r\n",),None),
    "/cola":((SI+b"Transfer-Encoding: chunked\r\nTrailer: Set-Cookie\r\n\r\n2\r\nok\r\n0\r\nSet-Cookie: vdi_sesion=mala\r\n\r\n",),None),
    "/204":((b"HTTP/1.1 204 No\r\nContent-Length: 4\r\n\r\nmala",),204),
    "/a trozos":((SI[:9],.05,SI[9:],.05,b"Content-Length: 4\r\n",.05,b"\r\nho",.05,b"la"),None)}


async def malas(cliente):
    async with pareja(cliente) as x:
        webs=[await x.visita(k,"alumno","e",9000) for k in (0,1)]
        x.m.crudas={k.replace(" ","%20"):v[0] for k,v in MALAS.items()}
        x.m.crudas["/corta"]=(SI+b"Content-Length: 50\r\n\r\nhola",)
        for ruta,(_,otro) in MALAS.items():
            res=[]
            for base,g in webs:
                s,h,d=await ver(cliente,base+ruta.replace(" ","%20"),g)
                assert b"mala" not in d and "mala" not in str(h) and s in (200,204,502),(ruta,s,h,d)
                res.append((s,d if s<500 else b""))
            if otro:
                assert res[1][0]==otro,(ruta,res)
            else:
                assert res[0]==res[1],(ruta,*res)
        try:                            # a medias: se corta. Python escribe su página de error dentro de lo que ya había empezado
            raise AssertionError(await ver(cliente,webs[1][0]+"/corta",webs[1][1]))
        except aiohttp.ClientError:
            pass
        # Contrabando: lo que llega mal formado se rechaza o se corta, y a la máquina no le llega una segunda petición
        x.m.crudas|={"/a":(SI+b"Content-Length: 2\r\nConnection: close\r\n\r\nok",),"/robo":(SI+b"Content-Length: 4\r\n\r\nrobo",)}
        async def cruda(k,t):
            base,g=webs[k]
            sitio=base[7:]
            l,e=await asyncio.open_connection("127.0.0.1",int(sitio.rsplit(":",1)[1]))
            e.write(t.replace("BASE",base).replace("SITIO",sitio).replace("GALLETA",g).encode("latin1"))
            r=b""
            try:
                async with asyncio.timeout(5):
                    while d:=await l.read(65536):
                        r+=d
                return r
            except TimeoutError:
                raise AssertionError(("no cierra",t,r)) from None
            finally:
                e.close()
        COMUN="Host: SITIO\r\nCookie: GALLETA\r\nConnection: close\r\n"
        ROBO="GET /robo HTTP/1.1\r\n"+COMUN+"\r\n"
        # Con dos medidas manda la de los trozos, y hacia la máquina sale una petición nueva con una sola
        antes=len(x.m.saludos)
        r=await cruda(1,f"POST /a HTTP/1.1\r\n{COMUN}Content-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n{ROBO}")
        nueva,=x.m.saludos[antes:]
        assert r.count(b"HTTP/1.1 ")==1 and b"content-length" not in nueva.lower() and nueva.startswith(b"POST /a "),(r,nueva)
        for t in (
                  f"POST /a HTTP/1.1\r\n{COMUN}Content-Length: 0\r\nContent-Length: 90\r\n\r\n{ROBO}",
                  f"POST /a HTTP/1.1\r\n{COMUN}Transfer-Encoding: chunked, identity\r\n\r\n0\r\n\r\n{ROBO}",
                  f"POST /a HTTP/1.1\r\n{COMUN}Transfer-Encoding: xchunked\r\n\r\n0\r\n\r\n{ROBO}",
                  f"GET /a HTTP/1.1\r\n{COMUN}X-A: b\r\n Content-Length: 90\r\n\r\n{ROBO}",
                  f"GET /a HTTP/1.1\r\n{COMUN}X-A : b\r\n\r\n",f"GET /a\tb HTTP/1.1\r\n{COMUN}\r\n",f"GET http://10.0.0.1/a HTTP/1.1\r\n{COMUN}\r\n",f"CONNECT 10.0.0.1:22 HTTP/1.1\r\n{COMUN}\r\n",
                  f"TRACE /a HTTP/1.1\r\n{COMUN}\r\n",f"GET /a HTTP/1.1\r\n{COMUN}Host: otro\r\n\r\n",f"GET /a HTTP/1.1\r\nCookie: GALLETA\r\nConnection: close\r\n\r\n"):
            antes=len(x.m.saludos)
            r=await cruda(1,t)
            nuevos=x.m.saludos[antes:]
            assert b"robo" not in r and not any(b"/robo" in c or b"10.0.0.1" in c for c in nuevos),(t,r,nuevos)
            assert not r or re.match(rb"HTTP/1\.1 (400|405|501|404) ",r),(t,r[:200])
            assert not nuevos,(t,nuevos)


async def cifrada(_):
    """Con HTTPS en el portal, las webs también van por HTTPS y sus galletas son seguras. Aquí solo Rust."""
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(ssl=False),auto_decompress=False) as cliente:
        def con_tls(datos):
            propia=Propia(datos/"tls",["localhost","127.0.0.1"])
            assert propia.poner_al_dia()
            return portal(datos,"https",VDI_TLS="propio")
        async with pareja(cliente,portal=con_tls,activar=None) as x:
            assert (await x.uno(1,"admin","POST","ajustes/entradas",dict(web=True)))[0]==200
            url=(await x.uno(1,"docente","POST","entradas/e/web",dict(puerto=8000)))[1]["url"]
            assert url.startswith("https://127.0.0.1:"),url
            base=url.split("/.pupitre")[0]
            async with cliente.get(url,allow_redirects=False) as r:
                h=r.headers.getall("Set-Cookie")
                assert r.status==200 and len(h)==2 and all(v.endswith("; SameSite=Lax; Secure") for v in h),h
            g="; ".join(v.split(";")[0] for v in h)
            s,h,d=await ver(cliente,base+"/eco",g,"POST",b"x",Origin=base)
            c={a.lower():b for a,b in json.loads(d)["cabeceras"]}
            assert s==200 and c["origin"]=="http://localhost:8000" and "wss://127.0.0.1" in dict(h)["content-security-policy"],(c,h)
            assert (await ver(cliente,base+"/eco",g,"POST",b"x",Origin=base.replace("https","http")))[0]==403
            async with cliente.ws_connect(base+"/ws",headers={"Cookie":g},origin=base) as ws:
                await ws.send_str("a")
                assert (await ws.receive()).data=="eco:a"
            l,e=await asyncio.open_connection("127.0.0.1",int(base.rsplit(":",1)[1]))      # sin cifrar no contesta
            e.write(b"GET /eco HTTP/1.1\r\nHost: x\r\n\r\n")
            assert not (await asyncio.wait_for(l.read(),20)).startswith(b"HTTP/1.1 2")
            e.close()


async def renueva(_):
    """Al renovar el certificado, las webs usan el nuevo sin reiniciar. Aquí solo Rust."""
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),connector=aiohttp.TCPConnector(ssl=False,force_close=True)) as cliente:
        nuevo={}
        def con_tls(datos):
            nombres=["localhost","127.0.0.1"]
            nuevo.update(viejo=par_externo(datos/"viejo",dias=5,nombres=nombres),nuevo=par_externo(datos/"nuevo",dias=30,nombres=nombres))
            cert,clave,*_=nuevo["viejo"]
            return portal(datos,"https",VDI_CERT=str(cert),VDI_CLAVE_CERT=str(clave),VDI_PRUEBA_TLS_RECARGA="40")
        async with pareja(cliente,portal=con_tls,activar=None) as x:
            assert (await x.uno(1,"admin","POST","ajustes/entradas",dict(web=True)))[0]==200
            s,d=await x.uno(1,"docente","POST","entradas/e/web",dict(puerto=8000))
            assert s==200,d
            puerto=URL(d["url"]).port
            async def vale(cual):
                try:
                    _,e=await asyncio.open_connection("127.0.0.1",puerto,ssl=nuevo[cual][4],server_hostname="127.0.0.1")
                except ssl.SSLCertVerificationError:
                    return False
                e.close()
                return True
            assert await vale("viejo") and not await vale("nuevo")
            escribir_atomico(nuevo["viejo"][0],nuevo["nuevo"][2])
            escribir_atomico(nuevo["viejo"][1],nuevo["nuevo"][3])
            async def ya():
                return await vale("nuevo")
            await hasta(ya)
            assert not await vale("viejo")


if __name__=="__main__":
    correr(permisos=permisos,cruza=cruza,billetes=billetes,enchufe=enchufe,malas=malas,cifrada=cifrada,renueva=renueva)
