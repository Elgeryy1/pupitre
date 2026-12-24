"""Avisos que salen solos, que Python no tiene, por HTTP: los caminos del portal que hacen administración, quién ve y
quién cierra cada aviso, y que ni se repiten ni se pierden al reiniciar."""
import asyncio
from contextlib import closing
import os
import sqlite3
import time

import aiohttp
from solo_base import portales, rust
from vdi.acceso_cuentas import huella

os.environ["VDI_PRUEBA_CUIDADO_MS"] = "200"


async def principal(cliente):
    extra = {}

    def antes(a):
        i = a.crear_persona("otra", "Otra", "", "admin", cifrada="externa$$")[0]
        extra["otra"] = a.abrir_sesion(i)
        ahora = time.time()
        a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca) VALUES(?,'guion','abcd',1,?,?)",
                huella("api", "pup_prueba_admin"), time.time(), time.time() + 3600)
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('x','Mates',4,'sin-plantilla','x','vdi-x',1024,1,'aislada','papelera',1)")
        a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('escritorio','x','Mates',4,4,'A',?,?)",
                ahora - 6 * 86400, ahora + 3600)

    async with portales(antes) as (a, _, datos, sesiones):
        sesiones.update(extra)
        proceso, base = None, None

        async def arranca():
            nonlocal proceso, base
            proceso = rust(datos)
            base = await proceso.__aenter__()

        async def para():
            await proceso.__aexit__(None, None, None)

        async def pide(rol, ruta, cuerpo=None, metodo=None, llave=None):
            h = {"Origin": base}
            if llave:
                h["Authorization"] = "Bearer " + llave
            elif rol:
                h["Cookie"] = "vdi_sesion=" + sesiones[rol]
            async with cliente.request(metodo or ("GET" if cuerpo is None else "POST"), base + "/api/" + ruta, headers=h, json=cuerpo) as r:
                return r.status, await r.json()

        async def solos(rol):
            estado, x = await pide(rol, "estado")
            assert estado == 200, (rol, estado, x)
            return {n["tipo"]: n for n in x.get("solos", [])}

        async def hasta(rol, tipo):
            for _ in range(100):
                x = await solos(rol)
                if tipo in x:
                    return x[tipo]
                await asyncio.sleep(0.1)
            raise AssertionError((rol, tipo))

        await arranca()
        try:
            papelera = await hasta("alumno", "papelera")
            assert papelera["titulo"].startswith("«Mates» se borra para siempre "), papelera
            assert "papelera" not in await solos("docente")

            # A mano. Quien lo hace no se avisa a sí mismo; la otra cuenta de administración, sí
            assert await solos("admin") == await solos("otra") == {}
            estado, x = await pide("admin", "personas", {"usuario": "eva", "nombre": "Eva", "rol": "admin"})
            assert estado == 201, (estado, x)
            aviso = (await solos("otra"))["admin"]
            assert "Eva (eva): el " in aviso["texto"] and "por Admin (admin)." in aviso["texto"], aviso
            assert "admin" not in await solos("admin")
            assert "admin" not in await solos("gestor")

            # Ascendiendo a alguien
            docente = next(p for p in (await pide("admin", "personas"))[1] if p["usuario"] == "docente")
            estado, x = await pide("otra", f"personas/{docente['id']}", {"rol": "admin"})
            assert estado == 200, (estado, x)
            aviso = (await solos("admin"))["admin"]
            assert "(docente): el " in aviso["texto"] and "por Otra (otra)." in aviso["texto"], aviso
            assert "(docente)" not in (await solos("otra"))["admin"]["texto"]

            # Por CSV no se hacen cuentas de administración, ni con una clave de API
            estado, x = await pide("admin", "personas/csv", {"texto": "nombre,usuario,rol\nUno,uno,admin", "crear": True})
            assert x["fallos"] and not x["creadas"], (estado, x)
            estado, x = await pide(None, "personas", {"usuario": "robot", "nombre": "Robot", "rol": "admin"}, llave="pup_prueba_admin")
            assert estado == 403, (estado, x)
            assert "Uno" not in (await solos("otra"))["admin"]["texto"]

            # Cada cual cierra lo suyo: cerrar con el número de otro no hace nada, y sin sesión o viendo como otro, tampoco
            de_otra = (await solos("otra"))["admin"]["id"]
            assert (await pide("admin", f"avisos/solos/{de_otra}/visto", {}))[0] == 200
            assert "admin" in await solos("otra")
            assert (await pide(None, f"avisos/solos/{de_otra}/visto", {}))[0] == 401
            alumno = next(p for p in (await pide("admin", "personas"))[1] if p["usuario"] == "alumno")
            async with cliente.post(base + f"/api/personas/{alumno['id']}/ver-como", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}, json={}) as r:
                assert r.status == 200, await r.text()
                marca = r.cookies.get("vdi_sesion")
                vista = marca.value if marca else (await r.json()).get("marca")
            sesiones["viendo"] = vista
            assert "papelera" in await solos("viendo")
            assert (await pide("viendo", f"avisos/solos/{papelera['id']}/visto", {}))[0] == 403
            assert (await pide("admin", "volver", {}))[0] in (200, 401, 404, 409)

            # Cerrado no vuelve, ni tras reiniciar; lo que no se cerró sigue, y una sola vez
            assert (await pide("alumno", f"avisos/solos/{papelera['id']}/visto", {}))[0] == 200
            assert (await pide("alumno", "avisos/solos/correo", {"recibe": False}))[0] == 200
            assert (await pide("admin", "avisos/solos/correo", {"recibe": False}))[0] == 409
            antes_ = (await solos("otra"))["admin"]
            await para()
            await arranca()
            await asyncio.sleep(1)
            assert "papelera" not in await solos("alumno")
            assert (await solos("otra"))["admin"] == antes_
        finally:
            await para()
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT avisos FROM personas WHERE id=4").fetchone() == (0,)
            repes = db.execute("SELECT persona,tipo,clave FROM avisos_solos GROUP BY 1,2,3 HAVING count(*)>1").fetchall()
            assert not repes, repes


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        await principal(c)


if __name__ == "__main__":
    asyncio.run(main())
