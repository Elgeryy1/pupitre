//! Ajustes de SSH y webs: qué está activado y para quién. Los puertos los abre y los cierra `entradas::ajustes`.
use super::*;
use entradas::permisos::{disponible, general};
use pupitre::permisos;

const ENTRADAS: [(&str, &str); 2] = [
    ("ssh", "la entrada por SSH"),
    ("web", "ver las webs de los escritorios"),
];

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["ajustes", "entradas"]) => {
            Some(Ruta::nueva(Rol::Admin, ver))
        }
        (&Method::POST, ["ajustes", "entradas"]) => Some(Ruta::nueva(Rol::Admin, guardar)),
        _ => None,
    }
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let g = general(c.bd)?;
    let mut res = json!({
        "puerto_ssh": entradas::config().ssh,
        "puertos_web": entradas::config().web.first().zip(entradas::config().web.last()),
        "cifrado": c.seguro, "delante": false, "nombre": entradas::config().nombre
    });
    for (q, _) in ENTRADAS {
        res[q] = json!({
            "activa": g[q], "puede": disponible(q),
            "quien": permisos::compartido_con(c.bd, "entradas", q)?
        });
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

pub(super) fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos.as_object().ok_or("Faltan los ajustes.")?;
    let vacio = json!({});
    let quien = d.get("quien").unwrap_or(&vacio);
    if d.iter()
        .any(|(k, v)| k != "quien" && (!matches!(k.as_str(), "ssh" | "web") || !v.is_boolean()))
        || !quien
            .as_object()
            .is_some_and(|o| o.keys().all(|k| matches!(k.as_str(), "ssh" | "web")))
    {
        return Ok(personas::mal("Petición no válida."));
    }
    if ENTRADAS
        .iter()
        .any(|(q, _)| d.get(*q) == Some(&Value::Bool(true)) && !disponible(q))
    {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Falta indicar su puerto en el servicio del portal.",
        ));
    }
    for (q, _) in ENTRADAS {
        if let Some(lista) = quien.get(q) {
            match permisos::compartir_en(c.bd, c.persona, "entradas", q, lista) {
                Ok(()) => {}
                Err(permisos::Error::Problema(m, s)) => {
                    return Ok(Cambio::fallo(StatusCode::from_u16(s)?, m));
                }
                Err(permisos::Error::Base(e)) => return Err(e.into()),
            }
        }
    }
    let mut g = general(c.bd)?;
    for (q, nombre) in ENTRADAS {
        if let Some(v) = d.get(q) {
            if g[q] != *v {
                let que = if *v == true { "Activa" } else { "Desactiva" };
                anotar(c, &format!("{que} {nombre}"))?;
            }
            g[q] = v.clone();
        }
    }
    if ENTRADAS.iter().any(|(q, _)| d.contains_key(*q)) {
        c.bd.execute(
            "INSERT INTO ajustes(clave,valor) VALUES('entradas',?1)
             ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
            [g.to_string()],
        )?;
    }
    if quien != &vacio {
        anotar(c, "Cambia quién puede entrar por SSH o ver webs")?;
    }
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}
