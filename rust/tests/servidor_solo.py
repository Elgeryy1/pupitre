"""Estado del servidor, su historial y la limpieza de redes sin dueño. Frente a Python, con las dos partes en el mismo equipo."""
import asyncio
from contextlib import closing
import os
import re
import shutil
import sqlite3
import subprocess
import time
from types import SimpleNamespace

import aiohttp
import libvirt
from papelera import preparar
from solo_base import Falso, igual, portales, rust

GIB=2**30
VIVOS=("f","g","s")


class Motor(Falso):
    """Un libvirt de mentira con las máquinas encendidas y sin ninguna ajena. El disco es el del equipo, como en Rust."""
    def __init__(self):
        super().__init__()
        self.vivos=set(VIVOS)
        self.c=SimpleNamespace(getLibVersion=lambda: 11000000,getVersion=lambda: 10001000,
            getAllDomainStats=lambda *_: [(SimpleNamespace(UUIDString=lambda u=u: u,name=lambda u=u: "vdi-"+u),{"cpu.time":0,"balloon.rss":0}) for u in VIVOS])

    def espacio(self):
        c="/var/lib/libvirt/images/vdi"
        while not os.path.exists(c):
            c=os.path.dirname(c)
        d=os.statvfs(c)
        return {"total":d.f_frsize*d.f_blocks,"libre":d.f_frsize*d.f_bavail}


def muestra(a,t,cpu=20.5,ram=5000,total=16000,encendidos=1,temp=50.25):
    a.hacer("INSERT OR REPLACE INTO muestras VALUES(?,?,?,?,?,?,?)",int(t),cpu,ram,total,encendidos,temp,10**11)


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET estado='listo' WHERE id IN('f','g')")
    # Se está guardando: ocupa memoria mientras su máquina siga encendida.
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('s','S',6,6,'base','s','vdi-s',2048,2,'aislada','guardando',0)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('z','Z',6,6,'base','z','vdi-z',4096,2,'aislada','error',0)")


def historial(a):
    inicio(a)
    t=time.time()
    for n in range(3,1430,7):
        if not 400<n<700:       # el servidor estuvo apagado
            muestra(a,t-60*n,(n*37%1000)/10+1/3,3000+n*13%9000,16000 if n%2 else 15999,n%5,None if n%4==0 else 40+n%50/8)


async def http(cliente):
    async with portales(historial,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for rol,s in (("alumno",403),("docente",403),("gestor",403),(None,401)):
                await igual(cliente,original,base,sesiones,rol,"GET","servidor",None,s)
            async def leer(url,metodo="GET"):
                async with cliente.request(metodo,url+"/api/servidor",headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    assert r.status==200,await r.text()
                    assert r.headers["Content-Type"].startswith("application/json") and r.headers["Cache-Control"]=="no-store",r.headers
                    return await r.json() if metodo=="GET" else await r.read()
            assert await leer(base,"HEAD")==b""
            # El tramo de cinco minutos más antiguo puede quedarse a medias entre una lectura y la otra.
            for _ in range(5):
                py,rs=await asyncio.gather(leer(original),leer(base))
                if py["historia"]==rs["historia"]:
                    break
            assert py["historia"]==rs["historia"] and len(rs["historia"])>150
            assert set(rs["historia"][0])=={"t","cpu","ram","encendidos","temp"}
            assert None in [x["temp"] for x in rs["historia"]]
            assert py.keys()==rs.keys(),py.keys()^rs.keys()
            for k in ("nombre","procesador","hilos","sistema","nucleo","grafica","ram_total","ram_escritorios","ram_max","ajenas"):
                assert py[k]==rs[k] and type(py[k]) is type(rs[k]),(k,py[k],rs[k])
            assert rs["ram_escritorios"]==4096 and rs["ram_max"]==16384
            # Las versiones son las instaladas en el equipo, sin abrir el hipervisor.
            n=libvirt.getVersion()
            assert rs["libvirt"]==f"{n//1000000}.{n//1000%1000}.{n%1000}",rs["libvirt"]
            programa=shutil.which("qemu-system-x86_64")
            qemu=re.search(r"version (\d+\.\d+\.\d+)",subprocess.run([programa,"--version"],capture_output=True,text=True).stdout)[1] if programa else "–"
            assert rs["qemu"]==qemu,(rs["qemu"],qemu)
            # El uso de cada máquina solo lo sabe el hipervisor: va vacío.
            vacio=lambda l: sorted(({**m,"real":None,"cpu":None} for m in l),key=lambda m: m["id"])
            assert rs["maquinas"]==vacio(py["maquinas"]) and [m["id"] for m in rs["maquinas"]]==list(VIVOS),(py["maquinas"],rs["maquinas"])
            assert py["disco"]["total"]==rs["disco"]["total"] and abs(py["disco"]["libre"]-rs["disco"]["libre"])<20*GIB
            assert abs(py["encendido_desde"]-rs["encendido_desde"])<5
            assert abs(py["ram"]-rs["ram"])<8000 and abs(py["intercambio"]-rs["intercambio"])<8000
            assert (py["temp"] is None)==(rs["temp"] is None) and (rs["temp"] is None or 0<rs["temp"]<130)
            assert 0<=rs["cpu"]<=100 and rs["carga"]>=0


async def avisos(cliente):
    """El del procesador sale de las muestras y el de la memoria, de los escritorios. Los demás umbrales se prueban en Rust."""
    def lleno(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET ram=12000 WHERE id='f'")
        for n in range(6):
            muestra(a,time.time()-30-60*n,95)
    async with portales(lleno,Motor()) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def leer(url):
                async with cliente.get(url+"/api/servidor",headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                    return (await r.json())["avisos"]
            py,rs=await leer(original),await leer(base)
            procesador=["ojo","El procesador lleva 10 minutos por encima del 85 %."]
            assert procesador in py and procesador in rs,(py,rs)
            # Depende de la memoria libre del equipo: sale una de las dos.
            assert len([x for x in rs if "memoria" in x[1] and ("casi llena" in x[1] or "libre" in x[1])])==1,rs


async def periodico(cliente):
    """Una muestra al poco de arrancar. Se van las de hace más de 25 horas, las futuras y las redes sin dueño con lo suyo."""
    def viejo(a):
        inicio(a)
        t=time.time()
        for d in (-26*3600,-25*3600-5,-24*3600,-60,3600,90*86400):
            muestra(a,t+d)
        for i,clase,dueno in ((1,"grupo",99),(2,"personal",98),(3,"grupo",3),(4,"personal",4)):
            a.hacer("INSERT INTO redes(id,nombre,clase,dueno,categoria,rango,creado) VALUES(?,?,?,?,'general',?,0)",i,f"R{i}",clase,dueno,f"10.100.{i+1}.0/24")
            a.hacer("INSERT INTO compartido VALUES('red',?,'grupo','general/A')",str(i))
            a.hacer("INSERT INTO tarjetas(red,escritorio,numero,orden) VALUES(?,'e',?,1)",i,10+i)
            a.hacer("INSERT INTO enchufes(red,escritorio,puerto,mac) VALUES(?,'e',?,'')",i,1000+i)
        a.hacer("INSERT INTO compartido VALUES('recurso','1','todos','')")      # mismo número, otro tipo
    async with portales(viejo,Motor()) as (a,original,datos,sesiones):
        antes=[f[0] for f in a.db.execute("SELECT cuando FROM muestras ORDER BY 1")]
        desde=int(time.time())
        async with rust(datos) as base:
            # Borrar una categoría adelanta la revisión que limpia las redes.
            async with cliente.post(base+"/api/categorias/otra/borrar",json=dict(confirma="Otra"),headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                assert r.status in (200,202),await r.text()
            await asyncio.sleep(13)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            l=db.execute("SELECT * FROM muestras ORDER BY 1").fetchall()
            assert [x[0] for x in l[:-1]]==antes[2:4],(antes,l)
            cuando,cpu,ram,total,encendidos,temp,disco=l[-1]
            # «f» sigue en marcha y «s», interrumpido mientras se guardaba, vuelve a estar listo al arrancar.
            assert desde+5<=cuando<=time.time() and 0<=cpu<=100 and 0<ram<total and encendidos==2 and disco>0,l[-1]
            assert not (temp is None)^(a.uno("SELECT temp FROM muestras WHERE cuando=(SELECT MAX(cuando) FROM muestras)")["temp"] is None)
            # Python limpia a los cinco segundos: las mismas tablas.
            for sql in ("SELECT id,dueno FROM redes ORDER BY id","SELECT red,escritorio,numero FROM tarjetas ORDER BY red","SELECT red,escritorio FROM enchufes ORDER BY red",
                        "SELECT * FROM compartido WHERE tipo IN('red','recurso') ORDER BY 1,2"):
                assert db.execute(sql).fetchall()==[tuple(f) for f in a.db.execute(sql)],sql
            assert [x[0] for x in db.execute("SELECT id FROM redes ORDER BY id")]==[3,4]
            assert len(a.todos("SELECT 1 FROM muestras"))==3


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await http(cliente)
        await asyncio.gather(avisos(cliente),periodico(cliente))


asyncio.run(principal())
