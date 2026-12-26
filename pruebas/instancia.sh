#!/bin/bash
# Instancia de pruebas aislada en 127.0.0.1, con prefijo, filtro y datos propios.
# Uso: instancia.sh nueva|quitar [nombre] [puerto]. RAM=megas máximos. PAPELERA=no para que eliminar sea inmediato. VDI_PRUEBA_PORTAL=programa de Rust (ver portal.sh). Se ejecuta desde la copia del portal que se quiera probar.
set -uo pipefail
N=${2:-prueba}; P=${3:-8089}; X=vdi$N; AQUI=$(cd "$(dirname "$0")/.." && pwd)
[[ $N =~ ^[a-z]{3,12}$ ]] || { echo "nombre no válido"; exit 1; }
export LIBVIRT_DEFAULT_URI=qemu:///system
systemctl --user stop "vdi-$N" 2>/dev/null
for d in $(virsh list --name | grep "^$X-"); do virsh destroy "$d" >/dev/null; done
for v in $(virsh vol-list vdi | awk -v x="^$X-" '$1 ~ x{print $1}'); do virsh vol-delete --pool vdi "$v" >/dev/null; done
for f in $(virsh nwfilter-list | awk -v x="^$X-alumno(-[0-9a-f]+)?\$" '$2 ~ x{print $2}'); do virsh nwfilter-undefine "$f" >/dev/null 2>&1; done
# El TPM de cada escritorio lo guarda libvirt aparte, por UUID: se olvidan solo los que apuntó esta instancia.
(cd "$AQUI" && PYTHONDONTWRITEBYTECODE=1 "${VENV:-$HOME/vdi/venv}/bin/python" -m vdi.hardware "$X" "$HOME/vdi/instancias/$N/portal.db")
rm -rf "$HOME/vdi/instancias/$N" "$HOME/vdi/instancias/$N-copias"
[ "${1:-}" = nueva ] || exit 0
mkdir -p "$HOME/vdi/instancias"
extra=(); while IFS= read -r l; do extra+=(-E "$l"); done < <(env | grep '^VDI_')
systemd-run --user --quiet --unit="vdi-$N" --collect -p WorkingDirectory="$AQUI" -p NoNewPrivileges=yes -E PYTHONDONTWRITEBYTECODE=1 -E VDI_DATOS="$HOME/vdi/instancias/$N" -E VDI_PREFIJO="$X" \
  -E VDI_FILTRO="$X-alumno" -E VDI_PUERTO="$P" -E VDI_RAM_MAX="${RAM:-4096}" "${extra[@]}" bash "$AQUI/pruebas/portal.sh" "${VENV:-$HOME/vdi/venv}/bin/python"
# Con el disco del equipo ocupado, crear la base nueva puede tardar minutos.
for _ in $(seq 720); do { curl -sf "http://127.0.0.1:$P/api/yo" || curl -skf "https://127.0.0.1:$P/api/yo"; } >/dev/null && {
  [ "${PAPELERA:-}" = no ] && python3 -c "import sqlite3,sys; d=sqlite3.connect(sys.argv[1]); d.execute(\"INSERT OR REPLACE INTO ajustes VALUES('papelera','{\\\"horas\\\": 0}')\"); d.commit()" "$HOME/vdi/instancias/$N/portal.db"
  exit 0; }; sleep .25; done
journalctl --user -u "vdi-$N" -n 30 --no-pager; exit 1
