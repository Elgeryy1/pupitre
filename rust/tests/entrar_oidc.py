"""Compara la entrada con OpenID Connect: ida, vuelta, galletas, ataques al id_token, registro y vincular."""
import asyncio
import json
import time

from yarl import URL

from externos_base import CLAVE, final, pareja
from pruebas.servicios import Oidc


async def ida(x, n, prov="oidc"):
    """Hasta la dirección de vuelta, sin abrirla."""
    r = await n.abre(f"/api/acceso/ir/{x.ids[prov]}")
    return (await n.abre(r.headers["Location"])).headers["Location"]


async def entra(x, n=None, prov="oidc"):
    n = n or x.nuevo()
    return await n.abre(await ida(x, n, prov)), n


async def casa(p, esperado, que=""):
    async def f(x):
        r, n = await entra(x)
        assert r.headers["Location"] == esperado, (que, x.base, r.headers["Location"])
        yo = await n.quien()
        assert bool(yo) == (esperado == "/"), (que, yo)
        return await x.ve(r), yo and {k: yo[k] for k in ("id", "usuario", "nombre", "rol", "grupo", "categoria")}
    return await p.dos(f, que)


async def ida_y_vuelta(p, o):
    async def f(x):
        n = x.nuevo()
        n.poner("vdi_sesion", "puesta-por-otro")
        r = await n.abre(f"/api/acceso/ir/{x.ids['oidc']}?next=https://malo.test&RelayState=//malo.test")
        assert r.status == 303 and "malo.test" not in r.headers["Location"]
        visto = [await x.ve(r)]
        vuelta = URL((await n.abre(r.headers["Location"])).headers["Location"])
        # Sin state, con otro o desde otro navegador no se entra
        for q in ({**vuelta.query, "state": "otro"}, {k: v for k, v in vuelta.query.items() if k != "state"}):
            r = await n.abre(vuelta.with_query(q))
            assert r.headers["Location"] == "/#entrada/caducado"
            visto.append(await x.ve(r))
        otro = x.nuevo()
        r = await otro.abre(vuelta)
        assert r.headers["Location"] == "/#entrada/caducado" and not await otro.quien()
        assert (await n.abre(vuelta)).headers["Location"] == "/#entrada/caducado", "gastada también para quien empezó"
        # Bien, y una sola vez
        vuelta = await ida(x, n)
        r = await n.abre(vuelta)
        assert r.headers["Location"] == "/" and n.galleta("vdi_sesion") != "puesta-por-otro" and not n.galleta("vdi_ida")
        visto += [await x.ve(r), (await n.quien())["usuario"], await final(await n.abre(vuelta))]
        # Un código gastado en otra ida, la de otro emisor, la de otro proveedor, cancelada o sin código
        nueva = URL(await ida(x, n))
        visto.append(await final(await n.abre(nueva.update_query(code=URL(vuelta).query["code"]))))
        visto.append(await final(await n.abre(URL(await ida(x, n)).update_query(iss="https://malo.test"))))
        visto.append(await final(await n.abre((await ida(x, n)).replace(x.ids["oidc"], x.ids["otro"]))))
        for cambio in ({"error": "x"}, {"code": ""}, {"code": "x" * 4097}):
            visto.append(await final(await n.abre(URL(await ida(x, n)).update_query(cambio))))
        assert [v[0] for v in visto[-6:]] == ["/#entrada/" + m for m in ("proveedor", "caducado", "caducado", "cancelado", "cancelado", "cancelado")], visto
        for ruta in ("vuelta/x?state=a&error=//malo.test", "fin?f=//malo.test", "fin", "ir/..%2f..%2fmalo.test", "ir/nada"):
            r = await n.abre("/api/acceso/" + ruta)
            assert r.headers["Location"].startswith("/#entrada/")
            visto.append(await x.ve(r))
        r = await n.abre(f"/api/acceso/ir/{x.ids['oidc']}", headers={"Host": "malo.test"})
        assert "malo.test" not in r.headers["Location"]
        r = await n.abre(f"/api/acceso/ir/{x.ids['oidc']}", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"})
        assert r.status == 403
        return visto
    await p.dos(f)


async def ataques(p, o):
    t = int(time.time())
    casos = {
        "otra audiencia": dict(datos=dict(aud="otra-app")), "varias sin azp": dict(datos=dict(aud=["pupitre", "otra"])), "azp ajeno": dict(datos=dict(aud=["pupitre", "otra"], azp="otra")),
        "azp ajeno con una": dict(datos=dict(azp="otra")),
        "otro emisor": dict(datos=dict(iss="https://malo.test")), "caducado": dict(datos=dict(exp=t - 3600, iat=t - 7200)), "caducado hace poco": dict(datos=dict(exp=t - 600, iat=t - 1200)), "sin caducidad": dict(quitar=["exp"]), "futuro": dict(datos=dict(iat=t + 7200)),
        "sin nonce": dict(quitar=["nonce"]), "otro nonce": dict(datos=dict(nonce="x")), "nonce raro": dict(datos=dict(nonce=["x"])), "sin sub": dict(quitar=["sub"]), "at_hash": dict(datos=dict(at_hash="x")),
        "alg none": dict(firma="none"), "HS256 con la pública": dict(firma="HS256"), "otra clave": dict(otra_clave=True), "kid desconocido": dict(otra_clave=True, kid="k9"),
    }
    antes = {**o.quien}
    o.quien = {**o.quien, "sub": "atacante", "preferred_username": "mal"}
    for nombre, mal in casos.items():
        o.mal = mal
        await casa(p, "/#entrada/permiso", nombre)
    o.quien = {k: v for k, v in antes.items() if k != "groups"}
    o.mal = dict(yo=dict(sub="9", groups=["profes"]))
    await casa(p, "/#entrada/permiso", "userinfo de otra persona")
    o.quien, o.mal = antes, {}


async def identidad(p, o):
    """El enlace es por «sub», nunca por correo ni por usuario."""
    antes = {**o.quien}
    o.quien |= {"email": "otra@centro.test", "preferred_username": "admin", "name": "X", "groups": []}
    _, yo = await casa(p, "/")
    assert yo["usuario"] == "eva" and yo["rol"] == "alumno"
    o.quien = {"sub": "2002", "email": "eva@centro.test", "email_verified": True, "name": "Falsa", "preferred_username": "admin"}
    _, yo = await casa(p, "/")
    assert yo["usuario"] == "admin2" and yo["rol"] == "alumno"
    o.quien = antes
    aj = {**ajustes(o), "dominios": "centro.test"}
    await p.proveedor("oidc", dict(nombre="Centro", activo=True, ajustes=aj))
    for cambio in (dict(email="eva@otro.test"), dict(email="eva@centro.test.malo.test"), dict(email="x@malo.test,eva@centro.test", email_verified=False), dict(email_verified=False), dict(email_verified="si")):
        o.quien = {**antes, **cambio}
        await casa(p, "/#entrada/permiso", cambio)
    o.quien = antes
    await casa(p, "/")


async def estados(p):
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": True})
    await casa(p, "/#entrada/mantenimiento")
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": False})
    await p.admin("POST", "personas/5", {"activa": False})
    await casa(p, "/#entrada/inactiva")
    await p.admin("POST", "personas/5", {"activa": True})
    await casa(p, "/")


async def registro(p, o):
    antes = {**o.quien}
    o.quien = {**o.quien, "sub": "3003", "preferred_username": "nora", "name": "Nora Vidal", "email": "nora@centro.test"}
    await p.proveedor("oidc", dict(nombre="Centro", activo=True, ajustes={**ajustes(o), "alta": False}))
    for x in p.lados:
        r = await x.admin.pide("POST", "acceso/inscripciones", dict(grupo="SMX 1A", rol="docente", dias=1, maximo=1))
        x.clave = json.loads(r.cuerpo)["clave"]

    async def f(x):
        r, n = await entra(x)
        assert r.headers["Location"] == "/#registro/externo" and not await n.quien()
        visto = [await x.ve(r)]
        for quien, ruta, d in ((n, "acceso/registro/mirar", {}), (x.nuevo(), "acceso/registro", dict(externo=True, nombre="X")), (n, "acceso/registro", dict(externo=True)), (n, "acceso/registro", dict(externo=True))):
            visto.append(await x.ve(await quien.pide("POST", ruta, {"clave": x.clave, **d})))
        assert [v[0] for v in visto] == [303, 200, 409, 200, 404], visto
        yo = await n.quien()
        assert (yo["usuario"], yo["rol"], yo["grupo"]) == ("nora", "docente", "SMX 1A") and not n.galleta("vdi_alta")
        return visto
    await p.dos(f)
    o.quien = antes
    await p.proveedor("oidc", dict(nombre="Centro", activo=True, ajustes=ajustes(o)))


async def vincular(p, o):
    o.quien = {**o.quien, "sub": "4004"}

    async def f(x):
        n, visto = x.nuevo("admin"), []
        ruta = "acceso/vincular/" + x.ids["oidc"]
        for quien, r, d in ((x.nuevo(), ruta, {}), (n, "acceso/vincular/nada", dict(clave=CLAVE)), (n, ruta, dict(clave="mal")), (n, ruta, dict(clave=CLAVE))):
            r = await quien.pide("POST", r, d)
            visto.append(await x.ve(r))
        assert [v[0] for v in visto] == [401, 404, 403, 200], visto
        # Otro navegador no puede acabar esta ida
        vuelta = (await n.abre(json.loads(r.cuerpo)["ir"])).headers["Location"]
        assert (await x.nuevo().abre(vuelta)).headers["Location"] == "/#entrada/caducado"
        for esperado in ("/#vinculada", "/#entrada/ocupada"):
            r = await n.pide("POST", ruta, dict(clave=CLAVE))
            r = await n.abre((await n.abre(json.loads(r.cuerpo)["ir"])).headers["Location"])
            assert r.headers["Location"] == esperado, r.headers["Location"]
            visto.append(await x.ve(r))
        r, otro = await entra(x)
        assert (await otro.quien())["id"] == 1
        return visto
    await p.dos(f)


def ajustes(o):
    return dict(emisor=o.url, cliente=o.cliente, alta=True, recalcular=True, mudanza=True, rol="alumno", campo_grupos="groups", reglas=[dict(valor="profes", rol="docente", grupo="ASIX")])


async def probar():
    o = await Oidc().abrir()
    try:
        async with pareja() as p:
            d = dict(tipo="oidc", nombre="Centro", activo=True, secreto=o.secreto, ajustes=ajustes(o))
            await p.proveedor("oidc", d)
            await p.proveedor("otro", {**d, "nombre": "Otro"})
            await ataques(p, o)
            await ida_y_vuelta(p, o)
            await identidad(p, o)
            await estados(p)
            await registro(p, o)
            await vincular(p, o)
        assert p.tablas["identidades"] and p.tablas["docencia"] and p.tablas["plazos"], p.tablas
        assert not [x for x in p.tablas["personas"] if x[0].startswith("mal")]
    finally:
        await o.cerrar()


if __name__ == "__main__":
    asyncio.run(probar())
