"""Tres servidores de verdad: el portal y dos nodos, con una clase pequeña repartida entre los tres. Un nodo cae a mitad
del reparto y luego caen los dos a la vez. Solo en máquinas desechables: las prepara pruebas/montar_segundo_nodo.sh
con dos nodos, que deja las variables. Las mismas de real_segundo_nodo.py y, para el segundo nodo, acabadas en 2.
El portal tiene que tener libvirt propio. Solo inicia escritorios si le quedan 3 GB libres además de lo que pide cada uno:
con menos memoria pon PUPITRE_CLASE para que quepan en los nodos y el principal se quede sin ninguno.
Cada paso tiene un plazo y, si se pasa, dice cómo está cada escritorio y cada servidor.
    PUPITRE_CAER_MUDO / PUPITRE_VOLVER_MUDO   el primer nodo acepta la conexión y no contesta (su libvirt, en pausa)

    PUPITRE_RAM=768       memoria de cada escritorio
    PUPITRE_CLASE=6       escritorios
    PUPITRE_ESPERA=150    segundos que se vigila cada caída
    PUPITRE_SIN_VERIFICAR=1   certificado propio
Con los nodos en contenedores (contenedores/nodos.sh): PUPITRE_VIRSH_NODO="docker exec pupitre-nodo1-motor-1 virsh -c qemu:///system",
PUPITRE_CAER_APAGADO="nodos tirar 1", PUPITRE_CAER_RED="nodos cortar 1" y los VOLVER con "nodos volver 1".
    python3 pruebas/real_tres_servidores.py
"""
import asyncio
import os
import shlex
import time

import aiohttp

URL = os.environ["PUPITRE_URL"].rstrip("/")
PLANTILLA = os.environ.get("PUPITRE_PLANTILLA", "debian13xfce")
RAM = int(os.environ.get("PUPITRE_RAM", "768"))
CLASE = int(os.environ.get("PUPITRE_CLASE", "6"))
ESPERA = int(os.environ.get("PUPITRE_ESPERA", "150"))


async def orden(linea):
    p = await asyncio.create_subprocess_shell(linea, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    salida = (await p.communicate())[0].decode()
    assert p.returncode == 0, (linea, p.returncode, salida)
    return salida


class Servidor:
    def __init__(self, sufijo):
        self.sufijo = sufijo
        self.direccion = os.environ.get("PUPITRE_NODO" + sufijo, "")
        self.virsh = os.environ["PUPITRE_VIRSH_" + ("NODO" + sufijo if self.direccion else "PRINCIPAL")]
        self.id, self.apagado = 0, False

    async def libvirt(self, *args):
        return (await orden(f"{self.virsh} {shlex.join(args)}")).split()

    async def vivas(self):
        # Apagado de golpe no corre nada, ni hay a quién preguntar.
        return set() if self.apagado else set(await self.libvirt("list", "--name"))

    async def numeros(self):
        return {m: (await self.libvirt("domid", m))[0] for m in await self.vivas()}

    async def caer(self, como):
        await orden(os.environ[f"PUPITRE_CAER_{como}{self.sufijo}"])
        self.apagado = como in ("APAGADO", "MUDO")

    async def volver(self, como):
        await orden(os.environ[f"PUPITRE_VOLVER_{como}{self.sufijo}"])
        self.apagado = False


async def main():
    principal, uno, dos = Servidor("PRINCIPAL"), Servidor(""), Servidor("2")
    principal.direccion, principal.virsh = "", os.environ["PUPITRE_VIRSH_PRINCIPAL"]
    nodos, todos = [uno, dos], [principal, uno, dos]
    ssl = {"ssl": False} if os.environ.get("PUPITRE_SIN_VERIFICAR") else {}
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(force_close=True, **ssl), cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        async def pedir(metodo, ruta, datos=None, bien=(200, 201, 202)):
            async with s.request(metodo, f"{URL}/api/{ruta}", json=datos, headers={"Origin": URL}) as r:
                x = await r.json()
                assert r.status in bien, (metodo, ruta, r.status, x)
                return x

        async def hasta(que, mensaje, segundos, cada=3):
            fin = time.monotonic() + segundos
            while True:
                r = await que()
                if r:
                    return r
                if time.monotonic() >= fin:
                    e = [(x["nombre"], x["estado"], x.get("aviso")) for x in (await escritorios()).values()]
                    n = [(x["nombre"], x["estado"], x["aviso"], x["copias"]) for x in (await lista()).values()]
                    raise AssertionError(f"No ha pasado en {segundos} s: {mensaje}\nEscritorios: {e}\nServidores: {n}")
                await asyncio.sleep(cada)

        async def entrar():
            await pedir("POST", "entrar", {"usuario": os.environ["PUPITRE_USUARIO"], "clave": os.environ["PUPITRE_CLAVE"]})

        async def lista():
            return {n["direccion"]: n for n in (await pedir("GET", "nodos"))["nodos"]}

        async def estan(cuales, estado):
            x = await lista()
            return all(x[n.direccion]["estado"] == estado for n in cuales)

        async def escritorios():
            return {e["id"]: e for e in (await pedir("GET", "estado"))["escritorios"]}

        async def reparto():
            """Qué escritorios corren en cada servidor. Ninguno puede estar en dos."""
            r = []
            for x in todos:
                r.append({m.split("-")[1] for m in await x.vivas()})
            assert sum(map(len, r)) == len(r[0] | r[1] | r[2]), ("Arrancado dos veces", r)
            return r

        await entrar()
        for n in nodos:
            async def visto():
                x = (await lista())[n.direccion]
                return x if x["estado"] in ("conectado", "por-confirmar") else None
            x = await hasta(visto, "el nodo responde", 120)
            n.id = x["id"]
            if x["estado"] != "conectado":
                huella = os.environ["PUPITRE_HUELLA" + n.sufijo]
                assert x["huella"] == huella, x
                await pedir("POST", f"nodos/{n.id}/confirmar", {"huella": huella})
        await hasta(lambda: estan(nodos, "conectado"), "conectados", 60)
        assert not await escritorios() and await reparto() == [set()] * 3, "Hay escritorios de antes"
        print("Tres servidores conectados.", flush=True)
        caidos = []
        try:
            # La clase entera a la vez, y un nodo cae con el reparto a medias (copiando la plantilla, si no la tenía).
            hechos = await asyncio.gather(*(pedir("POST", "escritorios", {"nombre": f"Clase {i}", "plantilla": PLANTILLA, "ram": RAM,
                                                                           "cpu": 1, "red": "internet", "encender": True}) for i in range(CLASE)))
            clase = {x["id"] for x in hechos}

            async def copiando():
                return (await lista())[uno.direccion]["copias"]
            try:
                await hasta(copiando, "copia al primer nodo", 15, 1)
                print("Cae el primer nodo mientras recibe la plantilla.")
            except AssertionError:
                print("Cae el primer nodo (ya tenía la plantilla).")
            await asyncio.sleep(2)
            await uno.caer("APAGADO")
            caidos.append((uno, "APAGADO"))
            caido = time.monotonic()
            await hasta(lambda: estan([uno], "sin-conexion"), "se ve sin conexión", 120)
            donde = (await lista())
            cuantos = [CLASE - donde[uno.direccion]["escritorios"] - donde[dos.direccion]["escritorios"],
                       donde[uno.direccion]["escritorios"], donde[dos.direccion]["escritorios"]]
            print(f"Reparto (principal, uno, dos): {cuantos}", flush=True)
            assert cuantos[1] and cuantos[2], cuantos

            async def los_demas():
                e, r = await escritorios(), await reparto()
                return len(r[0]) == cuantos[0] and len(r[2]) == cuantos[2] and sum(e[i]["estado"] == "listo" for i in r[0] | r[2]) == CLASE - cuantos[1]
            await hasta(los_demas, "los demás arrancan", 240)
            print("Los de los otros dos servidores, listos.", flush=True)

            suyos = [i for i, e in (await escritorios()).items() if "no contesta" in (e["aviso"] or "")]
            assert len(suyos) == cuantos[1], (suyos, await escritorios())
            estados = {i: (await escritorios())[i]["estado"] for i in suyos}
            for i in suyos:
                for o in ("encender", "forzar", "apagar", "reiniciar"):
                    await pedir("POST", f"escritorios/{i}/{o}", {}, bien=(409,))
                await pedir("DELETE", f"escritorios/{i}", bien=(409,))
            await pedir("POST", "escritorios", {"nombre": "Al caído", "plantilla": PLANTILLA, "ram": RAM, "cpu": 1, "red": "internet",
                                                "nodo": uno.id}, bien=(409,))
            antes = await reparto()
            while time.monotonic() < caido + ESPERA:
                assert await reparto() == antes, "Ha cambiado lo que corre"
                assert {i: (await escritorios())[i]["estado"] for i in suyos} == estados
                await asyncio.sleep(10)
            print(f"{time.monotonic() - caido:.0f} s: {len(suyos)} sin conexión ({sorted(set(estados.values()))}), nada creado ni arrancado dos veces.")

            await uno.volver("APAGADO")
            caidos.pop()
            await hasta(lambda: estan([uno], "conectado"), "vuelve", 180)

            async def terminado():
                e = await escritorios()
                for i in suyos:
                    assert e[i]["estado"] != "error", e[i]
                    # Lo que estaba en marcha al caer consta apagado: nadie lo enciende solo.
                    if e[i]["estado"] == "apagado" and estados[i] != "creando":
                        await pedir("POST", f"escritorios/{i}/encender", {})
                r = await reparto()
                return all(e[i]["estado"] == "listo" for i in clase) and len(r[1]) == cuantos[1] and r
            r = await hasta(terminado, "se termina lo pendiente", 300, 5)
            assert [len(x) for x in r] == cuantos and r[0] | r[1] | r[2] == clase, r
            print("Vuelve y se termina lo pendiente: la clase entera en marcha, cada escritorio una vez.", flush=True)

            if os.environ.get("PUPITRE_CAER_MUDO"):
                await uno.caer("MUDO")
                caidos.append((uno, "MUDO"))
                t = time.monotonic()
                await hasta(lambda: estan([uno], "sin-conexion"), "el que calla se ve sin conexión", 90)
                print(f"Un nodo que acepta y no contesta se ve sin conexión a los {time.monotonic() - t:.0f} s.", flush=True)
                otro = sorted(r[2])[0]
                for que, fin in (("forzar", "apagado"), ("encender", "listo")):
                    await pedir("POST", f"escritorios/{otro}/{que}", {})

                    async def queda_otro():
                        return (await escritorios())[otro]["estado"] == fin
                    await hasta(queda_otro, f"{que} en el otro nodo", 60)
                await uno.volver("MUDO")
                caidos.pop()
                await hasta(lambda: estan([uno], "conectado"), "vuelve el que callaba", 120)
                r = await reparto()
                assert [len(x) for x in r] == cuantos, r
                print("El otro nodo ha seguido atendiendo; al volver, las mismas máquinas.", flush=True)

            # Caen los dos nodos a la vez, y el principal se reinicia con ambos caídos.
            numeros = [await x.numeros() for x in todos]
            for n in nodos:
                await n.caer("RED")
                caidos.append((n, "RED"))
            caido = time.monotonic()
            fuera = {i for x in numeros[1:] for i in (m.split("-")[1] for m in x)}

            async def sin():
                e = await escritorios()
                return await estan(nodos, "sin-conexion") and all("no contesta" in (e[i]["aviso"] or "") for i in fuera)
            await hasta(sin, "los dos sin conexión", 120)

            async def rechaza():
                e = await escritorios()
                assert all(e[i]["estado"] == "listo" for i in clase), e
                for i in fuera:
                    await pedir("POST", f"escritorios/{i}/forzar", {}, bien=(409,))
                    await pedir("POST", f"escritorios/{i}/encender", {}, bien=(409,))
                for n in nodos:
                    await pedir("POST", "escritorios", {"nombre": "Al caído", "plantilla": PLANTILLA, "ram": RAM, "cpu": 1,
                                                        "red": "internet", "nodo": n.id}, bien=(409,))
            await rechaza()

            async def igual():
                for x, antes in zip(todos, numeros):
                    assert await x.numeros() == antes, ("Ha cambiado", x.sufijo, antes, await x.numeros())
            await igual()
            await orden(os.environ["PUPITRE_REINICIAR_PORTAL"])

            async def vuelve_portal():
                try:
                    await entrar()
                    return await sin()
                except (aiohttp.ClientError, AssertionError):   # con la entrada delante, un portal parado da 502
                    return False
            await hasta(vuelve_portal, "el portal reiniciado los da sin conexión", 120)
            await rechaza()
            while time.monotonic() < caido + ESPERA:
                await igual()
                await asyncio.sleep(10)
            # Los del principal siguen atendiendo órdenes.
            aqui = next(iter(numeros[0]), "").split("-")[-2:][0]
            for que, fin in (("forzar", "apagado"), ("encender", "listo")) if aqui else ():
                await pedir("POST", f"escritorios/{aqui}/{que}", {})

                async def queda():
                    return (await escritorios())[aqui]["estado"] == fin
                await hasta(queda, f"{que} en el principal", 240)
            numeros[0] = await principal.numeros()
            print("Los dos caídos y el portal reiniciado: los de fuera intactos y rechazados, los del principal atienden.", flush=True)

            for n in nodos:
                await n.volver("RED")
                caidos.pop(0)

            async def limpio():
                e = await escritorios()
                return await estan(nodos, "conectado") and all(e[i]["estado"] == "listo" and not e[i]["aviso"] for i in clase)
            await hasta(limpio, "vuelven los dos", 180)
            await asyncio.sleep(15)
            await igual()
            await reparto()
            print("Vuelven los dos: las mismas máquinas, sin apagar ni encender ninguna.", flush=True)
        finally:
            for n, como in caidos:
                await n.volver(como)
            await entrar()
            await hasta(lambda: estan(nodos, "conectado"), "conectados para eliminar", 180)
            for i, e in (await escritorios()).items():
                if e["estado"] in ("listo", "arrancando", "apagando"):
                    await pedir("POST", f"escritorios/{i}/forzar", {}, bien=(200, 409))
            await asyncio.sleep(10)
            for i in await escritorios():
                await pedir("DELETE", f"escritorios/{i}", bien=(200, 201, 204, 409))
            for x in await pedir("GET", "papelera"):
                await pedir("DELETE", f"papelera/{x['id']}", bien=(200, 201, 202, 204))

        async def vacio():
            return not await escritorios() and await reparto() == [set()] * 3
        await hasta(vacio, "no queda nada", 180)
        print("BIEN")


asyncio.run(main())
