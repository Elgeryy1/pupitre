"""Entrada real por HTTP y compatibilidad en ambos sentidos con el almacén de Python."""
import asyncio
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
import time

import aiohttp
from solo_base import ROLES, igual, portales, registro, rust, web
from autonomo import preparar
from vdi.almacen import cifrar, coincide

CLAVE = "Contraseña de prueba 🐝"


async def pedir(cliente, base, ruta, d, estado, ficha=None):
    h = {"Origin": base}
    if ficha:
        h["Cookie"] = "vdi_sesion=" + ficha
    async with cliente.post(base+"/api/"+ruta, headers=h, json=d) as r:
        v = await r.json()
        assert r.status == estado, (ruta, r.status, estado)
        if estado != 200:
            assert not r.cookies and "error" in v
        return r.cookies, v


async def instalar(cliente):
    with tempfile.TemporaryDirectory() as t:
        datos, _ = await preparar(Path(t))
        ruta = datos / "portal.db"
        codigo = datos / "codigo-instalacion"
        with closing(sqlite3.connect(ruta)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            assert codigo.stat().st_mode & 0o777 == 0o600
            d = dict(codigo=codigo.read_text().strip(), usuario="Jefa", nombre="Jefa", clave=CLAVE)
            await pedir(cliente, base, "configurar", d, 500)
            assert codigo.is_file()
        with closing(sqlite3.connect(ruta)) as db:
            for tabla in ("personas", "sesiones", "accesos", "plazos", "registro"):
                assert not db.execute(f"SELECT 1 FROM {tabla}").fetchone()
            db.executescript("DROP TRIGGER rechazo")
        async with rust(datos) as base:
            g, v = await pedir(cliente, base, "configurar", d, 200)
            assert not codigo.exists()
            primera = g["vdi_sesion"].value
            assert v == {"ok": True, "marca": web.marca(primera)}
            await pedir(cliente, base, "configurar", d, 409)
            g, v = await pedir(cliente, base, "entrar", dict(usuario=" JEFA ", clave=CLAVE), 200, primera)
            ficha = g["vdi_sesion"].value
            assert ficha != primera and v["marca"] == web.marca(ficha)
            assert g["vdi_sesion"]["httponly"] and g["vdi_sesion"]["samesite"] == "Strict"
            assert g["vdi_equipo"]["path"] == "/api/entrar"
            assert g["vdi_sesion"]["max-age"] == "43200"
        with closing(sqlite3.connect(ruta)) as db:
            assert coincide(CLAVE, db.execute("SELECT clave FROM personas").fetchone()[0])
            sello = json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='sello_equipos'").fetchone()[0])
            assert g["vdi_equipo"].value == "1."+hmac.digest(sello.encode(), b"1", "sha256").hex()
            assert db.execute("SELECT huella FROM sesiones").fetchall() == [(hashlib.sha256(ficha.encode()).hexdigest(),)]
            assert db.execute("SELECT direccion,hasta IS NULL FROM accesos ORDER BY n").fetchall() == [("127.0.0.1",0),("127.0.0.1",1)]
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        async with rust(datos) as base:
            for f, estado in ((primera,401),(ficha,200)):
                r = await cliente.get(base+"/api/docentes", headers={"Cookie":"vdi_sesion="+f})
                assert r.status == estado
                await r.read()


async def acceso(cliente):
    def cuentas(a):
        a.hacer("UPDATE personas SET clave=?", cifrar(CLAVE))
        a.hacer("UPDATE personas SET activa=0 WHERE usuario='gestor'")
        a.ajustar("sesion", {"horas":8,"inactiva":15})
        a.hacer("INSERT INTO plazos(huella,fin) SELECT huella,caduca FROM sesiones")
    async with portales(cuentas) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            for u, clave, estado in (("gestor",CLAVE,401),("nadie",CLAVE,401),("docente","mal",401)):
                await igual(cliente,original,base,sesiones,None,"POST","entrar",dict(usuario=u,clave=clave),estado)
            g, _ = await pedir(cliente,base,"entrar",dict(usuario="docente",clave=CLAVE),200)
            ficha = g["vdi_sesion"].value
            assert g["vdi_sesion"]["max-age"] == "28800"
            await pedir(cliente,base,"acceso/sesion/seguir",dict(clave="mal"),403,ficha)
            renovada, v = await pedir(cliente,base,"acceso/sesion/seguir",dict(clave=CLAVE),200,ficha)
            assert renovada["vdi_sesion"].value == ficha and renovada["vdi_sesion"]["max-age"] == "28800"
            assert 28795 <= v["fin"] <= 28800
            for f in (None, ficha):
                _, v = await pedir(cliente,base,"acceso/sesion",{},200 if f else 401,f)
                if f:
                    assert 895 <= v["quedan"] <= 900 and 28795 <= v["fin"] <= 28800
            await igual(cliente,original,base,sesiones,"docente","POST","acceso/sesion/seguir",dict(clave="mal"),403)
            for rol in (*ROLES,None):
                await igual(cliente,original,base,sesiones,rol,"GET","acceso/entrada",estado=200)
                await igual(cliente,original,base,sesiones,rol,"POST","acceso/ajustes/sesion",
                            dict(horas=8,inactiva=0),200 if rol=="admin" else 401 if rol in ("gestor",None) else 403)
            for campo,d,estado in [
                ("sesion",dict(horas=True,inactiva=20),400), ("sesion",dict(horas=8,inactiva=9),400),
                ("local",dict(activo=False),409),("local",dict(activo=True),200),
                ("condiciones",dict(activas=True,texto=""),400),
                ("condiciones",dict(activas=True,texto=" Uno\r\nDos "),200),
                ("mantenimiento",dict(categorias=["no-existe"]),400),
            ]:
                await igual(cliente,original,base,sesiones,"admin","POST","acceso/ajustes/"+campo,d,estado)
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=403)
            for n in (2,1):
                await igual(cliente,original,base,sesiones,"alumno","POST","acceso/condiciones",dict(version=n),409 if n==2 else 200)
            await igual(cliente,original,base,sesiones,"alumno","GET","cuota",estado=200)
            await igual(cliente,original,base,sesiones,"admin","POST","acceso/ajustes/mantenimiento",
                        {"global":True,"texto":"Volvemos pronto"},200)
            await igual(cliente,original,base,sesiones,"alumno","GET","yo",estado=200)
            await igual(cliente,original,base,sesiones,None,"GET","acceso/entrada",estado=200)
            for url in (original,base):
                _, v = await pedir(cliente,url,"entrar",dict(usuario="alumno",clave=CLAVE),503)
                assert v == {"error":"Volvemos pronto"}
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert [x for x in registro(db) if x[1]!="Entra"] == registro(a.db)
            assert db.execute("SELECT COUNT(*) FROM plazos").fetchone()[0] == 5
            db.execute("UPDATE sesiones SET caduca=?", (time.time()-1,))
            db.commit()
        async with rust(datos) as base:
            await pedir(cliente,base,"acceso/sesion",{},401,ficha)
            await pedir(cliente,base,"acceso/sesion/seguir",dict(clave=CLAVE),401,ficha)


async def aula(cliente):
    def preparar_aula(a):
        guardada=cifrar(CLAVE)
        for i in range(16):
            a.crear_persona(f"persona{i}",f"Persona {i}","A","alumno",cifrada=guardada)
    async with portales(preparar_aula) as (_,_,datos,_):
        async with rust(datos) as base:
            for n in (1,8,16):
                inicio=time.monotonic()
                respuestas=await asyncio.gather(*(pedir(cliente,base,"entrar",dict(usuario=f"persona{i}",clave=CLAVE),200)
                                                 for i in range(n)))
                assert len({g["vdi_sesion"].value for g,_ in respuestas})==n
                print(f"{n} entradas simultáneas en {time.monotonic()-inicio:.2f} s")
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT COUNT(*) FROM registro WHERE que='Entra'").fetchone()==(25,)


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await instalar(cliente)
        await acceso(cliente)
        await aula(cliente)


asyncio.run(probar())
