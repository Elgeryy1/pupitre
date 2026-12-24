export LC_ALL=C
command -v systemctl >/dev/null || exit 3
systemctl list-unit-files --state=enabled --no-legend --no-pager 2>/dev/null | head -c 50000
