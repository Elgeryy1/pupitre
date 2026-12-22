"""Servidor SSH del portal: ssh -p PUERTO <escritorio>@portal. Comprueba quién es por su clave pública y reenvía a dentro del escritorio.

asyncssh trae un reenvío hecho, pero no devuelve el código de salida ni el tamaño de la ventana: por eso los dos extremos se unen aquí."""
import asyncio, collections, contextlib, logging, os, re, time, unicodedata
import asyncssh
from .almacen import Problema

log = logging.getLogger("vdi")
TOTAL, POR_IP, POR_PERSONA, CANALES = 300, 120, 20, 60
AQUI = ("localhost", "127.0.0.1", "::1", "")


def sencillo(nombre):
    """Nombre de un escritorio como se escribe en una orden: «Mi web (1)» es mi-web-1."""
    t = unicodedata.normalize("NFKD", nombre.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def leer_clave(texto):
    """(clave limpia, huella, comentario) de lo que ha pegado alguien."""
    t = texto.strip() if isinstance(texto, str) and len(texto) <= 20000 else ""
    if "PRIVATE KEY" in t or t.startswith("PuTTY-User-Key-File"):
        raise Problema("Eso es la clave privada: no se la des a nadie, tampoco a Pupitre. Pega la otra, la del archivo que acaba en .pub.")
    if not t or "\n" in t and not t.startswith("---- BEGIN SSH2") or "\0" in t:
        raise Problema("Pega la clave pública entera, en una sola línea. Empieza por «ssh-ed25519» o «ssh-rsa».")
    try:
        k = asyncssh.import_public_key(t)
    except (asyncssh.KeyImportError, ValueError):
        raise Problema("Eso no parece una clave pública. Copia la línea entera del archivo que acaba en .pub.")
    tipo = k.get_algorithm()
    if tipo == "ssh-rsa" and k.pyca_key.key_size < 3072 or tipo not in ("ssh-rsa", "ssh-ed25519", "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com") and not tipo.startswith("ecdsa-sha2-nistp"):
        raise Problema("Esa clave es de un tipo antiguo o demasiado corta. Crea una nueva con: ssh-keygen -t ed25519")
    return " ".join(k.export_public_key().decode().split()[:2]), k.get_fingerprint(), re.sub(r"[^\w@.+ -]", "", k.get_comment() or "", flags=re.ASCII)[:40]


def clave_propia(ruta):
    """Clave con la que el portal se da a conocer. Se crea una vez: si cambiara, los programas de todo el mundo avisarían de un engaño."""
    if not ruta.exists():
        aparte = ruta.with_name(ruta.name + ".nueva")
        with os.fdopen(os.open(aparte, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(asyncssh.generate_private_key("ssh-ed25519", "pupitre").export_private_key())
            f.flush()
            os.fsync(f.fileno())
        aparte.replace(ruta)
    return asyncssh.read_private_key(str(ruta))


class Dentro(asyncssh.SSHClientSession):
    """El extremo de la máquina."""
    def __init__(self, fuera):
        self.fuera, self.fin = fuera, None

    def data_received(self, data, datatype):
        with contextlib.suppress(OSError, BrokenPipeError):
            self.fuera.canal.write(data, datatype)

    def eof_received(self):
        with contextlib.suppress(OSError, BrokenPipeError):
            self.fuera.canal.write_eof()
        return True

    def pause_writing(self): self.fuera.canal.pause_reading()
    def resume_writing(self): self.fuera.otro and self.fuera.canal.resume_reading()       # asyncssh avisa también al abrir, antes de que haya a quién dárselo
    def exit_status_received(self, status): self.fin = lambda c: c.exit(status & 0xffffffff)
    def exit_signal_received(self, signal, core_dumped, msg, lang): self.fin = lambda c: c.exit_with_signal(signal, core_dumped)

    def connection_lost(self, exc):
        with contextlib.suppress(OSError, BrokenPipeError, asyncssh.Error):
            (self.fin or (lambda c: c.exit(255)))(self.fuera.canal)


class Fuera(asyncssh.SSHServerSession):
    """El extremo de la persona. Lo que llega antes de que la máquina conteste se guarda, y se deja de leer."""
    def __init__(self, entrada):
        self.entrada, self.canal, self.otro, self.tarea, self.antes, self.acabado = entrada, None, None, None, [], False

    def connection_made(self, chan): self.canal = chan
    def pty_requested(self, term_type, term_size, term_modes): return True
    def shell_requested(self): return True
    def exec_requested(self, command): return True
    def subsystem_requested(self, subsystem): return subsystem == "sftp"

    def session_started(self):
        self.tarea = asyncio.create_task(self.unir())

    async def unir(self):
        c = self.canal
        try:
            maquina = await self.entrada.entrar()
            self.otro, _ = await maquina.create_session(lambda: Dentro(self), c.get_command(), subsystem=c.get_subsystem(), env=dict(c.get_environment()), encoding=None,
                                                        request_pty=bool(c.get_terminal_type()), term_type=c.get_terminal_type(), term_size=c.get_terminal_size(), term_modes=c.get_terminal_modes())
            for dato in self.antes:
                self.otro.write(dato)
            self.antes.clear()
            c.resume_reading()
            if self.acabado:
                self.otro.write_eof()
        except (Problema, OSError, asyncssh.Error) as err:
            if not isinstance(err, Problema):
                log.info("entrada por ssh: %s", type(err).__name__)
            with contextlib.suppress(OSError):
                texto = str(err) if isinstance(err, Problema) else "El escritorio no contesta. Vuelve a probar en un momento."
                c.write_stderr(("Pupitre: " + texto + "\n").replace("\n", "\r\n").encode())
                c.exit(1)

    def data_received(self, data, datatype):
        if self.otro:
            self.otro.write(data)
        else:
            self.antes.append(data)
            self.canal.pause_reading()          # aquí y no antes: asyncssh vuelve a leer por su cuenta al empezar la sesión

    def eof_received(self):
        self.acabado = True
        if self.otro:
            self.otro.write_eof()
        return True

    def pause_writing(self): self.otro and self.otro.pause_reading()
    def resume_writing(self): self.otro and self.otro.resume_reading()

    def terminal_size_changed(self, *medidas): self.otro and self.otro.change_terminal_size(*medidas)
    def signal_received(self, signal): self.otro and self.otro.send_signal(signal)

    def break_received(self, msec):
        if self.otro:
            self.otro.send_break(msec)
        return bool(self.otro)

    def connection_lost(self, exc):
        if self.otro:
            self.otro.close()
        elif self.tarea:
            self.tarea.cancel()


class Entrada(asyncssh.SSHServer):
    """Una conexión que llega. «casa» es la parte «entradas»: quien sabe de permisos."""
    def __init__(self, puerta):
        self.puerta, self.casa, self.persona, self.clave, self.probada = puerta, puerta.casa, None, None, None
        self.ip, self.vida, self.cerrojo, self.dentro, self.fallada = "", None, asyncio.Lock(), None, False

    def connection_made(self, conn):
        self.conn, self.ip = conn, str(conn.get_extra_info("peername", ("",))[0])
        if self.puerta.frenada(self.ip) or len(self.puerta.vivas) >= TOTAL or sum(x.ip == self.ip for x in self.puerta.vivas) >= POR_IP:
            return conn.abort()
        self.puerta.vivas.add(self)

    def connection_lost(self, exc):
        self.puerta.vivas.discard(self)
        if self.fallada and not self.persona:
            self.puerta.fallo(self.ip)
        if self.vida:
            self.vida.cancel()

    def begin_auth(self, username): return True
    def public_key_auth_supported(self): return True

    def validate_public_key(self, username, key):
        self.probada = self.casa.de_clave(key.get_fingerprint())
        self.fallada = self.fallada or not self.probada
        return bool(self.probada)

    def auth_completed(self):
        # asyncssh vuelve a preguntar por la clave al comprobar su firma: la última probada es la que ha firmado.
        self.clave, self.persona = self.probada
        self.destino = self.conn.get_extra_info("username")
        if sum(x.persona is not None and x.persona["id"] == self.persona["id"] for x in self.puerta.vivas) > POR_PERSONA:
            self.conn.disconnect(asyncssh.DISC_TOO_MANY_CONNECTIONS, "Tienes demasiadas conexiones abiertas.")

    async def entrar(self):
        """Conexión hacia dentro. La primera vez comprueba el permiso, lo apunta y se queda vigilando."""
        async with self.cerrojo:
            if self.vida and self.vida.done():
                raise Problema("Se ha retirado el permiso.", 403)
            if not self.dentro:
                self.dentro = await self.casa.escritorio_ssh(self)
                listo = asyncio.get_running_loop().create_future()
                self.vida = asyncio.create_task(self.casa.vigilar_ssh(self, self.dentro, listo))
                try:
                    await listo
                except Problema:
                    self.dentro = None
                    raise
            return await self.casa.tuneles.conectar(self.dentro)

    def session_requested(self):
        return Fuera(self) if len(self.canales()) <= CANALES else False

    def canales(self):
        return getattr(self.conn, "_channels", ())

    async def _tunel(self, puerto):
        try:
            maquina = await self.entrar()
        except Problema as err:
            raise asyncssh.ChannelOpenError(asyncssh.OPEN_ADMINISTRATIVELY_PROHIBITED, str(err))
        return await self.conn.forward_tunneled_connection(maquina, "localhost", puerto)

    def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
        if dest_host.lower() not in AQUI and dest_host.lower() != self.destino.lower() or not 0 < dest_port < 65536:
            raise asyncssh.ChannelOpenError(asyncssh.OPEN_ADMINISTRATIVELY_PROHIBITED, "Los tuneles solo llegan al propio escritorio: usa localhost")
        if len(self.canales()) > CANALES:
            raise asyncssh.ChannelOpenError(asyncssh.OPEN_RESOURCE_SHORTAGE, "Demasiados tuneles a la vez")
        return self._tunel(dest_port)

    # Nada que abra puertos en el portal ni llegue a sus archivos.
    def server_requested(self, listen_host, listen_port): return False
    def unix_connection_requested(self, dest_path): return False
    def unix_server_requested(self, listen_path): return False
    def tun_requested(self, unit): return False
    def tap_requested(self, unit): return False


class Puerta:
    def __init__(self, casa):
        self.casa, self.vivas, self.fallos, self.oye, self.huella = casa, set(), {}, None, None

    # Adivinar una clave es imposible; el freno es para que nadie tenga al portal ocupado. Un aula entera puede llegar desde una sola dirección.
    def fallo(self, ip):
        if len(self.fallos) > 2000:
            self.fallos.clear()
        self.fallos.setdefault(ip, collections.deque(maxlen=60)).append(time.monotonic())

    def frenada(self, ip):
        l = self.fallos.get(ip, ())
        return len(l) == 60 and time.monotonic() - l[0] < 60

    async def abrir(self, donde, puerto, ruta):
        clave = await asyncio.to_thread(clave_propia, ruta)
        self.huella = clave.get_fingerprint()
        self.oye = await asyncssh.listen(donde, puerto, server_factory=lambda: Entrada(self), server_host_keys=[clave], config=None, encoding=None, line_editor=False, agent_forwarding=False,
                                         x11_forwarding=False, compression_algs=None, login_timeout=20, max_auth_tries=8, max_sessions=20, keepalive_interval=20, keepalive_count_max=3,
                                         server_version="Pupitre", allow_scp=False, sftp_factory=None)

    async def cerrar(self):
        if self.oye:
            self.oye.close()
            self.oye = None
        for x in list(self.vivas):
            x.conn.close()
