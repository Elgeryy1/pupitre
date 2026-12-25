//! Guarda la primera versión de una plantilla. Con el motor real, el disco se copia en segundo plano.
use super::*;
use personas::{conflicto, mal};
use sesion::consultas::filas;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["plantillas"]))
        .then(|| Ruta::nueva(Rol::Docente, guardar))
}

pub(super) fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.datos["escritorio"].as_str().unwrap_or_default();
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese escritorio no existe.");
    let Some(e) = filas(
        c.bd,
        "SELECT dueno,estado,uuid,volumen,coalesce(nvram,'')<>'' vars,so,windows,plantilla FROM escritorios WHERE id=?",
        [id],
    )?
    .pop() else {
        return Ok(oculta());
    };
    if !c
        .persona
        .alcanza(c.bd, e["dueno"].as_i64().ok_or("Falta el dueño.")?)?
    {
        return Ok(oculta());
    }
    let estado = e["estado"].as_str().ok_or("Falta el estado.")?;
    if estado == "papelera" {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Ese escritorio está en la papelera.",
        ));
    }
    if let Some(fallo) = plantillas::en_obra(c, estado, e["uuid"].as_str().unwrap_or_default()) {
        return Ok(fallo);
    }
    if let Some(fallo) = escritorios::examen(c, id)? {
        return Ok(fallo);
    }
    let nombre = match claves::texto(c.datos, "nombre", "el nombre de la plantilla", 40) {
        Ok(s) => s,
        Err(e) => return Ok(mal(&e)),
    };
    let detalle = match claves::opcional(c.datos, "detalle", "la descripción", 140) {
        Ok(s) => s,
        Err(e) => return Ok(mal(&e)),
    };
    if estado != "listo" {
        return Ok(conflicto(
            "Enciende el escritorio antes de guardarlo como plantilla.",
        ));
    }
    let grupo: String = c.bd.query_row(
        "SELECT grupo FROM personas WHERE id=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if let Some(fallo) = crear::limites(c, c.persona, &grupo, "", 0, true, crear::Alta::Plantilla)?
    {
        return Ok(fallo);
    }
    if espacio::lleno(c.motor)? {
        return Ok(Cambio::fallo(
            StatusCode::INSUFFICIENT_STORAGE,
            espacio::LLENO,
        ));
    }
    if sesion::permiso(c.bd, c.huella)? == Some(sesion::Permiso::Asistente)
        && let Some(fallo) = referencia_api::ajeno(c, id)?
    {
        return Ok(fallo);
    }
    if nodos::de(c.bd, id)?.is_some() {
        return Ok(conflicto(nodos::AUN_NO));
    }
    let windows = e["so"].as_str().is_some_and(|s| s.starts_with("win"));
    if windows && e["windows"] != "preparado" {
        return Ok(conflicto(plantillas::SIN_PREPARAR));
    }
    if windows && c.motor.tarda() {
        return Ok(conflicto(central::SIN_WINDOWS));
    }
    if !espacio::cabe(c.motor, e["volumen"].as_str().unwrap_or_default(), true)? {
        return Ok(conflicto(espacio::NO_QUEDA));
    }
    let t = format!("{:012x}", rand::random::<u64>() >> 16);
    let g = plantillas::Guardado::nuevo(c.motor, &t, true, e["vars"] == 1);
    c.bd.execute(
        "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES(?,?,?,?,'guardando',?,?)",
        params![t, nombre, detalle, g.volumen(), c.ahora, c.persona.id],
    )?;
    // Lo que sale de una mínima sigue siéndolo.
    if minimas::es(c.bd, e["plantilla"].as_str().unwrap_or_default())? {
        minimas::marcar(c.bd, &t)?;
    }
    arbol::nacida(c.bd, &t, e["plantilla"].as_str().unwrap_or_default())?;
    plantillas::guardar(c, id, g)?;
    let solicitado = c.datos["nombre"].as_str().unwrap_or(&nombre);
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!("Guarda la plantilla «{solicitado}»")),
    ))
}
