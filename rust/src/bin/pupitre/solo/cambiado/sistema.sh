export LC_ALL=C
cd / || exit 3
find etc usr/local opt srv var/www -xdev \( -name __pycache__ -o -name node_modules -o -name .git -o -name cache -o -name .cache \) -prune -o -type f -printf '%C@ %T@ %s /%p\0' 2>/dev/null | head -c 450000
