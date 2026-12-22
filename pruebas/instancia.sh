#!/bin/bash
# Instancia de pruebas en 127.0.0.1:8089, con prefijo y datos propios. Uso: instancia.sh nueva|quitar
set -uo pipefail
export LIBVIRT_DEFAULT_URI=qemu:///system
systemctl --user stop vdi-prueba 2>/dev/null
for d in $(virsh list --name | grep '^vdiprueba-'); do virsh destroy "$d" >/dev/null; done
for v in $(virsh vol-list vdi | awk '$1 ~ /^vdiprueba-/{print $1}'); do virsh vol-delete --pool vdi "$v" >/dev/null; done
rm -rf "$HOME/vdi/prueba"
[ "${1:-}" = nueva ] || exit 0
systemd-run --user --quiet --unit=vdi-prueba --collect -p WorkingDirectory="$HOME/vdi/portal" -p NoNewPrivileges=yes -E VDI_DATOS="$HOME/vdi/prueba" -E VDI_PREFIJO=vdiprueba \
  -E VDI_PUERTO=8089 -E VDI_RAM_MAX="${RAM:-12288}" "$HOME/vdi/venv/bin/python" -m vdi
for _ in $(seq 40); do curl -sf http://127.0.0.1:8089/api/yo >/dev/null && exit 0; sleep .25; done; exit 1
