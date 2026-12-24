//! Cuándo se llenará el disco de los escritorios. Un punto al día, como mucho un año.
use super::{cuidado_fondo::ProblemaVigia, *};
use chrono::{NaiveDate, TimeZone};
use rusqlite::params;
use sesion::consultas::filas;
use std::collections::BTreeMap;

/// Va antes del guardián, que no deja cambiar el esquema.
pub(crate) const PREPARAR: &str = "CREATE TABLE IF NOT EXISTS prevision_disco(dia TEXT PRIMARY KEY, total INTEGER NOT NULL, libre INTEGER NOT NULL) WITHOUT ROWID;";
/// El sitio que el portal no deja gastar: el de `espacio::lleno`.
const MARGEN: i64 = 5 * motor::GIB;
const CLAVE: &str = "disco_prevision";
/// Días que se miran para calcular el ritmo.
const VENTANA: i64 = 28;
const MINIMO: usize = 7;
/// Menos que esto al día no es crecer: son registros y poco más.
const RUIDO: f64 = 1_048_576.;
const COMO: &str = "Sale de lo que ha crecido cada día en las últimas cuatro semanas, sin contar los días más raros (un borrado grande o una clase nueva).";

#[derive(Debug, PartialEq)]
enum Prevision {
    Lleno,
    SinDatos,
    NoCrece,
    MasDeUnAno,
    Dias(i64),
}

/// `puntos`: día y bytes ocupados, por orden. Cada tramo se reparte entre sus días:
/// con el portal parado no hay ceros.
fn calcular(puntos: &[(NaiveDate, i64)], hoy: NaiveDate, libre: i64) -> Prevision {
    let queda = libre - MARGEN;
    if queda <= 0 {
        return Prevision::Lleno;
    }
    let recientes: Vec<_> = puntos
        .iter()
        .filter(|(d, _)| (0..=VENTANA).contains(&(hoy - *d).num_days()))
        .collect();
    if recientes.len() < MINIMO {
        return Prevision::SinDatos;
    }
    let mut ritmos: Vec<f64> = recientes
        .windows(2)
        .map(|p| (p[1].1 - p[0].1) as f64 / (p[1].0 - p[0].0).num_days() as f64)
        .collect();
    ritmos.sort_by(f64::total_cmp);
    // Se quitan los extremos, al menos uno por cada lado.
    let fuera = ritmos.len().div_ceil(10);
    let medios = &ritmos[fuera..ritmos.len() - fuera];
    let ritmo = medios.iter().sum::<f64>() / medios.len() as f64;
    if ritmo < RUIDO {
        return Prevision::NoCrece;
    }
    let dias = queda as f64 / ritmo;
    if dias > 365. {
        Prevision::MasDeUnAno
    } else {
        Prevision::Dias(dias as i64)
    }
}

/// Redondeado: no se sabe tanto como para dar el día.
fn plazo(dias: i64) -> String {
    match dias {
        ..2 => "un día o menos".into(),
        2..14 => format!("unos {dias} días"),
        14..60 => format!("unas {} semanas", (dias + 3) / 7),
        _ => format!("unos {} meses", ((dias + 15) / 30).min(12)),
    }
}

fn texto(p: &Prevision) -> String {
    match p {
        Prevision::Lleno => "Ya no queda sitio para los escritorios.".into(),
        Prevision::SinDatos => "Aún no hay datos para calcularlo.".into(),
        Prevision::NoCrece => "No está creciendo.".into(),
        Prevision::MasDeUnAno => "A este ritmo, queda sitio para más de un año.".into(),
        Prevision::Dias(d) => format!("A este ritmo se llena en {}.", plazo(*d)),
    }
}

/// El día del calendario: así un cambio de hora no quita ni pone días.
fn dia<Z: TimeZone>(ahora: f64, zona: &Z) -> NaiveDate {
    zona.timestamp_opt(ahora as i64, 0)
        .earliest()
        .map(|t| t.date_naive())
        .unwrap_or_default()
}

/// Guarda el primer punto del día. El tope va por número: un reloj mal puesto no borra el historial.
fn anotar(bd: &Connection, hoy: NaiveDate, total: i64, libre: i64) -> Result<(), Error> {
    let nuevo = bd.execute(
        "INSERT OR IGNORE INTO prevision_disco VALUES(?,?,?)",
        params![hoy.to_string(), total, libre],
    )?;
    if nuevo > 0 {
        bd.execute(
            "DELETE FROM prevision_disco WHERE dia NOT IN(SELECT dia FROM prevision_disco ORDER BY dia DESC LIMIT 365)",
            [],
        )?;
    }
    Ok(())
}

/// Días y bytes ocupados.
fn historial(bd: &Connection) -> Result<Vec<(NaiveDate, i64)>, Error> {
    filas(
        bd,
        "SELECT dia,total-libre ocupado FROM prevision_disco ORDER BY dia",
        [],
    )?
    .iter()
    .map(|f| {
        Ok((
            f["dia"].as_str().ok_or("Falta el día.")?.parse()?,
            f["ocupado"].as_i64().ok_or("Falta lo ocupado.")?,
        ))
    })
    .collect()
}

/// En cada vuelta del cuidado: apunta el día y, si faltan menos de 14, lo cuenta como problema.
/// El aviso sigue hasta que vuelvan a ser 18, para que no vaya y venga.
pub(super) fn vigilar(
    bd: &Connection,
    hay: &mut BTreeMap<&'static str, ProblemaVigia>,
    (total, libre): (i64, i64),
    antes: bool,
    ahora: f64,
) -> Result<(), Error> {
    let hoy = dia(ahora, &chrono::Local);
    anotar(bd, hoy, total, libre)?;
    let p = calcular(&historial(bd)?, hoy, libre);
    // Si ya está casi lleno, lo dice «disco_lleno».
    if let Prevision::Dias(d) = p
        && d < if antes { 18 } else { 14 }
    {
        hay.insert(
            CLAVE,
            ProblemaVigia {
                clave: CLAVE,
                nivel: "mal",
                texto: format!(
                    "Al ritmo de las últimas semanas, el disco de los escritorios se llena en {}.",
                    plazo(d)
                ),
                hacer: "Vacía la papelera, borra lo que no se use o pon más disco.",
                espera: 0,
                correo: true,
            },
        );
    }
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (matches!(*m, Method::GET | Method::HEAD) && camino == ["servidor", "prevision"])
        .then(|| Ruta::nueva(Rol::Admin, ver))
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (_, libre) = c.motor.espacio()?;
    let puntos = historial(c.bd)?;
    let p = calcular(&puntos, dia(c.ahora, &chrono::Local), libre);
    let dias = match p {
        Prevision::Dias(d) => Some(d),
        Prevision::Lleno => Some(0),
        _ => None,
    };
    // Lo libre para los escritorios, ya sin el margen.
    let puntos: Vec<Value> = filas(
        c.bd,
        "SELECT dia,MAX(libre-?,0) libre FROM prevision_disco ORDER BY dia",
        [MARGEN],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"texto":texto(&p),"como":COMO,"dias":dias,"puntos":puntos}),
        None,
    ))
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use chrono::{Days, FixedOffset};
    const G: i64 = motor::GIB;

    fn hoy() -> NaiveDate {
        NaiveDate::from_ymd_opt(2026, 12, 24).unwrap_or_default()
    }
    /// Los últimos `n` días, hasta hoy.
    fn serie(n: u64, ocupado: impl Fn(i64) -> i64) -> Vec<(NaiveDate, i64)> {
        (0..n)
            .map(|i| (hoy() - Days::new(n - 1 - i), ocupado(i as i64)))
            .collect()
    }
    fn ver(puntos: &[(NaiveDate, i64)], libre: i64) -> Prevision {
        calcular(puntos, hoy(), libre)
    }

    #[test]
    fn lisa_creciente_y_sin_datos() {
        let lisa = serie(20, |_| 100 * G);
        assert_eq!(ver(&lisa, 100 * G), Prevision::NoCrece);
        assert_eq!(
            ver(&serie(20, |i| 100 * G - i * G), 100 * G),
            Prevision::NoCrece
        );
        let sube = serie(20, |i| 100 * G + i * G);
        assert_eq!(ver(&sube, 23 * G), Prevision::Dias(18));
        assert_eq!(ver(&sube, 1000 * G), Prevision::MasDeUnAno);
        assert_eq!(ver(&serie(6, |i| i * G), 100 * G), Prevision::SinDatos);
        assert_eq!(ver(&serie(7, |i| i * G), 100 * G), Prevision::Dias(95));
        assert_eq!(ver(&[], 100 * G), Prevision::SinDatos);
        // Lo de hace más de cuatro semanas no cuenta.
        let vieja: Vec<_> = serie(60, |i| i * G).into_iter().take(20).collect();
        assert_eq!(ver(&vieja, 100 * G), Prevision::SinDatos);
    }

    #[test]
    fn saltos_de_golpe() {
        // Se borra una plantilla de 80 GB a mitad: el ritmo no cambia.
        let baja = serie(20, |i| 200 * G + i * G - if i >= 10 { 80 * G } else { 0 });
        assert_eq!(ver(&baja, 23 * G), Prevision::Dias(18));
        // Y una clase nueva de 80 GB no lo dispara.
        let sube = serie(20, |i| 200 * G + i * G + if i >= 10 { 80 * G } else { 0 });
        assert_eq!(ver(&sube, 23 * G), Prevision::Dias(18));
        let solo = serie(20, |i| if i >= 10 { 80 * G } else { 0 });
        assert_eq!(ver(&solo, 23 * G), Prevision::NoCrece);
    }

    #[test]
    fn dias_parados_y_casi_lleno() {
        // Diez días parado en medio: lo crecido se reparte, no son ceros ni un salto.
        let huecos: Vec<_> = serie(28, |i| i * G)
            .into_iter()
            .enumerate()
            .filter(|(i, _)| !(8..18).contains(i))
            .map(|(_, p)| p)
            .collect();
        assert_eq!(ver(&huecos, 23 * G), Prevision::Dias(18));
        assert_eq!(ver(&huecos, 5 * G + G / 2), Prevision::Dias(0));
        assert_eq!(ver(&huecos, 5 * G), Prevision::Lleno);
        assert_eq!(ver(&[], 0), Prevision::Lleno);
    }

    #[test]
    fn el_cambio_de_hora_no_cuenta() -> Result<(), Error> {
        let zona = |h: i32| FixedOffset::east_opt(h * 3600).ok_or("Zona");
        // 28 de marzo de 2027 a las 12 en hora de invierno, y 23 horas después en la de verano.
        let antes = zona(1)?
            .with_ymd_and_hms(2027, 3, 27, 12, 0, 0)
            .single()
            .ok_or("Fecha")?
            .timestamp() as f64;
        let a = dia(antes, &zona(1)?);
        let b = dia(antes + 23. * 3600., &zona(2)?);
        assert_eq!((b - a).num_days(), 1);
        Ok(())
    }

    #[test]
    fn plazos_redondeados() {
        for (d, t) in [
            (0, "un día o menos"),
            (9, "unos 9 días"),
            (18, "unas 3 semanas"),
            (59, "unas 8 semanas"),
            (90, "unos 3 meses"),
            (365, "unos 12 meses"),
        ] {
            assert_eq!(plazo(d), t, "{d}");
        }
    }

    #[test]
    fn un_punto_al_dia_tope_de_un_ano_y_aviso() -> Result<(), Error> {
        let bd = Connection::open_in_memory()?;
        bd.execute_batch(PREPARAR)?;
        for i in 0..400u64 {
            let d = hoy() - Days::new(399 - i);
            anotar(&bd, d, 1000 * G, 500 * G - i as i64 * G)?;
            anotar(&bd, d, 1000 * G, 1)?;
        }
        let h = historial(&bd)?;
        assert_eq!((h.len(), h.last()), (365, Some(&(hoy(), 899 * G))));
        // Con el reloj atrasado no se pierde nada de lo nuevo.
        anotar(&bd, hoy() - Days::new(5000), 1000 * G, 1)?;
        assert_eq!(historial(&bd)?.len(), 365);
        // El aviso sale con menos de 14 días y aguanta hasta los 18.
        let ahora = chrono::Local::now().timestamp() as f64;
        let real = dia(ahora, &chrono::Local);
        bd.execute("DELETE FROM prevision_disco", [])?;
        for i in 1..10u64 {
            anotar(&bd, real - Days::new(i), 1000 * G, (100 - i as i64) * G)?;
        }
        let sale = |libre, antes| -> Result<bool, Error> {
            bd.execute(
                "DELETE FROM prevision_disco WHERE dia=?",
                [real.to_string()],
            )?;
            // Hoy siempre un gigabyte más que ayer, aunque lo libre de ahora sea otro.
            anotar(&bd, real, 1000 * G, 100 * G)?;
            let mut hay = BTreeMap::new();
            vigilar(&bd, &mut hay, (1000 * G, libre), antes, ahora)?;
            Ok(hay.contains_key(CLAVE))
        };
        assert!(sale(18 * G, false)? && !sale(19 * G, false)?);
        assert!(sale(22 * G, true)? && !sale(23 * G, true)?);
        assert!(!sale(5 * G, false)?);
        Ok(())
    }
}
