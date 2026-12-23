"""Un Windows de principio a fin con el libvirt de pruebas y un agente fingido: se prepara, se para, pasa a virtio y, si no arranca, vuelve."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time

import aiohttp
from motor_solo import UUID, Lento, inicio
from solo_base import portales, rust

PREPARADO = "Windows ya está preparado."
LENTOS = "sigue con los de antes"


def poner(a):
    inicio(a)
    for i in "cd", "so":
        a.hacer("INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,estado,origen,archivo,dueno,creado,tocado) VALUES(?,?,'','iso',?,2048,'listo','','x.iso',1,0,0)",
                i, i, f"vdi-medio-{i}.iso")
    a.hacer("INSERT INTO ajustes VALUES('windows_cd',?)", json.dumps({"medio": "cd", "huella": "x"}))
    a.hacer("UPDATE escritorios SET so='win11',tarjeta_red='e1000e',disco_bus='sata',video='vga' WHERE id IN('e','f')")
    for i in "ef":
        a.hacer("INSERT INTO escritorio_medios VALUES(?,'cd',0)", i)


async def principal():
    with tempfile.TemporaryDirectory() as t:
        agente = Path(t) / "agente.json"
        dice = {}

        def decir(n, **x):
            dice.setdefault(UUID + str(n), {"listo": False, "marca": None}).update(x)
            (agente.with_suffix(".nuevo")).write_text(json.dumps(dice))
            os.replace(agente.with_suffix(".nuevo"), agente)

        decir(0)
        decir(1)
        os.environ["PUPITRE_LIBVIRT"] = "test:///default"
        os.environ["VDI_PRUEBA_AGENTE_WINDOWS"] = str(agente)
        os.environ["VDI_PRUEBA_WINDOWS_MS"] = "100,20,800,3000"
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c, portales(poner, Lento()) as (a, _, datos, sesiones):
            async with rust(datos) as base:
                async def ver(i):
                    async with c.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                        return next(e for e in (await r.json())["escritorios"] if e["id"] == i)

                async def espera(i, paso, estado, aviso=None, s=15):
                    fin = time.monotonic() + s
                    while True:
                        e = await ver(i)
                        if e["windows"]["paso"] == paso and e["estado"] == estado and (aviso is None or aviso in e["aviso"]):
                            return e
                        assert time.monotonic() < fin, (i, paso, estado, aviso, e)
                        await asyncio.sleep(.05)

                async def encender(i):
                    async with c.post(f"{base}/api/escritorios/{i}/encender", json={}, headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                        assert r.status == 200, await r.text()

                # Sin la marca sigue igual; una que no vale tampoco cuenta.
                await encender("e")
                await espera("e", "", "listo")
                decir(0, marca={"version": 2, "disco": True})
                await asyncio.sleep(.6)
                assert (await ver("e"))["windows"]["paso"] == ""
                decir(0, marca={"version": 1, "disco": True, "remoto": True, "usuario": "profe"})
                await espera("e", "avisado", "listo", PREPARADO)
                # Lo para, le cambia el hardware y lo vuelve a iniciar. Con el agente contestando, ya está y sin CD.
                await espera("e", "probando", "arrancando")
                e = await ver("e")
                assert (e["tarjeta_red"], e["disco_bus"], e["video"]) == ("virtio", "virtio", "virtio"), e
                decir(0, listo=True)
                e = await espera("e", "preparado", "listo")
                assert not e["windows"]["cd"] and e["medios"] == [], e

                # Sin poder tocar el disco, y sin arrancar con virtio: vuelve a lo de antes y lo dice.
                await encender("f")
                await espera("f", "", "listo")
                decir(1, marca={"version": 1, "disco": False, "remoto": False, "usuario": "a;b"})
                await espera("f", "avisado-sata", "listo")
                e = await espera("f", "probando", "arrancando")
                assert (e["tarjeta_red"], e["disco_bus"]) == ("virtio", "sata"), e
                e = await espera("f", "preparado", "arrancando")
                assert (e["tarjeta_red"], e["disco_bus"], e["video"]) == ("e1000e", "sata", "vga"), e
                decir(1, listo=True)
                await espera("f", "preparado", "listo", LENTOS)
    print("windows_ciclo: bien")


if __name__ == "__main__":
    asyncio.run(principal())
