//! Las páginas propias que se ven en el puerto de una web.
use super::*;

pub(super) const AQUI: &str = "/.pupitre/";
const ESTILO: &str = include_str!("estilo.css");
const LIMPIA: &str = include_str!("limpia.js");
const CSP: &str = "default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'";
pub(super) const HTML: &str = "text/html; charset=utf-8";

pub(super) fn escapar(t: &str) -> String {
    t.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}

pub(super) fn poner(r: &mut Respuesta, cabeceras: &[(&'static str, &'static str)]) {
    for (k, v) in cabeceras {
        r.headers_mut().insert(*k, HeaderValue::from_static(v));
    }
}

/// `mas` y `guion` son HTML ya escapado.
fn con(titulo: &str, dice: &str, estado: u16, mas: &str, guion: &str) -> Respuesta {
    let (titulo, dice) = (escapar(titulo), escapar(dice));
    let t = format!(
        r#"<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo}</title><link rel="stylesheet" href="{AQUI}estilo.css">{guion}</head><body><main><h1>{titulo}</h1><p>{dice}</p>{mas}</main></body></html>"#
    );
    let estado = StatusCode::from_u16(estado).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    let mut r = texto(estado, HTML, t);
    poner(
        &mut r,
        &[
            ("content-security-policy", CSP),
            ("cache-control", "no-store"),
            ("referrer-policy", "no-referrer"),
            ("x-content-type-options", "nosniff"),
        ],
    );
    r
}
pub(super) fn pagina(titulo: &str, dice: &str, estado: u16) -> Respuesta {
    con(titulo, dice, estado, "", "")
}
/// Antes de entrar en un puerto que pudo ser de otra web, se borra lo que aquella dejara en el navegador.
pub(super) fn limpiar() -> Respuesta {
    let guion = format!(r#"<script src="{AQUI}limpia.js"></script>"#);
    con("Abriendo…", "Un momento.", 200, "", &guion)
}
/// La web quiere llevar a otro sitio. Se enseña a dónde; el portal nunca va.
pub(super) fn lejos(sitio: &str) -> Respuesta {
    let mut mas = format!(
        "<code>{}</code>",
        escapar(&sitio.chars().take(500).collect::<String>())
    );
    if sitio.starts_with("http://") || sitio.starts_with("https://") {
        mas += &format!(
            r#"<p><a rel="noreferrer noopener" href="{}">Ir a esa dirección</a></p>"#,
            escapar(sitio)
        );
    }
    con(
        "Esta web te lleva a otro sitio",
        "La página quiere enviarte fuera del escritorio. Sigue solo si reconoces la dirección:",
        200,
        &mas,
        "",
    )
}
/// Lo que usan esas páginas.
pub(super) fn fijo(nombre: &str) -> Option<Respuesta> {
    let (tipo, t) = match nombre {
        "estilo.css" => ("text/css; charset=utf-8", ESTILO),
        "limpia.js" => ("text/javascript; charset=utf-8", LIMPIA),
        _ => return None,
    };
    let mut r = texto(StatusCode::OK, tipo, t);
    poner(
        &mut r,
        &[
            ("x-content-type-options", "nosniff"),
            ("cache-control", "no-store"),
        ],
    );
    Some(r)
}
