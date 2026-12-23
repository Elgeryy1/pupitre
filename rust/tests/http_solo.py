"""Capa HTTP frente a Python: origen, cabeceras, galletas, tamaños, archivos y WebSocket. Peticiones a mano, sin cliente que las arregle."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import solo_base
from solo_base import Falso, portales, web

CLAVE="una clave larga"


@asynccontextmanager
async def rust(datos,topes=None,**entorno):
    """Como el de solo_base, con lo que diga el entorno, un tope de archivos abiertos y lo que cuente por stderr."""
    orden=[sys.argv[1]] if not topes else ["bash","-c",f'ulimit -n {topes}; exec "$0"',sys.argv[1]]
    p=await asyncio.create_subprocess_exec(*orden,env={**os.environ,"VDI_PUERTO":"0","VDI_ESCUCHA":"127.0.0.1","VDI_DATOS":str(datos),
        "PUPITRE_MODO":"solo",**entorno},stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    dicho=[]
    async def leer():
        async for l in p.stderr:
            dicho.append(l.decode(errors="replace"))
    t=asyncio.create_task(leer())
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),20)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"),(linea,dicho)
        p.dicho=dicho
        yield linea.removeprefix("Pupitre en "),p
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()
        await t


async def cruda(url,texto,cuerpo=b"",espera=20):
    """Manda los bytes tal cual. Devuelve estado, cabeceras y cuerpo, o None si cortan sin contestar."""
    sitio,puerto=url.removeprefix("http://").split(":")
    lee,escribe=await asyncio.open_connection(sitio,int(puerto))
    try:
        try:
            escribe.write(texto+cuerpo)
            await escribe.drain()
        except ConnectionError:
            pass
        try:
            cab=await asyncio.wait_for(lee.readuntil(b"\r\n\r\n"),espera)
            lineas=cab.decode("latin1").split("\r\n")
            h={}
            for l in lineas[1:-2]:
                k,_,v=l.partition(":")
                h.setdefault(k.lower(),[]).append(v.strip())
            estado=int(lineas[0].split()[1])
            n=int(h.get("content-length",["0"])[0])
            dato=b"" if texto.startswith(b"HEAD") or estado in (101,204,304) else await asyncio.wait_for(lee.readexactly(n),espera)
            return estado,h,dato
        except (asyncio.IncompleteReadError,ConnectionError):
            return None
    finally:
        escribe.close()


def peticion(metodo,ruta,url,*cabeceras,host=None):
    """{url} y {host} se cambian por los de cada portal."""
    sitio=url.removeprefix("http://")
    l=[f"{metodo} {ruta} HTTP/1.1".encode()]+([f"Host: {host or sitio}".encode()] if host!="" else [])
    for c in cabeceras:
        l.append((c if isinstance(c,bytes) else c.encode()).replace(b"{url}",url.encode()).replace(b"{host}",sitio.encode()))
    return b"\r\n".join(l)+b"\r\n\r\n"


def resumen(r):
    if r is None:
        return None
    estado,h,dato=r
    try:
        dice=json.loads(dato)
    except ValueError:
        dice=dato[:60]
    return estado,dice


def seguras(r):
    return {k:r[1].get(k.lower()) for k in (*web.CABECERAS,"Cache-Control")}


J="Content-Type: application/json"
O="Origin: {url}"
SITIOS=("same-origin","same-site","cross-site","none")
ORIGENES=(None,"{url}","https://otro.test","null","http://{host}.otro.test","http://usuario@{host}","http://127.0.0.1","")


async def origen(original,base,sesiones):
    galleta="Cookie: vdi_sesion="+sesiones["alumno"]
    ws=("Connection: Upgrade","Upgrade: websocket","Sec-WebSocket-Version: 13","Sec-WebSocket-Key: AAAAAAAAAAAAAAAAAAAAAA==")
    casos=[]
    for ficha in ((),(galleta,),("Authorization: Bearer pup_nada",),("Authorization: Bearer pup_nada",galleta)):
        for o in ORIGENES:
            pon=ficha+(() if o is None else (f"Origin: {o}",))
            casos+=[("GET","/api/yo",pon),("POST","/api/acceso/avisos/99/visto",(*pon,J,"Content-Length: 2")),("DELETE","/api/escritorios/nada",pon),
                ("PUT","/api/escritorios/nada/portada",(*pon,"Content-Length: 0"))]
            for canal in ("escritorios/nada/pantalla","escritorios/nada/sonido","escritorios/nada/aula","escritorios/nada/emision/pantalla","entradas/nada/rdp","enlace/pantalla"):
                casos+=[("GET","/api/"+canal,pon+ws)]
            casos+=[("GET","/api/escritorios/nada/pantalla",pon),("GET","/api/enlace/pantalla",pon)]
        for sitio in SITIOS:
            for modo in ("navigate","cors","no-cors","websocket"):
                for metodo,ruta in (("GET","/api/yo"),("GET","/api/estado"),("POST","/api/acceso/avisos/99/visto")):
                    casos.append((metodo,ruta,(*ficha,O,J,"Content-Length: "+("2" if metodo=="POST" else "0"),f"Sec-Fetch-Site: {sitio}",f"Sec-Fetch-Mode: {modo}")))
    for tipo in (None,"text/plain","application/x-www-form-urlencoded","multipart/form-data; boundary=x","application/json; charset=utf-8","APPLICATION/JSON","application/json;","application/jsonx","text/plain; application/json",""):
        casos.append(("POST","/api/acceso/avisos/99/visto",(galleta,O,"Content-Length: 2",*(() if tipo is None else ("Content-Type: "+tipo,)))))
    return [(m,r,c,b"{}" if m=="POST" else b"") for m,r,c in casos]


async def comparar(original,base,casos,igual=resumen):
    distintas=[]
    for metodo,ruta,cab,cuerpo in casos:
        py,rs=[await cruda(u,peticion(metodo,ruta,u,*cab),cuerpo) for u in (original,base)]
        if igual(py)!=igual(rs) or py and rs and seguras(py)!=seguras(rs):
            distintas.append((metodo,ruta,[c[:90] for c in cab],igual(py),igual(rs),"" if not (py and rs) or seguras(py)==seguras(rs) else (seguras(py),seguras(rs))))
    return distintas


async def explora():
    async with portales(lambda a: a.hacer("INSERT INTO ajustes VALUES('x','1')")) as (a,original,datos,sesiones):
        async with rust(datos) as (base,p):
            casos=await origen(original,base,sesiones)
            d=await comparar(original,base,casos)
            print("ORIGEN",len(casos),len(d))
            for x in d: print(x)
            g="Cookie: vdi_sesion="+sesiones["alumno"]
            rutas=["/","/consola","/enlace","/ver","/rdp","/nada","/api","/api/","/api/nada","//api/yo","/%63onsola","/api/%79o","/web","/web/","/web//","/web/partes","/web/partes/","/web/app.js","/web/%61pp.js","/web/app.js/","/web/./app.js",
                "/web/partes/../app.js","/web/../web/app.js","/web/..%2fvdi/web.py","/web/%2e%2e%2fvdi/web.py","/web/..%5cvdi/web.py","/web/app.js%00","/web/%00","/web/%ff","/web/%","/web//etc/passwd","/web/%2fetc/passwd","/web/app.js?x=1","/web/app.js;a","/raiz.crt","/robots.txt","/api/yo?x=%ff"]
            casos=[(m,r,(g,O,*(("Content-Length: 0",) if m!="GET" else ())),b"") for r in rutas for m in ("GET","HEAD","POST","DELETE","PUT","OPTIONS","PATCH","TRACE")]
            d=await comparar(original,base,casos)
            print("RUTAS",len(casos),len(d))
            for x in d: print(x)
            casos=[]
            s=sesiones["alumno"]; otra=sesiones["docente"]
            m=web.marca(s)
            for c in (f"vdi_sesion={s}",f'vdi_sesion="{s}"',f"a=1; vdi_sesion={s}",f"vdi_sesion={s};b=2",f"VDI_SESION={s}",f"vdi_sesion ={s}",f"vdi_sesion={otra}; vdi_sesion={s}",f"vdi_sesion={s}; vdi_sesion=",f"vdi_sesion={s}; vdi_sesion",
                f"nombre=José; vdi_sesion={s}",f"vdi_sesion={s}; nombre=ñ",f"nombre=Jos\xe9; vdi_sesion={s}".encode("latin1"),f"a=\x7f; vdi_sesion={s}",f"vdi_sesion={s}=",f"vdi_sesion= {s}",f"vdi_sesion={s}\t",f"a={'x'*7000}; vdi_sesion={s}",f"a={'x'*8300}; vdi_sesion={s}"):
                cc=b"Cookie: "+(c if isinstance(c,bytes) else c.encode())
                for mm in ((),(f"X-Pupitre-Sesion: {m}",),(f"X-Pupitre-Sesion: {m.upper()}",),(f"X-Pupitre-Sesion: {m[:10]}",),("X-Pupitre-Sesion:",),("X-Pupitre-Sesion: ñ",)):
                    casos+=[("GET","/api/yo",(cc,*mm),b""),("GET","/api/acceso/sesion",(cc,*mm),b"")]
            casos+=[("GET","/api/yo",(f"Cookie: vdi_sesion={otra}",f"Cookie: vdi_sesion={s}"),b""),("GET","/api/yo",("Cookie: a=ñ",f"Cookie: vdi_sesion={s}"),b"")]
            for z in ("Bearer","Bearer ","bearer x","Bearer\tx","Basic x","Bearer ñ","Token x"):
                casos+=[("GET","/api/yo",(g,"Authorization: "+z),b""),("GET","/api/acceso/sesion",(g,"Authorization: "+z),b"")]
            def sin_segundos(r):
                x=resumen(r)
                return x and (x[0],{k:v for k,v in x[1].items() if k not in ("quedan","fin")} if isinstance(x[1],dict) else x[1])
            d=await comparar(original,base,casos,sin_segundos)
            print("GALLETAS",len(casos),len(d))
            for x in d: print(x)
            casos=[]
            def js(b,*mas): casos.append(("POST","/api/entrar",(O,J,f"Content-Length: {len(b)}",*mas),b))
            for n in (262142,262143,262144,262145,300000): js(b'{"usuario":"nadie","clave":"'+b"x"*(n-30)+b'"}')
            js(b"");js(b"[]");js(b"null");js(b"{");js(b"\xff");js(b'{"usuario":NaN}');js(b'\xef\xbb\xbf{}');js(b'{"usuario":"\\ud800","clave":"x"}');js(b"["*100000);js(b'{"a":'*300+b"1"+b"}"*300);js(b'{"usuario":1e999,"clave":[1]}');js(b'{"usuario":"a","usuario":"b"}');js(b"{}",);js('{"usuario":"ñ"}'.encode("latin1"))
            casos.append(("POST","/api/entrar",(O,J,"Transfer-Encoding: chunked"),b"2\r\n{}\r\n0\r\n\r\n"))
            casos.append(("POST","/api/entrar",(O,J,"Transfer-Encoding: chunked","Content-Length: 2"),b"2\r\n{}\r\n0\r\n\r\n"))
            casos.append(("POST","/api/entrar",(O,J,"Content-Length: 2","Content-Length: 3"),b"{} "))
            casos.append(("POST","/api/entrar",(O,J,"Content-Length: -1"),b"{}"))
            casos.append(("POST","/api/entrar",(O,J,"Content-Length: +2"),b"{}"))
            casos.append(("POST","/api/entrar",(O,J),b""))
            casos.append(("GET","/api/yo",tuple(f"X-{i}: 1" for i in range(110)),b""))
            casos.append(("GET","/api/yo",("X-A: "+"x"*9000,),b""))
            casos.append(("GET","/api/yo?"+"x"*9000,(),b""))
            casos.append(("GET","/api/yo",(" X-A: 1",),b""))
            casos.append(("GET","/api/yo",("X A: 1",),b""))
            casos.append(("GET","/api/yo",("Host: otro",),b""))
            d=await comparar(original,base,casos)
            print("CUERPOS",len(casos),len(d))
            for x in d: print(x)
            for n in (300_000,2_000_000,20_000_000):
                for u in (original,base):
                    r=[]
                    for _ in range(10):
                        b=b'{"a":"'+b"x"*n+b'"}'
                        x=await cruda(u,peticion("POST","/api/entrar",u,O,J,f"Content-Length: {len(b)}"),b)
                        r.append(x and x[0])
                    print("GRANDE",n,"python" if u==original else "rust",r)
            print("STDERR",p.dicho,p.returncode)


def campos():
    """Todos los nombres de dato que lee el portal de Python."""
    s=set()
    for f in (Path(__file__).parents[2]/"vdi").rglob("*.py"):
        s|=set(re.findall(r'''\bd(?:\.get\(|\[)"(\w+)"''',f.read_text()))
    return sorted(s)


async def fuzz():
    from api_claves import rutas
    todas=list(dict.fromkeys((m,r) for m,r,_ in rutas()))
    fuera={"windows/controladores","cuidado/comprobar","cuidado/avisos/probar","acceso/correo/probar","salir","configurar"}
    nombres=campos()
    print("campos",len(nombres),"rutas",len(todas))
    valores=[None,True,-1,2**63,1e300,"","ñ"*50,"é\u0000\U0001f600","a\nb",[],[None],[-1,"ñ",{}],{},{"ñ":[1]},"99999999999999999999","-1"]
    async with portales() as (a,original,datos,sesiones):
        async with rust(datos) as (base,p):
            malas={}
            for metodo,ruta in todas:
                if ruta in fuera or ruta.startswith("copias"): continue
                for v in (valores if metodo=="POST" else (None,)):
                    b=json.dumps({k:v for k in nombres}).encode() if metodo=="POST" else b""
                    r=await cruda(base,peticion(metodo,"/api/"+ruta,base,"Cookie: vdi_sesion="+sesiones["admin"],O,J,f"Content-Length: {len(b)}"),b)
                    if r is None or r[0]==500:
                        malas.setdefault((metodo,ruta),[]).append((repr(v)[:20],r and r[0]))
            print("500 o cortes:",len(malas))
            for k,v in malas.items(): print(k,v[:20])
            print("STDERR",len(p.dicho),"".join(p.dicho)[:4000])
            r=await cruda(base,peticion("GET","/api/acceso/entrada",base))
            print("SIGUE",r and r[0],p.returncode)


async def python_suelto(datos):
    """Un portal de Python en este proceso, para poder ponerle el mismo tope."""
    from aiohttp import web as aio
    app=web.montar(datos,Falso(),proxys=web.proxys(os.environ.get("PROXYS","")))
    c=aio.AppRunner(app,access_log=None)
    await c.setup()
    s=aio.TCPSite(c,"127.0.0.1",0)
    await s.start()
    print("Pupitre en http://127.0.0.1:%d"%s._server.sockets[0].getsockname()[1],flush=True)
    await asyncio.Event().wait()


@asynccontextmanager
async def python(datos,topes):
    p=await asyncio.create_subprocess_exec("bash","-c",f'ulimit -n {topes}; exec "$0" "$@"',sys.executable,"-B",__file__,"servidor",str(datos),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        yield (await asyncio.wait_for(p.stdout.readline(),20)).decode().strip().removeprefix("Pupitre en "),p
    finally:
        if p.returncode is None: p.terminate()
        await p.wait()


async def aguanta(url,p,topes):
    """Más conexiones calladas de las que caben, sin cuenta. Al soltarlas, ¿sigue contestando?"""
    sitio,puerto=url.removeprefix("http://").split(":")
    abiertas=[]
    for _ in range(topes+40):
        try: abiertas.append(await asyncio.wait_for(asyncio.open_connection(sitio,int(puerto)),2))
        except (OSError,TimeoutError): break
    await asyncio.sleep(1)
    n=len(abiertas)
    for _,e in abiertas: e.close()
    await asyncio.sleep(2.5)
    try: r=await cruda(url,peticion("GET","/api/acceso/entrada",url),espera=8)
    except (OSError,TimeoutError) as e: r=(repr(e),)
    return n,p.returncode,r and r[0]


async def topes():
    with tempfile.TemporaryDirectory() as t:
        async with python(Path(t)/"py",128) as (u,p):
            print("PYTHON",await aguanta(u,p,128))
    async with portales() as (a,original,datos,_):
        async with rust(datos,topes=128) as (u,p):
            print("RUST solo",await aguanta(u,p,128),p.dicho)
        async with rust(datos,topes=64,PUPITRE_MODO="delante",PUPITRE_PUERTO_PYTHON=original.rsplit(":",1)[1]) as (u,p):
            print("RUST delante",await aguanta(u,p,64),p.dicho)


async def intenta(url,usuario,clave,ip,*mas):
    b=json.dumps(dict(usuario=usuario,clave=clave)).encode()
    return await cruda(url,peticion("POST","/api/entrar",url,J,f"Content-Length: {len(b)}",f"X-Forwarded-For: {ip}",*(mas or (O,)),host="centro.test" if mas else None),b)


async def proxy():
    def preparar(a):
        a.crear_persona("ana","Ana","A","alumno",clave=CLAVE) if "clave" in a.crear_persona.__code__.co_varnames else None
        from vdi.almacen import cifrar
        a.hacer("UPDATE personas SET clave=?,cambiar=0 WHERE usuario='ana'",cifrar(CLAVE))
        a.servicio.partes[0].p.proxys=web.proxys("127.0.0.1")
    async with portales(preparar) as (a,original,datos,_):
        async with rust(datos,VDI_PROXY="127.0.0.1") as (base,p):
            for u in (original,base):
                r=await intenta(u,"ana",CLAVE,"10.0.0.1","Origin: https://centro.test","X-Forwarded-Proto: https")
                print("PROXY",u==original,r[0],r[2][:80],r[1].get("set-cookie"))
                n=[(await intenta(u,f"a{i}","mala",f"10.1.0.{i}"))[0] for i in range(31)]
                r=await intenta(u,"ana",CLAVE,"10.9.0.9")
                print("FRENO",u==original,n[-3:],r[0],r[2][:80])


async def delante():
    async with portales() as (a,original,datos,sesiones):
        async with rust(datos.parent/"python",PUPITRE_MODO="delante",PUPITRE_PUERTO_PYTHON=original.rsplit(":",1)[1]) as (base,p):
            for c in ("",  "; a=ñ"):
                for ruta in ("/api/docentes","/api/yo","/api/acceso/sesion"):
                    print(c,ruta,[(x[0],x[2][:60]) for x in [await cruda(u,peticion("GET",ruta,u,f"Cookie: vdi_sesion={sesiones['docente']}{c}")) for u in (original,base)]])


async def principal():
    if sys.argv[1]=="servidor":
        return await python_suelto(sys.argv[2])
    for x in sys.argv[2:]:
        await asyncio.wait_for(globals()[x](),600)

if __name__=="__main__":
    asyncio.run(principal())
