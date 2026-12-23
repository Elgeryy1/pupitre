"""Ayuda, bienvenida y lo que falta por hacer frente a Python, con las páginas de verdad y con otras mal escritas."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

import aiohttp
from papelera import preparar
from solo_base import Falso, ROLES, igual, portales, registro, rust
from vdi.partes import manual
from vdi.servicio import FABRICA

BIEN="titulo: {t}\npara: {p}\norden: {o}\npantallas: inicio  clase\npalabras: uno; dos ;;\nconsigue: Algo con [Mirar|ojo], {{inicio}}, @entrar y `ls -l`.\n\n1. Uno\n  sigue aquí\n12. Dos [Crear … cuentas]\n\nSi falla\n- No va: haz esto: o lo otro\n    y más\n"
MARCAS="[] [|a] [a|] [a|B] [a|b|c] [a[b] {A} {} { @ @A @-x ` `` `a [sin cerrar {casi @fin-"


def paginas(raiz):
    """Un idioma con páginas cambiadas, nuevas y mal escritas. Las que no valen salen en español."""
    en,otro=raiz/"en",raiz/"vacio"
    en.mkdir()
    otro.mkdir()
    p=lambda t="Hi",r="alumno",o=1: BIEN.format(t=t,p=r,o=o)
    for nombre,texto in dict(
        entrar=p("Get in"), nueva=p(r="docente alumno",o=1), igual=p(r="admin",o=-3), **{"a-b":p(o=2),"a":p(o=2)},
        cr=p().replace("\n","\r\n"), viejo=p().replace("\n","\r"), marcas=p().replace("sigue aquí",MARCAS).replace("haz esto",MARCAS),
        doble=p()+"Si falla\n- Otra: vez\n", espacios=p().replace("orden: 1","orden:   7  ").replace("titulo","  titulo "), repetida="titulo: Antes\n"+p(),
        # Mal escritas
        clave=p(r="jefe"), clave2=p(r="alumno jefe"), nadie=p(r=""), orden=p(o="x"), falta=p().replace("palabras","palabra"), sobra="otra: 1\n"+p(), hueco="\n"+p(),
        suelta=p().replace("1. Uno","Uno"), sinpasos=p().replace("1. Uno\n  sigue aquí\n12. Dos [Crear … cuentas]\n",""), sinfalla=p().split("Si falla")[0], vacia="",
        sindos=p()+"- Sin nada\n", pasotarde=p()+"3. Tarde\n", guion=p().replace("1. Uno","- Uno"), sangria=p().replace("1. Uno","  Uno"), cabeza=p().split("\n\n")[0], punto=p().replace("1. Uno","1.Uno"),
    ).items():
        (en/(nombre+".txt")).write_bytes(texto.encode())
    (en/"roto.txt").write_bytes(b"titulo: \xff\n"+p().encode())
    (en/"nota.md").write_text("no es una página")
    (raiz/"LEEME.txt").write_text("tampoco")


async def leer(cliente):
    with tempfile.TemporaryDirectory() as t:
        raiz=Path(t)
        shutil.copytree(manual.AYUDA,raiz/"ayuda")
        paginas(raiz/"ayuda")
        (raiz/"web").mkdir()
        (raiz/"web"/"index.html").write_text("web")
        antes=manual.AYUDA,manual.cargar.__defaults__
        manual.AYUDA=raiz/"ayuda"
        manual.cargar.__defaults__=(raiz/"ayuda",)
        os.environ["PUPITRE_WEB"]=str(raiz/"web")
        try:
            async with portales() as (_,original,datos,sesiones):
                async with rust(datos) as base:
                    for idioma in ("","?idioma=es","?idioma=en","?idioma=vacio","?idioma=fr","?idioma=","?idioma=en&idioma=es","?otro=en","?idioma=%65n","?idioma=../es"):
                        for rol in ROLES:
                            await igual(cliente,original,base,sesiones,rol,"GET","manual"+idioma,estado=200)
                        for rol in (None,"alumno"):
                            await igual(cliente,original,base,sesiones,rol,"GET","manual/entrada"+idioma,estado=200)
                    l=(await igual(cliente,original,base,sesiones,"admin","GET","manual?idioma=en"))["paginas"]
                    ids={x["id"] for x in l}
                    assert {"nueva","igual","a-b","a","cr","viejo","marcas","doble","espacios","repetida","moodle"}<=ids
                    assert not ids&{"clave","clave2","nadie","orden","falta","sobra","hueco","suelta","sinpasos","sinfalla","vacia","sindos","pasotarde","guion","sangria","cabeza","punto","nota"}
                    assert next(x for x in l if x["id"]=="roto")["titulo"]!="Hi"
        finally:
            manual.AYUDA,manual.cargar.__defaults__=antes
            del os.environ["PUPITRE_WEB"]


async def pendiente(cliente):
    motor=Falso()
    motor.discos|={"vdi-base","vdi-oculta"}
    def inicio(a):
        preparar(a)
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,activa) VALUES('oculta','O','vdi-oculta','lista',0,0)")
        a.hacer("INSERT INTO docencia VALUES(3,'A')")
    with tempfile.TemporaryDirectory() as t:
        async with portales(inicio,motor) as (a,original,datos,sesiones):
            pide=lambda base,*r,**k: igual(cliente,original,base,sesiones,*r,**k)
            async with rust(datos) as base:
                for rol in (None,*ROLES):
                    sin=401 if rol is None else 200
                    await pide(base,rol,"GET","manual",estado=sin)
                    await pide(base,rol,"GET","manual/entrada",estado=200)
                    await pide(base,rol,"GET","manual/pendiente",estado=200 if rol=="admin" else 403 if rol else 401)
                    for d in ({},{"x":1},{}):
                        await pide(base,rol,"POST","manual/bienvenida",d,estado=sin)
                # Sin cuenta, pero no desde otra web
                for sitio,estado in (("cross-site",403),("same-site",403),("same-origin",200)):
                    res=[]
                    for url in (original,base):
                        async with cliente.get(url+"/api/manual/entrada",headers={"Sec-Fetch-Site":sitio}) as r:
                            res.append((r.status,await r.json()))
                    assert res[0]==res[1] and res[0][0]==estado,res
                for r in ("manual","manual/entrada","manual/pendiente"):
                    res=[]
                    for url in (original,base):
                        async with cliente.head(url+"/api/"+r,headers={"Cookie":"vdi_sesion="+sesiones["admin"]}) as x:
                            res.append((x.status,x.headers["Content-Type"]))
                    assert res[0]==res[1] and res[0][0]==200,(r,res)
            # La base es de Rust mientras corre: cada caso se escribe con los dos portales parados
            carpeta=Path(t)/"mis copias"
            carpeta.mkdir()
            senal=carpeta/".copias-de-pupitre"
            def ajustar(**k):
                with closing(sqlite3.connect(datos/"portal.db")) as db:
                    for c,v in k.items():
                        a.ajustar(c,v)
                        db.execute("INSERT INTO ajustes VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",(c,json.dumps(v)))
                    db.commit()
            async def mirar(**espera):
                async with rust(datos) as base:
                    v=await pide(base,"admin","GET","manual/pendiente",estado=200)
                for k,x in espera.items():
                    assert v[k]==x,(k,v)
            await mirar(plantillas=2,propias=1,docentes=1,alumnado=3,copias=dict(activas=False,hecha=False,fallo=False),correo=dict(puesto=False,probado=False))
            for raiz in (datos.parent/"python-copias",datos.parent/"rust-copias"):
                raiz.mkdir(exist_ok=True)
                (raiz/"copia-archivo").write_text("no es una carpeta")
            correo=dict(servidor="smtp.example",puerto=25)
            ajustar(copias=dict(activa=True),copias_ultima=dict(ok=False),correo=correo,correo_probado=dict(correo,puerto=26))
            await mirar(copias=dict(activas=True,hecha=False,fallo=True),correo=dict(puesto=True,probado=False))
            for raiz in (datos.parent/"python-copias",datos.parent/"rust-copias"):
                (raiz/"copia-1").mkdir()
            ajustar(copias_ultima=dict(ok=True),correo_probado=correo)
            await mirar(copias=dict(activas=True,hecha=True,fallo=False),correo=dict(puesto=True,probado=True))
            # Carpeta propia: sin su señal, o si dejó de ser de red, no está conectada
            (carpeta/"copia-2").mkdir()
            ajustar(copias=dict(activa=True,carpeta=str(carpeta),senal="abc"),correo=dict(servidor=""),correo_probado=dict(servidor=""))
            await mirar(copias=dict(activas=True,hecha=False,fallo=False),correo=dict(puesto=False,probado=False))
            senal.write_text("Señal: otra")
            await mirar(copias=dict(activas=True,hecha=False,fallo=False))
            senal.write_text("Señal: abc")
            await mirar(copias=dict(activas=True,hecha=True,fallo=False))
            ajustar(copias=dict(carpeta=str(carpeta),red=True))
            await mirar(copias=dict(activas=False,hecha=False,fallo=False))
            ajustar(copias=dict(carpeta=str(carpeta/"no está")))
            await mirar(copias=dict(activas=False,hecha=False,fallo=False))
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                assert registro(db)==registro(a.db)
                l,py=(bd.execute("SELECT persona,cuando FROM bienvenidas ORDER BY 1").fetchall() for bd in (db,a.db))
                assert [x for x,_ in l]==[1,2,3,4]==[x[0] for x in py] and all(abs(x-time.time())<60 for _,x in l),l
                # Quien ya usaba el portal antes de que hubiera bienvenida, salvo administración
                db.executescript("DELETE FROM bienvenidas; DELETE FROM ajustes WHERE clave='bienvenida_desde'; DELETE FROM accesos WHERE persona=3")
            for _ in range(2):
                async with rust(datos):
                    pass
                with closing(sqlite3.connect(datos/"portal.db")) as db:
                    assert db.execute("SELECT persona FROM bienvenidas ORDER BY 1").fetchall()==[(2,),(4,)]
                    assert abs(json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='bienvenida_desde'").fetchone()[0])-time.time())<60
                    db.execute("INSERT INTO accesos(huella,persona,usuario,nombre,rol,grupo,categoria,desde) SELECT NULL,id,usuario,nombre,rol,grupo,categoria,1 FROM personas WHERE id=3")
                    db.commit()
            # Viendo como otra persona no se cierra su bienvenida
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                db.execute("INSERT INTO suplencias(huella,admin,volver) SELECT s.huella,1,(SELECT huella FROM sesiones WHERE persona=1) FROM sesiones s WHERE persona=3")
                db.commit()
            async with rust(datos) as base:
                async with cliente.post(base+"/api/manual/bienvenida",headers={"Origin":base,"Cookie":"vdi_sesion="+sesiones["docente"]},json={}) as r:
                    assert r.status==403,await r.text()
    assert FABRICA=="debian13xfce"


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await leer(cliente)
        await pendiente(cliente)


asyncio.run(principal())
