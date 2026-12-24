#!/bin/bash
# Arranca el portal que se prueba. Uso: portal.sh [python]. Con VDI_PRUEBA_PORTAL=…/rust/target/debug/pupitre es el de Rust, con libvirt.
# Tiene que ser de depuración: el de verdad guarda la base en exclusiva y estas pruebas la miran y la cambian desde fuera.
AQUI=$(cd "$(dirname "$0")/.." && pwd); cd "$AQUI" || exit 1
[ -n "${VDI_PRUEBA_PORTAL:-}" ] || PYTHONDONTWRITEBYTECODE=1 exec "${1:-$HOME/vdi/venv/bin/python}" -m vdi
export PUPITRE_MODO=solo PUPITRE_LIBVIRT=qemu:///system PUPITRE_WEB="${PUPITRE_WEB:-$AQUI/web}" VDI_PRUEBA_COMPARTIDA=1
exec "$VDI_PRUEBA_PORTAL"
