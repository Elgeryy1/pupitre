"""Compara el paquete con el de la implementación original, después de decodificar el JPEG."""
import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from PIL import Image
from vdi.emision import Emision


async def comparar():
    datos = asyncio.StreamReader()
    datos.feed_data(sys.stdin.buffer.read(48))
    datos.feed_eof()
    rust = sys.stdin.buffer.read()
    e = Emision(None)
    e._medida(4,2)
    await e._publicar(await e._leer(datos))
    assert rust[:12] == e.trozo[:12]
    a,b = [Image.open(io.BytesIO(f[12:])).convert("RGB") for f in (rust,e.trozo)]
    assert a.size == b.size == (4,2)
    diferencia = max(abs(x-y) for x,y in zip(a.tobytes(),b.tobytes(),strict=True))
    print("Diferencia máxima por canal en el cuadro de prueba:",diferencia)
    assert diferencia <= 3


asyncio.run(comparar())
