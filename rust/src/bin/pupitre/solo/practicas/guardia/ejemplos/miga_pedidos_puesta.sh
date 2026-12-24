marca && [ "$(stat -c %a /srv/miga/pedidos/index.html)" = 600 ] && exit 0; exit 3
