//! Graba la pantalla de un escritorio en trozos de vídeo cortos (WebM, VP8), como un ojo más: no manda teclas ni pide sonido.
//! A ffmpeg solo le llegan las imágenes que cambian, con la hora a la que llegan: una pantalla quieta no gasta procesador ni disco.
//! Corre con la prioridad más baja que hay y, si no da abasto, se baja el ritmo. Cada trozo es un archivo completo.
use super::{ciclo::Clave, *};
use pupitre::emision::{Caja, Cambio as Novedad, Imagen, Pantalla};
use std::{
    collections::VecDeque,
    io::{self, Read, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::OnceLock,
};
use tokio::{
    sync::{mpsc, watch},
    task::{JoinSet, spawn_blocking},
};

/// Lo que dura cada archivo.
const TROZO: Duration = Duration::from_secs(120);
/// Por encima de este tamaño se reduce.
const ANCHO: u32 = 1920;
const ALTO: u32 = 1200;
/// Imágenes por segundo a las que se puede llegar a bajar.
const MINIMO: f64 = 0.2;
/// Lo que debe durar un trozo antes de cambiar de tamaño.
const ASENTAR: Duration = Duration::from_secs(10);
/// Quieta este rato, se repite la imagen.
const LATIDO: Duration = Duration::from_secs(5);
/// VP8: se lee igual que VP9 y gasta el mismo procesador, con 50 MB menos de memoria por escritorio y algo más de disco.
const CODEC: [&str; 20] = [
    "-c:v",
    "libvpx",
    "-deadline",
    "realtime",
    "-cpu-used",
    "8",
    "-crf",
    "30",
    "-b:v",
    "2M",
    "-lag-in-frames",
    "0",
    "-g",
    "9999",
    "-pix_fmt",
    "yuv420p",
    "-threads",
    "1",
    "-map_metadata",
    "-1",
];

/// Procesador y disco solo cuando no los quiere nadie más.
fn despacio(programa: &str) -> Command {
    let hay = |p: &str| {
        ["/usr/bin", "/bin"]
            .iter()
            .any(|d| Path::new(d).join(p).is_file())
    };
    let mut orden: Vec<&str> = if hay("chrt") {
        vec!["chrt", "-i", "0"]
    } else {
        vec!["nice", "-n", "19"]
    };
    if hay("ionice") {
        orden.extend(["ionice", "-c", "3"]);
    }
    orden.push(programa);
    let mut c = limpio(orden[0]);
    c.args(&orden[1..]);
    c
}
fn limpio(programa: &str) -> Command {
    let mut c = Command::new(programa);
    c.env_clear()
        .envs([
            ("PATH", "/usr/bin:/bin"),
            ("LANG", "C"),
            ("MALLOC_ARENA_MAX", "1"),
            ("MALLOC_MMAP_THRESHOLD_", "65536"),
            ("MALLOC_TRIM_THRESHOLD_", "100000"),
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    c
}
/// Si ha terminado bien. Pasado el plazo, se corta.
fn esperar(p: &mut Child, plazo: Duration) -> io::Result<bool> {
    let fin = Instant::now() + plazo;
    loop {
        if let Some(r) = p.try_wait()? {
            return Ok(r.success());
        }
        if Instant::now() >= fin {
            p.kill()?;
            p.wait()?;
            return Ok(false);
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}
/// Lo que contesta un programa que termina bien.
fn salida(mut c: Command, plazo: Duration) -> Result<String, Error> {
    let mut p = c.stdout(Stdio::piped()).spawn()?;
    let mut tubo = p.stdout.take().ok_or("Falta la salida.")?;
    let lee = std::thread::spawn(move || {
        let mut s = String::new();
        tubo.read_to_string(&mut s).map(|_| s)
    });
    if !esperar(&mut p, plazo)? {
        return Err("El programa ha fallado.".into());
    }
    Ok(lee.join().map_err(|_| "El programa ha fallado.")??)
}
fn ffmpeg(plazo: u64, args: impl FnOnce(&mut Command)) -> Result<(), Error> {
    let mut c = despacio("ffmpeg");
    c.args(["-v", "error", "-nostdin"]);
    args(&mut c);
    if !esperar(&mut c.spawn()?, Duration::from_secs(plazo))? {
        return Err("ffmpeg ha fallado.".into());
    }
    Ok(())
}

/// El ffmpeg de Ubuntu 24.04 no conoce «screen-content-mode» y con ella no arranca. Es una mejora: sin ella también se graba.
fn con_pantalla() -> bool {
    static SABE: OnceLock<bool> = OnceLock::new();
    *SABE.get_or_init(|| {
        let mut c = limpio("ffmpeg");
        c.args(["-v", "error", "-h", "encoder=libvpx"]);
        salida(c, Duration::from_secs(20)).is_ok_and(|s| s.contains("-screen-content-mode"))
    })
}
/// ¿Está ffmpeg, con el códec que hace falta?
pub(super) fn disponible() -> bool {
    let mut c = limpio("ffmpeg");
    c.args(["-v", "error", "-encoders"]);
    let hay = salida(c, Duration::from_secs(20)).is_ok_and(|s| s.contains(" libvpx "));
    if hay {
        con_pantalla(); // queda ya mirado, sin esperar en mitad de un examen
    }
    hay
}

/// Un archivo nuevo, vacío y solo nuestro. ffmpeg escribe encima sin tocar los permisos.
pub(super) fn reservar(ruta: &Path) -> io::Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    File::options()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(ruta)
        .map(drop)
}
/// Rehace un trozo que se quedó a medias. Devuelve lo que dura y los segundos en los que hay imagen nueva.
pub(super) fn reparar(ruta: &Path) -> Result<(f64, Vec<i64>), Error> {
    let nueva = ruta.with_extension("rehecho.webm");
    let _ = std::fs::remove_file(&nueva);
    let hecho = (|| {
        reservar(&nueva)?;
        ffmpeg(600, |c| {
            c.args(["-err_detect", "ignore_err", "-f", "webm", "-i"])
                .arg(ruta)
                .args(["-c", "copy", "-f", "webm", "-y"])
                .arg(&nueva);
        })?;
        let mut c = limpio("ffprobe");
        c.args([
            "-v",
            "error",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "json",
        ])
        .arg(&nueva);
        let d: Value = serde_json::from_str(&salida(c, Duration::from_secs(120))?)?;
        let t: Vec<f64> = d["packets"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|p| p["pts_time"].as_str()?.parse().ok())
            .collect();
        let dura = *t.last().ok_or("El trozo está vacío.")?;
        std::fs::rename(&nueva, ruta)?;
        let mut activo: Vec<_> = t.iter().map(|s| *s as i64).collect();
        activo.sort();
        activo.dedup();
        Ok((dura, activo))
    })();
    let _ = std::fs::remove_file(&nueva);
    hecho
}
/// Un solo vídeo para descargar con los trozos de la carpeta y los segundos que hay de cada uno al siguiente.
pub(super) fn unir(carpeta: &Path, trozos: &[(String, f64)], destino: &Path) -> Result<(), Error> {
    let lista = destino.with_extension("lista");
    let hecho = (|| {
        let mut texto = "ffconcat version 1.0\n".to_owned();
        for (nombre, s) in trozos {
            if !nombre
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'.')
            {
                return Err("Nombre de trozo no válido.".into());
            }
            texto += &format!("file '{nombre}'\nduration {s:.3}\n");
        }
        reservar(&lista)?;
        std::fs::write(&lista, texto)?;
        ffmpeg(600, |c| {
            c.current_dir(carpeta)
                .args(["-f", "concat", "-safe", "0", "-i"])
                .arg(&lista)
                .args(["-c", "copy", "-f", "webm", "-y"])
                .arg(destino);
        })
    })();
    let _ = std::fs::remove_file(&lista);
    hecho
}

/// Hasta cuándo se graba. `fuera`: se deja ya.
#[derive(Clone, Copy, PartialEq)]
pub(super) struct Orden {
    pub fuera: bool,
    pub limite: f64,
}
struct Trozo {
    id: i64,
    ruta: PathBuf,
    ancho: u32,
    alto: u32,
    fps: f64,
    lento: bool,
    desde: f64,
    hasta: f64,
    nacido: Instant,
    ultima: Instant,
    /// Los segundos en los que ha pasado algo.
    activo: Vec<i64>,
    proc: Child,
    tubo: Option<ChildStdin>,
}
struct Grabadora {
    portal: Arc<PortalSolo>,
    video: Arc<video::Videos>,
    clave: Clave,
    persona: i64,
    quiere: f64,
    fps: f64,
    orden: watch::Receiver<Orden>,
    img: Option<Arc<Imagen>>,
    trozo: Option<Trozo>,
    cerrando: JoinSet<()>,
    /// Los últimos cambios pequeños.
    vistos: VecDeque<Caja>,
    tarde: u32,
}
type Llega = io::Result<(Arc<Imagen>, Option<Caja>)>;

pub(super) fn empezar(
    portal: &Arc<PortalSolo>,
    video: Arc<video::Videos>,
    clave: Clave,
    persona: i64,
    uuid: String,
    fps: f64,
    orden: watch::Receiver<Orden>,
) {
    let mut g = Grabadora {
        portal: portal.clone(),
        video,
        clave,
        persona,
        quiere: fps,
        fps,
        orden,
        img: None,
        trozo: None,
        cerrando: JoinSet::new(),
        vistos: VecDeque::new(),
        tarde: 0,
    };
    tokio::spawn(async move {
        let hecho = g.correr(uuid).await;
        g.cortar();
        while g.cerrando.join_next().await.is_some() {}
        let _ = spawn_blocking(move || {
            if video::termina(&g.portal, &g.clave, hecho.err()).is_err() {
                eprintln!("No se ha podido apuntar el final de una grabación.");
            }
        })
        .await;
    });
}

const PERDIDA: &str = "Se ha perdido la imagen del escritorio.";
const PARADO: &str = "El programa que graba se ha parado.";
const DISCO: &str = "No se ha podido escribir en el disco.";

impl Grabadora {
    async fn correr(&mut self, uuid: String) -> Result<(), &'static str> {
        let puente = self.portal.puente.clone();
        let abierta = spawn_blocking(move || puente.grafico(&uuid, None, "").map(Result::ok)).await;
        let Some(fd) = abierta.map_err(|_| PERDIDA)?.map_err(|_| PERDIDA)? else {
            return Ok(());
        };
        let espera = Duration::from_secs(15);
        let pantalla = Pantalla::abrir(fd, espera).await.map_err(|_| PERDIDA)?;
        // Lee aparte: dejar una lectura a medias perdería el hilo de lo que manda la máquina.
        let (avisa, mut llega) = mpsc::channel(1);
        let (sigue, turno) = mpsc::channel(1);
        let mut lector = JoinSet::new();
        lector.spawn(leer(pantalla, avisa, turno));
        let mut toca = Instant::now();
        let (mut nueva, mut medida) = (true, (0, 0));
        loop {
            let o = *self.orden.borrow_and_update();
            let queda = o.limite - segundos().map_err(|_| PERDIDA)?;
            if o.fuera || queda <= 0. {
                return Ok(());
            }
            let espera = self.trozo.as_ref().map_or(Duration::from_secs(30), |x| {
                (x.nacido + TROZO)
                    .min(x.ultima + LATIDO)
                    .saturating_duration_since(Instant::now())
            });
            let espera = espera.min(Duration::from_secs_f64(queda.min(3600.)));
            let nuevo: Option<Option<Llega>> = tokio::select! {
                r = llega.recv() => Some(r),
                () = tokio::time::sleep(espera) => None,
                r = self.orden.changed() => {
                    if r.is_err() {
                        return Ok(());
                    }
                    None
                }
            };
            if self
                .trozo
                .as_ref()
                .is_some_and(|x| x.nacido.elapsed() >= TROZO)
            {
                self.cortar();
                self.imagen(None).await?; // el siguiente empieza con la imagen que hay, aunque esté quieta
            }
            let Some(nuevo) = nuevo else {
                // Hace que ffmpeg escriba lo que tiene: si algo se cae, se pierden segundos y no el trozo.
                if self
                    .trozo
                    .as_ref()
                    .is_some_and(|x| x.ultima.elapsed() >= LATIDO)
                {
                    self.mandar().await?;
                }
                continue;
            };
            let Some(Ok((img, caja))) = nuevo else {
                return Err(PERDIDA);
            };
            // Recién cambiada de tamaño está en negro hasta que llega la imagen.
            if medida != (img.ancho, img.alto) {
                medida = (img.ancho, img.alto);
                nueva = true;
            }
            let vale = caja.is_some() && !(nueva && img.rgb.iter().all(|b| *b == 0));
            self.img = Some(img);
            if vale {
                nueva = false;
                self.imagen(caja).await?;
            }
            toca = (toca + Duration::from_secs_f64(1. / self.fps)).max(Instant::now());
            loop {
                let o = *self.orden.borrow_and_update();
                let queda = o.limite - segundos().map_err(|_| PERDIDA)?;
                let falta = toca.saturating_duration_since(Instant::now());
                if o.fuera || queda <= 0. || falta.is_zero() {
                    break;
                }
                let falta = falta.min(Duration::from_secs_f64(queda));
                tokio::select! {
                    () = tokio::time::sleep(falta) => {}
                    r = self.orden.changed() => if r.is_err() { return Ok(()) },
                }
            }
            if sigue.send(()).await.is_err() {
                return Err(PERDIDA);
            }
        }
    }

    /// ¿Ha pasado algo, o solo parpadea un cursor o cambia un reloj? Lo pequeño que se repite en el mismo sitio no cuenta.
    fn movido(&mut self, c: Caja, img: &Imagen) -> bool {
        let area = (c.fin_x - c.x) * (c.fin_y - c.y);
        if area as f64 > 0.03 * f64::from(img.ancho) * f64::from(img.alto) {
            return true;
        }
        let ya = |v: &Caja| v.x <= c.x && v.y <= c.y && c.fin_x <= v.fin_x && c.fin_y <= v.fin_y;
        if self.vistos.iter().any(ya) {
            return false;
        }
        if self.vistos.len() == 12 {
            self.vistos.pop_front();
        }
        self.vistos.push_back(c);
        true
    }

    async fn imagen(&mut self, caja: Option<Caja>) -> Result<(), &'static str> {
        let Some(img) = self.img.clone() else {
            return Ok(());
        };
        let (mut ancho, mut alto) = (u32::from(img.ancho), u32::from(img.alto));
        if ancho > ANCHO || alto > ALTO {
            let k = (f64::from(ANCHO) / f64::from(ancho)).min(f64::from(ALTO) / f64::from(alto));
            let menor = |n: u32| ((f64::from(n) * k) as u32).max(2);
            (ancho, alto) = (menor(ancho), menor(alto));
        }
        // Quien cambie de tamaño sin parar no llena el servidor de archivos.
        if self
            .trozo
            .as_ref()
            .is_some_and(|x| (x.ancho, x.alto) != (ancho, alto) && x.nacido.elapsed() >= ASENTAR)
        {
            self.cortar();
        }
        if self.trozo.is_none() {
            self.abrir(ancho, alto).await?;
        }
        let movido = caja.is_some_and(|c| self.movido(c, &img));
        let ahora = segundos().map_err(|_| PERDIDA)?;
        if let Some(x) = &mut self.trozo {
            x.hasta = ahora;
            let s = (x.hasta - x.desde) as i64;
            if movido && x.activo.last() != Some(&s) {
                x.activo.push(s);
            }
        }
        self.mandar().await
    }

    async fn mandar(&mut self) -> Result<(), &'static str> {
        let (Some(img), Some(x)) = (self.img.clone(), &mut self.trozo) else {
            return Ok(());
        };
        let t = Instant::now();
        x.ultima = t;
        let tubo = x.tubo.take().ok_or(PARADO)?;
        let medida = (x.ancho, x.alto);
        let mut escribe = spawn_blocking(move || escribir(tubo, &img, medida));
        let hecho = match tokio::time::timeout(Duration::from_secs(60), &mut escribe).await {
            Ok(r) => r,
            Err(_) => {
                let _ = x.proc.kill();
                escribe.await
            }
        };
        x.tubo = Some(hecho.map_err(|_| PARADO)?.map_err(|_| PARADO)?);
        // Lo que tarda en tragar cada imagen dice si da abasto. Dos seguidas tarde: la mitad de imágenes, y queda anotado en el trozo.
        let tarde = t.elapsed().as_secs_f64() > 0.8 / self.fps;
        self.tarde = if tarde { self.tarde + 1 } else { 0 };
        if self.tarde >= 2 && self.fps > MINIMO {
            self.fps = (self.fps / 2.).max(MINIMO);
            self.tarde = 0;
            (x.fps, x.lento) = (self.fps, true);
            self.ritmo();
        }
        Ok(())
    }
    /// El ritmo que se ve en el panel.
    fn ritmo(&self) {
        if let Ok(mut m) = self.video.marcha()
            && let Some(g) = m.activas.get_mut(&self.clave)
        {
            g.fps = self.fps;
        }
    }

    async fn abrir(&mut self, ancho: u32, alto: u32) -> Result<(), &'static str> {
        let (portal, clave) = (self.portal.clone(), self.clave.clone());
        let (persona, fps) = (self.persona, self.fps);
        let abierto = spawn_blocking(move || -> Result<Trozo, Error> {
            let (id, desde, ruta) = video::empieza(&portal, &clave, persona, fps)?;
            let mut c = despacio("ffmpeg");
            c.args([
                "-v",
                "error",
                "-nostats",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-video_size",
            ])
            .arg(format!("{ancho}x{alto}"))
            .args([
                "-framerate",
                "10",
                "-probesize",
                "32",
                "-analyzeduration",
                "0",
                "-use_wallclock_as_timestamps",
                "1",
                "-thread_queue_size",
                "1",
                "-i",
                "pipe:0",
                "-an",
                "-fps_mode",
                "passthrough",
            ])
            .args(CODEC);
            if con_pantalla() {
                c.args(["-screen-content-mode", "1"]);
            }
            c.args([
                "-cluster_time_limit",
                "1000",
                "-flush_packets",
                "1",
                "-f",
                "webm",
                "-y",
            ])
            .arg(&ruta)
            .stdin(Stdio::piped());
            let hecho = c.spawn();
            let Ok(mut proc) = hecho else {
                video::acaba(&portal, id, &ruta, (desde, fps, &[]), false)?;
                return Err("No se ha podido iniciar ffmpeg.".into());
            };
            let ahora = Instant::now();
            Ok(Trozo {
                id,
                ruta,
                ancho,
                alto,
                fps,
                lento: false,
                desde,
                hasta: desde,
                nacido: ahora,
                ultima: ahora,
                activo: vec![],
                tubo: proc.stdin.take(),
                proc,
            })
        })
        .await;
        self.trozo = Some(abierto.map_err(|_| DISCO)?.map_err(|_| DISCO)?);
        Ok(())
    }

    /// Remata el trozo aparte: mientras, ya se graba el siguiente.
    fn cortar(&mut self) {
        let Some(mut x) = self.trozo.take() else {
            return;
        };
        x.hasta = segundos()
            .unwrap_or(x.hasta)
            .min(self.orden.borrow().limite);
        if !x.lento && self.fps < self.quiere {
            self.fps = (self.fps * 2.).min(self.quiere);
            self.ritmo();
        }
        let (portal, img) = (self.portal.clone(), self.img.clone());
        self.cerrando.spawn_blocking(move || {
            // La última otra vez, para que el vídeo dure hasta el final.
            let medida = (x.ancho, x.alto);
            let escribe = x.tubo.take().map(|tubo| {
                std::thread::spawn(move || {
                    if let Some(i) = img.filter(|i| (i.ancho.into(), i.alto.into()) == medida) {
                        let _ = escribir(tubo, &i, medida);
                    }
                })
            });
            let bien = esperar(&mut x.proc, Duration::from_secs(30)).unwrap_or(false);
            if let Some(h) = escribe {
                let _ = h.join();
            }
            if video::acaba(&portal, x.id, &x.ruta, (x.hasta, x.fps, &x.activo), bien).is_err() {
                eprintln!("No se ha podido guardar un trozo de una grabación.");
            }
        });
    }
}

fn escribir(mut tubo: ChildStdin, i: &Imagen, (w, h): (u32, u32)) -> io::Result<ChildStdin> {
    let (ancho, alto) = (u32::from(i.ancho), u32::from(i.alto));
    if (ancho, alto) == (w, h) {
        tubo.write_all(&i.rgb)?;
    } else {
        let vista = image::ImageBuffer::<image::Rgb<u8>, &[u8]>::from_raw(ancho, alto, &i.rgb[..])
            .ok_or_else(|| io::Error::other("medida"))?;
        let otra = image::imageops::resize(&vista, w, h, image::imageops::FilterType::CatmullRom);
        tubo.write_all(&otra)?;
    }
    Ok(tubo)
}

/// Pide cada imagen cuando le dan turno.
async fn leer(mut p: Pantalla, avisa: mpsc::Sender<Llega>, mut turno: mpsc::Receiver<()>) {
    loop {
        let r = match p.leer().await {
            Ok(Novedad::Otro) => continue,
            Ok(Novedad::Quieto) => Ok((p.copia(), None)),
            Ok(Novedad::Recuadro(c)) => Ok((p.copia(), Some(c))),
            Err(e) => Err(e),
        };
        let mal = r.is_err();
        if avisa.send(r).await.is_err() || mal || turno.recv().await.is_none() {
            return;
        }
        if let Err(e) = p.pedir(true).await {
            let _ = avisa.send(Err(e)).await;
            return;
        }
    }
}
