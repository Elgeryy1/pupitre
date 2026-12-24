"""Frente a Python: preguntar al directorio por la cuenta de antes al cambiar de forma de entrar."""
import asyncio
from pathlib import Path
import tempfile

from entrar_ldap import BASE, ajustes
from externos_base import pareja
from pruebas.servicios import Ldap, autoridad


async def nueva(p, usuario):
    """Entra por primera vez en los dos y devuelve un navegador de cada uno, con la mudanza pendiente."""
    navegadores = []
    for x in p.lados:
        n = x.nuevo()
        r = await n.pide("POST", "entrar", dict(usuario=usuario, clave="clave de " + usuario))
        assert r.status == 200, (x.base, usuario, r.status, r.cuerpo)
        navegadores.append(n)
    return dict(zip(p.lados, navegadores))


async def pide(p, quien, usuario, clave, estado):
    async def f(x):
        r = await quien[x].pide("POST", "acceso/mudanza/anterior", dict(usuario=usuario, clave=clave))
        assert r.status in estado, (x.base, usuario, r.status, r.cuerpo)
        return await x.ve(r)
    return await p.dos(f, usuario)


async def probar():
    with tempfile.TemporaryDirectory() as t:
        ctx, ca = autoridad(Path(t) / "ca")
        sim = await Ldap(ctx, True).abrir()
        grupo = ["cn=alumnado,ou=grupos," + BASE]
        for u in ("dora", "eva", "fede"):
            sim.poner(u, "clave de " + u, u.title(), grupo)
        try:
            async with pareja() as p:
                centro = lambda **mas: dict(tipo="ldap", nombre="Centro", activo=True, secreto=sim.SERVICIO[1], ajustes=ajustes(sim, ca, **mas))
                await p.proveedor("ldap", centro())
                await nueva(p, "ana")                       # la cuenta de antes
                await nueva(p, "fede")
                await p.proveedor("ldap", centro(mudanza=True))
                dora, eva = await nueva(p, "dora"), await nueva(p, "eva")
                await pide(p, dora, "ana", "mal", (403,))
                await pide(p, dora, "nadie", "clave de nadie", (403,))
                await pide(p, dora, "clara", "clave de clara", (403,))       # la conoce el directorio, pero no tiene cuenta
                await pide(p, dora, "dora", "clave de dora", (409,))
                await p.proveedor("ldap", centro(mudanza=True, puerto=1))
                for _ in range(6):                          # sin directorio no se sabe: no cuenta como fallo
                    await pide(p, dora, "ana", "clave de ana", (502, 503))
                await p.proveedor("ldap", centro(mudanza=True))
                await pide(p, eva, "ana", "clave de ana", (200,))
                await pide(p, eva, "ana", "clave de ana", (409,))
                await pide(p, dora, "ana", "clave de ana", (403, 409))       # la de ana ha quedado desactivada
                for _ in range(5):
                    await pide(p, dora, "fede", "mal", (403, 429))
                await pide(p, dora, "fede", "clave de fede", (429,))
        finally:
            await sim.cerrar()


if __name__ == "__main__":
    asyncio.run(probar())
