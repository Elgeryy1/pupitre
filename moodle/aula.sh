#!/bin/bash
# Pupitre Aula: Moodle oficial con el tema y la entrega de máquinas de Pupitre. Necesita Docker con compose.
# Uso: aula.sh levantar | demo | actualizar | copia | parar | quitar --borrar-datos | paquetes | orden ...
# Dirección: AULA_URL (http://127.0.0.1:8150 si no se dice) y, detrás de un servidor con HTTPS, AULA_PROXY=1. Escucha solo en 127.0.0.1, puerto AULA_PUERTO.
# Para una segunda instalación en el mismo equipo: AULA_PROYECTO, AULA_CONFIG, AULA_PUERTO, AULA_URL y DOBLE_PUERTO distintos.
# Las contraseñas se generan la primera vez en ~/.config/pupitre-aula/aula.env. Nunca van a Git.
set -euo pipefail
AQUI=$(cd "$(dirname "$0")" && pwd); GUARDA=${AULA_CONFIG:-$HOME/.config/pupitre-aula}; CLAVES=$GUARDA/aula.env
umask 077; mkdir -p "$GUARDA"
azar() { local x; x=$(od -An -N18 -tx1 /dev/urandom | tr -d ' \n'); printf '%s' "$x"; }
apunta() { [ -f "$CLAVES" ] && grep -q "^$1=" "$CLAVES" || printf "%s='%s'\n" "$1" "$2" >> "$CLAVES"; }
apunta AULA_BD_CLAVE "$(azar)"
apunta AULA_URL "${AULA_URL:-http://127.0.0.1:8150}"; apunta AULA_PUERTO "${AULA_PUERTO:-8150}"; apunta AULA_PROXY "${AULA_PROXY:-}"; apunta DOBLE_PUERTO "${DOBLE_PUERTO:-8147}"
# Moodle pide mayúscula, minúscula, cifra y signo.
apunta AULA_ADMIN_CLAVE "Aa1-$(azar)"; apunta AULA_CLAVE_DOCENTE "Aa1-$(azar)"; apunta AULA_CLAVE_ALUMNADO "Aa1-$(azar)"
apunta AULA_CONEXION "moodle-$(azar | cut -c1-12)"; apunta AULA_SECRETO "$(azar)$(azar)"
set -a; . "$CLAVES"; set +a
dc() { docker compose -p "${AULA_PROYECTO:-pupitremoodle}" -f "$AQUI/compose.yml" "$@"; }
php() { dc exec -T -e AULA_ADMIN_CLAVE -e AULA_CLAVE_DOCENTE -e AULA_CLAVE_ALUMNADO -e PUPITRE_URL -e PUPITRE_URL_PUBLICA -e AULA_CONEXION -e AULA_SECRETO web php "$@"; }
ADMIN=/var/www/moodle/admin/cli
construir() { dc build web; }

levantar() {
  construir
  dc stop cron 2>/dev/null || true
  dc up -d --wait datos web
  # La contraseña definitiva la pone configurar.php: en la orden de instalar se vería en la lista de procesos.
  if [ -z "$(dc exec -T datos psql -U moodle -d moodle -Atc "select to_regclass('mdl_config')")" ]; then
    php "$ADMIN/install_database.php" --agree-license --lang=en --adminuser=admin --adminpass="Aa1-$(azar)" --adminemail=admin@example.com --fullname="Pupitre Aula" --shortname="Pupitre Aula" >/dev/null
  fi
  php "$ADMIN/upgrade.php" --non-interactive >/dev/null
  php /opt/pupitre/configurar.php
  php "$ADMIN/build_theme_css.php" --themes=pupitre >/dev/null
  dc up -d cron
  echo "Listo: $AULA_URL (usuario admin). Las contraseñas están en $CLAVES"
}

copia() {
  local d; d="$GUARDA/copias/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$d"
  dc exec -T datos pg_dump -U moodle -Fc moodle > "$d/base.dump"
  dc exec -T web tar -C /var/moodledata --exclude=./cache --exclude=./localcache --exclude=./temp --exclude=./sessions -czf - . > "$d/archivos.tgz"
  echo "Copia en $d. Las máquinas entregadas no van dentro: están en Pupitre."
}

case "${1:-}" in
  levantar) levantar;;
  demo)
    dc --profile demo up -d doble
    export PUPITRE_URL=http://doble:8147 PUPITRE_URL_PUBLICA="http://127.0.0.1:${DOBLE_PUERTO:-8147}"
    levantar; php /opt/pupitre/demo.php
    echo "Personas de prueba: docente, alumno1, alumno2 y alumno3";;
  actualizar)
    php "$ADMIN/maintenance.php" --enable >/dev/null; copia
    levantar; php "$ADMIN/maintenance.php" --disable >/dev/null;;
  copia) copia;;
  parar) dc --profile demo stop;;
  quitar)
    [ "${2:-}" = --borrar-datos ] || { echo "Borra el aula entera: cursos, notas y personas. Si es lo que quieres, añade --borrar-datos"; exit 1; }
    dc --profile demo down --volumes;;
  paquetes)
    mkdir -p "$AQUI/paquetes"
    for p in theme_pupitre assignsubmission_pupitre; do
      git -C "$AQUI/plugins/$p" archive --format=zip --prefix=pupitre/ -o "$AQUI/paquetes/$p.zip" HEAD .
    done; ls -l "$AQUI/paquetes";;
  orden) shift; php "$@";;
  *) sed -n '2,6p' "$0"; exit 1;;
esac
