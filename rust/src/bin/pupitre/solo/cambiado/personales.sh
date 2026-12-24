export LC_ALL=C
cd / || exit 3
find home root -xdev \( -name .cache -o -name .mozilla -o -name .config -o -name .local -o -name .gnupg -o -name .npm -o -name node_modules -o -name .git -o -name __pycache__ -o -name Trash \) -prune -o -type f -newerct "@$1" -printf '%C@ %T@ %s /%p\0' 2>/dev/null | head -c 450000
