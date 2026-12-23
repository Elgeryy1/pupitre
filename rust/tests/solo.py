"""Exclusión de portales, versión y operación completa con rollback del registro."""
import asyncio
from contextlib import closing
import json
import sqlite3
import aiohttp
from solo_base import ROLES, MARCA, arrancar, rust, portales, igual, registro, web

async def rechaza(datos,causa,modo="solo"):
    p=await arrancar(datos,modo)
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
        def cambiar(sql):
            with closing(sqlite3.connect(ruta)) as db:
                db.executescript(sql)
        cambiar("PRAGMA application_id=0")
        await rechaza(datos,"marca de pruebas")
        cambiar(f"PRAGMA application_id={MARCA}; PRAGMA user_version=6")
        await rechaza(datos,"esquema")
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

asyncio.run(probar())
