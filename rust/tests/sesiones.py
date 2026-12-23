"""Mismas cookies y misma SQLite, con una marca de prueba para detectar una delegación accidental."""
import hashlib
import time
import aiohttp
from vdi import web


async def comparar(base, srv, p, admin):
    a = p.a
    ficha = next(x.value for x in admin.cookie_jar if x.key == "vdi_sesion")
    usuario, _ = a.crear_persona("ana", "Ana", "A", "alumno", cifrada="externa$$")
    profe, _ = a.crear_persona("leo", "Leo", "A", "docente", cifrada="externa$$")
    a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
    a.crear_persona("mia", "Mia", "", "docente", cifrada="externa$$", categoria="otra")
    ana, leo = a.abrir_sesion(usuario), a.abrir_sesion(profe)
    cuenta = "/api/acceso/sesion"
    docentes = "/api/docentes"

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async def igual(ruta, valor, estado, python=False, **extra):
            cab = {"Cookie":"vdi_sesion=" + valor, **extra}
            directo = await cliente.get(srv.make_url(ruta), headers=cab)
            rust = await cliente.get(base + ruta, headers=cab)
            assert directo.status == rust.status == estado, (ruta, directo.status, rust.status)
            assert ("X-Prueba-Python" in rust.headers) == python, ruta
            for nombre in (*web.CABECERAS, "Content-Type", "Cache-Control"):
                assert rust.headers[nombre] == directo.headers[nombre], nombre
            x, y = await directo.json(), await rust.json()
            if estado == 200 and ruta == cuenta:
                for k in ("fin", "quedan"):
                    assert abs(x.pop(k)-y.pop(k)) <= 1
            assert x == y, (ruta, x, y)
            return x

        antes = a.todos("SELECT * FROM sesiones ORDER BY huella")
        assert (await igual(cuenta, ficha, 200))["renovable"]
        assert not (await igual(cuenta, ana, 200))["renovable"]
        await igual(cuenta, "falsa", 401)
        # Una galleta ajena con cualquier byte no anula la nuestra; la nuestra ilegible no cede el sitio.
        await igual(cuenta, f"{ficha}; otra=ñ", 200)
        await igual(cuenta, f"mala; otra=ñ; vdi_sesion={ficha}", 200)
        await igual(cuenta, f"{ficha}; otra=ñ; vdi_sesion=ñ", 401)
        await igual(cuenta, ficha, 401, **{web.MARCA: "errónea"})
        await igual(cuenta, ficha, 403, **{"Sec-Fetch-Site":"cross-site"})
        await igual(cuenta, ficha, 401, python=True, Authorization="Bearer pup_invalida")
        assert await igual(docentes, leo, 200) == [{"id":1, "nombre":"Jefa", "grupo":""}]
        assert len(await igual(docentes, ficha, 200)) == 2
        await igual(docentes, ana, 403)
        dos = f'"{ficha}"; vdi_sesion={ana}'
        await igual(docentes, dos, 403)
        incompleta = f"{ficha}; vdi_sesion"
        await igual(docentes, incompleta, 401)
        await igual(docentes, incompleta, 200, **{web.MARCA:web.marca(ficha)})
        await igual(cuenta, f"{ficha}; vdi_sesion=", 401)
        await igual(docentes, dos, 200, **{web.MARCA:web.marca(ficha)})
        assert a.todos("SELECT * FROM sesiones ORDER BY huella") == antes
        a.ajustar("condiciones", {"activas":True, "version":3, "texto":"Lee esto"})
        await igual(cuenta, ana, 403)
        a.ajustar("condiciones", {"activas":False, "version":3, "texto":""})
        a.ajustar("mantenimiento", {"global":False,"categorias":["general"],"texto":"Volvemos pronto."})
        await igual(cuenta, leo, 401)
        await igual(cuenta, ficha, 200)
        a.ajustar("mantenimiento", {"global":False,"categorias":[],"texto":""})
        a.hacer("UPDATE personas SET cambiar=1 WHERE id=?", usuario)
        await igual(cuenta, ana, 403)
        volver = a.abrir_sesion(1)
        a.hacer("INSERT INTO suplencias VALUES(?,1,?)", hashlib.sha256(ana.encode()).hexdigest(), hashlib.sha256(volver.encode()).hexdigest())
        await igual(cuenta, ana, 200)
        a.hacer("UPDATE personas SET activa=0 WHERE id=1")
        await igual(cuenta, ana, 401)
        a.hacer("UPDATE personas SET activa=1 WHERE id=1")
        a.hacer("UPDATE sesiones SET caduca=? WHERE persona=?", time.time()-2, profe)
        await igual(docentes, leo, 401)
        a.cerrar_sesion(ana)
        await igual(cuenta, volver, 401)
        await igual(cuenta, ana, 401)
        a.hacer("PRAGMA user_version=6")
        try:
            await igual(cuenta, ficha, 200, python=True)
            assert a.uno("PRAGMA user_version")["user_version"] == 6
        finally:
            a.hacer("PRAGMA user_version=5")
