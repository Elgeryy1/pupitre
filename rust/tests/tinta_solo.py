"""Tinta encima, que solo tiene Rust: quién dibuja, qué se admite, quién lo ve y cuándo se borra."""
import asyncio
import json
import sys
import time

import aiohttp
from directo_solo import CERRADA, GRUPO, aulas


class Ojo:
    """Una conexión con la emisión del portal en Rust. Guarda la tinta como la guarda el navegador."""
    def __init__(self,ws):
        self.ws,self.trazos,self.avisos,self.imagenes=ws,[],[],0
        self.lector=asyncio.create_task(self.leer())

    async def leer(self):
        while (m:=await self.ws.receive()).type not in CERRADA:
            if m.type==aiohttp.WSMsgType.BINARY:
                self.imagenes+=1
                continue
            d=json.loads(m.data)
            if "tinta" not in d:
                continue
            self.avisos.append(d)
            if d["limpia"]:
                self.trazos=[]
            for x in d["tinta"]:
                if x["i"]<len(self.trazos):
                    self.trazos[x["i"]]["p"]+=x["p"]
                else:
                    assert x["i"]==len(self.trazos),d
                    self.trazos.append(dict(c=x["c"],g=x["g"],p=x["p"]))

    async def hasta(self,vale,tope=5):
        limite=time.monotonic()+tope
        while not vale(self):
            assert time.monotonic()<limite,(self.trazos,self.avisos,self.imagenes)
            await asyncio.sleep(.005)


def trazo(n,*puntos,color=0,grosor=0):
    return dict(que="trazo",n=n,color=color,grosor=grosor,puntos=list(puntos))


async def tinta(cliente):
    async with aulas(cliente,maquinas=("m","e")) as x:
        base=x.urls[1]
        async def pide(rol,metodo="POST",i="m",d=None,estado=200,origen=None,**mas):
            h=x.cabeceras(base,rol)
            if origen is not None:
                h["Origin"]=origen
            if d is not None:
                mas["json"]=d
            async with cliente.request(metodo,f"{base}/api/escritorios/{i}/tinta",headers=h,**mas) as r:
                texto=await r.text()
                assert r.status==estado,(rol,metodo,i,d,r.status,texto)
                return json.loads(texto)
        async def ver(rol,i="m"):
            return Ojo(await cliente.ws_connect(f"{base}/api/escritorios/{i}/emision/pantalla",headers=x.cabeceras(base,rol),autoping=True))
        async def mostrar(i="m",rol="docente"):
            await x.pide(rol,"POST","aula/mostrar",dict(ambito=GRUPO,escritorio=i),200)

        # Sin enseñar la pantalla no dibuja nadie, ni su dueño
        await pide("docente",d=trazo(1,1,1),estado=404)
        assert await pide("docente","GET")==dict(dibuja=False,trazos=[])
        await mostrar()
        assert await pide("docente","GET")==dict(dibuja=True,trazos=[])
        for rol,cod in (("alumno",403),("libre",403),(None,401),("codo",404),("vecino",404)):
            await pide(rol,d=trazo(1,1,1),estado=cod)
            await pide(rol,"GET",estado=cod)
        for rol in ("gestor","admin"):
            await pide(rol,d=trazo(1,1,1),estado=404)         # ve la pantalla, pero no la enseña
            assert (await pide(rol,"GET"))["dibuja"] is False
        await pide("docente",i="e",d=trazo(1,1,1),estado=404)     # esa no la está enseñando
        await pide("docente",d=trazo(1,1,1),estado=403,origen="http://otra.es")
        await pide("docente",estado=415,data="hola")

        dueno,clase=await ver("docente"),await ver("alumno")
        await clase.hasta(lambda o: o.imagenes)
        assert clase.avisos==[] and dueno.avisos==[]           # si nadie dibuja, no llega nada nuevo
        assert await x.llama("suelto","m/emision/pantalla")==404

        # Lo que manda un alumno por la emisión no dibuja
        await clase.ws.send_str(json.dumps(trazo(9,5,5)))
        await clase.ws.send_str(json.dumps(dict(tinta=[dict(i=0,c=0,g=0,p=[1,1])],limpia=False)))

        for malo in (trazo(1),trazo(1,1),trazo(1,1,10001),trazo(1,-1,1),trazo(1,1.5,1),trazo(1,1,1,color=4),trazo(1,1,1,grosor=2),trazo(-1,1,1),
                     trazo(1,*[1]*258),dict(que="nada"),dict(puntos=[1,1])):
            await pide("docente",d=malo,estado=400)
        h={**x.cabeceras(base,"docente"),"Content-Type":"application/json"}
        async with cliente.post(base+"/api/escritorios/m/tinta",headers=h,data=json.dumps(trazo(1,*[1]*200000))) as r:
            assert r.status==413,r.status
        await asyncio.sleep(1)
        assert await pide("docente","GET")==dict(dibuja=True,trazos=[]) and clase.avisos==[]

        # Llega enseguida, y los puntos que siguen alargan el mismo trazo
        tardes=[]
        for k,puntos in enumerate(((0,0,100,200),(300,400),(10000,10000))):
            antes=time.monotonic()
            await pide("docente",d=trazo(7,*puntos,color=1,grosor=1))
            await clase.hasta(lambda o: len(o.avisos)>k)
            tardes.append(time.monotonic()-antes)
            assert clase.avisos[-1]["tinta"][0]["p"]==list(puntos)
        entero=dict(c=1,g=1,p=[0,0,100,200,300,400,10000,10000])
        assert clase.trazos==[entero],clase.trazos
        await dueno.hasta(lambda o: o.trazos==[entero])
        print("Retraso de cada tanda, en ms:",[round(t*1000,1) for t in tardes],file=sys.stderr)
        assert max(tardes)<1,tardes

        # Quien llega tarde lo ve entero
        tarde=await ver("alumno")
        await tarde.hasta(lambda o: o.trazos==[entero])
        await pide("docente",d=trazo(8,5,5,color=2))
        for o in (clase,tarde,dueno):
            await o.hasta(lambda o: o.trazos==[entero,dict(c=2,g=0,p=[5,5])])
        assert (await pide("docente","GET"))["trazos"]==clase.trazos
        await pide("docente",d=dict(que="deshacer"))
        for o in (clase,tarde):
            await o.hasta(lambda o: o.trazos==[entero])
        await pide("docente",d=dict(que="borrar"))
        for o in (clase,tarde,dueno):
            await o.hasta(lambda o: o.trazos==[] and o.avisos[-1]["limpia"])

        # Demasiados mensajes seguidos
        await asyncio.sleep(1)
        codigos=[]
        for _ in range(45):
            async with cliente.post(base+"/api/escritorios/m/tinta",headers=h,json=trazo(20,1,1)) as r:
                codigos.append(r.status)
        assert codigos.count(200)>=30 and 429 in codigos and set(codigos)=={200,429},codigos

        # Al dejar de enseñarla se borra, y al volver no queda nada
        await dueno.hasta(lambda o: o.trazos)
        muestra=(await pide_estado(cliente,base,x,"docente"))["muestras"][0]["id"]
        async with cliente.post(base+"/api/aula/no-mostrar",headers=h,json=dict(id=muestra)) as r:
            assert r.status==200,await r.text()
        await dueno.hasta(lambda o: o.trazos==[])
        await asyncio.sleep(1)
        await pide("docente",d=trazo(1,1,1),estado=404)
        async with cliente.post(base+"/api/aula/mostrar",headers=h,json=dict(ambito=GRUPO,escritorio="m")) as r:
            assert r.status==200,await r.text()
        assert await pide("docente","GET")==dict(dibuja=True,trazos=[])
        await pide("docente",d=trazo(2,1,1))
        await dueno.hasta(lambda o: o.trazos==[dict(c=0,g=0,p=[1,1])])
        # Enseñar otra cosa al mismo grupo también lo borra
        async with cliente.post(base+"/api/aula/mostrar",headers=h,json=dict(ambito=GRUPO,escritorio="e")) as r:
            assert r.status==200,await r.text()
        await dueno.hasta(lambda o: o.trazos==[])
        await pide("docente",d=trazo(3,1,1),estado=404)
        await pide("docente",i="e",d=trazo(3,1,1))
        for o in (dueno,clase,tarde):
            await o.ws.close()
        # Las dos bases quedan iguales: lo que Python no sabe no se apunta en ningún sitio
        for url in x.urls[:1]:
            h2={**x.cabeceras(url,"docente")}
            async with cliente.get(url+"/api/estado",headers=h2) as r:
                m=(await r.json())["muestras"][0]["id"]
            for d,ruta in ((dict(id=m),"no-mostrar"),(dict(ambito=GRUPO,escritorio="m"),"mostrar"),(dict(ambito=GRUPO,escritorio="e"),"mostrar")):
                async with cliente.post(url+"/api/aula/"+ruta,headers=h2,json=d) as r:
                    assert r.status==200,await r.text()


async def pide_estado(cliente,base,x,rol):
    async with cliente.get(base+"/api/estado",headers=x.cabeceras(base,rol)) as r:
        assert r.status==200,await r.text()
        return await r.json()


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.wait_for(tinta(cliente),120)


if __name__=="__main__":
    asyncio.run(main())
