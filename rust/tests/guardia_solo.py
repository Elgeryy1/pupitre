"""Empresa de guardia (solo Rust), con un agente de mentira que solo contesta: aquí no se ejecuta ningún guion, ni las averías
ni los de ejemplo. De los de ejemplo se mira la sintaxis con «sh -n», que no ejecuta nada."""
import asyncio
import base64
from contextlib import closing
import json
import os
import socket
import sqlite3
import subprocess
import threading
import time

import aiohttp

from aula_solo import gente, sesiones_de
from solo_base import portales, rust
from vdi.acceso_cuentas import huella

# Después de importar: solo_base quita las variables VDI_ que encuentra.
os.environ["VDI_PRUEBA_PRISA"]="20"                # se mira cada 0,75 s en lugar de cada 15
os.environ["VDI_PRUEBA_SIN_REPASOS"]="1"


class Maquina:
    """Contesta como el agente de un Linux. Lo que está roto se apunta aquí."""
    def __init__(self):
        self.rotos,self.montada,self.guiones,self.salidas,self.ocupada=set(),False,[],{},False

    def corre(self,guion,args):
        if "#G " in guion:
            que=guion.split("#G ")[1].split()[0]
            self.guiones.append(que)
            if que=="montaje":
                if self.ocupada:
                    return 3,""
                self.montada=True
            elif que=="desmontaje":
                self.montada=False
            elif que=="puesta":
                return (0 if "tienda" in self.rotos else 3),""
            elif que=="romper":
                self.rotos.add("tienda")
            elif que in ("arreglar","limpiar"):
                self.rotos.discard("tienda")
            return 0,""
        if "systemctl is-active" in guion:
            return 0,("inactive\ndisabled\n" if "tienda" in self.rotos else "active\nenabled\n")
        if "curl" in guion:
            return 0,"HTTP/1.1 200 OK\r\n\r\nPedidos de hoy"
        raise AssertionError(guion)

    def contesta(self,o):
        a=o.get("arguments",{})
        if o["execute"]=="guest-sync":
            return {"return":a["id"]}
        if o["execute"]=="guest-exec":
            assert a["path"]=="/bin/sh" and a["arg"][4:6]==["/bin/sh","-c"],a
            self.salidas[len(self.salidas)+100]=self.corre(a["arg"][6],a["arg"][8:])
            return {"return":{"pid":len(self.salidas)+99}}
        cod,sale=self.salidas[a["pid"]]
        return {"return":{"exited":True,"exitcode":cod,"out-data":base64.b64encode(sale.encode()).decode()}}

    def atender(self,ruta):
        s=socket.socket(socket.AF_UNIX)
        s.bind(str(ruta))
        s.listen(8)
        def hablar(c):
            try:
                with c,c.makefile("rb") as f:
                    for l in f:
                        c.sendall(json.dumps(self.contesta(json.loads(l))).encode()+b"\n")
            except OSError:
                pass
        def oir():
            while True:
                c,_=s.accept()
                threading.Thread(target=hablar,args=(c,),daemon=True).start()
        threading.Thread(target=oir,daemon=True).start()


def s(n):
    return f"#G {n}\n"

WEB={"tipo":"web","puerto":8082,"camino":"/","sitio":"","contiene":"Pedidos"}
SERVICIO={"tipo":"servicio","servicio":"tienda.service","arranque":True}
AVERIA={k:s(k)+"# SECRETO-"+k for k in ("puesta","romper","arreglar","limpiar")}
GUION={"titulo":"Mañana","empresa":"La Inventada","descripcion":"Una empresa que no existe.",
    "montaje":s("montaje")+"# SECRETO-montaje","desmontaje":s("desmontaje"),
    "servicios":[{"id":"tienda","nombre":"Tienda","comprobacion":SERVICIO},{"id":"pedidos","nombre":"Pedidos","comprobacion":WEB}],
    "sucesos":[
        {"id":"hola","minuto":0,"de":"jefe","quien":"Marta","asunto":"Buenos días","texto":"Mira los servicios.","prioridad":"baja","plazo":10},
        {"id":"web","minuto":100,"de":"cliente","quien":"Julián","asunto":"AVERIA-FUTURA","texto":"No carga.","prioridad":"alta","plazo":10,
         "resuelta":[{"comprobacion":SERVICIO}],"averia":AVERIA},
        {"id":"luego","minuto":200,"de":"jefe","quien":"Marta","asunto":"MUY-FUTURO","texto":"Luego.","prioridad":"media","plazo":0}]}


def nadie_ve_secretos(x):
    t=json.dumps(x)
    for p in ("SECRETO","AVERIA-FUTURA","MUY-FUTURO","comprobacion","montaje","romper",'"puesta"',"desmontaje","adelantos"):
        assert p not in t,(p,t)


EXTRA={}
CLAVE="pup_prueba_guardia"

def preparar(a):
    gente(a)
    a.crear_persona("vecino","Vecino","","docente",categoria="otra",cifrada="externa$$")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z1','d1','Alumno','base',1024,1,'aislada',1)")
    for e,dueno in (("a1",4),("a2",6)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue,pieza) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','listo',0,'d1','z1')",e,e,dueno,dueno,e,"vdi-"+e)
    a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,usada,permiso) VALUES(?,'x',?,3,1,?,NULL,'todo')",huella("api",CLAVE),CLAVE[-4:],time.time()+3600)
    sesiones_de(a,EXTRA)
    EXTRA["vecino"]=a.abrir_sesion(11)


async def principal():
    jar=aiohttp.DummyCookieJar()
    async with aiohttp.ClientSession(cookie_jar=jar) as cliente, portales(preparar) as (a,_,datos,sesiones):
        sesiones.update(EXTRA)
        maquinas={"a1":Maquina(),"a2":Maquina()}
        (datos/"agentes").mkdir()
        for u,m in maquinas.items():
            m.atender(datos/"agentes"/u)
        base=None

        async def pide(rol,metodo,ruta,d=None,estado=200):
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]}
            async with cliente.request(metodo,f"{base}/api/{ruta}",headers=h,json={} if d is None and metodo=="POST" else d) as r:
                v=await r.json()
                assert r.status==estado,(rol,metodo,ruta,r.status,v)
                return v

        async def hasta(vale,rol="alumno",ruta="guardia/mias",segundos=20):
            fin=time.monotonic()+segundos
            while True:
                x=await pide(rol,"GET",ruta)
                if vale(x):
                    return x
                assert time.monotonic()<fin,x
                await asyncio.sleep(.1)

        def bd(sql,*args):
            with closing(sqlite3.connect(datos/"portal.db",timeout=5)) as db, db:
                return db.execute(sql,args).fetchall()

        def tablas():
            return sorted(n for n, in bd("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'guardia%'"))

        # Las tablas van con las demás propias (propias.sql). La base solo se mira con el portal parado.
        async with rust(datos) as base:
            assert (await pide("docente","GET","guardia"))["guiones"]==[]
            assert await pide("alumno","GET","guardia/mias")==[]
        assert tablas()==["guardia_guiones","guardia_puestos","guardia_turnos"]
        async with rust(datos) as base:
            for metodo,ruta in (("GET","guardia"),("GET","guardia/ejemplos"),("POST","guardia/guiones"),("GET","guardia/guiones/x"),
                                ("GET","guardia/turnos/x"),("POST","guardia/turnos/x/terminar"),("GET","guardia/turnos/x/personas/4"),("POST","guardia/turnos/x/nota")):
                await pide("alumno",metodo,ruta,estado=403)
            await pide("docente","GET","guardia/guiones/x",estado=404)
            await pide("docente","GET","guardia/turnos/x",estado=404)
            await pide("alumno","POST","guardia/turnos/x/incidencias/y",{"marca":"curso"},estado=404)

            # Los de ejemplo se revisan como los demás. De sus guiones solo se mira la sintaxis.
            ejemplos=await pide("docente","GET","guardia/ejemplos")
            assert len(ejemplos)==2
            for e in ejemplos:
                await pide("docente","POST","guardia/guiones",e,estado=201)
                guiones=[e["montaje"],e["desmontaje"],*[x for su in e["sucesos"] if su["averia"] for x in su["averia"].values()]]
                assert len(guiones)>=10
                for g in guiones:
                    r=subprocess.run(["sh","-n"],input=g.encode(),capture_output=True)
                    assert r.returncode==0,(r.stderr,g)
                assert any(su["averia"] for su in e["sucesos"]) and {su["de"] for su in e["sucesos"]}=={"jefe","cliente"}

            for mal in ({"titulo":""},{"servicios":[]},{"sucesos":[]},{"desmontaje":""},{"servicios":[{"nombre":"x","comprobacion":{"tipo":"nada"}}]},
                        {"sucesos":[{**GUION["sucesos"][1],"resuelta":[]}]},{"sucesos":[{**GUION["sucesos"][1],"averia":{"romper":"x"}}]},
                        {"sucesos":[{**GUION["sucesos"][0],"minuto":9999}]},{"sucesos":[{**GUION["sucesos"][0],"prioridad":"urgente"}]},{"montaje":"x"*9000}):
                await pide("docente","POST","guardia/guiones",{**GUION,**mal},estado=400)
            g=(await pide("docente","POST","guardia/guiones",GUION,estado=201))["id"]
            assert (await pide("docente","GET","guardia/guiones/"+g))["montaje"].endswith("montaje")
            await pide("vecino","GET","guardia/guiones/"+g,estado=404)
            await pide("vecino","POST",f"guardia/guiones/{g}",GUION,estado=404)
            await pide("vecino","DELETE","guardia/guiones/"+g,estado=404)
            assert (await pide("vecino","GET","guardia"))["guiones"]==[]
            await pide("admin","GET","guardia/guiones/"+g)

            orden={"despliegue":"d1","pieza":"z1","minutos":240}
            for ruta,d in (("guardia/guiones",GUION),(f"guardia/guiones/{g}",GUION),(f"guardia/guiones/{g}/lanzar",orden)):
                async with cliente.post(f"{base}/api/{ruta}",headers={"Authorization":"Bearer "+CLAVE},json=d) as r:
                    assert r.status==403,(ruta,r.status,await r.text())
            await pide("vecino","POST",f"guardia/guiones/{g}/lanzar",orden,estado=404)
            await pide("docente","POST",f"guardia/guiones/{g}/lanzar",{**orden,"minutos":1},estado=400)
            await pide("docente","POST",f"guardia/guiones/{g}/lanzar",{**orden,"pieza":"otra"},estado=400)
            turno=(await pide("docente","POST",f"guardia/guiones/{g}/lanzar",orden,estado=201))["id"]
            await pide("docente","POST",f"guardia/guiones/{g}/lanzar",orden,estado=409)
            t="guardia/turnos/"+turno
            # Borrar el guion no toca el turno, que lleva su copia.
            await pide("docente","DELETE","guardia/guiones/"+g)

            x=await hasta(lambda x: x and x[0]["bandeja"] and not x[0]["preparando"] and all(q["bien"] for q in x[0]["servicios"]))
            nadie_ve_secretos(x)
            assert [m["id"] for m in x[0]["bandeja"]]==["hola"] and x[0]["parte"] is None,x
            assert maquinas["a1"].guiones==["montaje"],maquinas["a1"].guiones
            await pide("vecino","GET",t,estado=404)
            await pide("vecino","POST",t+"/terminar",estado=404)
            await pide("codo","GET",t)
            assert await pide("ajena","GET","guardia/mias")==[]
            await pide("ajena","POST",t+"/incidencias/hola",{"marca":"curso"},estado=404)
            # Lo que no ha llegado no existe, ni para contestarlo.
            await pide("alumno","POST",t+"/incidencias/web",{"marca":"curso"},estado=404)

            # Una incidencia sin nada que comprobar: hace falta contestar.
            await pide("alumno","POST",t+"/incidencias/hola",{"marca":"resuelta"},estado=409)
            await pide("alumno","POST",t+"/incidencias/hola",{"marca":"otra"},estado=400)
            await pide("alumno","POST",t+"/incidencias/hola",{"respuesta":"x"*501},estado=400)
            await pide("alumno","POST",t+"/incidencias/hola",{"marca":"resuelta","respuesta":"Todo en verde."})
            x=(await pide("alumno","GET","guardia/mias"))[0]["bandeja"][0]
            assert x["resuelta"] is not None and not x["comprobada"] and x["respuestas"][0][1]=="Todo en verde.",x

            # La avería, adelantada.
            await pide("alumno","POST",t+"/adelantar",{"suceso":"web"},estado=403)
            await pide("docente","POST",t+"/adelantar",{"suceso":"hola"},estado=409)
            await pide("docente","POST",t+"/adelantar",{"suceso":"nada"},estado=404)
            await pide("docente","POST",t+"/adelantar",{"suceso":"web"})
            x=await hasta(lambda x: len(x[0]["bandeja"])==2 and x[0]["servicios"][0]["bien"] is False and x[0]["servicios"][0]["caido"]>0)
            assert maquinas["a1"].guiones==["montaje","puesta","romper","puesta"],maquinas["a1"].guiones
            assert x[0]["servicios"][1]["bien"] is True,x
            assert "SECRETO" not in json.dumps(x) and "MUY-FUTURO" not in json.dumps(x)

            # La da por resuelta sin arreglarla.
            await pide("alumno","POST",t+"/incidencias/web",{"marca":"resuelta"})
            x=await hasta(lambda x: any(m["id"]=="web" and m["negada"] for m in x[0]["bandeja"]))
            m=next(m for m in x[0]["bandeja"] if m["id"]=="web")
            assert m["marca"]=="curso" and m["resuelta"] is None,m
            maquinas["a1"].rotos.clear()
            x=await hasta(lambda x: any(m["id"]=="web" and m["comprobada"] for m in x[0]["bandeja"]))
            await pide("alumno","POST",t+"/incidencias/web",{"marca":"curso"},estado=409)

            # En pausa no corre el reloj ni se contesta.
            await pide("docente","POST",t+"/pausar")
            await pide("docente","POST",t+"/pausar",estado=409)
            uno=(await pide("docente","GET",t))["corrido"]
            await asyncio.sleep(1.5)
            assert (await pide("docente","GET",t))["corrido"]==uno
            await pide("alumno","POST",t+"/incidencias/hola",{"respuesta":"eh"},estado=409)
            await pide("docente","POST",t+"/seguir")

        # El portal parado una hora, y un escritorio apagado.
        assert tablas()==["guardia_guiones","guardia_puestos","guardia_turnos"]
        uno,=bd("SELECT corrido FROM guardia_turnos")[0]
        bd("UPDATE guardia_turnos SET ultimo=ultimo-3600")
        bd("UPDATE escritorios SET estado='apagado' WHERE id='a1'")
        async with rust(datos) as base:
            # No se sabe nada de él y no cuenta como caída.
            x=await hasta(lambda x: x[0]["servicios"][0]["bien"] is None and "parado" in x[0]["aviso"])
            antes=x[0]["servicios"]
            await asyncio.sleep(2)
            ahora=(await pide("alumno","GET","guardia/mias"))[0]["servicios"]
            assert ahora==antes,(antes,ahora)
            await asyncio.sleep(1)
            v=await pide("docente","GET",t)
            assert v["estado"]=="curso" and v["corrido"]<uno+30,(uno,v)
            assert {p["persona"] for p in v["personas"]}=={4,6},v["personas"]
            # El otro alumno tiene lo suyo, no lo del primero.
            x=await pide("libre","GET","guardia/mias")
            assert "Todo en verde" not in json.dumps(x),x

        bd("UPDATE escritorios SET estado='listo' WHERE id='a1'")
        async with rust(datos) as base:
            await hasta(lambda x: x[0]["servicios"][0]["bien"] is True and not x[0]["aviso"])
            await pide("docente","POST",t+"/terminar")
            await pide("docente","POST",t+"/adelantar",{"suceso":"luego"},estado=409)
            await pide("alumno","POST",t+"/incidencias/hola",{"respuesta":"tarde"},estado=409)
            x=(await pide("alumno","GET","guardia/mias"))[0]
            assert x["estado"]=="terminado" and x["parte"]["resueltas"]==2==x["parte"]["total"],x["parte"]
            web=next(i for i in x["parte"]["incidencias"] if i["averia"])
            assert web["comprobada"] and web["en_plazo"] and web["tarda"]>0,web
            assert x["parte"]["servicios"][0]["disponible"]<100,x["parte"]["servicios"]
            assert "SECRETO" not in json.dumps(x) and "MUY-FUTURO" not in json.dumps(x),x
            y=await pide("docente","GET",t+"/personas/4")
            assert y["resueltas"]==2,y
            await pide("docente","GET",t+"/personas/5",estado=404)
            await pide("docente","POST",t+"/nota",{"persona":4,"nota":11},estado=400)
            await pide("vecino","POST",t+"/nota",{"persona":4,"nota":5},estado=404)
            await pide("docente","POST",t+"/nota",{"persona":4,"nota":8.5,"comentario":"Bien visto."})
            assert (await pide("alumno","GET","guardia/mias"))[0]["parte"]["nota"]==8.5
            assert (await pide("libre","GET","guardia/mias"))[0]["parte"]["nota"] is None

            # Terminar no toca las máquinas; limpiar, sí.
            assert maquinas["a1"].montada and "desmontaje" not in maquinas["a1"].guiones
            await pide("docente","POST",f"guardia/turnos/{turno}/limpiar")
            fin=time.monotonic()+20
            while maquinas["a1"].montada or maquinas["a2"].montada:
                assert time.monotonic()<fin,[m.guiones for m in maquinas.values()]
                await asyncio.sleep(.1)
            assert maquinas["a1"].guiones[-2:]==["limpiar","desmontaje"],maquinas["a1"].guiones

            # Una máquina donde ya hay algo con esos nombres: no se toca y se avisa.
            maquinas["a1"].ocupada=True
            maquinas["a1"].guiones.clear()
            g=(await pide("docente","POST","guardia/guiones",GUION,estado=201))["id"]
            otro=(await pide("docente","POST",f"guardia/guiones/{g}/lanzar",orden,estado=201))["id"]
            x=await hasta(lambda x: "no se ha tocado nada" in x[0]["aviso"])
            await asyncio.sleep(3)
            assert set(maquinas["a1"].guiones)=={"montaje"} and len(maquinas["a1"].guiones)<=3,maquinas["a1"].guiones
            await pide("docente","DELETE","guardia/turnos/"+otro)
            await pide("docente","DELETE","guardia/turnos/"+turno)
            assert await pide("alumno","GET","guardia/mias")==[]
        assert bd("SELECT COUNT(*) FROM guardia_puestos")==[(0,)]
    print("Guardia: bien.")


asyncio.run(principal())
