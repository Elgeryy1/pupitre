#!/bin/bash
# Prepara dos máquinas virtuales desechables (portal en una, nodo en otra) y deja las variables de real_segundo_nodo.py.
# Uso: LAB=ruta/lab.sh PROGRAMAS=carpeta/con/pupitre/y/conmutador montar_segundo_nodo.sh portal nodo archivo-de-variables
# LAB crea máquinas con «nueva», «ssh», «copia», «lista», «puerto», «matar», «arrancar» y «red … cortar|unir», con red
# privada entre ellas. Dentro hace falta libvirt, QEMU, la web de noVNC e IronRDP en ~/vdi/web-extra y una plantilla
# en ~/vdi/construir/debian13-xfce.qcow2.
set -euo pipefail
P=$1 N=$2 V=$3; AQUI=$(cd "$(dirname "$0")/.." && pwd); : "${LAB:?}" "${PROGRAMAS:?}"
# El nodo guarda 2 GB para él: con menos de 5 GB no cabe un escritorio de 2.
"$LAB" nueva "$P" "${MB_PORTAL:-2048}" 4; "$LAB" nueva "$N" "${MB_NODO:-5120}" 4
de() { "$LAB" lista | grep "^$1 " | grep -o 'privada=[0-9.]*' | cut -d= -f2; }
IP=$(de "$N")

"$LAB" ssh "$P" mkdir -p pupitre
for x in web ayuda; do "$LAB" copia "$P" "$AQUI/$x" :/home/lab/pupitre/; done
for x in pupitre conmutador; do "$LAB" copia "$P" "$PROGRAMAS/$x" :/home/lab/pupitre/$x; done
"$LAB" copia "$N" "$PROGRAMAS/pupitre" :/tmp/pupitre

"$LAB" ssh "$P" 'bash -s' <<'R'
set -e
cp -rn ~/vdi/web-extra/novnc ~/vdi/web-extra/ironrdp ~/pupitre/web/
export PUPITRE_LIBVIRT=qemu:///system
~/pupitre/pupitre instalar preparar
~/pupitre/pupitre instalar plantilla ~/vdi/construir/debian13-xfce.qcow2
~/pupitre/pupitre instalar firmware
mkdir -p ~/.config/systemd/user ~/datos; chmod 700 ~/datos
cat >~/.config/systemd/user/pupitre.service <<U
[Service]
Environment=PUPITRE_MODO=solo PUPITRE_LIBVIRT=qemu:///system PUPITRE_WEB=%h/pupitre/web VDI_DATOS=%h/datos VDI_PUERTO=8089 VDI_RAM_MAX=1024
ExecStart=%h/pupitre/pupitre
Restart=on-failure
[Install]
WantedBy=default.target
U
systemctl --user daemon-reload; systemctl --user enable --now pupitre
for i in $(seq 60); do curl -s -o /dev/null http://127.0.0.1:8089/ && exit 0; sleep .5; done
journalctl --user -u pupitre -n 30 --no-pager; exit 1
R

# El nodo: una cuenta que solo está en el grupo libvirt, y un SSH aparte en el 2222 que la prueba puede parar.
"$LAB" ssh "$N" 'sudo bash -s' <<'R'
set -e
install -m 755 /tmp/pupitre /usr/local/bin/pupitre
useradd -m -s /bin/bash -G libvirt pupitre
runuser -u pupitre -- /usr/local/bin/pupitre nodo preparar
cat >/etc/systemd/system/sshd-nodo.service <<U
[Unit]
After=network.target
[Service]
RuntimeDirectory=sshd
RuntimeDirectoryPreserve=yes
ExecStart=/usr/sbin/sshd -D -p 2222
[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload; systemctl enable --now sshd-nodo
R

# Cuenta de administración del portal y alta del nodo, para tener la clave que el nodo debe admitir.
CLAVE="Pr-$(head -c 18 /dev/urandom | base64 | tr -d '/+=')-9a"
PUBLICA=$("$LAB" ssh "$P" "CLAVE='$CLAVE' NODO='pupitre@$IP:2222' RAM=$((${MB_NODO:-5120} - 1536)) bash -s" <<'R'
set -e
u=http://127.0.0.1:8089; j=$(mktemp)
pedir() { curl -sf -b $j -c $j -H "Origin: $u" -H 'Content-Type: application/json' "$u/api/$1" ${2:+-d "$2"}; }
codigo=$(cat ~/datos/codigo-instalacion)
pedir configurar "{\"codigo\":\"$codigo\",\"usuario\":\"admin\",\"nombre\":\"Prueba\",\"clave\":\"$CLAVE\"}" >/dev/null
pedir entrar "{\"usuario\":\"admin\",\"clave\":\"$CLAVE\"}" >/dev/null
pedir nodos "{\"nombre\":\"Prueba real\",\"direccion\":\"$NODO\",\"ram\":$RAM}" >/dev/null
pedir nodos | python3 -c 'import json,sys; print(json.load(sys.stdin)["clave"])'
rm $j
R
)
"$LAB" ssh "$N" 'sudo -u pupitre sh -c "umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys"' <<<"restrict,command=\"/usr/local/bin/pupitre nodo\" $PUBLICA"
HUELLA=$("$LAB" ssh "$N" ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f2)

PUERTO=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
# El túnel se repite si hace falta: ssh -f -N -L
TUNEL="ssh -i $(dirname "$LAB")/clave -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR -f -N -o ExitOnForwardFailure=yes -L 127.0.0.1:$PUERTO:127.0.0.1:8089 -p $("$LAB" puerto "$P") lab@127.0.0.1"
$TUNEL
umask 077
cat >"$V" <<F
export PUPITRE_URL=http://127.0.0.1:$PUERTO PUPITRE_USUARIO=admin PUPITRE_CLAVE='$CLAVE' PUPITRE_NODO='pupitre@$IP:2222' PUPITRE_HUELLA='$HUELLA'
export PUPITRE_VIRSH_NODO='$LAB ssh $N virsh -c qemu:///system' PUPITRE_VIRSH_PRINCIPAL='$LAB ssh $P virsh -c qemu:///system'
export PUPITRE_CAER_APAGADO='$LAB matar $N' PUPITRE_VOLVER_APAGADO='$LAB arrancar $N'
export PUPITRE_CAER_RED='$LAB red $N cortar' PUPITRE_VOLVER_RED='$LAB red $N unir'
export PUPITRE_CAER_SSH='$LAB ssh $N sudo systemctl stop sshd-nodo' PUPITRE_VOLVER_SSH='$LAB ssh $N sudo systemctl start sshd-nodo'
export PUPITRE_REINICIAR_PORTAL='$LAB ssh $P systemctl --user restart pupitre'
F
echo "Listo. . $V && python3 pruebas/real_segundo_nodo.py"
