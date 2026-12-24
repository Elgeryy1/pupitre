use super::*;
use hyper::{HeaderMap, Method, Version, client::conn::http1, header, upgrade};
use std::net::{IpAddr, Ipv4Addr};
use std::path::PathBuf;
use tokio::{
    io::{AsyncRead, AsyncWrite, copy_bidirectional},
    net::{TcpStream, UnixStream},
    time::timeout,
};

/// A quién se pasan las peticiones: al Python de la misma máquina o, en contenedores, al enchufe del portal.
pub(super) enum Destino {
    Python(u16),
    Enchufe(PathBuf),
}
impl Destino {
    pub fn sin_respuesta(&self) -> &'static str {
        match self {
            Self::Python(_) => {
                "El portal de Python no responde. Vuelve a intentarlo en unos segundos."
            }
            Self::Enchufe(_) => "El portal no responde. Vuelve a intentarlo en unos segundos.",
        }
    }
}

fn conexion(h: &HeaderMap) -> impl Iterator<Item = &str> {
    h.get_all(header::CONNECTION)
        .iter()
        .flat_map(|v| v.to_str().unwrap_or_default().split(','))
        .map(str::trim)
}

fn websocket(r: &Peticion) -> bool {
    r.method() == Method::GET
        && r.headers()
            .get(header::UPGRADE)
            .is_some_and(|v| v.as_bytes().eq_ignore_ascii_case(b"websocket"))
        && conexion(r.headers()).any(|x| x.eq_ignore_ascii_case("upgrade"))
}

pub fn valida(r: &Peticion) -> bool {
    let h = r.headers();
    let Some(host) = h.get(header::HOST).and_then(|v| v.to_str().ok()) else {
        return false;
    };
    if host.contains('@')
        || host.parse::<hyper::http::uri::Authority>().is_err()
        || r.uri().authority().is_some()
        || r.uri().scheme().is_some()
        || !r.uri().path().starts_with('/')
        || r.method() == Method::CONNECT
        || r.uri().to_string().len() > 8190
    {
        return false;
    }
    for campo in [
        "host",
        "origin",
        "upgrade",
        "authorization",
        "content-length",
        "x-pupitre-sesion",
        "sec-fetch-site",
        "sec-fetch-mode",
    ] {
        if h.get_all(campo).iter().count() > 1 {
            return false;
        }
    }
    // No se admite pedir al proxy que retire Origin, Cookie ni otra cabecera de seguridad.
    if conexion(h).any(|x| {
        !matches!(
            x.to_ascii_lowercase().as_str(),
            "close" | "keep-alive" | "upgrade" | "te" | ""
        )
    }) {
        return false;
    }
    if h.contains_key(header::UPGRADE)
        && (!websocket(r)
            || h.contains_key(header::TRANSFER_ENCODING)
            || h.get(header::CONTENT_LENGTH).is_some_and(|v| v != "0"))
    {
        return false;
    }
    h.iter()
        .all(|(k, v)| k.as_str().len() + v.as_bytes().len() <= 8190)
}

fn limpiar(h: &mut HeaderMap, ws: bool) {
    let nombres: Vec<_> = conexion(h).map(str::to_owned).collect();
    for nombre in nombres {
        h.remove(nombre);
    }
    for nombre in [
        "connection",
        "keep-alive",
        "proxy-connection",
        "proxy-authorization",
        "proxy-authenticate",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    ] {
        h.remove(nombre);
    }
    if ws {
        h.insert(header::CONNECTION, HeaderValue::from_static("Upgrade"));
        h.insert(header::UPGRADE, HeaderValue::from_static("websocket"));
    }
}

async fn saludar(
    socket: impl AsyncRead + AsyncWrite + Unpin + Send + 'static,
) -> Result<http1::SendRequest<Incoming>, Error> {
    let (emisor, conexion) = http1::handshake(TokioIo::new(socket)).await?;
    tokio::spawn(async move {
        let _ = conexion.with_upgrades().await;
    });
    Ok(emisor)
}

pub async fn pasar(
    mut r: Peticion,
    ip: IpAddr,
    destino: &Destino,
    seguro: bool,
) -> Result<Respuesta, Error> {
    let ws = websocket(&r);
    let navegador = ws.then(|| upgrade::on(&mut r));
    let h = r.headers_mut();
    limpiar(h, ws);
    let falsas: Vec<_> = h
        .keys()
        .filter(|k| k.as_str().starts_with("x-forwarded-"))
        .cloned()
        .collect();
    for k in falsas {
        h.remove(k);
    }
    for k in [
        "forwarded",
        "x-real-ip",
        "x-original-url",
        "x-rewrite-url",
        "x-original-host",
        "x-forwarded",
    ] {
        h.remove(k);
    }
    h.insert("x-forwarded-for", ip.to_canonical().to_string().parse()?);
    h.insert(
        "x-forwarded-proto",
        HeaderValue::from_static(if seguro { "https" } else { "http" }),
    );
    *r.version_mut() = Version::HTTP_11;
    // Un destino fijo y una conexión nueva por petición. No se repite una escritura si cae el de detrás.
    let plazo = Duration::from_secs(5);
    let mut emisor = match destino {
        Destino::Python(puerto) => {
            let s = timeout(plazo, TcpStream::connect((Ipv4Addr::LOCALHOST, *puerto))).await??;
            s.set_nodelay(true)?;
            saludar(s).await?
        }
        Destino::Enchufe(ruta) => {
            saludar(timeout(plazo, UnixStream::connect(ruta)).await??).await?
        }
    };
    // Hyper transmite ambos cuerpos conforme el otro extremo admite datos.
    let mut res = emisor.send_request(r).await?;
    let cambia = res.status() == StatusCode::SWITCHING_PROTOCOLS;
    if cambia {
        let cliente = navegador.ok_or("Cambio de protocolo no solicitado")?;
        if !res
            .headers()
            .get(header::UPGRADE)
            .is_some_and(|v| v.as_bytes().eq_ignore_ascii_case(b"websocket"))
        {
            return Err("Protocolo inesperado".into());
        }
        let servidor = upgrade::on(&mut res);
        tokio::spawn(async move {
            if let Ok((a, b)) = tokio::try_join!(cliente, servidor) {
                let _ = copy_bidirectional(&mut TokioIo::new(a), &mut TokioIo::new(b)).await;
            }
        });
    }
    limpiar(res.headers_mut(), cambia);
    Ok(res.map(|c| c.map_err(Error::from).boxed_unsync()))
}
