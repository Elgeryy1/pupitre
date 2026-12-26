#!/bin/bash
# Prepara máquinas virtuales desechables (portal en una y uno o dos nodos) y deja las variables de real_segundo_nodo.py
# y real_tres_servidores.py.
# Uso: LAB=ruta/lab.sh PROGRAMAS=carpeta/con/pupitre/y/conmutador montar_segundo_nodo.sh portal nodo [nodo2] archivo-de-variables
# LAB crea máquinas con «nueva», «ssh», «copia», «lista», «puerto», «matar», «arrancar» y «red … cortar|unir», con red
# privada entre ellas. Dentro hace falta libvirt, QEMU, la web de noVNC e IronRDP en ~/vdi/web-extra y una plantilla
# en ~/vdi/construir/debian13-xfce.qcow2.
# MB_PORTAL, MB_NODO y MB_LIMPIA: memoria de las máquinas; la de limpia tiene que poder encender el escritorio. TOPE_PORTAL: la que el portal da a sus escritorios.
# Con LIMPIA_EN=nombre, la prueba restaura además cada copia en otra máquina (MB_PORTAL), que se crea y se borra cada vez:
# montar_segundo_nodo.sh restaurar portal limpia carpeta-de-la-copia escritorio    (con PUPITRE_CLAVE y, si la copia
# va cifrada, VDI_CLAVE_COPIAS). Con SIN_ENCENDER=segundos solo arranca el portal restaurado y espera ese rato, sin
# encender nada: basta una máquina pequeña para ver que no toca el nodo.
set -euo pipefail
# El portal en una máquina recién creada. Con un segundo argumento, sin plantilla ni datos: para restaurar encima.
portal_en() {
"$LAB" ssh "$1" mkdir -p pupitre
for x in web ayuda; do "$LAB" copia "$1" "$AQUI/$x" :/home/lab/pupitre/; done
for x in pupitre conmutador; do "$LAB" copia "$1" "$PROGRAMAS/$x" :/home/lab/pupitre/$x; done

"$LAB" ssh "$1" "TOPE=${TOPE_PORTAL:-1024} LIMPIO=${2:-} bash -s" <<'R'
set -e
cp -r ~/vdi/web-extra/novnc ~/vdi/web-extra/ironrdp ~/pupitre/web/
export PUPITRE_LIBVIRT=qemu:///system
~/pupitre/pupitre instalar preparar
[ -n "$LIMPIO" ] || ~/pupitre/pupitre instalar plantilla ~/vdi/construir/debian13-xfce.qcow2
~/pupitre/pupitre instalar firmware
mkdir -p ~/.config/systemd/user ~/datos; chmod 700 ~/datos
cat >~/.config/systemd/user/pupitre.service <<U
[Service]
Environment=PUPITRE_MODO=solo PUPITRE_LIBVIRT=qemu:///system PUPITRE_WEB=%h/pupitre/web VDI_DATOS=%h/datos VDI_PUERTO=8089 VDI_RAM_MAX=$TOPE VDI_PUERTO_SSH=8155 VDI_PUERTOS_WEB=8160-8163
ExecStart=%h/pupitre/pupitre
Restart=on-failure
[Install]
WantedBy=default.target
U
systemctl --user daemon-reload; systemctl --user enable pupitre
[ -n "$LIMPIO" ] && exit 0
systemctl --user start pupitre
for i in $(seq 60); do curl -s -o /dev/null http://127.0.0.1:8089/ && exit 0; sleep .5; done
journalctl --user -u pupitre -n 30 --no-pager; exit 1
R
}

if [ "${1:-}" = restaurar ]; then
  P=$2; L=$3; COPIA=$4; E=$5; AQUI=$(cd "$(dirname "$0")/.." && pwd); : "${LAB:?}" "${PROGRAMAS:?}" "${PUPITRE_CLAVE:?}"
  T=$(mktemp -d); trap 'rm -rf "$T"; "$LAB" borrar "$L"' EXIT
  "$LAB" nueva "$L" "${MB_LIMPIA:-5120}" 4 >/dev/null
  portal_en "$L" si >/dev/null
  # Con «-» por portal, la carpeta de la copia ya está aquí: para cuando no caben las dos máquinas a la vez.
  if [ "$P" = - ]; then cp -r "$COPIA" "$T/"; else "$LAB" copia "$P" ":$COPIA" "$T/"; fi
  "$LAB" copia "$L" "$T/$(basename "$COPIA")" :/home/lab/
  "$LAB" ssh "$L" "PUPITRE_LIBVIRT=qemu:///system VDI_DATOS=\$HOME/datos ${VDI_CLAVE_COPIAS:+VDI_CLAVE_COPIAS=$(printf %q "$VDI_CLAVE_COPIAS")} ~/pupitre/pupitre copias restaurar ~/$(basename "$COPIA")"
  "$LAB" ssh "$L" "CLAVE='$PUPITRE_CLAVE' E='$E' SIN_ENCENDER='${SIN_ENCENDER:-}' bash -s" <<'R'
set -e
systemctl --user start pupitre
python3 - <<'P'
import http.cookiejar, json, os, time, urllib.error, urllib.request
u, e = "http://127.0.0.1:8089", os.environ["E"]
s = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def pedir(ruta, datos=None):
    d = None if datos is None else json.dumps(datos).encode()
    try:
        return json.load(s.open(urllib.request.Request(f"{u}/api/{ruta}", d, {"Origin": u, "Content-Type": "application/json"}), timeout=30))
    except urllib.error.HTTPError as x:
        raise AssertionError((ruta, x.code, x.read().decode()[:300])) from None
for _ in range(60):
    try:
        pedir("entrar", {"usuario": "admin", "clave": os.environ["CLAVE"]}); break
    except OSError:
        time.sleep(1)
suyo = next(x for x in pedir("estado")["escritorios"] if x["id"] == e)
assert not suyo.get("limitado"), ("sigue apuntado en el nodo", suyo)
if os.environ["SIN_ENCENDER"]:
    time.sleep(int(os.environ["SIN_ENCENDER"]))
    nodos = pedir("nodos")["nodos"]
    assert all(n["estado"] not in ("conectado", "mantenimiento") for n in nodos), ("usa un servidor sin confirmar", nodos)
    print("Portal restaurado arrancado sin encender nada. Sus servidores, sin confirmar:", [(n["estado"], n["aviso"]) for n in nodos])
    raise SystemExit
pedir(f"escritorios/{e}/encender", {})
for _ in range(100):
    suyo = next(x for x in pedir("estado")["escritorios"] if x["id"] == e)
    if suyo["estado"] == "listo":
        break
    assert suyo["estado"] != "error", suyo
    time.sleep(3)
assert suyo["estado"] == "listo", suyo
# Que el sistema de dentro llegue a arrancar: la miniatura deja de estar vacía.
for _ in range(60):
    time.sleep(5)
    try:
        if len(s.open(f"{u}/api/escritorios/{e}/miniatura", timeout=30).read()) > 1000:
            break
    except OSError:
        pass
else:
    raise AssertionError("sin miniatura")
pedir(f"escritorios/{e}/forzar", {})
print("En el portal restaurado el escritorio arranca.")
P
R
  exit 0
fi

P=$1; V=${*: -1}; NODOS=("${@:2:$#-2}"); [ ${#NODOS[@]} -ge 1 ] || { echo "Faltan máquinas"; exit 1; }
AQUI=$(cd "$(dirname "$0")/.." && pwd); : "${LAB:?}" "${PROGRAMAS:?}"
# El nodo guarda 2 GB para él: se le apunta a mano lo que puede dar.
MB_NODO=${MB_NODO:-5120}; RAM=$((MB_NODO - ${MB_SISTEMA:-1536}))
de() { "$LAB" lista | grep "^$1 " | grep -o 'privada=[0-9.]*' | cut -d= -f2; }
"$LAB" nueva "$P" "${MB_PORTAL:-2048}" 4
for N in "${NODOS[@]}"; do "$LAB" nueva "$N" "$MB_NODO" 4; done

portal_en "$P"

# Cuenta de administración del portal.
CLAVE="Pr-$(head -c 18 /dev/urandom | base64 | tr -d '/+=')-9a"
"$LAB" ssh "$P" "CLAVE='$CLAVE' bash -s" <<'R'
set -e
u=http://127.0.0.1:8089
pedir() { curl -sf -b ~/galletas -c ~/galletas -H "Origin: $u" -H 'Content-Type: application/json' "$u/api/$1" ${2:+-d "$2"}; }
codigo=$(cat ~/datos/codigo-instalacion)
pedir configurar "{\"codigo\":\"$codigo\",\"usuario\":\"admin\",\"nombre\":\"Prueba\",\"clave\":\"$CLAVE\"}" >/dev/null
pedir entrar "{\"usuario\":\"admin\",\"clave\":\"$CLAVE\"}" >/dev/null
R

PUERTO=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
# El túnel se repite si hace falta: ssh -f -N -L
ssh -i "$(dirname "$LAB")/clave" -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR -f -N -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:$PUERTO:127.0.0.1:8089" $(for x in 8155 8160 8161 8162 8163; do printf -- '-L 127.0.0.1:%s:127.0.0.1:%s ' $x $x; done) -p "$("$LAB" puerto "$P")" lab@127.0.0.1
umask 077
cat >"$V" <<F
export PUPITRE_URL=http://127.0.0.1:$PUERTO PUPITRE_USUARIO=admin PUPITRE_CLAVE='$CLAVE' PUPITRE_SSH=127.0.0.1:8155
export PUPITRE_VIRSH_PRINCIPAL='$LAB ssh $P virsh -c qemu:///system'
export PUPITRE_REINICIAR_PORTAL='$LAB ssh $P systemctl --user restart pupitre'
F
[ -z "${LIMPIA_EN:-}" ] || echo "export PUPITRE_LIMPIO=\"env LAB='$LAB' PROGRAMAS='$PROGRAMAS' PUPITRE_CLAVE='$CLAVE' MB_LIMPIA='${MB_LIMPIA:-5120}' bash '$AQUI/pruebas/montar_segundo_nodo.sh' restaurar $P $LIMPIA_EN\"" >>"$V"

# Cada nodo: una cuenta que solo está en el grupo libvirt, y un SSH aparte en el 2222 que la prueba puede parar.
i=0
for N in "${NODOS[@]}"; do
  i=$((i + 1)); S=$([ $i = 1 ] || echo $i)
  "$LAB" copia "$N" "$PROGRAMAS/pupitre" :/tmp/pupitre
  "$LAB" ssh "$N" 'sudo bash -s' <<'R'
set -e
install -m 755 /tmp/pupitre /usr/local/bin/pupitre
useradd -m -s /bin/bash -G libvirt pupitre
runuser -u pupitre -- /usr/local/bin/pupitre nodo preparar
cat >/etc/systemd/system/sshd-nodo.service <<U
[Unit]
After=network.target
[Service]
RuntimeDirectory=sshd
RuntimeDirectoryPreserve=yes
ExecStart=/usr/sbin/sshd -D -p 2222
[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload; systemctl enable --now sshd-nodo
R
  DIR="pupitre@$(de "$N"):2222"
  # El alta, para tener la clave que el nodo debe admitir.
  PUBLICA=$("$LAB" ssh "$P" "NODO='$DIR' N=$i RAM=$RAM bash -s" <<'R'
set -e
u=http://127.0.0.1:8089
pedir() { curl -sf -b ~/galletas -c ~/galletas -H "Origin: $u" -H 'Content-Type: application/json' "$u/api/$1" ${2:+-d "$2"}; }
pedir nodos "{\"nombre\":\"Nodo de prueba $N\",\"direccion\":\"$NODO\",\"ram\":$RAM}" >/dev/null
pedir nodos | python3 -c 'import json,sys; print(json.load(sys.stdin)["clave"])'
R
  )
  "$LAB" ssh "$N" 'sudo -u pupitre sh -c "umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys"' <<<"restrict,command=\"/usr/local/bin/pupitre nodo\" $PUBLICA"
  HUELLA=$("$LAB" ssh "$N" ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f2)
  cat >>"$V" <<F
export PUPITRE_NODO$S='$DIR' PUPITRE_HUELLA$S='$HUELLA'
export PUPITRE_VIRSH_NODO$S='$LAB ssh $N virsh -c qemu:///system' PUPITRE_EN_NODO$S='$LAB ssh $N sudo'
export PUPITRE_CAER_APAGADO$S='$LAB matar $N' PUPITRE_VOLVER_APAGADO$S='for i in \$(seq 180); do $LAB arrancar $N && exit 0; sleep 10; done; exit 1'
export PUPITRE_CAER_RED$S='$LAB red $N cortar' PUPITRE_VOLVER_RED$S='$LAB red $N unir'
export PUPITRE_CAER_SSH$S='$LAB ssh $N sudo systemctl stop sshd-nodo' PUPITRE_VOLVER_SSH$S='$LAB ssh $N sudo systemctl start sshd-nodo'
F
done
echo "Listo. . $V && python3 pruebas/real_segundo_nodo.py && python3 pruebas/real_segundo_nodo_entradas.py"
