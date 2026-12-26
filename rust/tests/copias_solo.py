"""Copias de seguridad del modo solo frente a Python: rutas, formato en los dos sentidos, cortes, daños, retención y recuperación.
Los discos son archivos pequeños con cabecera qcow2, en una carpeta temporal. No se abre libvirt."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, closing
import datetime
import io
import json
import os
from pathlib import Path
import random
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, igual, portales, registro, rust, web
from vdi import copias, motor, sitios

BIEN=dict(carpeta="",activa=False,cada="dia",dia=0,hora="03:00",conservar=7)
MEDIAS="copia-20260101-000000"
MIB=1<<20


def disco(dentro,base=""):
    """Lo justo de un qcow2: la cabecera con la ruta de su base."""
    ruta=("/almacen/"+base).encode() if base else b""
    cab=b"QFI\xfb"+(3).to_bytes(4)+(400 if base else 0).to_bytes(8)+len(ruta).to_bytes(4)+(16).to_bytes(4)
    return (cab.ljust(400,b"\0")+ruta).ljust(65536,b"\0")+dentro


class Motor(Falso):
    """Como el de verdad, sabe la base de un disco por su cabecera."""
    def subir(self,n,trozos,capacidad,plantilla):
        d=b"".join(trozos)
        self.nuevo(n,os.path.basename(motor.base_escrita(d) or ""),d,capacidad//2**30)


def almacen(*fuera):
    m=Motor()
    for n,base,dentro in ((web.BASE,"",b"debian"),("vdi-base","",b"base"),("vdi-e","vdi-base",b"de e"),("vdi-f","vdi-base",b"de f"),
                          ("vdi-g","vdi-base",random.Random(1).randbytes(3*MIB)),("vdi-e-p1","vdi-base",b"punto")):
        if n not in fuera:
            m.discos.discard(n)
            m.nuevo(n,base,disco(dentro,base))
    return m


def semilla(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET tocado=5")
    a.hacer("UPDATE escritorios SET nombre='Prácticas «ñ» 😀' WHERE id='e'")
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('p1','e','Antes','vdi-e-p1',9,'mano')")


def llenar(datos,m):
    c=datos/"discos-de-prueba"
    c.mkdir()
    for n in m.discos:
        (c/n).write_bytes(m.dentro[n])
    (datos/"muestras").mkdir()
    (datos/"muestras"/("ñ"*60+".jpg")).write_bytes(b"foto")
    (datos/"muestras"/"enlace").symlink_to("/etc/passwd")
    (datos/"videos").mkdir()
    (datos/"videos"/"no").write_bytes(b"no va")


class Lado:
    """Un portal, sea cual sea, y su carpeta de copias."""
    def __init__(self,cliente,url,galleta,carpeta):
        self.cliente,self.url,self.galleta,self.c=cliente,url,galleta,Path(carpeta)

    async def __call__(self,metodo,ruta,d=None,cod=200):
        h={"Origin":self.url,"Cookie":"vdi_sesion="+self.galleta}
        async with self.cliente.request(metodo,self.url+"/api/"+ruta,headers=h,json={} if d is None and metodo=="POST" else d) as r:
            x=await r.json()
            assert cod is None or r.status==cod,(metodo,ruta,r.status,x)
            return x if cod else (r.status,x)

    async def ver(self):
        return await self("GET","copias")

    async def fin(self):
        for _ in range(1500):
            v=await self.ver()
            if not v["trabajo"]:
                return await self.ver()         # Python lee lo comprobado antes de mirar si ha acabado
            await asyncio.sleep(.02)
        raise AssertionError("La tarea no acaba")

    async def copia(self,ok=True):
        await self("POST","copias",cod=202)
        v=await self.fin()
        assert v["ultima"]["ok"]==ok,(v["ultima"],v["aviso"])
        return self.c/v["ultima"]["copia"] if ok else v["ultima"]["texto"]

    async def recuperar(self,d,i,ok=True):
        await self("POST",f"copias/{d.name}/recuperar",dict(escritorio=i),202)
        v=await self.fin()
        assert v["aviso"]["ok"]==ok,v["aviso"]
        return v["aviso"]["texto"]


@asynccontextmanager
async def dos(cliente,motores=None):
    """(Python, Rust, base de Python, datos de Rust, sesiones, cómo parar Rust), con los mismos discos."""
    m=motores or almacen()
    async with portales(semilla,m) as (a,original,datos,sesiones):
        llenar(datos,m)
        async with AsyncExitStack() as pila:
            base=await pila.enter_async_context(rust(datos))
            yield (Lado(cliente,original,sesiones["admin"],datos.parent/"python-copias"),Lado(cliente,base,sesiones["admin"],datos.parent/"rust-copias"),a,datos,sesiones,pila.aclose)


@asynccontextmanager
async def solo(cliente,m=None,antes=None,iniciar=rust):
    """Solo Rust, para lo que Python no tiene o no se puede comparar. Devuelve también cómo volver a arrancarlo."""
    m=m or almacen()
    async with portales(semilla,m) as (_,_,datos,sesiones):
        llenar(datos,m)
        if antes:
            antes(datos)
        @asynccontextmanager
        async def abrir():
            async with iniciar(datos) as base:
                yield Lado(cliente,base,sesiones["admin"],datos.parent/"rust-copias")
        yield abrir,datos


def foto(carpeta):
    """Todo lo que hay dentro, sin seguir enlaces."""
    return {str(x.relative_to(carpeta)):os.readlink(x) if x.is_symlink() else x.read_bytes() if x.is_file() else None for x in sorted(carpeta.rglob("*"))}


def dentro(d,ficha):
    return b"".join(copias.leer(d/ficha["archivo"],ficha))


def filas(ruta,sql):
    with closing(sqlite3.connect(ruta)) as db:
        return db.execute(sql).fetchall()


def envejecer(d,n):
    """Los nombres llevan la hora: se cambia para no esperar un segundo."""
    return d.rename(d.with_name(f"copia-20200101-0000{n:02}"))


def firmar(d,m):
    m["firma"]=copias.firma(m)
    (d/"manifiesto.json").write_text(json.dumps(m,ensure_ascii=False))


# Rutas
async def rutas(cliente):
    async with dos(cliente) as (p,r,a,datos,sesiones,parar):
        async def va(rol,metodo,ruta,d=None,estado=None):
            return await igual(cliente,p.url,r.url,sesiones,rol,metodo,ruta,d,estado)
        una="copias/"+MEDIAS
        todas=(("GET","copias"),("POST","copias"),("POST","copias/parar"),("POST","copias/ajustes"),("POST","copias/mirar"),("POST","copias/orden"),("GET","copias/discos"),
               ("POST",una+"/comprobar"),("POST",una+"/recuperar"),("DELETE",una))
        for metodo,ruta in todas:
            for rol,s in ((None,401),("alumno",403),("docente",403),("gestor",403)):
                await va(rol,metodo,ruta,{} if metodo=="POST" else None,s)
        await va("admin","POST","copias/parar",{},200)
        await va("admin","GET","copias/discos",None,200)
        # Ajustes
        for d in (*({**BIEN,k:v} for k,vs in dict(activa=(1,None,"si"),cada=("mes",1,None),dia=(7,-1,True,"1",1.0,None),hora=("25:00","3:00","03:60","03:00 ","0300",3,None),
                    conservar=(0,61,True,"7",7.0),carpeta=(None,5,"a"*301,"/x\n","/x\u200b","copias","/no/existe","/","/etc/hostname","/usr/../..")).items() for v in vs),
                  {},{**BIEN,"hora":"x","conservar":0},{**BIEN,"carpeta":str(Path(web.__file__).parents[1])},{**BIEN,"carpeta":str(Path(web.__file__).parent)}):
            await va("admin","POST","copias/ajustes",d,400)
        await va("admin","POST","copias/ajustes",[],400)
        for lado,propios in ((p,"python"),(r,"rust")):
            for c in (datos.parent,datos.parent/propios,datos.parent/propios/"portadas"):
                assert "aparte" in (await lado("POST","copias/ajustes",{**BIEN,"carpeta":str(c)},400))["error"]
        await va("admin","POST","copias/ajustes",{**BIEN,"cada":"semana","dia":6,"hora":"23:59","conservar":60,"carpeta":"  "},200)
        assert not a.ajuste("copias")["activa"]
        # Mirar una carpeta. No cambia nada.
        for d in ({},{"carpeta":""},{"carpeta":"  "},{"carpeta":3},{"carpeta":"/x\0y"},{"carpeta":"a"*301},{"carpeta":"nada"},{"carpeta":"/no/existe"},{"carpeta":"/"},[]):
            await va("admin","POST","copias/mirar",d,400)
        with tempfile.TemporaryDirectory(dir="/var/tmp") as t, tempfile.TemporaryDirectory() as otra:
            for c in (t,otra):
                x,y=[await lado("POST","copias/mirar",{"carpeta":f" {c} "}) for lado in (p,r)]
                assert abs(x.pop("libre")-y.pop("libre"))<2**30 and x.pop("ocupa")>0 and y.pop("ocupa")>3*MIB
                assert x==y and x["carpeta"]==c,(x,y)
                assert not os.listdir(c)
            Path(t).chmod(0o500)
            assert await va("admin","POST","copias/ajustes",{**BIEN,"carpeta":t},400)=={"error":"El portal no puede escribir en esa carpeta. Revisa sus permisos."}
            Path(t).chmod(0o700)
        # Órdenes para conectar un NAS. Llevan lo que se escribe: comillas y saltos no deben pasar.
        azar=random.Random(7)
        equipos=("nas","nas.local","192.168.1.20","-a","a-",".a","a b","a;b","$(id)","ñas","a"*252,"a"*253,""," nas ",None,5)
        partes=("copias","mis copias","a/b","/a/b/","\\a\\b","a//b","../b",".x","-x","_x","ñandú","x ","x'y",'x"y',"x;y","x\ny","a"*201,"","٣","x²","1.2+3-4","e\u0301",None,[])
        pedidos=[dict(tipo=t,equipo=e,compartida=c) for t in ("smb","nfs") for e,c in [(e,"copias") for e in equipos]+[("nas",c) for c in partes]]
        pedidos+=[dict(tipo=azar.choice(("smb","nfs","disco","x")),equipo=azar.choice(equipos),compartida=azar.choice(partes),disco=azar.choice(("ab","x;y",None))) for _ in range(60)]
        for d in ({},{"tipo":["smb"]},{"tipo":"disco"},{"tipo":"disco","disco":"no-esta"},*pedidos):
            await va("admin","POST","copias/orden",d)
        # Nombres hostiles
        for n in ("..","..%2F..%2Fetc","copia-2026","copia-20260101-0000000","copia-20260101-00000x",MEDIAS,"%00","."+MEDIAS+".a-medias","copia-20260101-000000%2F..","copia-٢٠٢٦٠١٠١-000000"):
            for lado in (p,r):
                for metodo,ruta in (("DELETE",""),("POST","/comprobar"),("POST","/recuperar")):
                    if n!="..":         # el cliente la resuelve antes de pedirla
                        assert (await lado(metodo,f"copias/{n}{ruta}",{},404))["error"]=="Esa copia ya no existe.",n
        # El listado vacío
        x,y=await p.ver(),await r.ver()
        assert abs(x.pop("libre")-y.pop("libre"))<2**30 and x["ajustes"].pop("desde") and y["ajustes"].pop("desde")
        assert y.pop("cifrado") is False                      # solo lo tiene Rust
        assert json.loads(json.dumps(x).replace("python-copias","rust-copias"))==y,(x,y)
        # Con copias: lo mismo salvo tamaños y fechas
        (d,m),(e,n)=[(d,copias.manifiesto(d)) for d in (await p.copia(),await r.copia())]
        assert not copias.comprobar(d) and not copias.comprobar(e)
        assert m["datos"].keys()==n["datos"].keys() and m["base"].keys()==n["base"].keys()
        limpio=lambda m: {**{k:m[k] for k in m if k not in ("cuando","firma","base","datos")},"discos":[{k:v for k,v in x.items() if k not in ("bytes","sha256","sello")} for x in m["discos"]]}
        assert limpio(m)==limpio(n),(limpio(m),limpio(n))
        x,y=await p.ver(),await r.ver()
        for v in (x,y):
            c,=v["copias"]
            assert c.pop("cifrada",False) is False
            assert c.pop("bytes")==c.pop("propios")>3*MIB and c.pop("id") and c.pop("cuando") and v["ultima"].pop("copia") and v["ultima"].pop("cuando") and v["ultima"].pop("duro")
        assert [x["copias"],x["ultima"],x["aviso"],x["trabajo"]]==[y["copias"],y["ultima"],y["aviso"],y["trabajo"]],(x,y)
        for lado,d in ((p,d),(r,e)):
            await lado("POST",f"copias/{d.name}/comprobar",cod=202)
            v=await lado.fin()
            assert v["copias"][0]["comprobada"]["mal"]==0 and v["aviso"]["texto"]=="La copia está bien."
            await lado("POST",f"copias/{d.name}/recuperar",{},404)
            await lado("POST",f"copias/{d.name}/recuperar",[],400)
            await lado("POST",f"copias/{d.name}/recuperar",{"escritorio":["e"]},404 if lado is r else None)
            await lado("DELETE","copias/"+d.name)
            assert not list(lado.c.iterdir())
        claves={k for k, in a.db.execute("SELECT clave FROM ajustes WHERE clave LIKE 'copias%'")}
        await parar()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            tapar=lambda l: [(q,re.sub(r"\d{8}-\d{6}","#",t),*z) for q,t,*z in l]
            assert tapar(registro(db))==tapar(registro(a.db)),(registro(db),registro(a.db))
            assert {k for k, in db.execute("SELECT clave FROM ajustes WHERE clave LIKE 'copias%'")}==claves


# Formato
async def ida_y_vuelta(cliente):
    """Una copia de cada programa la comprueba, la recupera y la restaura entera el otro."""
    m=almacen()
    async with dos(cliente,m) as (p,r,a,datos,_,parar):
        # La clave con la que se entra en los demás servidores no sale en la copia.
        (datos/"nodos").mkdir(exist_ok=True)
        (datos/"nodos"/"clave").write_text("secreta")
        d=await r.copia()
        assert d.stat().st_mode&0o777==0o700 and r.c.stat().st_mode&0o777==0o700
        assert all(x.stat().st_mode&0o777==0o600 for x in d.iterdir())
        ficha=copias.manifiesto(d)
        assert sorted(x.name for x in d.iterdir())==sorted(["manifiesto.json",ficha["base"]["archivo"],ficha["datos"]["archivo"],*(x["archivo"] for x in ficha["discos"])])
        assert {x["volumen"]:x["base"] for x in ficha["discos"]}=={web.BASE:None,"vdi-base":None,"vdi-e":"vdi-base","vdi-f":"vdi-base","vdi-g":"vdi-base","vdi-e-p1":"vdi-base"}
        assert not ficha["saltados"] and all(dentro(d,x)==m.dentro[x["volumen"]] for x in ficha["discos"])
        with tarfile.open(fileobj=io.BytesIO(dentro(d,ficha["datos"]))) as t:
            nombres=set(t.getnames())
            assert t.extractfile("muestras/"+"ñ"*60+".jpg").read()==b"foto"
        assert not {n for n in nombres if n.split("/")[0] in ("videos","nodos","discos-de-prueba","portal.db","portal.db-wal") or "enlace" in n},nombres
        # Una hecha por Python, en la carpeta de Rust, y al revés
        propia=await p.copia()
        suya=envejecer(Path(shutil.copytree(propia,r.c/propia.name,dirs_exist_ok=False)) if propia.name!=d.name else Path(shutil.copytree(propia,r.c/"copia-20200101-000009")),1)
        ajena=Path(shutil.copytree(d,p.c/"copia-20200101-000001"))
        assert not copias.comprobar(ajena)
        for lado,c in ((r,suya),(p,ajena)):
            await lado("POST",f"copias/{c.name}/comprobar",cod=202)
            assert (await lado.fin())["aviso"]["ok"]
        # Se cambia el disco y vuelve el de la copia. El que había queda como punto.
        for v in ("vdi-e","vdi-f"):
            m.dentro[v]=disco(b"cambiado",m.base[v])
            (datos/"discos-de-prueba"/v).write_bytes(m.dentro[v])
        assert await r.recuperar(suya,"e")==await p.recuperar(ajena,"e")
        # Y uno que ya no existe, sin su plantilla
        a.hacer("DELETE FROM escritorios WHERE id='f'")
        await p.recuperar(ajena,"f")
        assert m.dentro["vdi-e-g2.qcow2"]==disco(b"de e","vdi-base") and m.dentro["vdi-f-g2.qcow2"]==disco(b"de f","vdi-base")
        quedo=lambda n:(datos/"discos-de-prueba"/n).read_bytes()
        assert quedo("vdi-e-g2.qcow2")==disco(b"de e","vdi-base") and quedo("vdi-e")==disco(b"cambiado","vdi-base")
        consulta="SELECT id,nombre,volumen,generacion,estado,aviso,disco,version,tocado FROM escritorios WHERE id='e'"
        puntos="SELECT nombre,volumen,tipo,version,disco,round(caduca-creado) FROM puntos ORDER BY volumen"
        lista=lambda q:[tuple(f) for f in a.db.execute(q)]
        suyos=lista(consulta),lista(puntos)
        assert len(suyos[1])==2
        # Restauración completa con Python de la copia de Rust
        nuevo,dir_nuevo=Motor(),datos.parent/"restaurado"
        nuevo.discos.clear()
        copias.restaurar(d,dir_nuevo,nuevo,lambda *_:None)
        assert {v:nuevo.dentro[v] for v in nuevo.discos}=={x["volumen"]:dentro(d,x) for x in ficha["discos"]}
        ruta=dir_nuevo/"portal.db"
        assert filas(ruta,"PRAGMA integrity_check")==[("ok",)] and not filas(ruta,"PRAGMA foreign_key_check")
        assert filas(ruta,"SELECT count(*) FROM sesiones")==[(0,)] and filas(ruta,"SELECT count(*) FROM escritorios")==[(3,)]
        assert (dir_nuevo/"muestras"/("ñ"*60+".jpg")).read_bytes()==b"foto"
        await parar()
        ruta=datos/"portal.db"
        assert (filas(ruta,consulta),filas(ruta,puntos))==suyos,(filas(ruta,consulta),suyos)
        assert not filas(ruta,"SELECT * FROM sobrantes") and not list((datos/"discos-de-prueba").glob(".*"))


async def borrado(cliente):
    """Vuelve un escritorio que ya no existe, con su plantilla, que tampoco está. Uno en marcha, ocupado o en la papelera no se toca."""
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            d=await r.copia()
        c=datos/"discos-de-prueba"
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            antes=db.execute("SELECT nombre,ram,cpu,red,uuid,dueno,plantilla FROM escritorios WHERE id='f'").fetchone()
            db.execute("DELETE FROM puntos")
            db.execute("DELETE FROM escritorios")
            db.execute("DELETE FROM plantillas WHERE id='base'")
            db.commit()
        for n in ("vdi-base","vdi-e","vdi-f","vdi-g","vdi-e-p1"):
            (c/n).unlink()
        async with abrir() as r:
            assert await r.recuperar(d,"f")=="«f» de Alumno se ha recuperado."
            e,=(e for e in (await r.ver())["copias"][0]["escritorios"] if e["id"]=="f")
            assert e["ahora"]=="apagado"
        ruta=datos/"portal.db"
        assert filas(ruta,"SELECT nombre,ram,cpu,red,uuid,dueno,plantilla FROM escritorios")==[antes]
        assert filas(ruta,"SELECT volumen,generacion,estado,aviso FROM escritorios")==[("vdi-f-g2.qcow2",2,"apagado","Recuperado de una copia de seguridad.")]
        assert filas(ruta,"SELECT volumen,estado,dueno FROM plantillas WHERE id='base'")==[("vdi-base","convertida",None)] and not filas(ruta,"SELECT * FROM sobrantes")
        assert (c/"vdi-f-g2.qcow2").read_bytes()==disco(b"de f","vdi-base") and (c/"vdi-base").read_bytes()==disco(b"base")
        for estado,texto in (("listo","Para el escritorio antes de recuperar su copia."),("copiando","El escritorio está ocupado. Espera a que termine."),("papelera","Ese escritorio está en la papelera. Restáuralo antes desde allí.")):
            with closing(sqlite3.connect(ruta)) as db:
                db.execute("UPDATE escritorios SET estado=?",(estado,))
                db.commit()
            async with abrir() as r:
                hoy={e["id"]:e["ahora"] for e in (await r.ver())["copias"][0]["escritorios"]}["f"]
                if hoy==estado:
                    assert (await r("POST",f"copias/{d.name}/recuperar",{"escritorio":"f"},409))["error"]==texto
                else:
                    assert estado=="copiando" and hoy=="apagado"        # lo cortado se corrige al arrancar


# Daños
async def danos(cliente):
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            buena=envejecer(await r.copia(),1)
            c=datos/"discos-de-prueba"
            alterada=envejecer(await r.copia(),2)
            assert all(x["como"]=="igual" for x in copias.manifiesto(alterada)["discos"]) and not copias.comprobar(alterada)
            assert (alterada/"vdi-e.zst").samefile(buena/"vdi-e.zst")
            # Un bit cambiado en la última. Está enlazado, así que la primera también se estropea.
            f=alterada/"vdi-e.zst"
            b=bytearray(f.read_bytes())
            b[len(b)//2]^=1
            f.write_bytes(b)
            assert copias.comprobar(alterada)==["vdi-e.zst"]
            await r("POST",f"copias/{alterada.name}/comprobar",cod=202)
            v=await r.fin()
            assert v["aviso"]["texto"]=="La copia tiene 1 archivos dañados. No te fíes de ella y haz otra." and v["copias"][0]["comprobada"]["mal"]==1
            antes=foto(c)
            assert "dañado" in await r.recuperar(alterada,"e",False)
            assert foto(c)==antes
            # El daño no pasa a la siguiente
            otra=envejecer(await r.copia(),3)
            assert not copias.comprobar(otra) and {x["volumen"]:x["como"] for x in copias.manifiesto(otra)["discos"]}["vdi-e"]=="parado"
            assert await r.recuperar(otra,"e")
            # Manifiestos: cortado, cambiado a mano, con rutas de fuera aunque la firma sea buena, enorme, enlace o carpeta
            m=copias.manifiesto(otra)
            fuera=datos.parent/"fuera"
            fuera.write_bytes(b"ajeno")
            def rutas_malas():
                yield lambda d:(d/"manifiesto.json").write_bytes((d/"manifiesto.json").read_bytes()[:-9])
                yield lambda d:(d/"manifiesto.json").write_text(json.dumps({**m,"cuando":1}))
                yield lambda d:(d/"manifiesto.json").unlink()
                yield lambda d:firmar(d,{**m,"discos":[{**x,"archivo":"../../fuera"} for x in m["discos"]]})
                yield lambda d:firmar(d,{**m,"discos":[{**x,"volumen":"../x"} for x in m["discos"]]})
                yield lambda d:firmar(d,{**m,"formato":2})
                yield lambda d:(d/"manifiesto.json").write_text("["*200000)
            malas=list(rutas_malas())
            for n,romper in enumerate(malas,10):
                x=Path(shutil.copytree(otra,r.c/f"copia-20190101-0000{n}"))
                romper(x)
                for metodo,cola in (("comprobar",202),("recuperar",409)):
                    y=await r("POST",f"copias/{x.name}/{metodo}",{"escritorio":"e"},cola)
                    aviso=y["error"] if cola==409 else (await r.fin())["aviso"]["texto"]
                    assert aviso==f"La copia {x.name} está dañada: no se entiende su manifiesto.",(n,aviso)
            v=await r.ver()
            assert sum("mal" in x for x in v["copias"])==len(malas),v
            assert fuera.read_bytes()==b"ajeno"


@asynccontextmanager
async def lleno(datos):
    """El portal con su carpeta de copias en un disco casi sin archivos libres, dentro de un espacio de nombres propio."""
    c=datos.parent/"rust-copias"
    c.mkdir(mode=0o700,exist_ok=True)
    guion='mount -t tmpfs -o size=4G,nr_inodes=9,mode=700 x "$1" && exec "$2"'
    env={**os.environ,"VDI_PUERTO":"0","VDI_ESCUCHA":"127.0.0.1","VDI_DATOS":str(datos),"PUPITRE_MODO":"solo","PUPITRE_PUERTO_PYTHON":"0"}
    x=await asyncio.create_subprocess_exec("unshare","-rm","sh","-c",guion,"sh",str(c),sys.argv[1],env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    try:
        linea=(await asyncio.wait_for(x.stdout.readline(),PLAZO_ARRANQUE)).decode().strip()
        yield linea.removeprefix("Pupitre en ") if linea.startswith("Pupitre en ") else None
    finally:
        if x.returncode is None:
            x.terminate()
        await x.wait()


async def sin_sitio(cliente):
    async with solo(cliente,iniciar=lleno) as (abrir,datos):
        async with abrir() as r:
            if not r.url:
                print("AVISO: aquí no se puede montar un disco pequeño (unshare). No se ha probado el disco lleno.")
                return
            assert await r.copia(False)=="No queda sitio en el disco de copias. Haz sitio en él o elige otro disco para las copias."
            v=await r.ver()
            assert not v["copias"] and v["ultima"]["fallos"]==1 and not v["aviso"]["ok"]
            assert await r.copia(False)=="No queda sitio en el disco de copias. Haz sitio en él o elige otro disco para las copias." and (await r.ver())["ultima"]["fallos"]==2
            # No ha quedado nada a medias que ocupe: las dos veces ha fallado igual, y al arrancar no hay corte que contar.


# Cortes
def grande(datos):
    """Un disco que tarda, para poder cortar a mitad."""
    (datos/"discos-de-prueba"/"vdi-g").write_bytes(disco(random.Random(2).randbytes(48*MIB),"vdi-base"))


async def a_mitad(r,n=1):
    for _ in range(2000):
        t=(await r.ver())["trabajo"]
        if t and t["hecho"]>n:
            return t
        await asyncio.sleep(.005)
    raise AssertionError("No empieza")


async def cortes(cliente):
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            buena=envejecer(await r.copia(),1)
        grande(datos)
        antes=foto(buena)
        # La tarea se para sola a mitad mientras esté este archivo: lo que se pregunta no depende de lo que tarde.
        sujeta=datos/"sujeta-copias"
        sujeta.touch()
        # Dos a la vez: una sí y la otra no. Mientras tanto, el portal contesta y no se puede tocar otra copia.
        async with abrir() as r:
            res=await asyncio.gather(*(r("POST","copias",cod=None) for _ in range(6)))
            assert sorted(x[0] for x in res)==[202]+[409]*5,res
            assert {x[1].get("error") for x in res}=={None,"Ya hay una tarea de copias en marcha. Espera a que termine."}
            await a_mitad(r)
            t=time.monotonic()
            await r("GET","yo")
            assert time.monotonic()-t<1
            assert (await r("DELETE","copias/"+buena.name,cod=409))["error"]=="Hay una tarea de copias en marcha. Espera a que termine."
            await r("POST",f"copias/{buena.name}/comprobar",cod=409)
            await r("POST",f"copias/{buena.name}/recuperar",{"escritorio":"e"},409)
            await r("POST","copias/parar")
            v=await r.fin()
            assert v["aviso"]["texto"]=="Se ha detenido antes de terminar." and v["ultima"]["ok"] and len(v["copias"])==1
            assert [x.name for x in r.c.iterdir()]==[buena.name]
        # Muerte a mitad de una copia
        proceso=[]
        async with solo_matar(datos,proceso) as url:
            q=Lado(cliente,url,r.galleta,r.c)
            await q("POST","copias",cod=202)
            await a_mitad(q)
            obra,=r.c.glob(".copia-*.a-medias")
            assert obra.stat().st_mode&0o777==0o700 and not (obra/"manifiesto.json").exists()
            assert [x["id"] for x in (await q.ver())["copias"]]==[buena.name]
            proceso[0].kill()
            await proceso[0].wait()
        assert obra.exists()
        sujeta.unlink()
        # Al lado, cosas que se parecen y no son suyas
        ajenas=[r.c/n for n in (".copia-vieja.a-medias",".copia-20200101-000000.a-medias.bak",".otra.a-medias")]
        for x in ajenas:
            x.mkdir()
            (x/"algo").write_bytes(b"x")
        victima=datos.parent/"victima"
        victima.mkdir()
        (victima/"algo").write_bytes(b"x")
        (r.c/".copia-20200101-000001.a-medias").symlink_to(victima)
        async with abrir() as r:
            v=await r.ver()
            assert v["ultima"]=={"cuando":v["ultima"]["cuando"],"ok":False,"texto":"Se cortó al cerrarse el portal.","fallos":1} and not obra.exists()
            assert all((x/"algo").exists() for x in (*ajenas,victima)) and foto(buena)==antes
            d=await r.copia()
            assert not copias.comprobar(d)
            # Muerte a mitad de recuperar
        sujeta.touch()
        async with solo_matar(datos,proceso) as url:
            q=Lado(cliente,url,r.galleta,r.c)
            await q("POST",f"copias/{d.name}/recuperar",{"escritorio":"g"},202)
            await a_mitad(q,MIB)
            proceso[-1].kill()
            await proceso[-1].wait()
        sujeta.unlink()
        async with abrir() as r:
            assert (await r.ver())["trabajo"] is None
        ruta=datos/"portal.db"
        assert filas(ruta,"SELECT volumen,generacion,estado FROM escritorios WHERE id='g'")==[("vdi-g",1,"apagado")]
        async with abrir() as r:
            await r.recuperar(d,"g")
        volumen,=filas(ruta,"SELECT volumen FROM escritorios WHERE id='g'")[0]
        c=datos/"discos-de-prueba"
        assert volumen!="vdi-g" and (c/volumen).read_bytes()==(c/"vdi-g").read_bytes()


@asynccontextmanager
async def solo_matar(datos,proceso):
    from solo_base import arrancar
    x=await arrancar(datos)
    proceso.append(x)
    try:
        yield (await asyncio.wait_for(x.stdout.readline(),PLAZO_ARRANQUE)).decode().strip().removeprefix("Pupitre en ")
    finally:
        if x.returncode is None:
            x.kill()
        await x.wait()


# Carpeta y retención
async def senal(cliente):
    """La señal distingue el disco de verdad de la carpeta vacía que queda al desconectarlo."""
    with tempfile.TemporaryDirectory(dir="/var/tmp") as t:
        c=Path(t)/"nas"
        c.mkdir()
        async with solo(cliente) as (abrir,_):
            async with abrir() as r:
                await r("POST","copias/ajustes",{**BIEN,"carpeta":str(c)})
                marca=c/copias.MARCA
                texto=marca.read_text()
                assert re.search(r"Señal: [0-9a-f]{32}\n",texto) and marca.stat().st_mode&0o777==0o600
                assert not {"senal","red"}&(await r.ver())["ajustes"].keys()
                r.c=c
                d=await r.copia()
                real=c.rename(Path(t)/"desconectado")
                fuera="La carpeta de copias no está conectada."
                for poner in (lambda:None,lambda:c.mkdir(),lambda:marca.write_text("Señal: "+"0"*32),lambda:(marca.unlink(),marca.symlink_to(real/copias.MARCA))):
                    poner()
                    hay=foto(c) if c.exists() else None
                    assert (await r.ver())["mal"].startswith(fuera)
                    assert (await r.copia(False)).startswith(fuera)
                    for metodo,cola in (("DELETE",""),("POST","/comprobar"),("POST","/recuperar")):
                        assert (await r(metodo,f"copias/{d.name}{cola}",{"escritorio":"e"},409))["error"].startswith(fuera)
                    # Cambiar solo la hora no da por buena la carpeta vacía
                    await r("POST","copias/ajustes",{**BIEN,"hora":"04:00","carpeta":str(c)})
                    assert (await r.ver())["mal"].startswith(fuera)
                    assert (foto(c) if c.exists() else None)==hay
                marca.unlink()
                c.rmdir()
                real.rename(c)
                assert [x["id"] for x in (await r.ver())["copias"]]==[d.name]
                await r("POST","copias/ajustes",{**BIEN,"carpeta":str(c),"estrenar":True})
                assert marca.read_text()==texto             # la que ya tiene se respeta


async def retencion(cliente):
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            await r("POST","copias/ajustes",{**BIEN,"conservar":2})
            d=await r.copia()
            m=copias.manifiesto(d)
            def otra(nombre,cuando,**cambios):
                x=Path(shutil.copytree(d,r.c/nombre))
                firmar(x,{**m,"cuando":m["cuando"]-cuando,**cambios})
                return x
            viejas=[otra(f"copia-20210101-00000{n}",1000+n) for n in range(3)]
            quedan=[otra("copia-20210101-000010",2000,prefijo="otro"),otra("copia-20210101-000011",2000),otra("copia-20210101-000012",2000),
                    otra("copia-20210101-000013",2000),otra("copia-20210101-00001",2000),otra("Copia-20210101-000014",2000)]
            (quedan[1]/"vdi-e.zst").unlink()                                    # le falta un disco
            (quedan[2]/"vdi-e.zst").write_bytes(b"corto")
            (quedan[3]/"manifiesto.json").write_bytes(b"{")
            for n in ("fotos","copia-20210101-000020"):                         # con nombre de copia, pero con otra cosa dentro
                (r.c/n).mkdir()
                (r.c/n/"algo").write_bytes(b"ajeno")
                quedan.append(r.c/n)
            (r.c/"copia-20210101-000021").write_bytes(b"un archivo")
            fuera=Path(shutil.copytree(d,datos.parent/"fuera"))
            (r.c/"copia-20210101-000022").symlink_to(fuera)
            quedan+=[r.c/"copia-20210101-000021",r.c/"copia-20210101-000022"]
            suelta=foto(fuera)
            antes={x:foto(x) if x.is_dir() else x.read_bytes() for x in quedan}
            d=envejecer(d,1)
            nueva=await r.copia()
            assert {x.name for x in r.c.iterdir()}=={x.name for x in (nueva,d,*quedan)},sorted(x.name for x in r.c.iterdir())
            assert all((foto(x) if x.is_dir() else x.read_bytes())==y for x,y in antes.items()) and foto(fuera)==suelta
            assert not any(x.exists() for x in viejas)
            # Por el nombre no se borra un enlace ni un archivo
            for x in quedan[-2:]:
                await r("DELETE","copias/"+x.name,cod=404)
            # Si las que quedan están incompletas, se guarda también la última completa
            (datos/"discos-de-prueba"/"vdi-e").unlink()
            await r("POST","copias/ajustes",{**BIEN,"conservar":1})
            nueva=envejecer(nueva,2)
            for n in (3,4):
                x=envejecer(await r.copia(),n)
                assert copias.manifiesto(x)["saltados"][0]["volumen"]=="vdi-e" and nueva.exists() and not d.exists()
            assert not (r.c/"copia-20200101-000003").exists() and (r.c/"copia-20200101-000004").exists()


async def programada(cliente):
    """Con la hora pasada desde la última vez, se hace sola en la primera vuelta, a los 30 segundos. Y lo que está en marcha se salta diciéndolo."""
    ayer=datetime.datetime.now()-datetime.timedelta(minutes=2)
    aj={**BIEN,"activa":True,"hora":ayer.strftime("%H:%M"),"senal":None,"red":None,"desde":time.time()-90000}
    def antes(datos):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.execute("INSERT INTO ajustes(clave,valor) VALUES('copias',?)",(json.dumps(aj),))
            db.execute("UPDATE escritorios SET estado='listo' WHERE id='f'")
            db.commit()
    async with solo(cliente,antes=antes) as (abrir,datos):
        async with abrir() as r:
            assert not (await r.ver())["trabajo"]
            for _ in range(160):
                v=await r.ver()
                if v["ultima"]:
                    break
                await asyncio.sleep(.25)
            x,=(await r.fin())["copias"]
            assert x["quien"]=="El portal" and v["ultima"]["ok"] and v["ultima"]["texto"]=="1 discos sin copiar."
            assert [(s["volumen"],s["nombre"]) for s in x["saltados"]]==[("vdi-f","«f» de Alumno")] and not copias.comprobar(r.c/x["id"])


async def cifradas(cliente):
    """Con clave, nada de lo copiado se puede leer sin ella, y todo lo demás funciona igual."""
    frase="la frase de las copias"
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            for mala in ("corta","x"*201,3,True,["a"*20]):
                await r("POST","copias/ajustes",{**BIEN,"cifrado":mala},400)
            v=await r.ver()
            assert v["cifrado"] is False and "cifrado" not in v["ajustes"] and not (datos/"copias.claves").exists()
            claro=await r.copia()
            await r("POST","copias/ajustes",{**BIEN,"cifrado":frase})
            v=await r.ver()
            assert v["cifrado"] is True and "cifrado" not in v["ajustes"]
            assert (datos/"copias.claves").stat().st_mode&0o777==0o600
            claro=envejecer(claro,1)
            d=await r.copia()
            m=json.loads((d/"manifiesto.json").read_text())
            assert m["formato"]==2 and set(m["cifrado"])=={"id","sal","sello"}
            # Ni se enlaza con la copia sin cifrar de antes ni queda nada legible.
            assert all(x["como"]!="igual" for x in m["discos"])
            for x in d.glob("*.zst"):
                assert x.read_bytes().startswith(b"PUPCIF1\n"),x.name
            try:
                copias.manifiesto(d)
                raise AssertionError("Python no debe dar por buena una copia cifrada")
            except AssertionError:
                raise
            except Exception:
                pass
            lista={x["id"]:x for x in (await r.ver())["copias"]}
            assert lista[d.name]["cifrada"] and not lista[claro.name]["cifrada"]
            # Lo que no cambia se enlaza entre cifradas con la misma clave.
            d=envejecer(d,2)
            otra=await r.copia()
            assert (otra/"vdi-e.zst").stat().st_ino==(d/"vdi-e.zst").stat().st_ino
            await r("POST",f"copias/{otra.name}/comprobar",cod=202)
            assert (await r.fin())["aviso"]["ok"]
            que,texto=await prueba_de(r)
            assert que=="bien",(que,texto)
        # Recuperar un escritorio: desde la cifrada y desde la de antes sin cifrar.
        c=datos/"discos-de-prueba"
        bueno=(c/"vdi-g").read_bytes()
        for de in (otra,claro):
            async with abrir() as r:
                await r.recuperar(de,"g")
            volumen,=filas(datos/"portal.db","SELECT volumen FROM escritorios WHERE id='g'")[0]
            assert (c/volumen).read_bytes()==bueno
        async with abrir() as r:
            # Al cambiar la clave, las de antes se siguen pudiendo recuperar.
            await r("POST","copias/ajustes",{**BIEN,"cifrado":"una frase nueva y distinta"})
            otra=envejecer(otra,3)
            nueva=await r.copia()
            assert json.loads((nueva/"manifiesto.json").read_text())["cifrado"]["id"]!=m["cifrado"]["id"]
            await r.recuperar(otra,"g")
            # Sin la clave no se copia sin cifrar, ni se recupera.
            claves=(datos/"copias.claves").read_bytes()
            (datos/"copias.claves").unlink()
            n=len(list(r.c.glob("copia-*")))
            assert "No se ha copiado nada sin cifrar" in await r.copia(False)
            assert len(list(r.c.glob("copia-*")))==n
            assert "no tiene" in (await r("POST",f"copias/{otra.name}/recuperar",dict(escritorio="g"),409))["error"]
            (datos/"copias.claves").write_bytes(claves)
            # Los ajustes sin «cifrado» no lo quitan; con «false», sí.
            await r("POST","copias/ajustes",BIEN)
            assert (await r.ver())["cifrado"] is True
            await r("POST","copias/ajustes",{**BIEN,"cifrado":False})
            assert (await r.ver())["cifrado"] is False
            otra=envejecer(nueva,4)
            x=await r.copia()
            assert copias.manifiesto(x)["formato"]==1
        # La clave no viaja dentro de ninguna copia.
        with tarfile.open(fileobj=io.BytesIO(dentro(x,copias.manifiesto(x)["datos"]))) as t:
            assert not [n for n in t.getnames() if "claves" in n],t.getnames()


async def prueba_de(r):
    await r("POST","cuidado/comprobar",{"copia":True},202)
    for _ in range(500):
        x=await r("GET","cuidado")
        if x["comprobando"] is None:
            return x["historial"][0]["resultado"],x["historial"][0]["texto"]
        await asyncio.sleep(.02)
    raise AssertionError("No acaba de comprobar la copia")


async def que_sirva(cliente):
    """«Comprobar la última copia» de Cuidado: lee enteros los discos de un escritorio cada vez, el que hace más que no se mira."""
    async with solo(cliente) as (abrir,datos):
        async with abrir() as r:
            prueba=lambda: prueba_de(r)
            c=envejecer(await r.copia(),1)
            antes=foto(datos/"discos-de-prueba")
            for _ in range(2):
                que,texto=await prueba()
                assert que=="bien" and texto.endswith("se leen bien. No se ha encendido."),(que,texto)
            assert foto(datos/"discos-de-prueba")==antes
            # Cortada: el tamaño y la huella ya no cuadran. Se cuenta como mal, no como «luego».
            f=c/"vdi-base.zst"
            f.write_bytes(f.read_bytes()[:-20])
            que,texto=await prueba()
            assert que=="mal" and "no se ha podido recuperar" in texto,(que,texto)
            (c/copias.manifiesto(c)["base"]["archivo"]).write_bytes(b"nada")
            que,texto=await prueba()
            assert que=="mal" and "no se pueden leer sus cuentas" in texto,(que,texto)
        probada=json.loads(filas(datos/"portal.db","SELECT valor FROM ajustes WHERE clave='copia_probada'")[0][0])
        assert len(probada)==len(set(probada))==3,(probada,"cada vez, otro")
        # Sin escritorios en la copia, vale una plantilla.
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("PRAGMA foreign_keys=OFF; DELETE FROM puntos; DELETE FROM escritorios; DELETE FROM ajustes WHERE clave='copia_probada'")
        async with abrir() as r:
            await r.copia()
            que,texto=await prueba_de(r)
            assert que=="bien",(que,texto)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(*(f(cliente) for f in (rutas,ida_y_vuelta,borrado,danos,sin_sitio,cortes,senal,retencion,programada,que_sirva,cifradas)))


if __name__=="__main__":
    asyncio.run(principal())
