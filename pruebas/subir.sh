#!/bin/bash
# Desde Windows: copia esta carpeta al servidor en ~/vdi/agentes/<nombre>/portal, sin tocar el portal en uso. Uso: SERVIDOR=<nombre de ssh> subir.sh <nombre>
set -euo pipefail
N=$1; [[ $N =~ ^[a-z]{3,12}$ ]]; cd "$(dirname "$0")/.."
tar --exclude=.git --exclude=__pycache__ --exclude=web/novnc -cf - . | ssh "${SERVIDOR:?di a qué servidor}" "set -e; D=~/vdi/agentes/$N/portal; rm -rf \$D; mkdir -p \$D; tar -xf - -C \$D; cp -r ~/vdi/portal/web/novnc \$D/web/novnc; [ -d \$D/web/ironrdp ] || cp -r ~/vdi/portal/web/ironrdp \$D/web/ 2>/dev/null || true; chmod +x \$D/*.sh \$D/pruebas/*.sh"
