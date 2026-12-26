//! Lo que se pide de un escritorio de otro servidor y tarda: aquí se comprueba y se deja dicho en la base, y lo cumple el
//! hilo de su nodo (`hilo.rs`). Si algo no se puede, se niega antes de tocar nada.
use super::{super::*, Vista, sin_conexion};
use central::Nuevo;
use personas::conflicto;

/// No dice dónde está el escritorio más de lo que ya dicen los otros avisos.
pub(crate) const ANTIGUO: &str = "Para esto, administración tiene que actualizar Pupitre donde está este escritorio. No se ha tocado nada.";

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

/// Deja el escritorio esperando a su hilo. `vivo`: hay que pararlo antes; `encender`: iniciarlo al acabar.
fn encargar(
    c: &mut Contexto<'_>,
    estado: &str,
    vivo: bool,
    encender: bool,
    (codigo, mensaje): (StatusCode, String),
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if vivo {
        let motivo = if estado == "copiando" {
            "copia"
        } else {
            "restauracion"
        };
        paradas::pedir(c.bd, id, motivo, None, "")?;
    }
    c.bd.execute(
        "UPDATE escritorios SET estado=?,aviso='' WHERE id=?",
        [estado, id],
    )?;
    c.bd.execute(
        "UPDATE nodo_escritorios SET encender=? WHERE escritorio=?",
        params![encender, id],
    )?;
    Ok(Cambio::json(codigo, json!({"ok":true}), Some(mensaje)))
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
    let sale = (StatusCode::OK, mensaje);
    encargar(c, "restaurando", vivo, encender, sale)
}

/// Lo que tiene que quedar libre en el disco del nodo además de la copia.
const HOLGURA: i64 = 2 * super::super::motor::GIB;
fn cabe(v: &Vista, volumen: &str) -> bool {
    v.disco_libre - v.medidas.get(volumen).map_or(0, |m| m.1) >= HOLGURA
}

/// Un punto nuevo. El tope y los permisos ya se han mirado.
pub(crate) fn guardar(
    c: &mut Contexto<'_>,
    nodo: i64,
    vivo: bool,
    punto: Nuevo,
    mensaje: String,
) -> Result<Cambio, Error> {
    let v = match listo(c, nodo, "copiar")? {
        Ok(v) => v,
        Err(f) => return Ok(f),
    };
    let id = c.camino[1];
    let volumen: String =
        c.bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?;
    if !cabe(&v, &volumen) {
        return Ok(conflicto(espacio::NO_QUEDA));
    }
    c.bd.execute(
        "INSERT OR REPLACE INTO nodo_trabajos VALUES(?,?,0,?,?,?)",
        params![id, punto.id, punto.nombre, punto.quien, punto.tipo],
    )?;
    let sale = (StatusCode::ACCEPTED, mensaje);
    encargar(c, "copiando", vivo, vivo, sale)
}

/// Volver a un punto. El disco del punto tiene que seguir en el nodo.
pub(crate) fn volver(
    c: &mut Contexto<'_>,
    nodo: i64,
    vivo: bool,
    punto: &str,
    volumen: &str,
    mensaje: String,
) -> Result<Cambio, Error> {
    let v = match listo(c, nodo, "copiar")? {
        Ok(v) => v,
        Err(f) => return Ok(f),
    };
    if !v.medidas.contains_key(volumen) {
        return Ok(conflicto(
            "El disco de ese punto ya no está. El escritorio no se ha tocado.",
        ));
    }
    if !cabe(&v, volumen) {
        return Ok(conflicto(espacio::NO_QUEDA));
    }
    c.bd.execute(
        "INSERT OR REPLACE INTO nodo_trabajos(escritorio,punto,volver) VALUES(?,?,1)",
        [c.camino[1], punto],
    )?;
    let sale = (StatusCode::ACCEPTED, mensaje);
    encargar(c, "copiando", vivo, vivo, sale)
}
