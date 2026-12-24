# Reto de ejemplo: permisos peligrosos y un servicio mal configurado. $1 es el código de esta persona.
set -eu
raiz="${RETO_RAIZ:-}"
b="$raiz/srv/reto"
mkdir -p "$b/datos" "$raiz/etc/reto" "$raiz/var/lib/reto" "$raiz/usr/local/bin"
chmod 700 "$raiz/var/lib/reto"
printf '%s\n' "$1" >"$raiz/var/lib/reto/codigo"
chmod 600 "$raiz/var/lib/reto/codigo"
printf 'nombre;nota\nAlumno Inventado 1;7\nAlumna Inventada 2;9\n' >"$b/datos/notas.csv"
printf '#!/bin/sh\n# La ejecuta root cada noche.\ncp "%s/datos/notas.csv" "%s/datos/notas.copia"\n' "$b" "$b" >"$b/copia.sh"
printf 'escucha = 0.0.0.0\nclave = admin\ndepurar = si\n' >"$raiz/etc/reto/servicio.conf"
chmod 777 "$b/datos" "$b/copia.sh"
chmod 666 "$b/datos/notas.csv" "$raiz/etc/reto/servicio.conf"
{
  printf '#!/bin/sh\nraiz=%s\n' "'$raiz'"
  cat <<'REVISAR'
# Dice cuántas cosas quedan por arreglar. Con ninguna, da el código.
[ -r "$raiz/var/lib/reto/codigo" ] || { echo "Ejecútalo con sudo."; exit 1; }
b="$raiz/srv/reto"
conf="$raiz/etc/reto/servicio.conf"
mal=0
ultimo() { m=$(stat -c %a "$1" 2>/dev/null) || m=7; printf %s "${m#"${m%?}"}"; }
grupo() { m=$(stat -c %a "$1" 2>/dev/null) || m=77; m=${m%?}; printf %s "${m#"${m%?}"}"; }
escribe() { case "$1" in 2|3|6|7) return 0 ;; esac; return 1; }
vale() { grep -Eq "^[[:space:]]*$1[[:space:]]*=[[:space:]]*$2[[:space:]]*\$" "$conf" 2>/dev/null; }
[ -d "$b/datos" ] && ! escribe "$(ultimo "$b/datos")" || mal=$((mal + 1))
[ -f "$b/datos/notas.csv" ] && [ "$(ultimo "$b/datos/notas.csv")" = 0 ] || mal=$((mal + 1))
[ -f "$b/copia.sh" ] && ! escribe "$(ultimo "$b/copia.sh")" && ! escribe "$(grupo "$b/copia.sh")" || mal=$((mal + 1))
[ -f "$conf" ] && [ "$(ultimo "$conf")" = 0 ] || mal=$((mal + 1))
vale escucha '127\.0\.0\.1' || mal=$((mal + 1))
vale clave '[^[:space:]]{12,}' || mal=$((mal + 1))
vale depurar no || mal=$((mal + 1))
if [ "$mal" = 0 ]; then echo "Todo en orden. Tu código:"; cat "$raiz/var/lib/reto/codigo"; else echo "Quedan $mal cosas por arreglar."; exit 1; fi
REVISAR
} >"$raiz/usr/local/bin/revisar-reto"
chmod 755 "$raiz/usr/local/bin/revisar-reto"
