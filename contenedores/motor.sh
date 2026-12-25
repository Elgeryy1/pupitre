#!/bin/bash
# El motor: su propio libvirt y QEMU. No usa ni toca el libvirt del servidor.
# Reiniciar este contenedor SÍ apaga los escritorios; reiniciar los demás, no.
set -uo pipefail
export LIBVIRT_DEFAULT_URI=qemu:///system

if [ "${1:-}" = salud ]; then
  [ -s /run/marca/arranque ] || { echo "El motor aún está arrancando."; exit 1; }
  [ -w /dev/kvm ] || { echo "No se puede usar /dev/kvm."; exit 1; }
  timeout 8 virsh -q list >/dev/null || { echo "libvirt no contesta."; exit 1; }
  ip link show vdi0 2>/dev/null | grep -q '<[^>]*\bUP\b' || { echo "La red de los escritorios está parada."; exit 1; }
  nft list table bridge pupitre >/dev/null 2>&1 || { echo "Falta la regla que aísla unos escritorios de otros."; exit 1; }
  [ "$(cat /proc/"$(cat /run/dnsmasq.pid 2>/dev/null)"/comm 2>/dev/null)" = dnsmasq ] || { echo "No está dnsmasq: los escritorios no reciben dirección."; exit 1; }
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
# Restos de la vez anterior: en un servidor /run se vacía al arrancar, aquí es un volumen. Si quedan, las máquinas no encienden.
find /run/libvirt -mindepth 1 -delete
rm -f /run/libvirtd.pid /run/virtlogd.pid

# La red de los escritorios. Con «nat», libvirt escribe en /proc/sys, que en un contenedor es de solo lectura: el puente,
# el reparto de direcciones y la salida a internet se ponen aquí y a libvirt se le declara como puente ya hecho.
if ! ip link show vdi0 >/dev/null 2>&1; then
  ip link add vdi0 type bridge stp_state 1 forward_delay 0 && ip addr add 10.77.0.1/24 dev vdi0 && ip link set vdi0 up \
    || { echo "No se puede crear la red de los escritorios."; exit 1; }
fi
nft -f - <<'FIN' || { echo "No se puede dar salida a la red de los escritorios."; exit 1; }
table ip pupitre
delete table ip pupitre
table ip pupitre {
  chain salida { type nat hook postrouting priority srcnat; ip saddr 10.77.0.0/24 ip daddr != 10.77.0.0/24 masquerade; }
  chain paso { type filter hook forward priority filter; oifname "vdi0" iifname != "vdi0" ct state new drop; }
}
# Un escritorio no ve a otro por la red de internet. libvirt lo haría escribiendo en /sys, que aquí es de solo lectura.
table bridge pupitre
delete table bridge pupitre
table bridge pupitre {
  chain paso { type filter hook forward priority filter; iifname "vnet*" oifname "vnet*" drop; }
}
FIN
# Con nodos en contenedores, los escritorios no llegan a la red por la que el portal habla con ellos.
if [ -n "${PUPITRE_VETADA:-}" ]; then
  nft add rule ip pupitre paso iifname "vdi0" ip daddr "$PUPITRE_VETADA" drop || { echo "No se puede cerrar el paso a la red de los nodos."; exit 1; }
fi
mkdir -p /var/lib/libvirt/dnsmasq
reparto() {
  dnsmasq --keep-in-foreground --conf-file=/dev/null --interface=vdi0 --bind-interfaces --except-interface=lo \
    --dhcp-range=10.77.0.10,10.77.0.250,30m --dhcp-authoritative --no-ping --dhcp-leasefile=/var/lib/libvirt/dnsmasq/vdi.leases \
    --pid-file=/run/dnsmasq.pid &
  REPARTO=$!
}
reparto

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
  kill "$DEMONIO" "$REPARTO" 2>/dev/null
}
trap parar TERM INT

for _ in $(seq 100); do timeout 2 virsh -q list >/dev/null 2>&1 && break; sleep 0.2; done
timeout 5 virsh -q list >/dev/null || { echo "libvirt no ha arrancado."; exit 1; }
if ! virsh -q net-info vdi >/dev/null 2>&1; then
  echo "<network><name>vdi</name><forward mode='bridge'/><bridge name='vdi0'/></network>" >/tmp/vdi.xml
  virsh -q net-define /tmp/vdi.xml && virsh -q net-autostart vdi || exit 1
fi
# libvirt puede estar iniciándola él solo en este momento: se mira cómo queda, no lo que conteste al iniciarla.
activa() { virsh -q net-list --name | grep -qx vdi; }
activa || virsh -q net-start vdi >/dev/null 2>&1 || sleep 1
activa || { echo "No se ha podido iniciar la red de los escritorios."; exit 1; }
# Los demás contenedores comparten la red de este: con la marca saben que hay que volver a entrar en ella.
cat /proc/sys/kernel/random/uuid >/run/marca/arranque
echo "Motor en marcha."

while true; do
  wait -n
  [ -n "$PARAR" ] && break
  if ! kill -0 "$REPARTO" 2>/dev/null; then
    echo "dnsmasq ha terminado. Se vuelve a iniciar."
    sleep 2
    reparto
  fi
  if ! kill -0 "$DEMONIO" 2>/dev/null; then
    # Las máquinas siguen aunque libvirt caiga: se vuelve a iniciar sin tocarlas.
    echo "libvirt ha terminado. Se vuelve a iniciar."
    sleep 2
    rm -f /run/libvirtd.pid
    libvirtd &
    DEMONIO=$!
  fi
done
wait
exit 0
