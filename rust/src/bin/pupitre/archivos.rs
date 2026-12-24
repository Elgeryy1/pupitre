use super::*;
use futures_util::TryStreamExt;
use http_body_util::StreamBody;
use hyper::{Method, body::Frame};
use percent_encoding::percent_decode_str;
use std::{
    path::{Component, Path},
    time::{SystemTime, UNIX_EPOCH},
};
use tokio::{
    fs::File,
    io::{AsyncReadExt, AsyncSeekExt, SeekFrom},
};
use tokio_util::io::ReaderStream;

const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self'; connect-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'";

pub fn cabeceras(r: &mut Respuesta, cache: &'static str) {
    for (nombre, valor) in [
        ("content-security-policy", CSP),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("x-frame-options", "DENY"),
        ("cross-origin-opener-policy", "same-origin"),
        ("cross-origin-resource-policy", "same-origin"),
        (
            "permissions-policy",
            "camera=(), microphone=(), geolocation=()",
        ),
        ("cache-control", cache),
    ] {
        r.headers_mut()
            .insert(nombre, HeaderValue::from_static(valor));
    }
}

fn tipo(ruta: &Path) -> &'static str {
    match ruta.extension().and_then(|s| s.to_str()) {
        Some("html") => "text/html",
        Some("js" | "mjs") => "text/javascript",
        Some("css") => "text/css",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg" | "jpeg") => "image/jpeg",
        Some("ico") => "image/vnd.microsoft.icon",
        Some("woff2") => "font/woff2",
        Some("woff") => "font/woff",
        Some("wasm") => "application/wasm",
        Some("json" | "map") => "application/json",
        Some("txt") => "text/plain",
        Some("gif") => "image/gif",
        Some("webp") => "image/webp",
        Some("ttf") => "font/ttf",
        _ => "application/octet-stream",
    }
}

pub async fn servir(r: &Peticion, web: &Path) -> Option<Respuesta> {
    let pagina = r.uri().path();
    if !matches!(*r.method(), Method::GET | Method::HEAD) {
        if matches!(pagina, "/ver" | "/rdp" | "/enlace") {
            let mut res = texto(
                StatusCode::METHOD_NOT_ALLOWED,
                "text/plain; charset=utf-8",
                "405: Method Not Allowed",
            );
            res.headers_mut()
                .insert("allow", HeaderValue::from_static("GET,HEAD"));
            cabeceras(&mut res, "no-cache");
            return Some(res);
        }
        return None;
    }
    let ruta = match pagina {
        "/" => "index.html",
        "/consola" | "/enlace" => "consola.html",
        "/ver" => "ver.html",
        "/rdp" => "rdp.html",
        s => s.strip_prefix("/web/")?,
    };
    let mut res = match archivo(r, web, ruta).await {
        Ok(res) => res,
        Err(_) => texto(
            StatusCode::NOT_FOUND,
            "text/plain; charset=utf-8",
            "404: Not Found",
        ),
    };
    cabeceras(&mut res, "no-cache");
    if pagina == "/rdp" {
        let csp = CSP
            .replace("script-src 'self'", "script-src 'self' 'wasm-unsafe-eval'")
            .replace("connect-src 'self'", "connect-src 'self' data:");
        res.headers_mut().insert(
            "content-security-policy",
            HeaderValue::from_str(&csp).expect("La CSP de RDP es una cabecera constante"),
        );
    }
    Some(res)
}

pub(crate) fn rango(s: &str, n: u64) -> Option<(u64, u64)> {
    let (a, b) = s.strip_prefix("bytes=")?.split_once('-')?;
    if a.is_empty() {
        let ultimos = b.parse::<u64>().ok()?.min(n);
        return (ultimos > 0).then_some((n - ultimos, ultimos));
    }
    let inicio = a.parse::<u64>().ok()?;
    let fin = if b.is_empty() {
        n
    } else {
        b.parse::<u64>().ok()?.saturating_add(1).min(n)
    };
    if inicio >= fin {
        return None;
    }
    Some((inicio, fin - inicio))
}

async fn archivo(r: &Peticion, web: &Path, ruta: &str) -> Result<Respuesta, Error> {
    let ruta = percent_decode_str(ruta).decode_utf8()?;
    let relativa = Path::new(ruta.as_ref());
    if !relativa
        .components()
        .all(|c| matches!(c, Component::Normal(_)))
        || ruta.contains('\\')
    {
        return Err("Ruta no válida".into());
    }
    let destino = tokio::fs::canonicalize(web.join(relativa)).await?;
    if !destino.starts_with(web) || !tokio::fs::metadata(&destino).await?.is_file() {
        return Err("Archivo no válido".into());
    }
    enviar(
        r.method(),
        r.headers(),
        File::open(destino).await?,
        tipo(relativa),
    )
    .await
}

/// Un archivo entero o el trozo que se pida, con lo que hace falta para no repetirlo.
pub async fn enviar(
    metodo: &Method,
    cabeceras: &hyper::HeaderMap,
    mut f: File,
    tipo: &'static str,
) -> Result<Respuesta, Error> {
    let info = f.metadata().await?;
    let n = info.len();
    let modificado = info.modified()?;
    let desde = modificado.duration_since(UNIX_EPOCH)?;
    let etiqueta = format!("\"{:x}-{n:x}\"", desde.as_nanos());
    let fecha =
        UNIX_EPOCH + Duration::from_secs(desde.as_secs() + u64::from(desde.subsec_nanos() != 0));
    let cab = |k: &str| cabeceras.get(k)?.to_str().ok();
    let cuando = |k: &str| -> Option<SystemTime> { httpdate::parse_http_date(cab(k)?).ok() };
    let coincide = |s: &str| {
        s.split(',')
            .map(str::trim)
            .any(|x| x == "*" || x == etiqueta)
    };
    if cab("if-match").is_some_and(|s| !coincide(s))
        || cab("if-match").is_none()
            && cuando("if-unmodified-since").is_some_and(|t| t < modificado)
    {
        return Ok(texto(
            StatusCode::PRECONDITION_FAILED,
            "application/octet-stream",
            "",
        ));
    }
    let mut res = texto(StatusCode::OK, tipo, "");
    let h = res.headers_mut();
    h.insert("etag", etiqueta.parse()?);
    h.insert("last-modified", httpdate::fmt_http_date(fecha).parse()?);
    if cab("if-none-match").is_some_and(|s| {
        s.split(',')
            .any(|x| coincide(x.trim().trim_start_matches("W/")))
    }) || cab("if-none-match").is_none()
        && cuando("if-modified-since").is_some_and(|t| t >= modificado)
    {
        *res.status_mut() = StatusCode::NOT_MODIFIED;
        res.headers_mut().remove("content-type");
        return Ok(res);
    }
    let mut largo = n;
    if let Some(s) = cab("range")
        && cuando("if-range").is_none_or(|t| modificado <= t)
    {
        let Some((inicio, cantidad)) = rango(s, n) else {
            *res.status_mut() = StatusCode::RANGE_NOT_SATISFIABLE;
            res.headers_mut()
                .insert("content-range", format!("bytes */{n}").parse()?);
            return Ok(res);
        };
        largo = cantidad;
        *res.status_mut() = StatusCode::PARTIAL_CONTENT;
        res.headers_mut().insert(
            "content-range",
            format!("bytes {inicio}-{}/{n}", inicio + largo - 1).parse()?,
        );
        f.seek(SeekFrom::Start(inicio)).await?;
    }
    res.headers_mut()
        .insert("accept-ranges", HeaderValue::from_static("bytes"));
    res.headers_mut().insert("content-length", largo.into());
    if metodo != Method::HEAD {
        let trozos = ReaderStream::with_capacity(f.take(largo), 65536).map_ok(Frame::data);
        *res.body_mut() = BodyExt::map_err(StreamBody::new(trozos), Error::from).boxed_unsync();
    }
    Ok(res)
}
