"""Graba la pantalla de un escritorio en trozos de vídeo cortos (WebM, VP8), desde el servidor y como un ojo más: no manda teclas ni pide sonido.

A ffmpeg solo le llegan las imágenes que cambian, con la hora a la que llegan: una pantalla quieta no gasta procesador ni disco. Corre con la
prioridad más baja que hay (solo usa lo que sobra) y, si no da abasto, se baja el ritmo. Cada trozo es un archivo completo: si uno se
estropea, los demás se ven igual."""
import asyncio, collections, contextlib, fcntl, functools, json, logging, os, pathlib, re, shutil, socket, subprocess, time
from .emision import Emision

log = logging.getLogger("vdi")
TROZO, ANCHO, ALTO = 120, 1920, 1200                # segundos por archivo; por encima de este tamaño se reduce
MINIMO, ASENTAR, LATIDO = 0.2, 10, 5                # imágenes por segundo a las que se puede llegar a bajar; s que debe durar un trozo antes de cambiar de tamaño; s quietos tras los que se repite la imagen
# VP8: medido con las mismas imágenes, se lee igual que VP9 y gasta el mismo procesador, con 50 MB menos de memoria por escritorio y algo más de disco.
CODEC = ("-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-crf", "30", "-b:v", "2M", "-lag-in-frames", "0", "-g", "9999", "-pix_fmt", "yuv420p")
ENTORNO = {"PATH": "/usr/bin:/bin", "LANG": "C", "MALLOC_ARENA_MAX": "1", "MALLOC_MMAP_THRESHOLD_": "65536", "MALLOC_TRIM_THRESHOLD_": "100000"}


def despacio(*orden):
    """Procesador y disco solo cuando no los quiere nadie más."""
    return [*(("chrt", "-i", "0") if shutil.which("chrt") else ("nice", "-n", "19")), *(("ionice", "-c", "3") if shutil.which("ionice") else ()), *orden]


@functools.cache
def de_fabrica():
    """El ffmpeg de Ubuntu 24.04 no conoce «screen-content-mode» y con ella no arranca. Es una mejora: sin ella también se graba."""
    ayuda = subprocess.run(["ffmpeg", "-v", "error", "-h", "encoder=libvpx"], capture_output=True, text=True, timeout=20, env=ENTORNO, stdin=subprocess.DEVNULL).stdout
    return (*CODEC, "-screen-content-mode", "1") if "-screen-content-mode" in ayuda else CODEC


def disponible():
    """¿Está ffmpeg, con el códec que hace falta?"""
    try:
        return " libvpx " in subprocess.run(["ffmpeg", "-v", "error", "-encoders"], capture_output=True, text=True, timeout=20, env=ENTORNO, stdin=subprocess.DEVNULL).stdout and bool(de_fabrica())        # y queda ya mirado, sin esperar en mitad de un examen
    except (OSError, subprocess.SubprocessError):
        return False


def orden(ancho, alto, ruta, codec=None):
    return despacio("ffmpeg", "-v", "error", "-nostats", "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{ancho}x{alto}", "-framerate", "10", "-probesize", "32", "-analyzeduration", "0",
                    "-use_wallclock_as_timestamps", "1", "-thread_queue_size", "1", "-i", "pipe:0", "-an", "-fps_mode", "passthrough", *(codec or de_fabrica()), "-threads", "1", "-map_metadata", "-1",
                    "-cluster_time_limit", "1000", "-flush_packets", "1", "-f", "webm", "-y", str(ruta))


class Trozo:
    def __init__(self, ancho, alto, fps):
        self.ancho, self.alto, self.fps, self.lento = ancho, alto, fps, False
        self.id = self.ruta = self.proc = None
        self.desde = self.hasta = time.time()
        self.nacido = self.ultima = time.monotonic()
        self.activo = []


class Grabadora(Emision):
    """abrir: da la pantalla. guarda: empieza(trozo) le pone id y ruta; acaba(trozo) lo da por cerrado. limite: hora Unix a la que hay que parar."""
    def __init__(self, abrir, guarda, fps, limite, codec=None):
        super().__init__(abrir)
        self.guarda, self.quiere, self.fps, self.limite, self.codec = guarda, fps, fps, limite, codec
        self.trozo_, self.cerrando, self.fuera, self.fallo = None, set(), asyncio.Event(), ""
        self.vivos = set()                          # trozos con su ffmpeg todavía en marcha
        self.vistos, self.tarde, self.nueva = collections.deque(maxlen=12), 0, True

    def parar(self):
        self.fuera.set()

    def matar(self):
        for x in self.vivos:
            with contextlib.suppress(ProcessLookupError):
                x.proc.kill()

    def _medida(self, w, h):
        super()._medida(w, h)
        self.nueva = True                           # recién cambiada de tamaño está en negro hasta que llega la imagen

    async def correr(self):
        escribe = leyendo = None
        fuera = asyncio.create_task(self.fuera.wait())
        try:
            fd = await asyncio.to_thread(self.abrir)
            if fd is None:
                return
            lee, escribe = await asyncio.open_connection(sock=socket.socket(fileno=fd), limit=2**20)
            async with asyncio.timeout(15):
                await self._saludar(lee, escribe)
            toca = time.monotonic()
            while not self.fuera.is_set() and (queda := self.limite() - time.time()) > 0:
                leyendo = leyendo or asyncio.create_task(self._leer(lee))
                x = self.trozo_
                espera = min(queda, max(0, min(x.nacido + TROZO, x.ultima + LATIDO) - time.monotonic()) if x else 30)
                await asyncio.wait({leyendo, fuera}, timeout=espera, return_when=asyncio.FIRST_COMPLETED)
                if x and time.monotonic() - x.nacido >= TROZO:
                    await self._cortar()
                    await self._imagen()            # el siguiente empieza con la imagen que hay, aunque esté quieta
                if not leyendo.done():
                    if (x := self.trozo_) and time.monotonic() - x.ultima >= LATIDO:
                        await self._mandar(x)       # hace que ffmpeg escriba lo que tiene: si algo se cae, se pierden segundos y no el trozo
                    continue
                caja, leyendo = leyendo.result(), None
                if caja is None:
                    continue
                if caja and not (self.nueva and self.img.getbbox() is None):
                    self.nueva = False
                    await self._imagen(caja)
                toca = max(toca + 1 / self.fps, time.monotonic())
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(fuera), min(max(0, toca - time.monotonic()), max(0, self.limite() - time.time())))
                self._pedir(escribe, 1)
        except (OSError, asyncio.IncompleteReadError, TimeoutError, ValueError) as err:
            log.info("grabación: %r", err)
            self.fallo = self.fallo or "Se ha perdido la imagen del escritorio."
        finally:
            self.viva = False
            for t in (fuera, leyendo):
                if t:
                    t.cancel()
            if escribe:
                escribe.close()
            await self._cortar()
            if self.cerrando:
                await asyncio.wait(self.cerrando)

    def _movido(self, caja):
        """¿Ha pasado algo, o solo parpadea un cursor o cambia un reloj? Lo pequeño que se repite en el mismo sitio no cuenta."""
        x, y, x2, y2 = caja
        if (x2 - x) * (y2 - y) > 0.03 * self.img.width * self.img.height:
            return True
        if any(a <= x and b <= y and x2 <= c and y2 <= d for a, b, c, d in self.vistos):
            return False
        self.vistos.append(caja)
        return True

    async def _imagen(self, caja=None):
        ancho, alto = self.img.size
        if ancho > ANCHO or alto > ALTO:
            k = min(ANCHO / ancho, ALTO / alto)
            ancho, alto = max(2, int(ancho * k)), max(2, int(alto * k))
        x = self.trozo_
        if x and (x.ancho, x.alto) != (ancho, alto):
            if time.monotonic() - x.nacido >= ASENTAR:
                await self._cortar()
                x = None
            else:                                   # quien cambie de tamaño sin parar no llena el servidor de archivos
                ancho, alto = x.ancho, x.alto
        if not x:
            x = await self._abrir(ancho, alto)
        x.hasta = time.time()
        if caja and self._movido(caja) and (not x.activo or int(x.hasta - x.desde) != x.activo[-1]):
            x.activo.append(int(x.hasta - x.desde))
        await self._mandar(x)

    async def _mandar(self, x):
        img, t = self.img, time.monotonic()
        x.ultima = t
        dato = await asyncio.to_thread(lambda: (img if img.size == (x.ancho, x.alto) else img.resize((x.ancho, x.alto))).tobytes())
        try:
            x.proc.stdin.write(dato)
            async with asyncio.timeout(60):
                await x.proc.stdin.drain()
        except (OSError, TimeoutError, ValueError) as err:       # ValueError: asyncio ya había cerrado la tubería
            self.fallo = "El programa que graba se ha parado."
            raise OSError("ffmpeg") from err
        # Lo que tarda en tragar cada imagen dice si da abasto. Dos seguidas tarde: la mitad de imágenes, y queda anotado en el trozo.
        self.tarde = self.tarde + 1 if time.monotonic() - t > 0.8 / self.fps else 0
        if self.tarde >= 2 and self.fps > MINIMO:
            self.fps, self.tarde = max(MINIMO, self.fps / 2), 0
            x.fps, x.lento = self.fps, True

    async def _abrir(self, ancho, alto):
        x = Trozo(ancho, alto, self.fps)
        self.guarda.empieza(x)
        x.proc = await asyncio.create_subprocess_exec(*orden(ancho, alto, x.ruta, self.codec), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=ENTORNO)
        self.vivos.add(x)
        x.proc.stdin.transport.set_write_buffer_limits(0)
        with contextlib.suppress(OSError, ValueError):          # ValueError: ffmpeg ya se ha ido. El tubo normal es de 64 KB: una imagen son miles de idas y venidas
            fcntl.fcntl(x.proc.stdin.transport.get_extra_info("pipe").fileno(), fcntl.F_SETPIPE_SZ, 2**20)
        self.trozo_ = x
        return x

    async def _cortar(self):
        x, self.trozo_ = self.trozo_, None
        if not x:
            return
        x.hasta = min(time.time(), self.limite())
        t = asyncio.create_task(self._cerrar(x))    # aparte: mientras se remata uno, ya se graba el siguiente
        self.cerrando.add(t)
        t.add_done_callback(self.cerrando.discard)
        if not x.lento and self.fps < self.quiere:
            self.fps = min(self.quiere, self.fps * 2)

    async def _cerrar(self, x):
        with contextlib.suppress(OSError, TimeoutError, ValueError):
            if x.proc.returncode is None and self.img.size == (x.ancho, x.alto):    # la última otra vez, para que el vídeo dure hasta el final
                x.proc.stdin.write(await asyncio.to_thread(self.img.tobytes))
            x.proc.stdin.close()
        try:
            _, dicho = await asyncio.wait_for(x.proc.communicate(), 30)
            if dicho:
                log.warning("ffmpeg: %s", dicho[-300:].decode("utf-8", "replace"))
        except TimeoutError:
            x.proc.kill()
            await x.proc.wait()
        self.vivos.discard(x)
        self.guarda.acaba(x)


# Archivos sueltos. Todo esto se llama desde otro hilo.
def ffmpeg(*resto, espera=600):
    subprocess.run(despacio("ffmpeg", "-v", "error", "-nostdin", *map(str, resto)), check=True, timeout=espera, capture_output=True, env=ENTORNO)


def reservar(ruta):
    """Un archivo nuevo, vacío y solo nuestro. ffmpeg escribe encima sin tocar los permisos."""
    os.close(os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def reparar(ruta):
    """Rehace un trozo que se quedó a medias. Devuelve lo que dura y los segundos en los que hay imagen nueva, o None si no se puede leer."""
    ruta = pathlib.Path(ruta)
    nueva = ruta.with_suffix(".rehecho.webm")
    try:
        nueva.unlink(missing_ok=True)
        reservar(nueva)
        ffmpeg("-err_detect", "ignore_err", "-f", "webm", "-i", ruta, "-c", "copy", "-f", "webm", "-y", nueva)
        d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=pts_time", "-of", "json", str(nueva)], capture_output=True, text=True, timeout=120, check=True, env=ENTORNO).stdout)
        t = [float(p["pts_time"]) for p in d["packets"] if "pts_time" in p]
        if not t:
            return None
        nueva.replace(ruta)
        return t[-1], sorted({int(s) for s in t})
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as err:
        log.info("trozo irrecuperable: %s", type(err).__name__)
        return None
    finally:
        nueva.unlink(missing_ok=True)


def unir(trozos, destino):
    """trozos: [(ruta, segundos hasta el siguiente)]. Un solo vídeo para descargar; los huecos se quedan con la última imagen."""
    lista = pathlib.Path(destino).with_suffix(".lista")
    assert all(re.fullmatch(r"[\w./-]+", str(r)) for r, _ in trozos)
    try:
        reservar(lista)
        lista.write_text("ffconcat version 1.0\n" + "".join(f"file '{r}'\nduration {s:.3f}\n" for r, s in trozos))
        ffmpeg("-f", "concat", "-safe", "0", "-i", lista, "-c", "copy", "-f", "webm", "-y", destino)
    finally:
        lista.unlink(missing_ok=True)
