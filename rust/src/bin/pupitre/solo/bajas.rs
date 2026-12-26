//! Recuperación de eliminaciones ya solicitadas en una copia de pruebas.
use super::*;
use std::{sync::PoisonError, time::Duration};

impl PortalSolo {
    pub(crate) fn vigilar_bajas(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let revisar = self.revisar.clone();
        tokio::spawn(async move {
            let mut esperando = false;
            loop {
                if esperando
                    || tokio::time::timeout(Duration::from_secs(30), revisar.notified())
                        .await
                        .is_ok()
                {
                    tokio::time::sleep(Duration::from_secs(2)).await;
                }
                let Some(p) = portal.upgrade() else { break };
                let diario = p.clone();
                let hecho =
                    tokio::task::spawn_blocking(move || diario.repasar_rendidos(Instant::now()))
                        .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido volver a intentar los borrados pendientes.");
                }
                let resultado=tokio::task::spawn_blocking(move || -> Result<bool,Error>{
                    let mut estado=p.estado()?;
                    let Estado{bd,motor,..}=&mut *estado;
                    let ahora=SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                    let paso=if esperando{temporales::Paso::Plazo}else{temporales::Paso::Aviso};
                    let repetir=bd.a_la_vez(|bd|temporales::revisar(bd,motor,ahora,paso))?;
                    if bd.0.prepare("SELECT 1 FROM bajas UNION ALL SELECT 1 FROM escritorios WHERE estado='borrando' UNION ALL SELECT 1 FROM papelera WHERE caduca<=? LIMIT 1")?.exists([ahora])?{
                        retomar(bd,motor,ahora)?;
                    }
                    discos::reintentar(bd,motor,ahora)?;
                    discos::revisar(bd,motor,ahora)?;
                    bd.a_la_vez(|bd|horarios::limpiar(bd,ahora))?;
                    acceso::limpiar(bd,ahora)?;
                    portadas::repasar(&bd.0)?;
                    Ok(repetir)
                }).await;
                esperando = matches!(resultado, Ok(Ok(true)));
                if !matches!(resultado, Ok(Ok(_))) {
                    eprintln!("No se han podido revisar las bajas pendientes.")
                }
            }
        });
    }
}

/// Lo de una baja o de un despliegue que se quita y se dejó de intentar: se vuelve a probar al arrancar y una vez
/// al día. Si no, los datos de quien se ha ido se quedarían para siempre.
pub(super) fn soltar_rendidos(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "UPDATE escritorios SET aviso='' WHERE aviso=? AND (dueno IN(SELECT CAST(clave AS INTEGER) FROM bajas WHERE tipo='persona')
            OR despliegue IN(SELECT id FROM despliegues WHERE borrando=1))",
        [faenas::borrado_rendido()],
    )?;
    bd.execute(
        "UPDATE bajas SET aviso='' WHERE aviso LIKE 'Falta borrar %'",
        [],
    )?;
    Ok(())
}

impl PortalSolo {
    pub(super) fn repasar_rendidos(&self, cuando: Instant) -> Result<(), Error> {
        let mut ultimo = self.rendidos.lock().unwrap_or_else(PoisonError::into_inner);
        if cuando.saturating_duration_since(*ultimo) < Duration::from_secs(24 * 60 * 60) {
            return Ok(());
        }
        *ultimo = cuando;
        let mut e = self.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        bd.a_la_vez(|bd| soltar_rendidos(bd))?;
        let ahora = segundos()?;
        retomar(bd, motor, ahora)?;
        despliegues::seguir(bd, motor, ahora)
    }
}

pub(super) fn retomar(bd: &mut Escritor, motor: &mut Central, ahora: f64) -> Result<(), Error> {
    bd.a_la_vez(|bd|{
        papelera::caducar(bd,ahora)?;
        bd.execute("UPDATE escritorios SET estado='borrando' WHERE estado IN ('listo','apagado','papelera','error','guardado','suspendiendo','suspendido')
            AND dueno IN(SELECT CAST(clave AS INTEGER) FROM bajas WHERE tipo='persona') AND aviso<>?
            AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=escritorios.id AND fase<>'hecho')",[faenas::borrado_rendido()])?;
        // Administración lo ve en Personas: qué falta por borrar y por qué.
        bd.execute("UPDATE bajas SET aviso=(SELECT 'Falta borrar '||group_concat('«'||nombre||'»',', ')||'. Al intentarlo, el programa que mueve los escritorios deja de contestar. Se vuelve a probar al arrancar el portal y una vez al día.'
                FROM escritorios WHERE dueno=CAST(bajas.clave AS INTEGER) AND aviso=?1)
            WHERE tipo='persona' AND EXISTS(SELECT 1 FROM escritorios WHERE dueno=CAST(bajas.clave AS INTEGER) AND aviso=?1)",[faenas::borrado_rendido()])?;
        Ok(())
    })?;
    let pendientes = bd
        .0
        // Los de otros servidores los elimina su hilo, cuando ve que están parados.
        .prepare(&format!(
            "SELECT id FROM escritorios WHERE estado='borrando' AND {} ORDER BY id",
            nodos::AQUI
        ))?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    let tarda = motor.tarda(); // los elimina una faena
    for id in pendientes.into_iter().filter(|_| !tarda) {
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
    bd.a_la_vez(|bd| papelera::plantillas(bd, motor, ahora))?;
    bd.a_la_vez(|bd| plantillas::convertidas(bd, motor))?;
    despedir::pendientes(bd, ahora)?;
    retirar_categoria::pendientes(bd)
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
    if !m.propio(&volumen) || bd.query_row(&sql, [&volumen], |r| r.get::<_, i64>(0))? != 1 {
        return Err("El disco tiene otras referencias.".into());
    }
    m.forzar(&uuid)?;
    m.borrar_disco(&volumen)?;
    // En otro servidor, el disco que se estuviera haciendo al restaurar aún no consta: su nombre ya se sabe.
    bd.execute(
        "INSERT OR IGNORE INTO nodo_borrar SELECT n.nodo,?1||'-'||e.id||'-g'||(e.generacion+1)||'.qcow2'
         FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio WHERE e.id=?2",
        [m.prefijo(), id],
    )?;
    // La memoria guardada de uno de otro servidor: antes de que deje de constar de quién era.
    bd.execute(
        "DELETE FROM suspendidos WHERE escritorio=? AND escritorio IN (SELECT escritorio FROM nodo_escritorios)",
        [id],
    )?;
    bd.execute(
        "INSERT OR IGNORE INTO nodo_borrar SELECT n.nodo,?1||'-'||t.escritorio||'-p'||t.punto||'.qcow2'
         FROM nodo_trabajos t JOIN nodo_escritorios n ON n.escritorio=t.escritorio WHERE t.escritorio=?2 AND NOT t.volver",
        [m.prefijo(), id],
    )?;
    soltar_reservas(bd, id, ahora)?;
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
        "INSERT OR IGNORE INTO nodo_borrar SELECT nodo,volumen FROM nodo_escritorios WHERE escritorio=?",
        "DELETE FROM escritorios WHERE id=? AND estado='borrando'",
    ] {
        bd.execute(sql, [id])?;
    }
    bd.execute("DELETE FROM sobrantes WHERE volumen=?", [volumen])?;
    Ok(())
}

pub(super) fn soltar_reservas(bd: &Connection, id: &str, ahora: f64) -> Result<(), Error> {
    grupos::avisar(bd, "escritorio", id, "el escritorio se ha eliminado", ahora)?;
    bd.execute(
        "DELETE FROM reservas WHERE ambito='escritorio' AND objeto=? AND inicio>=?",
        params![id, ahora],
    )?;
    bd.execute(
        "UPDATE reservas SET fin=?1 WHERE ambito='escritorio' AND objeto=?2 AND fin>?1",
        params![ahora, id],
    )?;
    Ok(())
}
