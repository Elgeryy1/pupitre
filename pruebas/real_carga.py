"""Ocho escritorios reales a la vez, cada uno con Firefox. Mide tiempos y memoria del servidor. Lo borra todo al acabar."""
import asyncio, pathlib, sys, tempfile, time
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from vdi.almacen import Almacen
from vdi.motor import Motor, memoria_libre
from vdi.servicio import Servicio
from vdi.web import BASE

async def main():
    with tempfile.TemporaryDirectory() as t:
        a, m = Almacen(t + "/p.db"), Motor("vdiprueba")
        s = Servicio(a, m)
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('b','Base',?,'lista',0)", BASE)
        pid, _ = a.crear_persona("carga", "Carga", "", "alumno")
        v = asyncio.create_task(s.vigilar())
        libre0, t0, listos = memoria_libre(), time.time(), {}
        ids = [s.crear(f"E{n}", pid, "b", 2048, 2, "internet", True)["id"] for n in range(9)]
        try:
            while time.time() - t0 < 120 and len(listos) < 8:
                for i in ids:
                    if a.escritorio(i)["estado"] == "listo": listos.setdefault(i, round(time.time() - t0, 1))
                await asyncio.sleep(.2)
            print("listos a los (s):", sorted(listos.values()))
            print("el noveno:", [(e["estado"], e["aviso"]) for e in map(a.escritorio, ids) if e["id"] not in listos])
            for i in listos:
                await asyncio.to_thread(m.orden, a.escritorio(i)["uuid"], "/bin/bash", ["-c", "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority HOME=/home/alumno setsid firefox-esr https://es.wikipedia.org/ >/dev/null 2>&1 &"])
            await asyncio.sleep(45)
            n = 0
            for i in listos:
                r = await asyncio.to_thread(m.orden, a.escritorio(i)["uuid"], "/bin/bash", ["-c", "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority xdotool search --onlyvisible --class firefox getwindowname %@"], 15)
                n += bool(r and b"Wikipedia" in r[1])
            if len(sys.argv) > 1:
                for k, i in enumerate(listos):
                    u = a.escritorio(i)["uuid"]
                    pathlib.Path(sys.argv[1], f"carga{k}.jpg").write_bytes(await asyncio.to_thread(m.miniatura, u, 900))
                    r = await asyncio.to_thread(m.orden, u, "/bin/bash", ["-c", "cat /proc/loadavg; free -m | sed -n 2p; ps -eo pcpu,etimes,comm --sort=-pcpu | head -4; runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority xdotool search --onlyvisible --class firefox getwindowname %@ 2>&1"], 15)
                    print(k, r and r[1].decode())
            print("Firefox con la web abierta:", n, "de", len(listos))
            print("memoria disponible (MiB): antes", libre0, "ahora", memoria_libre(), "| carga", open("/proc/loadavg").read().split()[0])
        finally:
            for i in ids:
                while i in s.ocupados: await asyncio.sleep(.1)
                s.borrar(i)
            while a.todos("SELECT 1 FROM escritorios"): await asyncio.sleep(.2)
            v.cancel()
            print("restos:", [x for x in m.pozo().listVolumes() if x.startswith("vdiprueba")])
asyncio.run(main())
