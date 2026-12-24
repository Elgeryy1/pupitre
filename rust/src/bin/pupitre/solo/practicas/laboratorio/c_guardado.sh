i=$(ip -4 route show default | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n 1); [ -n "$i" ] || exit 1
if command -v nmcli >/dev/null 2>&1 && systemctl is-active -q NetworkManager && c=$(nmcli -g GENERAL.CONNECTION device show "$i") && [ -n "$c" ]; then
  [ "$(nmcli -g ipv4.method connection show "$c")" = auto ] && [ -z "$(nmcli -g ipv4.addresses connection show "$c")" ]
elif command -v netplan >/dev/null 2>&1 && ls /etc/netplan/*.yaml >/dev/null 2>&1; then
  grep -Eqs 'dhcp4: *(true|yes)' /etc/netplan/*.yaml && ! grep -Eqs '([0-9]+\.){3}[0-9]+/[0-9]' /etc/netplan/*.yaml
else
  f=$(networkctl status "$i" | sed -n 's/^ *Network File: //p'); grep -Eq '^ *DHCP=(yes|true|ipv4)' "$f" && ! grep -q '^ *Address=' "$f"
fi
