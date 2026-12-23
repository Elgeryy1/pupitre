//! Recuperación de eliminaciones ya solicitadas en una copia de pruebas.
use super::*;

pub(super) fn retomar(bd: &mut Escritor, motor: &mut Simulado, ahora: f64) -> Result<(), Error> {
    let pendientes =
        bd.0.prepare("SELECT id FROM escritorios WHERE estado='borrando' ORDER BY id")?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in pendientes {
        // La réplica solo se publica si también se confirma SQLite.
        let mut copia = motor.clone();
        if bd
            .a_la_vez(|bd| eliminar(bd, &mut copia, &id, ahora))
            .is_ok()
        {
            *motor = copia;
        } else {
            bd.a_la_vez(|bd|{
                bd.execute("UPDATE escritorios SET aviso='No se ha podido eliminar. Se volverá a intentar.' WHERE id=? AND estado='borrando'",[&id])?;
                Ok(())
            })?;
        }
    }
    Ok(())
}

pub(super) fn eliminar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    ahora: f64,
) -> Result<(), Error> {
    let (uuid, volumen): (String, String) = bd.query_row(
        "SELECT uuid,volumen FROM escritorios WHERE id=? AND estado='borrando'",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let sql = format!(
        "SELECT count(*) FROM ({}) WHERE volumen=?",
        motor::REFERENCIAS
    );
    if volumen.is_empty() || bd.query_row(&sql, [&volumen], |r| r.get::<_, i64>(0))? != 1 {
        return Err("El disco tiene otras referencias.".into());
    }
    m.apagar(&uuid);
    m.borrar_disco(&volumen)?;
    grupos::avisar(bd, "escritorio", id, "el escritorio se ha eliminado", ahora)?;
    bd.execute(
        "DELETE FROM reservas WHERE ambito='escritorio' AND objeto=? AND inicio>=?",
        params![id, ahora],
    )?;
    bd.execute(
        "UPDATE reservas SET fin=?1 WHERE ambito='escritorio' AND objeto=?2 AND fin>?1",
        params![ahora, id],
    )?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    for sql in [
        "UPDATE examen_puestos SET fase='hecho',bloqueado=0,cortada=0,aviso='El escritorio ya no existe.' WHERE escritorio=? AND (fase<>'hecho' OR bloqueado=1)",
        "UPDATE maquinas_turno SET aviso='El escritorio se eliminó antes de guardarlo. No se ha entregado nada.' WHERE escritorio=? AND aviso=''",
        "UPDATE tarea_para SET reparto='sin' WHERE escritorio=? AND reparto<>'hecho'",
        "UPDATE tarea_para SET entrega='' WHERE escritorio=? AND entrega IN('pendiente','copiando')",
        "DELETE FROM ayudas WHERE escritorio=? AND atendida IS NULL",
        "DELETE FROM tarjetas WHERE escritorio=?",
        "DELETE FROM enchufes WHERE escritorio=?",
        "DELETE FROM usa WHERE escritorio=?",
        "INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos WHERE escritorio=?",
        "DELETE FROM puntos WHERE escritorio=?",
        "DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?",
        "INSERT OR IGNORE INTO sobrantes SELECT disco2 FROM escritorios WHERE id=? AND disco2<>''",
        "INSERT OR IGNORE INTO sobrantes SELECT nvram FROM escritorios WHERE id=? AND nvram<>''",
        "INSERT OR IGNORE INTO tpm_sobrantes SELECT uuid FROM escritorios WHERE id=? AND tpm",
        "DELETE FROM escritorios WHERE id=? AND estado='borrando'",
    ] {
        bd.execute(sql, [id])?;
    }
    bd.execute("DELETE FROM sobrantes WHERE volumen=?", [volumen])?;
    Ok(())
}
