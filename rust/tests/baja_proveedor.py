"""Compara la baja de proveedores y sus vínculos sobre bases temporales."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import sqlite3
import stat
from unittest.mock import patch

import aiohttp
from solo_base import ROLES, igual, portales, registro, rust
from vdi.partes.acceso import Secretos
from vdi.tls import escribir


RUTA = "acceso/proveedores/"
FIJOS = {"correo": "SMTP ficticio", "saml:otro": "identidad ajena de prueba"}
CLAVES = {
    **FIJOS, "centro": "secreto anterior ficticio", "saml:centro": "firma ficticia",
    "directorio": "directorio ficticio", "inactivo": "inactivo ficticio",
}


def preparar(a):
    a.ajustar("solo_externos", True)
    for proveedor, tipo, nombre, activo, ajustes in (
        ("centro", "saml", "Centro", 1, {"metadatos_url": ""}),
        ("directorio", "ldap", "Directorio", 1, {}),
        ("inactivo", "oidc", "Inactivo", 0, {}),
    ):
        a.hacer("INSERT INTO proveedores VALUES(?,?,?,?,?,?)",
                proveedor, tipo, nombre, activo, json.dumps(ajustes), 1)
        a.hacer(
            """INSERT INTO identidades(proveedor,externo,persona,cuando)
               SELECT ?,usuario,id,1 FROM personas WHERE rol IN ('alumno','docente')""", proveedor,
        )


@asynccontextmanager
async def con_secretos():
    inicial = Secretos.__init__

    def cargar(self, ruta):
        if ruta.parent.name == "python":
            escribir(ruta, json.dumps(CLAVES).encode())
        inicial(self, ruta)

    with patch.object(Secretos, "__init__", cargar):
        async with portales(preparar) as (a, original, datos, sesiones):
            escribir(datos / "secretos.json", json.dumps(CLAVES).encode())
            yield a, original, datos, sesiones


def secretos(ruta, pendientes):
    archivo = ruta / "secretos.json"
    assert stat.S_IMODE(archivo.stat().st_mode) == 0o600
    esperado = FIJOS | {
        nombre: clave for nombre, clave in CLAVES.items() if nombre.removeprefix("saml:") in pendientes
    }
    assert json.loads(archivo.read_text()) == esperado


async def ver(cliente, original, base, datos, sesiones, esperados):
    ficha = await igual(cliente, original, base, sesiones, "admin", "GET", "acceso/ajustes", estado=200)
    assert {v["id"]: (v["personas"], v["hay_secreto"]) for v in ficha["proveedores"]} == {
        proveedor: (2, True) for proveedor in esperados
    }
    assert all(v not in json.dumps(ficha) for v in CLAVES.values())
    secretos(datos.parent / "python", esperados)
    secretos(datos, esperados)


async def permisos(cliente, original, base, sesiones):
    for rol in (*ROLES[1:], None):
        await igual(cliente, original, base, sesiones, rol, "DELETE", RUTA + "centro",
                    estado=403 if rol else 401)
    for url in (original, base):
        cab = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        for origen in (None, "http://ajeno.example.test"):
            h = cab | ({"Origin": origen} if origen else {})
            async with cliente.delete(url + "/api/" + RUTA + "centro", headers=h) as r:
                assert r.status == 403
        cab["Origin"] = url
        async with cliente.post(url + "/api/personas/4/ver-como", headers=cab, json={}) as r:
            assert r.status == 200 and r.cookies["vdi_sesion"]
            cab["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
        async with cliente.delete(url + "/api/" + RUTA + "centro", headers=cab) as r:
            assert r.status == 403 and await r.json() == {
                "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
            }


async def paridad(cliente):
    async with con_secretos() as (a, original, datos, sesiones):
        async with rust(datos) as base:
            await permisos(cliente, original, base, sesiones)
            for proveedor, estado, quedan in (
                ("ausente", 404, ("centro", "directorio", "inactivo")),
                ("centro", 200, ("directorio", "inactivo")),
                ("centro", 404, ("directorio", "inactivo")),
                ("directorio", 409, ("directorio", "inactivo")),
                ("inactivo", 200, ("directorio",)),
            ):
                await igual(cliente, original, base, sesiones, "admin", "DELETE", RUTA + proveedor,
                            estado=estado)
                await ver(cliente, original, base, datos, sesiones, quedan)
            await igual(cliente, original, base, sesiones, "admin", "POST", "acceso/ajustes/local",
                        {"activo": True}, 200)
            await igual(cliente, original, base, sesiones, "admin", "DELETE", RUTA + "directorio",
                        estado=200)
            await ver(cliente, original, base, datos, sesiones, ())
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            for b in (a.db, bd):
                assert b.execute("SELECT COUNT(*) FROM personas").fetchone()[0] == 4
                assert b.execute("SELECT COUNT(*) FROM identidades").fetchone()[0] == 0
                assert b.execute("SELECT COUNT(*) FROM proveedores").fetchone()[0] == 0
            assert registro(a.db) == registro(bd)
            assert [r[1] for r in registro(bd) if r[1].startswith("Quita la forma de entrar")] == [
                "Quita la forma de entrar «Centro»", "Quita la forma de entrar «Inactivo»",
                "Quita la forma de entrar «Directorio»",
            ]


async def reversion(cliente):
    async with con_secretos() as (_, original, datos, sesiones):
        archivo = datos / "portal.db"
        with closing(sqlite3.connect(archivo)) as bd:
            bd.executescript(
                """CREATE TRIGGER rechazo_baja_proveedor BEFORE INSERT ON registro
                   WHEN NEW.que='Quita la forma de entrar «Centro»'
                   BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END;"""
            )
        async with rust(datos) as base:
            cab = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            async with cliente.delete(base + "/api/" + RUTA + "centro", headers=cab) as r:
                assert r.status == 500 and "fallo de prueba" not in await r.text()
            await ver(cliente, original, base, datos, sesiones, ("centro", "directorio", "inactivo"))
        with closing(sqlite3.connect(archivo)) as bd:
            assert not registro(bd)
            assert bd.execute("SELECT COUNT(*) FROM identidades WHERE proveedor='centro'").fetchone()[0] == 2
            bd.execute("DROP TRIGGER rechazo_baja_proveedor")
            bd.commit()
        async with rust(datos) as base:
            await igual(cliente, original, base, sesiones, "admin", "DELETE", RUTA + "centro", estado=200)
            await ver(cliente, original, base, datos, sesiones, ("directorio", "inactivo"))


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        await paridad(cliente)
        await reversion(cliente)


if __name__ == "__main__":
    asyncio.run(probar())
