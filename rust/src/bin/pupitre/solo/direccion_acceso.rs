//! Dirección pública del portal, sin consultar la red.
use super::*;
use std::net::Ipv6Addr;
use unicode_general_category::{GeneralCategory::*, get_general_category};
use unicode_normalization::UnicodeNormalization;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (m == Method::POST && camino == ["acceso", "ajustes", "direccion"])
        .then(|| Ruta::nueva(Rol::Admin, guardar).en_persona())
}

fn imprimible(c: char) -> bool {
    c == ' '
        || !matches!(
            get_general_category(c),
            Control
                | Format
                | PrivateUse
                | Unassigned
                | SpaceSeparator
                | LineSeparator
                | ParagraphSeparator
        )
}

fn puerto(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()) && s.parse::<u16>().is_ok()
}

fn origen(s: &str) -> bool {
    let Some((esquema, autoridad)) = s.split_once("://") else {
        return false;
    };
    if !(esquema.eq_ignore_ascii_case("https") || esquema.eq_ignore_ascii_case("http"))
        || autoridad.contains([' ', '/', '?', '#', '@', '\\'])
    {
        return false;
    }
    if let Some(ip) = autoridad.strip_prefix('[') {
        let Some((literal, sufijo)) = ip.split_once(']') else {
            return false;
        };
        let (ip, zona) = literal
            .split_once('%')
            .map_or((literal, None), |(i, z)| (i, Some(z)));
        return ip.parse::<Ipv6Addr>().is_ok()
            && zona.is_none_or(|z| {
                !z.is_empty()
                    && z.bytes()
                        .all(|c| c.is_ascii_alphanumeric() || b"-_.~".contains(&c))
            })
            && (sufijo.is_empty() || sufijo.strip_prefix(':').is_some_and(puerto));
    }
    let (host, sufijo) = autoridad
        .split_once(':')
        .map_or((autoridad, None), |(h, p)| (h, Some(p)));
    !host.is_empty()
        && host.nfkc().all(|c| {
            imprimible(c) && (!c.is_ascii() || c.is_ascii_alphanumeric() || "-_.".contains(c))
        })
        && sufijo.is_none_or(puerto)
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let texto = c.datos["direccion"]
        .as_str()
        .unwrap_or("")
        .trim_matches(|ch: char| ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}'));
    if texto.chars().count() > 300 || !texto.chars().all(imprimible) {
        return Ok(Cambio::fallo(
            StatusCode::BAD_REQUEST,
            "Revisa la dirección del portal.",
        ));
    }
    let base = texto.trim_end_matches('/');
    if !base.is_empty() && !origen(base) {
        return Ok(Cambio::fallo(
            StatusCode::BAD_REQUEST,
            "Escribe solo el principio de la dirección, por ejemplo https://pupitre.micentro.cat",
        ));
    }
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('direccion',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [json!(base).to_string()],
    )?;
    Ok(Cambio::bien("Cambia la dirección del portal"))
}
