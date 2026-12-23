//! Petición de entrada SAML 2.0 para el enlace HTTP-Redirect.
use super::{Error, Value, http_proveedor};
use base64ct::{Base64, Encoding};
use chrono::Utc;
use flate2::{Compression, write::DeflateEncoder};
use ring::{
    rand::SystemRandom,
    signature::{RSA_PKCS1_SHA256, RsaKeyPair},
};
use tokio_rustls::rustls::pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject};
use url::{Url, form_urlencoded};
use x509_cert::{Certificate, der::Decode};
use xmltree::{Element, Namespace, XMLNode};

const PROTOCOLO: &str = "urn:oasis:names:tc:SAML:2.0:protocol";
const ASERCION: &str = "urn:oasis:names:tc:SAML:2.0:assertion";
const POST: &str = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST";
const NOMBRE: &str = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified";
const ALGORITMO: &str = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256";

fn solicitud(destino: &str, vuelta: &str) -> Result<String, Error> {
    let mut xml = Element::new("AuthnRequest");
    xml.prefix = Some("samlp".into());
    let mut ns = Namespace::empty();
    ns.put("samlp", PROTOCOLO);
    ns.put("saml", ASERCION);
    xml.namespaces = Some(ns);
    xml.attributes.extend([
        (
            "ID".into(),
            format!(
                "pupitre_{}",
                base16ct::lower::encode_string(&rand::random::<[u8; 20]>())
            ),
        ),
        ("Version".into(), "2.0".into()),
        (
            "IssueInstant".into(),
            Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string(),
        ),
        ("Destination".into(), destino.into()),
        ("AssertionConsumerServiceURL".into(), vuelta.into()),
        ("ProtocolBinding".into(), POST.into()),
    ]);
    let mut emisor = Element::new("Issuer");
    emisor.prefix = Some("saml".into());
    emisor
        .children
        .push(XMLNode::Text(format!("{vuelta}/metadatos")));
    let mut politica = Element::new("NameIDPolicy");
    politica.prefix = Some("samlp".into());
    politica.attributes.insert("Format".into(), NOMBRE.into());
    politica
        .attributes
        .insert("AllowCreate".into(), "true".into());
    xml.children
        .extend([emisor, politica].map(XMLNode::Element));
    let mut datos = DeflateEncoder::new(Vec::new(), Compression::default());
    xml.write(&mut datos)?;
    Ok(Base64::encode_string(&datos.finish()?))
}

fn pareja(cert: &str, pem: &str) -> Result<RsaKeyPair, Error> {
    let fallo = "La clave del proveedor SAML no se puede usar.";
    let privada = PrivateKeyDer::from_pem_slice(pem.as_bytes()).map_err(|_| fallo)?;
    let par = match privada {
        PrivateKeyDer::Pkcs8(k) => RsaKeyPair::from_pkcs8(k.secret_pkcs8_der()),
        PrivateKeyDer::Pkcs1(k) => RsaKeyPair::from_der(k.secret_pkcs1_der()),
        _ => return Err(fallo.into()),
    }
    .map_err(|_| fallo)?;
    let fallo = "El certificado del portal no coincide con la clave SAML.";
    let der = CertificateDer::from_pem_slice(cert.as_bytes()).map_err(|_| fallo)?;
    let cert = Certificate::from_der(der.as_ref()).map_err(|_| fallo)?;
    let publica = cert.tbs_certificate().subject_public_key_info();
    if publica.subject_public_key.raw_bytes() != par.public().as_ref() {
        return Err(fallo.into());
    }
    Ok(par)
}

fn firmar(consulta: &str, par: &RsaKeyPair) -> Result<String, Error> {
    let mut firma = vec![0; par.public().modulus_len()];
    par.sign(
        &RSA_PKCS1_SHA256,
        &SystemRandom::new(),
        consulta.as_bytes(),
        &mut firma,
    )
    .map_err(|_| "No se pudo firmar la petición SAML.")?;
    Ok(Base64::encode_string(&firma))
}

pub(super) fn ida(
    ajustes: &Value,
    vuelta: &str,
    estado: &str,
    secreto: Option<&str>,
) -> Result<Url, Error> {
    let cert = ajustes["cert"]
        .as_str()
        .ok_or("Falta el certificado del portal para SAML.")?;
    let par = pareja(cert, secreto.ok_or("Falta la clave del proveedor SAML.")?)?;
    let destino = ajustes["idp"]["url"]
        .as_str()
        .ok_or("Falta la dirección de entrada SAML.")?;
    http_proveedor::direccion(destino, "La dirección de entrada del proveedor")?;
    let mut url = Url::parse(destino)?;
    if url.query_pairs().any(|(k, _)| {
        matches!(
            k.as_ref(),
            "SAMLRequest" | "RelayState" | "SigAlg" | "Signature"
        )
    }) {
        return Err("La dirección de entrada incluye campos reservados de SAML.".into());
    }
    let mut serial = form_urlencoded::Serializer::new(String::new());
    serial
        .append_pair("SAMLRequest", &solicitud(destino, vuelta)?)
        .append_pair("RelayState", estado);
    let firmada = ajustes["firmar"] == true;
    if firmada {
        serial.append_pair("SigAlg", ALGORITMO);
    }
    let mut consulta = serial.finish();
    if firmada {
        let firma = firmar(&consulta, &par)?;
        let mut serial = form_urlencoded::Serializer::for_suffix(consulta, 0);
        serial.append_pair("Signature", &firma);
        consulta = serial.finish();
    }
    let completa = match url.query().filter(|q| !q.is_empty()) {
        Some(q) => format!("{q}&{consulta}"),
        None => consulta,
    };
    url.set_query(Some(&completa));
    Ok(url)
}

#[test]
fn peticion_y_firma_redirect() -> Result<(), Error> {
    use flate2::read::DeflateDecoder;
    use ring::signature::{RSA_PKCS1_2048_8192_SHA256, UnparsedPublicKey};
    use std::io::Read;

    let (clave, cert) = super::guardar_saml::pareja()?;
    let destino = "https://idp.example.test/sso?centro=uno";
    let vuelta = "https://portal.example.test/api/acceso/saml/prueba";
    let mut cfg = serde_json::json!({"idp":{"url":destino},"cert":cert,"firmar":false});
    for firmada in [false, true] {
        cfg["firmar"] = serde_json::json!(firmada);
        let url = ida(&cfg, vuelta, "prueba", Some(&clave))?;
        let valores = url
            .query_pairs()
            .collect::<std::collections::BTreeMap<_, _>>();
        assert_eq!(valores["centro"], "uno");
        assert_eq!(valores["RelayState"], "prueba");
        let datos = Base64::decode_vec(valores["SAMLRequest"].as_ref())?;
        let mut xml = Vec::new();
        DeflateDecoder::new(datos.as_slice()).read_to_end(&mut xml)?;
        let peticion = Element::parse(xml.as_slice())?;
        assert_eq!(peticion.namespace.as_deref(), Some(PROTOCOLO));
        assert_eq!(peticion.attributes["AssertionConsumerServiceURL"], vuelta);
        assert_eq!(peticion.attributes["Destination"], destino);
        assert_eq!(peticion.attributes["ProtocolBinding"], POST);
        assert!(peticion.attributes["ID"].starts_with("pupitre_"));
        assert_eq!(
            peticion.get_child("Issuer").unwrap().get_text().unwrap(),
            format!("{vuelta}/metadatos")
        );
        if firmada {
            assert_eq!(valores["SigAlg"], ALGORITMO);
            let firmada = url
                .query()
                .unwrap()
                .strip_prefix("centro=uno&")
                .unwrap()
                .split_once("&Signature=")
                .unwrap()
                .0;
            let firma = Base64::decode_vec(valores["Signature"].as_ref())?;
            let par = pareja(&cert, &clave)?;
            UnparsedPublicKey::new(&RSA_PKCS1_2048_8192_SHA256, par.public())
                .verify(firmada.as_bytes(), &firma)
                .map_err(|_| "La firma SAML del ensayo no se puede verificar.")?;
        } else {
            assert!(!valores.contains_key("Signature"));
        }
    }
    Ok(())
}
