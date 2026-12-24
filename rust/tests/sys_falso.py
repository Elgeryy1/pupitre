"""Un /sys de mentira con tarjetas gráficas en cada situación. El portal lo lee en vez del de verdad (solo al desarrollar)."""
import os
from pathlib import Path
import shutil

A, B, INTEL, EN_USO, INCOMPLETA = "0000:01:00.0", "0000:02:00.0", "0000:00:02.0", "0000:03:00.0", "0000:04:00.0"


class Sys:
    def __init__(self, raiz):
        self.raiz = Path(raiz)

    def aparato(self, direccion, clase, fabricante, modelo, grupo, controlador, pantalla=None):
        d = self.raiz / "bus/pci/devices" / direccion
        d.mkdir(parents=True, exist_ok=True)
        for f, v in (("class", clase), ("vendor", fabricante), ("device", modelo)):
            (d / f).write_text(v + "\n")
        if pantalla is not None:
            (d / "boot_vga").write_text(f"{pantalla}\n")
        if grupo is not None:
            g = self.raiz / "kernel/iommu_groups" / str(grupo)
            (g / "devices").mkdir(parents=True, exist_ok=True)
            enlace(g / "devices" / direccion, d)
            enlace(d / "iommu_group", g)
        self.controlador(direccion, controlador)

    def controlador(self, direccion, nombre):
        e = self.raiz / "bus/pci/devices" / direccion / "driver"
        if e.is_symlink():
            e.unlink()
        if nombre:
            c = self.raiz / "bus/pci/drivers" / nombre
            c.mkdir(parents=True, exist_ok=True)
            enlace(e, c)

    def foto(self):
        """Todo lo que hay: nombre, contenido o destino del enlace, permisos y fecha de cambio."""
        res = []
        for carpeta, carpetas, archivos in os.walk(self.raiz):
            for n in ("", *carpetas, *archivos):
                p = os.path.join(carpeta, n) if n else carpeta
                s = os.lstat(p)
                que = os.readlink(p) if os.path.islink(p) else Path(p).read_bytes() if os.path.isfile(p) else None
                res.append((p, s.st_mode, s.st_mtime_ns, s.st_ctime_ns, que))
        return sorted(res)


def enlace(donde, a):
    if not donde.is_symlink():
        donde.symlink_to(os.path.relpath(a, donde.parent))


def montar(raiz):
    """A (NVIDIA con su sonido, detrás de un puente) y B se pueden ceder. Las demás, no, cada una por lo suyo."""
    shutil.rmtree(raiz, ignore_errors=True)
    s = Sys(raiz)
    s.aparato("0000:00:01.0", "0x060400", "0x8086", "0x1901", 1, "pcieport")
    s.aparato(A, "0x030000", "0x10de", "0x1f07", 1, "vfio-pci", 0)
    s.aparato("0000:01:00.1", "0x040300", "0x10de", "0x10f9", 1, "vfio-pci")
    s.aparato(B, "0x030200", "0x1002", "0x73bf", 2, "vfio-pci", 0)
    s.aparato(INTEL, "0x030000", "0x8086", "0x3e9b", 0, "i915", 1)
    s.aparato(EN_USO, "0x030000", "0x10de", "0x2204", 3, "nvidia", 0)
    s.aparato(INCOMPLETA, "0x030000", "0x10de", "0x1eb0", 4, "vfio-pci", 0)
    s.aparato("0000:04:00.1", "0x0c0330", "0x10de", "0x1ad8", 4, "xhci_hcd")
    return s
