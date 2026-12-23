"""Detrás de un proxy y sobre una instalación: dirección y HTTPS que cuenta el proxy, y negativa a simular."""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

import aiohttp
from solo_base import BINARIO, rust
from autonomo import preparar

CLAVE = "Contraseña de prueba"
RAIZ = Path(__file__).resolve().parents[2]


async def configurar(cliente, datos, cabeceras, origen=None):
    async with rust(datos) as base:
        codigo = (datos / "codigo-instalacion").read_text().strip()
        h = {"Origin": origen(base) if origen else base, **cabeceras}
        async with cliente.post(base+"/api/configurar", headers=h, json=dict(codigo=codigo, usuario="jefa", nombre="Jefa", clave=CLAVE)) as r:
            return r.status, r.cookies, r.headers


def direcciones(datos):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return [x for x, in db.execute("SELECT direccion FROM accesos ORDER BY n")]


async def principal():
    https = lambda base: base.replace("http://", "https://")
    proxy = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        for declarado, sale in (("127.0.0.1", "203.0.113.7"), ("", "127.0.0.1"), ("192.168.0.0/16", "127.0.0.1")):
            with tempfile.TemporaryDirectory() as t:
                datos, _ = await preparar(Path(t))
                os.environ["VDI_PROXY"] = declarado
                estado, galletas, h = await configurar(c, datos, proxy, https)
                assert estado == 200, (declarado, estado)
                assert galletas["vdi_sesion"]["secure"] and galletas["vdi_equipo"]["secure"]
                assert "Strict-Transport-Security" not in h
                assert direcciones(datos) == [sale], (declarado, direcciones(datos))
        # Sin decir que hay HTTPS delante, un origen https no es el suyo y las galletas van como siempre.
        with tempfile.TemporaryDirectory() as t:
            datos, _ = await preparar(Path(t))
            assert (await configurar(c, datos, {}, https))[0] == 403
            estado, galletas, _ = await configurar(c, datos, {})
            assert estado == 200 and not galletas["vdi_sesion"]["secure"]
    with tempfile.TemporaryDirectory() as t:
        datos, _ = await preparar(Path(t))
        env = {**os.environ, "VDI_DATOS": str(datos), "PUPITRE_MODO": "solo", "VDI_PUERTO": "0", "PUPITRE_WEB": str(RAIZ / "web")}
        r = subprocess.run([BINARIO], env={**env, "VDI_PROXY": "nada"}, capture_output=True, text=True, timeout=30)
        assert r.returncode and "VDI_PROXY" in r.stderr
        antes = (datos / "portal.db").read_bytes()
        (datos.parent / "portal.conf").write_text("VDI_PUERTO=8088\n")
        r = subprocess.run([BINARIO], env={**env, "VDI_PROXY": ""}, capture_output=True, text=True, timeout=30)
        assert r.returncode == 78 and "motor simulado" in r.stderr, (r.returncode, r.stderr)
        assert (datos / "portal.db").read_bytes() == antes and not (datos / "codigo-instalacion").exists()
    print("servicio: bien")


asyncio.run(principal())
