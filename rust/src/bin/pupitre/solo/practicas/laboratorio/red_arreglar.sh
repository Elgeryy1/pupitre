# La solución. Solo para la copia con la que se valida: nunca en la máquina que se reparte.
TEXTO='Mi primera web'
gestor || exit 5
poner dhcp || exit 1
aplicar || exit 6
esperar ' dynamic ' || { echo "No ha llegado ninguna dirección por DHCP. La copia tiene que estar en la red con internet."; exit 6; }
command -v python3 >/dev/null 2>&1 || { echo "Falta python3."; exit 4; }
mkdir -p /srv/web || exit 1
printf '<!doctype html><meta charset="utf-8"><h1>%s</h1>\n' "$TEXTO" >/srv/web/index.html
printf '# Solución de la práctica de red.\n[Unit]\nDescription=Mi web\n[Service]\nExecStart=/usr/bin/python3 -m http.server 80 --directory /srv/web\n[Install]\nWantedBy=multi-user.target\n' >/etc/systemd/system/miweb.service
systemctl daemon-reload && systemctl enable --now miweb >/dev/null 2>&1 || exit 1
n=0; until ss -Hltn 'sport = :80' | grep -q .; do n=$((n + 1)); [ "$n" -lt 40 ] || exit 6; sleep .5; done
