#!/bin/bash
# Se ejecuta desde el repositorio con el entorno de Python del portal activado.
set -eu
cd "$(dirname "$0")/.."
export VDI_ESCUCHA=127.0.0.1 VDI_PROXY=127.0.0.1/32 VDI_PUERTO="${PUPITRE_PUERTO_PYTHON:-8089}"
export PYTHONDONTWRITEBYTECODE=1
if [[ -n "${VDI_CERT:-}${VDI_CLAVE_CERT:-}" || "${VDI_TLS:-}" == propio ]]; then
    echo "La conexión interna con Python necesita HTTP local. Revisa la configuración de TLS." >&2
    exit 1
fi
if [[ -n "${PUPITRE_CONSOLAS:-}" ]]; then
    exec python3 rust/arranque.py "$PUPITRE_CONSOLAS"
fi
exec python3 -m vdi
