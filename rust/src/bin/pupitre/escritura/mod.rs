//! Un solo escritor. Las bases las crean Python o `solo/puesta.rs`; las anteriores se ponen al día al arrancar.
use super::{
    Error,
    sesion::ESQUEMA,
    solo::puesta::{MARCA, no_arranca},
};
use rusqlite::hooks::{AuthAction, AuthContext, Authorization};
use rusqlite::params;
use rusqlite::{Connection, OpenFlags, Transaction, TransactionBehavior};
use std::path::Path;
use std::time::Duration;

mod migrar;

std::thread_local!(static PONIENDO: std::cell::Cell<bool> = const { std::cell::Cell::new(false) });

pub(super) struct Escritor(pub(super) Connection);

impl Escritor {
    #[cfg(test)]
    fn abrir(ruta: &Path, tablas: &'static [&'static str]) -> Result<Self, Error> {
        Self::conectar(ruta, tablas, false)
    }

    pub(super) fn conectar(
        ruta: &Path,
        tablas: &'static [&'static str],
        exclusiva: bool,
    ) -> Result<Self, Error> {
        // Nunca crear una base vacía, migrarla ni cambiar el modo de diario.
        let mut bd = Connection::open_with_flags(ruta, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
        bd.busy_timeout(Duration::from_millis(500))?;
        if exclusiva {
            // Las pruebas con máquinas de verdad miran y cambian la base desde fuera. Otro portal sigue sin poder abrirla: lo impide `.en-uso`.
            if cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_COMPARTIDA").is_some() {
                bd.busy_timeout(Duration::from_secs(8))?;
            } else {
                // Antes de la primera lectura de WAL. Conserva la exclusión incluso entre peticiones.
                bd.execute_batch("PRAGMA locking_mode=EXCLUSIVE;")?;
            }
            bd.execute_batch("BEGIN EXCLUSIVE; COMMIT;")
                .map_err(|_| no_arranca(75, "No se pudo abrir la base en exclusiva. Comprueba si hay otro portal en marcha."))?;
            if bd.query_row("PRAGMA application_id", [], |r| r.get::<_, i64>(0))? != MARCA {
                return Err(no_arranca(
                    78,
                    "Falta la marca de pruebas de Pupitre en la base.",
                ));
            }
            let n: i64 = bd.query_row("PRAGMA user_version", [], |r| r.get(0))?;
            if n > ESQUEMA {
                return Err(no_arranca(
                    78,
                    format!(
                        "Los datos son de una versión más nueva de Pupitre (esquema {n}) y esta usa el {ESQUEMA}. No se ha tocado nada. Instala la versión nueva."
                    ),
                ));
            }
            migrar::poner_al_dia(&mut bd, n, ESQUEMA)?;
            // Antes del autorizador, que no deja crear tablas.
            bd.execute_batch(include_str!("propias.sql"))?;
            crate::solo::avisos_solos::crear(&bd, ruta)?;
        }
        let modo: String = bd.query_row("PRAGMA journal_mode", [], |r| r.get(0))?;
        if modo != "wal" {
            return Err("La base necesita el diario WAL.".into());
        }
        bd.execute_batch("PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;")?;
        if tablas.contains(&"paradas") {
            bd.execute_batch(super::solo::paradas::PREPARAR)?;
        }
        if tablas.contains(&"red_cortes") {
            bd.execute_batch(super::solo::red_viva::PREPARAR)?;
        }
        if tablas.contains(&"prevision_disco") {
            bd.execute_batch(super::solo::prevision::PREPARAR)?;
        }
        // SQLite también consulta al autorizador al preparar los disparadores
        // y las acciones en cascada. Una tabla desconocida queda denegada.
        bd.authorizer(Some(move |ctx: AuthContext<'_>| {
            use AuthAction::*;
            if PONIENDO.get() {
                return Authorization::Allow;
            }
            let vale = match ctx.action {
                // La guardia crea sus tablas la primera vez que se usa (`solo/practicas/guardia/tablas.sql`).
                CreateTable { table_name } | CreateIndex { table_name, .. } => {
                    table_name.starts_with("guardia_")
                }
                Insert {
                    table_name: "sqlite_master",
                }
                | Update {
                    table_name: "sqlite_master",
                    ..
                } => ctx.database_name == Some("main"),
                Insert { table_name } | Delete { table_name } | Update { table_name, .. } => {
                    ctx.database_name == Some("main") && tablas.contains(&table_name)
                }
                Read { .. }
                | Select
                | Transaction { .. }
                | Savepoint { .. }
                | Function { .. }
                | Recursive => true,
                Pragma {
                    pragma_name: "user_version",
                    pragma_value: None,
                } => true,
                _ => false,
            };
            if vale {
                Authorization::Allow
            } else {
                Authorization::Deny
            }
        }))?;
        Ok(Self(bd))
    }

    /// La tabla propia de una parte. Fuera de aquí no se crea nada.
    pub(super) fn poner(&self, sql: &str) -> Result<(), Error> {
        PONIENDO.set(true);
        let hecho = self.0.execute_batch(sql);
        PONIENDO.set(false);
        Ok(hecho?)
    }

    pub(super) fn a_la_vez<T>(
        &mut self,
        operacion: impl FnOnce(&Transaction<'_>) -> Result<T, Error>,
    ) -> Result<T, Error> {
        let t = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        // La migración no puede intercalarse entre la comprobación y el cambio.
        if t.query_row("PRAGMA user_version", [], |r| r.get::<_, i64>(0))? != ESQUEMA {
            return Err("La versión de la base no coincide.".into());
        }
        let salida = operacion(&t)?;
        t.commit()?;
        Ok(salida)
    }

    #[cfg(test)]
    fn ajustar(&mut self, clave: &str, valor: &serde_json::Value) -> Result<(), Error> {
        let texto = serde_json::to_string(valor)?;
        self.a_la_vez(|t|{
            t.execute("INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",params![clave,texto])?;
            Ok(())
        })
    }

    #[cfg(test)]
    fn anotar(
        &mut self,
        cuando: f64,
        quien: &str,
        que: &str,
        llave: Option<&str>,
    ) -> Result<(), Error> {
        self.a_la_vez(|t|{
            t.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria,llave)
                SELECT ?1,?2,?3,p.id,p.rol,p.categoria,?4 FROM (SELECT 1) LEFT JOIN personas p ON p.usuario=?2",
                params![cuando,quien,que,llave])?;
            Ok(())
        })
    }

    #[cfg(test)]
    fn cambiar_disco(
        &mut self,
        id: &str,
        viejo: &str,
        nuevo: &str,
        generacion: i64,
        guardar: Option<Operacion>,
        ademas: Operacion,
    ) -> Result<(), Error> {
        self.a_la_vez(|t| {
            Self::cambiar_disco_en(t, id, viejo, nuevo, generacion, guardar)?;
            ademas(t)
        })
    }

    pub(super) fn cambiar_disco_en(
        t: &Transaction<'_>,
        id: &str,
        viejo: &str,
        nuevo: &str,
        generacion: i64,
        guardar: Option<Operacion>,
    ) -> Result<(), Error> {
        if let Some(guardar) = guardar {
            guardar(t)?;
        } else {
            t.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [viejo])?;
        }
        t.execute("DELETE FROM sobrantes WHERE volumen=?", [nuevo])?;
        let n = t.execute(
                "UPDATE escritorios SET volumen=?,generacion=? WHERE id=? AND volumen=? AND generacion=?",
                params![nuevo, generacion, id, viejo, generacion-1],
            )?;
        if n != 1 {
            return Err("El disco del escritorio ha cambiado.".into());
        }
        Ok(())
    }
}

type Operacion<'a> = &'a dyn Fn(&Transaction<'_>) -> Result<(), Error>;
#[cfg(test)]
mod pruebas;
