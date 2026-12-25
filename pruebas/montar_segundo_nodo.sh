#!/bin/bash
# Prepara máquinas virtuales desechables (portal en una y uno o dos nodos) y deja las variables de real_segundo_nodo.py
# y real_tres_servidores.py.
# Uso: LAB=ruta/lab.sh PROGRAMAS=carpeta/con/pupitre/y/conmutador montar_segundo_nodo.sh portal nodo [nodo2] archivo-de-variables
# LAB crea máquinas con «nueva», «ssh», «copia», «lista», «puerto», «matar», «arrancar» y «red … cortar|unir», con red
# privada entre ellas. Dentro hace falta libvirt, QEMU, la web de noVNC e IronRDP en ~/vdi/web-extra y una plantilla
# en ~/vdi/construir/debian13-xfce.qcow2.
# MB_PORTAL y MB_NODO: memoria de las máquinas. TOPE_PORTAL: la que el portal da a sus escritorios.
set -euo pipefail
P=$1; V=${*: -1}; NODOS=("${@:2:$#-2}"); [ ${#NODOS[@]} -ge 1 ] || { echo "Faltan máquinas"; exit 1; }
AQUI=$(cd "$(dirname "$0")/.." && pwd); : "${LAB:?}" "${PROGRAMAS:?}"
# El nodo guarda 2 GB para él: se le apunta a mano lo que puede dar.
MB_NODO=${MB_NODO:-5120}; RAM=$((MB_NODO - ${MB_SISTEMA:-1536}))
de() { "$LAB" lista | grep "^$1 " | grep -o 'privada=[0-9.]*' | cut -d= -f2; }
"$LAB" nueva "$P" "${MB_PORTAL:-2048}" 4
for N in "${NODOS[@]}"; do "$LAB" nueva "$N" "$MB_NODO" 4; done

"$LAB" ssh "$P" mkdir -p pupitre
for x in web ayuda; do "$LAB" copia "$P" "$AQUI/$x" :/home/lab/pupitre/; done
for x in pupitre conmutador; do "$LAB" copia "$P" "$PROGRAMAS/$x" :/home/lab/pupitre/$x; done

"$LAB" ssh "$P" "TOPE=${TOPE_PORTAL:-1024} bash -s" <<'R'
set -e
cp -r ~/vdi/web-extra/novnc ~/vdi/web-extra/ironrdp ~/pupitre/web/
export PUPITRE_LIBVIRT=qemu:///system
~/pupitre/pupitre instalar preparar
~/pupitre/pupitre instalar plantilla ~/vdi/construir/debian13-xfce.qcow2
~/pupitre/pupitre instalar firmware
mkdir -p ~/.config/systemd/user ~/datos; chmod 700 ~/datos
cat >~/.config/systemd/user/pupitre.service <<U
[Service]
Environment=PUPITRE_MODO=solo PUPITRE_LIBVIRT=qemu:///system PUPITRE_WEB=%h/pupitre/web VDI_DATOS=%h/datos VDI_PUERTO=8089 VDI_RAM_MAX=$TOPE
ExecStart=%h/pupitre/pupitre
Restart=on-failure
[Install]
WantedBy=default.target
U
systemctl --user daemon-reload; systemctl --user enable --now pupitre
for i in $(seq 60); do curl -s -o /dev/null http://127.0.0.1:8089/ && exit 0; sleep .5; done
journalctl --user -u pupitre -n 30 --no-pager; exit 1
R

# Cuenta de administración del portal.
CLAVE="Pr-$(head -c 18 /dev/urandom | base64 | tr -d '/+=')-9a"
"$LAB" ssh "$P" "CLAVE='$CLAVE' bash -s" <<'R'
set -e
u=http://127.0.0.1:8089
pedir() { curl -sf -b ~/galletas -c ~/galletas -H "Origin: $u" -H 'Content-Type: application/json' "$u/api/$1" ${2:+-d "$2"}; }
codigo=$(cat ~/datos/codigo-instalacion)
pedir configurar "{\"codigo\":\"$codigo\",\"usuario\":\"admin\",\"nombre\":\"Prueba\",\"clave\":\"$CLAVE\"}" >/dev/null
pedir entrar "{\"usuario\":\"admin\",\"clave\":\"$CLAVE\"}" >/dev/null
R

PUERTO=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
# El túnel se repite si hace falta: ssh -f -N -L
ssh -i "$(dirname "$LAB")/clave" -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR -f -N -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:$PUERTO:127.0.0.1:8089" -p "$("$LAB" puerto "$P")" lab@127.0.0.1
umask 077
cat >"$V" <<F
export PUPITRE_URL=http://127.0.0.1:$PUERTO PUPITRE_USUARIO=admin PUPITRE_CLAVE='$CLAVE'
export PUPITRE_VIRSH_PRINCIPAL='$LAB ssh $P virsh -c qemu:///system'
export PUPITRE_REINICIAR_PORTAL='$LAB ssh $P systemctl --user restart pupitre'
F

# Cada nodo: una cuenta que solo está en el grupo libvirt, y un SSH aparte en el 2222 que la prueba puede parar.
i=0
for N in "${NODOS[@]}"; do
  i=$((i + 1)); S=$([ $i = 1 ] || echo $i)
  "$LAB" copia "$N" "$PROGRAMAS/pupitre" :/tmp/pupitre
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
  DIR="pupitre@$(de "$N"):2222"
  # El alta, para tener la clave que el nodo debe admitir.
  PUBLICA=$("$LAB" ssh "$P" "NODO='$DIR' N=$i RAM=$RAM bash -s" <<'R'
set -e
u=http://127.0.0.1:8089
pedir() { curl -sf -b ~/galletas -c ~/galletas -H "Origin: $u" -H 'Content-Type: application/json' "$u/api/$1" ${2:+-d "$2"}; }
pedir nodos "{\"nombre\":\"Nodo de prueba $N\",\"direccion\":\"$NODO\",\"ram\":$RAM}" >/dev/null
pedir nodos | python3 -c 'import json,sys; print(json.load(sys.stdin)["clave"])'
R
  )
  "$LAB" ssh "$N" 'sudo -u pupitre sh -c "umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys"' <<<"restrict,command=\"/usr/local/bin/pupitre nodo\" $PUBLICA"
  HUELLA=$("$LAB" ssh "$N" ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f2)
  cat >>"$V" <<F
export PUPITRE_NODO$S='$DIR' PUPITRE_HUELLA$S='$HUELLA'
export PUPITRE_VIRSH_NODO$S='$LAB ssh $N virsh -c qemu:///system'
export PUPITRE_CAER_APAGADO$S='$LAB matar $N' PUPITRE_VOLVER_APAGADO$S='for i in \$(seq 180); do $LAB arrancar $N && exit 0; sleep 10; done; exit 1'
export PUPITRE_CAER_RED$S='$LAB red $N cortar' PUPITRE_VOLVER_RED$S='$LAB red $N unir'
export PUPITRE_CAER_SSH$S='$LAB ssh $N sudo systemctl stop sshd-nodo' PUPITRE_VOLVER_SSH$S='$LAB ssh $N sudo systemctl start sshd-nodo'
F
done
echo "Listo. . $V && python3 pruebas/real_segundo_nodo.py"
