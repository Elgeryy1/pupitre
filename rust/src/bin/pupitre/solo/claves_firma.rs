//! Claves públicas de los proveedores. Cada algoritmo exige su tipo de clave: no hay firmas compartidas ni «none».
use base64ct::{Base64UrlUnpadded, Encoding};
use ring::signature::{
    ECDSA_P256_SHA256_FIXED, ECDSA_P384_SHA384_FIXED, ED25519, RSA_PKCS1_2048_8192_SHA256,
    RSA_PKCS1_2048_8192_SHA384, RSA_PKCS1_2048_8192_SHA512, RSA_PSS_2048_8192_SHA256,
    RSA_PSS_2048_8192_SHA384, RSA_PSS_2048_8192_SHA512, RsaPublicKeyComponents, UnparsedPublicKey,
};
use serde_json::Value;
use x509_cert::{Certificate, der::Decode};

const RSA: &str = "1.2.840.113549.1.1.1";
const EC: &str = "1.2.840.10045.2.1";

#[derive(Clone)]
pub(super) enum Publica {
    RsaDer(Vec<u8>),
    Rsa { n: Vec<u8>, e: Vec<u8> },
    P256(Vec<u8>),
    P384(Vec<u8>),
    Ed(Vec<u8>),
}

impl Publica {
    /// De un certificado en DER. No se mira su caducidad: vale mientras esté en los metadatos guardados.
    pub(super) fn de_certificado(der: &[u8]) -> Option<Self> {
        let cert = Certificate::from_der(der).ok()?;
        let info = cert.tbs_certificate().subject_public_key_info();
        let clave = info.subject_public_key.raw_bytes().to_vec();
        match info.algorithm.oid.to_string().as_str() {
            RSA => Some(Self::RsaDer(clave)),
            EC => Self::punto(clave),
            _ => None,
        }
    }

    // ring comprueba después que el punto sea de esa curva.
    fn punto(clave: Vec<u8>) -> Option<Self> {
        match clave.len() {
            65 => Some(Self::P256(clave)),
            97 => Some(Self::P384(clave)),
            _ => None,
        }
    }

    pub(super) fn de_jwk(x: &Value) -> Option<Self> {
        let campo = |k: &str| Base64UrlUnpadded::decode_vec(x[k].as_str()?).ok();
        let entero = |k: &str| {
            let v = campo(k)?;
            let i = v.iter().position(|b| *b != 0)?;
            Some(v[i..].to_vec())
        };
        match x["kty"].as_str()? {
            "RSA" => Some(Self::Rsa {
                n: entero("n")?,
                e: entero("e")?,
            }),
            "EC" => {
                let medio = match x["crv"].as_str()? {
                    "P-256" => 32,
                    "P-384" => 48,
                    _ => return None,
                };
                let (a, b) = (campo("x")?, campo("y")?);
                if a.len() != medio || b.len() != medio {
                    return None;
                }
                Self::punto([&[4], a.as_slice(), &b].concat())
            }
            "OKP" if x["crv"] == "Ed25519" => campo("x").filter(|v| v.len() == 32).map(Self::Ed),
            _ => None,
        }
    }

    pub(super) fn firma_vale(&self, algoritmo: &str, mensaje: &[u8], firma: &[u8]) -> bool {
        let rsa = match algoritmo {
            "RS256" => Some(&RSA_PKCS1_2048_8192_SHA256),
            "RS384" => Some(&RSA_PKCS1_2048_8192_SHA384),
            "RS512" => Some(&RSA_PKCS1_2048_8192_SHA512),
            "PS256" => Some(&RSA_PSS_2048_8192_SHA256),
            "PS384" => Some(&RSA_PSS_2048_8192_SHA384),
            "PS512" => Some(&RSA_PSS_2048_8192_SHA512),
            _ => None,
        };
        let resultado = match (self, algoritmo, rsa) {
            (Self::RsaDer(k), _, Some(p)) => UnparsedPublicKey::new(p, k).verify(mensaje, firma),
            (Self::Rsa { n, e }, _, Some(p)) => {
                RsaPublicKeyComponents { n, e }.verify(p, mensaje, firma)
            }
            (Self::P256(k), "ES256", _) => {
                UnparsedPublicKey::new(&ECDSA_P256_SHA256_FIXED, k).verify(mensaje, firma)
            }
            (Self::P384(k), "ES384", _) => {
                UnparsedPublicKey::new(&ECDSA_P384_SHA384_FIXED, k).verify(mensaje, firma)
            }
            (Self::Ed(k), "EdDSA", _) => UnparsedPublicKey::new(&ED25519, k).verify(mensaje, firma),
            _ => return false,
        };
        resultado.is_ok()
    }
}
