"""El almacén de paquetes contra un repositorio de mentira: quién lo gobierna, adónde deja ir, una sola descarga para
varios, lo que no se guarda, el corte a mitad (del repositorio y del portal) y lo que se pone en cada escritorio."""
import asyncio
import base64
import hashlib
import inspect
import json
import os
import socket

import aiohttp
from solo_base import portales, rust


def libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PUERTO, ORIGEN = libre(), libre()
os.environ["VDI_PRUEBA_ALMACEN"] = f"127.0.0.1:{PUERTO}"
os.environ["VDI_PRUEBA_ORIGEN"] = f"127.0.0.1:{ORIGEN}"
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
PAQUETE = bytes(range(256)) * 4096
HUELLA = hashlib.sha256(b"indice").hexdigest()
DEB = "http://deb.debian.org/debian/pool/main/h/hola/hola_1_amd64.deb"


class Repositorio:
    def __init__(self):
        self.pedidas, self.corta, self.seguir = [], False, asyncio.Event()
        self.seguir.set()

    async def atender(self, lee, escribe):
        cabeza = (await lee.readuntil(b"\r\n\r\n")).decode()
        ruta = cabeza.split()[1]
        anfitrion = next(x.split(":", 1)[1].strip() for x in cabeza.split("\r\n") if x.lower().startswith("host:"))
        self.pedidas.append((anfitrion, ruta))
        estado, extra, cuerpo = "200 OK", "", PAQUETE
        if "salta-fuera" in ruta:
            estado, extra, cuerpo = "302 Found", "Location: http://10.77.0.1:8089/api/estado\r\n", b""
        elif "salta-dentro" in ruta:
            estado, extra, cuerpo = "302 Found", "Location: http://security.debian.org/debian-security/pool/x.deb\r\n", b""
        elif "no-esta" in ruta:
            estado, cuerpo = "404 Not Found", b"no"
        elif "InRelease" in ruta:
            cuerpo = b"firmado %d" % len(self.pedidas)
        elif "by-hash" in ruta:
            cuerpo = b"indice"
        escribe.write(f"HTTP/1.1 {estado}\r\n{extra}Content-Length: {len(cuerpo)}\r\nConnection: close\r\n\r\n".encode())
        mitad = len(cuerpo) // 2
        escribe.write(cuerpo[:mitad])
        await escribe.drain()
        await self.seguir.wait()
        if not self.corta:
            escribe.write(cuerpo[mitad:])
            await escribe.drain()
        escribe.close()


class Agente:
    """El agente de un escritorio: apunta los guiones que le llegan."""
    def __init__(self):
        self.guiones = []

    async def atender(self, lee, escribe):
        while linea := await lee.readline():
            o = json.loads(linea)
            a = o.get("arguments", {})
            if o["execute"] == "guest-sync":
                r = a["id"]
            elif o["execute"] == "guest-exec":
                self.guiones.append(base64.b64decode(a["input-data"]).decode())
                assert "apt" not in json.dumps(a["arg"]), "el guion va por la entrada"
                r = {"pid": 1}
            else:
                r = {"exited": True, "exitcode": 0}
            escribe.write(json.dumps({"return": r}).encode() + b"\n")
            await escribe.drain()


def preparar(a):
    for ident, estado, red in (("con", "listo", "internet"), ("sin", "listo", "aislada"), ("parado", "apagado", "internet")):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)"
                " VALUES(?,?,4,3,'debian13xfce',?,?,1024,1,?,?,1,'linux')", ident, ident, "vdi-" + ident, ident, red, estado)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        repo, agentes = Repositorio(), {i: Agente() for i in ("con", "sin", "parado")}
        fuera = await asyncio.start_server(repo.atender, "127.0.0.1", ORIGEN)
        (datos / "agentes").mkdir()
        servidores = [await asyncio.start_unix_server(x.atender, datos / "agentes" / ("vdi-" + i)) for i, x in agentes.items()]
        url, portal = "", None

        async def arrancar():
            nonlocal url, portal
            portal = rust(datos)
            url = await portal.__aenter__()

        async def api(quien, metodo, ruta="", cuerpo=None, cod=200):
            cab = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones[quien]}
            async with cliente.request(metodo, f"{url}/api/almacen-paquetes{ruta}", json=cuerpo, headers=cab) as r:
                res = await r.json()
                assert r.status == cod, (quien, metodo, ruta, cuerpo, r.status, res)
                return res

        async def hasta(cumple, que, plazo=15):
            for _ in range(plazo * 10):
                r = cumple()
                if await r if inspect.isawaitable(r) else r:
                    return
                await asyncio.sleep(0.1)
            raise AssertionError(que)

        async def baja(u, metodo="GET"):
            """Por el intermediario, como apt. Devuelve el código y el cuerpo; nada si se corta."""
            try:
                async with cliente.request(metodo, u, proxy=f"http://127.0.0.1:{PUERTO}", allow_redirects=False) as r:
                    return r.status, await r.read()
            except aiohttp.ClientError:
                return None

        async def abierta():
            return (await api("admin", "GET"))["abierta"]

        def guardados():
            return sorted(x.name for x in (datos / "paquetes").iterdir())

        await arrancar()
        try:
            # De fábrica está apagado: ni puerta ni nada en los escritorios.
            r = await api("admin", "GET")
            assert r["activo"] is False and r["abierta"] is False and r["tope_gb"] == 10 and "deb.debian.org" in r["sitios"], r
            assert await baja(DEB) is None and not any(x.guiones for x in agentes.values())
            bien = {"activo": True, "tope_gb": 1, "sitios": ["deb.debian.org", "security.debian.org"]}
            for quien in ("gestor", "docente", "alumno"):
                await api(quien, "GET", cod=403)
                await api(quien, "POST", cuerpo=bien, cod=403)
                await api(quien, "POST", "/vaciar", {}, cod=403)
            for mal in ({"sitios": ["10.0.0.1"]}, {"sitios": ["localhost"]}, {"sitios": ["a.org/x"]}, {"sitios": []}, {"tope_gb": 0}, {"tope_gb": "1"}, {"activo": "si"}):
                await api("admin", "POST", cuerpo={**bien, **mal}, cod=400)
            await api("admin", "POST", cuerpo=bien)
            await hasta(abierta, "no abre la puerta")

            # Solo se le pone al que está en marcha y tiene internet.
            await hasta(lambda: agentes["con"].guiones, "no configura el escritorio")
            await asyncio.sleep(1)
            g = agentes["con"].guiones
            assert len(g) == 1 and "Proxy-Auto-Detect" in g[0] and "deb.debian.org security.debian.org" in g[0] and "10.77.0.1" in g[0], g
            assert not agentes["sin"].guiones and not agentes["parado"].guiones

            # Adónde no se puede ir: ni fuera de la lista, ni a la red de casa, ni al propio servidor, ni con saltos.
            for u in ("http://ejemplo.org/x.deb", "http://127.0.0.1/x", "http://10.77.0.1:8089/api/estado", "http://169.254.169.254/latest",
                      "http://deb.debian.org:8089/x", "http://es.archive.ubuntu.com/ubuntu/pool/x.deb"):
                assert (await baja(u))[0] == 403, u
            assert (await baja(DEB, "POST"))[0] == 405 and (await baja(DEB, "DELETE"))[0] == 405 and not repo.pedidas
            assert (await baja("http://deb.debian.org/debian/pool/salta-fuera.deb"))[0] == 502
            assert (await baja("http://deb.debian.org/debian/salta-fuera"))[0] == 502
            assert not any(h == "10.77.0.1" for h, _ in repo.pedidas)
            assert await baja("http://deb.debian.org/debian/pool/salta-dentro.deb") == (200, PAQUETE)
            assert (await baja("http://deb.debian.org/debian/pool/no-esta.deb"))[0] == 404
            await api("admin", "POST", "/vaciar", {})
            assert guardados() == []

            # Diez a la vez: una sola descarga de internet, y todos reciben lo mismo.
            repo.pedidas.clear()
            repo.seguir.clear()
            diez = [asyncio.create_task(baja(DEB)) for _ in range(10)]
            await asyncio.sleep(1)
            assert len(repo.pedidas) == 1 and not any(t.done() for t in diez), repo.pedidas
            repo.seguir.set()
            assert await asyncio.gather(*diez) == [(200, PAQUETE)] * 10
            assert await baja(DEB) == (200, PAQUETE) and len(repo.pedidas) == 1 and len(guardados()) == 1
            r = await api("admin", "GET")
            assert r["archivos"] == 1 and r["ocupado"] == len(PAQUETE) and r["servidos"] >= 11 * len(PAQUETE) and r["de_fuera"] < 4 * len(PAQUETE), r

            # Los índices firmados no se guardan; los pedidos por su huella, solo si la huella es esa.
            repo.pedidas.clear()
            a, b = [await baja("http://deb.debian.org/debian/dists/trixie/InRelease") for _ in range(2)]
            assert a[0] == b[0] == 200 and a[1] != b[1] and len(repo.pedidas) == 2
            por_huella = "http://deb.debian.org/debian/dists/trixie/main/by-hash/SHA256/"
            assert await baja(por_huella + HUELLA) == (200, b"indice") and len(guardados()) == 2
            assert (await baja(por_huella + "0" * 64)) in (None, (200, b"indice"), (502, b"El repositorio no lo ha dado.\n")) and len(guardados()) == 2

            # El repositorio corta a mitad: quien lo pedía lo nota y no queda nada; a la siguiente entero.
            otro = DEB.replace("hola_1", "hola_2")
            repo.corta = True
            r = await baja(otro)
            assert r is None or r[0] == 502, r
            await asyncio.sleep(0.3)
            assert len(guardados()) == 2, guardados()
            repo.corta = False
            assert await baja(otro) == (200, PAQUETE) and len(guardados()) == 3

            # El portal muere a mitad: lo que quedó a medias no se sirve después.
            tercero = DEB.replace("hola_1", "hola_3")
            repo.seguir.clear()
            a_medias = asyncio.create_task(baja(tercero))
            await hasta(lambda: any(x.endswith(".parte") for x in guardados()), "no empieza")
            await portal.__aexit__(None, None, None)
            assert (await a_medias) is None
            repo.seguir.set()
            await arrancar()
            await hasta(abierta, "no vuelve a abrir")
            assert not any(x.endswith(".parte") for x in guardados()) and len(guardados()) == 3, guardados()
            repo.pedidas.clear()
            assert await baja(tercero) == (200, PAQUETE) and len(repo.pedidas) == 1

            # Al apagarlo se cierra la puerta y se quita lo puesto.
            await hasta(lambda: len(agentes["con"].guiones) >= 2, "no lo vuelve a poner tras reiniciar")
            antes = len(agentes["con"].guiones)
            await api("admin", "POST", cuerpo={**bien, "activo": False})
            await hasta(lambda: len(agentes["con"].guiones) > antes, "no lo quita")
            assert agentes["con"].guiones[-1].startswith("set -- 'quitar'\n")
            assert await baja(DEB) is None and not (await api("admin", "GET"))["abierta"]
        finally:
            await portal.__aexit__(None, None, None)
            fuera.close()
            for s in servidores:
                s.close()
    print("Almacén de paquetes: bien")


if __name__ == "__main__":
    asyncio.run(main())
