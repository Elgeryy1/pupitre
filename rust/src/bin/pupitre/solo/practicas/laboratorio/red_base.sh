PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL; umask 022; cd /
# La tarjeta por cable: la que puso la máquina virtual y, si no hay, la primera.
tarjeta() {
  for n in /sys/class/net/e*; do grep -qsi '^52:54:00' "$n/address" && { echo "${n##*/}"; return; }; done
  for n in /sys/class/net/e*; do [ -e "$n" ] && { echo "${n##*/}"; return; }; done
}
I=$(tarjeta); [ -n "$I" ] || { echo "No hay ninguna tarjeta de red por cable."; exit 5; }
# Quién lleva la red: G es nm, netplan o networkd. Si no se reconoce, falla y no se toca nada.
gestor() {
  if command -v nmcli >/dev/null 2>&1 && systemctl is-active -q NetworkManager; then
    C=$(nmcli -g GENERAL.CONNECTION device show "$I" 2>/dev/null | head -n 1); [ -z "$C" ] || { G=nm; return 0; }
  fi
  if command -v netplan >/dev/null 2>&1 && ls /etc/netplan/*.yaml >/dev/null 2>&1; then
    grep -Eqs '^ *(bridges|bonds|vlans|wifis|tunnels):' /etc/netplan/*.yaml && return 1
    G=netplan; return 0
  fi
  systemctl is-active -q systemd-networkd || return 1
  N=$(networkctl status "$I" 2>/dev/null | sed -n 's/^ *Network File: //p')
  case $N in
    /etc/systemd/network/*.network) T=$N ;;
    /usr/lib/systemd/network/*.network|/lib/systemd/network/*.network) T=/etc/systemd/network/10-red.network ;;
    *) return 1 ;;
  esac
  G=networkd
}
# Fecha fija: que un archivo recién cambiado no señale dónde mirar.
vieja() { touch -d @1767225600 "$1"; }
# poner fija|dhcp deja escrita la configuración, sin aplicarla todavía.
poner() {
  case $G in
    nm)
      if [ "$1" = fija ]; then nmcli connection modify "$C" ipv4.method manual ipv4.addresses "$IP/24" ipv4.gateway 198.51.100.1 ipv4.dns 198.51.100.1 ipv4.ignore-auto-dns yes
      else nmcli connection modify "$C" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns "" ipv4.ignore-auto-dns no; fi ;;
    netplan)
      rm -f /etc/netplan/*.yaml
      if [ "$1" = fija ]; then printf 'network:\n  version: 2\n  ethernets:\n    cable:\n      match: {name: "e*"}\n      dhcp4: false\n      addresses: [%s/24]\n      routes: [{to: default, via: 198.51.100.1}]\n      nameservers: {addresses: [198.51.100.1]}\n' "$IP"
      else printf 'network:\n  version: 2\n  ethernets:\n    cable:\n      match: {name: "e*"}\n      dhcp4: true\n'; fi >/etc/netplan/50-red.yaml || return 1
      chmod 600 /etc/netplan/50-red.yaml; vieja /etc/netplan/50-red.yaml ;;
    networkd)
      if [ "$1" = fija ]; then printf '[Match]\nName=e*\n[Network]\nAddress=%s/24\nGateway=198.51.100.1\nDNS=198.51.100.1\nLinkLocalAddressing=no\n' "$IP"
      else printf '[Match]\nName=e*\n[Network]\nDHCP=ipv4\nLinkLocalAddressing=no\n[DHCPv4]\nClientIdentifier=mac\n'; fi >"$T" || return 1
      chmod 644 "$T"; vieja "$T" ;;
  esac
}
aplicar() {
  case $G in
    nm) nmcli connection up "$C" ;;
    netplan) netplan apply ;;
    networkd) networkctl reload && networkctl reconfigure "$I" ;;
  esac >/dev/null 2>&1
}
# esperar 'patrón': hasta que la tarjeta tenga una dirección que case.
esperar() {
  n=0; until ip -4 -o addr show dev "$I" scope global | grep -q "$1"; do n=$((n + 1)); [ "$n" -lt 60 ] || return 1; sleep .5; done
}
