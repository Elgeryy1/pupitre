//! Paso del puerto HTTP al portal cifrado.
use super::{Peticion, Respuesta, archivos, respuesta_raiz, texto};
use hyper::{Method, StatusCode, header, http::uri::Authority};
use percent_encoding::percent_decode_str;
use std::fmt::Write;
use tokio_rustls::rustls::pki_types::ServerName;

fn codificar(salida: &mut String, camino: &[u8]) {
    for &byte in camino {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'/' | b'-' | b'.' | b'_' | b'~') {
            salida.push(char::from(byte));
        } else {
            write!(salida, "%{byte:02X}").unwrap();
        }
    }
}

fn camino_citado(camino: &str) -> String {
    let mut salida = String::with_capacity(camino.len());
    let decodificado = percent_decode_str(camino);
    if let Ok(valido) = decodificado.clone().decode_utf8() {
        codificar(&mut salida, valido.as_bytes());
        return salida;
    }

    // Los escapes que no forman UTF-8 conservan su escritura antes de citar el camino.
    let bytes = decodificado.collect::<Vec<_>>();
    let mut original = camino.as_bytes();
    for tramo in bytes.utf8_chunks() {
        codificar(&mut salida, tramo.valid().as_bytes());
        for _ in tramo.valid().as_bytes() {
            let longitud = if original.starts_with(b"%")
                && original
                    .get(1..3)
                    .is_some_and(|p| p.iter().all(u8::is_ascii_hexdigit))
            {
                3
            } else {
                1
            };
            original = &original[longitud..];
        }
        let longitud = tramo.invalid().len() * 3;
        codificar(&mut salida, &original[..longitud]);
        original = &original[longitud..];
    }
    salida
}

fn respuesta(estado: StatusCode, mensaje: &str) -> Respuesta {
    let mut res = texto(estado, "text/plain; charset=utf-8", mensaje.to_owned());
    archivos::cabeceras(&mut res, "no-store");
    res
}

pub(super) fn responder(
    r: &Peticion,
    nombres: &[String],
    puerto: u16,
    raiz: Option<&[u8]>,
) -> Respuesta {
    let camino = camino_citado(r.uri().path());
    let es_raiz = camino == "/raiz.crt";
    if es_raiz && matches!(*r.method(), Method::GET | Method::HEAD) {
        let mut res = respuesta_raiz(r.method(), raiz);
        archivos::cabeceras(&mut res, "no-store");
        return res;
    }
    if r.method() != Method::GET {
        let mut denegada = respuesta(StatusCode::METHOD_NOT_ALLOWED, "405: Method Not Allowed");
        let metodos = if es_raiz { "GET,HEAD" } else { "GET" };
        denegada
            .headers_mut()
            .insert(header::ALLOW, header::HeaderValue::from_static(metodos));
        return denegada;
    }

    let host = r
        .headers()
        .get(header::HOST)
        .and_then(|v| v.to_str().ok())
        .filter(|v| !v.contains('@'))
        .and_then(|v| v.parse::<Authority>().ok());
    let host = host.as_ref().map(|h| {
        let host = h.host();
        host.strip_prefix('[')
            .and_then(|v| v.strip_suffix(']'))
            .unwrap_or(host)
    });
    let valido = |n: &&String| ServerName::try_from(n.as_str()).is_ok();
    let nombre = host
        .and_then(|h| {
            nombres
                .iter()
                .filter(valido)
                .find(|n| n.eq_ignore_ascii_case(h))
        })
        .or_else(|| nombres.iter().find(valido));
    let Some(nombre) = nombre else {
        return respuesta(StatusCode::NOT_FOUND, "404: Not Found");
    };

    let nombre = if nombre.contains(':') {
        format!("[{nombre}]")
    } else {
        nombre.clone()
    };
    let puerto = if puerto == 443 {
        String::new()
    } else {
        format!(":{puerto}")
    };
    let Ok(destino) = header::HeaderValue::from_str(&format!("https://{nombre}{puerto}{camino}"))
    else {
        return respuesta(StatusCode::NOT_FOUND, "404: Not Found");
    };
    let mut res = texto(
        StatusCode::TEMPORARY_REDIRECT,
        "application/octet-stream",
        "",
    );
    res.headers_mut().insert(header::LOCATION, destino);
    archivos::cabeceras(&mut res, "no-store");
    res
}
