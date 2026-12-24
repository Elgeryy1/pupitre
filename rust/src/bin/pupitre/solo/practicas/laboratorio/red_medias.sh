# Arreglo a medias, sobre la solución: ahora hay DHCP, pero lo guardado sigue con IP fija y la web no se inicia sola.
gestor || exit 5
IP=198.51.100.99
poner fija || exit 1
systemctl disable miweb >/dev/null 2>&1 || exit 1
