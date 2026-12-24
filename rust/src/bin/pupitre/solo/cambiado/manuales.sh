export LC_ALL=C
command -v apt-mark >/dev/null || exit 3
apt-mark showmanual 2>/dev/null | head -c 100000
