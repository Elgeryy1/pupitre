#!/bin/bash
# Instala el portal con la cuenta normal. Crea solo recursos llamados «vdi» y no cambia nada más.
set -euo pipefail
D=$HOME/vdi; export LIBVIRT_DEFAULT_URI=qemu:///system; cd "$D/portal"
[ "$(id -u)" != 0 ] || { echo "No lo ejecutes como root"; exit 1; }
[ -x "$D/venv/bin/python" ] || uv venv -q --system-site-packages --python /usr/bin/python3 "$D/venv"
uv pip install -q --python "$D/venv/bin/python" -r requisitos.txt
"$D/venv/bin/python" -c "from vdi.motor import Motor; print('creado:', Motor().preparar() or 'nada, ya estaba')"
V=base-debian13-xfce-2.qcow2; I=$D/construir/debian13-xfce.qcow2
if ! virsh vol-info --pool vdi $V >/dev/null 2>&1; then
  T=$(stat -c %s "$I"); "$D/venv/bin/python" -c "from vdi.motor import Motor; Motor().importar_plantilla('$V', 20)"
  virsh vol-upload --pool vdi $V "$I" || { virsh vol-delete --pool vdi $V; exit 1; }
  virsh pool-refresh vdi >/dev/null
  C=$(mktemp -p "$D"); virsh vol-download --pool vdi $V "$C" >/dev/null
  if ! cmp -s -n "$T" "$C" "$I"; then rm -f "$C"; echo "La copia no coincide"; virsh vol-delete --pool vdi $V; exit 1; fi
  rm -f "$C"
  echo "plantilla copiada y comprobada"
fi
virsh vol-info --pool vdi $V
# UEFI con nuestro logotipo. El portal también lo rehace solo si Ubuntu actualiza «ovmf»; si no se puede, arranca con el de Ubuntu.
"$D/venv/bin/python" -c "from vdi.hardware import Taller; from vdi.motor import Motor; print('UEFI:', *Taller(Motor()).renovar_firmware())"
[ "${1:-}" = "--sin-servicio" ] && exit 0
mkdir -p "$HOME/.config/systemd/user"; cp vdi-portal.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload; systemctl --user enable --quiet vdi-portal; systemctl --user restart vdi-portal
for _ in $(seq 40); do for p in http https; do curl -skf $p://192.168.1.220:8088/api/yo && echo && exit 0; done; sleep .25; done
echo "El portal no responde. Mira: journalctl --user -u vdi-portal"; exit 1
