//! El segundo disco dentro de los puntos de recuperación. Va en una tabla aparte para no cambiar el esquema común:
//! sin fila, el punto no lo guarda; con gb 0, entonces no lo había; con gb y sin volumen, estaba sin estrenar.
use super::*;
use rusqlite::OptionalExtension;

#[derive(Clone, Default)]
pub(super) struct Segundo {
    pub volumen: String,
    pub gb: i64,
}

/// El que tiene ahora el escritorio.
pub(super) fn actual(bd: &Connection, id: &str) -> Result<Segundo, Error> {
    Ok(bd.query_row(
        "SELECT disco2,disco2_gb FROM escritorios WHERE id=?",
        [id],
        |r| {
            Ok(Segundo {
                volumen: r.get(0)?,
                gb: r.get(1)?,
            })
        },
    )?)
}

pub(super) fn de_punto(bd: &Connection, punto: &str) -> Result<Option<Segundo>, Error> {
    Ok(bd
        .query_row(
            "SELECT volumen,gb FROM puntos_disco2 WHERE punto=?",
            [punto],
            |r| {
                Ok(Segundo {
                    volumen: r.get(0)?,
                    gb: r.get(1)?,
                })
            },
        )
        .optional()?)
}

pub(super) fn apuntar(bd: &Connection, punto: &str, s: &Segundo) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO puntos_disco2(punto,volumen,gb) VALUES(?,?,?)",
        params![punto, s.volumen, s.gb],
    )?;
    Ok(())
}

/// Si su archivo ya se ha creado: se crea al iniciar el escritorio por primera vez.
pub(super) fn estrenado(m: &dyn Motor, s: &Segundo) -> Result<bool, Error> {
    Ok(!s.volumen.is_empty() && m.existe_disco(&s.volumen)?)
}

/// Uno igual en `nuevo`. Si está sin estrenar no hay nada que copiar.
pub(super) fn copiar(
    bd: &Connection,
    m: &mut dyn Motor,
    s: &Segundo,
    nuevo: String,
) -> Result<Segundo, Error> {
    let mut volumen = String::new();
    if estrenado(m, s)? {
        libre(bd, m, &nuevo)?;
        m.copiar_capa(&s.volumen, &nuevo)?;
        volumen = nuevo;
    }
    Ok(Segundo { volumen, gb: s.gb })
}

/// Ese nombre lo va a usar algo nuevo: nadie lo nombra y, si quedó de un intento a medias, se borra.
pub(super) fn libre(bd: &Connection, m: &mut dyn Motor, nuevo: &str) -> Result<(), Error> {
    if !m.propio(nuevo)
        || bd
            .prepare(&format!(
                "SELECT 1 FROM ({}) WHERE volumen=?",
                motor::REFERENCIAS
            ))?
            .exists([nuevo])?
    {
        return Err("El volumen de destino no está disponible.".into());
    }
    if bd
        .prepare("SELECT 1 FROM sobrantes WHERE volumen=?")?
        .exists([nuevo])?
    {
        m.borrar_resto(nuevo)?;
    }
    Ok(())
}
