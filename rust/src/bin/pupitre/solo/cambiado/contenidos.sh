export LC_ALL=C
cd / || exit 3
find etc -xdev -type f -size -33k -perm -o=r ! -name '*shadow*' ! -name '*.key' ! -name '*_key' ! -name '*.pem' ! -name '*.keytab' ! -path 'etc/ssl/*' ! -path 'etc/NetworkManager/system-connections/*' ! -path 'etc/wpa_supplicant/*' ! -path 'etc/ppp/*' ! -path 'etc/apt/auth.conf*' 2>/dev/null | sort | tail -n "+$1" | {
i=$1; n=0
while IFS= read -r f; do
  i=$((i+1))
  if [ ! -s "$f" ] || grep -Iq . "./$f" 2>/dev/null; then
    l=$(base64 -w0 < "$f" 2>/dev/null)
    printf '/%s\0%s\0' "$f" "$l"
    n=$((n+${#l}+${#f}))
  fi
  if [ $n -ge 300000 ]; then printf 'MAS %s\0' "$i"; break; fi
done
}
