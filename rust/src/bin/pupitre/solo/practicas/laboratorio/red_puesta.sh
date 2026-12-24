ip -4 -o addr show dev "$I" scope global | grep -q ' 198\.51\.100\.' || exit 3
