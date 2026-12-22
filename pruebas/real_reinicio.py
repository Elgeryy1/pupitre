import asyncio,os,sys,tempfile
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vdi.motor import Motor; from vdi.almacen import Almacen; from vdi.servicio import Servicio; from vdi.web import BASE
async def main():
  with tempfile.TemporaryDirectory() as t:
    a,m=Almacen(t+"/p.db"),Motor("vdiprueba"); s=Servicio(a,m)
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('b','Base',?,'lista',0)",BASE); pid,_=a.crear_persona("carga","C","","alumno")
    v=asyncio.create_task(s.vigilar()); i=s.crear("E",pid,"b",2048,2,"internet",True)["id"]
    while a.escritorio(i)["estado"]!="listo": await asyncio.sleep(.2)
    u=a.escritorio(i)["uuid"]; b=m.orden(u,"/bin/cat",["/proc/sys/kernel/random/boot_id"])[1]
    v.cancel(); await asyncio.sleep(3)
    a2,m2=Almacen(t+"/p.db"),Motor("vdiprueba"); s2=Servicio(a2,m2)
    r=s2.retomar(); 
    if asyncio.iscoroutine(r): await r
    v=asyncio.create_task(s2.vigilar()); await asyncio.sleep(6)
    print("estado tras reiniciar:",a2.escritorio(i)["estado"],"| mismo arranque:",m2.orden(u,"/bin/cat",["/proc/sys/kernel/random/boot_id"])[1]==b)
    s2.borrar(i)
    while a2.todos("SELECT 1 FROM escritorios"): await asyncio.sleep(.2)
    v.cancel()
asyncio.run(main())
