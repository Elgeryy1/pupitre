//! Un día, una semana, un mes, un curso o unas fechas, junto al periodo anterior. Solo Rust.
use super::*;

/// El curso va del 1 de septiembre al 31 de agosto.
const EMPIEZA_CURSO: u32 = 9;

/// Primer día, el siguiente al último y el primero del periodo anterior.
struct Periodo {
    ini: NaiveDate,
    fin: NaiveDate,
    antes: NaiveDate,
}

#[derive(Clone, Copy, PartialEq)]
enum Tramo {
    Hora,
    Dia,
    Semana,
    Mes,
}
impl Tramo {
    fn nombre(self) -> &'static str {
        match self {
            Self::Hora => "hora",
            Self::Dia => "dia",
            Self::Semana => "semana",
            Self::Mes => "mes",
        }
    }
}

fn periodo(clase: &str, fecha: NaiveDate, hasta: Option<NaiveDate>) -> Option<(Periodo, Tramo)> {
    let dia = Days::new(1);
    let (ini, fin, antes, tramo) = match clase {
        "dia" => (
            fecha,
            fecha.checked_add_days(dia)?,
            fecha.checked_sub_days(dia)?,
            Tramo::Hora,
        ),
        "semana" => {
            let lunes = fecha.week(chrono::Weekday::Mon).first_day();
            (
                lunes,
                lunes.checked_add_days(Days::new(7))?,
                lunes.checked_sub_days(Days::new(7))?,
                Tramo::Dia,
            )
        }
        "mes" => {
            let uno = fecha.with_day(1)?;
            (
                uno,
                uno.checked_add_months(Months::new(1))?,
                uno.checked_sub_months(Months::new(1))?,
                Tramo::Dia,
            )
        }
        "curso" => {
            let ano = fecha.year() - i32::from(fecha.month() < EMPIEZA_CURSO);
            let uno = |a| NaiveDate::from_ymd_opt(a, EMPIEZA_CURSO, 1);
            (uno(ano)?, uno(ano + 1)?, uno(ano - 1)?, Tramo::Mes)
        }
        "fechas" => {
            let fin = hasta?.checked_add_days(dia)?;
            let n = (fin - fecha).num_days();
            if !(1..=370).contains(&n) {
                return None;
            }
            let tramo = match n {
                1 => Tramo::Hora,
                2..=62 => Tramo::Dia,
                63..=186 => Tramo::Semana,
                _ => Tramo::Mes,
            };
            (
                fecha,
                fin,
                fecha.checked_sub_days(Days::new(n as u64))?,
                tramo,
            )
        }
        _ => return None,
    };
    Some((Periodo { ini, fin, antes }, tramo))
}

/// Los instantes que separan los tramos entre dos medianoches, y cómo se llama cada uno.
fn cortar(ini: NaiveDate, fin: NaiveDate, tramo: Tramo) -> Result<(Vec<f64>, Vec<String>), Error> {
    let (mut cortes, mut nombres) = (vec![medianoche(ini)?], vec![]);
    if tramo == Tramo::Hora {
        // Hora a hora de verdad: el día del cambio de hora tiene 23 o 25.
        let ultimo = medianoche(fin)?;
        let mut t = cortes[0];
        while t < ultimo {
            let reloj = Local
                .timestamp_opt(t as i64, 0)
                .single()
                .ok_or("Fecha no válida.")?;
            nombres.push(format!("{:02}:00", reloj.hour()));
            t = (t + 3600.).min(ultimo);
            cortes.push(t);
        }
        return Ok((cortes, nombres));
    }
    let mut d = ini;
    while d < fin {
        nombres.push(d.to_string());
        d = match tramo {
            Tramo::Mes => d
                .with_day(1)
                .and_then(|x| x.checked_add_months(Months::new(1))),
            Tramo::Semana => d.week(chrono::Weekday::Mon).last_day().succ_opt(),
            _ => d.succ_opt(),
        }
        .ok_or("Fecha no válida.")?
        .min(fin);
        cortes.push(medianoche(d)?);
    }
    Ok((cortes, nombres))
}

struct Lado {
    ini: NaiveDate,
    fin: NaiveDate,
    cortes: Vec<f64>,
    nombres: Vec<String>,
}

fn lado(ini: NaiveDate, fin: NaiveDate, tramo: Tramo) -> Result<Lado, Error> {
    let (cortes, nombres) = cortar(ini, fin, tramo)?;
    Ok(Lado {
        ini,
        fin,
        cortes,
        nombres,
    })
}

fn contado(c: &Contexto<'_>, grupo: &str, l: &Lado, limite: f64) -> Result<Value, Error> {
    let cortes: Vec<f64> = l.cortes.iter().map(|t| t.min(limite)).collect();
    let x = cuenta(c.bd, c.persona, grupo, &cortes)?;
    let tramos: Vec<_> = l
        .nombres
        .iter()
        .zip(&x.tramos)
        .map(|(n, s)| json!([n, s.round_ties_even() as i64]))
        .collect();
    let ultimo = l.fin.pred_opt().ok_or("Fecha no válida.")?;
    Ok(
        json!({"desde":l.ini.to_string(),"hasta":ultimo.to_string(),"segundos":x.segundos,
        "personas":x.personas,"pico":x.pico,"arranques":x.arranques,"tramos":tramos}),
    )
}

pub(in super::super) fn consultar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mal = || Ok(personas::mal("Revisa las fechas."));
    let Some(q) = parametros(c.uri) else {
        return mal();
    };
    let campo = |k: &str| q.get(k).map(String::as_str).unwrap_or_default();
    let leer = |s: &str| {
        NaiveDate::parse_from_str(s, "%Y-%m-%d")
            .ok()
            .filter(|d| (2000..=2200).contains(&d.year()))
    };
    let hoy = Local
        .timestamp_opt(c.ahora as i64, 0)
        .single()
        .ok_or("Fecha no válida.")?
        .date_naive();
    let fecha = if campo("fecha").is_empty() {
        Some(hoy)
    } else {
        leer(campo("fecha"))
    };
    let clase = q.get("periodo").map_or("mes", String::as_str);
    let Some((p, tramo)) = fecha.and_then(|f| periodo(clase, f, leer(campo("hasta")))) else {
        return mal();
    };
    let actual = lado(p.ini, p.fin, tramo)?;
    let anterior = lado(p.antes, p.ini, tramo)?;
    super::super::historial_fondo::latido(c.bd, c.ahora)?;
    // Si aún no ha terminado, el anterior se cuenta hasta el mismo punto: si no, siempre saldría ganando.
    let (empieza, acaba) = (actual.cortes[0], medianoche(p.fin)?);
    let en_curso = empieza < c.ahora && c.ahora < acaba;
    let hasta_donde = if en_curso {
        (anterior.cortes[0] + c.ahora - empieza).min(empieza)
    } else {
        empieza
    };
    let conservar = conservar(c.bd)?;
    let dias = conservar["uso"].as_i64().unwrap_or(365);
    // Lo que ya se ha borrado por el plazo: se dice en vez de dar la comparación por buena.
    let borrado = c.ahora - (dias * 86400) as f64;
    let falta = (anterior.cortes[0] < borrado)
        .then(|| {
            Local
                .timestamp_opt(borrado as i64, 0)
                .single()
                .map(|d| d.date_naive().to_string())
        })
        .flatten();
    let grupo = campo("grupo");
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"periodo":clase,"tramo":tramo.nombre(),"en_curso":en_curso,"conservar":dias,"falta_antes_de":falta,
        "actual":contado(c, grupo, &actual, acaba)?,"anterior":contado(c, grupo, &anterior, hasta_donde)?}),
        None,
    ))
}
