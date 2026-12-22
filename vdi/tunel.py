"""Conexión SSH del portal hacia dentro de un escritorio, sin guardar contraseñas ni claves.

El portal ya manda en la máquina por su agente. Con él arranca dentro un servidor SSH aparte, que no toca el de quien la usa ni su carpeta .ssh:
vive en /run/pupitre, solo admite la clave que el portal acaba de inventar (está en su memoria y en ningún disco), solo escucha en la tarjeta
cerrada y desaparece al apagar. Se entra por el mismo paso local que RDP. Todo lo que contesta la máquina es hostil."""
import asyncio, contextlib, logging, re, time
import asyncssh, libvirt
from .almacen import Problema

log = logging.getLogger("vdi")
logging.getLogger("asyncssh").setLevel(logging.WARNING)        # por debajo escribe las órdenes de cada persona
PUERTO, OCIOSO = 10022, 600

ARRANQUE = r"""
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
"""
FALLOS = {"falta": "A este escritorio le falta el servidor SSH. Dentro de él, abre un terminal y escribe: sudo apt install openssh-server",
          "nadie": "Este escritorio no tiene ninguna cuenta de usuario con la que entrar.",
          "tarjeta": "Para el escritorio y vuelve a iniciarlo para poder entrar así.",
          "direccion": "El escritorio aún no tiene lista su red. Espera unos segundos y vuelve a probar.",
          "arranque": "No se ha podido preparar la entrada en este escritorio. Reinícialo y vuelve a probar."}
SIN_AGENTE = "El escritorio no contesta. Espera a que termine de arrancar. Si lo has instalado tú, necesita el paquete qemu-guest-agent."
ESCUCHAN = r"""ss -Hltn | awk '{print $4}' | sort -u | head -80"""


def puertos(salida):
    """Puertos que escuchan, de la salida de ESCUCHAN. La escribe la máquina: se queda solo lo que parece un puerto."""
    res = set()
    for l in salida.decode("ascii", "replace").splitlines():
        m = re.fullmatch(r"\S{1,60}:(\d{1,5})", l.strip())
        if m and 0 < int(m[1]) < 65536 and int(m[1]) != PUERTO:
            res.add(int(m[1]))
    return sorted(res)[:60]


class Tuneles:
    """Una conexión por escritorio, compartida por todo lo que entra en él."""
    def __init__(self, motor, paso_local):
        self.m, self.paso, self.vivos, self.cerrojos, self.usado = motor, paso_local, {}, {}, {}

    async def orden(self, e, script, *args, espera=25):
        """Orden de administración dentro de la máquina. El agente atiende de una en una y el portal también lo usa: se insiste un poco."""
        for vez in range(6):
            try:
                r = await asyncio.to_thread(self.m.orden, e["uuid"], "/bin/sh", ["-c", script, "pupitre", *map(str, args)], espera)
                break
            except (libvirt.libvirtError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
                if vez == 5:
                    raise Problema(SIN_AGENTE, 409)
                await asyncio.sleep(1)
        if not r:
            raise Problema(SIN_AGENTE, 409)
        return r[1]

    async def puertos(self, e):
        return puertos(await self.orden(e, ESCUCHAN, espera=8))

    async def conectar(self, e):
        """Conexión abierta (asyncssh.SSHClientConnection) como la persona que usa el escritorio."""
        i, de = e["id"], (e["uuid"], e["generacion"], e["encendido"])
        async with self.cerrojos.setdefault(i, asyncio.Lock()):
            c, antes = self.vivos.get(i, (None, None))
            if not c or antes != de or c.is_closed():
                if c:
                    c.close()
                if e["so"].startswith("win"):
                    raise Problema("Esto solo funciona con escritorios Linux. En Windows, usa el escritorio remoto.", 409)
                c = await self._abrir(e)
                self.vivos[i] = c, de
            self.usado[i] = time.monotonic()
            return c

    async def _abrir(self, e):
        clave = asyncssh.generate_private_key("ssh-ed25519")
        dijo = (await self.orden(e, ARRANQUE, clave.export_public_key().decode().strip(), PUERTO)).decode("ascii", "replace").strip()
        m = re.fullmatch(r"ok ([a-z_][a-z0-9_.-]{0,31}) (ssh-ed25519 [A-Za-z0-9+/=]{40,200})", dijo.rsplit("\n", 1)[-1])
        if not m:
            raise Problema(FALLOS.get(dijo.rsplit("\n", 1)[-1], FALLOS["arranque"]), 409)
        try:
            suya = asyncssh.import_public_key(m[2])
            async with self.paso(e, PUERTO) as puerto:
                return await asyncssh.connect("127.0.0.1", puerto, username=m[1], client_keys=[clave], known_hosts=([suya], [], []), config=None, agent_path=None,
                                              preferred_auth="publickey", compression_algs=None, connect_timeout=15, login_timeout=15, keepalive_interval=20, keepalive_count_max=3)
        except (OSError, asyncssh.Error, ValueError, TimeoutError) as err:
            log.info("entrada a %s: %s", e["id"], type(err).__name__)
            raise Problema(FALLOS["arranque"], 409)

    def cerrar(self, i):
        c, _ = self.vivos.pop(i, (None, None))
        self.usado.pop(i, None)
        if c:
            c.close()

    def olvidar(self, i):
        self.cerrar(i)
        self.cerrojos.pop(i, None)

    def repasar(self, en_uso):
        """Cierra lo que ya no usa nadie. en_uso: identificadores que no se tocan."""
        for i in list(self.vivos):
            if self.vivos[i][0].is_closed() or i not in en_uso and time.monotonic() - self.usado.get(i, 0) > OCIOSO:
                self.cerrar(i)
