"""Lo que un despliegue deja hacer al alumnado: restaurar, guardar puntos y crear enlaces, por todas las vías."""
import asyncio
import hashlib
from contextlib import closing
import sqlite3
import time

import aiohttp
from pantalla_solo import Cruda
from solo_base import portales, rust

SESIONES = {}
CLAVE = "pup_todo_de_ana_1111"


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("otro", "Otro", "", "docente", cifrada="externa$$")      # 5
    SESIONES["ajeno"] = a.abrir_sesion(5)
    SESIONES["ana"] = a.abrir_sesion(4)
    a.hacer("INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(1,4,'Guion',?,'1111','todo',?,?)",
            hashlib.sha256(("api:" + CLAVE).encode()).hexdigest(), time.time(), time.time() + 3600)
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Redes',3,'general',1)")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z','d','Puesto','debian13xfce',1024,1,'aislada',1)")
    a.hacer("INSERT INTO despliegue_para VALUES('d','persona','4')")
    for ident, despliegue, pieza, creador in (("repartido", "d", "z", 3), ("suyo", None, None, 4)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,despliegue,pieza,version)"
                " VALUES(?,?,4,?,'debian13xfce',?,?,1024,1,'aislada','apagado',1,'linux',?,?,1)",
                ident, ident, creador, ident, "vdi-" + ident, despliegue, pieza)


def tabla(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


def poner(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        db.execute(sql)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        sesiones.update(SESIONES)

        url, portal = "", None

        async def arrancar():
            nonlocal url, portal
            portal = rust(datos)
            url = await portal.__aenter__()

        async def parar():
            await portal.__aexit__(None, None, None)

        async def mira(sql, escribe=False):
            """El portal tiene la base para él solo: se para, se mira y vuelve."""
            await parar()
            r = tabla(datos, sql) if not escribe else poner(datos, sql)
            await arrancar()
            return r

        async def pedir(quien, metodo, ruta, cuerpo=None, cod=200):
            h = {"Origin": url}
            if quien:
                h["Cookie"] = "vdi_sesion=" + sesiones[quien]
            async with cliente.request(metodo, f"{url}/api/{ruta}", json={} if cuerpo is None and metodo == "POST" else cuerpo, headers=h) as r:
                res = await r.json()
                assert r.status in (cod if isinstance(cod, tuple) else (cod,)), (quien, metodo, ruta, cuerpo, r.status, res)
                return res

        async def editar(quien="docente", cod=200, **permisos):
            return await pedir(quien, "POST", "despliegues/d/editar", dict(nombre="Redes", detalle="", restaurable=True, **permisos) if "restaurable" not in permisos
                               else dict(nombre="Redes", detalle="", **permisos), cod)

        async def escritorio(quien, ident="repartido"):
            return next(e for e in (await pedir(quien, "GET", "estado"))["escritorios"] if e["id"] == ident)

        async def despliegue():
            return (await pedir("docente", "GET", "estado"))["despliegues"][0]

        async def enlace(quien, ident="repartido", cod=201):
            r = await pedir(quien, "POST", f"visores/{ident}/enlace", {"dias": 7}, cod)
            return r.get("ruta", "").partition("#")[2]

        async def vale(ficha, cod=200):
            await pedir(None, "POST", "enlace/ver", {"ficha": ficha}, cod)

        await arrancar()
        if True:
            # De fábrica: restaura y guarda puntos; a lo repartido no le crea enlaces.
            e = await escritorio("ana")
            assert not {"sin_restaurar", "sin_puntos", "con_enlaces"} & {k for k, v in e.items() if v}, e
            d = await despliegue()
            assert not {"sin_puntos", "con_enlaces", "enlaces_alumnado"} & set(d), d
            await enlace("ana", cod=403)
            await enlace("ana", "suyo")
            await pedir("ana", "POST", "discos/repartido/puntos", {"nombre": "antes"}, 202)
            punto = next(p["id"] for p in (await pedir("ana", "GET", "discos/repartido"))["puntos"] if p["nombre"] == "antes")
            await pedir("ana", "POST", "discos/repartido/automaticos", {"cada": "dia"})
            # Quién los cambia: quien gestiona el despliegue y administración.
            await editar("ana", 403, puntos=False)
            await editar("ajeno", 404, puntos=False)
            assert not await mira("SELECT * FROM despliegue_permisos")
            await editar("admin", puntos=True)
            await editar(puntos=False, restaurable=False)

            # Sin puntos ni restaurar: ni por la web, ni con su clave de la API, ni en grupo, ni por el asistente.
            e = await escritorio("ana")
            assert e["sin_puntos"] and e["sin_restaurar"], e
            assert (await despliegue())["sin_puntos"]
            assert await mira("SELECT puntos_auto FROM escritorios WHERE id='repartido'") == [(None,)]
            r = await pedir("ana", "POST", "discos/repartido/puntos", {"nombre": "otro"}, 403)
            assert "docente" in r["error"], r
            await pedir("ana", "POST", "discos/repartido/automaticos", {"cada": "dia"}, 403)
            await pedir("ana", "POST", "escritorios/repartido/restaurar", None, 403)
            await pedir("ana", "POST", f"discos/repartido/puntos/{punto}/volver", None, 403)
            # El alumnado no tiene claves de API: una apuntada a su nombre no entra.
            for ruta, cuerpo in (("discos/repartido/puntos", {"nombre": "api"}), ("escritorios/repartido/restaurar", {}), ("visores/repartido/enlace", {"dias": 1})):
                async with cliente.post(f"{url}/api/{ruta}", json=cuerpo, headers={"Authorization": "Bearer " + CLAVE}) as r:
                    assert r.status in (401, 403), (ruta, r.status, await r.text())
            r = await pedir("ana", "POST", "grupo", {"grupo": "A", "accion": "restaurar"}, (200, 403))
            assert r.get("hechos", 0) == 0, r
            assert await mira("SELECT count(*) FROM puntos WHERE escritorio='repartido'") == [(1,)]
            # Su escritorio propio no cambia, y la docente sigue pudiendo en el repartido.
            await pedir("ana", "POST", "discos/suyo/puntos", {"nombre": "mio"}, 202)
            await pedir("docente", "POST", "discos/repartido/puntos", {"nombre": "docente"}, 202)

            # Enlaces: se permiten, los crea y quita el alumnado, y conviven las reglas del portal.
            await editar(enlaces=True)
            assert (await escritorio("ana"))["con_enlaces"]
            d = await despliegue()
            assert d["con_enlaces"] and d["enlaces_alumnado"] == 0, d
            ficha = await enlace("ana")
            await vale(ficha)
            assert (await despliegue())["enlaces_alumnado"] == 1
            await pedir("ana", "DELETE", "visores/repartido/enlace")
            await vale(ficha, 404)
            await pedir("admin", "POST", "ajustes/visores", {"enlaces": False})
            await enlace("ana", cod=403)
            await pedir("admin", "POST", "ajustes/visores", {"enlaces": True})
            # El de la docente no lo quita el alumnado.
            await pedir("docente", "DELETE", "visores/repartido/enlace")
            de_docente = (await pedir("docente", "POST", "despliegues/d/enlaces", {"dias": 7}))["filas"][0]["enlace"].partition("#")[2]
            await editar(enlaces=False)
            await vale(de_docente)
            await pedir("ana", "DELETE", "visores/repartido/enlace", None, (403, 409))
            await vale(de_docente)

            # Una pantalla abierta con el enlace del alumno, contra un VNC de mentira.
            await mira("UPDATE escritorios SET estado='listo' WHERE id='repartido'", True)
            (datos / "pantallas").mkdir(exist_ok=True)
            vnc = await asyncio.start_unix_server(Cruda().atender, datos / "pantallas" / "repartido")

            # Quitar el permiso anula los del alumnado y corta lo que dependa de ellos; los demás siguen.
            await editar(enlaces=True)
            ficha = await enlace("ana")
            otro = await mira("SELECT huella FROM enlaces WHERE escritorio='suyo'")
            pantalla = await cliente.ws_connect(url + "/api/enlace/pantalla", headers={"Origin": url}, protocols=("binary", "ficha." + ficha))
            saludo = await asyncio.wait_for(pantalla.receive(), 5)
            assert saludo.type == aiohttp.WSMsgType.BINARY, saludo
            await editar(enlaces=False)

            async def fin():
                while (await pantalla.receive()).type not in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    pass

            await asyncio.wait_for(fin(), 10)
            vnc.close()
            await mira("UPDATE escritorios SET estado='apagado' WHERE id='repartido'", True)
            await vale(ficha, 404)
            assert not await mira("SELECT 1 FROM enlaces WHERE escritorio='repartido'")
            assert await mira("SELECT huella FROM enlaces WHERE escritorio='suyo'") == otro
            await enlace("ana", cod=403)
            # Editar sin mandar los permisos los deja como están.
            await editar()
            assert await mira("SELECT puntos,enlaces FROM despliegue_permisos") == [(0, 0)]
            await editar(puntos=True, enlaces=True)
            ficha = await enlace("ana")

            # Corte a mitad: el permiso quedó quitado pero el enlace no se llegó a borrar. No vale igualmente.
            await mira("UPDATE despliegue_permisos SET enlaces=0", True)
            await vale(ficha, 404)
            await pedir("ana", "POST", "discos/repartido/puntos", {"nombre": "tras reinicio"}, 202)
            # Al crear un despliegue se guardan sus permisos.
            r = await pedir("docente", "POST", "despliegues", dict(nombre="Dos", para=[dict(con="persona", valor=4)], puntos=False, enlaces=True,
                            piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="aislada")]), 201)
            assert await mira( f"SELECT puntos,enlaces FROM despliegue_permisos WHERE despliegue='{r['id']}'") == [(0, 1)]
            await parar()
    print("Permisos del alumnado: bien")

asyncio.run(main())
