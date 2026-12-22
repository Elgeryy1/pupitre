#!/bin/bash
# Quita el portal, los escritorios, su red y su almacén. Borra para siempre los archivos de todos los escritorios.
set -uo pipefail
export LIBVIRT_DEFAULT_URI=qemu:///system
[ "${1:-}" = "--borrar-todo" ] || { echo "Esto borra todos los escritorios y sus archivos. Para confirmar: bash $0 --borrar-todo"; exit 1; }
systemctl --user disable --now vdi-portal 2>/dev/null; rm -f "$HOME/.config/systemd/user/vdi-portal.service"; systemctl --user daemon-reload
bash "$HOME/vdi/portal/pruebas/instancia.sh" quitar
for d in $(virsh list --name | grep '^vdi-'); do virsh destroy "$d"; done
(cd "$HOME/vdi/portal" && "$HOME/vdi/venv/bin/python" -m vdi.hardware vdi "$HOME/vdi/datos/portal.db")
if virsh pool-info vdi >/dev/null 2>&1; then
  for v in $(virsh vol-list vdi | awk '$1 ~ /^(vdi|base)-/{print $1}'); do virsh vol-delete --pool vdi "$v"; done
  virsh pool-destroy vdi && virsh pool-delete vdi; virsh pool-undefine vdi
fi
virsh net-destroy vdi; virsh net-undefine vdi; for f in $(virsh nwfilter-list | awk '$2 ~ /^vdi-alumno(-[0-9a-f]+)?$/{print $2}'); do virsh nwfilter-undefine "$f"; done
echo "Hecho. Queda la carpeta $HOME/vdi con el programa y los datos del portal; puedes borrarla."
