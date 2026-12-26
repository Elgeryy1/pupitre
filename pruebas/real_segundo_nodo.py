"""Dos servidores de verdad: el portal en uno y solo máquinas en el otro. Necesita los dos ya preparados (docs/nodos.md);
con máquinas virtuales desechables los prepara pruebas/montar_segundo_nodo.sh.
Crea un escritorio de prueba en el nodo, lo usa y lo elimina. No toca ningún otro.

    PUPITRE_URL=https://portal   PUPITRE_USUARIO=...   PUPITRE_CLAVE=...   (una cuenta de administración de pruebas)
    PUPITRE_NODO=usuario@servidor    PUPITRE_HUELLA=SHA256:...   (la del servidor, solo para confirmarlo la primera vez)
    PUPITRE_RAM=2048   (memoria del escritorio de prueba)
    PUPITRE_PLANTILLA=debian13xfce   (opcional)   PUPITRE_SIN_VERIFICAR=1   (certificado propio)
    python3 pruebas/real_segundo_nodo.py

Para mirar los dos libvirt (órdenes a las que se añade lo que se pide a virsh):
    PUPITRE_VIRSH_NODO="ssh nodo virsh -c qemu:///system"    PUPITRE_VIRSH_PRINCIPAL="ssh principal virsh -c qemu:///system"
Para dejar el nodo sin conexión (órdenes de consola; solo en máquinas desechables). Cada pareja que exista se prueba:
    PUPITRE_CAER_APAGADO / PUPITRE_VOLVER_APAGADO   apagarlo de golpe
    PUPITRE_CAER_RED / PUPITRE_VOLVER_RED           cortar la red entre los dos, con el nodo vivo
    PUPITRE_CAER_SSH / PUPITRE_VOLVER_SSH           parar solo su SSH
    PUPITRE_REINICIAR_PORTAL                        reinicia el portal con el nodo caído
    PUPITRE_ESPERA=180                              segundos que se vigila cada caída
El escritorio es de una cuenta de alumnado que crea la prueba (y da de baja al acabar), para mirar qué ve ella.
    PUPITRE_LIMPIO="orden"   restaura una copia en un portal recién puesto: recibe la carpeta de la copia y el escritorio,
                             y falla si allí no arranca (lo deja preparado montar_segundo_nodo.sh)
    PUPITRE_VIRSH_NODO2="..."   otro nodo, donde tampoco puede aparecer la máquina
"""
import asyncio
import base64
import json
import os
import secrets
import shlex
import sys
import time

import aiohttp

URL = os.environ["PUPITRE_URL"].rstrip("/")
NODO = os.environ["PUPITRE_NODO"]
PLANTILLA = os.environ.get("PUPITRE_PLANTILLA", "debian13xfce")
ESPERA = int(os.environ.get("PUPITRE_ESPERA", "180"))
RAM = int(os.environ.get("PUPITRE_RAM", "2048"))
CAIDAS = [c for c in ("APAGADO", "RED", "SSH") if os.environ.get("PUPITRE_CAER_" + c)]


async def orden(linea, falla=True):
    p = await asyncio.create_subprocess_shell(linea, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    salida = (await p.communicate())[0].decode()
    assert p.returncode == 0 or not falla, (linea, p.returncode, salida)
    return salida


class Libvirt:
    """El virsh de uno de los dos equipos, si se ha dicho cómo llegar."""
    def __init__(self, cual):
        self.orden = os.environ.get("PUPITRE_VIRSH_" + cual, "")

    async def __call__(self, *args):
        return (await orden(f"{self.orden} {shlex.join(args)}")).split()

    async def vivas(self):
        # Por identificador: el nombre de la máquina cambia cuando cambia su disco.
        return set(await self("list", "--uuid")) if self.orden else set()

    async def todas(self):
        return set(await self("list", "--all", "--uuid")) if self.orden else set()


async def main():
    conector = aiohttp.TCPConnector(ssl=False, force_close=True) if os.environ.get("PUPITRE_SIN_VERIFICAR") else aiohttp.TCPConnector(force_close=True)
    nodo_v, principal_v, otro_v = Libvirt("NODO"), Libvirt("PRINCIPAL"), Libvirt("NODO2")

    async def agente(maquina, que, **args):
        """Una orden al agente de la máquina, a través del virsh del nodo. Dos veces entre comillas: hay dos consolas."""
        pedido = json.dumps({"execute": que, "arguments": args})
        r = await orden(f"{nodo_v.orden} qemu-agent-command {maquina} {shlex.quote(shlex.quote(pedido))}")
        return json.loads(r)["return"]

    async def dentro(maquina, *args):
        pid = (await agente(maquina, "guest-exec", path=args[0], arg=list(args[1:]), **{"capture-output": True}))["pid"]
        for _ in range(60):
            r = await agente(maquina, "guest-exec-status", pid=pid)
            if r["exited"]:
                return base64.b64decode(r.get("out-data", "")).decode().strip()
            await asyncio.sleep(1)
        raise AssertionError(("la orden de dentro no acaba", args))

    async def lo_abierto(maquina):
        """El arranque del sistema y el programa que se dejó abierto: si cambian, no ha seguido donde estaba."""
        return (await dentro(maquina, "/bin/cat", "/proc/sys/kernel/random/boot_id"),
                await dentro(maquina, "/usr/bin/pgrep", "-xf", "sleep 98765"))
    async with aiohttp.ClientSession(connector=conector, cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        async def pedir(metodo, ruta, datos=None, bien=(200, 201, 202)):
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

        async def entrar():
            await pedir("POST", "entrar", {"usuario": os.environ["PUPITRE_USUARIO"], "clave": os.environ["PUPITRE_CLAVE"]})

        async def nodo():
            return next((n for n in (await pedir("GET", "nodos"))["nodos"] if n["direccion"] == NODO), None)

        await entrar()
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

        usuario, provisional = f"prueba{int(time.time())}", None
        persona = await pedir("POST", "personas", {"usuario": usuario, "nombre": "Prueba alumnado", "grupo": "Prueba", "rol": "alumno"})
        su_clave = "Al-" + secrets.token_urlsafe(18)
        sesion_alumnado = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False, force_close=True) if os.environ.get("PUPITRE_SIN_VERIFICAR") else aiohttp.TCPConnector(force_close=True),
                                                cookie_jar=aiohttp.CookieJar(unsafe=True))

        async def como_alumnado(metodo, ruta, datos=None):
            async with sesion_alumnado.request(metodo, f"{URL}/api/{ruta}", json=datos, headers={"Origin": URL}) as r:
                return r.status, await r.json()

        async def ve_el_alumnado(i):
            estado, x = await como_alumnado("GET", "estado")
            assert estado == 200, x
            return next(e for e in x["escritorios"] if e["id"] == i)

        antes_nodo, antes_principal = await nodo_v.todas(), await principal_v.todas()
        antes = time.monotonic()
        nombre = f"Prueba del segundo servidor {int(time.time())}"
        r = await pedir("POST", "escritorios", {"nombre": nombre, "plantilla": PLANTILLA, "ram": RAM,
                                                "cpu": 2, "red": "internet", "nodo": n["id"], "encender": True, "dueno": persona["id"]})
        i = r["id"]
        maquina = None
        assert (await como_alumnado("POST", "entrar", {"usuario": usuario, "clave": persona["clave"]}))[0] == 200
        assert (await como_alumnado("POST", "clave", {"actual": persona["clave"], "nueva": su_clave}))[0] == 200

        async def escritorio():
            return next(e for e in (await pedir("GET", "estado"))["escritorios"] if e["id"] == i)

        async def en(estado, segundos=240):
            async def mira():
                e = await escritorio()
                assert e["estado"] != "error", e
                return e["estado"] == estado
            await hasta(mira, estado, segundos)

        async def donde(encendido):
            """Corre solo en el nodo, o en ninguno; en el principal no existe ni apagado."""
            if nodo_v.orden:
                async def mira():
                    return (maquina in await nodo_v.vivas()) == encendido
                await hasta(mira, f"{maquina} {'encendida' if encendido else 'parada'} en el nodo", 60)
            if principal_v.orden:
                todas = await principal_v.todas()
                assert maquina not in todas and todas == antes_principal, ("El principal tiene máquinas nuevas", todas - antes_principal)

        async def accion(que):
            await pedir("POST", f"escritorios/{i}/{que}", {})

        try:
            await en("listo", 1800)          # la primera vez incluye copiar la plantilla
            print(f"Encendido en el nodo en {time.monotonic() - antes:.0f} s (con la copia, si no estaba).")
            if nodo_v.orden:
                nuevas = await nodo_v.todas() - antes_nodo
                assert len(nuevas) == 1, nuevas
                maquina = nuevas.pop()
                await donde(True)
                print("virsh: corre solo en el nodo.")

            async def miniatura():
                async with s.get(f"{URL}/api/escritorios/{i}/miniatura") as f:
                    return f.status == 200 and len(await f.read()) > 1000
            await hasta(miniatura, "miniatura", 180)
            print("Miniatura: bien.")

            async def consola():
                async with s.ws_connect(f"{URL}/api/escritorios/{i}/pantalla", headers={"Origin": URL}) as ws:
                    saludo = await ws.receive_bytes(timeout=20)
                    assert saludo.startswith(b"RFB "), saludo
                    await ws.send_bytes(saludo[:12])
                    assert await ws.receive_bytes(timeout=20), "la consola no sigue"
            await consola()
            print("Consola: saluda y responde.")

            # Apagar pide al sistema que se apague: hay que esperar a que haya arrancado del todo.
            await asyncio.sleep(40)
            await accion("apagar")
            await en("apagado", 300)
            await donde(False)
            await accion("encender")
            await en("listo")
            await donde(True)
            await accion("forzar")
            await en("apagado")
            await donde(False)
            print("Apagar, encender y forzar: bien.")

            async def disco():
                """El archivo que usa la máquina en marcha, según el nodo."""
                lineas = (await orden(f"{nodo_v.orden} domblklist {maquina}")).split()
                return next(x for x in lineas if x.endswith(".qcow2"))

            async def ya_no_esta(ruta):
                async def mira():
                    return "error" in (await orden(f"{nodo_v.orden} vol-key {ruta}", falla=False)).lower()
                await hasta(mira, f"se borra {ruta} en el nodo", 90)

            async def apartado_o_borrado(ruta):
                """El disco de antes: guardado como punto si en su categoría se guarda lo eliminado; borrado si no, o al quitar el punto."""
                guardados = [x for x in (await pedir("GET", f"discos/{i}"))["puntos"] if x["nombre"] == "Antes de restaurar"]
                if guardados:
                    assert "error" not in (await orden(f"{nodo_v.orden} vol-key {ruta}")).lower()
                    for x in guardados:
                        await pedir("DELETE", f"discos/{i}/puntos/{x['id']}")
                await ya_no_esta(ruta)

            # Restaurar, en marcha y parado: disco nuevo, el de antes guardado o borrado, y arranca de él.
            if maquina:
                await accion("encender")
                await en("listo")
                antes_disco = await disco()
                await accion("restaurar")

                async def cambiado():
                    e = await escritorio()
                    return e["estado"] == "listo" and await disco() != antes_disco if maquina in await nodo_v.vivas() else False
                await hasta(cambiado, "restaurado en marcha", 300)
                await donde(True)
                await apartado_o_borrado(antes_disco)
                await consola()
                antes_disco = await disco()
                await accion("forzar")
                await en("apagado")
                await accion("restaurar")
                await en("apagado")
                await apartado_o_borrado(antes_disco)
                await donde(False)
                await accion("encender")
                await en("listo")
                await donde(True)
                assert await disco() != antes_disco
                await asyncio.sleep(40)
                await hasta(miniatura, "miniatura tras restaurar", 180)
                await accion("forzar")
                await en("apagado")
                print("Restaurar en el nodo, en marcha y parado: bien.")

                # Puntos: guardar con el escritorio en marcha, volver y borrar. Los discos viven en el nodo.
                async def mios_puntos():
                    return (await pedir("GET", f"discos/{i}"))["puntos"]

                await accion("encender")
                await en("listo")
                await asyncio.sleep(40)
                await pedir("POST", f"discos/{i}/puntos", {"nombre": "Real", "parar": True})

                async def guardado():
                    return any(x["nombre"] == "Real" for x in await mios_puntos()) and (await escritorio())["estado"] == "listo"
                await hasta(guardado, "punto guardado y en marcha otra vez", 900)
                punto = next(x for x in await mios_puntos() if x["nombre"] == "Real")
                assert punto["ocupado"] > 0, punto
                await donde(True)
                await accion("forzar")
                await en("apagado")
                await accion("encender")
                await en("listo")
                antes_disco = await disco()
                await accion("forzar")
                await en("apagado")
                await pedir("POST", f"discos/{i}/puntos/{punto['id']}/volver", {})
                await en("apagado", 900)
                await accion("encender")
                await en("listo")
                assert await disco() != antes_disco
                await asyncio.sleep(40)
                await hasta(miniatura, "miniatura tras volver al punto", 180)
                await consola()
                await accion("forzar")
                await en("apagado")
                await pedir("DELETE", f"discos/{i}/puntos/{punto['id']}")
                assert not any(x["id"] == punto["id"] for x in await mios_puntos())
                print("Puntos en el nodo: guardar, volver y borrar: bien.")

                # Suspender y seguir: la misma máquina vuelve donde estaba, sin arrancar de nuevo.
                await accion("encender")
                await en("listo")
                await asyncio.sleep(40)
                # Con la salida a ningún sitio: si no, el agente espera a que acabe lo que se deja abierto.
                await dentro(maquina, "/bin/sh", "-c", "setsid -f sleep 98765 >/dev/null 2>&1 </dev/null")
                abierto = await lo_abierto(maquina)
                assert abierto[1], "no ha quedado nada abierto"
                await accion("suspender")
                await en("suspendido", 900)
                await donde(False)
                antes = time.monotonic()
                await accion("encender")
                await en("listo", 900)
                await donde(True)
                await hasta(miniatura, "miniatura al seguir", 180)
                await consola()

                async def sigue():
                    try:
                        return await lo_abierto(maquina)
                    except (AssertionError, json.JSONDecodeError, KeyError):   # el agente tarda un momento en contestar
                        return None
                assert await hasta(sigue, "el agente contesta al seguir", 90) == abierto, "no ha seguido donde estaba"
                print(f"Mismo arranque y mismo programa abierto. Sigue donde estaba en {time.monotonic() - antes:.0f} s.")
                await accion("suspender")
                await en("suspendido", 900)
                await accion("descartar")
                await en("apagado")
                print("Suspender, seguir y descartar en el nodo: bien.")

                # La copia del centro trae el disco del nodo, parado y en marcha.
                async def copia():
                    await pedir("POST", "copias", {})

                    async def acabada():
                        return not (await pedir("GET", "copias"))["trabajo"]
                    await hasta(acabada, "copia terminada", 1800)
                    ultima = (await pedir("GET", "copias"))["ultima"]
                    assert ultima["ok"], ultima
                    suyo = next(x for x in (await pedir("GET", "copias/escritorios"))["escritorios"] if x["id"] == i)
                    assert suyo["copia"] == ultima["copia"], (suyo, ultima)
                    await pedir("POST", f"copias/{ultima['copia']}/comprobar", {})
                    await hasta(acabada, "copia comprobada", 1800)
                    if os.environ.get("PUPITRE_LIMPIO"):
                        ruta = (await pedir("GET", "copias"))["ruta"] + "/" + ultima["copia"]
                        antes_alli = await nodo_v.todas(), await nodo_v.vivas()
                        print(await orden(f"{os.environ['PUPITRE_LIMPIO']} {shlex.quote(ruta)} {shlex.quote(i)}"))
                        # El portal restaurado no toca el nodo: allí todo sigue como estaba.
                        assert (await nodo_v.todas(), await nodo_v.vivas()) == antes_alli, "el portal restaurado ha tocado el nodo"
                        print(f"Restaurada en limpio y arrancado allí: {ultima['copia']}.")

                await copia()
                await asyncio.sleep(2)
                await accion("encender")
                await en("listo")
                await asyncio.sleep(40)
                await copia()
                await accion("forzar")
                await en("apagado")
                print("Copia de seguridad con el disco del nodo, parado y en marcha: bien.")

            for caida in CAIDAS:
                await accion("encender")
                await en("listo")
                await donde(True)
                await asyncio.sleep(30)
                numero = await nodo_v("domid", maquina) if maquina else None
                print(f"--- Nodo sin conexión: {caida.lower()}", flush=True)
                await orden(os.environ["PUPITRE_CAER_" + caida])
                try:
                    caido = time.monotonic()

                    async def sin():
                        return (await nodo())["estado"] == "sin-conexion" and "no contesta" in ((await escritorio())["aviso"] or "")
                    await hasta(sin, "se ve sin conexión", 120)
                    print(f"El portal lo dice a los {time.monotonic() - caido:.0f} s.")
                    print(f"  Administración ve en el escritorio: {(await escritorio())['aviso']!r}")
                    print(f"  Administración ve en el servidor: {(await nodo())['estado']!r} {(await nodo()).get('aviso')!r}")
                    e = await ve_el_alumnado(i)
                    print(f"  El alumnado ve: estado {e['estado']!r}, aviso {e['aviso']!r}")
                    assert e["aviso"] == "El servidor de este escritorio no contesta. Sigue como estaba.", e
                    for que in ("apagar", "encender"):
                        c, x = await como_alumnado("POST", f"escritorios/{i}/{que}", {})
                        print(f"  El alumnado, al pedir {que}: {c} {x.get('error')!r}")
                        assert c == 409 and x.get("error"), (c, x)

                    async def rechaza():
                        for metodo, ruta, datos in [("POST", f"escritorios/{i}/{o}", {}) for o in ("apagar", "forzar", "encender", "reiniciar")] + [
                                ("DELETE", f"escritorios/{i}", None),
                                ("POST", "escritorios", {"nombre": "Al caído", "plantilla": PLANTILLA, "ram": RAM, "cpu": 2,
                                                         "red": "internet", "nodo": n["id"], "encender": True})]:
                            x = await pedir(metodo, ruta, datos, bien=(409,))
                            assert x.get("error"), x
                        e = await escritorio()
                        assert e["estado"] == "listo" and "no contesta" in e["aviso"], e
                    await rechaza()
                    print("Órdenes rechazadas (409).")

                    fin, reiniciado, veces = caido + ESPERA, False, 0
                    while time.monotonic() < fin:
                        e = await escritorio()
                        assert e["estado"] == "listo", e
                        if maquina and principal_v.orden:
                            assert await principal_v.todas() == antes_principal, "El principal ha definido una máquina"
                        if maquina and otro_v.orden:
                            assert maquina not in await otro_v.todas(), "Se ha definido en el otro nodo"
                        if maquina and caida != "APAGADO":
                            assert maquina in await nodo_v.vivas(), "La máquina del nodo se ha parado"
                            assert await nodo_v("domid", maquina) == numero, "Se ha reiniciado"
                        veces += 1
                        if not reiniciado and time.monotonic() > caido + ESPERA / 2 and os.environ.get("PUPITRE_REINICIAR_PORTAL"):
                            await orden(os.environ["PUPITRE_REINICIAR_PORTAL"])
                            reiniciado = True

                            async def vuelve():
                                try:
                                    await entrar()
                                    return await sin()
                                except (aiohttp.ClientError, AssertionError):   # con la entrada delante, un portal parado da 502
                                    return False
                            await hasta(vuelve, "el portal reiniciado dice que sigue sin conexión", 120)
                            await rechaza()
                            print("Portal reiniciado con el nodo caído: sigue igual y rechaza.")
                        await asyncio.sleep(10)
                    print(f"{time.monotonic() - caido:.0f} s vigilando ({veces} miradas): sin duplicados.")
                finally:
                    await orden(os.environ["PUPITRE_VOLVER_" + caida])
                await hasta(conectado, "vuelve a conectar", 180)
                # Al volver no aparece en ningún otro sitio. Si el nodo estuvo apagado, puede que allí ya no esté definida.
                if maquina:
                    assert maquina not in await principal_v.todas() | await otro_v.todas()

                if caida == "APAGADO":
                    await en("apagado", 120)
                    for _ in range(6):
                        await asyncio.sleep(5)
                        assert (await escritorio())["estado"] == "apagado", "Se ha vuelto a encender solo"
                        await donde(False)
                    print("Vuelve: el escritorio consta apagado, como está, y no se enciende solo.")
                else:
                    async def limpio():
                        return (await escritorio())["estado"] == "listo" and not (await escritorio())["aviso"]
                    await hasta(limpio, "vuelve sin aviso", 60)
                    await asyncio.sleep(10)
                    await donde(True)
                    assert not maquina or await nodo_v("domid", maquina) == numero, "Se ha apagado o encendido otra vez"
                    await consola()
                    print("Vuelve: sigue la misma máquina en marcha, sin apagarla ni encenderla.")
                    await accion("forzar")
                    await en("apagado")
                    await donde(False)
        finally:
            await entrar()
            await hasta(conectado, "conectado para eliminar", 180)
            await pedir("DELETE", f"escritorios/{i}", bien=(200, 201, 204))
            for x in await pedir("GET", "papelera"):
                if x.get("nombre") == nombre:
                    await pedir("DELETE", f"papelera/{x['id']}", bien=(200, 201, 202, 204))
            print("Escritorio de prueba eliminado.")
            await sesion_alumnado.close()
            await pedir("DELETE", f"personas/{persona['id']}", bien=(200, 201, 202, 204, 409))

        if maquina:
            async def borrada():
                return maquina not in await nodo_v.todas()
            await hasta(borrada, "la máquina desaparece del nodo", 90)
        print("BIEN" + (f": caídas probadas: {', '.join(CAIDAS).lower()}" if CAIDAS else ""))


asyncio.run(main())
