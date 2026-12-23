//! Datos de la propia cuenta, disponibles también antes de aceptar las condiciones.
use super::*;
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

pub(super) fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let persona = c.persona.id;
    let (correo, con_clave): (String, bool) = c.bd.query_row(
        "SELECT correo, clave<>'externa$$' FROM personas WHERE id=?",
        [persona],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let esperando: Option<String> =
        c.bd.query_row(
            "SELECT json_extract(datos,'$.correo') FROM fichas
             WHERE tipo='correo' AND persona=? AND caduca>?",
            params![persona, c.ahora],
            |r| r.get(0),
        )
        .optional()?;
    let vinculadas = filas(
        c.bd,
        "SELECT i.proveedor, i.cuando, v.nombre, v.tipo, v.activo
         FROM identidades i JOIN proveedores v ON v.id=i.proveedor
         WHERE i.persona=? ORDER BY v.nombre",
        [persona],
    )?;
    let vinculables = filas(
        c.bd,
        "SELECT v.id, v.nombre, v.tipo FROM proveedores v WHERE v.activo
         AND NOT EXISTS (SELECT 1 FROM identidades i WHERE i.proveedor=v.id AND i.persona=?)
         ORDER BY v.creado, v.id",
        [persona],
    )?;
    // El portal autónomo aún no envía correo ni aplica su plazo de gracia.
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "correo": correo,
            "con_clave": con_clave,
            "puede_correo": false,
            "esperando": esperando.unwrap_or_default(),
            "luego": null,
            "vinculadas": vinculadas,
            "vinculables": vinculables,
        }),
        None,
    ))
}
