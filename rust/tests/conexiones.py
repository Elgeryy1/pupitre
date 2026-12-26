"""Sin descriptores el portal sigue vivo y vuelve a atender, sube su límite y con SIGTERM se despide y sale bien."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
import os
from pathlib import Path
import resource
import signal
import socket
import sys
import tempfile

import aiohttp
from autonomo import preparar
import solo_base  # noqa: F401  deja el entorno limpio

BINARIO = sys.argv[1]


def poco_margen():
    duro = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, duro))


def limites(pid):
    for linea in Path(f"/proc/{pid}/limits").read_text().splitlines():
        if linea.startswith("Max open files"):
            return linea.split()[3:5]


async def pedir(cliente, base):
    async with cliente.get(base + "/", timeout=aiohttp.ClientTimeout(total=10)) as r:
        await r.read()
        return r.status


async def principal():
    with tempfile.TemporaryDirectory() as t:
        datos, _ = await preparar(Path(t))
        proceso = await asyncio.create_subprocess_exec(
            BINARIO, env={**os.environ, "VDI_PUERTO": "0", "VDI_DATOS": str(datos), "PUPITRE_MODO": "solo"},
            preexec_fn=poco_margen, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        abiertas = []
        try:
            linea = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
            assert linea.startswith("Pupitre en http://127.0.0.1:"), linea
            base = linea.removeprefix("Pupitre en ")
            puerto = int(base.rsplit(":", 1)[1])
            suave, duro = limites(proceso.pid)
            assert suave == duro, ("no sube el límite de descriptores", suave, duro)
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(force_close=True)) as cliente:
                assert await pedir(cliente, base) == 200
                await asyncio.sleep(.5)
                # Con sitio para cuatro descriptores más, llegan treinta conexiones.
                tope = max(int(n) for n in os.listdir(f"/proc/{proceso.pid}/fd")) + 5
                antes = resource.prlimit(proceso.pid, resource.RLIMIT_NOFILE, (tope, int(duro)))
                abiertas = [socket.create_connection(("127.0.0.1", puerto), timeout=5) for _ in range(30)]
                await asyncio.sleep(1)
                assert proceso.returncode is None, ("se ha salido", await proceso.stderr.read())
                for s in abiertas:
                    s.close()
                assert await pedir(cliente, base) == 200
                resource.prlimit(proceso.pid, resource.RLIMIT_NOFILE, antes)
            # Parar con una conexión a medias: sale bien y sin esperar a que se canse.
            abiertas = [socket.create_connection(("127.0.0.1", puerto), timeout=5)]
            abiertas[0].sendall(b"GET / HTTP/1.1\r\n")
            await asyncio.sleep(.2)
            proceso.send_signal(signal.SIGTERM)
            assert await asyncio.wait_for(proceso.wait(), 12) == 0, proceso.returncode
            errores = (await proceso.stderr.read()).decode()
            assert "No se puede recibir a más gente" in errores, ("no llegó a quedarse sin descriptores", errores)
        finally:
            for s in abiertas:
                s.close()
            if proceso.returncode is None:
                proceso.kill()
                await proceso.wait()


asyncio.run(principal())
