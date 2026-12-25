//! Cuerpos binarios sin cargarlos en memoria ni retener la base: subidas a un archivo provisional y descargas por trozos.
use super::*;
use futures_util::stream::unfold;
use http_body_util::StreamBody;
use hyper::body::{Body, Frame};
use recursos::{Fallo, Res, resolver};
use std::{
    io::{self, BufWriter, Write},
    path::PathBuf,
};
use tokio::{
    io::AsyncWriteExt,
    sync::{Semaphore, mpsc},
    time::Instant,
};

/// Sin recibir nada durante este tiempo, o pasado el máximo en total, se corta la subida.
const SIN_DATOS: Duration = Duration::from_secs(30);
const SUBIDA: Duration = Duration::from_secs(4 * 3600);
/// Lo que se espera a quien ha pausado una descarga.
const PAUSA: Duration = Duration::from_secs(600);
/// Cada descarga ocupa un hilo hasta que acaba. Sin tope, unas cuantas en pausa dejarían sin hilos al resto del portal.
static DESCARGAS: Semaphore = Semaphore::const_new(32);

/// Las tres fases de una subida. La base solo se bloquea en la primera y en la última, y en ambas se comprueban sesión y permisos.
pub(super) struct Subida {
    /// Recibe el tamaño anunciado, o cero si no se sabe. Dice dónde se guarda y cuánto cabe.
    pub autorizar: fn(&mut Contexto<'_>, u64) -> Res<Hueco>,
    /// Con todo recibido y sin bloquear la base. Lo que no devuelva se borra.
    pub preparar: fn(&hyper::Uri, &Hueco, Provisional) -> Res<Vec<Provisional>>,
    /// Vuelve a mirar el estado y apunta los archivos. Si falla, o si falla la transacción, se borran.
    pub confirmar: fn(&mut Contexto<'_>, &[Provisional]) -> Res<Cambio>,
}

pub(super) struct Hueco {
    /// Se crea si falta. Los archivos ya se escriben en su sitio definitivo.
    pub carpeta: PathBuf,
    pub tope: u64,
    pub cuantos: usize,
    pub exceso: &'static str,
    /// Lo que tiene que quedar libre en el disco y qué decir si no queda.
    pub reserva: u64,
    pub lleno: &'static str,
}

/// Un archivo que se borra solo si no se confirma.
pub(super) struct Provisional {
    pub ruta: PathBuf,
    pub nombre: String,
    pub tamano: u64,
    conservar: bool,
}
impl Provisional {
    pub fn crear(carpeta: &Path, nombre: String) -> io::Result<(Self, File)> {
        let ruta = carpeta.join(format!("{:032x}", rand::random::<u128>()));
        let f = File::create_new(&ruta)?;
        let p = Self {
            ruta,
            nombre,
            tamano: 0,
            conservar: false,
        };
        Ok((p, f))
    }
    /// Su nombre en la carpeta, que no tiene nada que ver con el que le puso quien lo sube.
    pub fn archivo(&self) -> String {
        let n = self.ruta.file_name().unwrap_or_default();
        n.to_string_lossy().into_owned()
    }
}
impl Drop for Provisional {
    fn drop(&mut self) {
        if !self.conservar {
            let _ = std::fs::remove_file(&self.ruta);
        }
    }
}

struct Quien {
    uri: hyper::Uri,
    huella: String,
    ip: std::net::IpAddr,
    seguro: bool,
    ruta: Ruta,
}

pub(super) fn crear_carpeta(ruta: &Path) -> io::Result<()> {
    use std::os::unix::fs::DirBuilderExt;
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(ruta)
}

pub(super) fn libre(carpeta: &Path) -> Result<u64, Error> {
    // Solo al compilar para desarrollo: las pruebas no pueden llenar el disco.
    #[cfg(debug_assertions)]
    if let Some(f) = std::env::var_os("VDI_PRUEBA_LIBRE") {
        return Ok(std::fs::read_to_string(f)?.trim().parse()?);
    }
    let x = rustix::fs::statvfs(carpeta)?;
    Ok(x.f_frsize.saturating_mul(x.f_bavail))
}

async fn aparte<T: Send + 'static>(f: impl FnOnce() -> Res<T> + Send + 'static) -> Res<T> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| Fallo::Interno(e.into()))?
}

async fn escribir(cuerpo: &mut hyper::body::Incoming, f: File, hueco: &Hueco) -> Res<u64> {
    let interno = |e: io::Error| Fallo::Interno(e.into());
    let mut f = tokio::io::BufWriter::with_capacity(1 << 18, tokio::fs::File::from_std(f));
    let (fin, mut n) = (Instant::now() + SUBIDA, 0);
    loop {
        let plazo = fin.min(Instant::now() + SIN_DATOS);
        let Ok(trozo) = tokio::time::timeout_at(plazo, cuerpo.frame()).await else {
            return Err(Fallo::Aviso(
                StatusCode::REQUEST_TIMEOUT,
                "La petición ha tardado demasiado.".into(),
            ));
        };
        let Some(trozo) = trozo else { break };
        // Un error aquí es la conexión cortada.
        let Ok(dato) = trozo.map_err(|e| Fallo::Interno(e.into()))?.into_data() else {
            continue;
        };
        n += dato.len() as u64;
        if n > hueco.tope {
            return Err(Fallo::Aviso(
                StatusCode::PAYLOAD_TOO_LARGE,
                hueco.exceso.into(),
            ));
        }
        f.write_all(&dato).await.map_err(interno)?;
    }
    f.flush().await.map_err(interno)?;
    Ok(n)
}

impl PortalSolo {
    fn en_turno<T>(&self, q: &Quien, f: impl FnOnce(&mut Contexto<'_>) -> Res<T>) -> Res<T> {
        let mut estado = self.estado()?;
        let mut motor = estado.motor.clone();
        let mut aula = estado.aula.clone();
        let mut rechazo = None;
        let camino = q.uri.path().split('/').skip(2).collect::<Vec<_>>();
        let Estado { bd, equipos, .. } = &mut *estado;
        let r = bd.a_la_vez(|bd| {
            let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
            let ruta = &q.ruta;
            let ficha_https = self.ficha_https();
            let hecho =
                match self.autorizar(bd, &q.huella, ahora, ruta.rol, false, ruta.personal)? {
                    Ok((cuenta, _)) => f(&mut Contexto {
                        bd,
                        persona: &cuenta.persona,
                        datos: &json!({}),
                        uri: &q.uri,
                        camino: &camino,
                        ahora,
                        huella: &q.huella,
                        ip: q.ip,
                        seguro: q.seguro,
                        ficha_https: ficha_https.as_ref(),
                        fallo_correo: self.fallo_correo(),
                        motor: &mut motor,
                        aula: &mut aula,
                        equipos,
                        temporales: &[],
                        moviendo: &[],
                    }),
                    Err(r) => Err(Fallo::Hecho(Cambio {
                        respuesta: r.unwrap_or_else(pendiente),
                        registro: None,
                    })),
                };
            hecho.map_err(|e| match e {
                Fallo::Interno(e) => e,
                e => {
                    rechazo = Some(e);
                    "Operación denegada.".into()
                }
            })
        });
        if let Some(e) = rechazo {
            return Err(e);
        }
        let v = r?;
        estado.motor = motor;
        estado.aula = aula;
        Ok(v)
    }

    /// Origen y ficha ya están comprobados. Si se corta la conexión, se deja de esperar y lo provisional se borra solo.
    pub(super) async fn recibir(
        self: &Arc<Self>,
        r: Peticion,
        ip: std::net::IpAddr,
        seguro: bool,
        huella: String,
        ruta: Ruta,
        fases: &'static Subida,
    ) -> Respuesta {
        let (partes, mut cuerpo) = r.into_parts();
        let largo = cuerpo.size_hint().lower();
        let quien = Arc::new(Quien {
            uri: partes.uri,
            huella,
            ip,
            seguro,
            ruta,
        });
        let resultado = async {
            let (p, q) = (self.clone(), quien.clone());
            let (hueco, mut archivo, f) = aparte(move || {
                let hueco = p.en_turno(&q, |c| {
                    let h = (fases.autorizar)(c, largo)?;
                    // Con el turno: quien borre después la carpeta la encontrará entera.
                    crear_carpeta(&h.carpeta).map_err(Error::from)?;
                    Ok(h)
                })?;
                if libre(&hueco.carpeta)? < hueco.reserva.saturating_add(largo) {
                    return Err(Fallo::Aviso(
                        StatusCode::INSUFFICIENT_STORAGE,
                        hueco.lleno.into(),
                    ));
                }
                let (a, f) =
                    Provisional::crear(&hueco.carpeta, String::new()).map_err(Error::from)?;
                Ok((hueco, a, f))
            })
            .await?;
            archivo.tamano = escribir(&mut cuerpo, f, &hueco).await?;
            let p = self.clone();
            // Hasta el final en el mismo hilo: aunque ya no espere nadie, o se guarda todo o no queda nada.
            aparte(move || {
                let mut piezas = (fases.preparar)(&quien.uri, &hueco, archivo)?;
                let cambio = p.en_turno(&quien, |c| {
                    let cambio = (fases.confirmar)(c, &piezas)?;
                    if !cambio.respuesta.status().is_success() {
                        return Err(Fallo::Hecho(cambio));
                    }
                    if let Some(m) = &cambio.registro {
                        anotar(c, m)?;
                    }
                    Ok(cambio)
                })?;
                for x in &mut piezas {
                    x.conservar = true;
                }
                Ok(cambio)
            })
            .await
        }
        .await;
        if !cuerpo.is_end_stream() {
            // Quien aún está enviando no leería la respuesta si se cerrara de golpe.
            tokio::spawn(tokio::time::timeout(Duration::from_secs(10), async move {
                while let Some(Ok(_)) = cuerpo.frame().await {}
            }));
        }
        match resolver(resultado) {
            Ok(c) => c.respuesta,
            Err(_) => error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Algo ha fallado en el servidor. Inténtalo de nuevo.",
            ),
        }
    }
}

struct Canal(mpsc::Sender<Option<Bytes>>);
impl Canal {
    fn enviar(&self, x: Option<Bytes>) -> io::Result<()> {
        let envio = async { tokio::time::timeout(PAUSA, self.0.send(x)).await };
        match tokio::runtime::Handle::current().block_on(envio) {
            Ok(Ok(())) => Ok(()),
            _ => Err(io::ErrorKind::BrokenPipe.into()),
        }
    }
}
impl Write for Canal {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        self.enviar(Some(Bytes::copy_from_slice(b)))?;
        Ok(b.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Lo que se va escribiendo en otro hilo, al ritmo de quien descarga. Si falla, la descarga se corta: mejor eso que un archivo a medias que parece bueno.
pub(super) fn por_trozos(
    producir: impl FnOnce(&mut dyn Write) -> io::Result<()> + Send + 'static,
) -> Res<Cuerpo> {
    let turno = DESCARGAS.try_acquire().map_err(|_| {
        Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Hay muchas descargas a la vez. Espera un momento.".into(),
        )
    })?;
    let (envia, recibe) = mpsc::channel(4);
    tokio::task::spawn_blocking(move || {
        let _turno = turno;
        let mut w = BufWriter::with_capacity(1 << 16, Canal(envia));
        if producir(&mut w).and_then(|()| w.flush()).is_ok() {
            let _ = w.get_ref().enviar(None);
        }
        let _ = w.into_parts(); // sin volver a intentar lo que no se pudo enviar
    });
    let trozos = unfold(Some(recibe), |r| async move {
        let mut r = r?;
        match r.recv().await {
            Some(Some(b)) => Some((Ok(Frame::data(b)), Some(r))),
            Some(None) => None,
            None => Some((Err(Error::from("La descarga se ha interrumpido.")), None)),
        }
    });
    Ok(StreamBody::new(trozos).boxed_unsync())
}
