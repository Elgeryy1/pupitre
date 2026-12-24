#!/bin/bash
# Pone una versión nueva sin apagar escritorios: copia la base, guarda las imágenes de antes y cambia portal, red y entrada.
#   bash contenedores/actualizar.sh           construye lo que haya en esta carpeta y lo pone
#   bash contenedores/actualizar.sh volver    vuelve a las imágenes de antes
# El motor no se toca: para cambiarlo, «docker compose up -d motor», y eso SÍ apaga los escritorios.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
PARTES="red portal entrada"
# La etiqueta con la que se construyen (PUPITRE_VERSION; «local» si no se ha cambiado).
IMAGENES=$(docker compose config --images | grep -E '/(red|portal|entrada):' | sort -u)

if [ "${1:-}" = volver ]; then
  for i in $IMAGENES; do docker tag "${i%:*}:anterior" "$i"; done
  docker compose up -d --no-deps --no-build --force-recreate $PARTES
  echo "Puestas las imágenes de antes. Si el portal dice que la base es de una versión más nueva, para el portal"
  echo "y recupera la copia «antes-de-actualizar.tgz» (ver docs/docker.md)."
  exit 0
fi
for i in $IMAGENES; do docker tag "$i" "${i%:*}:anterior"; done
docker compose build $PARTES
# Con el portal parado la base está quieta: la copia es entera. La web no responde desde aquí hasta el final.
docker compose stop portal
docker compose run --rm --no-deps -T portal tar -C /datos -czf /datos/copias/antes-de-actualizar.tgz portal || {
  # Sin copia no se cambia nada: vuelven las imágenes de antes y el portal se queda como estaba.
  for i in $IMAGENES; do docker tag "${i%:*}:anterior" "$i"; done
  docker compose start portal
  echo "No se ha podido copiar la base. No se ha cambiado nada; mira si queda sitio en la carpeta de copias."
  exit 1
}
echo "Base copiada en la carpeta de copias: antes-de-actualizar.tgz"
docker compose up -d --no-deps $PARTES
docker compose ps
