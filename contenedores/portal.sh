#!/bin/bash
if [ "${1:-}" = salud ]; then
  # Sin red propia el motor se ha reiniciado o ha caído: el portal ya no llega a las máquinas.
  grep -q eth0 /proc/net/dev || { echo "El portal ha perdido la red del motor."; exit 1; }
  C=$(curl -s -m 4 -o /dev/null -w '%{http_code}' --unix-socket "$PUPITRE_ENCHUFE" http://pupitre/api/yo)
  case $C in 200|401) exit 0;; *) echo "El portal no contesta (código $C)."; exit 1;; esac
fi
# Como la instalación normal: el 55 % de la memoria para escritorios, salvo que .env diga otra cosa.
[ -n "${VDI_RAM_MAX:-}" ] || VDI_RAM_MAX=$(($(awk '/^MemTotal/{print $2}' /proc/meminfo) / 1024 * 55 / 100 / 1024 * 1024))
export VDI_RAM_MAX
rm -f "$PUPITRE_ENCHUFE"
exec /usr/local/lib/pupitre/pupitre
