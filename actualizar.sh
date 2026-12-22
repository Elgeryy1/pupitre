#!/bin/bash
# Pone una versión nueva de Pupitre y vuelve sola a la anterior si algo no va. Los escritorios no se apagan.
#   bash actualizar.sh <carpeta o archivo de la versión nueva>     (sin nada: la carpeta donde está este guion)
#   bash actualizar.sh --volver     vuelve a la versión guardada más reciente
#   bash actualizar.sh --lista      versión instalada y guardadas
# Más: bash actualizar.sh --ayuda
exec /usr/bin/python3 -I "$(dirname "$(readlink -f "$0")")/vdi/actualizar.py" "$@"
