"""Averías para el taller: qué se rompe en un escritorio Linux, cómo se sabe que está arreglado y cómo se quita todo.

Cada avería lleva cuatro guiones: ver si está puesta, romper, arreglar (la solución, para las pruebas) y limpiar. Corren dentro del escritorio, como
administración y sin internet. Solo tocan rutas propias, siempre escritas enteras: si alguna ya existe y no es nuestra, no se toca nada. Romper limpia
antes, así que cada intento empieza igual. Aquí no se decide quién puede: eso lo mira partes/taller.py."""
from . import comprobaciones
from .almacen import Problema

OCUPADO, FALTA, OTRO = 3, 4, 75       # códigos con los que acaban los guiones cuando no pueden

BASE = r"""PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL; umask 022; cd /
M='Taller de averías de Pupitre'
puesta() { [ -e /var/lib/pupitre-taller/tablon ] || grep -qsF "$M" /etc/systemd/system/tablon.service /etc/tablon.conf /usr/local/bin/tablon; }
turno() { exec 9</etc/systemd/system; flock -w 20 9 || exit 75; }
escucha() { ss -Hltnp 'sport = :8085'; }
limpiar() {
  systemctl unmask tablon; systemctl unmask --runtime tablon; systemctl disable tablon
  systemctl kill -s KILL tablon; systemctl stop tablon
  for p in $(escucha | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u); do [ "$p" -le 1 ] || kill -KILL "$p"; done
  find /etc/systemd /run/systemd -name tablon.service \( -type f -o -type l \) -delete
  rm -rf --one-file-system /etc/systemd/system/tablon.service.d /etc/systemd/system.control/tablon.service.d /run/systemd/system/tablon.service.d /run/systemd/system.control/tablon.service.d
  rm -rf --one-file-system /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /srv/tablon-2024
  rmdir /etc/systemd/system.control /run/systemd/system.control     # «set-property» las crea; solo se van si están vacías
  systemctl daemon-reload; systemctl reset-failed tablon
  rm -f /var/lib/pupitre-taller/tablon; rmdir /var/lib/pupitre-taller
} >/dev/null 2>&1
libre() {
  for x in /etc/systemd/system/tablon.service /etc/systemd/system/tablon.service.d /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /srv/tablon-2024; do [ ! -e "$x" ] && [ ! -L "$x" ] || return 1; done
  [ -z "$(escucha)" ]
}
"""

SERVICIO_PARADO = {
    "id": "servicio-parado",
    "titulo": "El tablón no se abre",
    "enunciado": "El tablón del aula es una página que sirve este mismo escritorio en http://localhost:8085. Ayer funcionaba y hoy no se abre.\n"
                 "Averigua por qué, arréglalo y déjalo de forma que siga funcionando cuando se reinicie el equipo.\n"
                 "Lo sirve un servicio que se llama «tablon». Abre un terminal: puedes usar sudo.",
    "criterios": [
        {"id": "enmarcha", "texto": "El servicio está en marcha", "puntos": 4, "pista": "Pregunta al servicio qué le pasa: systemctl status tablon", "comprobacion": {"tipo": "servicio", "servicio": "tablon.service", "arranque": False}},
        {"id": "responde", "texto": "La página del tablón se abre", "puntos": 4, "pista": "Mira de dónde saca el servicio la carpeta de la página y si esa carpeta existe.",
         "comprobacion": {"tipo": "web", "puerto": 8085, "camino": "/", "contiene": "Tablón del aula"}},
        {"id": "arranque", "texto": "Sigue en marcha después de reiniciar el equipo", "puntos": 2, "pista": "Iniciar un servicio ahora no hace que se inicie solo mañana.", "comprobacion": {"tipo": "servicio", "servicio": "tablon.service", "arranque": True}},
    ],
    "puesta": "puesta || exit 3",
    # La causa: la configuración apunta a una carpeta que no existe. El programa lo dice en el registro, y el servicio no se inicia solo.
    "romper": r"""turno
for x in systemctl python3 curl ss flock; do command -v $x >/dev/null || exit 4; done; [ -d /run/systemd/system ] || exit 4
if puesta; then limpiar; fi
libre || exit 3
mkdir -p /var/lib/pupitre-taller /srv/tablon && : >/var/lib/pupitre-taller/tablon || exit 1
cat >/srv/tablon/index.html <<'FIN'
<!doctype html>
<html lang="es"><meta charset="utf-8"><title>Tablón del aula</title>
<h1>Tablón del aula</h1>
<p>Si lees esto, el servicio funciona.</p></html>
FIN
cat >/etc/tablon.conf <<FIN
# Tablón del aula. $M.
# Carpeta con la página que se enseña
CARPETA=/srv/tablon-2024
FIN
cat >/usr/local/bin/tablon <<FIN
#!/bin/sh
# $M.
if [ ! -f "\$CARPETA/index.html" ]; then
  echo "No se puede iniciar: no existe \$CARPETA/index.html. La carpeta se elige en /etc/tablon.conf" >&2
  exit 1
fi
exec /usr/bin/python3 -m http.server 8085 --bind 127.0.0.1 --directory "\$CARPETA"
FIN
cat >/etc/systemd/system/tablon.service <<FIN
# $M.
[Unit]
Description=Tablón del aula

[Service]
EnvironmentFile=/etc/tablon.conf
ExecStart=/usr/local/bin/tablon
DynamicUser=yes

[Install]
WantedBy=multi-user.target
FIN
chmod 755 /usr/local/bin/tablon; touch -d @1767225600 /srv/tablon/index.html /srv/tablon /etc/tablon.conf /usr/local/bin/tablon /etc/systemd/system/tablon.service
systemctl daemon-reload && systemctl start tablon
n=0; until systemctl is-failed -q tablon; do n=$((n + 1)); [ $n -lt 50 ] || exit 5; sleep .1; done""",
    "arreglar": r"""puesta || exit 3
sed -i 's|^CARPETA=.*|CARPETA=/srv/tablon|' /etc/tablon.conf; systemctl enable --now tablon >/dev/null 2>&1 || exit 1
n=0; until curl -sf -o /dev/null http://127.0.0.1:8085/; do n=$((n + 1)); [ $n -lt 50 ] || exit 5; sleep .1; done""",
    # Si no está puesta no se borra nada: lo que haya con esos nombres es de otra persona.
    "limpiar": "turno; puesta || exit 0; limpiar; ! puesta && libre || exit 5",
}
AVERIAS = {x["id"]: {**x, "criterios": comprobaciones.revisar(x["criterios"])} for x in (SERVICIO_PARADO,)}


def _guion(inv, a, cual):
    return inv.guion(BASE + a[cual], espera=60)[0]


def puesta(inv, a):
    cod = _guion(inv, a, "puesta")
    if cod not in (0, OCUPADO):
        raise Problema("No se ha podido mirar cómo está el escritorio.", 409)
    return cod == 0


def romper(inv, a):
    """Pone la avería, siempre desde cero, y comprueba que de verdad está rota. Si no lo está, la quita."""
    cod = _guion(inv, a, "romper")
    if cod == OCUPADO:
        raise Problema("Este escritorio ya tiene archivos o un programa donde va la avería. No se ha tocado nada. Usa otro escritorio.", 409)
    if cod == FALTA:
        raise Problema("A este escritorio le faltan programas para esta avería. Usa uno de la plantilla de Pupitre.", 409)
    if cod == OTRO:
        raise Problema("El escritorio está ocupado con otra avería. Espera un momento.", 409)
    if cod or any(x["pasa"] is not False for x in comprobaciones.ejecutar(lambda: inv, a["criterios"])):
        limpiar(inv, a)
        raise Problema("La avería no ha quedado bien puesta y se ha quitado. Vuelve a intentarlo o usa otro escritorio.", 409)


def comprobar(inv, a):
    """{arreglada, criterios, puntos, maximo, propuesta, dudas}. No cambia nada en el escritorio. La nota es solo una propuesta."""
    r = comprobaciones.ejecutar(lambda: inv, a["criterios"])
    por = {x["id"]: x for x in r}
    return {"arreglada": all(x["pasa"] is True for x in r), **comprobaciones.puntuar(a["criterios"], r),
            "criterios": [{"id": x["id"], "texto": x["texto"], "pasa": por[x["id"]]["pasa"], "dice": por[x["id"]]["dice"], **({} if por[x["id"]]["pasa"] else {"pista": x["pista"]})} for x in a["criterios"]]}


def limpiar(inv, a):
    if _guion(inv, a, "limpiar"):
        raise Problema("No se ha podido quitar todo. Para dejar el escritorio como nuevo, restáuralo desde su plantilla: se pierde lo que haya dentro.", 409)
