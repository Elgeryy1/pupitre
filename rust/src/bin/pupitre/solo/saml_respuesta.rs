//! Lee la respuesta de un proveedor SAML. Todo sale de la aserción firmada; en lo dudoso, se rechaza.
use super::{
    Respuesta, StatusCode, Value, claves_firma::Publica, error, json, oidc_ficha::textos, xml_firma,
};
use chrono::NaiveDateTime;
use std::collections::BTreeMap;
use xml_firma::{DS, Nodo, en_base64};

pub(super) const PROTOCOLO: &str = "urn:oasis:names:tc:SAML:2.0:protocol";
pub(super) const ASERCION: &str = "urn:oasis:names:tc:SAML:2.0:assertion";
pub(super) const BIEN: &str = "urn:oasis:names:tc:SAML:2.0:status:Success";
const PORTADOR: &str = "urn:oasis:names:tc:SAML:2.0:cm:bearer";
/// Segundos que pueden ir desajustados los relojes al mirar las condiciones.
const DESFASE: i64 = 300;
const NOMBRES: [(&str, &[&str]); 3] = [
    (
        "usuario",
        &[
            "uid",
            "urn:oid:0.9.2342.19200300.100.1.1",
            "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
        ],
    ),
    (
        "nombre",
        &[
            "displayName",
            "cn",
            "urn:oid:2.16.840.1.113730.3.1.241",
            "urn:oid:2.5.4.3",
            "http://schemas.microsoft.com/identity/claims/displayname",
        ],
    ),
    (
        "correo",
        &[
            "mail",
            "email",
            "urn:oid:0.9.2342.19200300.100.1.3",
            "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
        ],
    ),
];

/// Las claves de los certificados guardados. Nunca las que traiga el mensaje.
pub(super) fn claves(cfg: &Value) -> Vec<Publica> {
    textos(&cfg["idp"]["certs"])
        .iter()
        .filter_map(|c| Publica::de_certificado(&en_base64(c)?))
        .collect()
}

/// «AAAA-MM-DDThh:mm:ss(.s+)?Z», en segundos. La fracción no cuenta.
pub(super) fn instante(s: &str) -> Option<i64> {
    let s = s.strip_suffix('Z')?;
    let (entero, fraccion) = s.split_once('.').unwrap_or((s, "0"));
    if entero.len() != 19
        || !entero.is_ascii()
        || fraccion.is_empty()
        || !fraccion.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    Some(
        NaiveDateTime::parse_from_str(entero, "%Y-%m-%dT%H:%M:%S")
            .ok()?
            .and_utc()
            .timestamp(),
    )
}

/// Un plazo que puede faltar. Si está, tiene que entenderse.
fn plazo(n: &Nodo, nombre: &str) -> Option<Option<i64>> {
    match n.atributo(nombre) {
        None => Some(None),
        Some(s) => instante(s).map(Some),
    }
}

fn no_vacio<'a>(n: &'a Nodo, nombre: &str) -> Option<&'a str> {
    n.atributo(nombre).filter(|s| !s.is_empty())
}

struct Leida {
    salida: Value,
    nombre: String,
    formato: Option<String>,
    atributos: BTreeMap<String, Vec<String>>,
}

fn leer(raiz: &Nodo, cfg: &Value, vuelta: &str, peticion: &str, ahora: i64) -> Option<Leida> {
    let emisor = cfg["idp"]["entityId"].as_str().filter(|s| !s.is_empty())?;
    let entidad = format!("{vuelta}/metadatos");
    let de_el = |n: &Nodo| n.texto().is_some_and(|t| t == emisor);
    // Una sola aserción en todo el documento, sin cifrar, y firmas solo en su sitio: nada que envolver.
    let sobran = raiz.cuenta(&|n| {
        n.es(ASERCION, "EncryptedAssertion")
            || n.es(ASERCION, "EncryptedID")
            || n.es(ASERCION, "EncryptedAttribute")
    });
    let suya = usize::from(raiz.uno(DS, "Signature").is_some());
    let bien = raiz.es(PROTOCOLO, "Response")
        && raiz.atributo("Version") == Some("2.0")
        && no_vacio(raiz, "ID").is_some()
        && raiz.ordenado(&[
            (ASERCION, "Issuer", 0, 1),
            (DS, "Signature", 0, 1),
            (PROTOCOLO, "Extensions", 0, 1),
            (PROTOCOLO, "Status", 1, 1),
            (ASERCION, "Assertion", 1, 1),
        ])
        && sobran == 0
        && raiz.cuenta(&|n| n.es(ASERCION, "Assertion")) == 1
        && raiz.cuenta(&|n| n.es(DS, "Signature")) == 1 + suya
        && raiz.sin_repetidos()
        && raiz.uno(ASERCION, "Issuer").is_none_or(de_el)
        && raiz.atributo("InResponseTo").is_none_or(|x| x == peticion)
        && raiz.atributo("Destination").is_none_or(|x| x == vuelta);
    let estado = raiz.uno(PROTOCOLO, "Status")?;
    if !bien || estado.uno(PROTOCOLO, "StatusCode")?.atributo("Value") != Some(BIEN) {
        return None;
    }
    let a = raiz.uno(ASERCION, "Assertion")?;
    let claves = claves(cfg);
    if !a.firmado(&claves) || suya == 1 && !raiz.firmado(&claves) {
        return None;
    }

    // Desde aquí solo se lee de «a», el mismo elemento cuya firma se acaba de comprobar.
    let bien = a.atributo("Version") == Some("2.0")
        && a.ordenado(&[
            (ASERCION, "Issuer", 1, 1),
            (DS, "Signature", 1, 1),
            (ASERCION, "Subject", 1, 1),
            (ASERCION, "Conditions", 1, 1),
            (ASERCION, "Advice", 0, 1),
            (ASERCION, "AttributeStatement", 0, 100),
            (ASERCION, "AuthnStatement", 1, 1),
            (ASERCION, "AttributeStatement", 0, 100),
        ])
        && de_el(a.uno(ASERCION, "Issuer")?);
    if !bien || !condiciones(a.uno(ASERCION, "Conditions")?, &entidad, ahora)? {
        return None;
    }
    let sujeto = a.uno(ASERCION, "Subject")?;
    if !sujeto.ordenado(&[
        (ASERCION, "NameID", 1, 1),
        (ASERCION, "SubjectConfirmation", 1, 10),
    ]) {
        return None;
    }
    let mut portador = false;
    for c in sujeto.todos(ASERCION, "SubjectConfirmation") {
        if !c.ordenado(&[
            (ASERCION, "NameID", 0, 1),
            (ASERCION, "SubjectConfirmationData", 0, 1),
        ]) {
            return None;
        }
        let Some(d) = c.uno(ASERCION, "SubjectConfirmationData") else {
            continue;
        };
        // Todas dicen a qué petición contestan, a dónde van y hasta cuándo valen.
        let hasta = instante(d.atributo("NotOnOrAfter")?)?;
        if d.atributo("InResponseTo") != Some(peticion) || d.atributo("Recipient") != Some(vuelta) {
            return None;
        }
        let desde = plazo(d, "NotBefore")?.is_none_or(|t| t <= ahora);
        portador |= c.atributo("Method") == Some(PORTADOR) && ahora < hasta && desde;
    }
    let sesion = a.uno(ASERCION, "AuthnStatement")?;
    if !portador || plazo(sesion, "SessionNotOnOrAfter")?.is_some_and(|t| t <= ahora) {
        return None;
    }
    let id = sujeto.uno(ASERCION, "NameID")?;
    let nombre = id.texto().filter(|s| !s.is_empty())?;
    let para = no_vacio(id, "SPNameQualifier");
    if para.is_some_and(|x| x != entidad) {
        return None;
    }
    let formato = no_vacio(id, "Format");
    Some(Leida {
        salida: json!({"n":nombre,"f":formato,"q":no_vacio(id, "NameQualifier"),"s":para,
            "i":sesion.atributo("SessionIndex")}),
        formato: formato.map(str::to_owned),
        nombre,
        atributos: atributos(a)?,
    })
}

fn condiciones(n: &Nodo, entidad: &str, ahora: i64) -> Option<bool> {
    let desde = plazo(n, "NotBefore")?.is_none_or(|t| t <= ahora + DESFASE);
    let hasta = plazo(n, "NotOnOrAfter")?.is_none_or(|t| ahora < t + DESFASE);
    let mut para_mi = 0;
    for c in n.nodos() {
        if c.es(ASERCION, "AudienceRestriction") {
            if !c
                .todos(ASERCION, "Audience")
                .any(|x| x.texto().is_some_and(|t| t == entidad))
            {
                return None;
            }
            para_mi += 1;
        } else if !c.es(ASERCION, "OneTimeUse") && !c.es(ASERCION, "ProxyRestriction") {
            return None; // una condición que no se entiende no se da por cumplida
        }
    }
    Some(desde && hasta && para_mi > 0)
}

/// Por nombre y por nombre corto; si coinciden, manda el nombre. Los repetidos se juntan.
fn atributos(a: &Nodo) -> Option<BTreeMap<String, Vec<String>>> {
    let (mut cortos, mut res) = (BTreeMap::new(), BTreeMap::new());
    for grupo in a.todos(ASERCION, "AttributeStatement") {
        if !grupo.ordenado(&[(ASERCION, "Attribute", 1, usize::MAX)]) {
            return None;
        }
        for x in grupo.nodos() {
            let valores: Vec<String> = x
                .todos(ASERCION, "AttributeValue")
                .map(|v| v.principio().trim().to_owned())
                .filter(|v| !v.is_empty())
                .collect();
            for (clave, donde) in [("FriendlyName", &mut cortos), ("Name", &mut res)] {
                if let Some(k) = no_vacio(x, clave) {
                    donde
                        .entry(k.to_owned())
                        .or_insert_with(Vec::new)
                        .extend(valores.iter().cloned());
                }
            }
        }
    }
    for (k, v) in cortos {
        res.entry(k).or_insert(v);
    }
    Some(res)
}

/// La identidad que da la respuesta a esa petición. `vuelta` es la dirección a la que tenía que llegar.
pub(super) fn comprobar(
    cfg: &Value,
    vuelta: &str,
    respuesta: &str,
    peticion: &str,
    ahora: i64,
) -> Result<Value, Respuesta> {
    let leida = en_base64(respuesta)
        .and_then(|crudo| Nodo::leer(&crudo))
        .and_then(|raiz| leer(&raiz, cfg, vuelta, peticion, ahora))
        .ok_or_else(|| {
            error(
                StatusCode::FORBIDDEN,
                "La respuesta del proveedor de acceso no es válida.",
            )
        })?;
    let elegido = |k: &str| cfg[k].as_str().filter(|s| !s.is_empty());
    let valores = |n: &str| leida.atributos.get(n).cloned().unwrap_or_default();
    let primero = |n: &str| valores(n).into_iter().next().unwrap_or_default();
    let externo = match elegido("atributo_id") {
        Some(n) => primero(n),
        // Uno pasajero cambia cada vez: no sirve para reconocer a nadie.
        None if leida
            .formato
            .as_deref()
            .is_some_and(|f| f.ends_with(":transient")) =>
        {
            String::new()
        }
        None => leida.nombre.clone(),
    };
    if externo.is_empty() {
        return Err(error(
            StatusCode::BAD_GATEWAY,
            "El proveedor no da un identificador fijo de la persona. Hay que elegir otro atributo en la configuración.",
        ));
    }
    let atributos: BTreeMap<_, _> = ["categoria_atributo", "grupo_atributo"]
        .into_iter()
        .filter_map(elegido)
        .map(|n| (n, valores(n)))
        .collect();
    let mut ident = json!({
        "externo": format!("{}|{externo}", cfg["idp"]["entityId"].as_str().unwrap_or_default()),
        "correo_fiable": true,
        "salida": leida.salida,
        "grupos": elegido("atributo_grupos").map(valores).unwrap_or_default(),
        "atributos": atributos,
    });
    for (campo, nombres) in NOMBRES {
        ident[campo] = match elegido(&format!("atributo_{campo}")) {
            Some(n) => primero(n),
            None => nombres
                .iter()
                .map(|n| primero(n))
                .find(|v| !v.is_empty())
                .unwrap_or_default(),
        }
        .into();
    }
    Ok(ident)
}

#[test]
fn fechas_saml() {
    assert_eq!(instante("1970-01-01T00:01:00Z"), Some(60));
    assert_eq!(instante("1970-01-01T00:01:00.999Z"), Some(60));
    for mal in [
        "",
        "Z",
        "1970-01-01T00:01:00",
        "1970-01-01T00:01:00.Z",
        "1970-01-01T00:01:00+01:00",
        "1970-13-01T00:01:00Z",
        "1970-01-01 00:01:00Z",
    ] {
        assert_eq!(instante(mal), None, "{mal}");
    }
}
