//! Poner al día una base de una versión anterior, como `Almacen` y las partes de Python al arrancar.
//! `esquema.json` sale de Python («python3 tests/migrar.py --generar»). Todo en una transacción: o entero o nada.
use super::Error;
use rusqlite::{Connection, Transaction, TransactionBehavior};
use serde::Deserialize;

#[derive(Deserialize)]
struct Paso {
    sql: String,
    /// Tabla, columna, tipo y, si las filas de antes no deben quedarse con el valor por defecto, la orden.
    columnas: Vec<(String, String, String, Option<String>)>,
}

fn pasos() -> Result<Vec<Paso>, Error> {
    Ok(serde_json::from_str(include_str!("esquema.json"))?)
}

fn hay(t: &Connection, sql: &str, args: &[&str]) -> rusqlite::Result<bool> {
    t.prepare(sql)?.exists(rusqlite::params_from_iter(args))
}

/// De la versión 1 (dos roles) a la 2. SQLite no cambia un CHECK: se rehacen las tablas.
fn rehacer(t: &Transaction<'_>, esquema: &str) -> Result<(), Error> {
    for tabla in ["personas", "plantillas", "escritorios"] {
        let columnas: String = t.query_row(
            "SELECT group_concat(name) FROM pragma_table_info(?1)",
            [tabla],
            |f| f.get(0),
        )?;
        let inicio = esquema
            .find(&format!("CREATE TABLE IF NOT EXISTS {tabla}("))
            .ok_or("Falta una tabla en el esquema.")?;
        let fin = esquema[inicio..]
            .find(");")
            .ok_or("Falta una tabla en el esquema.")?;
        let crear = &esquema[inicio..inicio + fin + 2];
        t.execute_batch(&format!(
            "ALTER TABLE {tabla} RENAME TO vieja_{tabla}; {crear}
             INSERT INTO {tabla}({columnas}) SELECT {columnas} FROM vieja_{tabla}; DROP TABLE vieja_{tabla};"
        ))?;
    }
    if hay(t, "PRAGMA foreign_key_check", &[])? {
        return Err("La base de datos no ha quedado coherente.".into());
    }
    Ok(())
}

pub(super) fn poner_al_dia(bd: &mut Connection, version: i64, nueva: i64) -> Result<(), Error> {
    if version > nueva {
        return Err(format!(
            "Los datos son de una versión más nueva de Pupitre (número {version}) y esta usa el número {nueva}. No se ha tocado nada."
        )
        .into());
    }
    let pasos = pasos()?;
    // Fuera de la transacción: dentro, SQLite no deja cambiarlos.
    bd.execute_batch("PRAGMA foreign_keys=OFF; PRAGMA legacy_alter_table=ON;")?;
    let t = bd.transaction_with_behavior(TransactionBehavior::Immediate)?;
    if !hay(&t, "SELECT 1 FROM sqlite_master WHERE name='personas'", &[])? {
        return Err("La base no tiene las tablas de Pupitre.".into());
    }
    if version < 2 {
        rehacer(&t, &pasos[0].sql)?;
    }
    for paso in &pasos {
        t.execute_batch(&paso.sql)?;
        for (tabla, columna, tipo, orden) in &paso.columnas {
            if !hay(
                &t,
                "SELECT 1 FROM pragma_table_info(?1) WHERE name=?2",
                &[tabla, columna],
            )? {
                t.execute_batch(&format!("ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}"))?;
                if let Some(orden) = orden {
                    t.execute_batch(orden)?;
                }
            }
        }
    }
    t.pragma_update(None, "user_version", nueva)?;
    t.commit()?;
    bd.execute_batch("PRAGMA legacy_alter_table=OFF;")?;
    Ok(())
}
