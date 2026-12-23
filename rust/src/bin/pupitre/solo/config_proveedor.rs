//! Validación de los ajustes propios de LDAP, Google y OpenID Connect.
use super::reparto_externo::corto;
use super::{Respuesta, StatusCode, Value, ajustes_correo::servidor, claves, error, json};
use std::net::IpAddr;
use url::Url;

fn emisor(d: &Value) -> Result<&str, String> {
    let valor = corto(&d["emisor"], "el emisor", 500, false)?;
    let invalida = "La dirección del emisor no es válida.";
    let (esquema, resto) = valor.split_once("://").ok_or(invalida)?;
    let autoridad = resto.split(['/', '?', '#']).next().unwrap_or_default();
    if autoridad.is_empty() || autoridad.contains(['@', '\\']) || valor.contains(' ') {
        return Err(invalida.into());
    }
    let url = Url::parse(valor).map_err(|_| invalida)?;
    if !url.scheme().eq_ignore_ascii_case(esquema) || url.host().is_none() {
        return Err(invalida.into());
    }
    // Url normaliza las direcciones IPv4 abreviadas. Solo se permite HTTP con un nodo local literal.
    let nodo = if let Some(ipv6) = autoridad.strip_prefix('[') {
        ipv6.split(']').next().unwrap_or_default()
    } else {
        autoridad.split(':').next().unwrap_or_default()
    };
    let local = nodo.eq_ignore_ascii_case("localhost")
        || nodo.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback());
    if url.scheme() != "https" && !(url.scheme() == "http" && local) {
        return Err("La dirección del emisor debe empezar por https://".into());
    }
    Ok(valor)
}

fn asercion(filtro: &str) -> bool {
    let Some((izquierda, _)) = filtro.split_once('=') else {
        return false;
    };
    let Some(extensible) = izquierda.strip_suffix(':') else {
        return !izquierda
            .trim_end_matches(['<', '>', '~'])
            .trim()
            .is_empty();
    };
    match extensible.trim().split(':').collect::<Vec<_>>().as_slice() {
        [atributo] => !atributo.is_empty(),
        [atributo, regla] => {
            !atributo.is_empty() || (!regla.is_empty() && !regla.trim().eq_ignore_ascii_case("dn"))
        }
        [atributo, dn, regla] => {
            dn.trim().eq_ignore_ascii_case("dn") && (!atributo.is_empty() || !regla.is_empty())
        }
        _ => false,
    }
}

fn resto_filtro(entrada: &str) -> Option<&str> {
    let entrada = entrada.trim_start().strip_prefix('(')?.trim_start();
    if let Some(hijo) = entrada.strip_prefix('!') {
        resto_filtro(hijo)?.trim_start().strip_prefix(')')
    } else if let Some(hijos) = entrada.strip_prefix(['&', '|']) {
        let mut resto = resto_filtro(hijos)?.trim_start();
        while resto.starts_with('(') {
            resto = resto_filtro(resto)?.trim_start();
        }
        resto.strip_prefix(')')
    } else {
        let fin = entrada.find(['(', ')'])?;
        if !asercion(&entrada[..fin]) {
            return None;
        }
        entrada[fin..].strip_prefix(')')
    }
}

fn filtro<'a>(valor: &'a str, defecto: &'a str, campo: &str) -> Result<&'a str, String> {
    let valor = if valor.is_empty() { defecto } else { valor };
    if !valor.contains(campo) {
        return Err(format!("El filtro debe contener {campo}."));
    }
    if resto_filtro(valor) != Some("") {
        return Err("El filtro no está bien escrito. Revisa los paréntesis.".into());
    }
    Ok(valor)
}

fn ldap(d: &Value, c: &mut Value) -> Result<(), String> {
    let cifrado = d["cifrado"].as_str().unwrap_or_default();
    let defecto = match cifrado {
        "ldaps" => 636,
        "starttls" | "no" => 389,
        _ => return Err("Elige cómo se cifra la conexión.".into()),
    };
    let nodo = corto(&d["servidor"], "el servidor", 253, false)?.to_lowercase();
    if !servidor(&nodo) {
        return Err(
            "Escribe solo el nombre o la dirección del servidor, sin «ldap://» ni barras.".into(),
        );
    }
    let puerto = if claves::vacio(&d["puerto"]) {
        defecto
    } else {
        d["puerto"]
            .as_u64()
            .filter(|v| (1..=65535).contains(v))
            .ok_or("Revisa el puerto: entre 1 y 65535.")?
    };
    c["servidor"] = json!(nodo);
    c["puerto"] = json!(puerto);
    c["cifrado"] = json!(cifrado);
    c["comprobar"] = json!(d["comprobar"].as_bool() != Some(false));
    c["cuenta"] = json!(corto(&d["cuenta"], "la cuenta de servicio", 500, true)?);
    c["base"] = json!(corto(&d["base"], "la base de búsqueda", 500, false)?);
    c["filtro"] = json!(filtro(
        corto(&d["filtro"], "el filtro", 500, true)?,
        "(&(objectClass=person)(uid={usuario}))",
        "{usuario}"
    )?);
    let base_grupos = corto(&d["base_grupos"], "la base de grupos", 500, true)?;
    c["base_grupos"] = json!(base_grupos);
    c["filtro_grupos"] = json!(if base_grupos.is_empty() {
        ""
    } else {
        filtro(
            corto(&d["filtro_grupos"], "el filtro de grupos", 500, true)?,
            "(member={dn})",
            "{dn}",
        )?
    });
    for (k, defecto) in [
        ("atributo_id", "entryUUID"),
        ("atributo_usuario", "uid"),
        ("atributo_nombre", "cn"),
        ("atributo_correo", "mail"),
        ("atributo_grupos", "memberOf"),
    ] {
        let valor = corto(&d[k], "los atributos", 60, true)?;
        c[k] = json!(if valor.is_empty() { defecto } else { valor });
    }
    let invalidos = c.as_object().into_iter().flatten().any(|(k, v)| {
        (k.starts_with("atributo_") || k.ends_with("_atributo"))
            && !v
                .as_str()
                .unwrap_or_default()
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b';' | b'-'))
    });
    if invalidos {
        return Err(
            "Los nombres de los atributos solo llevan letras, números, puntos y guiones.".into(),
        );
    }
    Ok(())
}

fn oidc(d: &Value, c: &mut Value, google: bool) -> Result<(), String> {
    const AMBITOS: &str = "openid email profile";
    c["emisor"] = json!(if google {
        "https://accounts.google.com"
    } else {
        emisor(d)?
    });
    c["cliente"] = json!(corto(
        &d["cliente"],
        "el identificador de cliente",
        500,
        false
    )?);
    let ambitos = if google {
        ""
    } else {
        corto(&d["ambitos"], "los permisos que se piden", 300, true)?
    };
    let ambitos = if ambitos.is_empty() { AMBITOS } else { ambitos };
    c["ambitos"] = json!(ambitos);
    c["correo_fiable"] = json!(!google && d["correo_fiable"].as_bool() == Some(true));
    let campo = if google {
        ""
    } else {
        corto(&d["campo_grupos"], "el campo de grupos", 100, true)?
    };
    c["campo_grupos"] = json!(campo);
    if google && c["alta"].as_bool() == Some(true) && claves::vacio(&c["dominios"]) {
        return Err(
            "Escribe los dominios de tu centro. Si no, cualquier cuenta de Google podría entrar."
                .into(),
        );
    }
    if !ambitos.split_whitespace().any(|a| a == "openid") {
        return Err("Entre los permisos que se piden debe estar «openid».".into());
    }
    if !claves::vacio(&c["reglas"]) && campo.is_empty() {
        return Err(if google {
            "Google no dice a qué grupos pertenece cada persona: quita las reglas."
        } else {
            "Para usar reglas, escribe en qué atributo vienen los grupos."
        }
        .into());
    }
    Ok(())
}

pub(super) fn propios(tipo: &str, datos: &Value, comunes: &mut Value) -> Result<(), Respuesta> {
    match tipo {
        "ldap" => ldap(datos, comunes),
        "google" | "oidc" => oidc(datos, comunes, tipo == "google"),
        _ => Err("Elige el tipo de proveedor.".into()),
    }
    .map_err(|mensaje| error(StatusCode::BAD_REQUEST, &mensaje))
}
