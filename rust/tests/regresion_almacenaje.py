"""Con el disco del servidor lleno no se copia, crea ni inicia nada. Lo que libera sitio sigue funcionando."""
import asyncio
import os

import aiohttp
from plantillas_solo import ESCRITORIOS, PLANTILLAS, DISCOS, Motor, Par, inicio
from solo_base import portales, rust

LLENO="El servidor se ha quedado sin sitio en el disco. Avisa a quien lo administra: hay que vaciar la papelera o borrar algo."
NO_QUEDA="No queda sitio en el servidor. Borra puntos o vacía la papelera."


def cosas(a):
    inicio(a)
    a.hacer("UPDATE escritorios SET tocado=10 WHERE id='e'")
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,quien,disco) VALUES('doc','e','Docente','vdi-doc2',30,'mano',2,20)")


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        motor=Motor([*DISCOS,"vdi-doc2"])
        async with portales(cosas,motor) as (a,original,datos,sesiones):
            falta=datos.parent/"sin-sitio"
            os.environ["VDI_PRUEBA_LLENO"]=str(falta)
            almacen=next(x for x in a.servicio.partes if hasattr(x,"con_sitio"))
            def disco(lleno):
                falta.touch() if lleno else falta.unlink()
                almacen.libre=motor.libre=4*2**30 if lleno else 10**11      # Python lo mira cada 30 segundos
            async with rust(datos) as base:
                p=Par(cliente,a,original,base,sesiones)
                await p("docente","POST","plantillas/linux/abrir",dict(ram=1024,cpu=1),201,"obra")
                await p.hasta("obra","listo")
                nuevo=dict(nombre="Nuevo",plantilla="linux",ram=1024,cpu=1,red="aislada")
                casos=(("docente","escritorios",nuevo,507,201,"nuevo"),
                       ("alumno","escritorios/e/encender",{},507,None,None),
                       ("docente","plantillas/doc/duplicar",dict(nombre="Otra"),507,201,"copia"),
                       ("docente","plantillas/doc/abrir",dict(ram=1024,cpu=1),507,None,None),
                       ("alumno","discos/e/puntos",dict(nombre="Mío"),409,202,"e"),
                       ("alumno","discos/e/puntos/doc/volver",{},409,202,"e"),
                       ("admin","discos/e/ampliar",dict(gib=30),409,200,None),
                       ("docente","discos/<obra>/publicar",{},409,202,"obra"))
                foto=lambda: [[tuple(f) for f in a.db.execute(q)] for q in (ESCRITORIOS,PLANTILLAS)]
                antes=foto()
                disco(True)
                for rol,ruta,d,cod,*_ in casos:
                    dice=(await p(rol,"POST",ruta,d,cod))[1]["error"]
                    assert dice==(LLENO if cod==507 else NO_QUEDA if "ampliar" not in ruta else "No queda sitio en el servidor."),(ruta,dice)
                # Lo que no existe o no es suyo no se delata por falta de sitio
                await p("docente","POST","discos/e/puntos/doc/volver",{},404)
                await p("alumno","POST","plantillas/doc/duplicar",dict(nombre="Otra"),403)
                assert foto()==antes and not falta.with_name("portal.db").exists()
                # Liberar sitio, siempre
                assert (await p("alumno","GET","discos/e"))[1]["puntos"][0]["ocupado"]==0
                await p("docente","DELETE","escritorios/t",None,404)
                await p("gestor","DELETE","papelera/1",None,None)
                await p("alumno","POST","escritorios/e/restaurar",{})
                for k in range(300):                      # la papelera se vacía por detrás
                    async with cliente.get(base+"/api/papelera",headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as r:
                        if not [x for x in await r.json() if x["nombre"]=="t"]:
                            break
                    await asyncio.sleep(.1)
                await p.hasta("e","apagado")
                disco(False)
                for rol,ruta,d,_,cod,nombre in casos:
                    if cod:
                        alta=cod==201
                        await p(rol,"POST",ruta,d,cod,nombre if alta else None)
                        if nombre and not (alta and "duplicar" in ruta):
                            await p.hasta(nombre,"apagado")
                await p("alumno","POST","escritorios/e/encender",{})
                await p.hasta("e","listo")
            p.motor=motor
            p.tablas(datos,ESCRITORIOS,PLANTILLAS,"SELECT nombre,tipo,quien FROM puntos")


if __name__=="__main__":
    asyncio.run(principal())
