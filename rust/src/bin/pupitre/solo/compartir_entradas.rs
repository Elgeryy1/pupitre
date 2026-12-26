//! Dejar, o dejar de dejar, que cada clase vea la web de sus compañeros.
use super::*;
use entradas::permisos::{Modo, permite};
use std::collections::BTreeSet;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["entradas", "compartir"]))
        .then(|| Ruta::nueva(Rol::Docente, compartir))
}

fn compartir(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let elegir = || personas::mal("Elige al menos un escritorio.");
    let Some(lista) = c.datos["escritorios"]
        .as_array()
        .filter(|l| (1..=400).contains(&l.len()))
    else {
        return Ok(elegir());
    };
    let Some(ids) = lista
        .iter()
        .map(Value::as_str)
        .collect::<Option<BTreeSet<_>>>()
    else {
        return Ok(elegir());
    };
    let puerto = &c.datos["puerto"];
    if !puerto.is_null() {
        if !matches!(puerto.as_u64(), Some(1..=65535)) {
            return Ok(personas::mal("El puerto es un número entre 1 y 65535."));
        }
        if !permite(c.bd, c.persona, Modo::Web)? {
            return Ok(Cambio::fallo(
                StatusCode::FORBIDDEN,
                "Aquí no se puede entrar así.",
            ));
        }
    }
    for id in &ids {
        if !fichas_entradas::visible(c, id)? {
            return Ok(Cambio::fallo(
                StatusCode::NOT_FOUND,
                "Ese escritorio no existe.",
            ));
        }
        if let Some(fallo) = escritorios::limite_examen(c, id, "ver")? {
            return Ok(fallo);
        }
        // Dejar de enseñarla se puede siempre.
        if !puerto.is_null() && nodos::de(c.bd, id)?.is_some() {
            return Ok(personas::conflicto(
                "La web de uno de esos escritorios no se puede enseñar a la clase. Quítalo de la selección.",
            ));
        }
    }
    for id in &ids {
        c.bd.execute("DELETE FROM web_compartida WHERE escritorio=?", [id])?;
        if let Some(n) = puerto.as_u64() {
            c.bd.execute(
                "INSERT INTO web_compartida(escritorio,puerto,quien,cuando) VALUES(?,?,?,?)",
                params![id, n as i64, c.persona.id, c.ahora],
            )?;
        }
    }
    let n = ids.len();
    let plural = if n == 1 { "" } else { "s" };
    let que = if puerto.is_null() {
        "Deja de enseñar"
    } else {
        "Permite ver"
    };
    Ok(Cambio::bien(&format!(
        "{que} a la clase la web de {n} escritorio{plural}"
    )))
}
