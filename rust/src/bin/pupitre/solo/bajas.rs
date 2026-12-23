//! Recuperación de eliminaciones ya solicitadas en una copia de pruebas.
use super::*;

impl PortalSolo {
    pub(crate) fn vigilar_bajas(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let revisar = self.revisar.clone();
        tokio::spawn(async move {
            let mut esperando = false;
            loop {
                use std::time::Duration;
                if esperando
                    || tokio::time::timeout(Duration::from_secs(30), revisar.notified())
                        .await
                        .is_ok()
                {
                    tokio::time::sleep(Duration::from_secs(2)).await;
                }
                let Some(p) = portal.upgrade() else { break };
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

pub(super) fn retomar(bd: &mut Escritor, motor: &mut Simulado, ahora: f64) -> Result<(), Error> {
    bd.a_la_vez(|bd|{
        papelera::caducar(bd,ahora)?;
        bd.execute("UPDATE escritorios SET estado='borrando' WHERE estado IN ('listo','apagado','papelera','error','guardado')
            AND dueno IN(SELECT CAST(clave AS INTEGER) FROM bajas WHERE tipo='persona')
            AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=escritorios.id AND fase<>'hecho')",[])?;
        Ok(())
    })?;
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
    m.apagar(&uuid)?;
    m.borrar_disco(&volumen)?;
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

#[cfg(test)]
mod pruebas {
    use super::*;
    use crate::solo::motor::{Disco, Medida};
    use std::collections::{BTreeMap, BTreeSet};

    /// Como un invitado de verdad que no atiende la petición de apagado. Solo cede si se fuerza.
    struct Terco(Simulado);
    impl Motor for Terco {
        fn apagar(&mut self, _: &str) -> Result<(), Error> {
            Ok(())
        }
        fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
            self.0.apagar(uuid)
        }
        fn borrar_disco(&mut self, n: &str) -> Result<(), Error> {
            self.0.borrar_disco(n)
        }
        fn encender(&mut self, uuid: &str, v: &str) -> Result<(), Error> {
            self.0.encender(uuid, v)
        }
        fn propio(&self, n: &str) -> bool {
            self.0.propio(n)
        }
        fn existe_disco(&self, n: &str) -> bool {
            self.0.existe_disco(n)
        }
        fn en_marcha(&self) -> BTreeSet<String> {
            self.0.en_marcha()
        }
        fn prefijo(&self) -> &str {
            self.0.prefijo()
        }
        fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
            unreachable!()
        }
        fn espacio(&self) -> Result<(i64, i64), Error> {
            unreachable!()
        }
        fn medida(&self, _: &str) -> Result<Medida, Error> {
            unreachable!()
        }
        fn ampliar(&mut self, _: &str, _: i64) -> Result<(), Error> {
            unreachable!()
        }
        fn liberar(&mut self, _: &str) -> Result<bool, Error> {
            unreachable!()
        }
        fn disco_vacio(&mut self, _: &str, _: i64) -> Result<(), Error> {
            unreachable!()
        }
        fn copiar_capa(&mut self, _: &str, _: &str) -> Result<(), Error> {
            unreachable!()
        }
        fn copiar_disco(&mut self, _: &str, _: &str) -> Result<(), Error> {
            unreachable!()
        }
        fn sin_identidad(&mut self, _: &str, _: bool) -> Result<(), Error> {
            unreachable!()
        }
        fn disco_desde(&mut self, _: &str, _: &str) -> Result<(), Error> {
            unreachable!()
        }
        fn reiniciar(&mut self, _: &str, _: bool) -> Result<(), Error> {
            unreachable!()
        }
    }

    #[test]
    fn fuerza_la_parada_antes_de_borrar_el_disco() -> Result<(), Error> {
        let datos = tempfile::tempdir()?;
        assert!(
            std::process::Command::new("python3")
                .args(["-B", "tests/esquema.py"])
                .arg(datos.path())
                .status()?
                .success()
        );
        let bd = Connection::open(datos.path().join("portal.db"))?;
        bd.execute(
            "UPDATE escritorios SET volumen='vdi-uno',estado='borrando' WHERE id='e'",
            [],
        )?;
        let mut m = Terco(Simulado::nuevo(["vdi-uno".into()]));
        m.encender("u", "vdi-uno")?;
        eliminar(&bd, &mut m, "e", 1.)?;
        assert!(m.en_marcha().is_empty() && !m.existe_disco("vdi-uno"));
        assert!(!bd.prepare("SELECT 1 FROM escritorios")?.exists([])?);
        Ok(())
    }
}
