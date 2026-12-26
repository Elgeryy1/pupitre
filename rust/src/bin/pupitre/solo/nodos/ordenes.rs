//! Lo que se pide de un escritorio de otro servidor y tarda: aquí se comprueba y se deja dicho en la base, y lo cumple el
//! hilo de su nodo (`hilo.rs`). Si algo no se puede, se niega antes de tocar nada.
use super::{super::*, Vista, sin_conexion};
use personas::conflicto;

/// No dice dónde está el escritorio más de lo que ya dicen los otros avisos.
const ANTIGUO: &str = "Para esto, administración tiene que actualizar Pupitre donde está este escritorio. No se ha tocado nada.";

/// Lo último que se supo de su nodo, si contesta y entiende la orden. El error es el aviso para quien lo pidió.
fn listo(c: &Contexto<'_>, nodo: i64, orden: &str) -> Result<Result<Vista, Cambio>, Error> {
    let uuid: String = c.bd.query_row(
        "SELECT uuid FROM escritorios WHERE id=?",
        [c.camino[1]],
        |r| r.get(0),
    )?;
    if let Some(m) = sin_conexion(c.motor, &uuid) {
        return Ok(Err(conflicto(m)));
    }
    let v = c.motor.red().map(|r| r.vista(nodo)).unwrap_or_default();
    Ok(if v.puede.contains(orden) {
        Ok(v)
    } else {
        Err(conflicto(ANTIGUO))
    })
}

/// Los permisos y las condiciones de restaurar ya se han mirado, igual que para uno del principal.
pub(crate) fn restaurar(
    c: &mut Contexto<'_>,
    nodo: i64,
    vivo: bool,
    encender: bool,
    mensaje: String,
) -> Result<Cambio, Error> {
    if let Err(f) = listo(c, nodo, "rehacer")? {
        return Ok(f);
    }
    let id = c.camino[1];
    if vivo {
        paradas::pedir(c.bd, id, "restauracion", None, "")?;
    }
    c.bd.execute(
        "UPDATE escritorios SET estado='restaurando',aviso='' WHERE id=?",
        [id],
    )?;
    c.bd.execute(
        "UPDATE nodo_escritorios SET encender=? WHERE escritorio=?",
        params![encender, id],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(mensaje),
    ))
}
