marca || exit 3; chmod 755 /usr/local/bin/pedaleo-avisos && systemctl reset-failed pedaleo-avisos; systemctl enable --now pedaleo-avisos >/dev/null 2>&1 && systemctl restart pedaleo-avisos || exit 1
