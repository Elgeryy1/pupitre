"""La última copia buena de cada escritorio. Solo en Rust. Discos de mentira en una carpeta temporal; no se abre libvirt."""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys

import aiohttp
from copias_solo import BIEN, Lado, almacen, envejecer, llenar, semilla
from solo_base import portales, rust
from vdi import copias

RUTA="copias/escritorios"


async def mirar(r):
    x=await r("GET",RUTA)
    assert x["mal"]=="",x
    return {e["id"]:e for e in x["escritorios"]},[e["id"] for e in x["escritorios"]]


def cambiar(ruta,dentro=None):
    """Aparte, sin tocar lo que otra copia tenga enlazado. Sin contenido, lo acorta."""
    d=ruta.read_bytes()
    ruta.unlink()
    ruta.write_bytes(d[:-1] if dentro is None else dentro(d))


def disco(d,volumen):
    ficha,=[x for x in copias.manifiesto(d)["discos"] if x["volumen"]==volumen]
    return d/ficha["archivo"]


async def principal():
    m=almacen()
    async with aiohttp.ClientSession() as cliente:
        async with portales(semilla,m) as (_,_,datos,sesiones):
            llenar(datos,m)
            async with rust(datos) as base:
                carpeta=datos.parent/"rust-copias"
                r=Lado(cliente,base,sesiones["admin"],carpeta)
                await r("POST","copias/ajustes",{**BIEN,"carpeta":""})
                carpeta=r.c=Path((await r.ver())["ruta"])
                # Solo administración
                for rol,cod in (("gestor",403),("docente",403),("alumno",403)):
                    await Lado(cliente,base,sesiones[rol],carpeta)("GET",RUTA,cod=cod)
                await Lado(cliente,base,"nadie",carpeta)("GET",RUTA,cod=401)

                e,_=await mirar(r)
                assert set(e)=={"e","f","g"} and all(x["copia"] is None and x["cuando"] is None for x in e.values()),e

                primera=await r.copia()
                primera=envejecer(primera,1)
                e,_=await mirar(r)
                assert all(x["copia"]==primera.name and x["comprobada"] is False and x["cuando"]>0 for x in e.values()),e

                await r("POST",f"copias/{primera.name}/comprobar",cod=202)
                await r.fin()
                e,_=await mirar(r)
                assert all(x["comprobada"] is True for x in e.values()),e

                nueva=await r.copia()
                e,_=await mirar(r)
                assert all(x["copia"]==nueva.name and x["comprobada"] is False for x in e.values()),e

                # A la nueva le falta un trozo del disco de «e»: para él vale la anterior; para los demás, la nueva.
                entero=disco(nueva,"vdi-e").read_bytes()
                cambiar(disco(nueva,"vdi-e"))
                e,orden=await mirar(r)
                assert e["e"]["copia"]==primera.name and e["f"]["copia"]==e["g"]["copia"]==nueva.name,e
                assert orden[0]=="e",orden

                # Mismo tamaño y otros bytes: solo lo sabe la comprobación, y entonces esa copia no cuenta.
                disco(nueva,"vdi-e").write_bytes(entero[:-1]+bytes([entero[-1]^1]))
                e,_=await mirar(r)
                assert e["e"]["copia"]==nueva.name,e
                await r("POST",f"copias/{nueva.name}/comprobar",cod=202)
                await r.fin()
                e,_=await mirar(r)
                assert all(x["copia"]==primera.name for x in e.values()),e

                # Sin la base no se puede recuperar.
                for d in (primera,):
                    aparte=disco(d,"vdi-base").read_bytes()
                    ruta=disco(d,"vdi-base")
                    ruta.unlink()
                    e,_=await mirar(r)
                    assert all(x["copia"] is None for x in e.values()),e
                    ruta.write_bytes(aparte)


            # Restaurado o rehecho: la copia tiene el disco de antes, no el de ahora. Con el portal parado.
            with closing(sqlite3.connect(datos/"portal.db")) as db,db:
                db.execute("UPDATE escritorios SET volumen='vdi-e-otro' WHERE id='e'")
            async with rust(datos) as base:
                r=Lado(cliente,base,sesiones["admin"],carpeta)
                e,orden=await mirar(r)
                assert e["e"]["copia"] is None and e["f"]["copia"]==primera.name and orden[0]=="e",e

                # Sin carpeta no se dice de nadie que no tiene copia.
                carpeta.rename(carpeta.with_name("copias-fuera"))
                carpeta.write_text("aquí ya no hay carpeta")
                x=await r("GET",RUTA)
                assert x["escritorios"]==[] and x["mal"],x

if __name__=="__main__":
    asyncio.run(principal())
    print("copias por escritorio: bien")
