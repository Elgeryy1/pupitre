//! HTTPS con una cadena y su clave ya administradas fuera del portal.
use super::Error;
use std::{
    env, fs,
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

pub(super) struct TlsExterno {
    pub(super) aceptador: TlsAcceptor,
    pub(super) hsts: bool,
    pub(super) raiz: Option<Vec<u8>>,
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
    Ok(Some(TlsExterno {
        aceptador: aceptador(cadena, privada)?,
        hsts: env::var_os("VDI_HSTS").is_none_or(|v| v != "0"),
        raiz: None,
    }))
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
