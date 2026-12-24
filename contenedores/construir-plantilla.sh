#!/bin/bash
# Descarga la imagen de Debian, comprueba su resumen y construye con ella la plantilla de clase (plantilla/construir.sh).
# Necesita internet. Tarda unos minutos y deja la plantilla en /construccion/construir/.
set -euo pipefail
export VDI_DIR=/construccion HOME=/tmp
U=https://cloud.debian.org/images/cloud/trixie/latest
mkdir -p "$VDI_DIR/descargas" && cd "$VDI_DIR/descargas"
# El nodo de KVM es el del contenedor.
chmod 666 /dev/kvm 2>/dev/null || true
curl -fsSL -o SHA512SUMS "$U/SHA512SUMS"
if ! grep " debian-13-generic-amd64.qcow2$" SHA512SUMS | sha512sum -c --quiet - 2>/dev/null; then
  echo "Descargando la imagen de Debian 13."
  curl -fSL --retry 3 -o debian-13-generic-amd64.qcow2 "$U/debian-13-generic-amd64.qcow2"
fi
exec bash /usr/local/share/pupitre/plantilla/construir.sh
