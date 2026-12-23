//! Metadatos de un proveedor SAML sin resolver referencias ni cargar recursos XML.
use super::{Respuesta, StatusCode, Value, error, http_proveedor, json};
use base64ct::{Base64, Encoding};
use x509_cert::{Certificate, der::Decode};
use xml::{
    attribute::OwnedAttribute,
    name::OwnedName,
    reader::{ParserConfig, XmlEvent},
};

const METADATOS: &str = "urn:oasis:names:tc:SAML:2.0:metadata";
const PROTOCOLO: &str = "urn:oasis:names:tc:SAML:2.0:protocol";
const FIRMA: &str = "http://www.w3.org/2000/09/xmldsig#";
const REDIRECCION: &str = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect";
const TOPE: usize = 1024 * 1024;
const INVALIDO: &str = "Los metadatos del proveedor no son válidos.";
const INCOMPLETO: &str =
    "En los metadatos falta el nombre del proveedor, su dirección de entrada o su certificado.";
const CERT_INVALIDO: &str = "El certificado que aparece en los metadatos no se puede leer.";

#[derive(Default)]
struct Idp {
    entidad: String,
    entrada: Option<String>,
    salida: Option<String>,
    certificados: Vec<String>,
}

enum Nivel {
    Grupo,
    Entidad(String),
    Proveedor(Idp),
    Clave,
    Info,
    Datos,
    Certificado(String),
    Otro,
}

fn atributo<'a>(atributos: &'a [OwnedAttribute], nombre: &str) -> Option<&'a str> {
    atributos
        .iter()
        .find(|a| a.name.local_name == nombre && a.name.prefix.is_none())
        .map(|a| a.value.as_str())
}

fn abrir(padre: Option<&mut Nivel>, nombre: &OwnedName, atributos: &[OwnedAttribute]) -> Nivel {
    use Nivel::*;
    let atributo = |clave| atributo(atributos, clave);
    match (
        padre,
        nombre.namespace.as_deref(),
        nombre.local_name.as_str(),
    ) {
        (None | Some(Grupo), Some(METADATOS), "EntitiesDescriptor") => Grupo,
        (None | Some(Grupo), Some(METADATOS), "EntityDescriptor") => {
            Entidad(atributo("entityID").unwrap_or_default().into())
        }
        (Some(Entidad(entidad)), Some(METADATOS), "IDPSSODescriptor")
            if atributo("protocolSupportEnumeration")
                .is_some_and(|s| s.split_ascii_whitespace().any(|p| p == PROTOCOLO)) =>
        {
            Proveedor(Idp {
                entidad: entidad.clone(),
                ..Idp::default()
            })
        }
        (Some(Proveedor(idp)), Some(METADATOS), "SingleSignOnService")
            if atributo("Binding") == Some(REDIRECCION) =>
        {
            idp.entrada
                .get_or_insert_with(|| atributo("Location").unwrap_or_default().into());
            Otro
        }
        (Some(Proveedor(idp)), Some(METADATOS), "SingleLogoutService")
            if atributo("Binding") == Some(REDIRECCION) =>
        {
            idp.salida
                .get_or_insert_with(|| atributo("Location").unwrap_or_default().into());
            Otro
        }
        (Some(Proveedor(_)), Some(METADATOS), "KeyDescriptor")
            if matches!(atributo("use"), None | Some("signing")) =>
        {
            Clave
        }
        (Some(Clave), Some(FIRMA), "KeyInfo") => Info,
        (Some(Info), Some(FIRMA), "X509Data") => Datos,
        (Some(Datos), Some(FIRMA), "X509Certificate") => Certificado(String::new()),
        _ => Otro,
    }
}

fn extraer(xml: &str) -> Result<Idp, &'static str> {
    if xml.len() > TOPE
        || xml.chars().take(50).count() < 50
        || xml.contains("<!DOCTYPE")
        || xml.contains("<!ENTITY")
    {
        return Err(INVALIDO);
    }
    let lector = ParserConfig::new()
        .override_encoding(Some(xml::Encoding::Utf8))
        .allow_multiple_root_elements(false)
        .max_attributes(64)
        .max_name_length(1024)
        .cdata_to_characters(true)
        .create_reader(xml.as_bytes());
    let mut pila = Vec::new();
    let mut elegido = None;
    for evento in lector {
        match evento.map_err(|_| INCOMPLETO)? {
            XmlEvent::StartElement {
                name, attributes, ..
            } => {
                if pila.len() == 64 || matches!(pila.last(), Some(Nivel::Certificado(_))) {
                    return Err(INVALIDO);
                }
                let nivel = abrir(pila.last_mut(), &name, &attributes);
                pila.push(nivel);
            }
            XmlEvent::EndElement { .. } => match pila.pop() {
                Some(Nivel::Certificado(cert)) => {
                    if let [
                        ..,
                        Nivel::Proveedor(idp),
                        Nivel::Clave,
                        Nivel::Info,
                        Nivel::Datos,
                    ] = pila.as_mut_slice()
                    {
                        idp.certificados.push(cert);
                    }
                }
                Some(Nivel::Proveedor(idp))
                    if elegido.is_none()
                        && !idp.entidad.is_empty()
                        && !idp.certificados.is_empty()
                        && idp.entrada.as_ref().is_some_and(|s| !s.is_empty()) =>
                {
                    elegido = Some(idp);
                }
                _ => {}
            },
            XmlEvent::Characters(texto) => {
                if let Some(Nivel::Certificado(cert)) = pila.last_mut() {
                    cert.extend(texto.chars().filter(|c| !c.is_whitespace()));
                }
            }
            XmlEvent::Doctype { .. } => return Err(INVALIDO),
            _ => {}
        }
    }
    elegido.ok_or(INCOMPLETO)
}

pub(super) fn leer(xml: &str) -> Result<Value, Respuesta> {
    let mal = |m: &str| error(StatusCode::BAD_REQUEST, m);
    let idp = extraer(xml).map_err(mal)?;
    let entrada = idp.entrada.as_deref().ok_or_else(|| mal(INCOMPLETO))?;
    http_proveedor::direccion(entrada, "La dirección de entrada del proveedor")
        .map_err(|m| mal(&m))?;
    let salida = idp
        .salida
        .filter(|s| http_proveedor::direccion(s, "La dirección").is_ok())
        .unwrap_or_default();
    for cert in &idp.certificados {
        let der = Base64::decode_vec(cert).map_err(|_| mal(CERT_INVALIDO))?;
        Certificate::from_der(&der).map_err(|_| mal(CERT_INVALIDO))?;
    }
    Ok(json!({
        "entityId": idp.entidad,
        "url": entrada,
        "certs": idp.certificados,
        "salida": salida,
    }))
}
