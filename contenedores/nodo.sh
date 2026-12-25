#!/bin/bash
# Un nodo: el principal entra por SSH y solo puede ejecutar «pupitre nodo». Sin root, sin capacidades y sin contraseñas.
# En /datos/nodo quedan su clave de máquina, su identidad y la clave pública del portal (portal.pub).
set -euo pipefail
D=/datos/nodo
# En la red de Docker escucha en el 2222. En la red del equipo (compose.nodo.fuera.yaml), solo en su dirección.
PUERTO=${PUPITRE_PUERTO_NODO:-2222}
if [ "${1:-}" = salud ]; then
  # Sin red no hay dirección en la que escuchar: no es un fallo del contenedor.
  [ -z "${PUPITRE_ESCUCHA:-}" ] || [ -s /tmp/escucha ] || exit 0
  ssh-keyscan -p "$PUERTO" -t ed25519 "$(cat /tmp/escucha 2>/dev/null || echo 127.0.0.1)" 2>/dev/null | grep -q . || { echo "SSH no contesta."; exit 1; }
  timeout 8 env PUPITRE_NODO_DATOS=$D pupitre nodo estado >/dev/null || { echo "No se llega al motor."; exit 1; }
  exit 0
fi
umask 077
# Se genera una vez: al recrear el contenedor el portal sigue reconociendo al nodo.
[ -f $D/maquina ] || ssh-keygen -q -t ed25519 -N '' -C '' -f $D/maquina
: >$D/authorized_keys
if [ -s $D/portal.pub ]; then
  [ "$(wc -l <$D/portal.pub)" -le 1 ] && grep -qE '^ssh-ed25519 [A-Za-z0-9+/=]+( [A-Za-z0-9._@-]*)?$' $D/portal.pub \
    || { echo "portal.pub no es una clave pública."; sleep 30; exit 1; }
  printf 'restrict,command="/usr/local/bin/pupitre nodo" %s\n' "$(cat $D/portal.pub)" >$D/authorized_keys
else
  echo "Aún no está la clave del portal: nadie puede entrar. Déjala en portal.pub y reinicia este contenedor."
fi
# Red, almacén y filtros de libvirt, como al arrancar un portal.
for i in $(seq 30); do
  PUPITRE_NODO_DATOS=$D pupitre nodo preparar && break
  [ "$i" = 30 ] && exit 1
  sleep 2
done
echo "Nodo en marcha."
[ -n "${PUPITRE_ESCUCHA:-}" ] || exec /usr/sbin/sshd -D -e -f /etc/ssh/nodo.conf -p "$PUERTO"
# La dirección puede cambiar (wifi) o no estar todavía al encender el equipo: se sigue sola.
rm -f /tmp/escucha
HIJO=
IP=
trap 'kill $HIJO 2>/dev/null; exit 0' TERM INT
while true; do
  AHORA=$PUPITRE_ESCUCHA
  [ "$AHORA" != auto ] || AHORA=$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  if [ "$AHORA" != "$IP" ] || { [ -n "$HIJO" ] && ! kill -0 "$HIJO" 2>/dev/null; }; then
    [ -z "$HIJO" ] || { kill "$HIJO" 2>/dev/null; wait "$HIJO" || true; }
    HIJO=
    IP=$AHORA
    rm -f /tmp/escucha
    if [ -n "$IP" ]; then
      echo "SSH en $IP, puerto $PUERTO."
      /usr/sbin/sshd -D -e -f /etc/ssh/nodo.conf -o "ListenAddress=$IP:$PUERTO" &
      HIJO=$!
      echo "$IP" >/tmp/escucha
    fi
  fi
  sleep 10 &
  wait $! || true
done
