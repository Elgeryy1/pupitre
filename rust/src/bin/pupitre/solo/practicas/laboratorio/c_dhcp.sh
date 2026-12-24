a=$(ip -4 -o addr show scope global); echo "$a" | grep -q ' dynamic ' && ! echo "$a" | grep -q ' 198\.51\.100\.'
