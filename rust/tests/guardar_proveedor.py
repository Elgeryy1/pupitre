"""Compara el alta y la edición de LDAP, Google y OpenID Connect."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import re
import sqlite3
import stat
from unittest.mock import patch

import aiohttp
from cambiar_correo import BASE, CLAVE
from obligar_correo import pedir
from solo_base import ROLES, igual, portales, registro, rust
from vdi.almacen import cifrar
from vdi.partes.acceso import Secretos
from vdi.tls import escribir


RUTA = "acceso/proveedores"
OTROS = {"correo": "SMTP ficticio", "saml:ajeno": "firma ficticia ajena"}
CLAVES = {"ldap": "secreto LDAP ficticio", "oidc": "secreto OIDC ficticio", "google": "secreto Google ficticio"}
NUEVA = "clave ficticia de otro destino"
LDAP = {
    "tipo": "ldap", "nombre": "  Directorio   Centro  ", "activo": True, "secreto": CLAVES["ldap"],
    "ajustes": {
        "servidor": " LDAP.centro.test ", "cifrado": "ldaps", "base": "dc=centro,dc=test",
        "cuenta": "cn=servicio,dc=centro,dc=test", "base_grupos": "ou=grupos,dc=centro,dc=test",
        "atributo_id": "objectGUID", "categoria": "otra", "grupo": " Aula  1 ",
        "alta": True, "recalcular": True, "rol": "alumno", "rol_maximo": "docente",
        "reglas": [{"valor": " docentes ", "rol": "docente", "grupo": " Sala  A "},
                   {"valor": "alumnos", "rol": "alumno", "grupo": "Sala B"}],
    },
}
OIDC = {
    "tipo": "oidc", "nombre": "Cuenta del centro", "activo": True, "secreto": CLAVES["oidc"],
    "ajustes": {
        "emisor": "https://identidad.centro.test:8443/realms/centro", "cliente": "pupitre-centro",
        "ambitos": "openid email groups", "correo_fiable": True, "campo_grupos": "groups",
        "reglas": [{"valor": "grupo-centro", "rol": "docente", "grupo": "Centro"}],
    },
}
GOOGLE = {
    "tipo": "google", "nombre": "Google del centro", "activo": True, "secreto": CLAVES["google"],
    "ajustes": {"cliente": "pupitre-google", "alta": True, "dominios": " @Centro.Test ; alias.centro.test, centro.test "},
}


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
    a.hacer("UPDATE personas SET clave=? WHERE rol='admin'", cifrar(CLAVE))


@asynccontextmanager
async def con_secretos():
    inicial = Secretos.__init__

    def cargar(self, ruta):
        if ruta.parent.name == "python":
            escribir(ruta, json.dumps(OTROS).encode())
        inicial(self, ruta)

    with patch.object(Secretos, "__init__", cargar):
        async with portales(preparar) as (a, original, datos, sesiones):
            escribir(datos / "secretos.json", json.dumps(OTROS).encode())
            yield a, original, datos, sesiones


async def alta(cliente, urls, sesion, cuerpo):
    ids = []
    for portal in urls:
        estado, respuesta, _ = await pedir(cliente, portal, RUTA, sesion, cuerpo)
        assert estado == 201 and set(respuesta) == {"id"}, (estado, respuesta)
        assert re.fullmatch(r"[a-f0-9]{10}", respuesta["id"]), respuesta
        ids.append(respuesta["id"])
    return tuple(ids)


async def editar(cliente, urls, ids, sesion, cuerpo, estado=200):
    errores = []
    for portal, id_proveedor in zip(urls, ids, strict=True):
        codigo, respuesta, _ = await pedir(cliente, portal, f"{RUTA}/{id_proveedor}", sesion, cuerpo)
        assert codigo == estado, (portal, estado, codigo, respuesta)
        if estado == 200:
            assert respuesta == {"id": id_proveedor}
        else:
            errores.append(respuesta)
    if errores:
        assert errores[0] == errores[1], errores


async def fichas(cliente, urls, sesion, ids, datos, secretos):
    fichas = []
    for indice, (portal, carpeta) in enumerate(zip(urls, (datos.parent / "python", datos), strict=True)):
        estado, ficha, _ = await pedir(cliente, portal, "acceso/ajustes", sesion)
        assert estado == 200
        proveedores = ficha["proveedores"]
        assert [p["tipo"] for p in proveedores] == list(ids)
        for proveedor in proveedores:
            tipo = proveedor["tipo"]
            id_proveedor = ids[tipo][indice]
            assert proveedor["id"] == id_proveedor
            assert proveedor["vuelta"] == f"{BASE}/api/acceso/vuelta/{id_proveedor}"
            assert proveedor["entidad"] is False and proveedor["hay_secreto"] is bool(secretos.get(tipo))
            proveedor["id"] = tipo
            proveedor["vuelta"] = proveedor["vuelta"].replace(id_proveedor, tipo)
        assert all(v not in json.dumps(ficha) for v in (NUEVA, *CLAVES.values(), *OTROS.values()))
        privado = carpeta / "secretos.json"
        assert stat.S_IMODE(privado.stat().st_mode) == 0o600
        assert json.loads(privado.read_text()) == OTROS | {ids[k][indice]: v for k, v in secretos.items()}
        fichas.append(ficha)
    assert fichas[0] == fichas[1], fichas
    return {p["tipo"]: p for p in fichas[1]["proveedores"]}


async def validacion(cliente, original, base, sesiones):
    for rol in (*ROLES[1:], None):
        await igual(cliente, original, base, sesiones, rol, "POST", RUTA, LDAP, 403 if rol else 401)
    for url in (original, base):
        cab = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"]}
        async with cliente.post(url + "/api/" + RUTA, headers=cab | {"Origin": "http://ajeno.example.test"},
                                json=LDAP) as r:
            assert r.status == 403
        async with cliente.post(url + "/api/personas/4/ver-como", headers=cab, json={}) as r:
            assert r.status == 200
            cab["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
        async with cliente.post(url + "/api/" + RUTA, headers=cab, json=LDAP) as r:
            assert r.status == 403 and await r.json() == {
                "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
            }
    await igual(cliente, original, base, sesiones, "admin", "POST", RUTA + "/ausente", LDAP, 404)
    await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, OIDC, 409)
    for entrada in (LDAP | {"nombre": " "}, LDAP | {"secreto": ["no"]}, LDAP | {"secreto": "mal\nformado"}):
        await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, entrada, 400)
    for entrada, cambios in (
        (LDAP, {"cifrado": "ssl"}), (LDAP, {"servidor": "ldap://centro.test"}),
        (LDAP, {"puerto": 65536}), (LDAP, {"base": ""}), (LDAP, {"filtro": "(uid=literal)"}),
        (LDAP, {"filtro": "(&(uid={usuario})"}), (LDAP, {"filtro_grupos": "(member=literal)"}),
        (LDAP, {"atributo_usuario": "nombre con espacios"}), (LDAP, {"ca": "texto"}),
        (LDAP, {"categoria": "ausente"}), (LDAP, {"rol": "gestor"}), (LDAP, {"rol_maximo": "jefe"}),
        (LDAP, {"reglas": [{"valor": "profes", "rol": "admin"}]}), (LDAP, {"reglas": ["profes"]}),
        (LDAP, {"grupo_patron": "["}),
        (OIDC, {"emisor": "http://identidad.centro.test"}), (OIDC, {"emisor": "https://u:p@centro.test"}),
        (OIDC, {"emisor": "file:///etc/passwd"}), (OIDC, {"emisor": "https://centro.test:65536"}),
        (OIDC, {"cliente": ""}), (OIDC, {"ambitos": "email groups"}), (OIDC, {"campo_grupos": ""}),
        (GOOGLE, {"dominios": ""}), (GOOGLE, {"dominios": "centro"}),
        (GOOGLE, {"reglas": [{"valor": "profes", "rol": "docente"}]}),
    ):
        cuerpo = entrada | {"ajustes": entrada["ajustes"] | cambios}
        await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, cuerpo, 400)


async def paridad(cliente):
    async with con_secretos() as (a, original, datos, sesiones):
        async with rust(datos) as base:
            urls = (original, base)
            admin = sesiones["admin"]
            await validacion(cliente, original, base, sesiones)
            ids = {"ldap": await alta(cliente, urls, admin, LDAP)}
            await igual(cliente, original, base, sesiones, "admin", "POST", "acceso/ajustes/direccion",
                        {"direccion": BASE}, 200)
            await igual(cliente, original, base, sesiones, "admin", "POST", "acceso/ajustes/local",
                        {"activo": False}, 200)
            ldap = {k: v for k, v in LDAP.items() if k != "secreto"}
            await editar(cliente, urls, ids["ldap"], sesiones["docente"], ldap, 403)
            await editar(cliente, urls, ids["ldap"], admin, ldap | {"activo": False}, 409)
            ids["oidc"] = await alta(cliente, urls, admin, OIDC)
            ids["google"] = await alta(cliente, urls, admin, GOOGLE)
            actuales = dict(CLAVES)
            vista = await fichas(cliente, urls, admin, ids, datos, actuales)
            directorio = vista["ldap"]["ajustes"]
            assert vista["ldap"]["nombre"] == "Directorio Centro"
            assert directorio["servidor"] == "ldap.centro.test" and directorio["puerto"] == 636
            assert directorio["comprobar"] is True and directorio["filtro"] == "(&(objectClass=person)(uid={usuario}))"
            assert directorio["filtro_grupos"] == "(member={dn})"
            assert directorio["categoria"] == "otra" and directorio["grupo"] == "Aula 1"
            assert directorio["reglas"] == [{"valor": "docentes", "rol": "docente", "grupo": "Sala A"},
                                            {"valor": "alumnos", "rol": "alumno", "grupo": "Sala B"}]
            assert vista["google"]["ajustes"]["dominios"] == ["centro.test", "alias.centro.test"]
            assert vista["google"]["ajustes"]["emisor"] == "https://accounts.google.com"
            assert vista["google"]["ajustes"]["ambitos"] == "openid email profile"
            assert vista["oidc"]["ajustes"]["correo_fiable"] is True

            sin_tope = {k: v for k, v in ldap["ajustes"].items() if k != "rol_maximo"}
            await editar(cliente, urls, ids["ldap"], admin,
                         ldap | {"tipo": "oidc", "nombre": "Directorio renombrado", "activo": False, "ajustes": sin_tope})
            vista = await fichas(cliente, urls, admin, ids, datos, actuales)
            assert vista["ldap"]["nombre"] == "Directorio renombrado" and not vista["ldap"]["activo"]
            assert vista["ldap"]["ajustes"]["rol_maximo"] == "docente"
            for cambio in ({"servidor": "otro.centro.test"}, {"puerto": 14636},
                           {"cifrado": "starttls"}, {"comprobar": False}):
                await editar(cliente, urls, ids["ldap"], admin, ldap | {"ajustes": ldap["ajustes"] | cambio}, 409)
            otro_ldap = ldap | {"ajustes": ldap["ajustes"] | {"servidor": "otro.centro.test", "cifrado": "starttls"}}
            await editar(cliente, urls, ids["ldap"], admin, otro_ldap | {"secreto": NUEVA})
            actuales["ldap"] = NUEVA
            vista = await fichas(cliente, urls, admin, ids, datos, actuales)
            assert vista["ldap"]["ajustes"]["puerto"] == 389

            oidc = {k: v for k, v in OIDC.items() if k != "secreto"}
            otro_oidc = oidc | {"ajustes": oidc["ajustes"] | {"emisor": "http://127.0.0.1:8501/centro"}}
            await editar(cliente, urls, ids["oidc"], admin, otro_oidc, 409)
            await editar(cliente, urls, ids["oidc"], admin, otro_oidc | {"quitar_secreto": True})
            actuales.pop("oidc")
            vista = await fichas(cliente, urls, admin, ids, datos, actuales)
            assert vista["oidc"]["ajustes"]["emisor"] == "http://127.0.0.1:8501/centro"
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert registro(a.db) == registro(bd)
            assert sum(x[1].startswith("Añade la forma de entrar") for x in registro(bd)) == 3
            assert sum(x[1].startswith("Cambia la forma de entrar") for x in registro(bd)) == 3


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        await paridad(cliente)


if __name__ == "__main__":
    asyncio.run(probar())
