"""La dirección en la red con internet: la dice el agente, solo a quien ve el escritorio, y nada raro pasa."""
import asyncio
import json
import time
from contextlib import suppress

import aiohttp
from solo_base import portales, rust


def red(*ips):
    return {"return": [{"name": "eth0", "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": x} for x in ips]}]}


class Agente:
    def __init__(self):
        self.dice, self.preguntas = red(), 0

    async def atender(self, lee, escribe):
        with suppress(OSError):
            while x := await lee.readline():
                o = json.loads(x)
                if o["execute"] == "guest-sync":
                    dice = {"return": o["arguments"]["id"]}
                else:
                    assert o == {"execute": "guest-network-get-interfaces"}, o
                    self.preguntas += 1
                    dice = self.dice
                if dice is None:
                    continue                    # mudo
                escribe.write((dice if isinstance(dice, bytes) else json.dumps(dice).encode()) + b"\n")
                await escribe.drain()
        escribe.close()


def preparar(a):
    for ident, dueno, estado, con in (("con", 4, "listo", "internet"), ("aislada", 4, "listo", "aislada"), ("parado", 4, "apagado", "internet"),
                                      ("sin-agente", 4, "listo", "internet"), ("ajeno", 2, "listo", "internet")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)"
                " VALUES(?,?,?,1,'debian13xfce',?,?,1024,1,?,?,1,'linux')", ident, ident, dueno, "vdi-" + ident, ident, con, estado)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        agentes = {i: Agente() for i in ("con", "aislada", "parado", "ajeno")}
        (datos / "agentes").mkdir()
        servidores = [await asyncio.start_unix_server(x.atender, datos / "agentes" / ("vdi-" + i)) for i, x in agentes.items()]
        try:
            async with rust(datos) as url:
                async def api(quien, ruta, cod=200):
                    cab = {"Cookie": "vdi_sesion=" + sesiones[quien]} if quien else {}
                    async with cliente.get(f"{url}/api/{ruta}", headers=cab) as r:
                        res = await r.json()
                        assert r.status == cod, (quien, ruta, r.status, res)
                        return res

                async def ip(i, quien="alumno", cod=200):
                    return await api(quien, f"recursos/escritorio/{i}/ip", cod)

                con = agentes["con"]
                con.dice = red("127.0.0.1", "10.77.0.23", "172.17.0.1", "10.100.1.5", "fe80::1", "10.77.0.23")
                for quien in ("alumno", "admin"):
                    assert await ip("con", quien) == {"ip": ["10.77.0.23"]}
                # Denegado: ni se le pregunta a la máquina.
                await ip("ajeno", cod=404)
                await ip("no-hay", cod=404)
                await ip("con", None, 401)
                for i in ("aislada", "parado", "sin-agente"):
                    assert await ip(i) == {"ip": []}, i
                assert not any(agentes[i].preguntas for i in ("aislada", "parado", "ajeno"))
                # El estado no pregunta nada a nadie.
                antes = con.preguntas
                await api("alumno", "estado")
                assert con.preguntas == antes
                # Respuestas absurdas.
                nada = (b"basura", {"return": "10.77.0.9"}, {"return": [{"ip-addresses": "10.77.0.9"}]}, {"error": {"desc": "10.77.0.9"}},
                        red("<img src=x>", "10.77.0.1", "10.77.0.255", "10.77.0.0", "8.8.8.8", "10.77.0.9 ", 7, None),
                        b'{"return":[' * 3000, {"return": [{"ip-addresses": [{"ip-address": "10.77.0.9"}]}], "x": "y" * (300 << 10)})
                for dice in nada:
                    con.dice = dice
                    assert await ip("con") == {"ip": []}, str(dice)[:80]
                con.dice = red(*(f"10.77.0.{n}" for n in range(10, 250)))
                assert await ip("con") == {"ip": [f"10.77.0.{n}" for n in range(10, 14)]}
                # Mudo: se deja en pocos segundos y, mientras, el portal contesta.
                con.dice, t = None, time.monotonic()
                espera = asyncio.create_task(ip("con"))
                await asyncio.sleep(.3)
                await api("alumno", "estado")
                assert time.monotonic() - t < 2 and not espera.done()
                assert await espera == {"ip": []} and time.monotonic() - t < 12
        finally:
            for s in servidores:
                s.close()


if __name__ == "__main__":
    asyncio.run(main())
