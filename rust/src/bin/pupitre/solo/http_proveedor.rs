//! Consultas web a un proveedor de acceso, sin redirecciones ni intermediarios y con tope de tiempo y tamaño.
use super::{Respuesta, StatusCode, ajustes_correo::imprimible, error};
use reqwest::{
    Certificate,
    blocking::Client,
    header::{ACCEPT, AUTHORIZATION, CONTENT_TYPE, HeaderValue},
    redirect::Policy,
};
use std::{
    io::Read,
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr},
    time::Duration,
};
use url::Url;

const TOPE: u64 = 1024 * 1024;
const PLAZO: Duration = Duration::from_secs(10);
const SIN_CONEXION: &str =
    "No se puede hablar con el proveedor de acceso. Inténtalo dentro de un momento.";
const MALA_RESPUESTA: &str = "El proveedor de acceso no ha respondido como se esperaba.";

pub(super) fn analizar(valor: &str, que: &str) -> Result<Url, String> {
    let invalida = || format!("{que} no es válida.");
    if valor.contains(' ')
        || valor.chars().take(1001).count() > 1000
        || !valor.chars().all(imprimible)
    {
        return Err(invalida());
    }
    let (esquema, resto) = valor.split_once("://").ok_or_else(invalida)?;
    let autoridad = resto.split(['/', '?', '#']).next().unwrap_or_default();
    if autoridad.is_empty() || autoridad.contains(['@', '\\']) {
        return Err(invalida());
    }
    let url = Url::parse(valor).map_err(|_| invalida())?;
    if !url.scheme().eq_ignore_ascii_case(esquema) || url.host().is_none() {
        return Err(invalida());
    }
    if url.scheme() == "https" {
        return Ok(url);
    }
    // Url normaliza las direcciones IPv4 abreviadas. HTTP solo admite nodos locales literales.
    let nodo = if let Some(ipv6) = autoridad.strip_prefix('[') {
        ipv6.split(']').next().unwrap_or_default()
    } else {
        autoridad.split(':').next().unwrap_or_default()
    };
    let local = nodo.eq_ignore_ascii_case("localhost")
        || nodo.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback());
    if url.scheme() != "http" || !local {
        return Err(format!("{que} debe empezar por https://"));
    }
    Ok(url)
}

pub(super) fn direccion(valor: &str, que: &str) -> Result<(), String> {
    analizar(valor, que).map(|_| ())
}

/// Lo que acompaña a una consulta. Con formulario, es POST. No se escribe en ningún registro.
#[derive(Default)]
pub(super) struct Envio {
    pub formulario: Option<String>,
    pub autorizacion: Option<String>,
}

fn descargar(valor: &str, ca: &str, envio: &Envio) -> Result<String, &'static str> {
    let url = analizar(valor, "La dirección").map_err(|_| SIN_CONEXION)?;
    let mut cliente = Client::builder().no_proxy().redirect(Policy::none());
    if url.scheme() == "https" && !ca.is_empty() {
        cliente = cliente.tls_built_in_root_certs(false);
        let certificados = Certificate::from_pem_bundle(ca.as_bytes()).map_err(|_| SIN_CONEXION)?;
        if certificados.is_empty() {
            return Err(SIN_CONEXION);
        }
        for certificado in certificados {
            cliente = cliente.add_root_certificate(certificado);
        }
    }
    if url.scheme() == "http" && url.host_str() == Some("localhost") {
        cliente = cliente.resolve_to_addrs(
            "localhost",
            &[
                SocketAddr::new(Ipv4Addr::LOCALHOST.into(), 0),
                SocketAddr::new(Ipv6Addr::LOCALHOST.into(), 0),
            ],
        );
    }
    let cliente = cliente.build().map_err(|_| SIN_CONEXION)?;
    let mut peticion = match &envio.formulario {
        Some(datos) => cliente
            .post(url)
            .header(CONTENT_TYPE, "application/x-www-form-urlencoded")
            .header(ACCEPT, "application/json")
            .body(datos.clone()),
        None => cliente.get(url),
    };
    if let Some(valor) = &envio.autorizacion {
        let mut valor = HeaderValue::from_str(valor).map_err(|_| MALA_RESPUESTA)?;
        valor.set_sensitive(true);
        peticion = peticion.header(AUTHORIZATION, valor);
    }
    let res = peticion.timeout(PLAZO).send().map_err(|_| SIN_CONEXION)?;
    if res.status() != StatusCode::OK || res.content_length().is_some_and(|n| n > TOPE) {
        return Err(MALA_RESPUESTA);
    }
    let mut datos = Vec::new();
    res.take(TOPE + 1)
        .read_to_end(&mut datos)
        .map_err(|_| SIN_CONEXION)?;
    if datos.len() as u64 > TOPE {
        return Err(MALA_RESPUESTA);
    }
    String::from_utf8(datos).map_err(|_| SIN_CONEXION)
}

// El guardado del proveedor invoca esta descarga dentro de spawn_blocking.
pub(super) fn bajar(url: &str, ca: &str) -> Result<String, Respuesta> {
    pedir(url, ca, &Envio::default())
}

pub(super) fn pedir(url: &str, ca: &str, envio: &Envio) -> Result<String, Respuesta> {
    descargar(url, ca, envio).map_err(|mensaje| error(StatusCode::BAD_GATEWAY, mensaje))
}
