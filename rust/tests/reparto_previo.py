"""Antes de repartir: la vista previa dice lo que luego se crea, no escribe nada y no cuenta lo que no se puede ver."""
import asyncio
from contextlib import asynccontextmanager, closing
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile

import aiohttp
from despliegues import GRUPO, PIEZA, Motor, crudo, despliegue, escritorio, gente, persona
from practicas_solo import TRES, practica
from solo_base import portales, rust

LLENO=Path(tempfile.gettempdir())/f"pupitre-lleno-{os.getpid()}"
os.environ["VDI_PRUEBA_LLENO"]=str(LLENO)


def montaje(a):
    gente(a)
    # Sec es del grupo C, sin sitio; baja está en A, desactivada; libre no puede tener ninguno en marcha.
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/C',?)",'{"escritorios":0}')
    a.hacer("INSERT INTO cuotas VALUES('persona','6',?)",'{"marcha":0}')
    despliegue(a,"d1",piezas=("z",))
    despliegue(a,"d2",dueno=7,para=(("persona","4"),))
    despliegue(a,"d6",para=(("persona","4"),("persona","5")))
    a.hacer("UPDATE personas SET activa=0 WHERE id=5")
    escritorio(a,"uno",4,"d1","d1z")
    a.hacer("INSERT INTO despliegue_para VALUES('d1','sin','8')")
    practica(a,"p1",3,TRES,"debian13xfce")


def foto(datos):
    """Toda la base y todos los archivos, menos los de SQLite y lo que la limpieza apunta por su cuenta."""
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        tablas=[t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name") if t!="desuso_usos"]
        base={t:sorted(map(repr,db.execute(f'SELECT * FROM "{t}"'))) for t in tablas}
    archivos={str(p.relative_to(datos)):hashlib.sha256(p.read_bytes()).hexdigest() for p in datos.rglob("*")
              if p.is_file() and not p.name.startswith("portal.db") and p.suffix not in (".json",".llave")}
    return base,archivos


def fuera(p):
    return sorted((x["nombre"],x["motivo"]) for x in p["fuera"])


class Portal:
    """El portal retiene la base en exclusiva: para mirarla o tocarla hay que pararlo."""
    def __init__(self,cliente,datos,sesiones):
        self.cliente,self.datos,self.sesiones=cliente,datos,sesiones

    async def abrir(self):
        self.proceso=rust(self.datos)
        self.base=await self.proceso.__aenter__()

    async def cerrar(self):
        await self.proceso.__aexit__(None,None,None)

    async def fila(self,sql,*v):
        await self.cerrar()
        with closing(sqlite3.connect(self.datos/"portal.db")) as db:
            with db:
                res=db.execute(sql,v).fetchall()
        await self.abrir()
        return res

    async def creados(self,despliegue,antes=()):
        return sorted(q for i,q in await self.fila("SELECT id,dueno FROM escritorios WHERE despliegue=?",despliegue) if i not in antes)

    async def pedir(self,ruta,d,rol="docente",s=None):
        estado,x=await crudo(self.cliente,self.base,self.sesiones,rol,"POST",ruta,d)
        assert s is None or estado==s,(ruta,rol,d,estado,x)
        return x

    async def mirar(self,accion,d,i="",rol="docente",s=200):
        """La vista previa, comprobando que no cambia nada."""
        await self.cerrar()
        antes=foto(self.datos)
        await self.abrir()
        x=await self.pedir("reparto/previa",dict(accion=accion,id=i,datos=d),rol,s)
        await self.cerrar()
        despues=foto(self.datos)
        await self.abrir()
        for t in antes[0]:
            assert antes[0][t]==despues[0][t],(accion,t,antes[0][t],despues[0][t])
        assert antes==despues,(accion,antes[1],despues[1])
        return x


@asynccontextmanager
async def portal(cliente,preparar=montaje):
    async with portales(preparar,Motor()) as (_,_,datos,sesiones):
        p=Portal(cliente,datos,sesiones)
        await p.abrir()
        try:
            yield p
        finally:
            await p.cerrar()


NUEVO=dict(nombre="Clase",para=[GRUPO],piezas=[PIEZA],encender=True)


async def clase(cliente):
    async with portal(cliente) as p:
        v=await p.mirar("crear",NUEVO)
        assert (v["escritorios"],v["personas"],v["ram"])==(2,2,2048),v
        assert [x["nombre"] for x in v["reciben"]]==["Alumno","Libre"],v
        assert [n for n,_ in fuera(v)]==["Baja","Sec"],v
        assert dict(fuera(v))["Baja"]=="Su cuenta está desactivada." and "el grupo C" in dict(fuera(v))["Sec"],v
        assert v["encender"]["pueden"]==1 and [x["nombre"] for x in v["encender"]["no"]]==["Libre"],v
        assert "en marcha" in v["encender"]["no"][0]["motivo"],v
        # Mirar dos veces dice lo mismo.
        assert await p.mirar("crear",NUEVO)==v
        x=await p.pedir("despliegues",{**NUEVO,"sello":v["sello"]},s=201)
        assert x["hechos"]==v["escritorios"] and x["distinto"] is False,x
        assert await p.creados(x["id"])==[4,6],x
        assert sorted(x["fallos"])==[f"Sec: {dict(fuera(v))['Sec']}"],(x,v)
        parados=await p.fila("SELECT dueno,aviso FROM escritorios WHERE despliegue=? AND estado='apagado'",x["id"])
        assert parados==[(6,v["encender"]["no"][0]["motivo"])],parados
        assert await p.fila("SELECT datos FROM despliegue_piezas WHERE despliegue=?",x["id"])==[("{}",)]
        # Sin sello, la respuesta es la de siempre.
        y=await p.pedir("despliegues",{**NUEVO,"nombre":"Otra","encender":False},s=201)
        assert sorted(y)==["fallos","hechos","id"],y


async def cambia(cliente):
    async with portal(cliente) as p:
        v=await p.mirar("crear",NUEVO)
        await p.fila("UPDATE personas SET activa=0 WHERE id=6")
        x=await p.pedir("despliegues",{**NUEVO,"sello":v["sello"]},s=201)
        assert x["distinto"] is True and x["hechos"]==1,x
        # También si son los mismos en número pero no las personas.
        v=await p.mirar("crear",NUEVO)
        await p.fila("UPDATE personas SET activa=0 WHERE id=4")
        await p.fila("UPDATE personas SET activa=1 WHERE id=6")
        x=await p.pedir("despliegues",{**NUEVO,"sello":v["sello"]},s=201)
        assert x["distinto"] is True and x["hechos"]==v["escritorios"]==1,(x,v)


async def permisos(cliente):
    async with portal(cliente) as p:
        await p.mirar("crear",NUEVO,rol="alumno",s=403)
        async with cliente.post(p.base+"/api/reparto/previa",headers={"Origin":p.base},json=dict(accion="crear",datos=NUEVO)) as r:
            assert r.status==401
        # Se niega lo mismo que se negaría al repartir, con las mismas palabras.
        for d,s in (({**NUEVO,"para":[persona(5)]},400),({**NUEVO,"para":[dict(con="grupo",valor="general/B")]},400),
                    ({**NUEVO,"piezas":[{**PIEZA,"plantilla":"nada"}]},400),({**NUEVO,"nombre":""},400)):
            v=await p.mirar("crear",d,s=s)
            assert v==await p.pedir("despliegues",d,s=s),(d,v)
        for accion,i,s in (("anadir","d2",404),("faltan","d2",404),("pieza","d2",404),("faltan","nada",404),("practica","nada",404),("borrar","d1",400),("faltan","",404)):
            await p.mirar(accion,{},i,s=s)
        await p.mirar("pieza",{**PIEZA,"id":"d1z"},"d1",s=400)
        for d in (None,[],"x"):
            await p.pedir("reparto/previa",dict(accion="crear",datos=d),s=400)
        # De quien no alcanza ni tiene nada allí no se cuenta nada.
        v=await p.mirar("faltan",{},"d6")
        assert v["fuera"]==[] and [x["nombre"] for x in v["reciben"]]==["Alumno"],v
        v=await p.mirar("faltan",{},"d6",rol="admin")
        assert fuera(v)==[("Ajena","Su cuenta está desactivada.")],v
        # El máximo de quien reparte impide todo, y se dice igual.
        await p.fila("INSERT INTO cuotas VALUES('persona','3',?)",'{"en_despliegue":1}')
        v=await p.mirar("crear",NUEVO,s=409)
        assert v==await p.pedir("despliegues",NUEVO,s=409) and "máximo en cada despliegue" in v["error"],v


async def existentes(cliente):
    async with portal(cliente) as p:
        antes=[i for i, in await p.fila("SELECT id FROM escritorios")]
        v=await p.mirar("faltan",{},"d1")
        assert [x["nombre"] for x in v["reciben"]]==["Libre"],v
        assert dict(fuera(v))=={"Alumno":"Ya tiene el suyo.","Baja":"Su cuenta está desactivada.",
            "Sec":"Se quitó del despliegue: para dárselo, añádelo por su nombre."},v
        assert [x["nombre"] for x in v["fuera"] if x["tiene"]]==["Alumno"],v
        x=await p.pedir("despliegues/d1/faltan",dict(sello=v["sello"]),s=200)
        assert x["distinto"] is False and x["hechos"]==1 and await p.creados("d1",antes)==[6],x
        v=await p.mirar("anadir",dict(para=[GRUPO]),"d1")
        assert v["escritorios"]==0 and dict(fuera(v))["Libre"]=="Ya tiene el suyo.",v
        antes=[i for i, in await p.fila("SELECT id FROM escritorios")]
        # A quien no alcanza no lo puede nombrar, ni mirando ni repartiendo.
        await p.mirar("anadir",dict(para=[persona(8)]),"d1",s=400)
        v=await p.mirar("anadir",dict(para=[persona(8)]),"d1",rol="gestor")
        assert v["escritorios"]==0 and "el grupo C" in v["fuera"][0]["motivo"],v
        await p.fila("DELETE FROM cuotas WHERE ambito='limite-grupo'")
        x=await p.pedir("despliegues/d1/anadir",dict(para=[persona(8)],sello=v["sello"]),"gestor",200)
        assert x["distinto"] is True and x["hechos"]==1 and await p.creados("d1",antes)==[8],x
        antes=[i for i, in await p.fila("SELECT id FROM escritorios")]
        otra={**PIEZA,"nombre":"Segundo"}
        v=await p.mirar("pieza",otra,"d1")
        assert v["escritorios"]==3 and v["reciben"][0]["escritorios"]==["Segundo"],v
        x=await p.pedir("despliegues/d1/pieza",{**otra,"sello":v["sello"]},s=200)
        assert x["distinto"] is False and await p.creados("d1",antes)==[4,6,8],x


async def practicas(cliente):
    async with portal(cliente) as p:
        d=dict(para=[GRUPO],ram=1024,cpu=1,red="aislada")
        v=await p.mirar("practica",d,"p1")
        assert v["escritorios"]==2 and [n for n,_ in fuera(v)]==["Baja","Sec"],v
        x=await p.pedir("practicas/p1/repartir",{**d,"sello":v["sello"]},s=201)
        assert x["distinto"] is False and x["hechos"]==2,x
        assert await p.fila("SELECT count(*) FROM practica_repartos")==[(1,)]
        # En los de un despliegue que ya existe no se crea nada: no hay qué mirar.
        await p.mirar("practica",dict(despliegue="d1"),"p1",s=400)


async def servidor(cliente):
    """Sin sitio en disco no se crea; sin memoria se crean, pero no se pueden iniciar todos."""
    async with portal(cliente) as p:
        LLENO.touch()
        try:
            v=await p.mirar("crear",NUEVO)
            assert v["escritorios"]==0 and v["reciben"]==[],v
            assert "sin sitio en el disco" in dict(fuera(v))["Alumno"],v
            x=await p.pedir("despliegues",{**NUEVO,"sello":v["sello"]},s=201)
            assert x["distinto"] is False and x["hechos"]==0,x
        finally:
            LLENO.unlink()
    os.environ["VDI_RAM_MAX"]="1500"
    try:
        async with portal(cliente,gente) as p:
            v=await p.mirar("crear",NUEVO)
            assert v["escritorios"]==3 and v["encender"]["pueden"]==1,v
            assert all("No queda memoria" in x["motivo"] for x in v["encender"]["no"]),v
            x=await p.pedir("despliegues",{**NUEVO,"sello":v["sello"]},s=201)
            assert x["distinto"] is False and await p.fila("SELECT count(*) FROM escritorios WHERE despliegue=? AND estado='listo'",x["id"])==[(1,)],x
    finally:
        del os.environ["VDI_RAM_MAX"]


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        for prueba in (clase,cambia,permisos,existentes,practicas,servidor):
            await prueba(cliente)
            print("bien",prueba.__name__)


if __name__=="__main__":
    asyncio.run(principal())
