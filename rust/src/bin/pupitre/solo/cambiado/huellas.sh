export LC_ALL=C
cd / || exit 3
find etc -xdev -type f -size -512k ! -name 'shadow*' ! -name 'gshadow*' ! -name '*.key' ! -name '*_key' ! -path 'etc/ssl/private/*' -exec sha256sum -z {} + 2>/dev/null | head -c 450000
