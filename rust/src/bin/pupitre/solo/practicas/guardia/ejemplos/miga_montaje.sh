turno
for x in systemctl python3 flock; do command -v $x >/dev/null || exit 4; done; [ -d /run/systemd/system ] || exit 4
if marca; then quitar; fi
for x in /srv/miga /etc/systemd/system/miga-tienda.service /etc/systemd/system/miga-pedidos.service; do [ ! -e "$x" ] && [ ! -L "$x" ] || exit 3; done
mkdir -p /var/lib/pupitre-guardia /srv/miga/tienda /srv/miga/pedidos && printf '%s\n' "$M" >"$MARCA" || exit 1
cat >/srv/miga/tienda/index.html <<'FIN'
<!doctype html>
<html lang="es"><meta charset="utf-8"><title>Hornos La Miga</title>
<h1>Hornos La Miga</h1>
<p>Pan de cada día en el Pasaje Inventado, 3.</p></html>
FIN
cat >/srv/miga/pedidos/index.html <<'FIN'
<!doctype html>
<html lang="es"><meta charset="utf-8"><title>Pedidos</title>
<h1>Pedidos de hoy</h1>
<ul><li>12 barras, Bar Ficticio</li><li>2 tartas, familia Ejemplo</li></ul></html>
FIN
for s in tienda:8081 pedidos:8082; do
  n=${s%%:*}; p=${s##*:}
  cat >/etc/systemd/system/miga-$n.service <<FIN
# $M.
[Unit]
Description=La Miga: $n

[Service]
ExecStart=/usr/bin/python3 -m http.server $p --bind 127.0.0.1 --directory /srv/miga/$n
DynamicUser=yes

[Install]
WantedBy=multi-user.target
FIN
done
chmod 644 /srv/miga/tienda/index.html /srv/miga/pedidos/index.html
systemctl daemon-reload && systemctl enable --now miga-tienda miga-pedidos >/dev/null 2>&1 || exit 5
