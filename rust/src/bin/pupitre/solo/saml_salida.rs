//! Un proveedor SAML pide cerrar la sesión de alguien. Solo si viene firmado por él, para este portal y a tiempo.
use super::{
    Value,
    claves_firma::Publica,
    saml_respuesta::{ASERCION, PROTOCOLO, claves, instante},
    xml_firma::{DS, Nodo, algoritmo, en_base64},
};
use flate2::read::DeflateDecoder;
use std::io::Read;

const TOPE: u64 = 100_000;

pub(super) struct Pide {
    pub id: String,
    pub nombre: String,
    /// Sin ninguna, son todas las de esa persona.
    pub sesiones: Vec<String>,
    pub estado: Option<String>,
}

fn descifrar(v: &str) -> Option<String> {
    let v = v.replace('+', " ");
    let v = percent_encoding::percent_decode_str(&v)
        .decode_utf8()
        .ok()?;
    Some(v.into_owned())
}

/// Cada campo una vez como mucho, tal como llegó: es lo que está firmado.
fn campo<'a>(consulta: &'a str, nombre: &str) -> Option<Option<&'a str>> {
    let mut hay = consulta
        .split('&')
        .map(|x| x.split_once('=').unwrap_or((x, "")))
        .filter(|(k, _)| descifrar(k).is_none_or(|k| k == nombre));
    match (hay.next(), hay.next()) {
        (None, _) => Some(None),
        (Some((k, v)), None) if k == nombre => Some(Some(v)),
        _ => None, // repetido o con el nombre disfrazado
    }
}

fn firmada(consulta: &str, claves: &[Publica]) -> Option<()> {
    let mut firmado = format!("SAMLRequest={}", campo(consulta, "SAMLRequest")??);
    if let Some(v) = campo(consulta, "RelayState")? {
        firmado += &format!("&RelayState={v}");
    }
    let cual = campo(consulta, "SigAlg")??;
    firmado += &format!("&SigAlg={cual}");
    let algoritmo = algoritmo(&descifrar(cual)?)?;
    let firma = en_base64(&descifrar(campo(consulta, "Signature")??)?)?;
    claves
        .iter()
        .any(|k| k.firma_vale(algoritmo, firmado.as_bytes(), &firma))
        .then_some(())
}

pub(super) fn leer(cfg: &Value, vuelta: &str, consulta: &str, ahora: i64) -> Option<Pide> {
    if campo(consulta, "SAMLResponse")?.is_some() {
        return None;
    }
    firmada(consulta, &claves(cfg))?;
    let mensaje = en_base64(&descifrar(campo(consulta, "SAMLRequest")??)?)?;
    let mut crudo = Vec::new();
    DeflateDecoder::new(mensaje.as_slice())
        .take(TOPE + 1)
        .read_to_end(&mut crudo)
        .ok()?;
    if crudo.len() as u64 > TOPE {
        return None;
    }
    let raiz = Nodo::leer(&crudo)?;
    let emisor = cfg["idp"]["entityId"].as_str().filter(|s| !s.is_empty())?;
    let bien = raiz.es(PROTOCOLO, "LogoutRequest")
        && raiz.atributo("Version") == Some("2.0")
        && raiz.ordenado(&[
            (ASERCION, "Issuer", 0, 1),
            (DS, "Signature", 0, 1),
            (PROTOCOLO, "Extensions", 0, 1),
            (ASERCION, "NameID", 1, 1),
            (PROTOCOLO, "SessionIndex", 0, 100),
        ])
        && raiz
            .uno(ASERCION, "Issuer")
            .is_none_or(|n| n.texto().is_some_and(|t| t == emisor))
        // Va firmada: sin destino, otra web podría reenviar aquí la que recibió ella.
        && raiz.atributo("Destination") == Some(format!("{vuelta}/salida").as_str())
        && match raiz.atributo("NotOnOrAfter") {
            Some(s) => ahora < instante(s)?,
            None => true,
        };
    if !bien {
        return None;
    }
    Some(Pide {
        id: raiz.atributo("ID").filter(|s| !s.is_empty())?.to_owned(),
        nombre: raiz
            .uno(ASERCION, "NameID")?
            .texto()
            .filter(|s| !s.is_empty())?,
        sesiones: raiz
            .todos(PROTOCOLO, "SessionIndex")
            .map(Nodo::texto)
            .collect::<Option<_>>()?,
        estado: match campo(consulta, "RelayState")? {
            Some(v) => Some(descifrar(v)?),
            None => None,
        },
    })
}
