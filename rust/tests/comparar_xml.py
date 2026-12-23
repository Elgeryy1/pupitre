"""Mismo árbol y mismo orden de dispositivos. Nunca se llama a crear ni a arrancar."""
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace as Caja
from xml.etree import ElementTree as ET

for k in list(os.environ):
    if k.startswith("VDI_"):
        del os.environ[k]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vdi import hardware, limites, motor, redes
from vdi.partes import entradas, examen, recursos, visores, windows

def referencia(e):
    m = {**e, "solo_ver": True, "windows": ""}
    nombre = f"{os.environ.get('VDI_PREFIJO', 'vdi')}-{e['id']}-g{e['generacion']}"
    raiz = ET.fromstring(motor.xml_dominio(m, nombre, e["disco"], e.get("base")))
    hardware.vestir(m, raiz, e.get("disco2"), e["medios"], e.get("nvram"), e.get("codigo"))
    v = Caja(general=lambda:e, propio=lambda _:e, permitidos=lambda *_:[k for k in ("programa","rdp") if e[k]])
    visores.Modulo.dominio(v, m, raiz)
    a = Caja(cerrojo=threading.Lock(), ajuste=lambda _:e["conmutador"], todos=lambda *_:[dict(x,nombre="Red",clase="grupo",dhcp=0) for x in e["tarjetas"]],
             uno=lambda *_:e.get("grafica"))
    red = redes.Redes(a)
    lim = Caja(dominio=lambda x,r:limites.Limites.dominio(Caja(de=lambda _:{**limites.FABRICA, **e["limites"]}),x,r))
    recursos.tarjeta_grafica = lambda:e.get("grafica")
    recursos.Modulo.dominio(Caja(a=a, redes=red, limites=lim), m, raiz)
    dentro = {e["id"]:dict(fase="dentro",permite=dict(red=e["examen"]))}
    examen.Modulo.dominio(Caja(dentro=dentro), m, raiz)
    entradas.Modulo.dominio(Caja(general=lambda:dict(ssh=e["entradas"],web=False)), m, raiz)
    cd = dict(volumen=e["preparar"]) if e.get("preparar") else None
    windows.Modulo.dominio(Caja(_con_cd=lambda _:cd,m=Caja(ruta_disco=lambda x:x)), m, raiz)
    return raiz

def comparar(x,y):
    assert (x.tag, x.attrib, (x.text or "").strip(), len(x)) == (y.tag, y.attrib, (y.text or "").strip(), len(y)), (
        ET.tostring(x,encoding="unicode")[:800], ET.tostring(y,encoding="unicode")[:800])
    for a,b in zip(x,y):
        comparar(a,b)

def caso(i):
    iso = ("iso","/d/a&b.iso")
    fd = ("disquete","/d/disquete")
    return dict(id="a",generacion=2,nombre="Máquina <A> & Ñ",uuid="abcdef00-0000-4000-8000-000000000001",
        ram=4096,cpu=4,disco="/d/d&1",base="/d/base" if i%2 else None,
        disco2="/d/d2" if i%3 else None,nvram="/d/vars",codigo="/d/logo.fd" if i%2 else None,
        medios=[[],[iso],[fd],[iso,fd,fd,iso],[iso]*4][i%5],programa=bool(i%2),usb=bool(i%3),
        sonido=bool(i%5),pantallas=i%4+1,rdp=bool(i%7),entradas=bool(i%11),conmutador=24001,
        examen=["todo","practicas","nada"][i%3],limites={"bajada":0,"iops":0} if i%2 else {},
        preparar="/d/preparar.iso" if i%2 else None)

def fichas():
    conexiones = [("aislada", n, 0) for n in range(6)]
    conexiones.extend(("internet", n, sitio) for n in range(5) for sitio in range(n+1))
    hardware_red = itertools.product(["",*hardware.SISTEMAS],hardware.FIRMWARE,[False,True],
        hardware.BUSES,hardware.TARJETAS,hardware.VIDEOS,hardware.ARRANQUES,
        conexiones)
    for i,(so,fw,tpm,bus,tarjeta,video,arranque,(red,n,sitio)) in enumerate(hardware_red):
        tarjetas = [dict(red=j+1,orden=j,mac="52:54:01:02:03:04" if j==1 else "") for j in range(n)]
        yield dict(caso(i+i//21),so=so,firmware=fw,tpm=tpm,disco_bus=bus,tarjeta_red=tarjeta,video=video,
            arranque=arranque,red=red,red_sitio=sitio,tarjetas=tarjetas,
            grafica="/dev/dri/renderD128" if video=="virtio" and i%2 else None)

def ejecutar(lista):
    with subprocess.Popen([sys.argv[1],"xml"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as p:
        try:
            for i,e in enumerate(lista,1):
                p.stdin.write(json.dumps(e)+"\n")
                p.stdin.flush()
                linea = p.stdout.readline()
                assert linea, (i,e)
                comparar(referencia(e),ET.fromstring(json.loads(linea)))
            p.stdin.close()
            assert p.wait(timeout=10)==0
            print(i, "definiciones comparadas", flush=True)
        finally:
            if p.poll() is None:
                p.kill()

ejecutar(fichas())
os.environ.update(VDI_ATAR_IP="0",VDI_FILTRO="prueba",VDI_RED="aula",VDI_PREFIJO="clase")
motor.ATAR,motor.FILTRO,motor.RED=False,"prueba","aula"
ejecutar(itertools.islice(fichas(),50))
for cambio in ({"video":"vga","grafica":"/dev/dri/renderD128"},{"firmware":"otra"},{"uuid":"?"},{"medios":[["disquete","d"]]*3},
               {"tarjetas":[{"red":1,"orden":0}]*2},{"limites":{"iops":-1}},{"pantallas":5}):
    datos = {**next(fichas()),**cambio}
    p=subprocess.run([sys.argv[1],"xml"],input=json.dumps(datos),text=True,capture_output=True,timeout=10)
    assert p.returncode!=0 and not p.stdout
