//! Mensajes SAML 2.0 que salen del portal por el enlace HTTP-Redirect.
use super::{
    Error, Value, http_proveedor,
    saml_respuesta::{ASERCION, BIEN, PROTOCOLO},
};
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

const POST: &str = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST";
const NOMBRE: &str = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified";
const ENTIDAD: &str = "urn:oasis:names:tc:SAML:2.0:nameid-format:entity";
const ALGORITMO: &str = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256";

/// Lo común a todos, y su identificador. Un ID de XML no puede empezar por una cifra.
fn mensaje(nombre: &str, destino: &str, entidad: &str) -> (Element, String) {
    let id = format!(
        "pupitre_{}",
        base16ct::lower::encode_string(&rand::random::<[u8; 20]>())
    );
    let mut xml = elemento("samlp", nombre, &[], "");
    let mut ns = Namespace::empty();
    ns.put("samlp", PROTOCOLO);
    ns.put("saml", ASERCION);
    xml.namespaces = Some(ns);
    xml.attributes.extend([
        ("ID".into(), id.clone()),
        ("Version".into(), "2.0".into()),
        (
            "IssueInstant".into(),
            Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string(),
        ),
        ("Destination".into(), destino.into()),
    ]);
    xml.children
        .push(XMLNode::Element(elemento("saml", "Issuer", &[], entidad)));
    (xml, id)
}

fn elemento(prefijo: &str, nombre: &str, atributos: &[(&str, &str)], texto: &str) -> Element {
    let mut e = Element::new(nombre);
    e.prefix = Some(prefijo.into());
    for (k, v) in atributos {
        e.attributes.insert((*k).into(), (*v).into());
    }
    if !texto.is_empty() {
        e.children.push(XMLNode::Text(texto.into()));
    }
    e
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

/// Con qué se presenta y firma el portal ante un proveedor.
pub(super) struct Portal<'a> {
    pub ajustes: &'a Value,
    pub vuelta: &'a str,
    pub secreto: Option<&'a str>,
}

impl Portal<'_> {
    fn pareja(&self) -> Result<RsaKeyPair, Error> {
        let cert = self.ajustes["cert"]
            .as_str()
            .ok_or("Falta el certificado del portal para SAML.")?;
        pareja(
            cert,
            self.secreto.ok_or("Falta la clave del proveedor SAML.")?,
        )
    }

    /// Dirección con el mensaje dentro. Se firma tal como queda escrita.
    fn enviar(
        &self,
        destino: &str,
        (campo, xml): (&str, &Element),
        estado: Option<&str>,
        firmada: bool,
    ) -> Result<Url, Error> {
        let par = self.pareja()?;
        http_proveedor::direccion(destino, "La dirección del proveedor")?;
        let mut url = Url::parse(destino)?;
        if url.query_pairs().any(|(k, _)| {
            matches!(
                k.as_ref(),
                "SAMLRequest" | "SAMLResponse" | "RelayState" | "SigAlg" | "Signature"
            )
        }) {
            return Err("La dirección del proveedor incluye campos reservados de SAML.".into());
        }
        let mut datos = DeflateEncoder::new(Vec::new(), Compression::default());
        xml.write(&mut datos)?;
        let mut serial = form_urlencoded::Serializer::new(String::new());
        serial.append_pair(campo, &Base64::encode_string(&datos.finish()?));
        if let Some(estado) = estado {
            serial.append_pair("RelayState", estado);
        }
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

    fn entidad(&self) -> String {
        format!("{}/metadatos", self.vuelta)
    }

    /// La dirección para entrar y el identificador de la petición, al que tendrá que contestar la respuesta.
    pub(super) fn ida(&self, estado: &str) -> Result<(Url, String), Error> {
        let destino = self.ajustes["idp"]["url"]
            .as_str()
            .ok_or("Falta la dirección de entrada SAML.")?;
        let (mut xml, id) = mensaje("AuthnRequest", destino, &self.entidad());
        xml.attributes.extend([
            ("AssertionConsumerServiceURL".into(), self.vuelta.into()),
            ("ProtocolBinding".into(), POST.into()),
        ]);
        xml.children.push(XMLNode::Element(elemento(
            "samlp",
            "NameIDPolicy",
            &[("Format", NOMBRE), ("AllowCreate", "true")],
            "",
        )));
        let firmada = self.ajustes["firmar"] == true;
        Ok((
            self.enviar(destino, ("SAMLRequest", &xml), Some(estado), firmada)?,
            id,
        ))
    }

    fn destino_salida(&self) -> Result<&str, Error> {
        self.ajustes["idp"]["salida"]
            .as_str()
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "El proveedor no sabe cerrar sesiones.".into())
    }

    /// La dirección que cierra en el proveedor esa misma sesión. `s` es lo que se guardó al entrar.
    pub(super) fn salir(&self, s: &Value) -> Result<Url, Error> {
        let destino = self.destino_salida()?;
        let (mut xml, _) = mensaje("LogoutRequest", destino, &self.entidad());
        let campo = |k: &str| s[k].as_str().filter(|v| !v.is_empty());
        let formato = campo("f");
        let calificado = formato != Some(ENTIDAD); // con ese formato no pueden ir los otros dos
        let atributos: Vec<_> = [
            ("Format", formato.filter(|f| *f != NOMBRE)),
            ("NameQualifier", campo("q").filter(|_| calificado)),
            ("SPNameQualifier", campo("s").filter(|_| calificado)),
        ]
        .into_iter()
        .filter_map(|(k, v)| Some((k, v?)))
        .collect();
        let nombre = campo("n").ok_or("Falta el nombre de la sesión SAML.")?;
        xml.children.push(XMLNode::Element(elemento(
            "saml", "NameID", &atributos, nombre,
        )));
        if let Some(i) = campo("i") {
            let indice = elemento("samlp", "SessionIndex", &[], i);
            xml.children.push(XMLNode::Element(indice));
        }
        self.enviar(destino, ("SAMLRequest", &xml), Some("salir"), true)
    }

    /// Contesta al proveedor que ya está cerrada la sesión que pidió cerrar.
    pub(super) fn cerrada(&self, peticion: &str, estado: Option<&str>) -> Result<Url, Error> {
        let destino = self.destino_salida()?;
        let (mut xml, _) = mensaje("LogoutResponse", destino, &self.entidad());
        xml.attributes
            .insert("InResponseTo".into(), peticion.into());
        let mut fin = elemento("samlp", "Status", &[], "");
        fin.children.push(XMLNode::Element(elemento(
            "samlp",
            "StatusCode",
            &[("Value", BIEN)],
            "",
        )));
        xml.children.push(XMLNode::Element(fin));
        self.enviar(destino, ("SAMLResponse", &xml), estado, true)
    }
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
        let portal = Portal {
            ajustes: &cfg,
            vuelta,
            secreto: Some(&clave),
        };
        let (url, id) = portal.ida("prueba")?;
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
        assert!(id.starts_with("pupitre_"));
        assert_eq!(peticion.attributes["ID"], id);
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
