# Reto de ejemplo: un registro de entradas con una intrusión entre mucho ruido. $1 es el código de esta persona.
set -eu
d="${RETO_RAIZ:-}/var/log/reto"
mkdir -p "$d"
LC_ALL=C tr -dc 'ABCDEFGHJKMNPQRSTVWXYZ23456789' </dev/urandom | head -c 4096 | awk -v cod="$1" '
function azar(n) { p = (p % 4000) + 1; s = (s * 31 + index(a, substr(r, p, 1)) * 7 + p) % 100003; return s % n }
function sesion(   t, i) { t = "PUPITRE"; for (i = 0; i < 4; i++) { t = t "-" substr(r, q + 1, 4); q = (q + 4) % 4000 } return t }
function linea(texto) { seg += 7 + azar(50); printf "12-03 %02d:%02d:%02d servidor sshd: %s\n", 7 + int(seg / 3600), int(seg / 60) % 60, seg % 60, texto }
function entra(quien, de, ses) { linea("Accepted password for " quien " from " de " port " 30000 + azar(30000) " ssh2 [sesion " ses "]") }
function falla(quien, de) { linea("Failed password for " quien " from " de " port " 30000 + azar(30000) " ssh2") }
{
  r = $0; a = "ABCDEFGHJKMNPQRSTVWXYZ23456789"; s = 0; p = 0; q = 100
  split("copias prueba invitado ftp respaldo", cuentas); split("ana luis marta pablo sara", gente)
  victima = cuentas[1 + azar(5)]; malo = "203.0.113." (20 + azar(200)); donde = 40 + azar(80)
  for (n = 1; n <= 200; n++) {
    yo = gente[1 + azar(5)]
    if (n % 9 == 0) entra(yo, "198.51.100." (10 + azar(5)), sesion()); else entra(yo, "10.20.0." (11 + azar(30)), sesion())
    if (n % 6 == 0) falla(yo, "10.20.0." (11 + azar(30)))
    if (n % 37 == 0) { otro = "198.51.100." (100 + azar(100)); for (i = 0; i < 6; i++) falla("root", otro) }
    if (n == donde) { for (i = 0; i < 12; i++) falla(victima, malo); entra(victima, malo, cod) }
  }
}' >"$d/acceso.log"
chmod 644 "$d/acceso.log"
