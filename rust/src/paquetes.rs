//! Almacén de paquetes: un intermediario HTTP para apt. Solo va a los repositorios de la lista y solo guarda
//! lo que no cambia (los .deb y los índices pedidos por su huella). Lo demás pasa tal cual, así que las firmas no se tocan.
use futures_util::stream::{self, StreamExt};
use http_body_util::{BodyExt, Empty, Full, StreamBody, combinators::UnsyncBoxBody};
use hyper::{
    Method, Request, Response, StatusCode, Uri,
    body::{Bytes, Frame, Incoming},
    header,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    convert::Infallible,
    fs::{self, File},
    io::{self, Write},
    net::{IpAddr, Ipv4Addr, SocketAddr},
    os::unix::fs::{DirBuilderExt, FileExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex, PoisonError, RwLock,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    time::{Duration, SystemTime},
};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::{Semaphore, watch},
    time::timeout,
};

/// Lo que se guarda si administración no dice otra cosa.
pub const SITIOS: [&str; 6] = [
    "deb.debian.org",
    "security.debian.org",
    "archive.ubuntu.com",
    "es.archive.ubuntu.com",
    "security.ubuntu.com",
    "ports.ubuntu.com",
];
const PLAZO: Duration = Duration::from_secs(60);
const CONEXIONES: usize = 200;
const TROZO: usize = 64 << 10;
/// Con menos disco libre que esto no se guarda nada más.
const MARGEN: u64 = 5 << 30;

type Error = Box<dyn std::error::Error + Send + Sync>;
type Cuerpo = UnsyncBoxBody<Bytes, io::Error>;

#[derive(Clone, Default, PartialEq)]
pub struct Reglas {
    pub sitios: Vec<String>,
    /// Bytes.
    pub tope: u64,
}

/// Un nombre de sitio que se puede poner en la lista: un dominio, nunca una dirección ni un nombre de la red de casa.
pub fn sitio_valido(s: &str) -> bool {
    let partes = s.split('.').collect::<Vec<_>>();
    s.len() <= 100
        && partes.len() > 1
        && partes.iter().all(|p| {
            !p.is_empty()
                && !p.starts_with('-')
                && !p.ends_with('-')
                && p.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        })
        && partes
            .last()
            .is_some_and(|p| p.bytes().any(|b| b.is_ascii_lowercase()))
        && !["local", "localhost", "internal", "lan", "home", "arpa"]
            .contains(partes.last().unwrap_or(&""))
}

/// El sitio y la ruta de lo que pide apt, o nada si no se atiende.
fn destino(uri: &Uri, sitios: &[String]) -> Option<(String, String)> {
    if uri.scheme_str() != Some("http")
        || uri.query().is_some()
        || uri.port_u16().is_some_and(|p| p != 80)
        || uri.authority()?.as_str().contains('@')
    {
        return None;
    }
    let sitio = uri.host()?.to_ascii_lowercase();
    let ruta = uri.path();
    // Sin «..» escondido: ni tal cual ni escrito con %.
    let limpia = ruta.len() <= 1024
        && ruta
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/._~+-:%".contains(&b))
        && percent_encoding::percent_decode_str(ruta)
            .decode_utf8()
            .is_ok_and(|r| r.split('/').all(|p| p != "." && p != ".."));
    (limpia && sitios.contains(&sitio)).then(|| (sitio, ruta.to_owned()))
}

/// Lo que no cambia nunca con ese nombre.
fn se_guarda(ruta: &str) -> bool {
    ruta.contains("/pool/") && (ruta.ends_with(".deb") || ruta.ends_with(".udeb"))
        || ruta.contains("/by-hash/SHA256/")
}

fn clave(sitio: &str, ruta: &str) -> String {
    Sha256::digest(format!("{sitio}{ruta}"))
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[derive(Clone, Copy)]
enum Fase {
    Pidiendo,
    /// Lo que ya está escrito, de cuánto.
    Bajando(u64, u64),
    Hecho(u64),
    /// Con qué se contesta a quien aún no ha recibido nada.
    Mal(StatusCode),
}

struct Bajada {
    fase: watch::Sender<Fase>,
    archivo: Mutex<Option<Arc<File>>>,
}

struct Reserva<'a>(&'a AtomicU64, u64);
impl Drop for Reserva<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(self.1, Relaxed);
    }
}

#[derive(Default)]
pub struct Cifras {
    /// Bytes traídos de internet y bytes entregados a los escritorios.
    pub de_fuera: AtomicU64,
    pub servidos: AtomicU64,
    pub aciertos: AtomicU64,
}

pub struct Almacen {
    carpeta: PathBuf,
    pub reglas: RwLock<Reglas>,
    bajando: Mutex<HashMap<String, Arc<Bajada>>>,
    /// Lo que van a pesar las bajadas que aún se están guardando.
    reservado: AtomicU64,
    pub cifras: Cifras,
    /// Solo en las pruebas: todos los sitios son este.
    ensayo: Option<SocketAddr>,
}

fn respuesta(estado: StatusCode, texto: &'static str) -> Response<Cuerpo> {
    let mut r = Response::new(
        Full::new(Bytes::from_static(texto.as_bytes()))
            .map_err(|e: Infallible| match e {})
            .boxed_unsync(),
    );
    *r.status_mut() = estado;
    r
}

impl Almacen {
    pub fn abrir(carpeta: &Path, ensayo: Option<SocketAddr>) -> io::Result<Arc<Self>> {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(carpeta)?;
        // Lo que quedó a medias al cortarse no vale.
        for x in fs::read_dir(carpeta)?.flatten() {
            if x.path().extension().is_some_and(|e| e == "parte") {
                fs::remove_file(x.path())?;
            }
        }
        Ok(Arc::new(Self {
            carpeta: carpeta.to_owned(),
            reglas: Default::default(),
            bajando: Default::default(),
            reservado: Default::default(),
            cifras: Default::default(),
            ensayo,
        }))
    }

    fn reglas(&self) -> Reglas {
        self.reglas
            .read()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    /// Lo guardado, del que hace más que no se pide al más reciente.
    fn guardados(&self) -> io::Result<Vec<(SystemTime, u64, PathBuf)>> {
        let mut l = fs::read_dir(&self.carpeta)?
            .flatten()
            .filter(|x| x.path().extension().is_none())
            .filter_map(|x| {
                let m = x.metadata().ok()?;
                Some((m.modified().ok()?, m.len(), x.path()))
            })
            .collect::<Vec<_>>();
        l.sort();
        Ok(l)
    }

    /// Archivos y bytes guardados.
    pub fn ocupa(&self) -> (usize, u64) {
        let l = self.guardados().unwrap_or_default();
        (l.len(), l.iter().map(|x| x.1).sum())
    }

    /// Quita lo menos usado hasta caber en `tope`.
    pub fn limpiar(&self, tope: u64) -> io::Result<()> {
        let l = self.guardados()?;
        let mut hay: u64 = l.iter().map(|x| x.1).sum();
        for (_, pesa, ruta) in l {
            if hay <= tope {
                break;
            }
            fs::remove_file(ruta)?;
            hay -= pesa;
        }
        Ok(())
    }

    fn libre(&self) -> u64 {
        rustix::fs::statvfs(&self.carpeta).map_or(0, |v| v.f_bavail.saturating_mul(v.f_frsize))
    }

    /// Aparta sitio para una bajada hasta que se suelte, si entre todas caben en el tope y en el disco.
    fn reservar(&self, total: u64, tope: u64) -> Option<Reserva<'_>> {
        let antes = self.reservado.fetch_add(total, Relaxed);
        let reserva = Reserva(&self.reservado, total);
        let juntas = antes.saturating_add(total);
        (juntas <= tope && self.libre() >= MARGEN.saturating_add(juntas)).then_some(reserva)
    }

    /// Pide al repositorio. Los saltos a otro sitio solo se siguen si también está en la lista.
    async fn pedir(
        &self,
        metodo: &Method,
        mut sitio: String,
        mut ruta: String,
        desde: Option<header::HeaderValue>,
    ) -> Result<Response<Incoming>, Error> {
        for _ in 0..4 {
            let direccion = match self.ensayo {
                Some(d) => d,
                // Se conecta a la dirección que se ha mirado: el nombre no se vuelve a preguntar.
                None => timeout(PLAZO, tokio::net::lookup_host((sitio.as_str(), 80)))
                    .await??
                    .find(|d| crate::descarga::publica(d.ip()))
                    .ok_or("sin dirección pública")?,
            };
            let tubo = timeout(PLAZO, TcpStream::connect(direccion)).await??;
            let (mut envio, conexion) =
                hyper::client::conn::http1::handshake(TokioIo::new(tubo)).await?;
            tokio::spawn(conexion);
            let mut p = Request::builder()
                .method(metodo)
                .uri(&ruta)
                .header(header::HOST, &sitio)
                .header(header::USER_AGENT, "Pupitre")
                .body(Empty::<Bytes>::new())?;
            if let Some(v) = &desde {
                p.headers_mut().insert(header::IF_MODIFIED_SINCE, v.clone());
            }
            let r = timeout(PLAZO, envio.send_request(p)).await??;
            if !matches!(r.status().as_u16(), 301 | 302 | 303 | 307 | 308) {
                return Ok(r);
            }
            let a = r
                .headers()
                .get(header::LOCATION)
                .and_then(|v| v.to_str().ok())
                .ok_or("salto sin destino")?;
            let a: Uri = if a.starts_with('/') && !a.starts_with("//") {
                format!("http://{sitio}{a}").parse()?
            } else {
                a.parse()?
            };
            (sitio, ruta) = destino(&a, &self.reglas().sitios).ok_or("salto fuera de la lista")?;
        }
        Err("demasiados saltos".into())
    }

    /// Sin guardar: índices firmados, cabeceras y lo que no cabe.
    async fn pasar(
        self: Arc<Self>,
        metodo: &Method,
        sitio: String,
        ruta: String,
        desde: Option<header::HeaderValue>,
    ) -> Response<Cuerpo> {
        let Ok(r) = self.pedir(metodo, sitio, ruta, desde).await else {
            return respuesta(StatusCode::BAD_GATEWAY, "El repositorio no responde.\n");
        };
        if !matches!(r.status().as_u16(), 200 | 304 | 404) {
            return respuesta(StatusCode::BAD_GATEWAY, "El repositorio ha fallado.\n");
        }
        let (cabeza, cuerpo) = r.into_parts();
        let cuerpo = stream::unfold(cuerpo, |mut c| async {
            match timeout(PLAZO, c.frame()).await {
                Ok(Some(Ok(f))) => Some((Ok(f), c)),
                Ok(None) => None,
                _ => Some((Err(io::ErrorKind::UnexpectedEof.into()), c)),
            }
        });
        let yo = self.clone();
        let cuerpo = cuerpo.inspect(move |f: &io::Result<Frame<Bytes>>| {
            if let Some(d) = f.as_ref().ok().and_then(Frame::data_ref) {
                yo.cifras.de_fuera.fetch_add(d.len() as u64, Relaxed);
                yo.cifras.servidos.fetch_add(d.len() as u64, Relaxed);
            }
        });
        let mut x = Response::new(BodyExt::boxed_unsync(StreamBody::new(Box::pin(cuerpo))));
        *x.status_mut() = cabeza.status;
        for h in [
            header::CONTENT_LENGTH,
            header::LAST_MODIFIED,
            header::CONTENT_TYPE,
        ] {
            if let Some(v) = cabeza.headers.get(&h) {
                x.headers_mut().insert(h, v.clone());
            }
        }
        x
    }

    /// Baja a un archivo aparte y solo al estar entero y ser lo que dice su nombre pasa a su sitio.
    async fn bajar(
        &self,
        sitio: &str,
        ruta: &str,
        nombre: &str,
        b: &Bajada,
        parte: &Path,
    ) -> Result<u64, StatusCode> {
        let mal = StatusCode::BAD_GATEWAY;
        let r = self
            .pedir(&Method::GET, sitio.into(), ruta.into(), None)
            .await
            .map_err(|_| mal)?;
        if r.status() != StatusCode::OK {
            return Err(if r.status() == StatusCode::NOT_FOUND {
                r.status()
            } else {
                mal
            });
        }
        let total: u64 = r
            .headers()
            .get(header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok()?.parse().ok())
            .ok_or(StatusCode::NOT_IMPLEMENTED)?;
        let tope = self.reglas().tope;
        if total > tope / 4 {
            return Err(StatusCode::NOT_IMPLEMENTED); // no cabe: pasa sin guardar
        }
        // Cuentan las que van a la vez: si no, pidiendo muchas juntas se llenaría el disco.
        let Some(_reserva) = self.reservar(total, tope) else {
            return Err(StatusCode::NOT_IMPLEMENTED);
        };
        let mut f = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(parte)
            .map_err(|_| StatusCode::NOT_IMPLEMENTED)?;
        let lee = f.try_clone().map_err(|_| mal)?;
        *b.archivo.lock().unwrap_or_else(PoisonError::into_inner) = Some(Arc::new(lee));
        b.fase.send_replace(Fase::Bajando(0, total));
        let (mut cuerpo, mut hay, mut huella) = (r.into_body(), 0u64, Sha256::new());
        while let Some(trozo) = timeout(PLAZO, cuerpo.frame()).await.map_err(|_| mal)? {
            let Ok(d) = trozo.map_err(|_| mal)?.into_data() else {
                continue;
            };
            hay += d.len() as u64;
            if hay > total {
                return Err(mal);
            }
            f.write_all(&d).map_err(|_| mal)?;
            huella.update(&d);
            self.cifras.de_fuera.fetch_add(d.len() as u64, Relaxed);
            b.fase.send_replace(Fase::Bajando(hay, total));
        }
        if hay != total {
            return Err(mal);
        }
        if let Some((_, dice)) = ruta.split_once("/by-hash/SHA256/") {
            let es: String = huella
                .finalize()
                .iter()
                .map(|x| format!("{x:02x}"))
                .collect();
            if es != dice {
                return Err(mal);
            }
        }
        f.sync_all().map_err(|_| mal)?;
        fs::rename(parte, self.carpeta.join(nombre)).map_err(|_| mal)?;
        Ok(total)
    }

    /// La bajada en marcha de ese archivo, o una nueva: de varios que piden lo mismo, uno solo va a internet.
    fn unirse(self: &Arc<Self>, sitio: &str, ruta: &str, nombre: &str) -> Arc<Bajada> {
        let mut m = self.bajando.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(b) = m.get(nombre) {
            return b.clone();
        }
        let b = Arc::new(Bajada {
            fase: watch::Sender::new(Fase::Pidiendo),
            archivo: Mutex::new(None),
        });
        m.insert(nombre.to_owned(), b.clone());
        let (yo, x) = (self.clone(), b.clone());
        let (sitio, ruta, nombre) = (sitio.to_owned(), ruta.to_owned(), nombre.to_owned());
        // Sigue aunque quien la pidió se vaya: los demás la esperan.
        tokio::spawn(async move {
            let parte = yo.carpeta.join(format!("{nombre}.parte"));
            let fin = yo.bajar(&sitio, &ruta, &nombre, &x, &parte).await;
            yo.bajando
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .remove(&nombre);
            match fin {
                Ok(total) => {
                    let _ = yo.limpiar(yo.reglas().tope);
                    x.fase.send_replace(Fase::Hecho(total));
                }
                Err(e) => {
                    let _ = fs::remove_file(parte);
                    x.fase.send_replace(Fase::Mal(e));
                }
            }
        });
        b
    }

    fn servir(
        self: &Arc<Self>,
        f: Arc<File>,
        total: u64,
        b: Option<Arc<Bajada>>,
    ) -> Response<Cuerpo> {
        let fase = b.as_ref().map(|b| b.fase.subscribe());
        let yo = self.clone();
        let cuerpo = stream::unfold((0u64, fase), move |(va, mut fase)| {
            let (f, yo) = (f.clone(), yo.clone());
            async move {
                if va >= total {
                    return None;
                }
                let hasta = match &mut fase {
                    None => total,
                    Some(fase) => loop {
                        match *fase.borrow_and_update() {
                            Fase::Bajando(hay, _) if hay > va => break hay,
                            Fase::Hecho(hay) => break hay,
                            // La conexión se corta y apt ve que le falta: no hay archivo a medias que valga.
                            Fase::Mal(_) => break 0,
                            _ => (),
                        }
                        if fase.changed().await.is_err() {
                            break 0;
                        }
                    },
                };
                let mut d = vec![0; (hasta.saturating_sub(va) as usize).min(TROZO)];
                match f.read_at(&mut d, va) {
                    Ok(n) if n > 0 => {
                        d.truncate(n);
                        yo.cifras.servidos.fetch_add(n as u64, Relaxed);
                        Some((Ok(Frame::data(Bytes::from(d))), (va + n as u64, fase)))
                    }
                    _ => Some((
                        Err(io::Error::from(io::ErrorKind::UnexpectedEof)),
                        (total, None),
                    )),
                }
            }
        });
        let mut x = Response::new(BodyExt::boxed_unsync(StreamBody::new(Box::pin(cuerpo))));
        x.headers_mut().insert(header::CONTENT_LENGTH, total.into());
        x
    }

    pub async fn responder(self: Arc<Self>, p: Request<Incoming>) -> Response<Cuerpo> {
        if !matches!(*p.method(), Method::GET | Method::HEAD) {
            return respuesta(StatusCode::METHOD_NOT_ALLOWED, "Solo para descargar.\n");
        }
        let reglas = self.reglas();
        let Some((sitio, ruta)) = destino(p.uri(), &reglas.sitios) else {
            return respuesta(StatusCode::FORBIDDEN, "Ese sitio no está en la lista.\n");
        };
        let desde = p.headers().get(header::IF_MODIFIED_SINCE).cloned();
        if p.method() == Method::HEAD || !se_guarda(&ruta) || reglas.tope == 0 {
            return self.pasar(p.method(), sitio, ruta, desde).await;
        }
        let nombre = clave(&sitio, &ruta);
        if let Ok(f) = File::open(self.carpeta.join(&nombre))
            && let Ok(m) = f.metadata()
        {
            // La fecha dice cuándo se pidió por última vez.
            let _ = f.set_modified(SystemTime::now());
            self.cifras.aciertos.fetch_add(1, Relaxed);
            return self.servir(Arc::new(f), m.len(), None);
        }
        let b = self.unirse(&sitio, &ruta, &nombre);
        let mut fase = b.fase.subscribe();
        loop {
            let ahora = *fase.borrow_and_update();
            match ahora {
                Fase::Pidiendo => {
                    if fase.changed().await.is_err() {
                        break;
                    }
                }
                Fase::Bajando(_, total) | Fase::Hecho(total) => {
                    let f = b
                        .archivo
                        .lock()
                        .unwrap_or_else(PoisonError::into_inner)
                        .clone();
                    let Some(f) = f else { break };
                    return self.servir(f, total, Some(b.clone()));
                }
                Fase::Mal(StatusCode::NOT_IMPLEMENTED) => {
                    return self.pasar(p.method(), sitio, ruta, desde).await;
                }
                Fase::Mal(e) => return respuesta(e, "El repositorio no lo ha dado.\n"),
            }
        }
        respuesta(StatusCode::BAD_GATEWAY, "No se ha podido bajar.\n")
    }

    /// Atiende mientras no se suelte la tarea. `red`: de dónde se admiten peticiones.
    pub async fn atender(self: Arc<Self>, puerta: TcpListener, red: (Ipv4Addr, u8)) {
        let plazas = Arc::new(Semaphore::new(CONEXIONES));
        let mut abiertas = tokio::task::JoinSet::new();
        loop {
            while abiertas.try_join_next().is_some() {}
            let Ok((tubo, de)) = puerta.accept().await else {
                tokio::time::sleep(Duration::from_millis(200)).await;
                continue;
            };
            let IpAddr::V4(ip) = de.ip() else { continue };
            let mascara = u32::MAX.checked_shl(32 - u32::from(red.1)).unwrap_or(0);
            if u32::from(ip) & mascara != u32::from(red.0) & mascara {
                continue;
            }
            let Ok(plaza) = plazas.clone().try_acquire_owned() else {
                continue;
            };
            let yo = self.clone();
            abiertas.spawn(async move {
                let servicio = service_fn(|p| {
                    let yo = yo.clone();
                    async { Ok::<_, Infallible>(yo.responder(p).await) }
                });
                let _ = hyper::server::conn::http1::Builder::new()
                    .timer(TokioTimer::new())
                    .header_read_timeout(PLAZO)
                    .serve_connection(TokioIo::new(tubo), servicio)
                    .await;
                drop(plaza);
            });
        }
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn lista() -> Vec<String> {
        SITIOS.map(String::from).to_vec()
    }
    fn va(u: &str) -> bool {
        u.parse().is_ok_and(|u| destino(&u, &lista()).is_some())
    }

    #[test]
    fn solo_los_sitios_de_la_lista() {
        assert!(va(
            "http://deb.debian.org/debian/pool/main/h/hello/hello_1%2b1_amd64.deb"
        ));
        assert!(va("http://DEB.debian.org:80/debian/dists/trixie/InRelease"));
        for u in [
            "http://ejemplo.org/x.deb",
            "http://deb.debian.org.ejemplo.org/x",
            "http://127.0.0.1/x",
            "http://10.77.0.1:8089/api/estado",
            "http://deb.debian.org:8089/x",
            "http://yo@deb.debian.org/x",
            "http://deb.debian.org/a/../../x",
            "http://deb.debian.org/a/%2e%2e/x",
            "http://deb.debian.org/x?y=1",
            "https://deb.debian.org/x",
            "/debian/x",
        ] {
            assert!(!va(u), "{u}");
        }
    }

    #[test]
    fn nombres_de_la_lista() {
        assert!(SITIOS.iter().all(|s| sitio_valido(s)));
        for s in [
            "localhost",
            "10.0.0.1",
            "router.lan",
            "a..b",
            "-a.org",
            "a.org/x",
            "a.org:80",
            "Á.es",
        ] {
            assert!(!sitio_valido(s), "{s}");
        }
    }

    #[test]
    fn solo_se_guarda_lo_que_no_cambia() {
        assert!(se_guarda("/debian/pool/main/a/a.deb"));
        assert!(se_guarda(
            "/debian/dists/x/main/binary-amd64/by-hash/SHA256/ab"
        ));
        for r in [
            "/debian/dists/x/InRelease",
            "/debian/dists/x/main/Packages.xz",
            "/x.deb",
        ] {
            assert!(!se_guarda(r), "{r}");
        }
    }

    #[tokio::test]
    async fn las_bajadas_en_marcha_cuentan_para_el_tope() -> Result<(), Error> {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let fuera = TcpListener::bind("127.0.0.1:0").await?;
        let d = tempfile::tempdir()?;
        let a = Almacen::abrir(d.path(), Some(fuera.local_addr()?))?;
        *a.reglas.write().unwrap_or_else(PoisonError::into_inner) = Reglas {
            sitios: lista(),
            tope: 1600,
        };
        // Un repositorio que dice lo que pesa y no acaba de mandarlo.
        tokio::spawn(async move {
            let mut abiertas = vec![];
            while let Ok((mut t, _)) = fuera.accept().await {
                let _ = t.read(&mut [0; 1024]).await;
                let _ = t
                    .write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 400\r\n\r\n")
                    .await;
                abiertas.push(t);
            }
        });
        let mut guardando = 0;
        for i in 0..6 {
            let ruta = format!("/debian/pool/{i}.deb");
            let b = a.unirse("deb.debian.org", &ruta, &i.to_string());
            let mut fase = b.fase.subscribe();
            loop {
                let ahora = *fase.borrow_and_update();
                match ahora {
                    Fase::Pidiendo => fase.changed().await?,
                    Fase::Bajando(..) => break guardando += 1,
                    _ => break,
                }
            }
        }
        assert_eq!(guardando, 4, "1600 de tope dan para cuatro de 400 a la vez");
        Ok(())
    }

    #[test]
    fn limpiar_quita_lo_menos_usado() -> Result<(), Error> {
        let d = tempfile::tempdir()?;
        fs::write(d.path().join("x.parte"), "a medias")?;
        let a = Almacen::abrir(d.path(), None)?;
        assert!(!d.path().join("x.parte").exists());
        for (n, hace) in [("viejo", 100), ("nuevo", 1), ("medio", 50)] {
            fs::write(d.path().join(n), [0; 10])?;
            File::options()
                .write(true)
                .open(d.path().join(n))?
                .set_modified(SystemTime::now() - Duration::from_secs(hace))?;
        }
        a.limpiar(20)?;
        assert_eq!(a.ocupa(), (2, 20));
        assert!(!d.path().join("viejo").exists());
        Ok(())
    }
}
