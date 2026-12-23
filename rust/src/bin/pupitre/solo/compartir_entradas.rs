//! Retirada de las webs de aula mientras el modo solo no ofrece entradas web.
use super::*;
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
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Aquí no se puede entrar así.",
        ));
    }
    for id in &ids {
        if !fichas_entradas::visible(c, id)? {
            return Ok(Cambio::fallo(
                StatusCode::NOT_FOUND,
                "Ese escritorio no existe.",
            ));
        }
        if let Some(fallo) = escritorios::limite_examen(c, id, false, true)? {
            return Ok(fallo);
        }
    }
    for id in &ids {
        c.bd.execute("DELETE FROM web_compartida WHERE escritorio=?", [id])?;
    }
    let n = ids.len();
    let plural = if n == 1 { "" } else { "s" };
    Ok(Cambio::bien(&format!(
        "Deja de enseñar a la clase la web de {n} escritorio{plural}"
    )))
}
