"""Con el programa que mueve los escritorios caído, lo de todos los días contesta 503 y dice qué pasa."""
import asyncio
import json
import os
from pathlib import Path
import tempfile

from solo_base import portales, rust     # pone la raíz del proyecto en la ruta
import aiohttp

CAIDO = Path(tempfile.gettempdir()) / f"sin-motor-{os.getpid()}"
os.environ["VDI_PRUEBA_SIN_MOTOR"] = str(CAIDO)
TEXTO = "El programa que mueve los escritorios no contesta"


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('deb','Debian','base-deb.qcow2','lista',1,3,'{\"so\":\"linux\"}')")
    docente = a.uno("SELECT id FROM personas WHERE usuario='docente'")["id"]
    for i, estado in (("apagado", "apagado"), ("encendido", "listo")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,tocado) VALUES(?,?,?,?,'deb',?,?,1024,1,'aislada',?,10,'linux',10)",
                i, i.title(), docente, docente, i, "vdi-" + i, estado)


async def principal():
    async with portales(preparar) as (_, _, datos, sesiones):
        async with rust(datos) as base, aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            cabeceras = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["docente"]}

            async def pide(metodo, ruta, d=None):
                async with cliente.request(metodo, f"{base}/api/{ruta}", headers=cabeceras, json=d) as r:
                    return r.status, await r.json()

            async def consola():
                try:
                    async with cliente.ws_connect(f"{base}/api/escritorios/encendido/pantalla", headers=cabeceras):
                        return 101
                except aiohttp.WSServerHandshakeError as e:
                    return e.status

            nuevo = {"nombre": "Nuevo", "plantilla": "deb", "ram": 1024, "cpu": 1, "red": "aislada"}
            estado, d = await pide("GET", "estado")
            assert estado == 200, d
            CAIDO.touch()
            try:
                for metodo, ruta, d in (("GET", "estado", None), ("POST", "escritorios/apagado/encender", {}),
                                        ("POST", "escritorios/encendido/apagar", {}), ("POST", "escritorios", nuevo)):
                    estado, r = await pide(metodo, ruta, d)
                    assert estado == 503 and r["error"].startswith(TEXTO), (ruta, estado, r)
                assert await consola() == 503
            finally:
                CAIDO.unlink()
            # Vuelve: no se ha quedado nada a medias.
            estado, d = await pide("GET", "estado")
            assert estado == 200 and {x["id"]: x["estado"] for x in d["escritorios"]} == {"apagado": "apagado", "encendido": "listo"}, d
            estado, r = await pide("POST", "escritorios/apagado/encender", {})
            assert estado == 200, r
    print("motor caído: bien")


asyncio.run(principal())
