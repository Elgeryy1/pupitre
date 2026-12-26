"""SSH y web de un escritorio que vive en otro servidor, con dos servidores de verdad. Necesita los dos ya preparados;
con máquinas virtuales desechables los prepara pruebas/montar_segundo_nodo.sh. Crea un escritorio y una cuenta de prueba,
y los elimina. Mide además lo que se tarda en entrar y en listar puertos.

    PUPITRE_URL PUPITRE_USUARIO PUPITRE_CLAVE PUPITRE_NODO PUPITRE_HUELLA   como en real_segundo_nodo.py
    PUPITRE_SSH=servidor:puerto        por donde se llega a la entrada SSH del portal (sus webs, en los puertos que él diga)
    PUPITRE_VIRSH_NODO  PUPITRE_VIRSH_PRINCIPAL     virsh de cada equipo
    PUPITRE_EN_NODO="... sudo"         órdenes de administración en el nodo
    PUPITRE_CAER_RED / PUPITRE_VOLVER_RED  (o _SSH)  cortar y devolver la conexión entre los dos
    PUPITRE_PLANTILLA=debian13xfce     con openssh-server, qemu-guest-agent y python3
    python3 pruebas/real_segundo_nodo_entradas.py
"""
import asyncio
import json
import os
import secrets
import shlex
import tempfile
import time

import aiohttp

URL = os.environ["PUPITRE_URL"].rstrip("/")
NODO = os.environ["PUPITRE_NODO"]
SSH = os.environ["PUPITRE_SSH"].rsplit(":", 1)
VIRSH, PRINCIPAL = os.environ["PUPITRE_VIRSH_NODO"], os.environ["PUPITRE_VIRSH_PRINCIPAL"]
EN_NODO = os.environ["PUPITRE_EN_NODO"]
CAIDA = next(c for c in ("RED", "SSH") if os.environ.get("PUPITRE_CAER_" + c))
MIOS = os.environ.get("PUPITRE_MIOS", "/home/pupitre/.pupitre-nodo/mios")
CAIDO = "El servidor de este escritorio no contesta. Sigue como estaba."


async def orden(linea, falla=True, entrada=None, segundos=120):
    p = await asyncio.create_subprocess_shell(linea, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                              stderr=asyncio.subprocess.PIPE)
    try:
        sale, mal = await asyncio.wait_for(p.communicate(entrada), segundos)
    except TimeoutError:
        p.kill()
        raise AssertionError(("no acaba", linea)) from None
    assert p.returncode == 0 or not falla, (linea, p.returncode, sale[-2000:], mal[-2000:])
    return p.returncode, sale, mal.decode(errors="replace")


async def virsh(cual, *args):
    return (await orden(f"{cual} {shlex.join(args)}"))[1].decode()


async def hasta(que, mensaje, segundos, cada=1):
    fin = time.monotonic() + segundos
    while True:
        r = await que()
        if r:
            return r
        assert time.monotonic() < fin, "No ha pasado: " + mensaje
        await asyncio.sleep(cada)


def sesion():
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False, force_close=True), cookie_jar=aiohttp.CookieJar(unsafe=True))


async def pedir(s, metodo, ruta, datos=None, bien=(200, 201, 202, 204)):
    async with s.request(metodo, f"{URL}/api/{ruta}", json=datos, headers={"Origin": URL}) as r:
        x = await r.json() if r.content_type == "application/json" else await r.text()
        assert r.status in bien, (metodo, ruta, r.status, x)
        return x


async def main():
    carpeta = tempfile.TemporaryDirectory()
    k = carpeta.name + "/clave"
    await orden(f"ssh-keygen -q -t ed25519 -N '' -f {k}")
    admin, alumno = sesion(), sesion()
    abiertas, deshacer = [], []
    inicio = time.monotonic()

    def paso(texto):
        print(f"[{time.monotonic() - inicio:4.0f} s] {texto}", flush=True)

    try:
        await pedir(admin, "POST", "entrar", {"usuario": os.environ["PUPITRE_USUARIO"], "clave": os.environ["PUPITRE_CLAVE"]})

        async def nodo():
            return next((n for n in (await pedir(admin, "GET", "nodos"))["nodos"] if n["direccion"] == NODO), None)

        async def visto():
            n = await nodo()
            return n and n["estado"] in ("conectado", "por-confirmar") and n
        n = await hasta(visto, "el nodo responde", 120, 2)
        if n["estado"] != "conectado":
            assert n["huella"] == os.environ["PUPITRE_HUELLA"], ("otra huella", n["huella"])
            await pedir(admin, "POST", f"nodos/{n['id']}/confirmar", {"huella": n["huella"]})

        async def conectado():
            return (await nodo())["estado"] == "conectado"
        await hasta(conectado, "conectado", 60)

        # Una cuenta de alumnado con SSH y web, con su clave. Al acabar, los ajustes quedan como estaban.
        usuario = f"prueba{int(time.time())}"
        persona = await pedir(admin, "POST", "personas", {"usuario": usuario, "nombre": "Prueba entradas", "grupo": "Prueba", "rol": "alumno"})
        deshacer.append(lambda: pedir(admin, "DELETE", f"personas/{persona['id']}", bien=(200, 201, 202, 204, 409)))
        antes = await pedir(admin, "GET", "ajustes/entradas")
        deshacer.append(lambda: pedir(admin, "POST", "ajustes/entradas", {
            "ssh": antes["ssh"]["activa"], "web": antes["web"]["activa"],
            "quien": {q: antes[q]["quien"] for q in ("ssh", "web")}}))
        quien = [{"con": "persona", "valor": str(persona["id"])}]

        async def permisos(ssh):
            await pedir(admin, "POST", "ajustes/entradas", {"ssh": True, "web": True, "quien": {"ssh": ssh, "web": quien}})
        await permisos(quien)
        await pedir(alumno, "POST", "entrar", {"usuario": usuario, "clave": persona["clave"]})
        await pedir(alumno, "POST", "clave", {"actual": persona["clave"], "nueva": "Al-" + secrets.token_urlsafe(18)})
        with open(k + ".pub") as f:
            await pedir(alumno, "POST", "claves-ssh", {"clave": f.read(), "nombre": "prueba"})

        principal = await virsh(PRINCIPAL, "list", "--all", "--uuid")
        antes_nodo = set((await virsh(VIRSH, "list", "--all", "--uuid")).split())
        nombre = f"Prueba de entradas {int(time.time())}"
        r = await pedir(admin, "POST", "escritorios", {
            "nombre": nombre, "plantilla": os.environ.get("PUPITRE_PLANTILLA", "debian13xfce"),
            "ram": int(os.environ.get("PUPITRE_RAM", "1024")), "cpu": 2, "red": "internet", "nodo": n["id"], "encender": True,
            "dueno": persona["id"]})
        i = r["id"]

        async def eliminar():
            await hasta(conectado, "conectado para eliminar", 180, 3)
            await pedir(admin, "POST", f"escritorios/{i}/forzar", bien=(200, 201, 202, 204, 409))
            await hasta(apagado, "apagado para eliminar", 90, 2)
            await pedir(admin, "DELETE", f"escritorios/{i}")
            for x in await pedir(admin, "GET", "papelera"):
                if x["nombre"] == nombre:
                    await pedir(admin, "DELETE", f"papelera/{x['id']}")

        async def apagado():
            return next(e for e in (await pedir(admin, "GET", "estado"))["escritorios"] if e["id"] == i)["estado"] in ("apagado", "error")
        deshacer.append(eliminar)

        async def escritorio():
            e = next(e for e in (await pedir(admin, "GET", "estado"))["escritorios"] if e["id"] == i)
            assert e["estado"] != "error", e
            return e

        async def listo():
            return (await escritorio())["estado"] == "listo"
        await hasta(listo, "listo", 1200, 3)
        maquina = (set((await virsh(VIRSH, "list", "--all", "--uuid")).split()) - antes_nodo).pop()

        async def agente():
            pedido = shlex.quote(json.dumps({"execute": "guest-ping"}))
            return (await orden(f"{VIRSH} qemu-agent-command {maquina} {shlex.quote(pedido)}", falla=False))[0] == 0
        await hasta(agente, "el agente del escritorio contesta", 300, 2)
        paso("Escritorio en marcha en el nodo, con su agente.")

        opciones = (f"-F /dev/null -i {k} -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes "
                    f"-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=20")

        def linea(que, mas=""):
            return f"ssh {opciones} -p {SSH[1]} {mas} {i}@{SSH[0]} {shlex.quote(que)}"

        async def ssh(que, mas="", entrada=None, falla=False):
            return await orden(linea(que, mas), falla, entrada, 90)

        async def entradas_nodo():
            """Las conexiones que el principal ha abierto con el nodo, según su SSH."""
            return (await orden(f"{EN_NODO} journalctl -u sshd-nodo -q --no-pager", falla=False))[1].count(b"Accepted publickey")

        async def medir(que, hacer):
            a, t = await entradas_nodo(), time.monotonic()
            r = await hacer()
            print(f"  MEDIDA {que}: {time.monotonic() - t:.2f} s, {await entradas_nodo() - a} conexiones SSH con el nodo", flush=True)
            return r

        # El nodo solo enlaza con lo que apuntó como de este principal. Antes de la primera conexión: después se reutiliza.
        disco = next(x for x in (await virsh(VIRSH, "domblklist", maquina)).split() if x.endswith(".qcow2")).rsplit("/", 1)[1]
        apartado = f"/home/pupitre/{disco}.apartado"
        await orden(f"{EN_NODO} mv {MIOS}/{disco} {apartado}")

        async def devolver():
            await orden(f"{EN_NODO} mv {apartado} {MIOS}/{disco}", falla=False)
        deshacer.append(devolver)
        c, sale, mal = await ssh("echo no")
        assert c != 0 and b"no" not in sale and "Pupitre:" in mal, (c, sale, mal)
        await devolver()
        assert await virsh(PRINCIPAL, "list", "--all", "--uuid") == principal
        paso("Sin el disco apuntado en el nodo, se niega: " + mal.strip())

        for vez in ("primera vez", "segunda", "tercera"):
            c, sale, mal = await medir(f"entrar por SSH, {vez}", lambda: ssh("echo dentro; cat /proc/sys/kernel/hostname"))
            assert c == 0 and sale.startswith(b"dentro\n"), (c, sale, mal)
        for vez in range(3):
            await medir(f"listar puertos, vez {vez + 1}", lambda: pedir(alumno, "GET", f"entradas/{i}/puertos"))
        paso("Orden: bien.")

        c, sale, mal = await ssh("", "-tt", b"stty size; echo $((6*7))\nexit\n")
        assert b"42" in sale, (c, sale, mal)
        dato, sube, baja = secrets.token_bytes(1 << 20), carpeta.name + "/sube", carpeta.name + "/baja"
        with open(sube, "wb") as f:
            f.write(dato)
        await orden(f"sftp {opciones} -P {SSH[1]} -b - {i}@{SSH[0]}", entrada=f"put {sube} dato\nget dato {baja}\nrm dato\n".encode())
        with open(baja, "rb") as f:
            assert f.read() == dato, "SFTP ha cambiado el archivo"
        paso("Terminal y SFTP: bien.")

        texto = secrets.token_hex(8)
        await ssh(f"mkdir -p w && echo {texto} >w/dato.txt && setsid -f python3 -m http.server 8000 -b 127.0.0.1 -d w >/dev/null 2>&1", falla=True)

        async def escucha():
            return "8000" in json.dumps(await pedir(alumno, "GET", f"entradas/{i}/puertos"))
        await hasta(escucha, "la web escucha", 30)
        billete = await pedir(alumno, "POST", f"entradas/{i}/web", {"puerto": 8000})
        async with sesion() as navegador:
            async def ver():
                async with navegador.get(billete["url"]) as x:
                    assert x.status == 200, (x.status, await x.text())
                async with navegador.get(billete["url"].split("/.pupitre")[0] + "/dato.txt") as x:
                    assert x.status == 200 and (await x.text()).strip() == texto, (x.status, await x.text())
            await medir("ver la web", ver)
        paso("Web: bien.")

        async def abrir():
            p = await asyncio.create_subprocess_shell("exec " + linea("cat"), stdin=asyncio.subprocess.PIPE,
                                                      stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            abiertas.append(p)
            await eco(p)
            return p

        async def eco(p):
            p.stdin.write(b"sigo\n")
            assert await asyncio.wait_for(p.stdout.readline(), 60) == b"sigo\n", "la sesión no contesta"

        async def cortada(p, que):
            t = time.monotonic()
            await asyncio.wait_for(p.wait(), 90)
            paso(f"{que}: la sesión abierta se cierra a los {time.monotonic() - t:.0f} s. "
                 + (await p.stderr.read()).decode(errors="replace").strip())

        # El puerto temporal del nodo se cierra en cuanto el SSH saluda, y la sesión sigue.
        p = await abrir()
        monitor = shlex.quote("info usernet")
        usernet = await virsh(VIRSH, "qemu-monitor-command", maquina, "--hmp", monitor)
        assert "(rdp)" in usernet and "HOST_FORWARD" not in usernet, usernet
        await eco(p)
        paso("Con la sesión abierta no queda ningún puerto en el nodo.")

        await permisos([])
        await cortada(p, "Permiso retirado")
        c, sale, mal = await ssh("echo no")
        assert c == 255 and not sale, (c, sale, mal)
        await permisos(quien)
        paso("Sin permiso no se entra.")

        p = await abrir()
        await orden(os.environ["PUPITRE_CAER_" + CAIDA])

        async def volver():
            await orden(os.environ["PUPITRE_VOLVER_" + CAIDA], falla=False)
        deshacer.append(volver)
        await cortada(p, f"Conexión con el nodo cortada ({CAIDA.lower()})")

        async def sin():
            return (await nodo())["estado"] == "sin-conexion"
        await hasta(sin, "se ve sin conexión", 120)
        c, sale, mal = await ssh("echo no")
        assert c != 0 and not sale and CAIDO in mal, (c, sale, mal)
        x = await pedir(alumno, "POST", f"entradas/{i}/web", {"puerto": 8000}, bien=(409,))
        assert x["error"] == CAIDO, x
        assert await virsh(PRINCIPAL, "list", "--all", "--uuid") == principal, "el principal ha definido una máquina"
        paso("Con el nodo sin conexión se niega, y en el principal no se toca nada.")
        await volver()
        await hasta(conectado, "vuelve a conectar", 180, 2)

        async def otra_vez():
            return (await ssh("echo vuelto"))[1] == b"vuelto\n"
        await hasta(otra_vez, "se vuelve a entrar", 90, 3)
        paso("Al volver se entra otra vez.")
    finally:
        for p in abiertas:
            if p.returncode is None:
                p.kill()
        # En orden inverso: primero la red y el disco apartado, que hacen falta para eliminar. Un fallo no salta lo demás.
        mal = []
        for hacer in reversed(deshacer):
            try:
                await hacer()
            except Exception as e:
                mal.append(repr(e))
        await admin.close()
        await alumno.close()
        carpeta.cleanup()
        assert not mal, ("No se ha podido quitar todo", mal)
        paso("Todo quitado.")
    print("BIEN")


asyncio.run(main())
