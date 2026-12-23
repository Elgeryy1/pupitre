//! HTTPS del portal: con certificado externo o autoridad propia, con recarga en caliente sin reiniciar.
use super::Error;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    net::{Ipv4Addr, Ipv6Addr},
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
    sync::{Arc, RwLock},
    time::Duration,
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

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) struct Visto {
    primero: (i64, i64, u64, u64),
    segundo: (i64, i64, u64, u64),
}

pub(super) struct EstadoTls {
    pub(super) aceptador: TlsAcceptor,
    pub(super) raiz: Option<Vec<u8>>,
    pub(super) certificado: Certificado,
    pub(super) visto: Visto,
}

/// Cadena, clave y autoridad propia en DER, si la hay.
type Leido = (
    Vec<CertificateDer<'static>>,
    PrivateKeyDer<'static>,
    Option<Vec<u8>>,
);

impl EstadoTls {
    /// La marca se toma antes de leer: lo que cambie a partir de ahí se vuelve a cargar en la vuelta siguiente.
    pub(super) fn leer(
        primero: &Path,
        segundo: &Path,
        leer: impl FnOnce() -> Result<Leido, Error>,
    ) -> Result<Self, Error> {
        let visto = visto(primero, segundo)?;
        let (cadena, privada, raiz) = leer()?;
        Ok(Self {
            certificado: certificado(&cadena)?,
            aceptador: aceptador(cadena, privada)?,
            raiz,
            visto,
        })
    }
}

enum Fuente {
    Externo {
        cert: PathBuf,
        clave: PathBuf,
    },
    Propio {
        propia: super::tls_propio::Propia,
        _llave: fs::File,
    },
}

pub(super) struct TlsExterno {
    hsts: bool,
    fuente: Fuente,
    estado: RwLock<EstadoTls>,
}

#[derive(Clone)]
pub(super) struct Certificado {
    pub(super) nombres: Vec<String>,
    caduca: f64,
}

impl TlsExterno {
    pub(super) fn hsts(&self) -> bool {
        self.hsts
    }

    pub(super) fn aceptador(&self) -> TlsAcceptor {
        self.leer_estado().aceptador.clone()
    }

    pub(super) fn raiz(&self) -> Option<Vec<u8>> {
        self.leer_estado().raiz.clone()
    }

    pub(super) fn paso(&self) -> (Vec<String>, Option<Vec<u8>>) {
        let e = self.leer_estado();
        (e.certificado.nombres.clone(), e.raiz.clone())
    }

    pub(super) fn ficha(&self) -> Value {
        let e = self.leer_estado();
        let huella = e.raiz.as_ref().map(|der| {
            Sha256::digest(der)
                .iter()
                .map(|b| format!("{b:02X}"))
                .collect::<Vec<_>>()
                .join(":")
        });
        json!({
            "propia": e.raiz.is_some(),
            "nombres": e.certificado.nombres,
            "caduca": e.certificado.caduca,
            "hsts": self.hsts,
            "raiz": huella,
        })
    }

    fn leer_estado(&self) -> std::sync::RwLockReadGuard<'_, EstadoTls> {
        self.estado
            .read()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    /// Renueva la autoridad propia si hace falta o recarga los archivos si han cambiado.
    /// Si la pareja nueva está a medias o no casa, se conserva el certificado que ya funciona.
    pub(super) fn renovar(&self) -> Result<bool, Error> {
        let anterior = self.leer_estado().visto;
        let nuevo = match &self.fuente {
            Fuente::Propio { propia, .. } => {
                let cambio = propia.poner_al_dia()?;
                let actual = visto(&propia.ruta("raiz.pem"), &propia.ruta("servidor.pem"))?;
                if !cambio && actual == anterior {
                    return Ok(false);
                }
                propia.cargar_estado()?
            }
            Fuente::Externo { cert, clave } => {
                let actual = visto(cert, clave)?;
                if actual == anterior {
                    return Ok(false);
                }
                cargar_externo(cert, clave)?
            }
        };
        let mut estado = self
            .estado
            .write()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        *estado = nuevo;
        Ok(true)
    }

    /// Comprueba periódicamente si hay que renovar o recargar el certificado sin cortar conexiones.
    pub(super) fn vigilar(self: &Arc<Self>) {
        let intervalo = intervalo_recarga();
        let tls = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(intervalo).await;
                let Some(tls) = tls.upgrade() else { break };
                let resultado = tokio::task::spawn_blocking(move || tls.renovar()).await;
                match resultado {
                    Ok(Ok(true)) => eprintln!("Certificado HTTPS del portal actualizado."),
                    Ok(Ok(false)) => {}
                    Ok(Err(e)) => eprintln!("No se ha podido actualizar el certificado HTTPS: {e}"),
                    Err(_) => eprintln!("Fallo al revisar el certificado HTTPS."),
                }
            }
        });
    }
}

fn intervalo_recarga() -> Duration {
    #[cfg(debug_assertions)]
    if let Ok(ms) = env::var("VDI_PRUEBA_TLS_RECARGA")
        && let Ok(n) = ms.parse::<u64>()
    {
        return Duration::from_millis(n.max(20));
    }
    Duration::from_secs(60)
}

pub(super) fn visto(primero: &Path, segundo: &Path) -> Result<Visto, Error> {
    let huella = |ruta: &Path| -> Result<(i64, i64, u64, u64), Error> {
        let m = fs::metadata(ruta)?;
        Ok((m.mtime(), m.mtime_nsec(), m.len(), m.ino()))
    };
    Ok(Visto {
        primero: huella(primero)?,
        segundo: huella(segundo)?,
    })
}

/// Puede crear o renovar la autoridad propia: llámala con los datos ya reservados.
pub(super) fn cargar(datos: Option<&Path>, escucha: &str) -> Result<Option<TlsExterno>, Error> {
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
            let propia = super::tls_propio::Propia::desde_entorno(
                datos.ok_or("Falta VDI_DATOS para HTTPS propio.")?,
                escucha,
            )?;
            let llave = propia.reservar()?;
            propia.poner_al_dia()?;
            let estado = propia.cargar_estado()?;
            return Ok(Some(TlsExterno {
                hsts: super::tls_propio::Propia::hsts(),
                fuente: Fuente::Propio {
                    propia,
                    _llave: llave,
                },
                estado: RwLock::new(estado),
            }));
        }
        (None, None) => return Ok(None),
        _ => return Err("VDI_CERT y VDI_CLAVE_CERT van juntas.".into()),
    };
    let estado = cargar_externo(&cert, &clave)?;
    Ok(Some(TlsExterno {
        hsts: env::var_os("VDI_HSTS").is_none_or(|v| v != "0"),
        fuente: Fuente::Externo { cert, clave },
        estado: RwLock::new(estado),
    }))
}

fn cargar_externo(cert: &Path, clave: &Path) -> Result<EstadoTls, Error> {
    if !fs::metadata(cert).is_ok_and(|m| m.is_file()) {
        return Err("No se encuentra el archivo del certificado HTTPS.".into());
    }
    let metadatos = fs::metadata(clave).map_err(|_| "No se encuentra la clave HTTPS.")?;
    if !metadatos.is_file() {
        return Err("La clave HTTPS debe estar en un archivo.".into());
    }
    if metadatos.mode() & 0o077 != 0 {
        eprintln!("Otras cuentas del servidor pueden leer la clave HTTPS.");
    }
    EstadoTls::leer(cert, clave, || {
        let (cadena, privada) = leer_pareja(cert, clave)?;
        Ok((cadena, privada, None))
    })
}

pub(super) fn leer_pareja(
    cert: &Path,
    clave: &Path,
) -> Result<(Vec<CertificateDer<'static>>, PrivateKeyDer<'static>), Error> {
    let cadena = CertificateDer::pem_file_iter(cert)
        .and_then(|certificados| certificados.collect::<Result<Vec<_>, _>>())
        .map_err(|_| "No se puede leer la cadena de certificados HTTPS.")?;
    let privada =
        PrivateKeyDer::from_pem_file(clave).map_err(|_| "No se puede leer la clave HTTPS.")?;
    Ok((cadena, privada))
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

#[cfg(test)]
mod pruebas {
    use super::*;
    use crate::tls_propio::Propia;
    use base64ct::Encoding;

    #[test]
    fn recarga_en_caliente_y_conserva_el_anterior_si_falla() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let a = Propia::nueva(tmp.path().join("a"), &["uno.test".into()])?;
        a.poner_al_dia()?;
        let b = Propia::nueva(tmp.path().join("b"), &["dos.test".into()])?;
        b.poner_al_dia()?;

        let cert = tmp.path().join("cert.pem");
        let clave = tmp.path().join("clave.pem");
        fs::copy(a.ruta("servidor.pem"), &cert)?;
        fs::copy(a.ruta("servidor.pem"), &clave)?;
        let tls = TlsExterno {
            hsts: true,
            fuente: Fuente::Externo {
                cert: cert.clone(),
                clave: clave.clone(),
            },
            estado: RwLock::new(cargar_externo(&cert, &clave)?),
        };
        assert_eq!(tls.ficha()["nombres"], json!(["uno.test"]));
        assert!(!tls.renovar()?);

        // Sustitución a medias (cert de B con clave de A): falla y conserva el certificado A.
        let tmp_cert = tmp.path().join("cert.tmp");
        fs::copy(b.ruta("servidor.pem"), &tmp_cert)?;
        let solo_cert = CertificateDer::from_pem_file(&tmp_cert)?;
        let pem_b = format!(
            "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
            base64ct::Base64::encode_string(solo_cert.as_ref())
        );
        fs::write(&tmp_cert, pem_b)?;
        fs::rename(&tmp_cert, &cert)?;
        assert!(tls.renovar().is_err());
        assert_eq!(tls.ficha()["nombres"], json!(["uno.test"]));

        // Cuando llega también la clave de B, se recarga sin reiniciar.
        let tmp_clave = tmp.path().join("clave.tmp");
        fs::copy(b.ruta("servidor.pem"), &tmp_clave)?;
        fs::rename(&tmp_clave, &clave)?;
        assert!(tls.renovar()?);
        assert_eq!(tls.ficha()["nombres"], json!(["dos.test"]));
        assert!(!tls.renovar()?);
        Ok(())
    }

    #[test]
    fn vuelve_a_cargar_lo_que_cambia_mientras_se_lee() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let a = Propia::nueva(tmp.path().join("a"), &["uno.test".into()])?;
        let b = Propia::nueva(tmp.path().join("b"), &["dos.test".into()])?;
        a.poner_al_dia()?;
        b.poner_al_dia()?;
        let par = tmp.path().join("par.pem");
        fs::copy(a.ruta("servidor.pem"), &par)?;
        // Otro proceso sustituye el archivo justo después de leerlo.
        let estado = EstadoTls::leer(&par, &par, || {
            let (cadena, privada) = leer_pareja(&par, &par)?;
            let nuevo = tmp.path().join("nuevo");
            fs::copy(b.ruta("servidor.pem"), &nuevo)?;
            fs::rename(&nuevo, &par)?;
            Ok((cadena, privada, None))
        })?;
        let tls = TlsExterno {
            hsts: false,
            fuente: Fuente::Externo {
                cert: par.clone(),
                clave: par,
            },
            estado: RwLock::new(estado),
        };
        assert_eq!(tls.ficha()["nombres"], json!(["uno.test"]));
        assert!(tls.renovar()?);
        assert_eq!(tls.ficha()["nombres"], json!(["dos.test"]));
        assert!(!tls.renovar()?);
        Ok(())
    }
}
