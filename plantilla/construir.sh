#!/bin/bash
# Construye la plantilla con la cuenta normal. No toca libvirt del sistema ni necesita root.
set -euo pipefail
D=${VDI_DIR:-$HOME/vdi}; A=$(cd "$(dirname "$0")" && pwd); C=$D/construir; mkdir -p "$C"; cd "$C"
rm -f base.qcow2 semilla.iso serie.log
(cd "$D/descargas" && grep " debian-13-generic-amd64.qcow2$" SHA512SUMS | sha512sum -c -)
qemu-img convert -O qcow2 "$D/descargas/debian-13-generic-amd64.qcow2" base.qcow2; qemu-img resize -q base.qcow2 20G
printf 'instance-id: vdi-plantilla\n' > meta-data; cp "$A/user-data" user-data
xorriso -as mkisofs -quiet -V cidata -J -r -o semilla.iso user-data meta-data
timeout 3600 qemu-system-x86_64 -name vdi-plantilla -machine q35,accel=kvm -cpu host -smp 6 -m 4096 -display none -no-reboot \
  -drive file=base.qcow2,if=virtio,discard=unmap,detect-zeroes=unmap -drive file=semilla.iso,if=virtio,format=raw,readonly=on \
  -nic user,model=virtio-net-pci -device virtio-rng-pci -device virtio-vga -serial file:serie.log -monitor none
grep "VDI-PLANTILLA" serie.log
grep -q "VDI-PLANTILLA fallos:\[\]" serie.log && grep -q VDI-PLANTILLA-FIN serie.log
qemu-img convert -c -O qcow2 base.qcow2 debian13-xfce.qcow2.nuevo; qemu-img check -q debian13-xfce.qcow2.nuevo
mv debian13-xfce.qcow2.nuevo debian13-xfce.qcow2; rm -f base.qcow2 semilla.iso; ls -lh debian13-xfce.qcow2; echo PLANTILLA-OK
