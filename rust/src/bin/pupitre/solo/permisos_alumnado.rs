//! Lo que cada despliegue deja hacer al alumnado con sus escritorios: guardar puntos de
//! recuperación y crear enlaces directos. Restaurar va en `despliegues.restaurable`.
use super::*;
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

/// (puntos, enlaces) de su despliegue, si el escritorio es de un despliegue y de ese alumno.
fn de_alumno(bd: &Connection, escritorio: &str, dueno: i64) -> Result<Option<(bool, bool)>, Error> {
    Ok(bd
        .query_row(
            "SELECT coalesce(x.puntos,1),coalesce(x.enlaces,0) FROM escritorios e JOIN despliegues d ON d.id=e.despliegue
            JOIN personas p ON p.id=e.dueno LEFT JOIN despliegue_permisos x ON x.despliegue=d.id
            WHERE e.id=?1 AND e.dueno=?2 AND p.rol='alumno'",
            params![escritorio, dueno],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?)
}

/// Si quien pregunta es ese alumno y no puede guardar puntos.
pub(super) fn sin_puntos(c: &Contexto<'_>, escritorio: &str) -> Result<bool, Error> {
    Ok(de_alumno(c.bd, escritorio, c.persona.id)?.is_some_and(|x| !x.0))
}

/// Si es un alumno al que su docente deja crear enlaces a ese escritorio.
pub(super) fn deja_enlazar(bd: &Connection, escritorio: &str, persona: i64) -> Result<bool, Error> {
    Ok(de_alumno(bd, escritorio, persona)?.is_some_and(|x| x.1))
}

/// Un enlace que creó el propio alumno y que su docente ha dicho que no. Sin decisión, vale lo que había.
pub(super) fn anulado(
    bd: &Connection,
    escritorio: &str,
    dueno: i64,
    quien: Option<i64>,
) -> Result<bool, Error> {
    Ok(quien == Some(dueno)
        && bd
            .prepare(
                "SELECT 1 FROM escritorios e JOIN despliegue_permisos x ON x.despliegue=e.despliegue
                JOIN personas p ON p.id=e.dueno WHERE e.id=? AND e.dueno=? AND p.rol='alumno' AND x.enlaces=0",
            )?
            .exists(params![escritorio, dueno])?)
}

/// Guarda lo que venga en «puntos» y «enlaces»; lo que no venga se queda como está.
pub(super) fn guardar(bd: &Connection, despliegue: &str, d: &Value) -> Result<(), Error> {
    let (puntos, enlaces) = (d["puntos"].as_bool(), d["enlaces"].as_bool());
    if puntos.is_none() && enlaces.is_none() {
        return Ok(());
    }
    bd.execute(
        "INSERT OR IGNORE INTO despliegue_permisos(despliegue) VALUES(?)",
        [despliegue],
    )?;
    bd.execute(
        "UPDATE despliegue_permisos SET puntos=coalesce(?,puntos),enlaces=coalesce(?,enlaces) WHERE despliegue=?",
        params![puntos, enlaces, despliegue],
    )?;
    if puntos == Some(false) {
        // Lo que hubieran pedido de más vuelve a lo general.
        bd.execute(
            "UPDATE escritorios SET puntos_auto=NULL WHERE despliegue=? AND puntos_auto IN('dia','semana')
            AND dueno IN(SELECT id FROM personas WHERE rol='alumno')",
            [despliegue],
        )?;
    }
    if enlaces == Some(false) {
        // Los que creó cada cual dejan de existir; las pantallas abiertas con ellos se cortan solas.
        bd.execute(
            "DELETE FROM enlaces WHERE EXISTS(SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno
            WHERE e.id=enlaces.escritorio AND e.despliegue=? AND enlaces.quien=e.dueno AND p.rol='alumno')",
            [despliegue],
        )?;
    }
    Ok(())
}

/// Para la página de quien los gestiona. Solo lo que no es lo de siempre.
pub(super) fn en_despliegues(bd: &Connection, l: &mut [Value]) -> Result<(), Error> {
    let filas = filas(
        bd,
        "SELECT x.despliegue,x.puntos,x.enlaces,(SELECT count(*) FROM enlaces l JOIN escritorios e ON e.id=l.escritorio
            JOIN personas p ON p.id=e.dueno WHERE e.despliegue=x.despliegue AND l.quien=e.dueno AND p.rol='alumno'
            AND (l.caduca IS NULL OR l.caduca>unixepoch('subsec'))) suyos
        FROM despliegue_permisos x WHERE x.puntos=0 OR x.enlaces=1",
        [],
    )?;
    for x in filas {
        let Some(d) = l.iter_mut().find(|d| d["id"] == x["despliegue"]) else {
            continue;
        };
        if x["puntos"] == 0 {
            d["sin_puntos"] = true.into();
        }
        if x["enlaces"] == 1 {
            d["con_enlaces"] = true.into();
            d["enlaces_alumnado"] = x["suyos"].clone();
        }
    }
    Ok(())
}

/// Para la página del alumnado. Una sola consulta: se pide cada pocos segundos.
pub(super) fn en_escritorios(bd: &Connection, p: &Persona, l: &mut [Value]) -> Result<(), Error> {
    if p.rol != Rol::Alumno {
        return Ok(());
    }
    let filas = filas(
        bd,
        "SELECT e.id,x.puntos,x.enlaces FROM escritorios e JOIN despliegue_permisos x ON x.despliegue=e.despliegue
        WHERE e.dueno=?",
        [p.id],
    )?;
    for x in filas {
        let Some(e) = l.iter_mut().find(|e| e["id"] == x["id"]) else {
            continue;
        };
        if x["puntos"] == 0 {
            e["sin_puntos"] = true.into();
        }
        if x["enlaces"] == 1 {
            e["con_enlaces"] = true.into();
        }
    }
    Ok(())
}
