"""Guarda los ajustes de SMTP y aísla sus credenciales en bases temporales."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
from unittest.mock import patch

import aiohttp
from correo_smtp import FICTICIA, REMITENTE, ajuste, certificado, enviar, relay
from solo_base import ROLES, igual, portales, registro, rust
from vdi.partes.acceso import Secretos
from vdi.tls import escribir


RUTA = "acceso/ajustes/correo"
AJUSTES = "acceso/ajustes"
NUEVA = "otra-credencial-SMTP-ficticia"
OTROS = {"directorio": "credencial-directorio-ficticia", "saml:centro": "credencial-SAML-ficticia"}


def preparar(a):
    a.hacer("INSERT INTO proveedores VALUES('directorio','ldap','Directorio',0,'{}',1)")


@asynccontextmanager
async def portales_con_secretos():
    inicial = Secretos.__init__

    def cargar(self, ruta):
        if ruta.parent.name == "python":
            escribir(ruta, json.dumps(OTROS).encode())
        inicial(self, ruta)

    with patch.object(Secretos, "__init__", cargar):
        async with portales(preparar) as (a, original, datos, sesiones):
            escribir(datos / "secretos.json", json.dumps(OTROS).encode())
            yield a, original, datos, sesiones


def secretos_en(ruta, clave):
    assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
    esperado = {**OTROS, **({"correo": clave} if clave else {})}
    assert json.loads(ruta.read_text()) == esperado


async def comprobar(cliente, original, base, datos, sesiones, cfg, clave=None):
    ficha = await igual(cliente, original, base, sesiones, "admin", "GET", AJUSTES, estado=200)
    assert ficha["correo"] == {**cfg, "hay_clave": bool(clave)}, ficha["correo"]
    assert ficha["proveedores"][0]["hay_secreto"]
    assert all(v not in json.dumps(ficha) for v in (FICTICIA, NUEVA, *OTROS.values()))
    secretos_en(datos / "secretos.json", clave)
    secretos_en(datos.parent / "python" / "secretos.json", clave)


async def validar(cliente, cfg):
    async with portales_con_secretos() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for rol in (*ROLES[1:], None):
                await igual(cliente, original, base, sesiones, rol, "POST", RUTA, cfg, 403 if rol else 401)
            for parcial in (
                {"remitente": "sin-arroba"}, {"remitente": f"{REMITENTE}\r\nBcc: extra@example.test"},
                {"servidor": "https://correo.example.test"}, {"servidor": "correo.example.test:587"},
                {"servidor": "correo inválido"}, {"puerto": "587"}, {"puerto": 65536},
                {"cifrado": "ssl"}, {"cifrado": "no", "usuario": "cuenta-ficticia", "clave": FICTICIA},
                {"ca": "texto"}, {"ca": "-----BEGIN CERTIFICATE-----\ninvalido"},
                {"clave": ["no"]}, {"clave": "mal\nformada"},
            ):
                await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, cfg | parcial, 400)
            for url in (original, base):
                h = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
                async with cliente.post(url + "/api/" + RUTA, headers=h, json=cfg) as r:
                    assert r.status == 403
                h["Origin"] = url
                async with cliente.post(url + "/api/personas/4/ver-como", headers=h, json={}) as r:
                    assert r.status == 200 and r.cookies["vdi_sesion"]
                    h["Cookie"] = "vdi_sesion=" + r.cookies["vdi_sesion"].value
                async with cliente.post(url + "/api/" + RUTA, headers=h, json=cfg) as r:
                    assert r.status == 403 and await r.json() == {
                        "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
                    }
            await comprobar(cliente, original, base, datos, sesiones, {})


async def ciclo(cliente, smtp_tls, smtp_plano, ca):
    cfg = ajuste(smtp_tls, "tls", ca.strip(), "localhost", "cuenta-ficticia")
    async with portales_con_secretos() as (a, original, datos, sesiones):
        async with rust(datos) as base:
            async def guardar(cuerpo, estado=200):
                await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, cuerpo, estado)

            async def ver(esperado, clave=None):
                await comprobar(cliente, original, base, datos, sesiones, esperado, clave)

            await guardar(cfg | {"servidor": " LOCALHOST  ", "ca": ca, "clave": FICTICIA})
            await ver(cfg, FICTICIA)
            cfg |= {"remitente": "edicion@example.test"}
            await guardar(cfg)
            await ver(cfg, FICTICIA)
            for cambio in (
                {"servidor": "distinto.example.test"}, {"puerto": 587 if cfg["puerto"] != 587 else 465},
                {"cifrado": "starttls"}, {"ca": ""},
            ):
                await guardar(cfg | cambio, 409)
                await ver(cfg, FICTICIA)
            assert not smtp_tls.ordenes
            for url in (original, base):
                assert await enviar(cliente, url, sesiones["admin"]) == (200, {"ok": True})

            cambiada = cfg | {"servidor": "distinto.example.test"}
            await guardar(cambiada | {"clave": NUEVA})
            await ver(cambiada, NUEVA)
            en_claro = ajuste(smtp_plano, "no")
            await guardar(en_claro, 409)
            await guardar(en_claro | {"quitar_clave": True})
            await ver(en_claro)
            for url in (original, base):
                assert await enviar(cliente, url, sesiones["admin"]) == (200, {"ok": True})

            for cifrado, puerto in (("tls", 465), ("starttls", 587), ("no", 25)):
                sin_puerto = {"servidor": "sin-envio.example.test", "remitente": REMITENTE, "cifrado": cifrado}
                await guardar(sin_puerto)
                await ver(sin_puerto | {"puerto": puerto, "usuario": "", "ca": ""})
            await guardar({"servidor": "sin-envio.example.test", "remitente": REMITENTE,
                           "cifrado": "starttls", "usuario": "cuenta-ficticia", "clave": NUEVA})
            await guardar({"servidor": ""})
            await ver({})
        with closing(sqlite3.connect(datos / "portal.db")) as bd:
            assert registro(bd) == registro(a.db)
            assert all(v.encode() not in (datos / "portal.db").read_bytes() for v in (FICTICIA, NUEVA, *OTROS.values()))
    assert len(smtp_tls.mensajes) == len(smtp_plano.mensajes) == 2
    assert sum(orden == b"AUTH" and cifrado for orden, cifrado in smtp_tls.ordenes) == 2
    assert all(orden != b"AUTH" for orden, _ in smtp_plano.ordenes)


async def reversion(cliente, cfg):
    async with portales_con_secretos() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            await igual(cliente, original, base, sesiones, "admin", "POST", RUTA, cfg | {"clave": FICTICIA}, 200)
        archivo = datos / "portal.db"
        with closing(sqlite3.connect(archivo)) as bd:
            bd.executescript(
                """CREATE TRIGGER rechazo_correo BEFORE INSERT ON registro
                   WHEN NEW.que='Cambia el envío de correo'
                   BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END;"""
            )
        async with rust(datos) as base:
            h = {"Cookie": "vdi_sesion=" + sesiones["admin"], "Origin": base}
            distinto = cfg | {"servidor": "distinto.example.test", "clave": NUEVA}
            async with cliente.post(base + "/api/" + RUTA, headers=h, json=distinto) as r:
                assert r.status == 500 and "fallo de prueba" not in await r.text()
            await comprobar(cliente, original, base, datos, sesiones, cfg, FICTICIA)
        with closing(sqlite3.connect(archivo)) as bd:
            assert json.loads(bd.execute("SELECT valor FROM ajustes WHERE clave='correo'").fetchone()[0]) == cfg
            assert sum(r[1] == "Cambia el envío de correo" for r in registro(bd)) == 1


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        with tempfile.TemporaryDirectory() as carpeta:
            tls, ca = certificado(Path(carpeta))
            with relay("tls", tls) as seguro, relay() as plano:
                cfg = ajuste(seguro, "tls", ca.strip(), "localhost", "cuenta-ficticia")
                await validar(cliente, cfg)
                await ciclo(cliente, seguro, plano, ca)
                await reversion(cliente, cfg)


if __name__ == "__main__":
    asyncio.run(probar())
