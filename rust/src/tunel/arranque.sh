
S=$(command -v sshd || echo /usr/sbin/sshd); [ -x "$S" ] || { echo falta; exit 0; }
U=$(awk -F: '$3>=1000 && $3<60000 && $7 !~ /(nologin|false)$/ {print $1; exit}' /etc/passwd); [ -n "$U" ] || { echo nadie; exit 0; }
T=$(grep -l '^52:55:00' /sys/class/net/*/address | head -1 | cut -d/ -f5); [ -n "$T" ] || { echo tarjeta; exit 0; }
n=0; while :; do
  IP=$(ip -4 -o addr show dev "$T" | awk '{sub("/.*", "", $4); print $4; exit}'); [ -n "$IP" ] && break
  n=$((n+1)); [ $n -gt 20 ] && { echo direccion; exit 0; }; sleep 0.5
done
D=/run/pupitre; umask 077; mkdir -p $D /run/sshd; chmod 755 $D /run/sshd
[ -s $D/host ] || ssh-keygen -q -t ed25519 -N '' -C '' -f $D/host </dev/null
printf '%s\n' "$1" > $D/claves.n; chmod 644 $D/claves.n; mv $D/claves.n $D/claves
cat > $D/sshd.n <<FIN
Port $2
ListenAddress $IP
HostKey $D/host
PidFile none
AuthorizedKeysFile $D/claves
AllowUsers $U
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
UsePAM yes
AllowAgentForwarding no
AllowStreamLocalForwarding no
AllowTcpForwarding local
PermitOpen localhost:*
GatewayPorts no
X11Forwarding no
PermitTunnel no
PermitUserEnvironment no
MaxSessions 100
AcceptEnv LANG LC_*
PrintMotd no
Subsystem sftp internal-sftp
FIN
if ! cmp -s $D/sshd.n $D/sshd || ! systemctl -q is-active pupitre-ssh; then
  mv $D/sshd.n $D/sshd; systemctl -q stop pupitre-ssh 2>/dev/null; systemctl -q reset-failed pupitre-ssh 2>/dev/null
  systemd-run --quiet --collect --unit=pupitre-ssh -p KillMode=process "$S" -D -e -f $D/sshd || { echo arranque; exit 0; }
  n=0; while ! ss -Hltn "sport = :$2" | grep -q .; do n=$((n+1)); [ $n -gt 30 ] && { echo arranque; exit 0; }; sleep 0.2; done
fi
echo "ok $U $(cut -d' ' -f1,2 $D/host.pub)"
