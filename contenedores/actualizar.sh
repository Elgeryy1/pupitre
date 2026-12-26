#!/bin/bash
# Pone una versión nueva sin apagar escritorios, y vuelve a la de antes si algo no va.
#   bash contenedores/actualizar.sh                    construye lo que haya en esta carpeta y lo pone
#   bash contenedores/actualizar.sh volver             vuelve a la versión de antes, con lo de ahora
#   bash contenedores/actualizar.sh volver --datos-de-antes    ... con los datos del día en que se actualizó
#   bash contenedores/actualizar.sh deshacer           deshace la vuelta
# Con --si no pregunta. Si algo se corta a medias, repite la misma orden.
# El motor no se toca: para cambiarlo, «docker compose up -d motor», y eso SÍ apaga los escritorios.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
PARTES="red portal entrada"
# Lo que había antes de una actualización a medias: repetirla no lo pisa.
MARCA=.actualizando
# La etiqueta con la que se construyen (PUPITRE_VERSION; «local» si no se ha cambiado).
IMAGENES=$(docker compose config --images | grep -E '/(red|portal|entrada):' | sort -u)

# La orden «pupitre volver» de la versión nueva, que es la que la conoce, sobre los datos de verdad.
volver_() { PUPITRE_VERSION=nueva docker compose run --rm --no-deps -T portal pupitre volver "$@"; }
etiquetar() { for i in $IMAGENES; do docker tag "${i%:*}:$1" "$i"; done; }
levantar() { docker compose up -d --wait --wait-timeout 180 --no-deps --no-build --force-recreate $PARTES; }
hay() { for i in $IMAGENES; do docker image inspect "${i%:*}:$1" >/dev/null 2>&1 || return 1; done; }
seguro() {
  [ -n "$SI" ] && return 0
  read -rp "$1 Escribe «si» para seguir: " R || R=
  [ "$R" = si ] || [ "$R" = sí ] || { echo "No se ha cambiado nada."; exit 1; }
}

ORDEN=; SI=; DATOS=
for a in "$@"; do
  case $a in
    volver|deshacer) ORDEN=$a;;
    --si) SI=1;;
    --datos-de-antes) DATOS=$a;;
    *) sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 1;;
  esac
done

if [ "$ORDEN" = volver ]; then
  hay anterior && hay nueva || { echo "No hay una versión de antes guardada. No se ha cambiado nada."; exit 1; }
  # La base solo se puede leer con el portal parado. Con --si no hace falta mirar aparte: «volver» lo dice igual.
  if [ -z "$SI" ]; then
    docker compose stop portal
    MAL=; volver_ mirar $DATOS || MAL=1
    docker compose start portal
    [ -z "$MAL" ] || exit 1
  fi
  seguro "¿Volver a la versión de antes? La web se corta un momento."
  docker compose stop portal
  volver_ volver --si $DATOS || { docker compose start portal; exit 1; }
  etiquetar anterior
  if ! levantar; then
    echo "La versión de antes no arranca. Se deja la de ahora."
    docker compose stop portal
    volver_ deshacer --si
    etiquetar nueva
    levantar || true
    exit 1
  fi
  echo "Puesta la versión de antes. Para volver a la nueva: bash contenedores/actualizar.sh"
  exit 0
fi
if [ "$ORDEN" = deshacer ]; then
  hay nueva || { echo "No hay nada que deshacer."; exit 1; }
  seguro "Se deja todo como estaba justo antes de volver; lo hecho desde entonces se pierde."
  docker compose stop portal
  volver_ deshacer --si || { docker compose start portal; exit 1; }
  etiquetar nueva
  levantar
  echo "Puesta otra vez la versión nueva."
  exit 0
fi

# Actualizar. Construir no cambia nada de lo que está en marcha, pero sí las etiquetas, y Docker puede olvidar la imagen
# que se queda sin ninguna: antes se le pone otra a la de cada contenedor.
if [ ! -f "$MARCA" ]; then
  for i in $IMAGENES; do
    parte=${i##*/}; parte=${parte%:*}
    c=$(docker compose ps -aq "$parte")
    [ -n "$c" ] || continue
    docker tag "$(docker inspect -f '{{.Image}}' "$c")" "${i%:*}:puesta" 2>/dev/null || {
      echo "La imagen en marcha de «$parte» ya no está (¿se ha construido a mano?). No se ha cambiado nada."
      echo "Ponla con «docker compose up -d $PARTES» y vuelve a ejecutar esto."
      exit 1
    }
  done
fi
docker compose build $PARTES
if [ ! -f "$MARCA" ]; then
  : >"$MARCA.nuevo"
  CAMBIA=
  for i in $IMAGENES; do
    parte=${i##*/}; parte=${parte%:*}
    c=$(docker compose ps -aq "$parte")
    [ -n "$c" ] || continue
    puesta=$(docker image inspect -f '{{.Id}}' "${i%:*}:puesta")
    echo "$i $puesta" >>"$MARCA.nuevo"
    [ "$puesta" = "$(docker image inspect -f '{{.Id}}' "$i")" ] || CAMBIA=1
  done
  if [ -n "$CAMBIA" ]; then mv "$MARCA.nuevo" "$MARCA"; else rm -f "$MARCA.nuevo"; fi
fi
if [ ! -f "$MARCA" ]; then
  docker compose up -d --no-deps $PARTES
  echo "Ya está puesta. No se ha cambiado nada."
  exit 0
fi
while read -r i _; do docker tag "${i%:*}:puesta" "${i%:*}:anterior"; done <"$MARCA"
for i in $IMAGENES; do docker tag "$i" "${i%:*}:nueva"; done
# Con el portal parado la base está quieta. La web no responde desde aquí hasta el final.
docker compose stop portal
volver_ guardar || {
  # Sin copia no se cambia nada: vuelve lo de antes.
  etiquetar anterior
  docker compose start portal
  rm -f "$MARCA"
  echo "No se ha podido guardar la base. No se ha cambiado nada; mira si queda sitio."
  exit 1
}
if ! levantar; then
  echo "La versión nueva no arranca. Se vuelve a la de antes, con los datos de hace un momento."
  docker compose stop portal
  volver_ volver --si --datos-de-antes || echo "La base se deja como está."
  etiquetar anterior
  levantar
  rm -f "$MARCA"
  exit 1
fi
rm -f "$MARCA"
docker compose ps
echo "Hecho. Si algo no te convence: bash contenedores/actualizar.sh volver"
