PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL; umask 022; cd /
M='Guardia de Pupitre: Ciclos Pedaleo'
MARCA=/var/lib/pupitre-guardia/pedaleo
marca() { grep -qsxF "$M" "$MARCA"; }
turno() { exec 9</etc/systemd/system; flock -w 20 9 || exit 75; }
quitar() {
  systemctl disable --now pedaleo-citas pedaleo-avisos
  rm -f /etc/systemd/system/pedaleo-citas.service /etc/systemd/system/pedaleo-avisos.service /etc/pedaleo.conf /usr/local/bin/pedaleo-avisos
  rm -rf --one-file-system /srv/pedaleo
  systemctl daemon-reload; systemctl reset-failed pedaleo-citas pedaleo-avisos
  rm -f "$MARCA"; rmdir /var/lib/pupitre-guardia
} >/dev/null 2>&1
