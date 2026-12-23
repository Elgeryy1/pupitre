//! Comprueba el id_token de un proveedor OpenID Connect y saca de él la identidad.
use super::{Respuesta, StatusCode, Value, claves::vacio, claves_firma::Publica, error, json};
use base64ct::{Base64UrlUnpadded, Encoding};
use sha2::{Digest, Sha256, Sha384, Sha512};
use std::collections::BTreeMap;
use subtle::ConstantTimeEq;

pub(super) const GOOGLE: &str = "https://accounts.google.com";
/// Nunca «none» ni las de clave compartida. ES512 no la sabe comprobar ring: se rechaza.
const FIRMAS: [&str; 9] = [
    "RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "EdDSA",
];
const HOLGURA: f64 = 60.;

/// Textos y números enteros sueltos o en lista. Lo demás no cuenta.
pub(super) fn textos(v: &Value) -> Vec<String> {
    let uno = |v: &Value| match v {
        Value::String(s) => Some(s.clone()),
        Value::Number(n) if !n.is_f64() => Some(n.to_string()),
        _ => None,
    };
    match v {
        Value::Array(l) => l.iter().filter_map(uno).collect(),
        v => uno(v).into_iter().collect(),
    }
}

pub(super) fn mala() -> Respuesta {
    error(
        StatusCode::FORBIDDEN,
        "La respuesta del proveedor de acceso no es válida.",
    )
}

/// Una clave de las que publica el proveedor, con lo que dice de ella.
#[derive(Clone)]
pub(super) struct Clave {
    datos: Value,
    publica: Publica,
}

pub(super) fn claves(d: &Value) -> Vec<Clave> {
    d["keys"]
        .as_array()
        .into_iter()
        .flatten()
        .take(50)
        .filter_map(|x| {
            Some(Clave {
                publica: Publica::de_jwk(x)?,
                datos: json!({"kid":x["kid"],"use":x["use"],"alg":x["alg"]}),
            })
        })
        .collect()
}

pub(super) struct Partes<'a> {
    firmado: &'a str,
    firma: Vec<u8>,
    datos: Value,
    pub(super) algoritmo: String,
    pub(super) kid: Option<String>,
}

fn objeto(s: &str) -> Option<Value> {
    serde_json::from_slice::<Value>(&Base64UrlUnpadded::decode_vec(s).ok()?)
        .ok()
        .filter(Value::is_object)
}

pub(super) fn partir(ficha: &str) -> Option<Partes<'_>> {
    let (firmado, firma) = ficha.rsplit_once('.')?;
    let (cabecera, datos) = firmado.split_once('.')?;
    let cab = objeto(cabecera)?;
    let algoritmo = cab["alg"].as_str().filter(|a| FIRMAS.contains(a))?;
    if cab.get("crit").is_some() || cab.get("b64").is_some() {
        return None; // cambian cómo se lee la firma y aquí no se entienden
    }
    let kid = match cab.get("kid") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) => Some(s.clone()),
        Some(_) => return None,
    };
    Some(Partes {
        firmado,
        firma: Base64UrlUnpadded::decode_vec(firma).ok()?,
        datos: objeto(datos)?,
        algoritmo: algoritmo.to_owned(),
        kid,
    })
}

impl Partes<'_> {
    /// La única clave que puede haber firmado. Con dos candidatas no se elige.
    pub(super) fn elegir<'a>(&self, claves: &'a [Clave]) -> Option<&'a Clave> {
        let mut valen = claves.iter().filter(|k| {
            let d = &k.datos;
            self.kid.as_deref().is_none_or(|kid| d["kid"] == kid)
                && (d["use"].is_null() || d["use"] == "sig")
                && (d["alg"].is_null() || d["alg"] == self.algoritmo.as_str())
        });
        valen.next().filter(|_| valen.next().is_none())
    }

    /// Los datos, si la firma vale y son para este portal, de ese emisor, de ahora y de esta entrada.
    pub(super) fn comprobar(
        self,
        clave: &Clave,
        cfg: &Value,
        nonce: &str,
        acceso: Option<&str>,
        ahora: f64,
    ) -> Option<Value> {
        if !clave
            .publica
            .firma_vale(&self.algoritmo, self.firmado.as_bytes(), &self.firma)
        {
            return None;
        }
        let d = &self.datos;
        let cliente = cfg["cliente"].as_str().filter(|s| !s.is_empty())?;
        let emisor = cfg["emisor"].as_str().filter(|s| !s.is_empty())?;
        let (caduca, hecha) = (d["exp"].as_f64()?, d["iat"].as_f64()?);
        let desde = match d.get("nbf") {
            None | Some(Value::Null) => 0.,
            Some(n) => n.as_f64()?,
        };
        let para = match &d["aud"] {
            Value::String(s) => vec![s.as_str()],
            Value::Array(l) => l.iter().map(Value::as_str).collect::<Option<_>>()?,
            _ => return None,
        };
        let parte = d.get("azp");
        let sub = d["sub"].as_str()?.chars().count();
        let bien = d["iss"] == emisor
            && para.contains(&cliente)
            && (para.len() == 1 || parte.is_some())
            && parte.is_none_or(|p| p == cliente)
            && caduca > ahora - HOLGURA
            && desde <= ahora + HOLGURA
            && hecha <= ahora + HOLGURA
            && ahora - hecha <= 3600.
            && (1..=255).contains(&sub)
            && !nonce.is_empty()
            && bool::from(d["nonce"].as_str()?.as_bytes().ct_eq(nonce.as_bytes()));
        if !bien || !acceso.is_none_or(|a| self.es_su_acceso(a)) {
            return None;
        }
        Some(self.datos)
    }

    /// «at_hash» ata la clave de acceso al id_token: la primera mitad de su resumen.
    fn es_su_acceso(&self, acceso: &str) -> bool {
        let Some(dicho) = self.datos.get("at_hash") else {
            return true;
        };
        let resumen = match self.algoritmo.get(2..) {
            Some("256") => Sha256::digest(acceso).to_vec(),
            Some("384") => Sha384::digest(acceso).to_vec(),
            Some("512") => Sha512::digest(acceso).to_vec(),
            _ => return true,
        };
        let medio = Base64UrlUnpadded::encode_string(&resumen[..resumen.len() / 2]);
        dicho
            .as_str()
            .is_some_and(|s| bool::from(s.as_bytes().ct_eq(medio.as_bytes())))
    }
}

pub(super) fn identidad(cfg: &Value, d: &Value) -> Value {
    let campo = |k: &str| cfg[k].as_str().filter(|s| !s.is_empty());
    let primero = |k: &str| textos(&d[k]).into_iter().next().unwrap_or_default();
    let emisor = cfg["emisor"].as_str().unwrap_or_default();
    let mut fiable = d["email_verified"] == true
        || d["email_verified"] == "true"
        || cfg["correo_fiable"] == true;
    if emisor == GOOGLE && !vacio(&cfg["dominios"]) {
        // Google solo responde del dominio si la cuenta es de esa organización.
        let suyo = d["hd"].as_str().unwrap_or_default().to_lowercase();
        fiable &= textos(&cfg["dominios"]).contains(&suyo);
    }
    let atributos: BTreeMap<_, _> = ["categoria_atributo", "grupo_atributo"]
        .into_iter()
        .filter_map(campo)
        .map(|n| (n, textos(&d[n])))
        .collect();
    json!({
        "externo": format!("{emisor}|{}", d["sub"].as_str().unwrap_or_default()),
        "usuario": primero("preferred_username"),
        "nombre": primero("name"),
        "correo": d["email"].as_str().unwrap_or_default(),
        "correo_fiable": fiable,
        "grupos": campo("campo_grupos").map(|n| textos(&d[n])).unwrap_or_default(),
        "atributos": atributos,
    })
}

/// Lo que se necesita y no viene en el id_token: hay que pedirlo aparte.
pub(super) fn falta(cfg: &Value, d: &Value) -> bool {
    ["campo_grupos", "categoria_atributo", "grupo_atributo"]
        .into_iter()
        .filter_map(|k| cfg[k].as_str().filter(|s| !s.is_empty()))
        .chain(["email", "name"])
        .any(|k| d.get(k).is_none())
}
