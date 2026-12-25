#!/bin/bash
# Desde tu PC: copia esta rama a la máquina virtual y monta en ella el principal y los nodos.
#   bash contenedores/montar-nodos.sh usuario@dirección [--un-nodo]
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
[[ ${1:-} =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9._:-]+$ ]] || { echo "Uso: bash contenedores/montar-nodos.sh usuario@dirección [--un-nodo]"; exit 1; }
DONDE=$1
OPCION=${2:-}
[ -z "$OPCION" ] || [ "$OPCION" = --un-nodo ] || { echo "No conozco «$OPCION»."; exit 1; }
# Una sola conexión: la contraseña de la máquina, si la tiene, se pide una vez.
SOCK=$(mktemp -d)
trap 'ssh -o ControlPath="$SOCK/s" -O exit "$DONDE" 2>/dev/null; rm -rf "$SOCK"' EXIT
OP=(-o ControlMaster=auto -o ControlPath="$SOCK/s" -o ControlPersist=600)
echo "Copiando el código a $DONDE:pupitre"
git archive --format=tar HEAD | ssh "${OP[@]}" "$DONDE" 'mkdir -p pupitre && tar -xf - -C pupitre'
# shellcheck disable=SC2029
ssh "${OP[@]}" -t "$DONDE" "sudo bash pupitre/contenedores/nodos.sh montar $OPCION"
