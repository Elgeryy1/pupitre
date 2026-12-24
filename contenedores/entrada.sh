#!/bin/bash
if [ "${1:-}" = salud ]; then
  # Un archivo que sirve la propia entrada: si el portal está caído, esta sigue en verde.
  curl -sfk -m 4 -o /dev/null "https://127.0.0.1:$VDI_PUERTO/index.html" || { echo "La entrada no contesta."; exit 1; }
  exit 0
fi
# Con el certificado del centro en datos/certificados/centro/ se usa ese. Si no, la autoridad propia.
C=$VDI_DATOS/centro
if [ -f "$C/cadena.pem" ] || [ -f "$C/clave.pem" ]; then
  export VDI_CERT=$C/cadena.pem VDI_CLAVE_CERT=$C/clave.pem
  echo "Se usa el certificado del centro."
else
  export VDI_TLS=propio
fi
exec /usr/local/lib/pupitre/pupitre
