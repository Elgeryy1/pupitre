//! Por qué se paró cada escritorio la última vez, y cuándo. Tabla propia: el esquema de Python no cambia.
//! Quien pide una parada apunta antes el motivo con `pedir`. La hora la ponen dos disparadores temporales al verse parado,
//! tarde lo que tarde y lo pare quien lo pare; al volver a iniciarse se olvida.
use super::*;
use pupitre::permisos::Persona;
use rusqlite::{OptionalExtension, params};

/// Va antes del guardián, que no deja cambiar el esquema. Los disparadores son de esta conexión: no quedan en la base.
pub(crate) const PREPARAR: &str = "
CREATE TABLE IF NOT EXISTS paradas(escritorio TEXT PRIMARY KEY, motivo TEXT NOT NULL, quien INTEGER,
    detalle TEXT NOT NULL DEFAULT '', cuando REAL) WITHOUT ROWID;
DELETE FROM paradas WHERE escritorio NOT IN(SELECT id FROM escritorios);
CREATE TEMP TRIGGER paradas_parado AFTER UPDATE OF estado ON main.escritorios
WHEN OLD.estado IN('arrancando','listo','apagando') AND NEW.estado NOT IN('arrancando','listo','apagando')
BEGIN
    INSERT INTO paradas(escritorio,motivo,cuando) VALUES(NEW.id,
        CASE NEW.estado WHEN 'error' THEN 'fallo' WHEN 'guardando' THEN 'plantilla' WHEN 'copiando' THEN 'copia'
            WHEN 'restaurando' THEN 'restauracion' WHEN 'papelera' THEN 'papelera' ELSE '' END,
        (julianday('now')-2440587.5)*86400.0)
    ON CONFLICT(escritorio) DO UPDATE SET cuando=excluded.cuando,
        quien=CASE WHEN NEW.estado='error' THEN NULL ELSE quien END,
        motivo=CASE WHEN NEW.estado='error' OR motivo='' OR cuando IS NOT NULL THEN excluded.motivo ELSE motivo END;
END;
CREATE TEMP TRIGGER paradas_iniciado AFTER UPDATE OF estado ON main.escritorios
WHEN NEW.estado IN('arrancando','listo') AND OLD.estado<>NEW.estado
BEGIN DELETE FROM paradas WHERE escritorio=NEW.id; END;
CREATE TEMP TRIGGER paradas_borrado AFTER DELETE ON main.escritorios
BEGIN DELETE FROM paradas WHERE escritorio=OLD.id; END;";

/// Apunta por qué se va a parar. Solo vale para lo que está en marcha: lo ya parado conserva su motivo.
pub(super) fn pedir(
    bd: &Connection,
    id: &str,
    motivo: &str,
    quien: Option<i64>,
    detalle: &str,
) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO paradas(escritorio,motivo,quien,detalle)
            SELECT id,?2,?3,?4 FROM escritorios WHERE id=?1 AND estado IN('arrancando','listo','apagando')
        ON CONFLICT(escritorio) DO UPDATE SET motivo=excluded.motivo,quien=excluded.quien,detalle=excluded.detalle,cuando=NULL",
        params![id, motivo, quien, detalle],
    )?;
    Ok(())
}

/// No ha salido: lo apuntado no vale para la próxima parada.
pub(super) fn olvidar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM paradas WHERE escritorio=? AND cuando IS NULL",
        [id],
    )?;
    Ok(())
}

/// Lo que ve `p` de la última parada. Sin persona es quien llega con un enlace: ni «tú» ni nombres.
/// El nombre de quien paró solo lo ve el personal que alcanza a esa persona.
pub(super) fn leer(bd: &Connection, p: Option<&Persona>, id: &str) -> Result<Option<Value>, Error> {
    let fila = bd
        .query_row(
            "SELECT x.motivo,x.quien,x.detalle,x.cuando,q.nombre,q.rol FROM paradas x
             JOIN escritorios e ON e.id=x.escritorio LEFT JOIN personas q ON q.id=x.quien
             WHERE x.escritorio=? AND x.cuando IS NOT NULL AND e.estado IN('apagado','error')",
            [id],
            |f| {
                Ok((
                    f.get::<_, String>(0)?,
                    f.get::<_, Option<i64>>(1)?,
                    f.get::<_, String>(2)?,
                    f.get::<_, f64>(3)?,
                    f.get::<_, Option<String>>(4)?,
                    f.get::<_, Option<String>>(5)?,
                ))
            },
        )
        .optional()?;
    let Some((motivo, quien, detalle, cuando, nombre, rol)) = fila else {
        return Ok(None);
    };
    let texto = match (motivo.as_str(), quien) {
        ("persona", Some(q)) => {
            if p.is_some_and(|p| p.id == q) {
                "Lo paraste tú.".into()
            } else if let Some(n) = nombre
                && let Some(p) = p
                && p.al_menos(Rol::Docente)
                && p.alcanza(bd, q)?
            {
                format!("Lo ha parado {n}.")
            } else {
                match rol.as_deref() {
                    Some("docente" | "gestor") => "Lo ha parado un docente.",
                    Some("admin") => "Lo ha parado administración.",
                    _ => "Lo ha parado otra persona.",
                }
                .into()
            }
        }
        _ if !detalle.is_empty() => detalle,
        (m, _) => match m {
            "nodo" => "Se ha parado porque su servidor dejó de responder.",
            "dentro" => "Se apagó desde dentro del escritorio.",
            "caida" => "Se cayó: se cerró de golpe por un fallo.",
            "fallo" => "Se ha parado por un error.",
            "horario" => "Se ha parado por el horario.",
            "tiempo" => "Se ha parado solo: llevaba encendido el tiempo máximo.",
            "inactividad" => "Se ha parado solo porque nadie lo estaba usando.",
            "reserva" => "Ha terminado la reserva.",
            "grafica" => "Se ha parado porque otra persona tiene reservada la gráfica.",
            "memoria" => "Se ha parado para dejar memoria a una clase con reserva.",
            "examen" => "Se ha parado por un examen.",
            "entrega" => "Se ha parado para guardar una entrega.",
            "plantilla" => "Se ha parado para guardar una plantilla.",
            "copia" => "Se ha parado para guardar o recuperar una copia.",
            "restauracion" => "Se ha parado para restaurarlo.",
            "preparacion" => "Se ha parado para preparar Windows.",
            "correccion" => "Se ha parado después de corregirlo.",
            "cuenta" => "Se ha parado porque la cuenta está desactivada.",
            "papelera" => "Se paró al mandarlo a la papelera.",
            _ => "No se sabe por qué se paró.",
        }
        .into(),
    };
    Ok(Some(json!({"texto":texto,"cuando":cuando})))
}
