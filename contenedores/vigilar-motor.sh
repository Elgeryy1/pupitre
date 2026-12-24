#!/bin/bash
# El portal y la red van en la red del motor (se hablan por 127.0.0.1). Si el motor se reinicia, esa red es otra:
# este contenedor acaba y su política de reinicio lo vuelve a meter en la nueva.
MARCA=/run/marca/arranque
ANTES=$(cat "$MARCA" 2>/dev/null)
"$@" &
HIJO=$!
trap 'kill "$HIJO" 2>/dev/null; wait "$HIJO"; exit 0' TERM INT
while kill -0 "$HIJO" 2>/dev/null; do
  sleep 2 &
  wait $!
  AHORA=$(cat "$MARCA" 2>/dev/null)
  if [ -n "$AHORA" ] && [ "$AHORA" != "$ANTES" ]; then
    echo "El motor se ha reiniciado: se vuelve a iniciar este contenedor para entrar en su red."
    kill "$HIJO" 2>/dev/null
    wait "$HIJO"
    exit 1
  fi
done
wait "$HIJO"
