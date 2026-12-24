for x in ip systemctl od; do command -v "$x" >/dev/null 2>&1 || { echo "Falta el programa $x."; exit 4; }; done
gestor || { echo "No se reconoce cómo se gestiona la red de este equipo. No se ha tocado nada."; exit 5; }
# 198.51.100.0/24 está reservada para documentación: no existe en ninguna red de verdad.
IP=198.51.100.$(( $(od -An -N1 -tu1 /dev/urandom) % 200 + 20 ))
# Sin esto, cloud-init podría volver a escribir la red en cada copia.
if [ -d /etc/cloud/cloud.cfg.d ] && [ ! -e /etc/cloud/cloud-init.disabled ]; then
  echo 'network: {config: disabled}' >/etc/cloud/cloud.cfg.d/99-red.cfg && vieja /etc/cloud/cloud.cfg.d/99-red.cfg
fi
poner fija || exit 1
aplicar || exit 6
esperar ' 198\.51\.100\.' || exit 6
