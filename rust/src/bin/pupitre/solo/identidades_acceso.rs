//! Cambios de correo y retirada de vínculos de acceso.
use super::*;
use personas::{conflicto, identificador, mal};
use rusqlite::OptionalExtension;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let ruta = match (m, camino) {
        (&Method::DELETE, ["acceso", "vincular", proveedor]) if !proveedor.is_empty() => {
            Ruta::nueva(Rol::Alumno, desvincular)
        }
        (&Method::POST, ["acceso", "personas", id]) if identificador(id) => {
            Ruta::nueva(Rol::Docente, cambiar)
        }
        (&Method::DELETE, ["acceso", "personas", id, proveedor])
            if identificador(id) && !proveedor.is_empty() =>
        {
            Ruta::nueva(Rol::Docente, cambiar)
        }
        _ => return None,
    };
    Some(ruta.en_persona())
}

fn desvincular(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let proveedor = percent_encoding::percent_decode_str(c.camino[2]).decode_utf8_lossy();
    let (cuantas, esta, externa): (i64, bool, bool) = c.bd.query_row(
        "SELECT COUNT(i.proveedor), COALESCE(SUM(i.proveedor=?2),0), p.clave='externa$$'
         FROM personas p LEFT JOIN identidades i ON i.persona=p.id WHERE p.id=?1",
        params![c.persona.id, proveedor.as_ref()],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    if !esta {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa cuenta no está vinculada.",
        ));
    }
    if externa && cuantas < 2 {
        return Ok(conflicto(
            "Es tu única forma de entrar. Vincula otra antes.",
        ));
    }
    c.bd.execute(
        "DELETE FROM identidades WHERE persona=? AND proveedor=?",
        params![c.persona.id, proveedor.as_ref()],
    )?;
    Ok(Cambio::bien("Quita una cuenta externa vinculada"))
}

// Mismo alfabeto y límites que vdi/correo.py.
pub(super) fn correo(campo: &Value) -> Option<&str> {
    let valor = campo
        .as_str()
        .unwrap_or_default()
        .trim_matches(|ch: char| ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}'));
    if valor.is_empty() {
        return Some(valor);
    }
    let (local, dominio) = valor.split_once('@')?;
    (valor.len() <= 254
        && (1..=64).contains(&local.len())
        && local
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".!#$%&'*+/=?^_`{|}~-".contains(&b))
        && dominio.contains('.')
        && dominio.split('.').all(|etiqueta| {
            !etiqueta.is_empty()
                && etiqueta
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        }))
    .then_some(valor)
}

fn cambiar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[2].parse()?;
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa cuenta no existe.");
    if id == c.persona.id {
        return Ok(conflicto("No puedes hacer esto con tu propia cuenta."));
    }
    let Some((usuario, rol, categoria)): Option<(String, String, String)> =
        c.bd.query_row(
            "SELECT usuario,rol,categoria FROM personas WHERE id=?",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?
    else {
        return Ok(oculta());
    };
    let otra = Persona {
        id,
        rol: serde_json::from_value(json!(rol))?,
        categoria,
    };
    if !c.persona.manda_sobre(c.bd, &otra)? {
        return Ok(oculta());
    }
    if let Some(proveedor) = c.camino.get(3) {
        let proveedor = percent_encoding::percent_decode_str(proveedor).decode_utf8_lossy();
        c.bd.execute(
            "DELETE FROM identidades WHERE persona=? AND proveedor=?",
            params![id, proveedor.as_ref()],
        )?;
        return Ok(Cambio::bien(&format!(
            "Quita una cuenta externa a {usuario}"
        )));
    }
    let Some(correo) = correo(&c.datos["correo"]) else {
        return Ok(mal("Revisa la dirección de correo."));
    };
    c.bd.execute(
        "UPDATE personas SET correo=? WHERE id=?",
        params![correo, id],
    )?;
    c.bd.execute(
        "DELETE FROM fichas WHERE persona=? AND tipo IN ('clave','correo')",
        [id],
    )?;
    Ok(Cambio::bien(&format!("Cambia el correo de {usuario}")))
}
