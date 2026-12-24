#!/bin/bash
# Construye la plantilla mínima (sin escritorio gráfico) desde la imagen oficial de Debian. Sin root. Necesita internet,
# qemu, xorriso y curl. Deja $D/construir/debian13-minima.qcow2; se sube con «pupitre instalar minima».
set -euo pipefail
D=${VDI_DIR:-$HOME/vdi}; A=$(cd "$(dirname "$0")" && pwd); C=$D/construir; mkdir -p "$C" "$D/descargas"
# Una compilación fechada y su resumen, sacado de la imagen que Debian firmaba con SHA512SUMS. Para cambiarla, las dos líneas.
FECHA=20261217-2695; SUMA=439392024a2d372cd83d32f115196f3eec70436ae98a5d3adbf3f9232b1b4369
IMAGEN=debian-13-genericcloud-amd64-$FECHA.qcow2
cd "$D/descargas"
[ -f "$IMAGEN" ] || { curl -fL -o "$IMAGEN.parte" "https://cloud.debian.org/images/cloud/trixie/$FECHA/$IMAGEN" && mv "$IMAGEN.parte" "$IMAGEN"; }
echo "$SUMA  $IMAGEN" | sha256sum -c -
cd "$C"; rm -f minima.qcow2 minima.iso minima.log
qemu-img convert -O qcow2 "$D/descargas/$IMAGEN" minima.qcow2; qemu-img resize -q minima.qcow2 8G
printf 'instance-id: vdi-minima\n' > meta-data; cp "$A/user-data-minima" user-data
xorriso -as mkisofs -quiet -V cidata -J -r -o minima.iso user-data meta-data
timeout 1800 qemu-system-x86_64 -name vdi-minima -machine q35,accel=kvm -cpu host -smp 4 -m 2048 -display none -no-reboot \
  -drive file=minima.qcow2,if=virtio,discard=unmap,detect-zeroes=unmap -drive file=minima.iso,if=virtio,format=raw,readonly=on \
  -nic user,model=virtio-net-pci -device virtio-rng-pci -device virtio-vga -serial file:minima.log -monitor none
grep -q "VDI-PLANTILLA fallos:\[\]" minima.log && grep -q VDI-PLANTILLA-FIN minima.log
qemu-img convert -c -O qcow2 minima.qcow2 debian13-minima.qcow2.nuevo; qemu-img check -q debian13-minima.qcow2.nuevo
mv debian13-minima.qcow2.nuevo debian13-minima.qcow2; rm -f minima.qcow2 minima.iso; ls -lh debian13-minima.qcow2; echo PLANTILLA-OK
