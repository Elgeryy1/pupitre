export LC_ALL=C
command -v dpkg-query >/dev/null || exit 3
dpkg-query -W -f='${db:Status-Abbrev}\t${Package}\t${Version}\n' 2>/dev/null | head -c 400000
