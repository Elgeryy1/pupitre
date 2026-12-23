"""Vista previa y aplicación de los CSV de personas en copias aisladas."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from solo_base import igual, portales, registro, rust
from vdi.almacen import coincide

ALTAS=("\ufeffUsuario;Nombre;Grupo;Rol;Categoría;Grupos secundarios;extra\r\n"
       ";Ana Gil;a;;;Taller|Robótica;1\r\n;Ana Gil;G2;alumnado;General;;\r\nprofe;Pep;;profesorado;;;\r\n"
       "alumno;Ya;;;;;\r\njefe;Jefe;;admin;;;\r\nMAL USUARIO;X;;;;;\r\nprofe;Otro;;;;;\r\n;Zoe;;;Otra;;\r\n"
       ";;A;;;;\r\nlisto;L;;jefazo;;;\r\n;李;robotica;;;;\r\n")
CAMBIOS=("usuario;nombre;grupo;rol;activa;secundarios\nana.gil;Ana;;docente;;\nana.gil.2;;a;;no;Taller\n"
         "nadie;X;;;;\nadmin;X;;;;\ngestor;X;;;;\nprofe;;;gestor;;\nprofe;Otro;;;;\n")


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.crear_persona("ajena","Ajena","A","alumno",categoria="otra",cifrada="externa$$")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/B',?)",'{"personas":1}')


async def alta(cliente,url,sesiones,texto,estado=201):
    h={"Origin":url,"Cookie":"vdi_sesion="+sesiones["gestor"]}
    async with cliente.post(url+"/api/personas/csv",headers=h,json=dict(texto=texto,crear=True)) as r:
        assert r.status==estado,r.status
        return await r.json()


async def probar(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            async def comparar(texto,cambios=False,aplicar=False,estado=200,rol="gestor"):
                ruta="personas/csv"+("/cambios" if cambios else "")
                return await igual(cliente,original,base,sesiones,rol,"POST",ruta,dict(texto=texto,aplicar=aplicar),estado)
            await comparar(ALTAS,estado=403,rol="docente")
            for t in ("","hola","nombre\n"+"Ana\n"*201,'nombre\n"Ana',"nombre,name\nA,B",7,"nombre\n\n"):
                await comparar(t,estado=400)
            await comparar(ALTAS)
            await comparar(ALTAS,rol="admin")
            await comparar("nombre;grupo\nA;B\nB;B")
            await comparar("nombre;usuario\nPrueba;ajena\nHola;admin")
            py,rs=[await alta(cliente,url,sesiones,ALTAS) for url in (original,base)]
            claves={f["usuario"]:f["clave"] for f in rs["creadas"]}
            for res in (py,rs):
                for f in res["creadas"]:
                    del f["clave"]
            assert py==rs and len(claves)==4,(py,rs)
            await comparar(ALTAS)
            assert not (await alta(cliente,base,sesiones,ALTAS))["creadas"]
            await comparar(CAMBIOS,True)
            await comparar("usuario;categoria;activa;rol\nalumno;Otra;;\ndocente;;tal;\nana.gil;;;admin",True)
            r=await comparar(CAMBIOS,True,True)
            assert r["hechos"]==2
            await comparar("usuario;grupo\nana.gil;B\nana.gil.2;B",True,True)
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert registro(db)==registro(a.db)
            for sql in ("SELECT id,usuario,nombre,grupo,rol,categoria,cambiar,activa FROM personas ORDER BY id",
                        "SELECT persona,grupo FROM secundarios ORDER BY 1,2"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)]
            for u,clave in claves.items():
                assert coincide(clave,db.execute("SELECT clave FROM personas WHERE usuario=?",[u]).fetchone()[0])


async def fallo(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            await alta(cliente,base,sesiones,"nombre\nUna\nOtra",500)
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["gestor"]}
            async with cliente.post(base+"/api/personas/csv/cambios",headers=h,json=dict(texto="usuario;activa\nalumno;no",aplicar=True)) as r:
                assert r.status==500
        async with rust(datos) as base:
            await igual(cliente,original,base,sesiones,"gestor","GET","personas",estado=200)
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=200)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await probar(cliente)
        await fallo(cliente)


asyncio.run(principal())
