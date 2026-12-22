"""Un escritorio marcado como servidor se cae y vuelve solo a los 5 minutos; uno normal, no. Tarda unos 7 minutos.
Uso: RAM=2048 PAPELERA=no bash pruebas/instancia.sh nueva servidor 8151; <entorno del portal>/bin/python pruebas/real_caida.py"""
import asyncio, os, pathlib, sqlite3, subprocess, sys, time
import aiohttp

N = os.environ.get("INSTANCIA", "servidor"); URL = os.environ.get("URL", "http://127.0.0.1:8151"); DATOS = pathlib.Path.home() / "vdi/instancias" / N; fallos = 0


def ok(que, bien, nota=""):
    global fallos
    fallos += not bien; print("OK   " if bien else "FALLO", que, "" if bien else nota, flush=True)
def virsh(*a): return subprocess.run(["virsh", "-c", "qemu:///system", *a], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
def maquina(i): return next((d for d in virsh("list", "--name").split() if d.startswith(f"vdi{N}-{i}")), None)


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Origin": URL}) as s:
        async def api(m, r, d=None):
            async with s.request(m, f"{URL}/api/{r}", json=d) as x: return x.status, await x.json()
        async def estado(i): return next(e for e in (await api("GET", "estado"))[1]["escritorios"] if e["id"] == i)
        async def espera(f, plazo, cada=2):
            fin = time.monotonic() + plazo
            while time.monotonic() < fin:
                if await f(): return True
                await asyncio.sleep(cada)
        await api("POST", "configurar", dict(codigo=(DATOS / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave="una clave larga")); ids = []
        for nombre in ("Servidor web", "Normal"):
            for _ in range(60):
                c, d = await api("POST", "escritorios", dict(nombre=nombre, plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True))
                if c == 201: break
                print("  esperando memoria:", d, flush=True); await asyncio.sleep(20)
            ids.append(d["id"])
        a, b = ids
        for i in ids:
            async def listo(): return (await estado(i))["estado"] == "listo"
            ok("arranca", await espera(listo, 200), await estado(i))
        db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.execute("UPDATE escritorios SET servidor=1 WHERE id=?", (a,)); db.commit(); db.close()
        await asyncio.sleep(3)
        for i in ids: virsh("destroy", maquina(i))
        t = time.monotonic()
        async def caidos(): return all([(await estado(i))["estado"] in ("apagado", "error") for i in ids])
        ok("el portal ve que se han parado", await espera(caidos, 60)); await asyncio.sleep(max(0, 240 - (time.monotonic() - t))); ok("a los 4 minutos sigue parado", not maquina(a))
        async def vuelto(): return (await estado(a))["estado"] == "listo"
        ok("el servidor vuelve solo", await espera(vuelto, 330), await estado(a)); print(f"     a los {time.monotonic() - t:.0f} s"); ok("el normal, no", not maquina(b))

asyncio.run(main())
print("FALLOS", fallos); sys.exit(bool(fallos))
