#!/bin/bash
# El principal y uno o dos nodos en contenedores, todo en esta máquina. Se ejecuta EN la máquina, como root.
# Se puede repetir si se corta. docs/probar-nodos-docker.md
#   sudo bash contenedores/nodos.sh montar [--un-nodo]
#   sudo nodos estado | tirar N | cortar N | volver N | borrar
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
RED=pupitre_nodos
SUBRED=10.213.79.0/24
[ "$(id -u)" = 0 ] || { echo "Ejecútalo con sudo."; exit 1; }
decir() { printf '\n== %s\n' "$*"; }
morir() { echo "MAL: $*" >&2; exit 1; }
cuantos() { cat nodos/cuantos 2>/dev/null || echo 2; }
principal() { docker compose "$@"; }
# El nodo N es un proyecto aparte: su motor, sus discos, sus claves y su red de escritorios.
nodo() { local n=$1; shift; docker compose -p "pupitre-nodo$n" --env-file "nodos/nodo$n.env" -f compose.nodo.yaml "$@"; }
numero() { [[ ${1:-} =~ ^[12]$ ]] && [ -f "nodos/nodo$1.env" ] || morir "di qué nodo: 1 o 2."; }

comprobar() {
  decir "Comprobando la máquina"
  [ -e /dev/kvm ] || modprobe kvm_intel 2>/dev/null || modprobe kvm_amd 2>/dev/null || true
  [ -e /dev/kvm ] || morir "no hay /dev/kvm. La máquina virtual necesita el procesador en «host-passthrough» (virtualización anidada)."
  [ "$(stat -f -c %T /sys/fs/cgroup)" = cgroup2fs ] || morir "hace falta cgroup v2."
  local mem libre minimo=7500
  [ "$1" = 2 ] || minimo=5500
  mem=$(($(awk '/^MemTotal/{print $2}' /proc/meminfo) / 1024))
  [ "$mem" -ge "$minimo" ] || morir "hay $mem MiB de memoria y hacen falta $minimo."
  libre=$(($(df -Pk . | awk 'NR==2{print $4}') / 1048576))
  [ -f nodos/cuantos ] || [ "$libre" -ge 40 ] || morir "quedan $libre GB libres y hacen falta 40."
  [ "$(nproc)" -ge 4 ] || morir "hacen falta 4 procesadores como poco."
  echo "bien: KVM, cgroup v2, $mem MiB, $libre GB libres y $(nproc) procesadores."
  if ! docker compose version >/dev/null 2>&1; then
    decir "Instalando Docker desde los paquetes de Ubuntu"
    export DEBIAN_FRONTEND=noninteractive
    apt-get -o DPkg::Lock::Timeout=600 update -q
    apt-get -o DPkg::Lock::Timeout=600 install -y -q docker.io docker-compose-v2 docker-buildx
  fi
  command -v python3 >/dev/null || apt-get -o DPkg::Lock::Timeout=600 install -y -q python3
  systemctl enable --now docker >/dev/null 2>&1 || true
  local v; v=$(docker version -f '{{.Server.Version}}')
  [ "${v%%.*}" -ge 28 ] || morir "Docker $v es viejo: hace falta el 28 o posterior."
  echo "bien: Docker $v."
}

montar() {
  local n=2 i
  case ${1:-} in --un-nodo) n=1;; "") ;; *) morir "no conozco «$1».";; esac
  comprobar "$n"
  [ "$n" -ge "$(cuantos)" ] || [ ! -f nodos/cuantos ] || morir "ya hay dos nodos montados. Borra primero («sudo nodos borrar»)."
  mkdir -p nodos && echo "$n" >nodos/cuantos
  ln -sfn "$PWD/contenedores/nodos.sh" /usr/local/bin/nodos
  if [ ! -f .env ]; then
    cp .env.ejemplo .env
    local ip; ip=$(ip -4 route get 192.0.2.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')
    sed -i "s/^PUPITRE_NOMBRES=.*/PUPITRE_NOMBRES=${ip:+$ip,}$(hostname),localhost,127.0.0.1/; s/^PUPITRE_RAM_MAX=.*/PUPITRE_RAM_MAX=2048/" .env
    { echo "COMPOSE_FILE=compose.yaml:compose.con-nodos.yaml"; echo "PUPITRE_HILOS=$(nproc)"; } >>.env
  fi
  docker network inspect "$RED" >/dev/null 2>&1 || docker network create --internal --subnet "$SUBRED" "$RED" >/dev/null
  for i in $(seq "$n"); do
    [ -f "nodos/nodo$i.env" ] || printf '%s\n' "PUPITRE_DATOS=./nodos/nodo$i" "PUPITRE_NOMBRE_NODO=nodo$i" \
      "PUPITRE_SUBRED_MAQUINAS=10.213.$((80 + i)).0/24" "PUPITRE_HILOS=$(nproc)" >"nodos/nodo$i.env"
  done
  bash contenedores/comprobar.sh

  decir "Construyendo (la primera vez, unos minutos)"
  principal build
  nodo 1 build nodo
  decir "Arrancando el principal"
  principal up -d --wait --wait-timeout 600
  for i in $(seq "$n"); do
    decir "Arrancando el nodo $i"
    nodo "$i" up -d --wait --wait-timeout 600
  done

  decir "Cuenta de administración y alta de los nodos"
  python3 contenedores/nodos_api.py "$n"

  if [ ! -f nodos/plantilla-puesta ]; then
    decir "Preparando la plantilla Debian (descarga e instala: unos diez minutos)"
    if [ -f datos/construccion/construir/debian13-xfce.qcow2 ]; then
      principal exec -T portal pupitre instalar plantilla /construccion/construir/debian13-xfce.qcow2
      principal restart --no-deps portal
    else
      bash contenedores/plantilla.sh
    fi
    principal up -d --wait --wait-timeout 300
    touch nodos/plantilla-puesta
  fi

  local nombre puerto
  nombre=$(sed -n 's/^PUPITRE_NOMBRES=//p' .env | tail -1 | cut -d, -f1)
  puerto=$(sed -n 's/^PUPITRE_PUERTO=//p' .env | tail -1); puerto=${puerto:-443}
  decir "Listo"
  echo "Entra en https://$nombre$([ "$puerto" = 443 ] || echo ":$puerto")  con la cuenta «admin» (o la que hayas puesto)."
  echo "El navegador avisará del certificado: es propio de esta instalación."
  echo "En la máquina: sudo nodos estado | tirar 1 | cortar 1 | volver 1 | borrar"
}

estado() {
  local i
  docker ps --filter name=pupitre --format '{{.Names}}: {{.Status}}' | sort
  decir "libvirt del principal"
  principal exec -T motor virsh -c qemu:///system list --all || true
  for i in $(seq "$(cuantos)"); do
    decir "libvirt del nodo $i"
    nodo "$i" exec -T motor virsh -c qemu:///system list --all || true
  done
}

borrar() {
  local i r
  echo "Se borra TODO lo de Pupitre en esta máquina: cuentas, escritorios y sus discos, plantillas, copias y claves."
  read -rp "Escribe «borrar» para seguir: " r </dev/tty
  [ "$r" = borrar ] || morir "no se ha borrado nada."
  for i in $(seq "$(cuantos)"); do [ ! -f "nodos/nodo$i.env" ] || nodo "$i" down -v; done
  principal down -v
  docker network rm "$RED" >/dev/null 2>&1 || true
  rm -rf nodos datos .env /usr/local/bin/nodos
  echo "Borrado. Las imágenes de Docker siguen: «docker image prune -a» las quita."
}

case ${1:-} in
  montar) shift; montar "$@";;
  estado) estado;;
  tirar) numero "${2:-}"; nodo "$2" kill; echo "Nodo $2 apagado a la fuerza (motor, QEMU y SSH). «sudo nodos volver $2» lo enciende.";;
  cortar) numero "${2:-}"; docker network disconnect "$RED" "pupitre-nodo$2-nodo-1"
    echo "Nodo $2 sin red hacia el principal; sus escritorios siguen encendidos. «sudo nodos volver $2».";;
  volver) numero "${2:-}"
    docker network inspect -f '{{range .Containers}}{{.Name}} {{end}}' "$RED" | grep -qw "pupitre-nodo$2-nodo-1" \
      || docker network connect --alias "nodo$2" "$RED" "pupitre-nodo$2-nodo-1" 2>/dev/null || true
    nodo "$2" up -d --wait --wait-timeout 300; echo "Nodo $2 en marcha.";;
  borrar) borrar;;
  *) sed -n '2,6p' "$0"; exit 1;;
esac
