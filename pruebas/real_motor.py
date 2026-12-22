"""Prueba real: dos escritorios, tiempos, pantalla y aislamiento de red. Usa su propio prefijo y lo borra todo."""
import sys, time, uuid
sys.path.insert(0, __file__.rsplit("/", 2)[0])
from vdi.motor import Motor
m, BASE = Motor("vdiprueba"), "base-debian13-xfce-1.qcow2"
m.preparar()
def nuevo(n, red="internet"):
    i = uuid.uuid4().hex[:8]
    return dict(id=i, nombre=n, uuid=str(uuid.uuid4()), volumen=f"vdiprueba-{i}-g1.qcow2", ram=2048, cpu=2, red=red, generacion=1)
vms = [nuevo("Uno"), nuevo("Dos"), nuevo("Aislado", "aislada")]
def sh(e, orden, espera=15):
    r = m.orden(e["uuid"], "/bin/bash", ["-c", orden], espera)
    return (r[0], r[1].decode(errors="replace").strip()) if r else (None, "sin respuesta")
fallos = 0
def debe(que, ok, dato=""):
    global fallos
    fallos += not ok
    print("OK   " if ok else "FALLO", que, dato, flush=True)
try:
    for e in vms:
        t = time.time(); m.disco_desde(BASE, e["volumen"]); m.encender(e)
        while not m.listo(e["uuid"]) and time.time() - t < 120: time.sleep(0.3)
        debe(f"{e['nombre']} listo", m.listo(e["uuid"]), f"{time.time()-t:.1f} s")
    a, b, c = vms
    ip = {e["id"]: sh(e, "ip -4 -o addr show scope global | awk '{print $4}'")[1].split("/")[0] for e in vms}
    print("ip", list(ip.values()))
    ids = {sh(e, "cat /etc/machine-id")[1] for e in vms}
    debe("identidad propia", len(ids) == 3)
    debe("sale a internet", sh(a, "curl -sS -m 10 -o /dev/null -w '%{http_code}' https://deb.debian.org/")[1] in ("200", "301", "302"))
    prueba = lambda h, p: f"timeout 3 bash -c 'exec 3<>/dev/tcp/{h}/{p}' 2>/dev/null && echo abierto || echo cerrado"
    debe("DNS de la puerta", sh(a, prueba("10.77.0.1", 53))[1] == "abierto")
    for h, p in (("192.168.1.220", 22), ("192.168.1.220", 80), ("192.168.1.220", 9090), ("10.77.0.1", 22), ("10.77.0.1", 9090), ("192.168.1.1", 80), ("192.168.1.1", 443),
                 ("192.168.122.1", 22), ("172.17.0.1", 22), ("10.88.0.1", 22), ("192.168.50.1", 22), (ip[b["id"]], 5000)):
        debe(f"sin acceso a {h}:{p}", sh(a, prueba(h, p))[1] == "cerrado")
    debe("ping a la LAN bloqueado", sh(a, "ping -c1 -W2 192.168.1.1 >/dev/null 2>&1 && echo si || echo no")[1] == "no")
    m.orden(b["uuid"], "/bin/bash", ["-c", "setsid python3 -m http.server 5000 >/dev/null 2>&1 &"])
    time.sleep(1)
    debe("servicio local de Dos vivo", sh(b, prueba("127.0.0.1", 5000))[1] == "abierto")
    debe("Uno no llega a Dos", sh(a, prueba(ip[b["id"]], 5000))[1] == "cerrado")
    debe("sin IPv6", sh(a, "ip -6 -o addr show scope global | wc -l")[1] == "0")
    debe("Aislado sin red", ip[c["id"]] == "" and sh(c, "ls /sys/class/net")[1] == "lo")
    debe("sesión en español", "es_ES" in sh(a, "tr '\\0' '\\n' < /proc/$(pgrep -u alumno -x xfce4-panel)/environ | grep ^LANG")[1])
    debe("teclado español", "es" in sh(a, "runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority setxkbmap -query | grep layout")[1])
    print("memoria usada en el invitado:", sh(a, "free -m | awk 'NR==2{print $3\"/\"$2\" MiB\"}'")[1], "| fallos:", sh(a, "systemctl --failed --no-legend")[1])
    print("arranque:", sh(a, "systemd-analyze | head -1")[1])
    foto = m.miniatura(a["uuid"], 1280)
    open("/tmp/vdi-foto.jpg", "wb").write(foto); print("pantalla", len(foto))
finally:
    for e in vms:
        m.forzar(e["uuid"]); m.borrar_disco(e["volumen"])
    print("restos:", [v for v in m.pozo().listVolumes() if v.startswith("vdiprueba")])
print("FALLOS", fallos)
