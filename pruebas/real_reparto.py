"""Repartir una clase iniciando los escritorios, y restaurarla: vuelve en marcha lo que lo estaba y solo eso. Tarda alrededor de 1 minuto.
Uso: RAM=2560 PAPELERA=no bash pruebas/instancia.sh nueva reparto 8152; <entorno del portal>/bin/python pruebas/real_reparto.py"""
import asyncio, os, pathlib, sys, time
import aiohttp

N = os.environ.get("INSTANCIA", "reparto"); URL = os.environ.get("URL", "http://127.0.0.1:8152"); DATOS = pathlib.Path.home() / "vdi/instancias" / N; fallos = 0


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, "" if bien else nota, flush=True)


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Origin": URL}) as s:
        async def api(m, r, d=None):
            async with s.request(m, f"{URL}/api/{r}", json=d) as x:
                assert x.status < 300, (m, r, x.status, await x.text()); return await x.json()
        async def estados(): return {e["dueno_nombre"]: (e["estado"], e["aviso"], e["id"]) for e in (await api("GET", "estado"))["escritorios"]}
        async def espera(plazo, **quiero):
            fin = time.monotonic() + plazo
            while {k: v[0] for k, v in (await estados()).items()} != quiero:
                if time.monotonic() > fin: return False
                await asyncio.sleep(1)
            return True
        await api("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave="una clave larga"))
        for u in ("ana", "luis"): await api("POST", "personas", dict(usuario=u, nombre=u.title(), rol="alumno", grupo="1A", clave="una clave larga"))
        await api("POST", "despliegues", dict(nombre="Redes", para=[dict(con="grupo", valor="general/1A")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")], visible=True, restaurable=True, encender=True))
        ok("al repartir se inician solos", await espera(150, Ana="listo", Luis="listo"), await estados())
        i = (await api("GET", "estado"))["despliegues"][0]["id"]; await api("POST", f"escritorios/{(await estados())['Luis'][2]}/apagar", {})
        ok("se para uno", await espera(90, Ana="listo", Luis="apagado"), await estados())
        await api("POST", f"despliegues/{i}/restaurar", {}); vistos = {(await estados())["Ana"][0]}; fin = time.monotonic() + 150
        while time.monotonic() < fin and not ({"listo"} == {(await estados())["Ana"][0]} and len(vistos) > 1): vistos.add((await estados())["Ana"][0]); await asyncio.sleep(.3)
        ok("al restaurar la clase, el que estaba en marcha vuelve", await espera(5, Ana="listo", Luis="apagado") and len(vistos) > 1, (await estados(), vistos))

asyncio.run(main())
print("FALLOS", fallos); sys.exit(bool(fallos))
