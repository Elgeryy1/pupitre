#!/bin/bash
# Comprueba que este servidor puede con Pupitre y dice cómo arreglar lo que falte.
#   bash contenedores/comprobar.sh        en el servidor, antes de arrancar
#   comprobar.sh preparar                 dentro del contenedor «preparar»: además deja las carpetas con su dueño
# Solo para probar los mensajes: PUPITRE_KVM_PRUEBA y PUPITRE_CPUINFO cambian dónde se mira.
set -uo pipefail
MODO=${1:-anfitrion}
FALLOS=0
mal() { echo "MAL: $1"; echo "     Arreglo: $2"; FALLOS=$((FALLOS + 1)); }
ojo() { echo "OJO: $1"; }
bien() { echo "bien: $1"; }

if [ "$MODO" = preparar ]; then
  DATOS=/datos; PUERTO=; KVM=${PUPITRE_KVM_PRUEBA:-/sys/class/misc/kvm}
else
  cd "$(dirname "$(readlink -f "$0")")/.." || exit 1
  # Solo las líneas CLAVE=valor: el .env no se ejecuta.
  leer() { sed -n "s/^$1=//p" "${PUPITRE_ENV:-.env}" 2>/dev/null | tail -1; }
  DATOS=${PUPITRE_DATOS:-$(leer PUPITRE_DATOS)}; DATOS=${DATOS:-./datos}
  PUERTO=${PUPITRE_PUERTO:-$(leer PUPITRE_PUERTO)}; PUERTO=${PUERTO:-443}
  KVM=${PUPITRE_KVM_PRUEBA:-/dev/kvm}
  docker compose version >/dev/null 2>&1 || mal "no está Docker Compose, o esta cuenta no puede usar Docker." \
    "instala docker-compose-plugin y añade la cuenta al grupo «docker»."
fi

CPU=${PUPITRE_CPUINFO:-/proc/cpuinfo}
if grep -qwE 'vmx|svm' "$CPU"; then bien "el procesador permite virtualización."
else mal "el procesador no ofrece virtualización." "actívala en la BIOS o UEFI (Intel VT-x o AMD-V). Si el servidor es una máquina virtual, activa la virtualización anidada."; fi
if [ -e "$KVM" ]; then bien "KVM disponible."
else mal "no existe /dev/kvm." "carga el módulo con «sudo modprobe kvm_intel» o «sudo modprobe kvm_amd». Si no carga, falta activar la virtualización en la BIOS o UEFI."; fi

MEM=$(($(awk '/^MemTotal/{print $2}' /proc/meminfo) / 1024))
if [ "$MEM" -lt 3500 ]; then mal "hay $MEM MiB de memoria y hacen falta 4 GB como poco." "amplía la memoria del servidor."
elif [ "$MEM" -lt 7500 ]; then ojo "con $MEM MiB de memoria solo caben uno o dos escritorios."
else bien "$MEM MiB de memoria."; fi

DONDE=$DATOS
while [ ! -d "$DONDE" ]; do DONDE=$(dirname "$DONDE"); done
LIBRE=$(($(df -Pk "$DONDE" | awk 'NR==2{print $4}') / 1048576))
if [ "$LIBRE" -lt "${PUPITRE_DISCO_MINIMO:-15}" ]; then mal "quedan $LIBRE GB libres en la carpeta de datos." "libera sitio o pon PUPITRE_DATOS en un disco mayor."
elif [ "$LIBRE" -lt 60 ]; then ojo "quedan $LIBRE GB libres: la plantilla ocupa unos 5 GB y cada escritorio crece con el uso."
else bien "$LIBRE GB libres para los datos."; fi

# SQLite se puede dañar en una carpeta de red. Se mira la carpeta de la base, que puede ser otro montaje.
for C in "$DONDE" "$DATOS/portal"; do
  [ -d "$C" ] || continue
  TIPO=$(stat -f -c %T "$C")
  case $TIPO in
    nfs|nfs4|cifs|smb2|smb|ceph|fuseblk|fuse|fuse.sshfs|9p|v9fs|afs|gfs2|ocfs2|lustre|glusterfs)
      mal "la carpeta $C está en un disco de red o remoto ($TIPO): la base de datos se puede dañar." \
        "pon PUPITRE_DATOS en un disco del propio servidor. Las copias de seguridad sí pueden ir después a un disco de red."
      break;;
  esac
done

if [ "$MODO" = anfitrion ]; then
  # Si ya es la entrada de Pupitre la que lo tiene, no es un fallo.
  if ss -ltnH "sport = :$PUERTO" 2>/dev/null | grep -q . && [ -z "$(docker compose ps -q --status running entrada 2>/dev/null)" ]; then
    mal "el puerto $PUERTO ya lo usa otro programa." "para ese programa o pon otro número en PUPITRE_PUERTO, en el archivo .env."
  else bien "el puerto $PUERTO está libre."; fi
fi

if [ "$FALLOS" -gt 0 ]; then
  echo "No se puede arrancar Pupitre: $FALLOS cosa(s) que arreglar."
  exit 1
fi
if [ "$MODO" = preparar ]; then
  # Borrar los contenedores no borra nada de esto. Cada parte solo escribe en lo suyo.
  poner() { mkdir -p "$1" && chown "$2" "$1" && chmod "$3" "$1"; }
  poner /datos/discos root:root 0755 && poner /datos/motor root:root 0755 || exit 1
  if [ -n "${PUPITRE_NODO:-}" ]; then
    # Un nodo no tiene portal: solo sus discos, lo de libvirt y sus claves.
    poner /datos/nodo nodo:pupitre 0700 || exit 1
    echo "Comprobaciones superadas."
    exit 0
  fi
  poner /datos/portal portal:pupitre 0700 && poner /datos/copias portal:pupitre 0700 \
    && poner /datos/certificados entrada:pupitre 0700 && poner /datos/construccion root:root 0755 || exit 1
  # El certificado del centro lo deja quien administra, casi siempre con otra cuenta.
  if [ -d /datos/certificados/centro ]; then chown -R entrada:pupitre /datos/certificados/centro; fi
fi
echo "Comprobaciones superadas."
