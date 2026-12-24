export LC_ALL=C
cut -d: -f1,3,7 /etc/passwd | head -c 50000
