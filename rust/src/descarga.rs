//! Descarga de una dirección que escribe una persona. El servidor está dentro de la red del centro:
//! solo se sale a internet, por https y sin rodeos.
use http_body_util::Empty;
use hyper::{HeaderMap, Request, StatusCode, body::Bytes, body::Incoming, header};
use hyper_util::rt::TokioIo;
use std::{
    io,
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    sync::Arc,
    time::Duration,
};
use tokio::{net::TcpStream, time::timeout};
use tokio_rustls::{
    TlsConnector,
    rustls::{
        ClientConfig, RootCertStore,
        crypto::{CryptoProvider, ring},
        pki_types::ServerName,
    },
};
use url::{Host, ParseError, Url};

const SALTOS: usize = 5;
const FUERA: &str =
    "Esa dirección no es de internet. Usa una pública o sube el archivo desde tu equipo.";
const FORMA: &str = "Escribe una dirección que empiece por https:// y sin usuario ni puerto.";

pub enum Error {
    /// Lo que se le dice a la persona. No sirve de nada insistir.
    Aviso(String),
    Red(io::Error),
}
impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Self::Red(e)
    }
}
impl From<hyper::Error> for Error {
    fn from(e: hyper::Error) -> Self {
        Self::Red(io::Error::other(e))
    }
}
impl From<&str> for Error {
    fn from(m: &str) -> Self {
        Self::Aviso(m.into())
    }
}

fn dentro4(a: Ipv4Addr, red: [u8; 4], bits: u32) -> bool {
    (a.to_bits() ^ Ipv4Addr::from(red).to_bits()) >> (32 - bits) == 0
}
fn dentro6(a: Ipv6Addr, red: &[u16], bits: u32) -> bool {
    let mut s = [0; 8];
    s[..red.len()].copy_from_slice(red);
    (a.to_bits() ^ Ipv6Addr::from(s).to_bits()) >> (128 - bits) == 0
}

/// Solo direcciones de internet. Las IPv6 que esconden una IPv4 dentro se descartan sin más.
pub fn publica(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(a) => {
            matches!(a.octets(), [192, 0, 0, 9 | 10])
                || ![
                    ([0, 0, 0, 0], 8),
                    ([10, 0, 0, 0], 8),
                    ([100, 64, 0, 0], 10),
                    ([127, 0, 0, 0], 8),
                    ([169, 254, 0, 0], 16),
                    ([172, 16, 0, 0], 12),
                    ([192, 0, 0, 0], 24),
                    ([192, 0, 2, 0], 24),
                    ([192, 168, 0, 0], 16),
                    ([198, 18, 0, 0], 15),
                    ([198, 51, 100, 0], 24),
                    ([203, 0, 113, 0], 24),
                    ([224, 0, 0, 0], 3), // multidifusión y lo reservado
                ]
                .iter()
                .any(|&(r, n)| dentro4(a, r, n))
        }
        IpAddr::V6(a) => {
            if let Some(v4) = a.to_ipv4_mapped() {
                return publica(v4.into());
            }
            let especial = dentro6(a, &[0x2001], 23)
                && ![
                    (&[0x2001, 1, 0, 0, 0, 0, 0, 1][..], 128),
                    (&[0x2001, 1, 0, 0, 0, 0, 0, 2], 128),
                    (&[0x2001, 3], 32),
                    (&[0x2001, 4, 0x112], 48),
                    (&[0x2001, 0x20], 28),
                    (&[0x2001, 0x30], 28),
                ]
                .iter()
                .any(|&(r, n)| dentro6(a, r, n));
            dentro6(a, &[0x2000], 3)
                && !especial
                && !dentro6(a, &[0x2001, 0xdb8], 32)
                && !dentro6(a, &[0x2002], 16)
                && !dentro6(a, &[0x3fff], 20)
        }
    }
}

pub fn revisar(url: &str) -> Result<Url, &'static str> {
    revisar_con(url, publica)
}
fn revisar_con(url: &str, vale: fn(IpAddr) -> bool) -> Result<Url, &'static str> {
    let Some((esquema, resto)) = url.split_once("://") else {
        return Err(FORMA);
    };
    if resto.starts_with(['/', '\\'])
        || url.chars().count() > 2000
        || !esquema.eq_ignore_ascii_case("https")
    {
        return Err(FORMA);
    }
    let u = Url::parse(url).map_err(|e| match e {
        ParseError::InvalidIpv4Address => FUERA,
        _ => FORMA,
    })?;
    if u.port().is_some() || !u.username().is_empty() || u.password().is_some() {
        return Err(FORMA);
    }
    match u.host() {
        Some(Host::Domain(_)) => {}
        Some(Host::Ipv4(a)) => {
            // 127.1, 0x7f000001… son direcciones disfrazadas de nombre.
            let sitio = resto.split(['/', '?', '#', '\\']).next().unwrap_or("");
            let sitio = sitio.rsplit('@').next().unwrap_or("");
            let escrita = sitio.split(':').next().unwrap_or("");
            if escrita != a.to_string() || !vale(a.into()) {
                return Err(FUERA);
            }
        }
        Some(Host::Ipv6(a)) if vale(a.into()) => {}
        Some(Host::Ipv6(_)) => return Err(FUERA),
        None => return Err(FORMA),
    }
    Ok(u)
}

#[expect(
    deprecated,
    reason = "ring no tiene intercambio poscuántico, pero ya está en el proyecto y no hay que compilar otra biblioteca en C"
)]
pub fn cifrado() -> Arc<CryptoProvider> {
    Arc::new(ring::default_provider())
}

/// Por dónde se sale. Las pruebas ponen aquí su propio certificado.
#[derive(Clone)]
pub struct Salida {
    puerto: u16,
    tls: Arc<ClientConfig>,
    vale: fn(IpAddr) -> bool,
}
impl Salida {
    pub fn internet() -> Result<Self, Error> {
        let mut raices = RootCertStore::empty();
        raices.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
        Self::con(raices, 443, publica)
    }
    pub fn con(
        raices: RootCertStore,
        puerto: u16,
        vale: fn(IpAddr) -> bool,
    ) -> Result<Self, Error> {
        let tls = ClientConfig::builder_with_provider(cifrado())
            .with_safe_default_protocol_versions()
            .map_err(io::Error::other)?
            .with_root_certificates(raices)
            .with_no_client_auth();
        Ok(Self {
            puerto,
            tls: Arc::new(tls),
            vale,
        })
    }

    /// Se conecta exactamente a la dirección comprobada: cambiar el DNS entre medias no sirve de nada.
    async fn conectar(&self, u: &Url) -> Result<TcpStream, Error> {
        let ips: Vec<_> = match u.host() {
            Some(Host::Ipv4(a)) => vec![(a, self.puerto).into()],
            Some(Host::Ipv6(a)) => vec![(a, self.puerto).into()],
            Some(Host::Domain(n)) => tokio::net::lookup_host((n, self.puerto)).await?.collect(),
            None => return Err(FORMA.into()),
        };
        if ips.is_empty() || !ips.iter().all(|x| (self.vale)(x.ip())) {
            return Err(FUERA.into());
        }
        let mut fallo = io::Error::other("sin direcciones");
        for ip in ips {
            match TcpStream::connect(ip).await {
                Ok(s) => return Ok(s),
                Err(e) => fallo = e,
            }
        }
        Err(fallo.into())
    }

    async fn pedir(&self, u: &Url, desde: i64) -> Result<hyper::Response<Incoming>, Error> {
        let host = u.host_str().ok_or(FORMA)?.to_owned();
        let nombre = ServerName::try_from(host.trim_matches(['[', ']']).to_owned())
            .map_err(io::Error::other)?;
        let tls = TlsConnector::from(self.tls.clone());
        let cable = timeout(Duration::from_secs(20), async {
            Ok::<_, Error>(tls.connect(nombre, self.conectar(u).await?).await?)
        })
        .await
        .map_err(io::Error::from)??;
        let (mut envio, conexion) =
            hyper::client::conn::http1::handshake(TokioIo::new(cable)).await?;
        // Acaba sola cuando se suelta la respuesta.
        tokio::spawn(conexion);
        let camino = &u[url::Position::BeforePath..url::Position::AfterQuery];
        let mut r = Request::get(camino)
            .header(header::HOST, host)
            .header(header::USER_AGENT, "Pupitre")
            .header(header::ACCEPT, "*/*")
            .header(header::ACCEPT_ENCODING, "identity");
        if desde > 0 {
            r = r.header(header::RANGE, format!("bytes={desde}-"));
        }
        let r = r.body(Empty::<Bytes>::new()).map_err(io::Error::other)?;
        Ok(timeout(Duration::from_secs(60), envio.send_request(r))
            .await
            .map_err(io::Error::from)??)
    }

    /// Cada redirección se revisa como si fuera la primera.
    pub async fn abrir(&self, url: &str, desde: i64) -> Result<Bajada, Error> {
        let mut u = revisar_con(url, self.vale)?;
        for _ in 0..=SALTOS {
            let r = self.pedir(&u, desde).await?;
            let cab = |k| r.headers().get(k).map(|v| v.to_str().unwrap_or("?"));
            let estado = r.status();
            if matches!(estado.as_u16(), 301 | 302 | 303 | 307 | 308) {
                let otra = destino_redireccion(r.headers(), &u)?;
                u = revisar_con(otra.as_str(), self.vale)?;
                continue;
            }
            if !matches!(estado, StatusCode::OK | StatusCode::PARTIAL_CONTENT)
                || cab(header::CONTENT_ENCODING).is_some_and(|v| v != "identity")
            {
                return Err(Error::Aviso(format!(
                    "Esa dirección no ofrece el archivo (respuesta {}).",
                    estado.as_u16()
                )));
            }
            let (desde, tam) = if estado == StatusCode::PARTIAL_CONTENT {
                match cab(header::CONTENT_RANGE).and_then(rango) {
                    Some((n, tam)) if n == desde => (desde, tam),
                    _ => return Err("Ese servidor no deja continuar la descarga. Elimina el medio y empieza de nuevo.".into()),
                }
            } else {
                (0, largo_contenido(r.headers()).unwrap_or(0))
            };
            if tam <= 0 {
                return Err("Ese servidor no dice cuánto ocupa el archivo. Descárgalo y súbelo desde tu equipo.".into());
            }
            return Ok(Bajada {
                desde,
                tam,
                cuerpo: r.into_body(),
            });
        }
        Err("Esa dirección da demasiadas vueltas. Usa el enlace directo al archivo.".into())
    }
}

fn destino_redireccion(r: &HeaderMap, base: &Url) -> Result<Url, &'static str> {
    let destino = r
        .get(header::LOCATION)
        .map(|v| v.to_str())
        .transpose()
        .map_err(|_| "Esa dirección lleva a un sitio que no se puede abrir.")?
        .unwrap_or("");
    base.join(destino)
        .map_err(|_| "Esa dirección lleva a un sitio que no se puede abrir.")
}

fn largo_contenido(r: &HeaderMap) -> Option<i64> {
    r.get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .filter(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|v| v.parse::<i64>().ok())
}

/// «bytes 100-199/200»: desde dónde y cuánto ocupa entero.
fn rango(s: &str) -> Option<(i64, i64)> {
    let n = |s: &str| {
        ((1..=15).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit()))
            .then(|| s.parse().ok())?
    };
    let (tramo, tam) = s.strip_prefix("bytes ")?.split_once('/')?;
    let (a, b) = tramo.split_once('-')?;
    n(b)?;
    Some((n(a)?, n(tam)?))
}

pub struct Bajada {
    pub desde: i64,
    pub tam: i64,
    cuerpo: Incoming,
}
impl Bajada {
    /// Lo siguiente que llega, o nada si ya ha terminado.
    pub async fn trozo(&mut self) -> Result<Option<Bytes>, Error> {
        use http_body_util::BodyExt;
        loop {
            match timeout(Duration::from_secs(60), self.cuerpo.frame())
                .await
                .map_err(io::Error::from)?
            {
                None => return Ok(None),
                Some(f) => {
                    if let Ok(d) = f?.into_data() {
                        return Ok(Some(d));
                    }
                }
            }
        }
    }
}

#[cfg(test)]
#[path = "descarga/pruebas.rs"]
mod pruebas;
