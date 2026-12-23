"""Compara la entrada con un directorio LDAP: reparto, contraseñas vacías, inyección, certificados, freno, solo externos y vincular."""
import asyncio
import json
from pathlib import Path
import tempfile
import uuid

from externos_base import CLAVE, pareja
from pruebas.servicios import Ldap, autoridad

BASE = Ldap.BASE


def ajustes(sim, ca, **mas):
    return {**dict(servidor="127.0.0.1", puerto=sim.puerto, cifrado="ldaps", ca=ca, cuenta=sim.SERVICIO[0], base=BASE, alta=True, recalcular=True, rol="", grupo_atributo="departmentNumber",
                   reglas=[dict(valor="alumnado", rol="alumno"), dict(valor="cn=profes,ou=grupos," + BASE, rol="docente", grupo="Claustro")]), **mas}


async def entra(p, usuario, clave, estado):
    """La misma entrada en los dos, desde un navegador nuevo."""
    async def f(x):
        n = x.nuevo()
        r = await n.pide("POST", "entrar", dict(usuario=usuario, clave=clave))
        assert r.status == estado, (usuario, x.base, r.status, r.cuerpo)
        yo = await n.quien()
        assert bool(yo) == (estado == 200), yo
        return await x.ve(r), yo and {k: yo[k] for k in ("id", "usuario", "nombre", "rol", "grupo")}
    return (await p.dos(f, usuario))[1]


async def reparto(p, sim):
    yo = await entra(p, "ana", "clave de ana", 200)
    assert (yo["usuario"], yo["rol"], yo["grupo"]) == ("ana", "alumno", "SMX 1A")
    yo = await entra(p, "BRUNO", "clave de bruno", 200)
    assert (yo["usuario"], yo["rol"], yo["grupo"]) == ("bruno", "docente", "Informática")
    await entra(p, "clara", "clave de clara", 403)                          # sin grupo que le dé rol
    bruno = next(e for dn, e in sim.gente.items() if "bruno" in dn)
    antes, bruno["memberOf"] = bruno["memberOf"], ["cn=alumnado,ou=grupos," + BASE]
    assert (await entra(p, "bruno", "clave de bruno", 200))["rol"] == "alumno"
    bruno["memberOf"] = antes
    assert (await entra(p, "bruno", "clave de bruno", 200))["rol"] == "docente"
    # Con el mismo nombre que una cuenta de aquí, no se juntan
    sim.poner("admin", "clave de otra", "Otra", ["cn=alumnado,ou=grupos," + BASE])
    yo = await entra(p, "admin", "clave de otra", 200)
    assert (yo["usuario"], yo["rol"]) == ("admin2", "alumno")
    assert (await entra(p, "admin", CLAVE, 200))["rol"] == "admin"
    assert sim.binds and all(b[3] for b in sim.binds), "alguna contraseña ha viajado sin cifrar"


async def denegado(p, sim):
    personales = lambda: [b for b in sim.binds if b[0].startswith("uid=")]
    n = len(personales())
    for i, mala in enumerate(("", None, "clave de ana\0", 7, ["x"], "x" * 1025)):
        await entra(p, f"vacia{i}", mala, 401)
    for mala in ("", "\0", None):
        await entra(p, "ana", mala, 401)
    assert len(personales()) == n, "se ha preguntado al directorio con la contraseña vacía"
    for u in ("*", "a*", "ana)(uid=*", "*)(objectClass=*", "ana)(|(uid=*", "\\2a", "x\0", "x)(|(uid=ana"):
        await entra(p, u, "clave de ana", 401)
    assert len(personales()) == n, "un nombre raro ha encontrado a alguien"
    # Con el de antes son cinco fallos: a esperar
    for _ in range(4):
        await entra(p, "clara", "mal", 401)
    n = len(sim.binds)
    await entra(p, "clara", "clave de clara", 429)
    assert len(sim.binds) == n


async def estados(p, ids):
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": True, "texto": "Volvemos a las diez."})
    await entra(p, "ana", "clave de ana", 503)
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": False})
    await p.admin("POST", f"personas/{ids}", {"activa": False})
    await entra(p, "ana", "clave de ana", 401)
    await p.admin("POST", f"personas/{ids}", {"activa": True})
    await p.admin("POST", "acceso/ajustes/local", {"activo": False})
    await entra(p, "ana", "clave de ana", 200)
    await entra(p, "admin", CLAVE, 200)
    await p.admin("POST", "acceso/ajustes/local", {"activo": True})


async def vincular(p, sim, ca):
    sim.poner("dora", "clave de dora", "Dora", ["cn=alumnado,ou=grupos," + BASE])
    d = dict(nombre="Centro", activo=True, ajustes=ajustes(sim, ca, alta=False))
    await p.proveedor("ldap", d)
    await entra(p, "dora", "clave de dora", 403)

    async def f(x):
        n, visto = x.nuevo("admin"), []
        ruta, bien = "acceso/vincular/" + x.ids["ldap"], dict(clave=CLAVE, usuario=" dora ", clave_externa="clave de dora")
        for quien, d, estado in ((x.nuevo(), bien, 401), (n, {**bien, "clave": "mal"}, 403), (n, {**bien, "clave_externa": ""}, 403), (n, {**bien, "clave_externa": "mal"}, 403),
                                 (n, {**bien, "usuario": "*"}, 403), (n, bien, 200), (n, bien, 409)):
            r = await quien.pide("POST", ruta, d)
            assert r.status == estado, (x.base, d, r.status, r.cuerpo)
            visto.append(await x.ve(r))
        return visto
    await p.dos(f)
    # La última cuenta de administración no baja de rol
    yo = await entra(p, "dora", "clave de dora", 200)
    assert (yo["id"], yo["rol"]) == (1, "admin")


async def certificados(p, sim, ca, ajeno, falso):
    """La contraseña no sale hacia un servidor sin comprobar."""
    await p.proveedor("ldap", dict(nombre="Centro", activo=True, secreto="x", ajustes=ajustes(ajeno, ca)))
    await entra(p, "ana", "clave de ana", 503)
    assert not ajeno.binds
    otro, ca_nombre = falso
    await p.proveedor("ldap", dict(nombre="Centro", activo=True, secreto="x", ajustes=ajustes(otro, ca_nombre)))
    await entra(p, "ana", "clave de ana", 503)
    assert not otro.binds
    # Uno caído no impide probar el siguiente, ni entrar con la contraseña de aquí
    await p.proveedor("segundo", dict(tipo="ldap", nombre="Segundo", activo=True, secreto=sim.SERVICIO[1], ajustes=ajustes(sim, ca, atributo_id="objectGUID", base_grupos="ou=grupos," + BASE, atributo_grupos="nada")))
    ana = next(iter(sim.gente))
    sim.gente["cn=alumnado,ou=grupos," + BASE] = {"objectClass": ["groupOfNames"], "cn": ["alumnado"], "member": [ana]}
    yo = await entra(p, "ana", "clave de ana", 200)
    assert yo["usuario"] == "ana2", yo                                      # otro proveedor, otra identidad
    await entra(p, "admin", CLAVE, 200)
    await entra(p, "elsa", "mal", 503)                                      # nadie la reconoce y uno no contesta


async def probar():
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        ctx, ca = autoridad(t / "ca")
        ctx2, _ = autoridad(t / "ca2")
        ctx3, ca3 = autoridad(t / "ca3", ("ldap.otro.test",))
        sims = [await Ldap(c, True).abrir() for c in (ctx, ctx2, ctx3)]
        sim, ajeno, otro = sims
        try:
            async with pareja() as p:
                await p.proveedor("ldap", dict(tipo="ldap", nombre="Centro", activo=True, secreto=sim.SERVICIO[1], ajustes=ajustes(sim, ca)))
                await reparto(p, sim)
                await denegado(p, sim)
                await estados(p, 5)
                await vincular(p, sim, ca)
                await certificados(p, sim, ca, ajeno, (otro, ca3))
            externos = [x[1] for x in p.tablas["identidades"]]
            assert str(uuid.uuid5(uuid.NAMESPACE_DNS, "ana")) in externos, externos
            assert [x for x in p.tablas["plazos"] if x[0] == "Centro"], json.dumps(p.tablas["plazos"])
        finally:
            for s in sims:
                await s.cerrar()


if __name__ == "__main__":
    asyncio.run(probar())
