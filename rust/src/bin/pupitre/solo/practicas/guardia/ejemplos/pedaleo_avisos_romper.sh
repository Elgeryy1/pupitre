turno; marca || exit 3
chmod 644 /usr/local/bin/pedaleo-avisos || exit 1
systemctl restart pedaleo-avisos >/dev/null 2>&1; n=0; while systemctl is-active -q pedaleo-avisos; do n=$((n + 1)); [ $n -lt 30 ] || exit 5; sleep .1; done
