PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL; umask 022; cd /
M='Guardia de Pupitre: Hornos La Miga'
MARCA=/var/lib/pupitre-guardia/miga
marca() { grep -qsxF "$M" "$MARCA"; }
turno() { exec 9</etc/systemd/system; flock -w 20 9 || exit 75; }
quitar() {
  systemctl disable --now miga-tienda miga-pedidos
  rm -f /etc/systemd/system/miga-tienda.service /etc/systemd/system/miga-pedidos.service
  rm -rf --one-file-system /srv/miga
  systemctl daemon-reload; systemctl reset-failed miga-tienda miga-pedidos
  rm -f "$MARCA"; rmdir /var/lib/pupitre-guardia
} >/dev/null 2>&1
