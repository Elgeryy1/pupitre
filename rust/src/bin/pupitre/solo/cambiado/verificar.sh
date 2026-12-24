export LC_ALL=C
command -v dpkg >/dev/null || exit 3
{ timeout -k 2 90 dpkg --verify 2>/dev/null; echo "FIN $?"; } | head -c 200000
