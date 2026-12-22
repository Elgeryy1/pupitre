"""ISO mínima de prueba, con BIOS, UEFI y arranque seguro, hecha con el cargador y el núcleo de la imagen Debian ya descargada. No baja nada.
Uso: iso_minima.py <carpeta de trabajo>. Deja allí prueba.iso. No la modifica: trabaja sobre una copia.
Al arrancar enseña el equipo que ve y, si el primer disco está vacío, le «instala» un sector de arranque que dice DESDE EL DISCO."""
import json, os, pathlib, struct, subprocess, sys

ORIGEN = pathlib.Path.home() / "vdi/descargas/debian-13-generic-amd64.qcow2"
D = pathlib.Path(sys.argv[1]).resolve(); D.mkdir(parents=True, exist_ok=True); os.chdir(D)
def corre(*a, **k): return subprocess.run(a, check=True, capture_output=True, **k).stdout

GUION = r"""#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
mkdir -p /proc /sys /dev; mount -t proc proc /proc; mount -t sysfs sys /sys; mount -t devtmpfs dev /dev 2>/dev/null
exec >/dev/tty0 2>&1 </dev/tty0
for m in ahci sd_mod sr_mod virtio_pci virtio_blk virtio_net e1000e floppy; do modprobe $m 2>/dev/null; done
sleep 4
echo; echo "=== ISO DE PRUEBA DE PUPITRE: ARRANCADA DESDE EL CD ==="
if [ -d /sys/firmware/efi ]; then echo "Firmware: UEFI"; else echo "Firmware: BIOS"; fi
[ -d /sys/class/tpm/tpm0 ] && echo "TPM: $(cat /sys/class/tpm/tpm0/tpm_version_major)" || echo "TPM: no hay"
dmesg | grep -i -m1 "secureboot:"
echo "Discos y lectores:"; for b in /sys/block/sd* /sys/block/vd* /sys/block/sr* /sys/block/fd*; do [ -e $b ] && echo "  ${b##*/} $(cat $b/size) sectores"; done
echo "Red:"; for n in /sys/class/net/*; do [ -e $n/device/driver ] && echo "  ${n##*/} $(readlink $n/device/driver | sed 's/.*\///')"; done
echo "Reloj del equipo: $(cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time)"
d=/dev/sda; [ -e /dev/vda ] && d=/dev/vda
if [ ! -b $d ]; then echo "SIN DISCO"; elif [ -z "$(dd if=$d bs=512 count=1 2>/dev/null)" ]; then dd if=/sector.bin of=$d bs=512 && sync && echo "INSTALADO en $d" || echo "NO SE PUEDE ESCRIBIR EN $d"; else echo "$d YA TENIA SISTEMA"; fi
while :; do sleep 60; done
"""


def sector():
    msg = b"\r\nARRANCADO DESDE EL DISCO\r\n\0"
    return (bytes.fromhex("31c08ed8be157cac08c07406b40ecd10ebf5f4ebfd") + msg).ljust(510, b"\0") + b"\x55\xaa"


def cpio(archivos):
    res = b""
    for n, (nombre, dato, modo) in enumerate([*archivos, ("TRAILER!!!", b"", 0)], 1):
        nb = nombre.encode() + b"\0"
        res += b"070701" + "".join(f"{x:08x}" for x in (n, modo, 0, 0, 1, 0, len(dato), 0, 0, 0, 0, len(nb), 0)).encode() + nb
        res += b"\0" * (-len(res) % 4) + dato
        res += b"\0" * (-len(res) % 4)
    return res.ljust((len(res) + 511) // 512 * 512, b"\0")


def fat16(archivos):
    """Sistema de archivos FAT16 con EFI/BOOT/*: basta para que lo lea el firmware y no hace falta ninguna herramienta."""
    porc, total, raiz = 4, 32768, 512                          # 16 MiB, grupos de 2 KiB
    fat = (total // porc * 2 + 511) // 512 + 1
    datos0 = 1 + 2 * fat + raiz * 32 // 512
    tabla, datos, siguiente = [0xFFF8, 0xFFFF], bytearray(), 2
    def guarda(b):
        nonlocal siguiente
        n, ini = max(1, -(-len(b) // (porc * 512))), siguiente
        tabla.extend([*range(ini + 1, ini + n), 0xFFFF]); datos.extend(b.ljust(n * porc * 512, b"\0")); siguiente += n
        return ini
    def ficha(nombre, atr, ini, tam=0):
        base, _, ext = nombre.partition(".")
        cod = nombre.encode() if nombre in (".", "..") else None
        return struct.pack("<11sB10sHHHI", (cod.ljust(11) if cod else base.encode().ljust(8) + ext.encode().ljust(3)), atr, b"", 0, 0x21, ini, tam)
    hijos = [ficha(n, 0x20, guarda(b), len(b)) for n, b in archivos]
    boot, efi = siguiente, siguiente + 1
    guarda(ficha(".", 0x10, boot) + ficha("..", 0x10, efi) + b"".join(hijos))
    guarda(ficha(".", 0x10, efi) + ficha("..", 0x10, 0) + ficha("BOOT", 0x10, boot))
    inicio = struct.pack("<3s8sHBHBHHBHHHIIBBBI11s8s", b"\xeb\x3c\x90", b"PUPITRE ", 512, porc, 1, 2, raiz, total, 0xF8, fat, 32, 64, 0, 0, 0x80, 0, 0x29, 1, b"PUPITRE    ", b"FAT16   ").ljust(510, b"\0") + b"\x55\xaa"
    ta = b"".join(struct.pack("<H", x) for x in tabla).ljust(fat * 512, b"\0")
    img = inicio + ta + ta + ficha("EFI", 0x10, efi).ljust(raiz * 32, b"\0") + datos
    assert datos0 * 512 == len(inicio + ta + ta) + raiz * 32 and len(img) < total * 512
    return img.ljust(total * 512, b"\0")


corre("qemu-img", "convert", "-O", "raw", str(ORIGEN), "copia.raw")
ini = max(json.loads(corre("/usr/sbin/sfdisk", "-J", "copia.raw"))["partitiontable"]["partitions"], key=lambda p: p["size"])["start"] * 512
def dentro(orden): return corre("/usr/sbin/debugfs", "-R", orden, f"copia.raw?offset={ini}").decode(errors="replace")
def saca(ruta, a): dentro(f"dump {ruta} {a}"); assert os.path.getsize(a), ruta
nucleo = next(l.split("/")[5] for l in dentro("ls -p /boot").splitlines() if "/vmlinuz-" in l)
pathlib.Path("iso/boot/grub").mkdir(parents=True, exist_ok=True); pathlib.Path("iso/.disk").mkdir(exist_ok=True)
saca("/boot/" + nucleo, "iso/boot/vmlinuz"); saca("/boot/" + nucleo.replace("vmlinuz", "initrd.img"), "initrd")
saca("/usr/lib/shim/shimx64.efi.signed", "shim.efi"); saca("/usr/lib/grub/x86_64-efi-signed/gcdx64.efi.signed", "grub.efi")
corre("rm", "-rf", "i386-pc"); dentro("rdump /usr/lib/grub/i386-pc .")
# El guion va detrás del initrd de Debian: el núcleo une los dos archivos.
i = pathlib.Path("initrd").read_bytes()
pathlib.Path("iso/boot/initrd").write_bytes(i.ljust((len(i) + 511) // 512 * 512, b"\0") + cpio([("pupitre", GUION.encode(), 0o100755), ("sector.bin", sector(), 0o100644)]))
pathlib.Path("iso/.disk/info").write_text("Prueba de Pupitre\n")
pathlib.Path("iso/boot/grub/grub.cfg").write_text("set timeout=0\nmenuentry prueba {\n linux /boot/vmlinuz rdinit=/pupitre quiet console=tty0\n initrd /boot/initrd\n}\n")
corre("grub-mkimage", "-d", "i386-pc", "-O", "i386-pc", "-p", "/boot/grub", "-o", "nucleo.img", "biosdisk", "iso9660", "linux", "normal", "configfile", "search", "echo")
pathlib.Path("iso/boot/bios.img").write_bytes(pathlib.Path("i386-pc/cdboot.img").read_bytes() + pathlib.Path("nucleo.img").read_bytes())
pathlib.Path("iso/boot/efi.img").write_bytes(fat16([("BOOTX64.EFI", pathlib.Path("shim.efi").read_bytes()), ("GRUBX64.EFI", pathlib.Path("grub.efi").read_bytes())]))
corre("xorriso", "-as", "mkisofs", "-quiet", "-V", "PUPITRE", "-J", "-r", "-o", "prueba.iso", "-b", "boot/bios.img", "-no-emul-boot", "-boot-load-size", "4", "-boot-info-table",
      "-eltorito-alt-boot", "-e", "boot/efi.img", "-no-emul-boot", "iso")
os.unlink("copia.raw")
print("prueba.iso", os.path.getsize("prueba.iso"))
