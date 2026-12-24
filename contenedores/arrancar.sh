#!/bin/bash
# Comprueba el servidor, construye si hace falta, arranca y dice por dónde se entra.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
[ -f .env ] || {
  cp .env.ejemplo .env
  IP=$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  sed -i "s/^PUPITRE_NOMBRES=.*/PUPITRE_NOMBRES=$(hostname),${IP:+$IP,}localhost,127.0.0.1/" .env
  echo "Se ha creado .env con el nombre y la dirección de este servidor."
}
bash contenedores/comprobar.sh
docker compose up -d --build
P=$(sed -n 's/^PUPITRE_PUERTO=//p' .env | tail -1); P=${P:-443}
N=$(sed -n 's/^PUPITRE_NOMBRES=//p' .env | tail -1 | cut -d, -f1)
echo
echo "Pupitre está en https://${N:-localhost}$([ "$P" = 443 ] || echo ":$P")"
if docker compose exec -T portal test -f /datos/portal/codigo-instalacion; then
  echo "Para crear la cuenta de administración hace falta el código de instalación. Se lee con:"
  echo "  docker compose exec portal cat /datos/portal/codigo-instalacion"
fi
