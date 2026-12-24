turno
for x in systemctl python3 flock; do command -v $x >/dev/null || exit 4; done; [ -d /run/systemd/system ] || exit 4
if marca; then quitar; fi
for x in /srv/pedaleo /etc/pedaleo.conf /usr/local/bin/pedaleo-avisos /etc/systemd/system/pedaleo-citas.service /etc/systemd/system/pedaleo-avisos.service; do [ ! -e "$x" ] && [ ! -L "$x" ] || exit 3; done
mkdir -p /var/lib/pupitre-guardia /srv/pedaleo/citas && printf '%s\n' "$M" >"$MARCA" || exit 1
cat >/srv/pedaleo/citas/index.html <<'FIN'
<!doctype html>
<html lang="es"><meta charset="utf-8"><title>Ciclos Pedaleo</title>
<h1>Ciclos Pedaleo: pide cita</h1>
<p>Calle Supuesta, 12. De martes a sábado.</p></html>
FIN
cat >/etc/pedaleo.conf <<FIN
# $M.
# Puerto de la web de citas
PUERTO=8083
FIN
cat >/usr/local/bin/pedaleo-avisos <<FIN
#!/bin/sh
# $M.
while :; do echo "Avisos a clientes: todo al día"; sleep 30; done
FIN
cat >/etc/systemd/system/pedaleo-citas.service <<FIN
# $M.
[Unit]
Description=Pedaleo: web de citas

[Service]
EnvironmentFile=/etc/pedaleo.conf
ExecStart=/usr/bin/python3 -m http.server \${PUERTO} --bind 127.0.0.1 --directory /srv/pedaleo/citas
DynamicUser=yes

[Install]
WantedBy=multi-user.target
FIN
cat >/etc/systemd/system/pedaleo-avisos.service <<FIN
# $M.
[Unit]
Description=Pedaleo: avisos a clientes

[Service]
ExecStart=/usr/local/bin/pedaleo-avisos
DynamicUser=yes

[Install]
WantedBy=multi-user.target
FIN
chmod 644 /srv/pedaleo/citas/index.html /etc/pedaleo.conf; chmod 755 /usr/local/bin/pedaleo-avisos
systemctl daemon-reload && systemctl enable --now pedaleo-citas pedaleo-avisos >/dev/null 2>&1 || exit 5
