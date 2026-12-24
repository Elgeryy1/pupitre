#!/bin/bash
# La primera plantilla: se construye en un contenedor aparte y el portal la sube al motor.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
docker compose --profile herramientas run --rm plantilla
docker compose exec -T portal pupitre instalar plantilla /construccion/construir/debian13-xfce.qcow2
# El portal la apunta al arrancar. Los escritorios encendidos no se enteran.
docker compose restart --no-deps portal
echo "Plantilla lista: «Debian 13 de clase»."
