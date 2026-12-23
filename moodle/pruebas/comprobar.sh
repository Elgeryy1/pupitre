#!/bin/bash
# Pasa a los plugins los comprobadores de Moodle: PHPUnit, codechecker y grunt (JavaScript, estilos y plantillas). No toca el aula que esté en marcha.
# Uso: comprobar.sh [todo | phpunit | phpcs | grunt]. Con grunt deja compilado amd/build en la carpeta del plugin.
set -euo pipefail
AQUI=$(cd "$(dirname "$0")/.." && pwd); QUE=${1:-todo}; N=pupitreaula-pruebas; IMG=$N:local
PLUG="/var/www/moodle/public/theme/pupitre /var/www/moodle/public/mod/assign/submission/pupitre"
docker build -q -t "$IMG" -f "$AQUI/pruebas/Dockerfile" "$AQUI/pruebas" >/dev/null
limpiar() { docker rm -fv "$N-web" "$N-datos" >/dev/null 2>&1 || true; docker network rm "$N" >/dev/null 2>&1 || true; }
limpiar; trap limpiar EXIT
docker network create "$N" >/dev/null
docker run -d --name "$N-datos" --network "$N" --network-alias datos --memory 384m --tmpfs /var/lib/postgresql/data -e POSTGRES_USER=moodle -e POSTGRES_DB=moodle -e POSTGRES_PASSWORD=pruebas \
  "$(sed -n 's/^ *image: \(postgres.*\)/\1/p' "$AQUI/compose.yml")" -c fsync=off -c max_connections=30 >/dev/null
docker run -d --name "$N-web" --network "$N" --memory 1100m -e AULA_BD_CLAVE=pruebas "$IMG" sleep infinity >/dev/null
for p in theme_pupitre:theme/pupitre assignsubmission_pupitre:mod/assign/submission/pupitre; do
  docker exec -u root "$N-web" rm -rf "/var/www/moodle/public/${p#*:}"
  docker cp -q "$AQUI/plugins/${p%%:*}" "$N-web:/var/www/moodle/public/${p#*:}"
  docker exec -u root "$N-web" chown -R www-data "/var/www/moodle/public/${p#*:}"
done
en() { docker exec "$N-web" "$@"; }
mal=0
if [[ $QUE = todo || $QUE = phpcs ]]; then
  echo "== codechecker"; en /herramientas/vendor/bin/phpcs --standard=moodle --extensions=php -s -p --ignore='*/amd/build/*' $PLUG || mal=1
fi
if [[ $QUE = todo || $QUE = grunt ]]; then
  echo "== grunt"
  for p in theme/pupitre mod/assign/submission/pupitre; do
    [ "$p" = theme/pupitre ] && t="stylelint" || t="amd stylelint"
    en sh -c "cd public/$p && npx grunt --max-lint-warnings=0 $t" || mal=1
  done
  docker cp -q "$N-web:/var/www/moodle/public/mod/assign/submission/pupitre/amd/build" "$AQUI/plugins/assignsubmission_pupitre/amd/"
fi
if [[ $QUE = todo || $QUE = phpunit ]]; then
  echo "== phpunit"; en php public/admin/tool/phpunit/cli/init.php >/tmp/$N.log 2>&1 || { tail -30 /tmp/$N.log; exit 1; }
  for s in theme_pupitre_testsuite assignsubmission_pupitre_testsuite; do en vendor/bin/phpunit --testsuite "$s" --display-deprecations --display-warnings --display-notices || mal=1; done
fi
exit $mal
