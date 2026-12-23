"""Seguridad de los datos: la misma base abierta por Python y por Rust, versiones, cortes a mitad y lo que cada uno retoma al volver.
Bases desechables y motor simulado. Los hallazgos sin arreglar están marcados como omitidos en auditoria_datos.rs."""
import asyncio
from contextlib import asynccontextmanager, closing
import gc
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

import aiohttp
from mudanzas import escritorio, lleno, poner
from papelera import preparar
from solo_base import MARCA, Falso, arrancar, otro_puerto, rust, web
from aiohttp.test_utils import TestServer
from vdi.almacen import Almacen, NoArranca

RAIZ=Path(__file__).resolve().parents[2]
LEJOS=4102444800
# Cambian solas: la carga del equipo y el puerto del conmutador, que aquí es de cada uno
SUYO="SELECT * FROM ajustes WHERE clave<>'conmutador'"


class Motor(Falso):
    """Tiene todos los discos que nombra la base."""
    def __init__(self,a,vivos=()):
        super().__init__()
        for (v,) in a.db.execute("SELECT volumen FROM escritorios UNION SELECT volumen FROM plantillas UNION SELECT volumen FROM puntos UNION SELECT volumen FROM medios UNION SELECT volumen FROM sobrantes"):
            if v not in self.discos:
                self.nuevo(v)
        self.vivos|=set(vivos)


def base(carpeta,sembrar=preparar):
    """Una base como la que deja Python al cerrarse, con cuatro cuentas y lo que se siembre."""
    try:
        return sembrada(carpeta,sembrar)
    finally:
        gc.collect()        # suelta .en-uso, que si no queda cogido por este proceso


def sembrada(carpeta,sembrar):
    a=web.montar(carpeta,Falso())[web.PORTAL].a
    try:
        for rol in ("admin","gestor","docente","alumno"):
            a.crear_persona(rol,rol.title(),"A",rol,cifrada="externa$$")
        sembrar(a)
        sesion=a.abrir_sesion(1)
        a.db.execute(f"PRAGMA application_id={MARCA}")
        assert not a.db.execute("PRAGMA foreign_key_check").fetchall(),a.db.execute("PRAGMA foreign_key_check").fetchall()
        return sesion
    finally:
        a.db.close()


def copiar(de,a):
    a.mkdir()
    with closing(sqlite3.connect(de/"portal.db")) as x,closing(sqlite3.connect(a/"portal.db")) as y:
        x.backup(y)
        otro_puerto(y)
    return a


@asynccontextmanager
async def python(datos,vivos=()):
    app=web.montar(datos,Falso())
    p=app[web.PORTAL]
    p.s.m.__dict__.update(Motor(p.a,vivos).__dict__)
    srv=TestServer(app,host="127.0.0.1")
    try:
        await srv.start_server()
        yield p
    finally:
        await srv.close()
        p.a.db.close()


def volcar(datos,desde=0):
    """Todas las tablas. Las horas de esta prueba se quedan en «ahora»."""
    ahora=time.time()
    def limpio(v):
        return "ahora" if isinstance(v,(int,float)) and ahora-900<v<ahora+900 else v
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",) and not db.execute("PRAGMA foreign_key_check").fetchall()
        db.row_factory=lambda c,f:{x[0]:limpio(v) for x,v in zip(c.description,f)}
        tablas=[f["name"] for f in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t:sorted(db.execute(SUYO if t=="ajustes" else f"SELECT * FROM {t}").fetchall(),key=repr) for t in tablas if t!="muestras"}


def distinto(a,b):
    return {t:([f for f in a[t] if f not in b[t]],[f for f in b[t] if f not in a[t]]) for t in a if a[t]!=b[t]}


def esquema(datos):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY 1,2").fetchall(),db.execute("PRAGMA user_version").fetchone()


@asynccontextmanager
async def rust_que_muere(datos,modo=signal.SIGKILL):
    """El portal de Rust, que acaba sin poder cerrar nada."""
    p=await arrancar(datos)
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),15)).decode().strip()
        assert linea.startswith("Pupitre en "),(linea,await p.stderr.read())
        yield linea.removeprefix("Pupitre en ")
    finally:
        if p.returncode is None:
            p.send_signal(modo)
        await p.wait()
        if fallo:=(await p.stderr.read()).decode().strip():
            print("Rust dice:",fallo[-1500:])


def medias(a):
    """Lo que deja un portal que muere con todo a medias."""
    preparar(a)
    a.hacer("DELETE FROM escritorios")
    viejo=time.time()-7200
    for i,estado,k in (("crea","creando",{}),("resta","restaurando",dict(tocado=5.0)),("resto","restaurando",dict(tocado=5.0)),("borra","borrando",dict(disco2="vdi-borra-2",nvram="vdi-borra-v",tpm=1)),
                       ("guarda","guardando",{}),("copia","copiando",{}),("tira","desechando",{}),("lote","apagado",{}),("huerfano","apagado",{}),("uso","apagado",{}),("marcha","listo",{}),
                       ("turno","copiando",{}),("tres","apagado",{}),("examen","listo",{}),("ido","listo",{})):
        escritorio(a,i,4,estado=estado,creado=9.0,so="linux",**k)
    poner(a,"puntos",id="p1",escritorio="borra",volumen="vdi-borra-p1",tipo="mano",creado=9.0)
    a.hacer("INSERT INTO sobrantes VALUES('vdi-resto-g2.qcow2')")
    a.hacer("INSERT INTO sobrantes VALUES('vdi-suelto')")
    poner(a,"plantillas",id="media",volumen="vdi-media",estado="guardando",creado=9.0)
    poner(a,"plantillas",id="tirada",volumen="vdi-tirada",estado="papelera",creado=9.0,dueno=2)
    a.hacer("UPDATE escritorios SET plantilla='tirada' WHERE id='lote'")
    poner(a,"papelera",tipo="plantilla",objeto="tirada",dueno=2,quien=2,cuando=9.0,caduca=LEJOS)
    for i,lote in (("tira",""),("lote","tirada"),("huerfano","")):
        poner(a,"papelera",tipo="escritorio",objeto=i,dueno=4,quien=4,cuando=9.0,caduca=LEJOS,lote=lote)
    # Horas de uso: el portal cayó hace una hora y el último latido es de entonces
    for i in ("uso","marcha","ido"):
        poner(a,"usos",escritorio=i,titulo=i,persona=4,usuario="alumno",nombre="Alumno",rol="alumno",grupo="A",categoria="general",ram=1024,cpu=1,desde=viejo,hasta=viejo+3600)
    for i,e in (("baja","bajando"),("fuera","borrando"),("ok","listo")):
        poner(a,"medios",id=i,nombre=i,volumen="vdi-"+i,estado=e,tipo="cd",creado=9.0,tocado=9.0)
    poner(a,"tareas",id="ta",autor=3,recoge=1,creado=9.0,estado="repartida")
    poner(a,"tarea_para",tarea="ta",escritorio="crea",persona=4,reparto="copiando")
    poner(a,"tarea_para",tarea="ta",escritorio="marcha",persona=4,reparto="hecho",entrega="copiando")
    poner(a,"despliegues",id="d",dueno=3,categoria="general",creado=9.0)
    poner(a,"despliegue_piezas",id="pd",despliegue="d",plantilla="base",creado=9.0)
    poner(a,"practica_repartos",id="pr",autor=3,despliegue="d",pieza="pd",practica=None,criterios="[]",creado=9.0)
    poner(a,"practica_alumnos",reparto="pr",persona=4,escritorio="marcha",estado="corrigiendo")
    poner(a,"maquinas_pedidas",id="q",autor=3,creado=9.0)
    poner(a,"maquinas_turno",pedida="q",persona=4,escritorio="tres",intentos=3,solicitada=9.0,por="alumno")
    poner(a,"examenes",id="x",autor=3,estado="marcha",permite="{}",al_acabar="{}",empieza=viejo,minutos=600,grabar=1,creado=9.0,tipo="grupo",valor="general/A")
    poner(a,"examen_puestos",examen="x",escritorio="examen",persona=4,fase="dentro",fin=LEJOS,entro=viejo,visto=viejo)
    poner(a,"examen_videos",examen="x",escritorio="examen",persona=4,archivo="no-esta.mp4",desde=viejo,hasta=viejo,fps=2.0,cerrado=0)


async def retomar(t):
    """Los dos al volver, con el mismo corte, sin nada en marcha. Rust pasa por libvirt con su controlador de pruebas."""
    os.environ.update(PUPITRE_LIBVIRT="test:///default",VDI_PRUEBA_PRISA="1")
    base(t/"o",lambda a:None)
    async with python(t/"o"):       # ya arrancó alguna vez: tiene lo que Python siembra al abrir
        await asyncio.sleep(.5)
    gc.collect()
    a=Almacen(str(t/"o"/"portal.db"))
    medias(a)
    a.db.close()
    py,rs=copiar(t/"o",t/"py"),copiar(t/"o",t/"rs")
    async with python(py):
        async with rust_que_muere(rs):
            await asyncio.sleep(float(os.environ.get("ESPERA","12")))
    return volcar(py),volcar(rs)


def mostrar(titulo,d):
    print("#####",titulo)
    for k,v in d.items():
        print("==",k,*("  PY "+str(f) for f in v[0]),*("  RS "+str(f) for f in v[1]),sep="\n")


def todo(a):
    """Al menos una fila en cada tabla."""
    preparar(a)
    lleno(a)
    a.hacer("UPDATE tarjetas SET mac=printf('52:54:00:00:00:%02x',rowid) WHERE length(mac)<>17")
    a.abrir_sesion(2)
    for t in vacias(a):
        rellenar(a,t)
    assert not vacias(a),vacias(a)


# Columnas con CHECK
VALORES=dict(avisos=dict(donde="portal"),inscripciones=dict(rol="alumno"),comprobaciones=dict(resultado="bien"),despliegue_para=dict(con="sin"),
             redes=dict(clase="grupo"),reservas=dict(ambito="grupo"))


def vacias(a):
    return [f["name"] for f in a.todos("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'") if not a.uno(f"SELECT 1 FROM {f['name']}")]


def rellenar(a,t):
    """Una fila con lo obligatorio, apuntando a filas que ya existen."""
    ajena={}
    for f in a.todos(f"SELECT * FROM pragma_foreign_key_list('{t}')"):
        fila=a.uno(f"SELECT {f['to'] or 'rowid'} v FROM {f['table']}")
        assert fila,(t,f["table"])
        ajena[f["from"]]=fila["v"]
    k=dict(VALORES.get(t,{}))
    for c in a.todos(f"SELECT * FROM pragma_table_info('{t}')"):
        if c["name"] in k:
            continue
        if c["name"] in ajena:
            k[c["name"]]=ajena[c["name"]]
        elif c["pk"] or c["notnull"] and c["dflt_value"] is None:
            k[c["name"]]="x" if c["type"]=="TEXT" else 1
    a.hacer(f"INSERT INTO {t}({','.join(k)}) VALUES({','.join('?'*len(k))})",*k.values())


async def ida_y_vuelta(t):
    base(t/"o",todo)
    py,rs=copiar(t/"o",t/"py"),copiar(t/"o",t/"rs")
    assert esquema(py)==esquema(rs)==esquema(t/"o")
    antes=volcar(rs)
    async with rust_que_muere(rs):
        await asyncio.sleep(1)
    d=distinto(antes,volcar(rs))
    mostrar("Rust al abrir",d)
    assert set(d)<={"sesiones","plazos","ajustes","bienvenidas"} and not d.get("ajustes",([],[]))[0] and not d.get("bienvenidas",([],[]))[0],d
    assert [f["huella"] for f in antes["sesiones"]]==[f["huella"] for f in volcar(rs)["sesiones"]]
    assert esquema(rs)==esquema(t/"o")
    for x in (py,rs):
        async with python(x):
            await asyncio.sleep(1)
    a,b=volcar(py),volcar(rs)
    d=distinto(a,b)
    mostrar("Python sobre las dos",d)
    # Solo las horas que cada uno pone al abrir
    assert set(d)<={"sesiones","ajustes"},d
    assert [(f["huella"],f["persona"]) for f in a["sesiones"]]==[(f["huella"],f["persona"]) for f in b["sesiones"]]
    assert {f["clave"] for x in d.get("ajustes",()) for f in x}<={"bienvenida_desde"},d
    assert esquema(rs)==esquema(py)==esquema(t/"o")


def con(datos,sql):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        db.executescript(sql)


async def rechaza(datos,causa):
    p=await arrancar(datos)
    try:
        salida,fallo=await asyncio.wait_for(p.communicate(),8)
        assert p.returncode and not salida and causa in fallo.decode(),(salida,fallo)
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()


async def versiones(t):
    base(t/"o")
    for n in (0,1,2,3,4,6,99):
        d=copiar(t/"o",t/str(n))
        con(d,f"PRAGMA user_version={n}")
        antes=(d/"portal.db").read_bytes()
        await rechaza(d,"esquema")
        assert (d/"portal.db").read_bytes()==antes,n
        if n>5:
            try:
                web.montar(d,Falso())
                raise AssertionError(n)
            except NoArranca as e:
                assert "más nueva" in str(e)
            assert (d/"portal.db").read_bytes()==antes,n
    d=copiar(t/"o",t/"nueva")
    con(d,"PRAGMA journal_mode=DELETE")
    await rechaza(d,"WAL")
    (t/"sin").mkdir()
    await rechaza(t/"sin","portal.db")
    assert not (t/"sin"/"portal.db").exists()


def rescatar(datos):
    return subprocess.run([sys.executable,"-B","-m","vdi.rescate","admin"],cwd=RAIZ,env={**os.environ,"VDI_DATOS":str(datos)},capture_output=True,text=True)


async def a_medias(t):
    """Base de la versión 4 en la que solo ha entrado vdi.rescate: el número ya es 5, pero faltan las columnas de las partes.
    Rust tendría que negarse a abrirla o dejar entrar."""
    base(t/"o")
    con(t/"o","ALTER TABLE plazos DROP COLUMN abierta; ALTER TABLE claves_api DROP COLUMN permiso; PRAGMA user_version=4")
    await rechaza(t/"o","esquema")
    r=rescatar(t/"o")
    assert not r.returncode,r
    clave=r.stdout.split(": ")[1].strip()
    assert esquema(t/"o")[1]==(5,)
    p=await arrancar(t/"o")
    try:
        linea=(await asyncio.wait_for(p.stdout.readline(),15)).decode().strip()
        if linea.startswith("Pupitre en "):
            url=linea.removeprefix("Pupitre en ")
            async with aiohttp.ClientSession() as c,c.post(url+"/api/entrar",json=dict(usuario="admin",clave=clave),headers={"Origin":url}) as r:
                assert r.status==200,("Rust abre y no deja entrar",r.status,await r.text())
    finally:
        if p.returncode is None:
            p.kill()
        await p.wait()


async def rescate_parado(t):
    """Con el portal matado, y con el de Python en marcha, la contraseña de rescate sale."""
    base(t/"o")
    async with rust_que_muere(t/"o"):
        pass
    r=rescatar(t/"o")
    assert not r.returncode,r
    async with python(copiar(t/"o",t/"py")):
        r=await asyncio.to_thread(rescatar,t/"py")
    assert not r.returncode,r


async def rescate_vivo(t):
    base(t/"o")
    async with rust_que_muere(t/"o"):
        r=rescatar(t/"o")
    assert not r.returncode,("con Rust en marcha no hay rescate",r.stderr[-300:])


async def rust_muere_escribiendo(t):
    ficha=base(t/"o")
    hechas,vivo=[],True
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        async with rust_que_muere(t/"o") as url:
            async def altas(n):
                k=0
                while vivo:
                    k+=1
                    try:
                        async with c.post(url+"/api/categorias",json=dict(nombre=f"Cat {n} {k}"),headers={"Origin":url,"Cookie":"vdi_sesion="+ficha}) as r:
                            assert r.status<300,(r.status,await r.text())
                            hechas.append(f"Cat {n} {k}")
                    except aiohttp.ClientError:
                        return
            ts=[asyncio.create_task(altas(n)) for n in range(6)]
            await asyncio.sleep(1.5)
            for x in ts:
                if x.done():
                    x.result()
        vivo=False
        await asyncio.gather(*ts)
    print("confirmadas",len(hechas),"diario",(t/"o"/"portal.db-wal").stat().st_size)
    async with python(t/"o") as p:
        hay={f["nombre"] for f in p.a.todos("SELECT nombre FROM categorias")}
        n=p.a.uno("SELECT count(*) n FROM registro WHERE que LIKE '%Cat %'")["n"]
    assert len(hechas)>20 and set(hechas)<=hay,(len(hechas),set(hechas)-hay)
    print("hay",len([x for x in hay if x.startswith("Cat ")]),"registro",n)
    volcar(t/"o")
    async with rust_que_muere(t/"o"):
        pass


def escritor(datos):
    a=web.montar(datos,Falso())[web.PORTAL].a
    for n in range(10**6):
        a.a_la_vez(("INSERT INTO categorias VALUES(?,?,'')",f"c{n}",f"Cat {n}"),("INSERT INTO registro(cuando,quien,que) VALUES(1,'x',?)",f"Cat {n}"))
        print(n,flush=True)


async def python_muere_escribiendo(t):
    ficha=base(t/"o")
    p=await asyncio.create_subprocess_exec(sys.executable,"-B",__file__,sys.argv[1],"escritor",str(t/"o"),stdout=asyncio.subprocess.PIPE)
    ultimo=-1
    while ultimo<200:
        ultimo=int(await p.stdout.readline())
    p.kill()
    ultimo=max([ultimo,*map(int,(await p.stdout.read()).decode().rpartition("\n")[0].split())])
    await p.wait()
    assert (t/"o"/"portal.db-wal").stat().st_size
    async with rust_que_muere(t/"o") as url,aiohttp.ClientSession() as c:
        async with c.get(url+"/api/categorias",headers={"Cookie":"vdi_sesion="+ficha}) as r:
            print(r.status,len(await r.json()) if r.status==200 else await r.text())
    with closing(sqlite3.connect(t/"o"/"portal.db")) as db:
        n,m=(db.execute(q).fetchone()[0] for q in ("SELECT count(*) FROM categorias WHERE nombre LIKE 'Cat %'","SELECT count(*) FROM registro WHERE que LIKE 'Cat %'"))
    print(ultimo,n,m)
    assert n==m>=ultimo+1


# Lo que hoy no retoma igual tiene su caso aparte
APARTE={"usos","practica_alumnos","maquinas_turno","examen_puestos","examen_videos","examen_marcas","problemas"}


async def retomar_resto(t):
    """Escritorios, plantillas, discos, puntos, medios, tareas, papelera y sobrantes quedan igual con los dos."""
    py,rs=await retomar(t)
    for d in (py,rs):
        for f in d["puntos"]:
            f.pop("id")
        for f in d["medios"]:
            f.pop("tocado")
        d["ajustes"]=[f for f in d["ajustes"] if f["clave"] not in ("bienvenida_desde","comprobacion")]
        for k in d:
            d[k].sort(key=repr)
    d=distinto({k:v for k,v in py.items() if k not in APARTE},rs)
    mostrar("retomar",d)
    assert not d,d


async def retomar_usos(t):
    """Lo que estuvo caído el portal no cuenta como uso: las horas acaban en el último latido."""
    py,rs=await retomar(t)
    def horas(d):
        return sorted((f["escritorio"],f["abierto"],round(f["hasta"]-f["desde"]) if f["hasta"]!="ahora" else "hasta ahora") for f in d["usos"] if f["escritorio"] in ("uso","marcha","ido"))
    assert horas(py)==horas(rs),(horas(py),horas(rs))


async def retomar_examen(t):
    """La salida de quien estaba dentro, la marca del reinicio y la grabación sin archivo."""
    py,rs=await retomar(t)
    def lo(d):
        return ([f["salio"] is not None for f in d["examen_puestos"] if f["escritorio"]=="examen"],
                any(f["tipo"]=="portal" for f in d["examen_marcas"]),[f["cerrado"] for f in d["examen_videos"]])
    assert lo(py)==lo(rs),(lo(py),lo(rs))


async def retomar_entregas(t):
    """Una corrección y una entrega de máquina cortadas no se quedan esperando sin decir nada."""
    py,rs=await retomar(t)
    def lo(d):
        return [f["estado"]=="corrigiendo" for f in d["practica_alumnos"]],[f["aviso"] for f in d["maquinas_turno"]]
    assert lo(py)==lo(rs),(lo(py),lo(rs))


async def main():
    with tempfile.TemporaryDirectory() as t:
        await globals()[sys.argv[2]](Path(t))

if __name__=="__main__" and sys.argv[2]=="escritor":
    escritor(Path(sys.argv[3]))
elif __name__=="__main__":
    asyncio.run(main())
