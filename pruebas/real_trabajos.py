"""Veinte máquinas pequeñas a la vez: la cola de inicios y «vas el 7.º», que forzar no espere, cancelar, y una restauración de clase aparte.
Tarda unos minutos.
Uso: RAM=24576 PAPELERA=no bash pruebas/instancia.sh nueva trabajos 8153; <entorno del portal>/bin/python pruebas/real_trabajos.py
VDI_ARRANQUES (por defecto 4) dice cuántos inicios se piden a la vez."""
import asyncio, os, pathlib, sys, time
import aiohttp

N = os.environ.get("INSTANCIA", "trabajos"); URL = os.environ.get("URL", "http://127.0.0.1:8153"); DATOS = pathlib.Path.home() / "vdi/instancias" / N
CUANTOS = int(os.environ.get("CUANTOS", "20")); RAM = int(os.environ.get("RAM_MAQUINA", "1024")); fallos = 0
CLAVE = "una clave larga"


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, "" if bien else nota, flush=True)


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Origin": URL}) as s:
        async def pedir(m, r, d=None):
            async with s.request(m, f"{URL}/api/{r}", json=d) as x:
                return x.status, await x.json()
        async def api(m, r, d=None):
            codigo, cuerpo = await pedir(m, r, d)
            assert codigo < 300, (m, r, codigo, cuerpo); return cuerpo
        async def lista(): return (await api("GET", "estado"))["escritorios"]
        async def trabajos(): return (await api("GET", "trabajos"))["trabajos"]
        async def espera(plazo, cuando, cada=1.0):
            fin = time.monotonic() + plazo
            while not await cuando():
                if time.monotonic() > fin: return False
                await asyncio.sleep(cada)
            return True
        async def todos(*estados): return all(e["estado"] in estados for e in await lista())

        await api("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
        for n in range(CUANTOS): await api("POST", "personas", dict(usuario=f"a{n}", nombre=f"Alumno {n}", rol="alumno", grupo="1A", clave=CLAVE))
        t = time.monotonic()
        await api("POST", "despliegues", dict(nombre="Clase", para=[dict(con="grupo", valor="general/1A")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=RAM, cpu=1, red="internet")], visible=True, restaurable=True, encender=False))
        ok("la clase se prepara", await espera(300, lambda: todos("apagado")) and len(await lista()) == CUANTOS, await lista())
        print(f"     preparar {CUANTOS}: {time.monotonic() - t:.0f} s")
        ids = [e["id"] for e in await lista()]

        t = time.monotonic()
        r = await asyncio.gather(*(pedir("POST", f"escritorios/{i}/encender", {}) for i in ids))
        dentro = [i for i, x in zip(ids, r) if x[0] == 200]
        ok("caben todos (si no, baja CUANTOS o RAM_MAQUINA)", len(dentro) == len(ids), [x for x in r if x[0] != 200][:2])
        puestos = sorted(e["cola"] for e in await lista() if e.get("cola"))
        print("     en cola nada más pedirlo:", puestos)
        ok("los puestos son 1, 2, 3…", puestos == list(range(1, len(puestos) + 1)), puestos)

        ultimo = dentro[-1]; uno = [e for e in await lista() if e["id"] == ultimo][0]
        antes = time.monotonic()
        await api("POST", f"escritorios/{ultimo}/forzar", {})
        async def parado(): return [e for e in await lista() if e["id"] == ultimo][0]["estado"] == "apagado"
        ok("forzar no espera detrás de los inicios", await espera(20, parado, .3), await lista())
        print(f"     forzar con la cola llena: {time.monotonic() - antes:.1f} s")

        esperando = [x for x in await trabajos() if x["estado"] == "espera" and x["que"] == "Iniciar"]
        if esperando:
            x = esperando[0]; codigo, cuerpo = await pedir("POST", f"trabajos/{x['id']}/cancelar", {})
            ok("cancelar un inicio que espera", codigo == 200 or "en marcha" in cuerpo.get("error", ""), cuerpo)
        else:
            print("     no quedaba nada en cola para cancelar")

        async def quietos(): return not any(x["estado"] in ("espera", "marcha") for x in await trabajos()) and await todos("listo", "apagado")
        ok("todo acaba", await espera(600, quietos), [x for x in await trabajos() if x["estado"] in ("espera", "marcha")])
        print(f"     iniciar {len(dentro)}: {time.monotonic() - t:.0f} s")
        ok("ninguno falla", not [x for x in await trabajos() if x["estado"] == "fallo"], [x for x in await trabajos() if x["estado"] == "fallo"])

        en_marcha = sorted(e["id"] for e in await lista() if e["estado"] == "listo")
        despliegue = (await api("GET", "estado"))["despliegues"][0]["id"]
        await api("POST", f"despliegues/{despliegue}/restaurar", {})
        # Con la restauración en marcha, una parada sobre otro escritorio no espera a que acabe.
        libre = next((e["id"] for e in await lista() if e["estado"] == "apagado"), None)
        if libre:
            codigo, cuerpo = await pedir("POST", f"escritorios/{libre}/encender", {})
            ok("iniciar mientras se restaura la clase", codigo in (200, 409), cuerpo)
        async def vuelven(): return sorted(e["id"] for e in await lista() if e["estado"] == "listo" and e["id"] in en_marcha) == en_marcha and await quietos()
        ok("tras restaurar vuelven los que estaban en marcha", await espera(600, vuelven), await lista())

        t = time.monotonic()
        await asyncio.gather(*(pedir("POST", f"escritorios/{i}/forzar", {}) for i in ids))
        ok("forzar toda la clase", await espera(120, lambda: todos("apagado")), await lista())
        print(f"     forzar {CUANTOS}: {time.monotonic() - t:.0f} s")

asyncio.run(main())
print("FALLOS", fallos); sys.exit(bool(fallos))
