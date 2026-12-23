//! HTTPS con una autoridad de Pupitre que ya existe en la carpeta de datos.
use super::{Error, tls_externo};
use std::{env, fs, os::unix::fs::PermissionsExt, path::Path};
use tokio_rustls::{
    TlsAcceptor,
    rustls::{
        RootCertStore,
        client::{verify_server_cert_signed_by_trust_anchor, verify_server_name},
        pki_types::{CertificateDer, PrivateKeyDer, ServerName, UnixTime, pem::PemObject},
        server::ParsedCertificate,
    },
};

pub(super) struct TlsPropio {
    pub(super) aceptador: TlsAcceptor,
    pub(super) hsts: bool,
    pub(super) raiz: Vec<u8>,
    pub(super) certificado: tls_externo::Certificado,
}

pub(super) fn cargar(datos: &Path) -> Result<TlsPropio, Error> {
    let carpeta = datos.join("tls");
    let raiz = carpeta.join("raiz.pem");
    let servidor = carpeta.join("servidor.pem");
    if !fs::metadata(&raiz).is_ok_and(|m| m.is_file()) {
        return Err("Falta tls/raiz.pem de la autoridad propia.".into());
    }
    let meta = fs::metadata(&servidor).map_err(|_| "Falta tls/servidor.pem de HTTPS propio.")?;
    if !meta.is_file() || meta.permissions().mode() & 0o077 != 0 {
        return Err("tls/servidor.pem debe ser un archivo privado.".into());
    }
    let raiz = CertificateDer::from_pem_file(raiz)
        .map_err(|_| "No se puede leer el certificado público de la autoridad propia.")?;
    let cadena = CertificateDer::pem_file_iter(&servidor)
        .and_then(|certificados| certificados.collect::<Result<Vec<_>, _>>())
        .map_err(|_| "No se puede leer la cadena de HTTPS propio.")?;
    comprobar(&raiz, &cadena)?;
    let privada = PrivateKeyDer::from_pem_file(servidor)
        .map_err(|_| "No se puede leer la clave del servidor HTTPS.")?;
    let certificado = tls_externo::certificado(&cadena)?;
    Ok(TlsPropio {
        aceptador: tls_externo::aceptador(cadena, privada)?,
        hsts: env::var_os("VDI_HSTS").is_some_and(|v| v == "1"),
        raiz: raiz.as_ref().to_vec(),
        certificado,
    })
}

fn comprobar(
    raiz: &CertificateDer<'static>,
    cadena: &[CertificateDer<'static>],
) -> Result<(), Error> {
    let mut raices = RootCertStore::empty();
    raices
        .add(raiz.clone())
        .map_err(|_| "La raíz de HTTPS propio no es válida.")?;
    if raices.roots[0].name_constraints.is_none() {
        return Err("La autoridad propia debe limitar los nombres que puede certificar.".into());
    }
    let (hoja, intermedios) = cadena
        .split_first()
        .ok_or("Falta el certificado de servidor.")?;
    let hoja = ParsedCertificate::try_from(hoja)
        .map_err(|_| "El certificado de servidor no es válido.")?;
    verify_server_cert_signed_by_trust_anchor(
        &hoja,
        &raices,
        intermedios,
        UnixTime::now(),
        tls_externo::proveedor()
            .signature_verification_algorithms
            .all,
    )
    .map_err(|_| "El certificado de servidor no es válido para la autoridad propia.")?;
    let nombres = match env::var("VDI_NOMBRES") {
        Ok(v) => v,
        Err(env::VarError::NotPresent) => String::new(),
        Err(_) => return Err("VDI_NOMBRES no es válido.".into()),
    };
    for nombre in nombres
        .split(',')
        .map(str::trim)
        .map(|s| s.trim_end_matches('.'))
    {
        if matches!(nombre, "" | "0.0.0.0" | "::") {
            continue;
        }
        let nombre = ServerName::try_from(nombre).map_err(|_| "VDI_NOMBRES no es válido.")?;
        verify_server_name(&hoja, &nombre)
            .map_err(|_| "El certificado de servidor no cubre los nombres configurados.")?;
    }
    Ok(())
}
