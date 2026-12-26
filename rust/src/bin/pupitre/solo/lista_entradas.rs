//! Consulta de las entradas de un grupo o un despliegue.
use super::*;
use entradas::{
    Pide,
    permisos::{Modo, maquina, permite},
};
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

fn escucha(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if !permite(c.bd, c.persona, Modo::Web)? {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Aquí no se puede entrar así.",
        ));
    }
    let Some(puerto) = c.camino[2].parse::<u16>().ok().filter(|n| *n != 0) else {
        return Ok(personas::mal("El puerto es un número entre 1 y 65535."));
    };
    let l = match filas_clase(c)? {
        Ok(l) => l,
        Err(no) => return Ok(no),
    };
    let mut maquinas = vec![];
    for e in l.iter().filter(|e| e["estado"] == "listo") {
        let id = e["id"].as_str().ok_or("Falta el escritorio.")?;
        if nodos::de(c.bd, id)?.is_none() {
            maquinas.extend(maquina(c.bd, id)?.filter(|m| !m.windows()));
        }
    }
    Ok(Pide::Clase(maquinas, puerto).cambio())
}

/// El nombre de un escritorio como se escribe en una orden: «Mi web (1)» es mi-web-1.
pub(super) fn sencillo(nombre: &str) -> String {
    let ascii: String = nombre
        .to_lowercase()
        .nfkd()
        .filter(char::is_ascii)
        .collect();
    ascii
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join("-")
}
pub(super) fn nombre_ssh(e: &Value) -> Result<String, Error> {
    let nombre = e["nombre"].as_str().ok_or("Falta el nombre.")?;
    let usuario = e["usuario"].as_str().ok_or("Falta el usuario.")?;
    let sencillo = sencillo(nombre);
    let sufijo = if sencillo.is_empty() {
        e["id"].as_str().ok_or("Falta el escritorio.")?
    } else {
        &sencillo
    };
    Ok(format!("{usuario}.{sufijo}"))
}

fn lista(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mut escritorios = match filas_clase(c)? {
        Ok(l) => l,
        Err(no) => return Ok(no),
    };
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
        // De los de otro servidor no hay orden que dar ni web que ver.
        let fuera = nodos::de(c.bd, datos["id"].as_str().ok_or("Falta el escritorio.")?)?;
        datos.insert("limitado".into(), json!(fuera.is_some()));
        datos.insert("ssh".into(), fuera.map_or(nombre, |_| Value::Null));
    }
    let ssh = match permite(c.bd, c.persona, Modo::Ssh)? {
        true => json!(entradas::config().ssh),
        false => json!(false),
    };
    let web = permite(c.bd, c.persona, Modo::Web)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ssh":ssh,"web":web,"escritorios":escritorios}),
        None,
    ))
}

/// Los de un grupo o de un despliegue, o por qué no se pueden ver.
fn filas_clase(c: &Contexto<'_>) -> Result<Result<Vec<Value>, Cambio>, Error> {
    let invalida = || personas::mal("Elige un grupo o un despliegue.");
    let Some(q) = parametros(c.uri) else {
        return Ok(Err(invalida()));
    };
    let valor = q.get("valor").map(String::as_str).unwrap_or_default();
    let filtro = match q.get("tipo").map(String::as_str) {
        Some("grupo") => format!("{} AND p.rol='alumno'", permisos::en_grupo("?", "p")),
        Some("despliegue") => {
            if gobierna(c.bd, c.persona, valor)? != Some(true) {
                return Ok(Err(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Ese despliegue no existe.",
                )));
            }
            if c.bd.query_row(
                "SELECT borrando FROM despliegues WHERE id=?",
                [valor],
                |r| r.get::<_, bool>(0),
            )? {
                return Ok(Err(personas::conflicto(
                    "Ese despliegue se está eliminando.",
                )));
            }
            "e.despliegue=?".into()
        }
        _ => return Ok(Err(invalida())),
    };
    let (alcance, args) = fichas_entradas::alcance(c);
    let argumentos = std::iter::once(rusqlite::types::Value::Text(valor.to_owned())).chain(args);
    Ok(Ok(filas(
        c.bd,
        &format!("SELECT e.id,e.nombre,p.nombre persona,p.usuario,p.grupo,e.estado,w.puerto compartida,e.so
        FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN web_compartida w ON w.escritorio=e.id
        WHERE e.estado<>'papelera' AND {filtro} AND {alcance} ORDER BY p.nombre,e.nombre LIMIT 400"),
        rusqlite::params_from_iter(argumentos),
    )?))
}
