"""¿Se distingue una máquina que se cae de una que se apaga? Máquinas mínimas y sin disco en la sesión propia de libvirt: ahí sí se puede matar QEMU.
No toca el portal ni las máquinas del sistema. Uso: python pruebas/real_final.py"""
import os, signal, subprocess, sys, time, uuid
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vdi import motor

abrir, malos = motor.libvirt.open, 0
with mock.patch.object(motor.libvirt, "open", lambda _: abrir("qemu:///session")):
    m = motor.Motor("vdifinal"); c = m.c


def matar(d):
    pid, = subprocess.run(["pgrep", "-u", str(os.getuid()), "-f", f"uuid {d.UUIDString()}"], capture_output=True, text=True).stdout.split()
    os.kill(int(pid), signal.SIGKILL)


for nombre, acaba, espero in (("muerta de golpe", matar, False), ("parada desde el portal", lambda d: d.destroy(), True)):
    u = str(uuid.uuid4())
    d = c.createXML(f"<domain type='kvm'><name>vdifinal-{u[:8]}</name><uuid>{u}</uuid><memory unit='MiB'>64</memory><os><type arch='x86_64' machine='q35'>hvm</type></os></domain>", 0)
    try:
        time.sleep(1); antes = m.final(u); acaba(d); time.sleep(2); bien = (antes, m.final(u)) == (None, espero); malos += not bien
        print("OK   " if bien else "FALLO", nombre, "->", m.final(u))
    finally:
        try: d.destroy()
        except motor.libvirt.libvirtError: pass
sys.exit(1 if malos else 0)
