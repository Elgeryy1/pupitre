//! Las noches del cambio de hora, con el reloj en la mano: se pasa el mismo turno que da el portal cada pocos segundos.
use crate::solo::{Motor, Simulado, directo, horarios};
use chrono::{Local, TimeZone};
use rusqlite::{Connection, params};
use std::collections::BTreeMap;

const YO: &str = "solo::tandas::cambio_de_hora::cada_escritorio_una_vez_y_a_su_hora";
const PUESTA: &str = include_str!("puesta.sql");
const PROPIAS: &str = include_str!("../escritura/propias.sql");

/// Grupo, hora del horario y minutos antes.
const CLASES: [(&str, &str, i64); 4] = [
    ("A", "02:30", 15),
    ("B", "03:05", 15),
    ("C", "08:00", 15),
    ("D", "02:30", 0),
];

fn noche(vispera: &str, dia: &str) -> Result<BTreeMap<String, Vec<String>>, super::Error> {
    let mut bd = Connection::open_in_memory()?;
    bd.execute_batch(PUESTA)?;
    bd.execute_batch(PROPIAS)?;
    bd.execute_batch(
        "INSERT INTO personas(id,usuario,nombre,rol,clave,creado) VALUES(1,'doc','Doc','docente','x',1);
        INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('p','P','base','lista',1);",
    )?;
    let mut discos = vec!["base".to_string()];
    for (n, (grupo, hora, antes)) in CLASES.iter().enumerate() {
        let n = n as i64 + 2;
        bd.execute("INSERT INTO docencia VALUES(1,?)", [grupo])?;
        bd.execute(
            "INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado) VALUES(?1,?2,?2,?2,'alumno','x',1)",
            params![n, grupo],
        )?;
        bd.execute(
            "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)
            VALUES(?1,?1,?2,'p',?1,?1,512,1,'aislada','apagado',1,'linux')",
            params![grupo, n],
        )?;
        discos.push(grupo.to_string());
        bd.execute(
            "INSERT INTO horarios(id,nombre,persona,ambito,objeto,dias,encender,apagar,activo,hecho_encender,creado)
            VALUES(?1,?2,1,'grupo','general/'||?2,'0123456',?3,'',1,?4,1)",
            params![n, grupo, hora, vispera],
        )?;
        bd.execute("INSERT INTO arranques VALUES('horario',?,?)", [n, *antes])?;
    }
    let mut motor = Simulado::nuevo(discos);
    let local = |d: &str, h: &str| {
        let t = chrono::NaiveDateTime::parse_from_str(&format!("{d} {h}"), "%Y-%m-%d %H:%M")?;
        Ok::<_, super::Error>(
            Local
                .from_local_datetime(&t)
                .single()
                .ok_or("Hora doble.")?
                .timestamp(),
        )
    };
    let (mut ahora, fin) = (local(vispera, "23:00")?, local(dia, "09:00")?);
    let mut iniciados = BTreeMap::<String, Vec<String>>::new();
    let aula = directo::Aula::default();
    let mut insistir = Default::default();
    while ahora < fin {
        let t = bd.transaction()?;
        insistir = horarios::aplicar(&t, &mut motor, &aula, insistir, ahora as f64)?;
        let vivos = t
            .prepare("SELECT id,uuid FROM escritorios WHERE estado IN('listo','arrancando')")?
            .query_map([], |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (id, uuid) in vivos {
            let cuando = Local.timestamp_opt(ahora, 0).single().ok_or("Sin hora.")?;
            iniciados
                .entry(id.clone())
                .or_default()
                .push(cuando.format("%d %H:%M %:z").to_string());
            // Se apaga enseguida: así, un segundo inicio se vería.
            motor.forzar(&uuid)?;
            t.execute("UPDATE escritorios SET estado='apagado' WHERE id=?", [&id])?;
        }
        t.commit()?;
        ahora += 20;
    }
    Ok(iniciados)
}

fn comprobar(vispera: &str, dia: &str, horas: [&str; 4]) -> Result<(), super::Error> {
    let esperado: BTreeMap<_, _> = CLASES
        .iter()
        .zip(horas)
        .map(|(c, h)| (c.0.to_string(), vec![h.to_string()]))
        .collect();
    assert_eq!(noche(vispera, dia)?, esperado, "{dia}");
    Ok(())
}

#[test]
fn cada_escritorio_una_vez_y_a_su_hora() -> Result<(), super::Error> {
    // La zona se lee del entorno: la prueba se repite a sí misma en un proceso con la de Madrid.
    if std::env::var("TZ").ok().as_deref() != Some("Europe/Madrid") {
        let hijo = std::process::Command::new(std::env::current_exe()?)
            .args(["--exact", YO, "--nocapture"])
            .env("TZ", "Europe/Madrid")
            .output()?;
        let dicho = String::from_utf8_lossy(&hijo.stdout);
        assert!(
            hijo.status.success() && dicho.contains("1 passed"),
            "{dicho}{}",
            String::from_utf8_lossy(&hijo.stderr)
        );
        return Ok(());
    }
    // En marzo de las 2:00 se salta a las 3:00: las 2:30 cuentan como las 3:30.
    comprobar(
        "2027-03-27",
        "2027-03-28",
        [
            "28 03:15 +02:00",
            "28 01:50 +01:00",
            "28 07:45 +02:00",
            "28 03:30 +02:00",
        ],
    )?;
    // En octubre las 2:00 vuelven a ser las 2:00: las 2:30 valen la primera vez.
    comprobar(
        "2027-10-30",
        "2027-10-31",
        [
            "31 02:15 +02:00",
            "31 02:50 +01:00",
            "31 07:45 +01:00",
            "31 02:30 +02:00",
        ],
    )
}
