"""Mide el grabador con máquinas de verdad en marcha: procesador del portal y de ffmpeg, memoria y MB por hora. Necesita psutil.
Uso: INSTANCIA=prueba python pruebas/medir_grabacion.py <máquinas> <imágenes por segundo> <segundos>"""
import asyncio, glob, os, pathlib, sys, tempfile, time
import psutil
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from vdi import grabacion as g
import libvirt
C = libvirt.open("qemu:///system"); DOMS = sorted((d for d in C.listAllDomains(1) if d.name().startswith(f"vdi{os.environ['INSTANCIA']}-")), key=lambda d: d.name())
class G:
    n = 0; lentos = 0
    def empieza(s, x): G.n += 1; x.ruta = f"{SITIO}/{G.n}.webm"; g.reservar(x.ruta)
    def acaba(s, x): G.lentos += x.lento; print(f"   trozo {x.hasta-x.desde:.0f}s {os.path.getsize(x.ruta)/1e3:.0f} kB {x.ancho}x{x.alto} a {x.fps}/s, con cambios {len(x.activo)} s") if os.environ.get("V") else None
def cpu(ps): return sum(sum(p.cpu_times()[:4]) for p in ps)
async def main(n, fps, seg):
    yo, qemu = psutil.Process(), [p for p in psutil.process_iter(["cmdline"]) if any(d.name() in " ".join(p.info["cmdline"] or []) for d in DOMS[:n]) and "qemu" in p.name()]
    q0, t = cpu(qemu), time.time(); await asyncio.sleep(20 if os.environ.get("BASE") else .1); base = (cpu(qemu) - q0) / (time.time() - t)
    fin = time.time() + seg; gs = [g.Grabadora(lambda d=d: d.openGraphicsFD(0, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH), G(), fps, lambda: fin) for d in DOMS[:n]]
    y0, q0, t0, rss, peak = yo.cpu_times(), cpu(qemu), time.time(), 0, 0
    ts = [asyncio.create_task(x.correr()) for x in gs]
    while time.time() < fin - 1:
        await asyncio.sleep(5); m = [c.memory_full_info().pss for c in yo.children() if c.is_running() and c.name() == "ffmpeg"]; peak = max(peak, sum(m) / max(1, len(m)))
    qe = (cpu(qemu) - q0) / (time.time() - t0); await asyncio.gather(*ts); y = yo.cpu_times(); d = time.time() - t0
    b = sum(os.path.getsize(f) for f in glob.glob(SITIO + "/*"))
    print(f"{n} máquinas, {fps}/s: portal {(y.user+y.system-y0.user-y0.system)/d/n*100:.2f}%  ffmpeg {(y.children_user+y.children_system-y0.children_user-y0.children_system)/d/n*100:.2f}% de un núcleo por máquina; ffmpeg {peak/2**20:.0f} MB cada uno; {b/d*3600/n/1e6:.1f} MB/h por máquina; QEMU {base/n*100:.1f}% -> {qe/n*100:.1f}%; trozos lentos {G.lentos}; fallos {[x.fallo for x in gs if x.fallo]}")
with tempfile.TemporaryDirectory() as SITIO: asyncio.run(main(int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3])))
