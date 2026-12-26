"""Dos bases aisladas que se comparan por HTTP. La de Rust se lee una vez parado."""
from plazo_arranque import PLAZO_ARRANQUE
import random
from contextlib import asynccontextmanager, closing
import asyncio
import base64
import json
import os
import re
from pathlib import Path
import re
import socket
import sqlite3
import sys
import tempfile
import time

for k in list(os.environ):
    if k.startswith(("VDI_", "PUPITRE_")):
        del os.environ[k]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import aiohttp
from aiohttp.test_utils import TestServer
from pruebas.test_portal import Falso
from vdi import servicio, web

# Las tablas que solo tiene Rust: en las comparaciones con Python no cuentan.
PROPIAS = tuple(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\(", (Path(__file__).resolve().parents[1]/"src/bin/pupitre/escritura/propias.sql").read_text("utf-8"))) + ("paradas", "red_cortes", "prevision_disco", "avisos_solos", "laboratorio")   # las crea cada parte: solo/paradas.rs, red_viva.rs, prevision.rs y avisos_solos.rs
# Y los índices y disparadores que crea ese archivo, que no tienen por qué llamarse como una de sus tablas.
SUELTOS = tuple(re.findall(r"^CREATE (?:UNIQUE )?(?:INDEX|TRIGGER) IF NOT EXISTS (\w+)", (Path(__file__).resolve().parents[1]/"src/bin/pupitre/escritura/propias.sql").read_text("utf-8"), re.M))

ROLES = ("admin","gestor","docente","alumno")


# Lo único que puede ir en «arg»: el agente lo apunta en el diario de la máquina. El guion y sus datos llegan por la entrada.
SH_LEE = 'g=$(cat); exec </dev/null; eval "$g"'
SH_CON_PLAZO = "exec timeout -k 2 \"$1\" /bin/sh -c '" + SH_LEE + "'"
PS_ARRANQUE = ("$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;"
               r'$a=ConvertFrom-Json ([Console]::In.ReadToEnd());$g=$a[0];$a=@($a|select -Skip 1);. ([scriptblock]::Create($g+"`nif(-not `$?){exit 1}"))')
PS_ARG = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", base64.b64encode(PS_ARRANQUE.encode("utf-16-le")).decode()]


def tramo_de_puertos():
    """Para las pruebas que hacen de tarjeta de red: su portal reparte puertos desde un trozo al azar y libre.
    Todos empiezan si no en el 20000 y, a la vez, se quitan el puerto unos a otros."""
    while True:
        primero=random.randrange(21000,27900)
        abiertos=[]
        try:
            for p in range(primero,primero+40):
                abiertos.append(socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
                abiertos[-1].bind(("127.0.0.1",p))
            break
        except OSError:
            pass
        finally:
            for s in abiertos:
                s.close()
    os.environ["VDI_PRUEBA_PUERTOS"]=str(primero)


def por_la_entrada(guion, datos):
    return "set --" + "".join(" '" + x.replace("'", "'\\''") + "'" for x in datos) + "\n" + guion


def _sh(input_data):
    """El guion y sus datos de lo que ha llegado por la entrada."""
    texto = base64.b64decode(input_data, validate=True).decode()
    assert texto.startswith("set --"), texto[:40]
    pos, datos = len("set --"), []
    while texto.startswith(" '", pos):
        pos, dato = pos + 2, ""
        while True:
            fin = texto.index("'", pos)
            dato += texto[pos:fin]
            if not texto.startswith("'\\''", fin):
                break
            dato, pos = dato + "'", fin + 4
        datos.append(dato)
        pos = fin + 1
    assert texto[pos] == "\n", texto[pos:pos + 40]
    return texto[pos + 1:], datos


def de_la_entrada(arg, input_data):
    """Con plazo: en los argumentos solo va el arranque y los segundos."""
    assert input_data and len(arg) == 4 and arg[:3] == ["-c", SH_CON_PLAZO, "sh"] and arg[3].isdigit(), arg
    return _sh(input_data)


def sh_de_la_entrada(arg, input_data, nombre="sh"):
    assert input_data and arg == ["-c", SH_LEE, nombre], arg
    return _sh(input_data)


def ps_de_la_entrada(arg, input_data):
    assert input_data and arg == PS_ARG, arg
    guion, *datos = json.loads(base64.b64decode(input_data, validate=True).decode("ascii"))
    return guion, datos


MARCA = 0x50555054
# Con la memoria de verdad, cada portal la lee en un momento y el resultado depende de lo que haya abierto en el equipo
servicio.memoria_libre=lambda: 60000
os.environ["VDI_PRUEBA_MEMORIA"]="60000"

async def arrancar(datos,modo="solo",escucha="127.0.0.1"):
    return await asyncio.create_subprocess_exec(sys.argv[1],env={"VDI_PRUEBA_HISTORIAL_MS":"0",**os.environ,"VDI_PUERTO":"0","VDI_ESCUCHA":escucha,
        "VDI_DATOS":str(datos),"PUPITRE_MODO":modo,"PUPITRE_PUERTO_PYTHON":"0"},
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)

@asynccontextmanager
async def rust(datos,de_golpe=False):
    """Al salir se le pide parar. `de_golpe` lo mata sin avisar: lo que esté a medias se queda a medias."""
    proceso=await arrancar(datos)
    try:
        linea=(await asyncio.wait_for(proceso.stdout.readline(),PLAZO_ARRANQUE)).decode().strip()
        if not linea.startswith("Pupitre en http://127.0.0.1:"):
            raise AssertionError((linea,await proceso.stderr.read()))
        yield linea.removeprefix("Pupitre en ")
    finally:
        if proceso.returncode is None:
            proceso.kill() if de_golpe else proceso.terminate()
        await proceso.wait()

def otro_puerto(db):
    """El conmutador de Python sigue con el suyo. En una instalación de verdad no están los dos a la vez."""
    ya=db.execute("SELECT valor FROM ajustes WHERE clave='conmutador'").fetchone()
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        try:
            s.bind(("127.0.0.1",json.loads(ya[0]) if ya else 0))
        except OSError:
            s.bind(("127.0.0.1",0))
            with db:
                db.execute("UPDATE ajustes SET valor=? WHERE clave='conmutador'",(str(s.getsockname()[1]),))

@asynccontextmanager
async def portales(preparar=None,motor=None):
    with tempfile.TemporaryDirectory() as t:
        app=web.montar(Path(t)/"python",motor or Falso())
        a=app[web.PORTAL].a
        a.servicio=app[web.PORTAL].s
        srv=TestServer(app,host="127.0.0.1")
        try:
            await srv.start_server()
            sesiones={}
            for rol in ROLES:
                i=a.crear_persona(rol,rol.title(),"A",rol,cifrada="externa$$")[0]
                sesiones[rol]=a.abrir_sesion(i)
            datos=Path(t)/"rust"
            datos.mkdir()
            if preparar:
                preparar(a)
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                a.db.backup(db)
                db.execute(f"PRAGMA application_id={MARCA}")
                otro_puerto(db)
            yield a,str(srv.make_url("/")).rstrip("/"),datos,sesiones
        finally:
            await srv.close()
            a.db.close()

def retener(a,despliegue):
    """Con alguien dentro de un examen no se termina de eliminar mientras se prueba."""
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue) VALUES('enexamen','X',1,'sin-plantilla','enexamen','vdi-enexamen',1024,1,'aislada','apagado',1,?)",despliegue)
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('retiene','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)")
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('retiene','enexamen',1,'E',?,'dentro')",time.time()+9*86400)

async def igual(cliente,original,base,sesiones,rol,metodo,ruta,datos=None,estado=None,sin=None):
    """«sin» quita de lo que dice Rust lo que Python no tiene."""
    async def pedir(url):
        h={"Origin":url}
        if rol:
            h["Cookie"]="vdi_sesion="+sesiones[rol]
        async with cliente.request(metodo,url+"/api/"+ruta,headers=h,json=datos) as r:
            cab={k:r.headers.getall(k,[]) for k in (*web.CABECERAS,"Content-Type","Cache-Control","Set-Cookie","Location")}
            return r.status,cab,await r.json()
    py=await pedir(original)
    rs=await pedir(base)
    if sin:
        rs=(*rs[:2],sin(rs[2]))
    assert py==rs and py[0]<500,(ruta,rol,py,rs)
    if estado:
        assert py[0]==estado,(ruta,rol,py)
    return py[2]

def registro(db):
    return [tuple(f) for f in db.execute("SELECT quien,que,persona,rol,categoria,llave FROM registro ORDER BY rowid")]
