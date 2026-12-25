//! Petición de entrega por parte del alumnado: valida y apunta en `maquinas_turno`.
use super::*;
use sesion::consultas::entregas::{gente, pega, posibles};

pub(super) const SIN_SITIO: &str =
    "No queda sitio en el servidor para copiar la máquina. Avisa a quien lo administra.";

pub(super) fn cabe(m: &dyn Motor, volumen: &str, disco2: &str) -> Result<bool, Error> {
    let (_, libre) = m.espacio_de(volumen)?;
    let ocupa = ocupado(m, volumen) + ocupado(m, disco2);
    Ok(libre - ocupa >= MARGEN)
}

pub(in crate::solo) fn entregar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let bd = c.bd;
    let p = c.persona;
    let Some(q) = filas(bd, "SELECT * FROM maquinas_pedidas WHERE id=?", [id])?.pop() else {
        return Ok(oculta());
    };
    let ya_antes = bd
        .prepare("SELECT 1 FROM maquinas_entregadas WHERE pedida=? AND persona=?")?
        .exists(params![id, p.id])?;
    if !ya_antes && !gente(bd, &q)?.contains(&p.id) {
        return Ok(oculta());
    }
    let eid = pupitre::permisos::valor(c.datos.get("escritorio"));
    let Some(e) = posibles(bd, &q, p.id)?
        .into_iter()
        .find(|x| x["id"].as_str() == Some(eid.as_str()))
    else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Elige uno de tus escritorios.",
        ));
    };
    if let Err(fallo) = escritorios::suyo(c, &eid, "ver")? {
        return Ok(fallo);
    }
    if crate::solo::nodos::de(bd, &eid)?.is_some() {
        return Ok(conflicto(crate::solo::nodos::AUN_NO));
    }
    let volumen = e["volumen"].as_str().unwrap_or("");
    let disco2 = e["disco2"].as_str().unwrap_or("");
    if !cabe(c.motor, volumen, disco2)? {
        return Ok(Cambio::fallo(StatusCode::INSUFFICIENT_STORAGE, SIN_SITIO));
    }
    vigilar::vencer(bd, c.ahora)?;
    let Some(q) = filas(bd, "SELECT * FROM maquinas_pedidas WHERE id=?", [id])?.pop() else {
        return Ok(oculta());
    };
    let ya = filas(
        bd,
        "SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?",
        params![id, p.id],
    )?
    .pop();
    if bd
        .prepare("SELECT 1 FROM maquinas_turno WHERE persona=? AND aviso='' AND (pedida=? OR escritorio=?)")?
        .exists(params![p.id, id, eid])?
    {
        return Ok(conflicto("Ya se está guardando tu máquina."));
    }
    let motivo = pega(&q, ya.as_ref(), c.ahora);
    if !motivo.is_empty() {
        return Ok(conflicto(motivo));
    }
    let estado = e["estado"].as_str().unwrap_or("");
    if let Some(fallo) = escritorios::ocupado(estado) {
        return Ok(fallo);
    }
    if matches!(estado, "suspendiendo" | "suspendido") {
        return Ok(conflicto(
            "Está suspendido. Inícialo y guarda tu trabajo antes de entregar.",
        ));
    }
    let corregida = i64::from(ya.as_ref().is_some_and(|y| y["reabierta"] != 0));
    bd.execute(
        "INSERT OR REPLACE INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,corregida,aviso)
         VALUES(?,?,?,'alumno',?,?,'')",
        params![id, p.id, eid, c.ahora, corregida],
    )?;
    let nombre = e["nombre"].as_str().ok_or("Falta el nombre.")?;
    let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok": true}),
        Some(format!("Entrega su máquina «{nombre}» en «{titulo}»")),
    ))
}
