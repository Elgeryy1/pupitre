turno; marca || exit 3
sed -i 's/^PUERTO=.*/PUERTO=8093/' /etc/pedaleo.conf && systemctl restart pedaleo-citas >/dev/null 2>&1 || exit 1
