"""Cómo va el equipo. Todo se lee sin privilegios de /proc, /sys y libvirt."""
import glob, os, pathlib, platform, time
import libvirt

ESQUEMA = """
CREATE TABLE IF NOT EXISTS muestras(cuando INTEGER PRIMARY KEY, cpu REAL NOT NULL, ram INTEGER NOT NULL, ram_total INTEGER NOT NULL, encendidos INTEGER NOT NULL, temp REAL, disco INTEGER NOT NULL);
"""
CHIPS = ("k10temp", "coretemp", "zenpower", "cpu_thermal")


def leer(ruta, defecto=""):
    try:
        return pathlib.Path(ruta).read_text().strip()
    except OSError:
        return defecto


def temperatura():
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        if leer(h + "/name") in CHIPS:
            v = [int(x) for x in (leer(f) for f in glob.glob(h + "/temp*_input")) if x.lstrip("-").isdigit()]
            if v:
                return max(v) / 1000
    return None


def tarjeta_grafica():
    """Nodo 3D que se puede compartir con las máquinas. Nunca una NVIDIA: su controlador no sirve para esto y suele ser de otra máquina."""
    fijo = os.environ.get("VDI_GRAFICA")
    if fijo is not None:
        return fijo if fijo.startswith("/dev/dri/renderD") and os.path.exists(fijo) else None
    for n in sorted(glob.glob("/sys/class/drm/renderD*")):
        if os.path.basename(os.path.realpath(n + "/device/driver")) in ("amdgpu", "i915", "xe", "radeon"):
            return "/dev/dri/" + os.path.basename(n)
    return None


class Servidor:
    def __init__(self, almacen, m, servicio):
        self.a, self.m, self.s, self.antes, self.cpu, self.fijo, self.por_maquina = almacen, m, servicio, None, 0.0, None, {}
        self.medir()            # el uso del procesador sale de comparar con la lectura anterior

    def medir(self, procesador=True):
        v = [int(x) for x in leer("/proc/stat").splitlines()[0].split()[1:9]]
        total, quieto = sum(v), v[3] + v[4]
        if procesador:                  # se mide desde la última vez: quien solo quiere la memoria no debe acortar el tramo
            if self.antes and total > self.antes[0]:
                self.cpu = 100 * (1 - (quieto - self.antes[1]) / (total - self.antes[0]))
            self.antes = (total, quieto)
        mem = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in leer("/proc/meminfo").splitlines()}
        return {"cpu": round(self.cpu, 1), "ram": mem["MemTotal"] - mem["MemAvailable"], "ram_total": mem["MemTotal"],
                "intercambio": mem["SwapTotal"] - mem["SwapFree"], "temp": temperatura()}

    def anotar(self):
        x, ahora = self.medir(), int(time.time())
        n = self.a.uno("SELECT COUNT(*) n FROM escritorios WHERE estado IN('arrancando','listo','apagando')")["n"]
        self.a.hacer("INSERT OR REPLACE INTO muestras VALUES(?,?,?,?,?,?,?)", ahora, x["cpu"], x["ram"], x["ram_total"], n, x["temp"], self.m.espacio()["libre"])
        self.a.hacer("DELETE FROM muestras WHERE cuando<?", ahora - 25 * 3600)
        self.a.hacer("DELETE FROM muestras WHERE cuando>?", ahora)      # de cuando el reloj iba adelantado

    def ficha(self):
        """Lo que no cambia mientras el portal está en marcha."""
        if not self.fijo:
            c = self.m.c
            def version(n): return f"{n // 1000000}.{n // 1000 % 1000}.{n % 1000}"
            so = dict(l.split("=", 1) for l in leer("/etc/os-release").splitlines() if "=" in l)
            self.fijo = {"nombre": platform.node(), "procesador": next((l.split(":", 1)[1].strip() for l in leer("/proc/cpuinfo").splitlines() if l.startswith("model name")), ""),
                         "hilos": os.cpu_count(), "sistema": so.get("PRETTY_NAME", "").strip('"'), "nucleo": platform.release(), "libvirt": version(c.getLibVersion()),
                         "qemu": version(c.getVersion()), "grafica": bool(tarjeta_grafica())}
        return self.fijo

    def maquinas(self):
        """Uso real de cada escritorio en marcha y, sin nombres, cuántas máquinas ajenas al portal hay."""
        mios = {e["uuid"]: e for e in self.a.todos("SELECT e.id, e.uuid, e.nombre, e.ram, e.cpu, p.nombre dueno, p.grupo FROM escritorios e JOIN personas p ON p.id=e.dueno")}
        res, ajenas, ahora = [], [0, 0], time.monotonic()
        for d, x in self.m.c.getAllDomainStats(libvirt.VIR_DOMAIN_STATS_CPU_TOTAL | libvirt.VIR_DOMAIN_STATS_BALLOON, libvirt.VIR_CONNECT_GET_ALL_DOMAINS_STATS_ACTIVE):
            u = d.UUIDString()
            e = mios.get(u)
            if not e and d.name().startswith(self.m.prefijo + "-prueba-"):       # la comprobación diaria no es de nadie
                continue
            if not e:
                ajenas[0] += 1
                ajenas[1] += x.get("balloon.current", 0) // 1024
                continue
            antes, gasto = self.por_maquina.get(u), x.get("cpu.time", 0)
            if antes and ahora - antes[0] < 1:      # otra persona acaba de medir: un tramo tan corto no dice nada
                uso = antes[2]
            else:
                uso = max(0, (gasto - antes[1]) / 1e9 / (ahora - antes[0]) * 100) if antes else None
                self.por_maquina[u] = (ahora, gasto, uso)
            res.append({"id": e["id"], "nombre": e["nombre"], "dueno": e["dueno"], "grupo": e["grupo"], "ram": e["ram"], "cpus": e["cpu"], "real": x.get("balloon.rss", 0) // 1024, "cpu": uso and round(uso, 1)})
        self.por_maquina = {u: v for u, v in self.por_maquina.items() if ahora - v[0] < 120}
        return sorted(res, key=lambda x: -(x["cpu"] or 0)), {"cuantas": ajenas[0], "ram": ajenas[1]}

    def historia(self, tramo=300):
        """Últimas 24 horas en tramos de cinco minutos."""
        return self.a.todos("SELECT cuando/?*? t, AVG(cpu) cpu, MAX(ram)*100.0/MAX(ram_total) ram, MAX(encendidos) encendidos, MAX(temp) temp FROM muestras "
                            "WHERE cuando>? AND cuando<=? GROUP BY 1 ORDER BY 1", tramo, tramo, int(time.time()) - 86400, int(time.time()))

    def problemas(self, x, disco, ya=False):
        """{clave: (nivel, texto)}. ya: el disco estaba lleno, y no deja de estarlo por liberar un poco."""
        res = {}
        if disco["libre"] < max(30 * 2**30, disco["total"] * 0.1) * (1.1 if ya else 1):
            res["disco"] = ("mal", f"Quedan {disco['libre'] // 2**30} GB de disco para los escritorios.")
        libre = x["ram_total"] - x["ram"]
        if libre < self.s.ram_reserva * 1.5:
            res["memoria"] = ("mal", f"Quedan {libre / 1024:.1f} GB de memoria libre en el equipo. Los próximos escritorios pueden no iniciar.".replace(".", ",", 1))
        elif self.s.ram_en_uso() > self.s.ram_max * 0.85:
            res["memoria"] = ("ojo", "La memoria para escritorios está casi llena. Para los que no se usen.")
        if x["temp"] and x["temp"] >= 88:
            res["temperatura"] = ("ojo", f"El procesador está a {x['temp']:.0f} °C. Comprueba la ventilación del equipo.")
        m = self.a.uno("SELECT AVG(cpu) c, COUNT(*) n FROM muestras WHERE cuando>?", int(time.time()) - 600)
        if m["n"] >= 5 and m["c"] > 85:
            res["procesador"] = ("ojo", "El procesador lleva 10 minutos por encima del 85 %.")
        if self.s.ram_max + self.s.ram_reserva > x["ram_total"]:
            res["asignada"] = ("ojo", "La memoria asignada a los escritorios es mayor que la del equipo. Baja VDI_RAM_MAX.")
        return res

    def avisos(self, x, disco):
        """Lo que se ve al momento en «Servidor». Lo demás lo vigila «cuidado» en segundo plano (vigia.py)."""
        return [list(v) for v in self.problemas(x, disco).values()]

    def todo(self):
        x, disco = self.medir(), self.m.espacio()
        en, ajenas = self.maquinas()
        return {**self.ficha(), **x, "disco": disco, "encendido_desde": time.time() - float(leer("/proc/uptime", "0").split()[0]), "carga": os.getloadavg()[0], "maquinas": en, "ajenas": ajenas,
                "ram_escritorios": self.s.ram_en_uso(), "ram_max": self.s.ram_max, "historia": self.historia(), "avisos": self.avisos(x, disco)}
