"""Exclusión de portales, versión y operación completa con rollback del registro."""
import asyncio
from contextlib import closing
import json
import sqlite3
import aiohttp
from solo_base import ROLES, MARCA, arrancar, rust, portales, igual, registro, web

async def rechaza(datos,causa,modo="solo",**opciones):
    p=await arrancar(datos,modo,**opciones)
    try:
        salida,fallo=await asyncio.wait_for(p.communicate(),8)
        assert p.returncode!=0 and not salida and causa in fallo.decode(), (salida,fallo)
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()

async def probar():
    async with portales() as (a,original,datos,sesiones):
        ruta=datos/"portal.db"
        await rechaza(datos,"PUPITRE_MODO","otra")
        await rechaza(datos,"bucle local",escucha="0.0.0.0")
        def cambiar(sql):
            with closing(sqlite3.connect(ruta)) as db:
                db.executescript(sql)
        cambiar("PRAGMA application_id=0")
        await rechaza(datos,"marca de pruebas")
        cambiar(f"PRAGMA application_id={MARCA}; PRAGMA user_version=6")
        await rechaza(datos,"versión más nueva")
        cambiar("PRAGMA user_version=5")
        with web.en_uso(datos):
            await rechaza(datos,"otro portal")
        with closing(sqlite3.connect(ruta)) as db:
            db.execute("SELECT count(*) FROM personas").fetchone()
            await rechaza(datos,"exclusiva")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with rust(datos) as base:
                await rechaza(datos,"otro portal")
                try:
                    with web.en_uso(datos):
                        raise AssertionError("El portal de Python ha obtenido el bloqueo.")
                except web.NoArranca:
                    pass
                assert (await cliente.get(base+"/")).status==200
                for metodo in ("GET","POST","DELETE"):
                    r=await cliente.request(metodo,base+"/api/desconocida")
                    assert r.status==501 and "modo solo" in (await r.json())["error"]
                fechas={"fechas":["2027-01-03","2026-12-24","2027-01-03"]}
                h={"Cookie":"vdi_sesion="+sesiones["admin"]}
                url=base+"/api/festivos"
                for extra in ({},{"Origin":"http://otro.test"},{"Origin":base,"Sec-Fetch-Site":"cross-site"}):
                    assert (await cliente.post(url,headers=h|extra,json=fechas)).status==403
                h["Origin"]=base
                assert (await cliente.post(url,headers=h,data="{}")).status==415
                assert (await cliente.post(url,headers=h,json={"x":"x"*262144})).status==413
                for rol in (*ROLES,None):
                    await igual(cliente,original,base,sesiones,rol,"POST","festivos",fechas,
                                200 if rol=="admin" else 403 if rol else 401)
                    await igual(cliente,original,base,sesiones,rol,"GET","horarios")
                for malo in [None,"ayer",["2025-02-29"],[42],["2026-01-01"]*201]:
                    await igual(cliente,original,base,sesiones,"admin","POST","festivos",{"fechas":malo},400)
            def verificar():
                with closing(sqlite3.connect(ruta)) as db:
                    valor=db.execute("SELECT valor FROM ajustes WHERE clave='festivos'").fetchone()[0]
                    assert json.loads(valor)==a.ajuste("festivos")==["2026-12-24","2027-01-03"]
                    assert registro(db)==registro(a.db),(registro(db),registro(a.db))
                    assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            verificar()
            cambiar("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END")
            async with rust(datos) as base:
                h["Origin"]=base
                r=await cliente.post(base+"/api/festivos",headers=h,json={"fechas":[]})
                assert r.status==500 and "fallo de prueba" not in await r.text()
            verificar()

async def identidad():
    def preparar(a):
        a.ajustar("condiciones", {"activas":True,"version":2,"texto":"Prueba"})
        a.hacer("UPDATE personas SET cambiar=1,motivo_clave='pedida' WHERE rol='alumno'")
        a.hacer("UPDATE personas SET activa=0 WHERE rol='gestor'")
    async with portales(preparar) as (_,original,datos,sesiones):
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with rust(datos) as base:
                for rol in (*ROLES,None):
                    await igual(cliente,original,base,sesiones,rol,"GET","yo",estado=200)
                h={"Cookie":"vdi_sesion="+sesiones["admin"]+"; vdi_sesion="+sesiones["docente"]}
                for marca in ("distinta",web.marca(sesiones["admin"])):
                    h["X-Pupitre-Sesion"]=marca
                    py=await (await cliente.get(original+"/api/yo",headers=h)).json()
                    rs=await (await cliente.get(base+"/api/yo",headers=h)).json()
                    assert py==rs
                assert (await cliente.post(base+"/api/salir",headers=h,json={})).status==403
                await igual(cliente,original,base,sesiones,"admin","GET","docentes",estado=200)
                for rol in (*ROLES,None):
                    await igual(cliente,original,base,sesiones,rol,"POST","salir",{},200)
            async with rust(datos) as base:
                for rol in ROLES:
                    await igual(cliente,original,base,sesiones,rol,"GET","docentes",estado=401)
            with closing(sqlite3.connect(datos/"portal.db")) as db:
                assert not db.execute("SELECT 1 FROM sesiones").fetchone()
                assert not db.execute("SELECT 1 FROM accesos WHERE hasta IS NULL").fetchone()

async def fallo_salida():
    async with portales() as (_,original,datos,sesiones):
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            db.executescript("""
                INSERT INTO plazos(huella,fin,salida) SELECT huella,caduca,'{}' FROM sesiones
                    WHERE persona=(SELECT id FROM personas WHERE rol='docente');
                CREATE TRIGGER rechazo BEFORE UPDATE ON accesos BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END;
            """)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with rust(datos) as base:
                for rol,estado in (("admin",500),("docente",500)):
                    h={"Origin":base,"Cookie":"vdi_sesion="+sesiones[rol]}
                    async with cliente.post(base+"/api/salir",headers=h,json={}) as r:
                        assert r.status==estado and "Set-Cookie" not in r.headers
            async with rust(datos) as base:
                for rol in ("admin","docente"):
                    yo=await igual(cliente,original,base,sesiones,rol,"GET","yo",estado=200)
                    assert yo["persona"]["rol"]==rol

asyncio.run(fallo_salida())
asyncio.run(probar())
asyncio.run(identidad())
