"""Con las tarjetas en uso, el portal no escribe en /sys ni llama a nada: se mira con strace todo lo que hace."""
import asyncio
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

import aiohttp
from graficas_solo import Portal, preparar
from solo_base import portales, rust
import sys_falso
from sys_falso import A, B


def marcada(a):
    """El escritorio ya la tiene marcada, de cuando había una libre."""
    preparar(a)
    a.hacer("INSERT INTO recursos VALUES('tarjeta','Gráfica entera','',0,0,1,9)")
    a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('h1','tarjeta')")


async def main():
    if not shutil.which("strace"):
        print("sin strace: no se comprueba")
        return
    carpeta = Path(tempfile.mkdtemp(prefix="sys-traza-"))
    try:
        falso = sys_falso.montar(carpeta / "sys")
        falso.controlador(A, "nvidia")
        falso.controlador(B, "amdgpu")
        antes, portal, traza = falso.foto(), sys.argv[1], carpeta / "traza"
        envoltorio = carpeta / "con-strace"
        envoltorio.write_text(f"#!/bin/sh\nexec strace -D -f -qq -e trace=%file,%process -o '{traza}' '{portal}' \"$@\"\n")
        envoltorio.chmod(0o700)
        os.environ["VDI_PRUEBA_SYS"] = str(carpeta / "sys")
        sys.argv[1] = str(envoltorio)
        async with aiohttp.ClientSession() as cliente, portales(marcada) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                p = Portal(cliente, base, datos, sesiones)
                l = (await p("admin", "GET", "graficas"))["tarjetas"]
                assert all(t["motivo"] for t in l), l
                await p.iniciar("h1", 409, "admin")
                await asyncio.sleep(6)
        await asyncio.sleep(1)
        lineas = traza.read_text(errors="replace").splitlines()
        assert falso.foto() == antes
        leidas = [x for x in lineas if str(carpeta / "sys") in x]
        assert leidas, "la traza no ha visto las lecturas"
        cambia = re.compile(r"O_WRONLY|O_RDWR|O_CREAT|O_TRUNC|\b(unlink|unlinkat|rename|renameat2?|mkdir|mkdirat|rmdir|symlink|symlinkat|link|linkat|chmod|fchmodat|chown|fchownat|truncate|mknod|mknodat|utimensat|setxattr|removexattr|mount)\(")
        mal = [x for x in leidas if cambia.search(x)] + [x for x in lineas if '"/sys/' in x and cambia.search(x)]
        assert not mal, mal[:10]
        ordenes = [x for x in lineas if "execve(" in x]
        # El portal mira qué sabe codificar ffmpeg y arranca su conmutador de redes. Nada que toque un aparato.
        nombres = {Path(re.search(r'execve\("([^"]+)"', x)[1]).name for x in ordenes}
        assert nombres <= {"pupitre", "ffmpeg", "conmutador", envoltorio.name}, nombres
        print(f"bien: {len(leidas)} lecturas del /sys de mentira, ninguna escritura; programas: {", ".join(sorted(nombres))}")
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)

asyncio.run(main())
