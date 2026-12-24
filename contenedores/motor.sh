#!/bin/bash
# El motor: su propio libvirt y QEMU. No usa ni toca el libvirt del servidor.
# Reiniciar este contenedor SÍ apaga los escritorios; reiniciar los demás, no.
set -uo pipefail
export LIBVIRT_DEFAULT_URI=qemu:///system

if [ "${1:-}" = salud ]; then
  [ -w /dev/kvm ] || { echo "No se puede usar /dev/kvm."; exit 1; }
  timeout 8 virsh -q list >/dev/null || { echo "libvirt no contesta."; exit 1; }
  # La red de los escritorios la crea el portal la primera vez. Si existe, tiene que estar en marcha con su reparto de direcciones.
  if timeout 5 virsh -q net-info vdi >/dev/null 2>&1; then
    timeout 5 virsh -q net-info vdi | grep -qE '^Active:\s+yes' || { echo "La red «vdi» está parada."; exit 1; }
    grep -qx dnsmasq /proc/[0-9]*/comm 2>/dev/null || { echo "No está dnsmasq: los escritorios no reciben dirección."; exit 1; }
  fi
  exit 0
fi

rm -f /run/marca/arranque
[ -c /dev/kvm ] || { echo "No está /dev/kvm dentro del motor. Comprueba la virtualización con: bash contenedores/comprobar.sh"; sleep 10; exit 1; }
# El grupo «kvm» de dentro no tiene por qué ser el del servidor. Es el nodo del contenedor, no el del servidor.
chgrp kvm /dev/kvm && chmod 660 /dev/kvm || { echo "No se puede preparar /dev/kvm."; exit 1; }

# libvirt necesita repartir sus grupos de control. Con cgroup v2 no puede haber procesos en la raíz.
if mkdir -p /sys/fs/cgroup/motor 2>/dev/null; then
  for p in $(cat /sys/fs/cgroup/cgroup.procs); do echo "$p" >/sys/fs/cgroup/motor/cgroup.procs 2>/dev/null; done
  for c in $(cat /sys/fs/cgroup/cgroup.controllers); do echo "+$c" >/sys/fs/cgroup/cgroup.subtree_control 2>/dev/null; done
else
  echo "Aviso: sin grupos de control. Los límites de procesador y disco no se aplicarán."
fi

# Lo definido (redes, filtros, máquinas) se guarda fuera. La configuración de libvirt es siempre la de esta imagen.
cp -an /usr/share/libvirt-de-serie/. /etc/libvirt/
cat >/etc/libvirt/libvirtd.conf <<'FIN'
unix_sock_group = "libvirt"
unix_sock_rw_perms = "0770"
unix_sock_ro_perms = "0770"
auth_unix_ro = "none"
auth_unix_rw = "none"
FIN
cat >/etc/libvirt/qemu.conf <<'FIN'
user = "libvirt-qemu"
group = "kvm"
# AppArmor no se puede gestionar desde un contenedor: las máquinas quedan encerradas por el contenedor,
# su usuario sin privilegios y el filtro de llamadas de QEMU.
security_driver = "none"
# Los espacios de montaje propios pedirían CAP_SYS_ADMIN.
namespaces = []
remember_owner = 0
FIN
install -d /var/lib/libvirt/images /var/lib/libvirt/qemu /var/lib/libvirt/swtpm /var/log/libvirt/qemu /var/cache/libvirt/qemu /var/log/swtpm/libvirt/qemu /run/libvirt/common /run/libvirt/qemu /run/libvirt/network /run/libvirt/storage /run/libvirt/nwfilter
# Restos de la vez anterior: nada de aquello sigue en marcha.
rm -rf /run/libvirt/*.pid /run/libvirt/*sock* /run/libvirtd.pid /run/virtlogd.pid /run/libvirt/network/* /run/libvirt/qemu/*.pid /run/libvirt/qemu/*.xml

virtlogd -d || { echo "No ha arrancado virtlogd."; exit 1; }
libvirtd &
DEMONIO=$!
PARAR=
# Al parar el motor se pide a cada escritorio que se apague bien antes de cortarlo.
parar() {
  PARAR=1
  local vivas
  vivas=$(timeout 10 virsh -q list --name 2>/dev/null | grep . || true)
  if [ -n "$vivas" ]; then
    echo "Apagando los escritorios antes de parar el motor."
    for m in $vivas; do timeout 5 virsh shutdown "$m" >/dev/null 2>&1; done
    for _ in $(seq "${PUPITRE_ESPERA_APAGADO:-60}"); do [ -z "$(timeout 5 virsh -q list --name 2>/dev/null | grep . || true)" ] && break; sleep 1; done
  fi
  kill "$DEMONIO" 2>/dev/null
}
trap parar TERM INT

for _ in $(seq 100); do timeout 2 virsh -q list >/dev/null 2>&1 && break; sleep 0.2; done
timeout 5 virsh -q list >/dev/null || { echo "libvirt no ha arrancado."; exit 1; }
# Lo que tuviera marcado como arranque propio.
for r in $(virsh -q net-list --inactive --name 2>/dev/null); do virsh net-start "$r" || true; done
# Los demás contenedores comparten la red de este: con la marca saben que hay que volver a entrar en ella.
cat /proc/sys/kernel/random/uuid >/run/marca/arranque
echo "Motor en marcha."

while true; do
  wait "$DEMONIO"
  [ -n "$PARAR" ] && break
  kill -0 "$DEMONIO" 2>/dev/null && continue
  # Las máquinas siguen aunque libvirt caiga: se vuelve a iniciar sin tocarlas.
  echo "libvirt ha terminado. Se vuelve a iniciar."
  sleep 2
  rm -f /run/libvirtd.pid
  libvirtd &
  DEMONIO=$!
done
wait
exit 0
