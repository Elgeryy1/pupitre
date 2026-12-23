//! HTTPS con una cadena y su clave ya administradas fuera del portal.
use super::Error;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    net::{Ipv4Addr, Ipv6Addr},
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    sync::Arc,
};
use tokio_rustls::{
    TlsAcceptor,
    rustls::{
        ServerConfig,
        crypto::ring,
        pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject},
        version::{TLS12, TLS13},
    },
};
use x509_cert::{
    Certificate,
    der::Decode,
    ext::pkix::{SubjectAltName, name::GeneralName},
};

pub(super) struct TlsExterno {
    pub(super) aceptador: TlsAcceptor,
    pub(super) hsts: bool,
    pub(super) raiz: Option<Vec<u8>>,
    pub(super) certificado: Certificado,
}

pub(super) struct Certificado {
    pub(super) nombres: Vec<String>,
    caduca: f64,
}

impl TlsExterno {
    pub(super) fn ficha(&self) -> Value {
        let huella = self.raiz.as_ref().map(|der| {
            Sha256::digest(der)
                .iter()
                .map(|b| format!("{b:02X}"))
                .collect::<Vec<_>>()
                .join(":")
        });
        json!({
            "propia": self.raiz.is_some(),
            "nombres": self.certificado.nombres,
            "caduca": self.certificado.caduca,
            "hsts": self.hsts,
            "raiz": huella,
        })
    }
}

pub(super) fn cargar(datos: Option<&Path>) -> Result<Option<TlsExterno>, Error> {
    let modo = match env::var("VDI_TLS") {
        Ok(modo) => modo,
        Err(env::VarError::NotPresent) => String::new(),
        Err(_) => return Err("VDI_TLS solo admite «propio» o «no».".into()),
    };
    if !matches!(modo.as_str(), "" | "no" | "propio") {
        return Err("VDI_TLS solo admite «propio» o «no».".into());
    }

    let cert = env::var_os("VDI_CERT").filter(|p| !p.is_empty());
    let clave = env::var_os("VDI_CLAVE_CERT").filter(|p| !p.is_empty());
    let (cert, clave) = match (cert, clave) {
        (Some(cert), Some(clave)) => (PathBuf::from(cert), PathBuf::from(clave)),
        (None, None) if modo == "propio" => {
            let propia =
                super::tls_propio::cargar(datos.ok_or("Falta VDI_DATOS para HTTPS propio.")?)?;
            return Ok(Some(TlsExterno {
                aceptador: propia.aceptador,
                hsts: propia.hsts,
                raiz: Some(propia.raiz),
                certificado: propia.certificado,
            }));
        }
        (None, None) => return Ok(None),
        _ => return Err("VDI_CERT y VDI_CLAVE_CERT van juntas.".into()),
    };
    if !fs::metadata(&cert).is_ok_and(|m| m.is_file()) {
        return Err("No se encuentra el archivo del certificado HTTPS.".into());
    }
    let metadatos = fs::metadata(&clave).map_err(|_| "No se encuentra la clave HTTPS.")?;
    if !metadatos.is_file() {
        return Err("La clave HTTPS debe estar en un archivo.".into());
    }
    if metadatos.permissions().mode() & 0o077 != 0 {
        eprintln!("Otras cuentas del servidor pueden leer la clave HTTPS.");
    }
    let cadena = CertificateDer::pem_file_iter(cert)
        .and_then(|certificados| certificados.collect::<Result<Vec<_>, _>>())
        .map_err(|_| "No se puede leer la cadena de certificados HTTPS.")?;
    let privada =
        PrivateKeyDer::from_pem_file(clave).map_err(|_| "No se puede leer la clave HTTPS.")?;
    let certificado = certificado(&cadena)?;
    Ok(Some(TlsExterno {
        aceptador: aceptador(cadena, privada)?,
        hsts: env::var_os("VDI_HSTS").is_none_or(|v| v != "0"),
        raiz: None,
        certificado,
    }))
}

pub(super) fn certificado(cadena: &[CertificateDer<'static>]) -> Result<Certificado, Error> {
    let der = cadena.first().ok_or("Falta el certificado de servidor.")?;
    let cert = Certificate::from_der(der.as_ref())
        .map_err(|_| "No se puede leer el certificado HTTPS.")?;
    let datos = cert.tbs_certificate();
    let nombres = datos
        .get_extension::<SubjectAltName>()
        .map_err(|_| "No se pueden leer los nombres del certificado HTTPS.")?
        .map_or_else(Vec::new, |(_, SubjectAltName(nombres))| nombres)
        .into_iter()
        .filter_map(|nombre| match nombre {
            GeneralName::DnsName(v) => Some(v.as_str().to_owned()),
            GeneralName::IpAddress(v) => {
                let ip = v.as_bytes();
                if let Ok(octetos) = <[u8; 4]>::try_from(ip) {
                    Some(Ipv4Addr::from(octetos).to_string())
                } else {
                    <[u8; 16]>::try_from(ip)
                        .ok()
                        .map(|octetos| Ipv6Addr::from(octetos).to_string())
                }
            }
            _ => None,
        })
        .collect();
    Ok(Certificado {
        nombres,
        caduca: datos.validity().not_after.to_unix_duration().as_secs_f64(),
    })
}

#[allow(
    deprecated,
    reason = "Se usa el mismo proveedor ring que el transporte SMTP"
)]
pub(super) fn proveedor() -> tokio_rustls::rustls::crypto::CryptoProvider {
    ring::default_provider()
}

pub(super) fn aceptador(
    cadena: Vec<CertificateDer<'static>>,
    privada: PrivateKeyDer<'static>,
) -> Result<TlsAcceptor, Error> {
    let mut config = ServerConfig::builder_with_provider(Arc::new(proveedor()))
        .with_protocol_versions(&[&TLS13, &TLS12])?
        .with_no_client_auth()
        .with_single_cert(cadena, privada)
        .map_err(|_| "La cadena y la clave HTTPS no forman una pareja válida.")?;
    config.alpn_protocols = vec![b"http/1.1".to_vec()];
    Ok(TlsAcceptor::from(Arc::new(config)))
}
