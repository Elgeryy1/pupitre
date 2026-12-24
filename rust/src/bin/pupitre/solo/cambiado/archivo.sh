export LC_ALL=C
f=$1
[ -f "$f" ] && [ ! -L "$f" ] && [ "$(readlink -f -- "$f")" = "$f" ] && [ -n "$(find "$f" -perm -o=r)" ] || exit 3
head -c 32769 -- "$f"
