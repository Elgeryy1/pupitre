//! Ajustes de SSH y webs. El modo solo aún no abre sus puertos.
use super::*;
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

fn general(bd: &Connection) -> Result<Value, Error> {
    let mut res = json!({"ssh":false,"web":false});
    if let Value::Object(datos) = sesion::ajuste(bd, "entradas")? {
        for (k, v) in datos {
            res[k] = v;
        }
    }
    Ok(res)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let g = general(c.bd)?;
    let mut res = json!({
        "puerto_ssh": 0, "puertos_web": null, "cifrado": c.seguro, "delante": false,
        "nombre": env::var("VDI_WEB_NOMBRE").unwrap_or_default().trim()
    });
    for (q, _) in ENTRADAS {
        res[q] = json!({
            "activa": g[q], "puede": false,
            "quien": permisos::compartido_con(c.bd, "entradas", q)?
        });
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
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
        .any(|(q, _)| d.get(*q) == Some(&Value::Bool(true)))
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
                anotar(c, &format!("Desactiva {nombre}"))?;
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
