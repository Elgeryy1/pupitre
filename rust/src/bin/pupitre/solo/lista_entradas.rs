//! Consulta de las entradas de un grupo o un despliegue.
use super::*;
use pupitre::permisos;
use sesion::consultas::{filas, gobierna, parametros};
use std::collections::BTreeMap;
use unicode_normalization::UnicodeNormalization;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["entradas", "clase"]) => {
            Some(Ruta::nueva(Rol::Docente, lista))
        }
        (&Method::GET | &Method::HEAD, ["entradas", "clase", puerto])
            if (1..=5).contains(&puerto.len()) && puerto.bytes().all(|b| b.is_ascii_digit()) =>
        {
            Some(Ruta::nueva(Rol::Docente, escucha))
        }
        _ => None,
    }
}

fn escucha(_: &mut Contexto<'_>) -> Result<Cambio, Error> {
    Ok(Cambio::fallo(
        StatusCode::FORBIDDEN,
        "Aquí no se puede entrar así.",
    ))
}

fn nombre_ssh(e: &Value) -> Result<String, Error> {
    let nombre = e["nombre"].as_str().ok_or("Falta el nombre.")?;
    let usuario = e["usuario"].as_str().ok_or("Falta el usuario.")?;
    let ascii: String = nombre
        .to_lowercase()
        .nfkd()
        .filter(char::is_ascii)
        .collect();
    let sencillo = ascii
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join("-");
    let sufijo = if sencillo.is_empty() {
        e["id"].as_str().ok_or("Falta el escritorio.")?
    } else {
        &sencillo
    };
    Ok(format!("{usuario}.{sufijo}"))
}

fn lista(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let invalida = || personas::mal("Elige un grupo o un despliegue.");
    let Some(q) = parametros(c.uri) else {
        return Ok(invalida());
    };
    let valor = q.get("valor").map(String::as_str).unwrap_or_default();
    let filtro = match q.get("tipo").map(String::as_str) {
        Some("grupo") => format!("{} AND p.rol='alumno'", permisos::en_grupo("?", "p")),
        Some("despliegue") => {
            if gobierna(c.bd, c.persona, valor)? != Some(true) {
                return Ok(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Ese despliegue no existe.",
                ));
            }
            if c.bd.query_row(
                "SELECT borrando FROM despliegues WHERE id=?",
                [valor],
                |r| r.get::<_, bool>(0),
            )? {
                return Ok(personas::conflicto("Ese despliegue se está eliminando."));
            }
            "e.despliegue=?".into()
        }
        _ => return Ok(invalida()),
    };
    let (alcance, args) = fichas_entradas::alcance(c);
    let argumentos = std::iter::once(rusqlite::types::Value::Text(valor.to_owned())).chain(args);
    let mut escritorios = filas(
        c.bd,
        &format!("SELECT e.id,e.nombre,p.nombre persona,p.usuario,p.grupo,e.estado,w.puerto compartida,e.so
        FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN web_compartida w ON w.escritorio=e.id
        WHERE e.estado<>'papelera' AND {filtro} AND {alcance} ORDER BY p.nombre,e.nombre LIMIT 400"),
        rusqlite::params_from_iter(argumentos),
    )?;
    let nombres = escritorios
        .iter()
        .map(nombre_ssh)
        .collect::<Result<Vec<_>, _>>()?;
    let mut veces = BTreeMap::new();
    for nombre in &nombres {
        *veces.entry(nombre.as_str()).or_insert(0) += 1;
    }
    for (e, ssh) in escritorios.iter_mut().zip(&nombres) {
        let datos = e.as_object_mut().ok_or("Falta el escritorio.")?;
        let so = datos.remove("so").ok_or("Falta el sistema.")?;
        datos.insert(
            "linux".into(),
            json!(!so.as_str().unwrap_or_default().starts_with("win")),
        );
        let nombre = if veces[ssh.as_str()] > 1 {
            datos["id"].clone()
        } else {
            json!(ssh)
        };
        datos.insert("ssh".into(), nombre);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ssh":false,"web":false,"escritorios":escritorios}),
        None,
    ))
}
