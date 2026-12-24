"""Dos servidores de verdad: el portal en uno y solo máquinas en el otro. Necesita los dos ya preparados (docs/nodos.md).
Crea un escritorio de prueba en el nodo, lo usa y lo elimina. No toca ningún otro.

    PUPITRE_URL=https://portal   PUPITRE_USUARIO=...   PUPITRE_CLAVE=...   (una cuenta de administración de pruebas)
    PUPITRE_NODO=usuario@servidor    PUPITRE_HUELLA=SHA256:...   (la del servidor, solo para confirmarlo la primera vez)
    PUPITRE_PLANTILLA=debian13xfce   (opcional)   PUPITRE_SIN_VERIFICAR=1   (certificado propio)
    python3 pruebas/real_segundo_nodo.py
"""
import asyncio
import os
import sys
import time

import aiohttp

URL = os.environ["PUPITRE_URL"].rstrip("/")
NODO = os.environ["PUPITRE_NODO"]
PLANTILLA = os.environ.get("PUPITRE_PLANTILLA", "debian13xfce")


async def main():
    conector = aiohttp.TCPConnector(ssl=False) if os.environ.get("PUPITRE_SIN_VERIFICAR") else None
    async with aiohttp.ClientSession(connector=conector, cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        async def pedir(metodo, ruta, datos=None, bien=(200, 201)):
            async with s.request(metodo, f"{URL}/api/{ruta}", json=datos, headers={"Origin": URL}) as r:
                x = await r.json()
                assert r.status in bien, (metodo, ruta, r.status, x)
                return x

        async def hasta(que, mensaje, segundos):
            fin = time.monotonic() + segundos
            while True:
                r = await que()
                if r:
                    return r
                assert time.monotonic() < fin, "No ha pasado: " + mensaje
                await asyncio.sleep(3)

        await pedir("POST", "entrar", {"usuario": os.environ["PUPITRE_USUARIO"], "clave": os.environ["PUPITRE_CLAVE"]})

        async def nodo():
            return next((n for n in (await pedir("GET", "nodos"))["nodos"] if n["direccion"] == NODO), None)

        if not await nodo():
            await pedir("POST", "nodos", {"nombre": "Prueba real", "direccion": NODO})
            print("Dado de alta. Clave que debe admitir el nodo:", (await pedir("GET", "nodos"))["clave"])

        async def visto():
            n = await nodo()
            return n if n["estado"] in ("conectado", "por-confirmar", "identidad") else None
        n = await hasta(visto, "el nodo responde", 120)
        if n["estado"] != "conectado":
            huella = os.environ.get("PUPITRE_HUELLA")
            if huella != n["huella"]:
                sys.exit(f"El servidor presenta {n['huella']}. Compárala en él y repite con PUPITRE_HUELLA.")
            await pedir("POST", f"nodos/{n['id']}/confirmar", {"huella": huella})

        async def conectado():
            return (await nodo())["estado"] == "conectado"
        await hasta(conectado, "conectado", 60)
        print("Conectado.")

        antes = time.monotonic()
        r = await pedir("POST", "escritorios", {"nombre": "Prueba del segundo servidor", "plantilla": PLANTILLA, "ram": 2048,
                                                "cpu": 2, "red": "internet", "nodo": n["id"], "encender": True})
        i = r["id"]

        async def escritorio():
            return next(e for e in (await pedir("GET", "estado"))["escritorios"] if e["id"] == i)

        async def en(estado, segundos=180):
            async def mira():
                e = await escritorio()
                assert e["estado"] != "error", e
                return e["estado"] == estado
            await hasta(mira, estado, segundos)

        try:
            await en("listo", 1800)          # la primera vez incluye copiar la plantilla
            print(f"Encendido en el nodo en {time.monotonic() - antes:.0f} s (con la copia, si no estaba).")

            async def miniatura():
                async with s.get(f"{URL}/api/escritorios/{i}/miniatura") as f:
                    return f.status == 200 and len(await f.read()) > 1000
            await hasta(miniatura, "miniatura", 180)
            print("Miniatura: bien.")

            async with s.ws_connect(f"{URL}/api/escritorios/{i}/pantalla", headers={"Origin": URL}) as ws:
                saludo = await ws.receive_bytes(timeout=20)
                assert saludo.startswith(b"RFB "), saludo
            print("Consola: saluda.")

            await pedir("POST", f"escritorios/{i}/apagar", {})
            await en("apagado", 300)
            await pedir("POST", f"escritorios/{i}/encender", {})
            await en("listo")
            await pedir("POST", f"escritorios/{i}/forzar", {})
            await en("apagado")
            print("Apagar, encender y forzar: bien.")
        finally:
            await pedir("DELETE", f"escritorios/{i}", bien=(200, 201, 204))
            print("Escritorio de prueba eliminado (va a la papelera si la categoría la tiene).")


asyncio.run(main())
