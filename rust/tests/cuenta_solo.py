"""La ficha de cuenta conserva los vínculos, el correo pendiente y el acceso previo."""
import asyncio
import json
import time

import aiohttp
from solo_base import ROLES, igual, portales, rust


def preparar(a):
    a.ajustar("condiciones", {"activas": True, "texto": "Prueba", "version": 1})
    a.hacer("UPDATE personas SET correo=? WHERE rol='alumno'", "ana@centro.test")
    a.hacer("UPDATE personas SET clave=? WHERE rol='docente'", "valor-de-prueba")
    a.hacer("UPDATE personas SET cambiar=1 WHERE rol='gestor'")
    for proveedor, tipo, nombre, activo, creado in (
        ("centro", "saml", "Centro", 1, 90),
        ("antiguo", "ldap", "Antiguo", 0, 100),
        ("aula", "oidc", "Aula", 1, 80),
        ("otro", "ldap", "Otro", 1, 80),
    ):
        a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
                proveedor, tipo, nombre, activo, '{"interno":"no se publica"}', creado)
    for proveedor in ("centro", "antiguo"):
        a.hacer(
            "INSERT INTO identidades(proveedor,externo,persona,cuando) "
            "SELECT ?,?,id,10 FROM personas WHERE rol='alumno'",
            proveedor, "dato externo",
        )
    ahora = time.time()
    a.hacer("UPDATE personas SET correo_pedido=?, correo_luego=0 WHERE rol='docente'", ahora - 10)
    for huella, correo, rol, caduca in (
        ("pendiente", "nueva@centro.test", "alumno", ahora + 3600),
        ("caducada", "caducada@centro.test", "docente", ahora - 3600),
    ):
        a.hacer(
            "INSERT INTO fichas(huella,tipo,persona,datos,caduca) "
            "SELECT ?,'correo',id,?,? FROM personas WHERE rol=?",
            huella, json.dumps({"correo": correo}), caduca, rol,
        )


async def probar():
    async with portales(preparar) as (_, original, datos, sesiones):
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            async with rust(datos) as base:
                respuestas = {}
                for rol in (*ROLES, None):
                    estado = 401 if rol is None else 403 if rol == "gestor" else 200
                    respuestas[rol] = await igual(
                        cliente, original, base, sesiones, rol, "GET", "acceso/cuenta", estado=estado,
                    )
                assert respuestas["gestor"]["error"] == "Cambia antes tu contraseña."
                assert respuestas["docente"]["con_clave"] and not respuestas["docente"]["esperando"]
                alumno = respuestas["alumno"]
                assert alumno == {
                    "correo": "ana@centro.test",
                    "con_clave": False,
                    "puede_correo": False,
                    "esperando": "nueva@centro.test",
                    "luego": None,
                    "vinculadas": [
                        {"proveedor": "antiguo", "cuando": 10, "nombre": "Antiguo", "tipo": "ldap", "activo": 0},
                        {"proveedor": "centro", "cuando": 10, "nombre": "Centro", "tipo": "saml", "activo": 1},
                    ],
                    "vinculables": [
                        {"id": "aula", "nombre": "Aula", "tipo": "oidc"},
                        {"id": "otro", "nombre": "Otro", "tipo": "ldap"},
                    ],
                }


asyncio.run(probar())
