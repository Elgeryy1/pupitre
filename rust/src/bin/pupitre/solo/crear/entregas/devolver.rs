//! Se puede devolver el recibo aunque la máquina ya no se conserve.
use super::*;

pub(in crate::solo) fn devolver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[2];
    let Some((pedida, persona, nombre)) =
        c.bd.query_row(
            "SELECT pedida,persona,nombre FROM maquinas_entregadas WHERE id=?",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, i64>(1)?,
                    r.get::<_, String>(2)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa entrega no existe. Puede que se haya sustituido por otra más nueva.",
        ));
    };
    let Some(q) = peticion(c, &pedida)? else {
        return Ok(oculta());
    };
    let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
    let comentario = match claves::opcional(c.datos, "comentario", "el comentario", 1000) {
        Ok(t) => t,
        Err(e) => return Ok(mal(&e)),
    };
    let reabrir = c.datos["reabrir"] == true;
    if comentario.is_empty() && !reabrir {
        return Ok(mal("Escribe un comentario o deja que vuelva a entregar."));
    }
    c.bd.execute(
        "UPDATE maquinas_entregadas SET comentario=?,devuelta=?,reabierta=? WHERE id=?",
        params![comentario, c.ahora, reabrir, id],
    )?;
    let (aviso, nota) = if reabrir {
        (" Puedes volver a entregar.", " y la reabre")
    } else {
        ("", "")
    };
    let texto = format!("Ha revisado tu entrega «{titulo}».{aviso} Lo tienes en «Entregas».");
    c.bd.execute(
        "INSERT INTO mensajes(persona,de,texto,cuando)
         SELECT p.id,d.nombre,?,? FROM personas p JOIN personas d ON d.id=? WHERE p.id=?",
        params![texto, c.ahora, c.persona.id, persona],
    )?;
    Ok(Cambio::bien(&format!(
        "Devuelve la entrega de {nombre} en «{titulo}»{nota}"
    )))
}
