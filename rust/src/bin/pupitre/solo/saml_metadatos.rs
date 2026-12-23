//! Metadatos públicos del SP para proveedores SAML ya guardados.
use super::{Connection, Error, Respuesta, StatusCode, Value, archivos, error, sesion, texto};
use base64ct::{Base64, Encoding};
use chrono::{TimeDelta, Utc};
use rusqlite::OptionalExtension;
use tokio_rustls::rustls::pki_types::{CertificateDer, pem::PemObject};
use x509_cert::{Certificate, der::Decode};
use xmltree::{Element, Namespace, XMLNode};

const MD: &str = "urn:oasis:names:tc:SAML:2.0:metadata";
const DS: &str = "http://www.w3.org/2000/09/xmldsig#";

pub(super) fn ver(bd: &Connection, id: &str) -> Result<Respuesta, Error> {
    let ajustes: Option<String> = bd
        .query_row(
            "SELECT ajustes FROM proveedores WHERE id=? AND tipo='saml'",
            [id],
            |fila| fila.get(0),
        )
        .optional()?;
    let Some(ajustes) = ajustes else {
        return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
    };
    let base = sesion::ajuste(bd, "direccion")?;
    let Some(base) = base.as_str().filter(|s| !s.is_empty()) else {
        return Ok(error(
            StatusCode::CONFLICT,
            "Falta poner la dirección del portal en «Acceso».",
        ));
    };
    let ajustes: Value = serde_json::from_str(&ajustes)?;
    let cert = certificado(&ajustes)?;
    let vuelta = format!("{base}/api/acceso/saml/{id}");
    let mut cuerpo = Vec::new();
    documento(&vuelta, ajustes["firmar"] == true, cert).write(&mut cuerpo)?;
    let mut respuesta = texto(StatusCode::OK, "application/samlmetadata+xml", cuerpo);
    archivos::cabeceras(&mut respuesta, "no-store");
    Ok(respuesta)
}

fn certificado(ajustes: &Value) -> Result<String, Error> {
    let fallo = "Falta el certificado público válido del portal para SAML.";
    let pem = ajustes["cert"].as_str().ok_or(fallo)?.trim();
    let der = if pem.starts_with("-----BEGIN CERTIFICATE-----") {
        CertificateDer::from_pem_slice(pem.as_bytes()).map_err(|_| fallo)?
    } else {
        let b64: String = pem.chars().filter(|c| !c.is_ascii_whitespace()).collect();
        CertificateDer::from(Base64::decode_vec(&b64).map_err(|_| fallo)?)
    };
    Certificate::from_der(der.as_ref()).map_err(|_| fallo)?;
    Ok(Base64::encode_string(der.as_ref()))
}

fn elemento(prefijo: &str, nombre: &str, atributos: &[(&str, &str)]) -> Element {
    let mut e = Element::new(nombre);
    e.prefix = Some(prefijo.into());
    e.attributes.extend(
        atributos
            .iter()
            .map(|(clave, valor)| ((*clave).into(), (*valor).into())),
    );
    e
}

fn documento(vuelta: &str, firmar: bool, certificado: String) -> Element {
    let entidad = format!("{vuelta}/metadatos");
    let valido = (Utc::now() + TimeDelta::days(2)).format("%Y-%m-%dT%H:%M:%SZ");
    let mut raiz = elemento(
        "md",
        "EntityDescriptor",
        &[
            ("entityID", &entidad),
            ("validUntil", &valido.to_string()),
            ("cacheDuration", "PT604800S"),
        ],
    );
    let mut nombres = Namespace::empty();
    nombres.put("md", MD);
    nombres.put("ds", DS);
    raiz.namespaces = Some(nombres);

    let mut sp = elemento(
        "md",
        "SPSSODescriptor",
        &[
            ("AuthnRequestsSigned", if firmar { "true" } else { "false" }),
            ("WantAssertionsSigned", "true"),
            (
                "protocolSupportEnumeration",
                "urn:oasis:names:tc:SAML:2.0:protocol",
            ),
        ],
    );

    let mut clave = elemento("md", "KeyDescriptor", &[("use", "signing")]);
    let mut info = elemento("ds", "KeyInfo", &[]);
    let mut datos = elemento("ds", "X509Data", &[]);
    let mut cert = elemento("ds", "X509Certificate", &[]);
    cert.children.push(XMLNode::Text(certificado));
    datos.children.push(XMLNode::Element(cert));
    info.children.push(XMLNode::Element(datos));
    clave.children.push(XMLNode::Element(info));

    let salida = elemento(
        "md",
        "SingleLogoutService",
        &[
            (
                "Binding",
                "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            ),
            ("Location", &format!("{vuelta}/salida")),
        ],
    );
    let mut formato = elemento("md", "NameIDFormat", &[]);
    formato.children.push(XMLNode::Text(
        "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified".into(),
    ));
    let receptor = elemento(
        "md",
        "AssertionConsumerService",
        &[
            ("Binding", "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"),
            ("Location", vuelta),
            ("index", "1"),
        ],
    );
    sp.children
        .extend([clave, salida, formato, receptor].map(XMLNode::Element));
    raiz.children.push(XMLNode::Element(sp));
    raiz
}
