gestor || exit 5
poner dhcp || exit 1
aplicar
if grep -qs '^# Solución de la práctica de red' /etc/systemd/system/miweb.service; then
  systemctl disable --now miweb >/dev/null 2>&1
  rm -f /etc/systemd/system/miweb.service /srv/web/index.html; rmdir /srv/web 2>/dev/null; systemctl daemon-reload
fi
exit 0
