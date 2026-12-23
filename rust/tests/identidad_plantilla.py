"""Qué hace Python con la máquina al guardar o publicar una plantilla, y en qué orden. Lo compara `solo/faenas/guardar.rs`."""
import asyncio
import json

from papelera import preparar
from solo_base import Falso, portales


class Apunta(Falso):
    def __init__(self):
        super().__init__()
        self.hecho = []
        self.nuevo("vdi-base")
        self.nuevo("vdi-e", "vdi-base")
        self.vivos.add("e")

    def limpiar_identidad(self, u):
        self.hecho.append("limpiar")

    def apagar(self, u):
        self.hecho.append("apagar")
        super().apagar(u)

    def copiar_disco(self, o, n):
        self.hecho.append("copiar")
        super().copiar_disco(o, n)


async def uno(que, so):
    m = Apunta()
    def poner(a):
        preparar(a)
        a.hacer("UPDATE escritorios SET estado='listo',so=? WHERE id='e'", so)
    async with portales(poner, m) as (a, *_):
        s = a.servicio
        if que == "guardar":
            s.guardar_plantilla("e", "Nueva", "")
        else:
            alm = next(x for x in s.partes if hasattr(x, "_publicar"))
            s.marcar("e", "guardando")
            s.lanzar("e", alm._publicar(a.escritorio("e"), "base"), disco=True)
        await asyncio.gather(*s.tareas)
        assert a.escritorio("e")["estado"] == "apagado", a.escritorio("e")
    return m.hecho


async def principal():
    print(json.dumps({que: {so: await uno(que, so) for so in ("", "linux", "otro")} for que in ("guardar", "publicar")}))


asyncio.run(principal())
