//! Entrada HTTP de Pupitre. El destino siempre es el proceso local de Python.
mod archivos;
// Hasta aprobar el reparto de tablas, la escritura solo se compila en pruebas.
#[cfg(test)]
mod escritura;
mod motor;
mod proxy;
mod sesion;
mod xml;

use http_body_util::{BodyExt, Full, combinators::UnsyncBoxBody};
use hyper::{
    Request, Response, StatusCode,
    body::{Bytes, Incoming},
    header::HeaderValue,
    server::conn::http1,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use std::{convert::Infallible, env, net::SocketAddr, path::PathBuf, sync::Arc, time::Duration};
use tokio::net::TcpListener;

type Error = Box<dyn std::error::Error + Send + Sync>;
type Cuerpo = UnsyncBoxBody<Bytes, Error>;
type Respuesta = Response<Cuerpo>;
type Peticion = Request<Incoming>;

struct Portal {
    web: PathBuf,
    python: u16,
    base: Option<PathBuf>,
}
fn texto(estado: StatusCode, tipo: &'static str, t: impl Into<Bytes>) -> Respuesta {
    let mut res = Response::new(Full::new(t.into()).map_err(|e| match e {}).boxed_unsync());
    *res.status_mut() = estado;
    res.headers_mut()
        .insert("content-type", HeaderValue::from_static(tipo));
    res
}
fn error(estado: StatusCode, mensaje: &str) -> Respuesta {
    let mut r = texto(
        estado,
        "application/json; charset=utf-8",
        serde_json::json!({"error":mensaje}).to_string(),
    );
    archivos::cabeceras(&mut r, "no-store");
    r
}
async fn atender(r: Peticion, ip: SocketAddr, p: &Portal) -> Result<Respuesta, Infallible> {
    if !proxy::valida(&r) {
        return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
    }
    if let Some(res) = archivos::servir(&r, &p.web).await {
        return Ok(res);
    }
    if let Some(base) = &p.base
        && let Some(res) = sesion::atender(&r, base).await
    {
        return Ok(res);
    }
    Ok(match proxy::pasar(r, ip.ip(), p.python).await {
        Ok(res) => res,
        Err(_) => error(
            StatusCode::BAD_GATEWAY,
            "El portal de Python no responde. Vuelve a intentarlo en unos segundos.",
        ),
    })
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Error> {
    if let Some(orden) = env::args().nth(1) {
        return match orden.as_str() {
            "xml" => xml::procesar(),
            "motor" => motor::consultar(env::args().skip(2).collect()),
            _ => Err("Orden no válida.".into()),
        };
    }
    let escucha = env::var("VDI_ESCUCHA").unwrap_or_else(|_| "127.0.0.1".into());
    let puerto = env::var("VDI_PUERTO")
        .unwrap_or_else(|_| "8088".into())
        .parse::<u16>()?;
    let python = env::var("PUPITRE_PUERTO_PYTHON")
        .unwrap_or_else(|_| "8089".into())
        .parse::<u16>()?;
    let web = env::var_os("PUPITRE_WEB")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../web"))
        .canonicalize()?;
    if !web.join("index.html").is_file() {
        return Err("No se encuentra la web de Pupitre.".into());
    }
    if env::var("VDI_TLS").is_ok_and(|s| s == "propio")
        || env::var_os("VDI_CERT").is_some()
        || env::var_os("VDI_CLAVE_CERT").is_some()
    {
        return Err("Esta entrada solo admite HTTP. Revisa la configuración de TLS.".into());
    }
    let servidor = TcpListener::bind((escucha.as_str(), puerto)).await?;
    if python == 0 || python == servidor.local_addr()?.port() {
        return Err("Elige otro puerto para Python.".into());
    }
    let base = env::var_os("VDI_DATOS")
        .filter(|p| !p.is_empty())
        .map(|p| PathBuf::from(p).join("portal.db"));
    let portal = Arc::new(Portal { web, python, base });
    println!("Pupitre en http://{}", servidor.local_addr()?);
    loop {
        let (cliente, ip) = servidor.accept().await?;
        let p = portal.clone();
        tokio::spawn(async move {
            let servicio = service_fn(|r| atender(r, ip, &p));
            let _ = http1::Builder::new()
                .timer(TokioTimer::new())
                .header_read_timeout(Duration::from_secs(30))
                .serve_connection(TokioIo::new(cliente), servicio)
                .with_upgrades()
                .await;
        });
    }
}
