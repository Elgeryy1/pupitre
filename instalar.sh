#!/bin/bash
# Instala el portal con la cuenta normal. Crea solo recursos llamados «vdi» y no cambia nada más.
# Para cambiar de versión un portal que ya funciona: actualizar.sh, que sabe volver atrás.
# Trozos sueltos que usa actualizar.sh: --preparar (bibliotecas en $VENV y noVNC en esta carpeta) y --configurar (portal.conf y servicio, sin iniciarlo).
set -euo pipefail
D=${PUPITRE:-$HOME/vdi}; S=${SERVICIO:-vdi-portal}; U=${UNIDADES:-$HOME/.config/systemd/user}/$S.service; C=$D/portal.conf; VENV=${VENV:-$D/venv}
export LIBVIRT_DEFAULT_URI=qemu:///system PATH=$PATH:$HOME/.local/bin
[ "$(id -u)" != 0 ] || { echo "No lo ejecutes como root"; exit 1; }
cd "$(dirname "$(readlink -f "$0")")"

preparar() {
  [ -x "$VENV/bin/python" ] || uv venv -q --system-site-packages --python /usr/bin/python3 "$VENV"
  uv pip install -q --python "$VENV/bin/python" -r requisitos.txt
  novnc; ironrdp
}
novnc() {
  [ ! -f web/novnc/core/rfb.js ] || return 0
  T=$(mktemp -p "$D"); curl -sfL -o "$T" https://registry.npmjs.org/@novnc/novnc/-/novnc-1.7.0.tgz || { rm -f "$T"; echo "No se ha podido descargar noVNC"; exit 1; }
  echo "32689f18d6abe96bc6530828a6bd0b9ae33bda07c083a6575ed255b5a8f2e903  $T" | sha256sum -c --quiet || { rm -f "$T"; echo "noVNC no es el esperado"; exit 1; }
  mkdir -p web/novnc; tar -xzf "$T" -C web/novnc --strip-components=1; rm -f "$T"; echo "noVNC instalado"
}
ironrdp() {
  [ ! -f web/ironrdp/iron-remote-desktop-rdp.js ] || return 0
  T=$(mktemp -p "$D"); curl -sfL -o "$T" https://registry.npmjs.org/@devolutions/iron-remote-desktop-rdp/-/iron-remote-desktop-rdp-0.9.0.tgz || { rm -f "$T"; echo "No se ha podido descargar IronRDP"; exit 1; }
  echo "22b544dcc88aa956f9f1ec6689787c087d4adfb5b1d9b72ef0b5dd7d6bd41be6  $T" | sha256sum -c --quiet || { rm -f "$T"; echo "IronRDP no es el esperado"; exit 1; }
  mkdir -p web/ironrdp; tar -xzf "$T" -C web/ironrdp --strip-components=1; rm -f "$T"; echo "IronRDP instalado"
}
# La configuración vive aparte: actualizar no la cambia. La primera vez se respeta la que hubiera en el servicio.
configurar() {
  if [ ! -f "$C" ]; then
    { grep -hs '^Environment=' "$U" | sed 's/^Environment=//' | tr ' ' '\n' | grep -E '^VDI_(ESCUCHA|PUERTO|PUERTO_SPICE|PUERTO_RDP|PUERTO_SSH|PUERTOS_WEB|WEB_NOMBRE|RAM_MAX)=' || true; } >"$C.nuevo"
    pon() { grep -q "^$1=" "$C.nuevo" || echo "$1=$2" >>"$C.nuevo"; }
    pon VDI_ESCUCHA "$(ip -4 route get 192.0.2.1 2>/dev/null | grep -oP 'src \K\S+' || echo 127.0.0.1)"; pon VDI_PUERTO 8088; pon VDI_PUERTO_SPICE 8098; pon VDI_PUERTO_RDP 8099; pon VDI_PUERTO_SSH 8100; pon VDI_PUERTOS_WEB 8200-8279
    pon VDI_RAM_MAX $(($(awk '/^MemTotal/{print $2}' /proc/meminfo) / 1024 * 55 / 100 / 1024 * 1024))
    # Solo en una instalación nueva: en una que ya funciona, cifrar cambia la dirección que usa todo el mundo.
    if [ ! -f "$U" ]; then
      T=${VDI_TLS:-}
      if [ -z "$T" ] && [ -t 0 ]; then
        echo "Sin cifrar (HTTPS), las contraseñas viajan legibles por la red. Cifrado, cada equipo avisará hasta que confíe en el certificado: se descarga en /raiz.crt."
        read -rp "¿Cifrar el portal? [S/n] " R || R=n
        case $R in [nN]*) T=no;; *) T=propio;; esac
      fi
      if [ "$T" = propio ]; then pon VDI_TLS propio; else echo "Aviso: el portal va sin cifrar. Cómo activarlo: LEEME.md, «Acceso»."; fi
    fi
    mv "$C.nuevo" "$C"; echo "configuración en $C:"; cat "$C"
  fi
  mkdir -p "$(dirname "$U")"
  if [ "$D" = "$HOME/vdi" ]; then cp vdi-portal.service "$U"; else sed "s|%h/vdi|${D//|/}|g" vdi-portal.service >"$U"; fi
  systemctl --user daemon-reload
}
case "${1:-}" in
  --preparar) preparar; exit 0;;
  --solo-novnc) novnc; ironrdp; exit 0;;
  --configurar) configurar; exit 0;;
esac

[ "$PWD" = "$(readlink -f "$D/portal")" ] || { echo "Copia antes esta carpeta en $D/portal y ejecuta instalar.sh desde allí."; echo "Si ya tienes Pupitre funcionando, usa: bash $PWD/actualizar.sh"; exit 1; }
preparar
"$VENV/bin/python" -c "from vdi.motor import Motor; print('creado:', Motor().preparar() or 'nada, ya estaba')"
V=base-debian13-xfce-2.qcow2; I=$D/construir/debian13-xfce.qcow2
if ! virsh vol-info --pool vdi $V >/dev/null 2>&1; then
  T=$(stat -c %s "$I"); "$VENV/bin/python" -c "from vdi.motor import Motor; Motor().importar_plantilla('$V', 20)"
  virsh vol-upload --pool vdi $V "$I" || { virsh vol-delete --pool vdi $V; exit 1; }
  virsh pool-refresh vdi >/dev/null
  F=$(mktemp -p "$D"); virsh vol-download --pool vdi $V "$F" >/dev/null
  if ! cmp -s -n "$T" "$F" "$I"; then rm -f "$F"; echo "La copia no coincide"; virsh vol-delete --pool vdi $V; exit 1; fi
  rm -f "$F"
  echo "plantilla copiada y comprobada"
fi
virsh vol-info --pool vdi $V
# UEFI con nuestro logotipo. El portal también lo rehace solo si Ubuntu actualiza «ovmf»; si no se puede, arranca con el de Ubuntu.
"$VENV/bin/python" -c "from vdi.hardware import Taller; from vdi.motor import Motor; print('UEFI:', *Taller(Motor()).renovar_firmware())"
[ "${1:-}" = "--sin-servicio" ] && exit 0
configurar
systemctl --user enable --quiet "$S"; systemctl --user restart "$S"
[ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" = yes ] || echo "Aviso: el portal no arrancará solo al encender el servidor. Para que lo haga: sudo loginctl enable-linger $(id -un)"
. "$C"
for _ in $(seq 40); do for p in http https; do curl -skf "$p://$VDI_ESCUCHA:$VDI_PUERTO/api/yo" && echo && exit 0; done; sleep .25; done
echo "El portal no responde. Mira: journalctl --user -u $S"; exit 1
