"""Configuración de acceso y protección del archivo local de credenciales."""
import asyncio
import json
import os
import re
from unittest.mock import patch

import aiohttp
from solo_base import ROLES, igual, portales, rust


RUTA = "acceso/ajustes"
FICTICIAS = {"correo": "correo-de-prueba", "directorio": "entrada-de-prueba", "saml:centro": "saml-de-prueba"}


def preparar(a):
    a.ajustar("solo_externos", True)
    a.ajustar("direccion", "https://pupitre.test")
    a.ajustar("correo", {"servidor": "correo.test", "puerto": 465, "cifrado": "tls"})
    a.ajustar("correo_obligatorio", ["alumno", "docente"])
    a.ajustar("condiciones", {"activas": False, "texto": "Condiciones de prueba", "version": 4})
    a.ajustar("mantenimiento", {"global": False, "texto": "Volvemos pronto", "categorias": []})
    a.ajustar("sesion", {"inactiva": 90})
    a.hacer("UPDATE personas SET condiciones=4 WHERE rol IN ('admin','alumno')")
    for proveedor, tipo, activo, ajustes in (
        ("centro", "saml", 1, {"cert": "certificado-de-prueba", "atributo_id": "persona"}),
        ("directorio", "ldap", 0, {"servidor": "directorio.test"}),
    ):
        a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
                proveedor, tipo, proveedor.title(), activo, json.dumps(ajustes), 10)
    a.hacer("INSERT INTO identidades(proveedor,externo,persona,cuando) "
            "SELECT 'centro','externo',id,20 FROM personas WHERE rol='alumno'")


def guardar(ruta, contenido):
    fd = os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as archivo:
        archivo.write(contenido)


async def probar(cliente):
    async with portales() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for rol in (*ROLES, None):
                estado = 200 if rol == "admin" else 403 if rol else 401
                await igual(cliente, original, base, sesiones, rol, "GET", RUTA, estado=estado)
    async with portales(preparar) as (_, original, datos, sesiones):
        archivo = datos / "secretos.json"
        guardar(archivo, json.dumps(FICTICIAS))
        with patch("vdi.partes.acceso.Secretos.leer", side_effect=lambda k: FICTICIAS.get(k, "")):
            async with rust(datos) as base:
                ficha = await igual(cliente, original, base, sesiones, "admin", "GET", RUTA, estado=200)
                assert ficha["correo"]["hay_clave"] and ficha["aceptadas"] == 1
                assert ficha["sesion"] == {"horas": 12, "inactiva": 90}
                centro, directorio = ficha["proveedores"]
                assert centro["personas"] == 1 and not centro["hay_secreto"]
                assert directorio["hay_secreto"] and directorio["entidad"] is False
                assert "cert" not in centro["ajustes"]
                assert all(credencial not in json.dumps(ficha) for credencial in FICTICIAS.values())
                cabeceras = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
                async with cliente.head(base + "/api/" + RUTA, headers=cabeceras) as r:
                    assert r.status == 200 and not await r.read()


async def protege(cliente):
    async with portales() as (_, _, datos, sesiones):
        local = datos / "secretos.json"
        otro = datos / "credenciales-ficticias.json"
        guardar(otro, json.dumps(FICTICIAS))
        async with rust(datos) as base:
            cabeceras = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
            def publico():
                guardar(local, json.dumps(FICTICIAS))
                local.chmod(0o644)
            for preparar_archivo in (
                publico,
                lambda: local.symlink_to(otro),
                lambda: os.link(otro, local),
                lambda: os.mkfifo(local, 0o600),
                lambda: guardar(local, "x" * (1024 * 1024 + 1)),
                lambda: guardar(local, "no es JSON"),
            ):
                preparar_archivo()
                async with cliente.get(base + "/api/" + RUTA, headers=cabeceras) as r:
                    assert r.status == 500
                    error = (await r.json())["error"]
                    assert re.fullmatch(r"Algo ha fallado en el servidor\. Inténtalo de nuevo\. Número para pedir ayuda: \d{6}\.", error), error
                local.unlink()
            async with cliente.get(base + "/api/" + RUTA, headers=cabeceras) as r:
                assert r.status == 200 and not (await r.json())["correo"]["hay_clave"]


async def principal():
    async with aiohttp.ClientSession(
        cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=10)
    ) as cliente:
        await probar(cliente)
        await protege(cliente)


asyncio.run(principal())
