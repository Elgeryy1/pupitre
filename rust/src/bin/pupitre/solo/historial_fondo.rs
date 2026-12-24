//! `vdi/historial.py`: conservación del registro y latido de las horas de uso.
use super::{motor::Motor, *};
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;

const ENCENDIDO: [&str; 5] = [
    "arrancando",
    "listo",
    "apagando",
    "guardando",
    "suspendiendo",
];

/// Borra lo caducado. Los días son los de acciones, entradas y uso.
pub(super) fn limpiar(bd: &Connection, ahora: f64, dias: [i64; 3]) -> Result<(), Error> {
    bd.execute("DELETE FROM sesiones WHERE caduca<?", [ahora])?;
    for ((tabla, id, condicion), plazo) in [
        ("registro", "id", "cuando<?"),
        ("accesos", "n", "desde<? AND huella IS NULL"),
        ("usos", "n", "hasta<? AND abierto=0"),
        // La historia de los escritorios dura lo que las acciones.
        ("historia", "n", "cuando<?"),
    ]
    .into_iter()
    .zip([dias[0], dias[1], dias[2], dias[0]])
    {
        bd.execute(
            &format!("DELETE FROM {tabla} WHERE {condicion}"),
            [ahora - (plazo * 86400) as f64],
        )?;
        bd.execute(
            &format!("DELETE FROM {tabla} WHERE {id}<=(SELECT MAX({id}) FROM {tabla})-300000"),
            [],
        )?;
    }
    Ok(())
}

/// Con los días guardados en ajustes o, si no hay, los de fábrica.
pub(super) fn repasar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    let guardado: Option<String> = bd
        .query_row(
            "SELECT valor FROM ajustes WHERE clave='conservacion'",
            [],
            |r| r.get(0),
        )
        .optional()?;
    let d: Value = guardado
        .and_then(|v| serde_json::from_str(&v).ok())
        .unwrap_or_default();
    let dias = |k: &str, n| d[k].as_i64().unwrap_or(n);
    limpiar(
        bd,
        ahora,
        [
            dias("acciones", 365),
            dias("entradas", 180),
            dias("uso", 365),
        ],
    )
}

pub(super) fn latido(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute("UPDATE usos SET hasta=? WHERE abierto=1", [ahora])?;
    Ok(())
}

/// Al volver el portal: lo que se apagó mientras tanto acaba en el último latido; lo que sigue vivo, sigue contando.
pub(super) fn retomar(bd: &Connection, vivos: &BTreeSet<String>, ahora: f64) -> Result<(), Error> {
    let abiertos = bd
        .prepare("SELECT u.n,e.uuid FROM usos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.abierto=1")?
        .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (n, uuid) in abiertos {
        if !uuid.is_some_and(|u| vivos.contains(&u)) {
            bd.execute("UPDATE usos SET abierto=0 WHERE n=?", [n])?;
        }
    }
    for uuid in vivos {
        bd.execute(
            "INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta)
            SELECT e.id,e.nombre,p.id,p.usuario,p.nombre,p.rol,p.grupo,p.categoria,e.ram,e.cpu,?1,?1
            FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.uuid=?2 AND e.estado IN (?3,?4,?5,?6)
            AND NOT EXISTS(SELECT 1 FROM usos WHERE escritorio=e.id AND abierto=1)",
            rusqlite::params![ahora, uuid, ENCENDIDO[0], ENCENDIDO[1], ENCENDIDO[2], ENCENDIDO[3]],
        )?;
    }
    latido(bd, ahora)
}

impl PortalSolo {
    /// Al volver se cierra lo que se apagó; después, latido cada minuto y limpieza cada hora.
    pub(crate) fn vigilar_historial(self: &Arc<Self>) {
        // Solo al compilar para desarrollo: las comparaciones con Python, que aquí no tiene tareas de fondo, la apagan.
        let prueba = std::env::var("VDI_PRUEBA_HISTORIAL_MS")
            .ok()
            .filter(|_| cfg!(debug_assertions));
        let vuelta = match prueba.as_deref().map(str::parse::<u64>) {
            Some(Ok(0)) => return,
            Some(Ok(ms)) => Duration::from_millis(ms),
            _ => Duration::from_secs(60),
        };
        let al_volver = self.estado().and_then(|e| {
            let ahora = segundos()?;
            retomar(&e.bd.0, &e.motor.en_marcha()?, ahora)?;
            repasar(&e.bd.0, ahora)
        });
        if al_volver.is_err() {
            eprintln!("No se ha podido retomar el historial.");
        }
        let portal = Arc::downgrade(self);
        std::thread::spawn(move || {
            for n in 1u64.. {
                std::thread::sleep(vuelta);
                let Some(p) = portal.upgrade() else { break };
                let hecho = p.estado().and_then(|e| {
                    let ahora = segundos()?;
                    latido(&e.bd.0, ahora)?;
                    if n % 60 == 0 {
                        repasar(&e.bd.0, ahora)?;
                    }
                    Ok(())
                });
                if hecho.is_err() {
                    eprintln!("No se ha podido apuntar el historial.");
                }
            }
        });
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn base() -> Connection {
        let bd = Connection::open_in_memory().unwrap();
        bd.execute_batch(
            "CREATE TABLE ajustes(clave TEXT,valor TEXT);
            CREATE TABLE sesiones(caduca REAL);
            CREATE TABLE registro(id INTEGER PRIMARY KEY,cuando REAL);
            CREATE TABLE accesos(n INTEGER PRIMARY KEY,desde REAL,huella TEXT);
            CREATE TABLE historia(n INTEGER PRIMARY KEY,cuando REAL);
            CREATE TABLE personas(id INTEGER PRIMARY KEY,usuario,nombre,rol,grupo,categoria);
            CREATE TABLE escritorios(id TEXT,uuid TEXT,nombre,ram,cpu,dueno,estado);
            CREATE TABLE usos(n INTEGER PRIMARY KEY,escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto DEFAULT 1);
            INSERT INTO personas VALUES(1,'ana','Ana','alumno','a','General');
            INSERT INTO escritorios VALUES('e1','u1','Uno',1,1,1,'listo'),('e2','u2','Dos',1,1,1,'listo'),('e3','u3','Tres',1,1,1,'listo');
            INSERT INTO usos(escritorio,desde,hasta) VALUES('e1',10,20),('e2',10,20);",
        )
        .unwrap();
        bd
    }

    #[test]
    fn al_volver_cuenta_solo_lo_que_sigue_vivo() {
        let bd = base();
        retomar(&bd, &["u1".to_string(), "u3".to_string()].into(), 100.0).unwrap();
        let filas: Vec<(String, f64, i64)> = bd
            .prepare("SELECT escritorio,hasta,abierto FROM usos ORDER BY escritorio")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(
            filas,
            [
                ("e1".into(), 100.0, 1),
                ("e2".into(), 20.0, 0),
                ("e3".into(), 100.0, 1)
            ]
        );
    }

    #[test]
    fn borra_lo_caducado_y_guarda_lo_vivo() {
        let bd = base();
        let ahora = 400.0 * 86400.0;
        bd.execute_batch(
            "INSERT INTO sesiones VALUES(1),(1e12);
            INSERT INTO registro(cuando) VALUES(1),(1e12);
            INSERT INTO accesos(desde,huella) VALUES(1,NULL),(1,'viva');
            INSERT INTO historia(cuando) VALUES(1),(1e12);
            UPDATE usos SET abierto=0 WHERE escritorio='e2';",
        )
        .unwrap();
        repasar(&bd, ahora).unwrap();
        let n = |t: &str| {
            bd.query_row(&format!("SELECT COUNT(*) FROM {t}"), [], |r| {
                r.get::<_, i64>(0)
            })
            .unwrap()
        };
        assert_eq!(
            (
                n("sesiones"),
                n("registro"),
                n("accesos"),
                n("usos"),
                n("historia")
            ),
            (1, 1, 1, 1, 1)
        );
    }
}
