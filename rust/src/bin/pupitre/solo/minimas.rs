//! La máquina mínima: plantillas sin escritorio gráfico, que admiten menos de 1 GB. Cifras en docs/maquina-minima.md.
use rusqlite::{Connection, OptionalExtension};

pub(super) const NORMALES: [i64; 7] = [1024, 1536, 2048, 3072, 4096, 6144, 8192];
/// Solo para plantillas marcadas como mínimas.
pub(super) const MINIMAS: [i64; 4] = [256, 384, 512, 768];
/// La de fábrica: su número y el disco que sube `pupitre instalar minima`.
pub(super) const FABRICA: &str = "debian13minima";
pub(crate) const BASE: &str = "base-debian13-minima-1.qcow2";

/// Lo que ocupa de verdad en el servidor: una máquina pequeña gasta además lo de QEMU (medido, 44 MB).
pub(super) fn coste(ram: i64) -> i64 {
    if ram < 1024 { ram + 64 } else { ram }
}
/// Lo mismo que `coste`, para sumar en la base.
pub(crate) const COSTE: &str = "(ram+iif(ram<1024,64,0))";

pub(super) fn es(bd: &Connection, plantilla: &str) -> rusqlite::Result<bool> {
    let sql = "SELECT 1 FROM ajustes a, json_each(a.valor) x WHERE a.clave='minimas' AND x.value=?";
    Ok(bd
        .query_row(sql, [plantilla], |_| Ok(()))
        .optional()?
        .is_some())
}
pub(super) fn marcar(bd: &Connection, plantilla: &str) -> rusqlite::Result<()> {
    if !es(bd, plantilla)? {
        bd.execute("INSERT INTO ajustes(clave,valor) VALUES('minimas',json_array(?1)) ON CONFLICT(clave) DO UPDATE SET valor=json_insert(valor,'$[#]',?1)", [plantilla])?;
    }
    Ok(())
}
/// Si un escritorio de esa plantilla puede tener esa memoria.
pub(super) fn vale(bd: &Connection, plantilla: &str, ram: i64) -> rusqlite::Result<bool> {
    Ok(NORMALES.contains(&ram) || (MINIMAS.contains(&ram) && es(bd, plantilla)?))
}
