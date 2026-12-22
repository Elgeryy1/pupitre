"""Prueba real: tres escritorios que arrancan a la vez, tiempos, pantalla y aislamiento de red. Usa su propio prefijo y filtro y lo borra todo."""
import base64, os, subprocess, sys, time, uuid
os.environ["VDI_FILTRO"] = "vdiprueba-alumno"
sys.path.insert(0, __file__.rsplit("/", 2)[0])
from vdi.motor import Motor
from vdi.web import BASE
from mi_ip import MIA
m = Motor("vdiprueba")
m.preparar()
def nuevo(n, red="internet"):
    i = uuid.uuid4().hex[:8]
    return dict(id=i, nombre=n, uuid=str(uuid.uuid4()), volumen=f"vdiprueba-{i}-g1.qcow2", ram=1024, cpu=2, red=red, generacion=1)
vms = [nuevo("Uno"), nuevo("Dos"), nuevo("Aislado", "aislada")]
def sh(e, orden, espera=15):
    r = m.orden(e["uuid"], "/bin/bash", ["-c", orden], espera)
    return (r[0], r[1].decode(errors="replace").strip()) if r else (None, "sin respuesta")
ARP = b"""import socket, sys, time
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW); s.bind((sys.argv[1], 0)); yo, ip = s.getsockname()[4], socket.inet_aton
for _ in range(20):
    for que in b"\\1\\2": s.send(b"\\xff" * 6 + yo + b"\\x08\\x06\\0\\1\\x08\\0\\6\\4\\0" + bytes([que]) + yo + ip(sys.argv[2]) + b"\\0" * 6 + ip("10.77.0.1"))
    time.sleep(.1)
"""
fallos = 0
def debe(que, ok, dato=""):
    global fallos
    fallos += not ok
    print("OK   " if ok else "FALLO", que, dato, flush=True)
try:
    for e in vms: m.disco_desde(BASE, e["volumen"])
    t = time.time()
    for e in vms: m.encender(e)
    for e in vms:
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
    for h, p in ((MIA, 22), (MIA, 80), (MIA, 9090), ("10.77.0.1", 22), ("10.77.0.1", 9090), ("192.168.1.1", 80), ("192.168.1.1", 443),
                 ("192.168.122.1", 22), ("172.17.0.1", 22), ("10.88.0.1", 22), ("192.168.50.1", 22), (ip[b["id"]], 5000)):
        debe(f"sin acceso a {h}:{p}", sh(a, prueba(h, p))[1] == "cerrado")
    debe("ping a la LAN bloqueado", sh(a, "ping -c1 -W2 192.168.1.1 >/dev/null 2>&1 && echo si || echo no")[1] == "no")
    m.orden(b["uuid"], "/bin/bash", ["-c", "setsid python3 -m http.server 5000 >/dev/null 2>&1 &"])
    time.sleep(1)
    debe("servicio local de Dos vivo", sh(b, prueba("127.0.0.1", 5000))[1] == "abierto")
    debe("Uno no llega a Dos", sh(a, prueba(ip[b["id"]], 5000))[1] == "cerrado")
    # Hacerse pasar por Dos: decir por ARP que su dirección es la mía, y usarla
    vecino = lambda: subprocess.run(["ip", "neigh", "show", ip[b["id"]], "dev", "vdi0"], capture_output=True, text=True).stdout.split("lladdr ")[-1][:17]
    dev, sale = sh(a, "ip -4 route show default | awk '{print $5}'")[1], "curl -sS -m 5 -o /dev/null -w '%{http_code}' https://deb.debian.org/"
    sh(b, "nohup ping -i 0.2 -W1 1.1.1.1 >/tmp/p 2>&1 & echo"); suya = vecino()
    sh(a, f"echo {base64.b64encode(ARP).decode()} | base64 -d >/tmp/a.py; ip addr add {ip[b['id']]}/32 dev {dev}; python3 /tmp/a.py {dev} {ip[b['id']]}", 30)
    debe("nadie se queda la dirección de otro", vecino() == suya, suya)
    debe("ni sale a internet con ella", sh(a, f"{sale} --interface {ip[b['id']]} 2>/dev/null")[1] == "000" and sh(a, sale)[1] in ("200", "301", "302"))
    sh(a, f"ip addr del {ip[b['id']]}/32 dev {dev}"); perdidos = sh(b, "pkill -INT ping; sleep 1; grep -o '[0-9.]*% packet loss' /tmp/p")[1]; debe("Dos ni lo nota", perdidos.startswith("0%"), perdidos)
    sh(b, f"networkctl renew {dev}; sleep 3"); debe("renovar la dirección no corta", sh(b, sale)[1] in ("200", "301", "302"))
    m.reiniciar(b["uuid"]); time.sleep(8); t = time.time()
    while not m.listo(b["uuid"]) and time.time() - t < 90: time.sleep(0.3)
    debe("tras reiniciar, red y la misma dirección", sh(b, sale)[1] in ("200", "301", "302") and ip[b["id"]] in sh(b, "ip -4 -o addr")[1])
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
    m.quitar_filtros()
    print("restos:", [v for v in m.pozo().listVolumes() if v.startswith("vdiprueba")])
print("FALLOS", fallos)
sys.exit(bool(fallos))
