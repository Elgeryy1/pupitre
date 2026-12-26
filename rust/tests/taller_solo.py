"""Taller de averías con un escritorio de mentira: quién puede, qué se contesta y que nada se guarda.
Lo que pasa dentro de la máquina lo prueba pruebas/real_taller.py."""
import asyncio
import base64
from contextlib import closing
import json
import shutil
import sqlite3
import subprocess
import threading

import aiohttp
from reparto_solo import B, CORTA, Agente
from solo_base import portales, registro, rust

WEB=b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<h1>Tabl\xc3\xb3n del aula</h1>"
# (lo que dice systemctl, la página)
ESTADOS={"rota":(b"failed\ndisabled\n",b"curl: (7) no"),"a mano":(b"active\ndisabled\n",WEB),
         "arreglada":(b"active\nenabled\n",WEB),"otra página":(b"active\nenabled\n",WEB.replace(b"Tabl",b"Otra"))}


class Escritorio(Agente):
    """Solo se sabe en qué estado está: uno de ESTADOS, None (sin avería) o «ajeno» (hay archivos de otra persona)."""
    def __init__(self,casa):
        super().__init__(casa,trampa=lambda a,o: CORTA if a.corta else None)
        self.guiones,self.hechos={},[]
        self.pon()

    def pon(self,como=None,rompe="rota",limpia=0):
        self.como,self.rompe,self.limpia,self.corta,self.pausa=como,rompe,limpia,False,None
        self.hechos.clear()

    def guest_exec(self,path,arg,capture_output,input_data=None):
        # El guion llega por la entrada: en los argumentos lo apuntaría el agente en el diario de la máquina
        texto=base64.b64decode(input_data or "").decode()
        assert "Taller de averías" not in " ".join(arg),arg
        cual=next((k for k,marca in (("romper","turno\nfor x in"),("limpiar","turno; puesta || exit 0"),("puesta","puesta || exit 3")) if marca in texto),None)
        sale,codigo=b"",0
        if cual:
            self.guiones[cual]=texto
            self.hechos.append(cual)
            if self.pausa:
                self.pausa.wait(10)
            if cual=="puesta":
                codigo=0 if self.como in ESTADOS else 3
            elif cual=="romper":
                if self.como=="ajeno":
                    codigo=3
                elif isinstance(self.rompe,int):
                    codigo=self.rompe
                else:
                    self.como=self.rompe
            else:
                codigo=self.limpia
                if not codigo:
                    self.como=None
        else:
            servicio,pagina=ESTADOS.get(self.como,ESTADOS["rota"])
            sale=pagina if "curl" in texto else servicio
        self.salidas[len(self.salidas)+100]=codigo,sale
        return {"pid":len(self.salidas)+99}


def preparar(a,sesiones):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','vdi-base','lista',0)")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('x','X','vdi-x','lista',0)")
    a.crear_persona("luis","Luis","A","alumno",cifrada="externa$$")          # 5
    sesiones["luis"]=a.abrir_sesion(5)
    for i,so,estado,edita in (("ana","debian13","listo",""),("win","win11","listo",""),("plantilla","debian13","listo","x"),("apagado","debian13","apagado","")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,edita) VALUES(?,?,4,4,'base',?,?,1024,1,'aislada',?,0,?,?)",
                i,i.upper(),"u-"+i,"vdi-"+i,estado,so,edita)


async def main():
    otra={}
    async with aiohttp.ClientSession() as cliente, portales(lambda a: preparar(a,otra)) as (a,_,datos,sesiones):
        sesiones.update(otra)
        (datos/"agentes").mkdir()
        e=Escritorio(datos.parent/"casa")
        e.atender(datos/"agentes"/"u-ana")

        async with rust(datos) as base:
            async def pide(metodo,ruta,estado=200,rol="alumno"):
                h={"Origin":base,**({"Cookie":"vdi_sesion="+sesiones[rol]} if rol else {})}
                async with cliente.request(metodo,f"{base}/api/{ruta}",headers=h,**({"json":{}} if metodo=="POST" else {})) as r:
                    d=await r.json()
                    assert r.status==estado,(metodo,ruta,rol,r.status,d)
                    return d
            R="taller/servicio-parado/ana"

            # La lista no enseña la solución ni las pistas
            l=(await pide("GET","taller"))["averias"]
            assert [(x["id"],[c["puntos"] for c in x["criterios"]]) for x in l]==[("servicio-parado",[4,4,2])],l
            assert not any(s in json.dumps(l) for s in ("tablon-2024","pista","comprobacion")),l

            # Un intento entero
            assert await pide("GET",R)=={"puesta":False}
            await pide("POST",R+"/comprobar",409)
            assert await pide("POST",R+"/empezar")=={"puesta":True}
            assert await pide("GET",R)=={"puesta":True}
            for como,arreglada,nota in (("rota",False,0),("a mano",False,8),("otra página",False,6),("arreglada",True,10)):
                e.como=como
                r=await pide("POST",R+"/comprobar")
                assert (r["arreglada"],r["propuesta"],r["dudas"])==(arreglada,nota,0),(como,r)
                assert ["pista" in x for x in r["criterios"]]==[x["pasa"] is not True for x in r["criterios"]],r
                assert "salida" not in json.dumps(r),r
            await pide("POST",R+"/empezar")
            assert e.como=="rota"
            assert await pide("DELETE",R)=={"puesta":False} and e.como is None

            # Si no queda rota, se quita y se dice
            for rompe in ("arreglada","a mano",1,5):
                e.pon(rompe=rompe)
                await pide("POST",R+"/empezar",409)
                assert e.hechos==["romper","limpiar"] and e.como is None,(rompe,e.hechos,e.como)
            # Lo ajeno no se toca, y lo que no se puede tampoco se limpia
            for como,rompe in (("ajeno","rota"),(None,4),(None,75)):
                e.pon(como,rompe)
                await pide("POST",R+"/empezar",409)
                assert e.hechos==["romper"] and e.como==como,(e.hechos,e.como)
            e.pon("rota",limpia=5)
            assert "restáuralo" in (await pide("DELETE",R,409))["error"]

            # Quién no puede y qué escritorios no valen: no se llega a tocar ninguno
            e.pon("arreglada")
            for rol,codigo in (("luis",404),(None,401)):
                for metodo,ruta in (("GET",R),("POST",R+"/empezar"),("POST",R+"/comprobar"),("DELETE",R)):
                    await pide(metodo,ruta,codigo,rol)
            await pide("GET","taller",401,None)
            await pide("GET","taller/no-existe/ana",404)
            await pide("GET","taller/servicio-parado/nada",404)
            for i in ("win","plantilla","apagado"):
                d=await pide("POST",f"taller/servicio-parado/{i}/empezar",409)
                assert i!="apagado" or "Inicia" in d["error"],d
            assert e.hechos==[],e.hechos

            # Una cosa cada vez en cada escritorio
            e.pon()
            e.pausa=threading.Event()
            uno=asyncio.create_task(pide("POST",R+"/empezar"))
            for _ in range(500):
                if e.hechos:
                    break
                await asyncio.sleep(.01)
            # El agente de mentira está parado dentro: lo demás se rechaza sin llamarle
            for metodo,ruta in (("POST",R+"/comprobar"),("DELETE",R),("GET",R)):
                await pide(metodo,ruta,409)
            e.pausa.set()
            assert await uno=={"puesta":True}

            # Si el escritorio corta a medias, se dice y queda libre
            e.pon("rota")
            e.corta=True
            assert (await pide("GET",R,409))["error"]
            e.corta=False
            assert await pide("GET",R)=={"puesta":True}

        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT name FROM sqlite_master WHERE (name LIKE '%taller%' OR name LIKE '%averia%') AND tbl_name<>'averias'").fetchall()
            que=[x[1] for x in registro(db) if "avería" in x[1]]
        assert [x.split()[0] for x in que]==["Pone","Pone","Quita","Pone"],que
        assert not any(x in " ".join(que) for x in ("nota","10")),que

        # En un examen no se rompe ni se quita nada
        with closing(sqlite3.connect(datos/"portal.db")) as db, db:
            db.execute("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)")
            db.execute("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','ana',4,'E',9e9,'dentro')")
        e.pon("rota")
        async with rust(datos) as base:
            async with aiohttp.ClientSession(headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["alumno"]}) as c:
                for metodo,ruta in (("POST",R+"/empezar"),("DELETE",R)):
                    async with c.request(metodo,f"{base}/api/{ruta}",**({"json":{}} if metodo=="POST" else {})) as r:
                        assert r.status==409,(metodo,ruta,r.status,await r.text())
        assert e.hechos==[],e.hechos

        # Los guiones se entienden y solo borran rutas enteras
        assert sorted(e.guiones)==["limpiar","puesta","romper"]
        for x,texto in e.guiones.items():
            borra=[l for l in texto.splitlines() if l.split()[:1]==["rm"] or "; rm " in l]
            assert len(borra)==3 and not any(c in l.split("rm ",1)[1] for l in borra for c in "$*?`"),(x,borra)
            if shutil.which("sh"):
                p=subprocess.run(["sh","-n"],input=texto.encode(),capture_output=True)
                assert (p.returncode,p.stderr)==(0,b""),(x,p.stderr)


asyncio.run(main())
