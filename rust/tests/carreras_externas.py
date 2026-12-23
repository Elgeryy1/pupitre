"""Lo que pasa mientras se habla con el proveedor: la base queda libre, y al volver se comprueba todo otra vez."""
import asyncio
import json

import entrar_ldap
import entrar_oidc
from externos_base import CLAVE, pareja
from pruebas.servicios import Ldap, Oidc

SUYA = "otra bien larga y ficticia"


class Lento(Oidc):
    """Antes de dar la ficha hace lo que se le diga."""
    antes = None

    async def token(self, r):
        if self.antes:
            hacer, self.antes = self.antes, None
            await hacer()
        return await super().token(r)


async def oidc(x, o):
    d = dict(nombre="Centro", activo=True, ajustes=entrar_oidc.ajustes(o))

    async def cambia(cuerpo):
        r = await x.admin.pide("POST", "acceso/proveedores/" + x.ids["oidc"], cuerpo)
        assert r.status == 200, r.cuerpo

    async def libre():
        # Si la base siguiera cogida, esto no contestaría nunca y se agotaría el plazo.
        assert await x.nuevo("alumno").quien()
        assert (await x.admin.pide("GET", "estado")).status == 200
    o.antes = libre
    r, n = await entrar_oidc.entra(x)
    assert r.headers["Location"] == "/" and not o.antes
    eva = (await n.quien())["id"]
    # El proveedor cambia o se apaga mientras contesta
    for nuevo in ({**d, "activo": False}, {**d, "ajustes": {**d["ajustes"], "dominios": "otro.test"}}):
        o.antes = lambda: cambia(nuevo)
        r, n = await entrar_oidc.entra(x)
        assert r.headers["Location"] == "/#entrada/proveedor" and not await n.quien(), r.headers["Location"]
        await cambia(d)
    # La misma vuelta dos veces a la vez: entra una
    n = x.nuevo()
    vuelta = await entrar_oidc.ida(x, n)
    galleta = {"Cookie": "vdi_ida=" + n.galleta("vdi_ida")}
    fin = await asyncio.gather(*(x.nuevo().abre(vuelta, headers=galleta) for _ in range(6)))
    assert sorted(r.headers["Location"] for r in fin) == ["/"] + ["/#entrada/caducado"] * 5
    # Dos primeras entradas de la misma persona a la vez: una sola cuenta
    o.quien = {**o.quien, "sub": "77", "preferred_username": "pau"}
    entradas = await asyncio.gather(*(entrar_oidc.entra(x) for _ in range(4)))
    assert {r.headers["Location"] for r, _ in entradas} == {"/"} and len({(await n.quien())["id"] for _, n in entradas}) == 1
    # A quien se desactiva a medio vincular no se le vincula nada
    nueva = await x.admin.pide("POST", "personas", dict(usuario="leo", nombre="Leo", grupo="A", rol="alumno"))
    leo, n = json.loads(nueva.cuerpo), x.nuevo()
    for ruta, d in (("entrar", dict(usuario="leo", clave=leo["clave"])), ("clave", dict(actual=leo["clave"], nueva=SUYA))):
        r = await n.pide("POST", ruta, d)
        assert r.status == 200, (ruta, r.cuerpo)
    r = await n.pide("POST", "acceso/vincular/" + x.ids["oidc"], dict(clave=SUYA))
    vuelta = (await n.abre(json.loads(r.cuerpo)["ir"])).headers["Location"]

    async def desactiva():
        assert (await x.admin.pide("POST", f"personas/{leo['id']}", {"activa": False})).status == 200
    o.quien, o.antes = {**o.quien, "sub": "88", "preferred_username": "leo"}, desactiva
    r = await n.abre(vuelta)
    assert r.headers["Location"] == "/#entrada/inactiva", r.headers["Location"]
    ajustes = json.loads((await x.admin.pide("GET", "acceso/ajustes")).cuerpo)
    assert ajustes["proveedores"][0]["personas"] == 2 and eva


class Pausado(Ldap):
    """Se queda a medias en cada consulta hasta que se le deja seguir."""
    async def _cliente(self, lee, escribe):
        self.llegan.release()
        await self.sigue.wait()
        await super()._cliente(lee, escribe)


async def ldap(x):
    sim = Pausado()
    sim.llegan, sim.sigue = asyncio.Semaphore(0), asyncio.Event()
    await sim.abrir()
    try:
        d = dict(tipo="ldap", nombre="Centro", activo=True, secreto=sim.SERVICIO[1], ajustes=entrar_ldap.ajustes(sim, "", cifrado="no"))
        r = await x.admin.pide("POST", "acceso/proveedores", d)
        assert r.status == 201, r.cuerpo
        i = json.loads(r.cuerpo)["id"]
        # Más esperando al directorio que contraseñas a la vez: la de administración se calcula igual
        esperan = [asyncio.create_task(x.nuevo().pide("POST", "entrar", dict(usuario=u, clave="clave de " + u))) for u in ("ana", "bruno", "clara", "dani")]
        for _ in range(4):
            await asyncio.wait_for(sim.llegan.acquire(), 10)
        r = await x.nuevo().pide("POST", "entrar", dict(usuario="admin", clave=CLAVE))
        assert r.status == 200, r.cuerpo
        assert not any(t.done() for t in esperan)
        r = await x.admin.pide("POST", "acceso/proveedores/" + i, {**d, "nombre": "Cambiado"})
        assert r.status == 200, r.cuerpo
        sim.sigue.set()
        estados = [(await t).status for t in esperan]
        assert estados == [503, 503, 503, 401], estados
        assert (await x.nuevo().pide("POST", "entrar", dict(usuario="ana", clave="clave de ana"))).status == 200
    finally:
        await sim.cerrar()


async def probar():
    o = await Lento().abrir()
    try:
        async with pareja() as p:
            x = p.lados[1]              # solo Rust: Python no vuelve a comprobarlo todo
            r = await x.admin.pide("POST", "acceso/proveedores", dict(tipo="oidc", nombre="Centro", activo=True, secreto=o.secreto, ajustes=entrar_oidc.ajustes(o)))
            x.ids["oidc"] = json.loads(r.cuerpo)["id"]
            await oidc(x, o)
            await ldap(x)
            p.comparar = False
    finally:
        await o.cerrar()


if __name__ == "__main__":
    asyncio.run(probar())
