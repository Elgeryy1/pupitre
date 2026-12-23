//! HTTPS con una autoridad propia de Pupitre: creación, renovación y comprobación.
use super::{Error, tls_externo};
use base64ct::{Base64, Encoding};
use chrono::{DateTime, Datelike, TimeDelta, Utc};
use ring::{
    rand::SystemRandom,
    signature::{
        ECDSA_P256_SHA256_ASN1, ECDSA_P256_SHA256_ASN1_SIGNING, EcdsaKeyPair, KeyPair,
        UnparsedPublicKey,
    },
};
use std::{
    env, fs,
    io::Write,
    net::IpAddr,
    os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
use tokio_rustls::rustls::{
    RootCertStore,
    client::verify_server_cert_signed_by_trust_anchor,
    pki_types::{CertificateDer, PrivateKeyDer, UnixTime, pem::PemObject},
    server::ParsedCertificate,
};
use x509_cert::{
    Certificate,
    der::{Decode, Encode},
    ext::pkix::{NameConstraints, SubjectAltName, name::GeneralName},
};

const DIA: i64 = 86_400;
const RENOVAR_RAIZ: f64 = 60. * DIA as f64;
const RENOVAR_SERVIDOR: f64 = 30. * DIA as f64;

const OID_ECDSA_SHA256: &[u8] = &[0x2A, 0x86, 0x48, 0xCE, 0x3D, 0x04, 0x03, 0x02];
const OID_EC_PUBLIC_KEY: &[u8] = &[0x2A, 0x86, 0x48, 0xCE, 0x3D, 0x02, 0x01];
const OID_SECP256R1: &[u8] = &[0x2A, 0x86, 0x48, 0xCE, 0x3D, 0x03, 0x01, 0x07];
const OID_COMMON_NAME: &[u8] = &[0x55, 0x04, 0x03];
const OID_SKI: &[u8] = &[0x55, 0x1D, 0x0E];
const OID_KEY_USAGE: &[u8] = &[0x55, 0x1D, 0x0F];
const OID_SAN: &[u8] = &[0x55, 0x1D, 0x11];
const OID_BASIC_CONSTRAINTS: &[u8] = &[0x55, 0x1D, 0x13];
const OID_NAME_CONSTRAINTS: &[u8] = &[0x55, 0x1D, 0x1E];
const OID_AKI: &[u8] = &[0x55, 0x1D, 0x23];
const OID_EKU: &[u8] = &[0x55, 0x1D, 0x25];
const OID_SERVER_AUTH: &[u8] = &[0x2B, 0x06, 0x01, 0x05, 0x05, 0x07, 0x03, 0x01];

type Raiz = (Certificate, CertificateDer<'static>, EcdsaKeyPair);

/// Autoridad del centro. Solo puede firmar para los nombres de este servidor.
pub(super) struct Propia {
    carpeta: PathBuf,
    dns: Vec<String>,
    ips: Vec<IpAddr>,
}

impl Propia {
    pub(super) fn desde_entorno(datos: &Path, escucha: &str) -> Result<Self, Error> {
        let entrada = match env::var("VDI_NOMBRES") {
            Ok(v) => v,
            Err(env::VarError::NotPresent) => String::new(),
            Err(_) => return Err("VDI_NOMBRES no es válido.".into()),
        };
        let mut nombres: Vec<String> = entrada
            .split(',')
            .filter(|s| !s.trim().is_empty())
            .map(str::to_owned)
            .collect();
        if nombres.is_empty() {
            nombres.push(nombre_equipo());
            nombres.push(escucha.to_owned());
        }
        nombres.retain(|n| !matches!(n.trim(), "" | "0.0.0.0" | "::"));
        Self::nueva(datos.join("tls"), &nombres)
    }

    pub(super) fn nueva(carpeta: PathBuf, nombres: &[String]) -> Result<Self, Error> {
        let (mut dns, ips) = separar(nombres)?;
        if dns.is_empty() {
            let equipo = nombre_equipo();
            let corto = equipo.split('.').next().unwrap_or("");
            let base = if corto.is_empty() { "pupitre" } else { corto };
            dns = separar(&[base.to_owned()])?.0;
        }
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&carpeta)?;
        Ok(Self { carpeta, dns, ips })
    }

    pub(super) fn ruta(&self, nombre: &str) -> PathBuf {
        self.carpeta.join(nombre)
    }

    /// Crea o renueva lo que haga falta. Devuelve `true` si ha cambiado algún archivo.
    pub(super) fn poner_al_dia(&self) -> Result<bool, Error> {
        let ahora = ahora_utc()?;
        let ahora_s = ahora.timestamp() as f64;
        let mut cambio = false;

        let (raiz_cert, raiz_der, raiz_clave) = match self.leer_raiz()? {
            Some((cert, der, clave))
                if caducidad(&cert) >= ahora_s + RENOVAR_RAIZ && self.permitidos(&cert) =>
            {
                (cert, der, clave)
            }
            otro => {
                if otro.is_some() {
                    eprintln!(
                        "Autoridad propia nueva: hay que volver a instalar su raíz en los equipos."
                    );
                }
                cambio = true;
                self.generar_raiz(ahora)?
            }
        };

        if !cambio && self.servidor_valido(&raiz_cert, &raiz_der, ahora_s) {
            return Ok(false);
        }
        self.generar_servidor(&raiz_cert, &raiz_clave, ahora)?;
        Ok(true)
    }

    /// `None` solo si nunca ha habido autoridad. Si la hay y no se puede usar, falla sin tocar nada:
    /// con otra, los equipos que confiaban en la de antes dejarían de hacerlo.
    fn leer_raiz(&self) -> Result<Option<Raiz>, Error> {
        let ruta = self.ruta("raiz.pem");
        let falta = |r: &Path| {
            fs::symlink_metadata(r).is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
        };
        let fallo = |que: &str| -> Error {
            format!("{que} No se ha cambiado nada. Recupera tls/raiz.pem de una copia. Si no la tienes, aparta la carpeta tls: se creará otra autoridad y habrá que instalarla en los equipos.").into()
        };
        if falta(&ruta) {
            return if falta(&self.ruta("servidor.pem")) {
                Ok(None)
            } else {
                Err(fallo(
                    "Falta la autoridad propia que firmó tls/servidor.pem.",
                ))
            };
        }
        let bytes = fs::read(&ruta)
            .map_err(|e| fallo(&format!("No se puede leer la autoridad propia ({e}).")))?;
        let cert = CertificateDer::from_pem_slice(&bytes)
            .ok()
            .and_then(|der| Some((Certificate::from_der(der.as_ref()).ok()?, der)));
        let Some((cert, der)) = cert else {
            return Err(fallo(
                "El certificado de la autoridad propia falta o está dañado.",
            ));
        };
        let clave = match PrivateKeyDer::from_pem_slice(&bytes) {
            Ok(PrivateKeyDer::Pkcs8(c)) => EcdsaKeyPair::from_pkcs8(
                &ECDSA_P256_SHA256_ASN1_SIGNING,
                c.secret_pkcs8_der(),
                &SystemRandom::new(),
            )
            .ok(),
            _ => None,
        };
        let Some(clave) = clave else {
            return Err(fallo(
                "La clave de la autoridad propia falta o está dañada.",
            ));
        };
        let tbs = cert.tbs_certificate();
        if clave.public_key().as_ref()
            != tbs.subject_public_key_info().subject_public_key.raw_bytes()
        {
            return Err(fallo(
                "La clave y el certificado de la autoridad propia no casan.",
            ));
        }
        // Un certificado dañado puede leerse y parecer de otros nombres o caducado.
        if !tbs.to_der().is_ok_and(|tbs| {
            UnparsedPublicKey::new(&ECDSA_P256_SHA256_ASN1, clave.public_key().as_ref())
                .verify(&tbs, cert.signature().raw_bytes())
                .is_ok()
        }) {
            return Err(fallo("El certificado de la autoridad propia está dañado."));
        }
        cerrar(&ruta);
        Ok(Some((cert, der, clave)))
    }

    /// Un solo portal a la vez con esta autoridad, también en modo delante. Vale hasta cerrar el archivo.
    pub(super) fn reservar(&self) -> Result<fs::File, Error> {
        let llave = fs::File::open(&self.carpeta)?;
        llave
            .try_lock()
            .map_err(|_| "Ya hay otro portal en marcha con esta autoridad de HTTPS. Para ese antes de iniciar este.")?;
        Ok(llave)
    }

    fn permitidos(&self, raiz: &Certificate) -> bool {
        let Ok(Some((_, nc))) = raiz.tbs_certificate().get_extension::<NameConstraints>() else {
            return false;
        };
        let Some(zonas) = nc.permitted_subtrees else {
            return false;
        };
        let tiene_dns = |d: &str| {
            zonas.iter().any(|z| match &z.base {
                GeneralName::DnsName(v) => v.as_str() == d,
                _ => false,
            })
        };
        let tiene_ip = |ip: IpAddr| {
            let esperado = red_ip(ip);
            zonas.iter().any(|z| match &z.base {
                GeneralName::IpAddress(v) => v.as_bytes() == esperado.as_slice(),
                _ => false,
            })
        };
        self.dns.iter().all(|d| tiene_dns(d)) && self.ips.iter().all(|&ip| tiene_ip(ip))
    }

    fn servidor_valido(
        &self,
        raiz: &Certificate,
        raiz_der: &CertificateDer<'static>,
        ahora_s: f64,
    ) -> bool {
        let ruta = self.ruta("servidor.pem");
        let Ok(meta) = fs::metadata(&ruta) else {
            return false;
        };
        if !meta.is_file() || meta.permissions().mode() & 0o077 != 0 {
            return false;
        }
        let Ok(bytes) = fs::read(&ruta) else {
            return false;
        };
        let Ok(cadena) = CertificateDer::pem_slice_iter(&bytes)
            .collect::<Result<Vec<CertificateDer<'static>>, _>>()
        else {
            return false;
        };
        let Some((hoja_der, intermedios)) = cadena.split_first() else {
            return false;
        };
        let Ok(serv) = Certificate::from_der(hoja_der.as_ref()) else {
            return false;
        };
        if serv.tbs_certificate().issuer() != raiz.tbs_certificate().subject() {
            return false;
        }
        if caducidad(&serv) <= ahora_s + RENOVAR_SERVIDOR {
            return false;
        }
        if !sans_coinciden(&serv, &self.dns, &self.ips) {
            return false;
        }
        let Ok(privada) = PrivateKeyDer::from_pem_slice(&bytes) else {
            return false;
        };
        let mut raices = RootCertStore::empty();
        if raices.add(raiz_der.clone()).is_err() {
            return false;
        }
        let Ok(hoja) = ParsedCertificate::try_from(hoja_der) else {
            return false;
        };
        if verify_server_cert_signed_by_trust_anchor(
            &hoja,
            &raices,
            intermedios,
            UnixTime::now(),
            tls_externo::proveedor()
                .signature_verification_algorithms
                .all,
        )
        .is_err()
        {
            return false;
        }
        tls_externo::aceptador(cadena, privada).is_ok()
    }

    fn generar_raiz(&self, ahora: DateTime<Utc>) -> Result<Raiz, Error> {
        let rng = SystemRandom::new();
        let doc = EcdsaKeyPair::generate_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, &rng)
            .map_err(|_| "No se pudo crear la clave de la autoridad propia.")?;
        let clave = EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, doc.as_ref(), &rng)
            .map_err(|_| "No se pudo leer la clave recién creada.")?;
        let cn = truncar(
            &format!("Pupitre de {} {}", self.dns[0], ahora.format("%Y-%m-%d")),
            64,
        );
        let nombre = der_cn(&cn);
        let bc = der_seq(&[&[0x01, 0x01, 0xFF], &[0x02, 0x01, 0x00]]);
        let ku = der_bit_string(1, &[0x06]);
        let nc = der_name_constraints(&self.dns, &self.ips);
        let ski = der_octet_string(&sha1(clave.public_key().as_ref()));
        let extensiones = [
            der_extension(OID_BASIC_CONSTRAINTS, true, &bc),
            der_extension(OID_KEY_USAGE, true, &ku),
            der_extension(OID_NAME_CONSTRAINTS, true, &nc),
            der_extension(OID_SKI, false, &ski),
        ];
        let der = firmar_certificado(
            &rng,
            &clave,
            clave.public_key().as_ref(),
            &nombre,
            &nombre,
            ahora - TimeDelta::days(1),
            ahora + TimeDelta::days(3650),
            &extensiones,
        )?;
        let cert = Certificate::from_der(&der)
            .map_err(|_| "El certificado de la autoridad propia no es válido.")?;
        guardar_pareja(&self.ruta("raiz.pem"), doc.as_ref(), &der)?;
        Ok((cert, CertificateDer::from(der), clave))
    }

    fn generar_servidor(
        &self,
        raiz: &Certificate,
        firma: &EcdsaKeyPair,
        ahora: DateTime<Utc>,
    ) -> Result<(), Error> {
        let rng = SystemRandom::new();
        let doc = EcdsaKeyPair::generate_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, &rng)
            .map_err(|_| "No se pudo crear la clave del servidor HTTPS.")?;
        let clave = EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, doc.as_ref(), &rng)
            .map_err(|_| "No se pudo leer la clave del servidor HTTPS.")?;
        let emisor = raiz
            .tbs_certificate()
            .subject()
            .to_der()
            .map_err(|_| "No se puede leer el nombre de la autoridad propia.")?;
        let sujeto = der_cn(&truncar(&self.dns[0], 64));
        let limite_raiz = raiz
            .tbs_certificate()
            .validity()
            .not_after
            .to_unix_duration()
            .as_secs() as i64;
        let fin_s = (ahora + TimeDelta::days(397)).timestamp().min(limite_raiz);
        let fin =
            DateTime::<Utc>::from_timestamp(fin_s, 0).ok_or("Fecha de caducidad no válida.")?;
        let bc = der_seq(&[]);
        let ku = der_bit_string(7, &[0x80]);
        let eku = der_seq(&[&der_oid(OID_SERVER_AUTH)]);
        let san = der_san(&self.dns, &self.ips);
        let ski = der_octet_string(&sha1(clave.public_key().as_ref()));
        let aki_clave = sha1(
            raiz.tbs_certificate()
                .subject_public_key_info()
                .subject_public_key
                .raw_bytes(),
        );
        let aki = der_seq(&[&der_tlv(0x80, &aki_clave)]);
        let extensiones = [
            der_extension(OID_BASIC_CONSTRAINTS, true, &bc),
            der_extension(OID_KEY_USAGE, true, &ku),
            der_extension(OID_EKU, false, &eku),
            der_extension(OID_SAN, false, &san),
            der_extension(OID_SKI, false, &ski),
            der_extension(OID_AKI, false, &aki),
        ];
        let der = firmar_certificado(
            &rng,
            firma,
            clave.public_key().as_ref(),
            &emisor,
            &sujeto,
            ahora - TimeDelta::days(1),
            fin,
            &extensiones,
        )?;
        guardar_pareja(&self.ruta("servidor.pem"), doc.as_ref(), &der)
    }

    pub(super) fn cargar_estado(&self) -> Result<tls_externo::EstadoTls, Error> {
        let ruta_raiz = self.ruta("raiz.pem");
        let ruta_serv = self.ruta("servidor.pem");
        let meta_serv =
            fs::metadata(&ruta_serv).map_err(|_| "Falta tls/servidor.pem de HTTPS propio.")?;
        if !meta_serv.is_file() || meta_serv.permissions().mode() & 0o077 != 0 {
            return Err("tls/servidor.pem debe ser un archivo privado.".into());
        }
        tls_externo::EstadoTls::leer(&ruta_raiz, &ruta_serv, || {
            let raiz = CertificateDer::from_pem_file(&ruta_raiz)
                .map_err(|_| "No se puede leer el certificado público de la autoridad propia.")?;
            let (cadena, privada) = tls_externo::leer_pareja(&ruta_serv, &ruta_serv)?;
            Ok((cadena, privada, Some(raiz.as_ref().to_vec())))
        })
    }

    pub(super) fn hsts() -> bool {
        env::var_os("VDI_HSTS").is_some_and(|v| v == "1")
    }
}

/// (nombres DNS, direcciones IP) sin repetir. Error si alguno no vale para un certificado.
pub(super) fn separar(nombres: &[String]) -> Result<(Vec<String>, Vec<IpAddr>), Error> {
    let mut dns = Vec::new();
    let mut ips = Vec::new();
    for crudo in nombres {
        let n = crudo.trim().to_ascii_lowercase();
        let n = n.trim_end_matches('.');
        if n.is_empty() {
            continue;
        }
        if let Ok(ip) = n.parse::<IpAddr>() {
            if !ips.contains(&ip) {
                ips.push(ip);
            }
            continue;
        }
        if !dns_valido(n) {
            return Err(format!("«{n}» no sirve como nombre del servidor.").into());
        }
        if !dns.iter().any(|x| x == n) {
            dns.push(n.to_owned());
        }
    }
    Ok((dns, ips))
}

fn dns_valido(n: &str) -> bool {
    if n.is_empty() || n.len() > 250 {
        return false;
    }
    n.split('.').all(|etiqueta| {
        let b = etiqueta.as_bytes();
        (1..=63).contains(&b.len())
            && b.iter()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')
            && b[0] != b'-'
            && b[b.len() - 1] != b'-'
    })
}

fn nombre_equipo() -> String {
    fs::read_to_string("/proc/sys/kernel/hostname")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "pupitre".into())
}

fn ahora_utc() -> Result<DateTime<Utc>, Error> {
    let s = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() as i64;
    DateTime::<Utc>::from_timestamp(s, 0).ok_or_else(|| "Reloj del sistema no válido.".into())
}

fn caducidad(cert: &Certificate) -> f64 {
    cert.tbs_certificate()
        .validity()
        .not_after
        .to_unix_duration()
        .as_secs_f64()
}

fn sans_coinciden(cert: &Certificate, dns: &[String], ips: &[IpAddr]) -> bool {
    let Ok(Some((_, SubjectAltName(lista)))) =
        cert.tbs_certificate().get_extension::<SubjectAltName>()
    else {
        return false;
    };
    if lista.len() != dns.len() + ips.len() {
        return false;
    }
    let mut i = 0;
    for d in dns {
        match &lista[i] {
            GeneralName::DnsName(v) if v.as_str() == d => i += 1,
            _ => return false,
        }
    }
    for &ip in ips {
        let esperado = bytes_ip(ip);
        match &lista[i] {
            GeneralName::IpAddress(v) if v.as_bytes() == esperado.as_slice() => i += 1,
            _ => return false,
        }
    }
    true
}

fn truncar(s: &str, max: usize) -> String {
    s.chars().take(max).collect()
}

fn bytes_ip(ip: IpAddr) -> Vec<u8> {
    match ip {
        IpAddr::V4(v4) => v4.octets().to_vec(),
        IpAddr::V6(v6) => v6.octets().to_vec(),
    }
}

fn red_ip(ip: IpAddr) -> Vec<u8> {
    match ip {
        IpAddr::V4(v4) => {
            let mut b = Vec::with_capacity(8);
            b.extend_from_slice(&v4.octets());
            b.extend_from_slice(&[0xFF; 4]);
            b
        }
        IpAddr::V6(v6) => {
            let mut b = Vec::with_capacity(32);
            b.extend_from_slice(&v6.octets());
            b.extend_from_slice(&[0xFF; 16]);
            b
        }
    }
}

/// Clave y certificado en un solo archivo, sustituido de golpe con permisos 0600.
fn guardar_pareja(ruta: &Path, clave_der: &[u8], cert_der: &[u8]) -> Result<(), Error> {
    let mut contenido = pem("PRIVATE KEY", clave_der);
    contenido.push_str(&pem("CERTIFICATE", cert_der));
    escribir(ruta, contenido.as_bytes())
}

/// Una copia recuperada a mano suele quedar a la vista de otras cuentas, y con esa clave se suplanta el portal.
fn cerrar(ruta: &Path) {
    if fs::metadata(ruta).is_ok_and(|m| m.permissions().mode() & 0o077 != 0) {
        eprintln!(
            "Otras cuentas del servidor podían leer la clave de la autoridad propia (tls/raiz.pem)."
        );
        if fs::set_permissions(ruta, fs::Permissions::from_mode(0o600)).is_err() {
            eprintln!("No se han podido quitar esos permisos. Quítalos con chmod 600.");
        }
    }
}

fn escribir(ruta: &Path, contenido: &[u8]) -> Result<(), Error> {
    let nombre = ruta.file_name().and_then(|n| n.to_str()).unwrap_or("tls");
    let tmp = ruta.with_file_name(format!("{nombre}.nuevo"));
    let _ = fs::remove_file(&tmp);
    let mut archivo = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)?;
    let escribir_todo = (|| -> Result<(), Error> {
        archivo.write_all(contenido)?;
        archivo.sync_all()?;
        Ok(())
    })();
    drop(archivo);
    if let Err(e) = escribir_todo {
        let _ = fs::remove_file(&tmp);
        return Err(e);
    }
    fs::rename(&tmp, ruta)?;
    Ok(())
}

fn pem(tipo: &str, der: &[u8]) -> String {
    let b64 = Base64::encode_string(der);
    let mut salida = format!("-----BEGIN {tipo}-----\n");
    for trozo in b64.as_bytes().chunks(64) {
        if let Ok(linea) = std::str::from_utf8(trozo) {
            salida.push_str(linea);
            salida.push('\n');
        }
    }
    salida.push_str(&format!("-----END {tipo}-----\n"));
    salida
}

// --- Codificación DER para certificados X.509 v3 con ECDSA P-256 ---

#[allow(clippy::too_many_arguments)]
fn firmar_certificado(
    rng: &SystemRandom,
    firma: &EcdsaKeyPair,
    publica: &[u8],
    emisor_der: &[u8],
    sujeto_der: &[u8],
    desde: DateTime<Utc>,
    hasta: DateTime<Utc>,
    extensiones: &[Vec<u8>],
) -> Result<Vec<u8>, Error> {
    let mut serie = rand::random::<[u8; 20]>();
    serie[0] &= 0x7F;
    if serie.iter().all(|&b| b == 0) {
        serie[19] = 1;
    }
    let version = der_tlv(0xA0, &[0x02, 0x01, 0x02]);
    let num_serie = der_entero(&serie);
    let alg = der_seq(&[&der_oid(OID_ECDSA_SHA256)]);
    let validez = der_seq(&[&der_tiempo(desde), &der_tiempo(hasta)]);
    let spki = der_seq(&[
        &der_seq(&[&der_oid(OID_EC_PUBLIC_KEY), &der_oid(OID_SECP256R1)]),
        &der_bit_string(0, publica),
    ]);
    let refs: Vec<&[u8]> = extensiones.iter().map(Vec::as_slice).collect();
    let exts = der_tlv(0xA3, &der_seq(&refs));
    let tbs = der_seq(&[
        &version, &num_serie, &alg, emisor_der, &validez, sujeto_der, &spki, &exts,
    ]);
    let sig = firma
        .sign(rng, &tbs)
        .map_err(|_| "No se pudo firmar el certificado HTTPS.")?;
    Ok(der_seq(&[&tbs, &alg, &der_bit_string(0, sig.as_ref())]))
}

fn der_tlv(etiqueta: u8, valor: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(valor.len() + 6);
    out.push(etiqueta);
    let n = valor.len();
    if n < 128 {
        out.push(n as u8);
    } else if n < 256 {
        out.push(0x81);
        out.push(n as u8);
    } else if n < 65_536 {
        out.push(0x82);
        out.push((n >> 8) as u8);
        out.push(n as u8);
    } else if n < 16_777_216 {
        out.push(0x83);
        out.push((n >> 16) as u8);
        out.push((n >> 8) as u8);
        out.push(n as u8);
    } else {
        out.push(0x84);
        out.extend_from_slice(&(n as u32).to_be_bytes());
    }
    out.extend_from_slice(valor);
    out
}

fn der_seq(partes: &[&[u8]]) -> Vec<u8> {
    let mut cuerpo = Vec::new();
    for p in partes {
        cuerpo.extend_from_slice(p);
    }
    der_tlv(0x30, &cuerpo)
}

fn der_set(partes: &[&[u8]]) -> Vec<u8> {
    let mut cuerpo = Vec::new();
    for p in partes {
        cuerpo.extend_from_slice(p);
    }
    der_tlv(0x31, &cuerpo)
}

fn der_oid(cuerpo: &[u8]) -> Vec<u8> {
    der_tlv(0x06, cuerpo)
}

fn der_octet_string(bytes: &[u8]) -> Vec<u8> {
    der_tlv(0x04, bytes)
}

fn der_bit_string(sin_usar: u8, bytes: &[u8]) -> Vec<u8> {
    let mut cuerpo = Vec::with_capacity(bytes.len() + 1);
    cuerpo.push(sin_usar);
    cuerpo.extend_from_slice(bytes);
    der_tlv(0x03, &cuerpo)
}

fn der_entero(bytes: &[u8]) -> Vec<u8> {
    let inicio = bytes
        .iter()
        .position(|&b| b != 0)
        .unwrap_or(bytes.len().saturating_sub(1));
    let limpio = &bytes[inicio..];
    if limpio.first().is_some_and(|&b| b & 0x80 != 0) {
        let mut con_cero = Vec::with_capacity(limpio.len() + 1);
        con_cero.push(0);
        con_cero.extend_from_slice(limpio);
        der_tlv(0x02, &con_cero)
    } else {
        der_tlv(0x02, limpio)
    }
}

fn der_tiempo(dt: DateTime<Utc>) -> Vec<u8> {
    if (1950..=2049).contains(&dt.year()) {
        let s = dt.format("%y%m%d%H%M%SZ").to_string();
        der_tlv(0x17, s.as_bytes())
    } else {
        let s = dt.format("%Y%m%d%H%M%SZ").to_string();
        der_tlv(0x18, s.as_bytes())
    }
}

fn der_cn(cn: &str) -> Vec<u8> {
    let atv = der_seq(&[&der_oid(OID_COMMON_NAME), &der_tlv(0x0C, cn.as_bytes())]);
    der_seq(&[&der_set(&[&atv])])
}

fn der_extension(oid: &[u8], critica: bool, valor: &[u8]) -> Vec<u8> {
    let oid = der_oid(oid);
    let oct = der_octet_string(valor);
    if critica {
        der_seq(&[&oid, &[0x01, 0x01, 0xFF], &oct])
    } else {
        der_seq(&[&oid, &oct])
    }
}

fn der_san(dns: &[String], ips: &[IpAddr]) -> Vec<u8> {
    let mut elementos = Vec::with_capacity(dns.len() + ips.len());
    for d in dns {
        elementos.push(der_tlv(0x82, d.as_bytes()));
    }
    for &ip in ips {
        elementos.push(der_tlv(0x87, &bytes_ip(ip)));
    }
    let refs: Vec<&[u8]> = elementos.iter().map(Vec::as_slice).collect();
    der_seq(&refs)
}

fn der_name_constraints(dns: &[String], ips: &[IpAddr]) -> Vec<u8> {
    let mut permitidos = Vec::new();
    for d in dns {
        permitidos.extend_from_slice(&der_seq(&[&der_tlv(0x82, d.as_bytes())]));
    }
    for &ip in ips {
        permitidos.extend_from_slice(&der_seq(&[&der_tlv(0x87, &red_ip(ip))]));
    }
    let perm = der_tlv(0xA0, &permitidos);
    if ips.is_empty() {
        let mut excluidos = Vec::new();
        excluidos.extend_from_slice(&der_seq(&[&der_tlv(0x87, &[0u8; 8])]));
        excluidos.extend_from_slice(&der_seq(&[&der_tlv(0x87, &[0u8; 32])]));
        let excl = der_tlv(0xA1, &excluidos);
        der_seq(&[&perm, &excl])
    } else {
        der_seq(&[&perm])
    }
}

/// SHA-1 (RFC 3174), solo para los identificadores SKI y AKI (RFC 5280), igual que Python.
fn sha1(datos: &[u8]) -> [u8; 20] {
    let mut h: [u32; 5] = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0];
    let mut msg = datos.to_vec();
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&((datos.len() as u64) * 8).to_be_bytes());
    for bloque in msg.as_chunks::<64>().0 {
        let mut w = [0u32; 80];
        for (i, c) in bloque.as_chunks::<4>().0.iter().enumerate() {
            w[i] = u32::from_be_bytes(*c);
        }
        for i in 16..80 {
            w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
        }
        let [mut a, mut b, mut c, mut d, mut e] = h;
        for (i, &wi) in w.iter().enumerate() {
            let (f, k) = match i {
                0..=19 => ((b & c) | ((!b) & d), 0x5A827999u32),
                20..=39 => (b ^ c ^ d, 0x6ED9EBA1u32),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1BBCDCu32),
                _ => (b ^ c ^ d, 0xCA62C1D6u32),
            };
            let t = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(wi);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = t;
        }
        for (x, y) in h.iter_mut().zip([a, b, c, d, e]) {
            *x = x.wrapping_add(y);
        }
    }
    let mut out = [0u8; 20];
    for (i, word) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use tokio_rustls::rustls::{client::verify_server_name, pki_types::ServerName};

    #[test]
    fn sha1_rfc3174() {
        let hex: String = sha1(b"abc").iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(hex, "a9993e364706816aba3e25717850c26c9cd0d89d");
    }

    #[test]
    fn separar_nombres_e_ips() -> Result<(), Error> {
        let (dns, ips) = separar(&[
            " LocalHost. ".into(),
            "127.0.0.1".into(),
            "localhost".into(),
            "::1".into(),
            "  ".into(),
            "127.0.0.1".into(),
        ])?;
        assert_eq!(dns, vec!["localhost"]);
        assert_eq!(
            ips,
            vec!["127.0.0.1".parse::<IpAddr>()?, "::1".parse::<IpAddr>()?]
        );
        for malo in [
            "-malo",
            "malo-",
            "a..b",
            "con espacio",
            "https://x.test",
            "*.ejemplo.test",
        ] {
            assert!(separar(&[malo.into()]).is_err(), "{malo}");
        }
        Ok(())
    }

    #[test]
    fn crea_reutiliza_renueva_y_restringe() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let carpeta = tmp.path().join("tls");
        let p = Propia::nueva(carpeta.clone(), &["localhost".into(), "127.0.0.1".into()])?;
        assert!(p.poner_al_dia()?);
        let modo_raiz = fs::metadata(p.ruta("raiz.pem"))?.permissions().mode() & 0o777;
        let modo_serv = fs::metadata(p.ruta("servidor.pem"))?.permissions().mode() & 0o777;
        assert_eq!((modo_raiz, modo_serv), (0o600, 0o600));
        let raiz_uno = fs::read(p.ruta("raiz.pem"))?;
        let serv_uno = fs::read(p.ruta("servidor.pem"))?;

        // Segunda pasada: no cambia nada.
        assert!(!p.poner_al_dia()?);
        assert_eq!(fs::read(p.ruta("raiz.pem"))?, raiz_uno);
        assert_eq!(fs::read(p.ruta("servidor.pem"))?, serv_uno);

        // Valida con rustls/webpki para los nombres permitidos y rechaza los ajenos.
        let estado = p.cargar_estado()?;
        assert_eq!(estado.certificado.nombres, vec!["localhost", "127.0.0.1"]);
        let raiz_der = CertificateDer::from(estado.raiz.ok_or("Falta raíz")?);
        let mut raices = RootCertStore::empty();
        raices.add(raiz_der)?;
        let cadena: Vec<_> =
            CertificateDer::pem_file_iter(p.ruta("servidor.pem"))?.collect::<Result<_, _>>()?;
        let hoja = ParsedCertificate::try_from(&cadena[0])?;
        verify_server_cert_signed_by_trust_anchor(
            &hoja,
            &raices,
            &[],
            UnixTime::now(),
            tls_externo::proveedor()
                .signature_verification_algorithms
                .all,
        )?;
        verify_server_name(&hoja, &ServerName::try_from("localhost")?)?;
        verify_server_name(&hoja, &ServerName::try_from("127.0.0.1")?)?;
        assert!(verify_server_name(&hoja, &ServerName::try_from("banco.test")?).is_err());

        // Si falta o se estropea servidor.pem, se renueva manteniendo la misma raíz.
        fs::write(p.ruta("servidor.pem"), b"roto")?;
        assert!(p.poner_al_dia()?);
        assert_eq!(fs::read(p.ruta("raiz.pem"))?, raiz_uno);
        assert_ne!(fs::read(p.ruta("servidor.pem"))?, serv_uno);

        // Si se añaden nombres que la raíz no cubre, se crea una raíz nueva.
        let p2 = Propia::nueva(carpeta.clone(), &["pupitre.test".into()])?;
        assert!(p2.poner_al_dia()?);
        assert_ne!(fs::read(p2.ruta("raiz.pem"))?, raiz_uno);

        // Sin IPs: la raíz excluye 0.0.0.0/0 y ::/0 en NameConstraints.
        let raiz_cert =
            Certificate::from_der(CertificateDer::from_pem_file(p2.ruta("raiz.pem"))?.as_ref())?;
        let (_, nc) = raiz_cert
            .tbs_certificate()
            .get_extension::<NameConstraints>()?
            .ok_or("Falta NameConstraints")?;
        assert_eq!(nc.excluded_subtrees.as_ref().map(Vec::len), Some(2));

        Ok(())
    }

    /// Con la autoridad a medias, dañada o sin poder leerla se avisa y no se toca ningún archivo.
    #[test]
    fn no_sustituye_una_autoridad_que_no_puede_usar() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let p = Propia::nueva(tmp.path().join("a"), &["localhost".into()])?;
        let otra = Propia::nueva(tmp.path().join("b"), &["localhost".into()])?;
        assert!(p.poner_al_dia()? && otra.poner_al_dia()?);
        let (raiz, serv) = (p.ruta("raiz.pem"), p.ruta("servidor.pem"));
        let (buena, buen_serv) = (fs::read_to_string(&raiz)?, fs::read(&serv)?);
        let ajena = fs::read_to_string(otra.ruta("raiz.pem"))?;
        let corte = "-----BEGIN CERTIFICATE-----";
        let partes = |t: &str| {
            t.split_once(corte)
                .map(|(k, c)| (k.to_owned(), format!("{corte}{c}")))
                .ok_or("Falta el certificado")
        };
        let ((clave, cert), (_, cert_ajeno)) = (partes(&buena)?, partes(&ajena)?);
        // Un nombre cambiado dentro del certificado: se lee bien, pero la firma ya no vale.
        let mut der = CertificateDer::from_pem_slice(cert.as_bytes())?.to_vec();
        let n = der
            .windows(9)
            .rposition(|v| v == b"localhost")
            .ok_or("Falta el nombre")?;
        der[n] = b'x';
        for (malo, dice) in [
            (String::new(), "certificado de la autoridad propia falta"),
            ("roto".into(), "certificado de la autoridad propia falta"),
            (clave.clone(), "certificado de la autoridad propia falta"),
            (cert, "clave de la autoridad propia falta"),
            (format!("{clave}{cert_ajeno}"), "no casan"),
            (
                format!("{clave}{}", pem("CERTIFICATE", &der)),
                "está dañado",
            ),
        ] {
            fs::write(&raiz, &malo)?;
            let e = p.poner_al_dia().err().ok_or("Debía fallar")?.to_string();
            assert!(e.contains(dice) && e.contains("tls/raiz.pem"), "{e}");
            assert_eq!(fs::read_to_string(&raiz)?, malo);
            assert_eq!(fs::read(&serv)?, buen_serv);
        }

        // Ni una carpeta en su sitio, ni un enlace que no lleva a nada, ni un servidor sin su autoridad.
        fs::remove_file(&raiz)?;
        assert!(p.poner_al_dia().is_err() && !raiz.exists());
        fs::create_dir(&raiz)?;
        assert!(p.poner_al_dia().is_err() && raiz.is_dir());
        fs::remove_dir(&raiz)?;
        std::os::unix::fs::symlink("nada", &raiz)?;
        assert!(p.poner_al_dia().is_err() && raiz.is_symlink());
        assert_eq!(fs::read(&serv)?, buen_serv);

        // Al recuperarla sigue todo igual. Y sin servidor.pem se rehace solo ese.
        fs::remove_file(&raiz)?;
        fs::write(&raiz, &buena)?;
        assert!(!p.poner_al_dia()?);
        fs::remove_file(&serv)?;
        assert!(p.poner_al_dia()?);
        assert_eq!(fs::read_to_string(&raiz)?, buena);
        Ok(())
    }

    #[test]
    fn una_sola_reserva() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let p = Propia::nueva(tmp.path().join("tls"), &["localhost".into()])?;
        let llave = p.reservar()?;
        assert!(p.reservar().is_err());
        drop(llave);
        p.reservar().map(|_| ())
    }
}
