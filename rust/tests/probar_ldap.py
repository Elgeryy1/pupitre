"""Compara la consulta administrativa LDAP con el directorio de pruebas."""
import asyncio
from contextlib import asynccontextmanager, closing
from pathlib import Path
import sqlite3
import tempfile
import uuid

import aiohttp
from guardar_proveedor import RUTA, alta, con_secretos
from obligar_correo import pedir
from pruebas.servicios import Ldap, autoridad
from solo_base import ROLES, igual, rust


ALUMNADO = "cn=alumnado,ou=grupos," + Ldap.BASE
DOCENTES = "cn=profes,ou=grupos," + Ldap.BASE
SIN_PERSONA = {"mal": "El directorio responde, pero no encuentra a esa persona (o encuentra a varias)."}
DENEGADA = {"error": "El directorio no acepta la cuenta de servicio."}
TLS_MAL = {"error": "No se puede consultar el directorio del centro. Inténtalo dentro de un momento."}


@asynccontextmanager
async def directorio(ctx, modo):
    sim = await Ldap(ctx, directo=modo == "ldaps").abrir()
    try:
        for entrada in sim.gente.values():
            entrada["department"] = ["Área Otra"]
        if modo == "starttls":
            ana = next(dn for dn, e in sim.gente.items() if e["uid"] == ["ana"])
            sim.gente[ana]["memberOf"] = []
            sim.gente[ALUMNADO] = {"objectClass": ["groupOfNames"], "cn": ["alumnado"], "member": [ana]}
        yield sim
    finally:
        await sim.cerrar()
        await sim.srv.wait_closed()


def configuracion(sim, modo, ca, clave=Ldap.SERVICIO[1]):
    return {
        "tipo": "ldap", "nombre": "Directorio " + modo, "activo": modo == "ldaps", "secreto": clave,
        "ajustes": {
            "cifrado": modo, "servidor": "127.0.0.1", "puerto": sim.puerto, "ca": ca,
            "cuenta": sim.SERVICIO[0], "base": sim.BASE, "alta": True, "recalcular": True,
            "base_grupos": "ou=grupos," + sim.BASE if modo == "starttls" else "",
            "atributo_id": "objectGUID", "grupo_atributo": "departmentNumber",
            "categoria_atributo": "department", "categoria_patron": "^Área (.+)$",
            "reglas": [{"valor": "ALUMNADO", "rol": "alumno"},
                       {"valor": DOCENTES.upper(), "rol": "docente", "grupo": "Claustro"}],
        },
    }


def identidad(usuario, nombre, grupos, grupo="", rol=""):
    return {
        "identidad": {
            "externo": str(uuid.uuid5(uuid.NAMESPACE_DNS, usuario)), "usuario": usuario,
            "nombre": nombre, "correo": f"{usuario}@centro.test", "grupos": grupos,
        },
        "toca": {"categoria": "otra", "grupo": grupo, "rol": rol} if rol else None,
    }


def ruta(id_proveedor):
    return RUTA + "/" + id_proveedor + "/probar"


def efectos(bd):
    return (
        [tuple(f) for f in bd.execute("SELECT id,usuario,rol,categoria,grupo,correo FROM personas ORDER BY id")],
        [tuple(f) for f in bd.execute("SELECT * FROM identidades ORDER BY proveedor,externo")],
        [tuple(f) for f in bd.execute("SELECT persona,huella FROM sesiones ORDER BY huella")],
        [tuple(f) for f in bd.execute("SELECT * FROM docencia_externa ORDER BY persona,grupo")],
    )


async def permisos(cliente, urls, sesiones, ids):
    original, base = urls
    await igual(cliente, original, base, sesiones, "admin", "POST", ruta("ausente"), {"usuario": "ana"}, 404)
    for portal, id_proveedor in zip(urls, ids, strict=True):
        for rol in (*ROLES[1:], None):
            estado, _, cookie = await pedir(cliente, portal, ruta(id_proveedor), sesiones.get(rol), {"usuario": "ana"})
            assert estado == (403 if rol else 401) and cookie is None
        cab = {"Origin": portal, "Cookie": "vdi_sesion=" + sesiones["admin"]}
        async with cliente.post(portal + "/api/personas/4/ver-como", headers=cab, json={}) as r:
            assert r.status == 200 and r.cookies["vdi_sesion"]
            suplente = r.cookies["vdi_sesion"].value
        estado, respuesta, cookie = await pedir(cliente, portal, ruta(id_proveedor), suplente, {"usuario": "ana"})
        assert estado == 403 and cookie is None and respuesta == {
            "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
        }


async def consulta(cliente, urls, sesion, ids, cuerpo, esperado):
    for portal, id_proveedor in zip(urls, ids, strict=True):
        estado, respuesta, cookie = await pedir(cliente, portal, ruta(id_proveedor), sesion, cuerpo)
        assert (estado, respuesta) == esperado and cookie is None, (portal, estado, respuesta)


async def paridad(cliente, seguro, paso, ca, ca_ajena):
    async with con_secretos() as (a, original, datos, sesiones):
        async with rust(datos) as base:
            urls, admin = (original, base), sesiones["admin"]
            ldaps = await alta(cliente, urls, admin, configuracion(seguro, "ldaps", ca))
            starttls = await alta(cliente, urls, admin, configuracion(paso, "starttls", ca))
            denegado = await alta(cliente, urls, admin, configuracion(seguro, "ldaps", ca, "clave incorrecta ficticia"))
            ajeno = await alta(cliente, urls, admin, configuracion(seguro, "ldaps", ca_ajena))
            await permisos(cliente, urls, sesiones, ldaps)
            for invalido in ("", 7):
                await consulta(cliente, urls, admin, ldaps, {"usuario": invalido},
                               (400, {"error": "Revisa el usuario."}))
            assert not seguro.binds and not paso.binds
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            anterior = (efectos(a.db), efectos(bd))
        async with rust(datos) as base:
            urls = (original, base)
            ana = identidad("ana", "Ana Gil", [ALUMNADO], "SMX 1A", "alumno")
            for ids in (ldaps, starttls):
                await consulta(cliente, urls, admin, ids, {"usuario": "ana", "clave": "no se autentica a Ana"},
                               (200, ana))
                await consulta(cliente, urls, admin, ids, {"usuario": "nadie"}, (200, SIN_PERSONA))
            bruno = identidad("bruno", "Bruno Paz", [DOCENTES, "cn=ASIX 2,ou=clases," + Ldap.BASE],
                              "Informática", "docente")
            await consulta(cliente, urls, admin, ldaps, {"usuario": "BRUNO"}, (200, bruno))
            await consulta(cliente, urls, admin, ldaps, {"usuario": "clara"},
                           (200, identidad("clara", "Clara Mas", [])))
            await consulta(cliente, urls, admin, denegado, {"usuario": "ana"}, (502, DENEGADA))
            con_tls = list(seguro.binds)
            await consulta(cliente, urls, admin, ajeno, {"usuario": "ana"}, (503, TLS_MAL))
            assert seguro.binds == con_tls
            for sim, aceptadas, rechazadas in ((seguro, 8, 2), (paso, 4, 0)):
                assert sum(vale for _, _, vale, _ in sim.binds) == aceptadas
                assert sum(not vale for _, _, vale, _ in sim.binds) == rechazadas
                assert all(dn == Ldap.SERVICIO[0] and clave and tls for dn, clave, _, tls in sim.binds)
            assert len(seguro.filtros) == 8 and len(paso.filtros) == 6
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert anterior == (efectos(a.db), efectos(bd))


async def probar():
    with tempfile.TemporaryDirectory() as carpeta:
        base = Path(carpeta)
        ctx, ca = autoridad(base / "ca")
        _, ca_ajena = autoridad(base / "otra")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                         timeout=aiohttp.ClientTimeout(total=12)) as cliente:
            async with directorio(ctx, "ldaps") as seguro, directorio(ctx, "starttls") as paso:
                await paridad(cliente, seguro, paso, ca, ca_ajena)


if __name__ == "__main__":
    asyncio.run(probar())
