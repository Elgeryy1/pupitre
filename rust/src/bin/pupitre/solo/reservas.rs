//! Al iniciar, una asignación individual se descuenta antes que la del grupo.
use super::*;
use chrono::{Datelike, Local, TimeZone};
use personas::conflicto;
use pupitre::permisos::grupos_de;
use std::collections::BTreeSet;

struct Reserva {
    persona: i64,
    grupo: bool,
    objeto: String,
    inicio: f64,
    fin: f64,
    queda: i64,
}

impl Reserva {
    fn cubre(&self, id: &str, dueno: i64, grupos: &BTreeSet<String>) -> bool {
        if self.grupo {
            self.persona == dueno || grupos.contains(&self.objeto)
        } else {
            self.objeto == id
        }
    }
}

fn fecha(t: f64) -> Result<chrono::DateTime<Local>, Error> {
    Local
        .timestamp_opt(t.floor() as i64, 0)
        .single()
        .ok_or_else(|| "Fecha no válida.".into())
}
pub(super) fn dia_hora(t: f64) -> Result<String, Error> {
    let inicio = fecha(t)?;
    let dias = [
        "lunes",
        "martes",
        "miércoles",
        "jueves",
        "viernes",
        "sábado",
        "domingo",
    ];
    Ok(format!(
        "{} {}",
        dias[inicio.weekday().num_days_from_monday() as usize],
        inicio.format("%-d/%-m a las %H:%M")
    ))
}

fn repartir(
    bd: &Connection,
    recurso: &str,
    id: &str,
    activas: &mut [&mut Reserva],
) -> Result<i64, Error> {
    let memoria = recurso == "memoria";
    let sql = if memoria {
        "SELECT id,dueno,ram FROM escritorios WHERE id<>?1 AND estado IN('arrancando','listo','apagando','guardando')"
    } else {
        "SELECT e.id,e.dueno,1 FROM escritorios e JOIN usa u ON u.escritorio=e.id WHERE e.id<>?1 AND u.recurso=?2 AND e.estado IN('arrancando','listo','apagando')"
    };
    let mut s = bd.prepare(sql)?;
    s.raw_bind_parameter(1, id)?;
    if !memoria {
        s.raw_bind_parameter(2, recurso)?;
    }
    let mut filas = s.raw_query();
    let mut total = 0;
    while let Some(r) = filas.next()? {
        let (e, p, gasto) = (
            r.get::<_, String>(0)?,
            r.get::<_, i64>(1)?,
            r.get::<_, i64>(2)?,
        );
        total += gasto;
        if !activas.is_empty() {
            let grupos = grupos_de(bd, p)?;
            if let Some(x) = activas
                .iter_mut()
                .find(|x| x.queda >= gasto && x.cubre(&e, p, &grupos))
            {
                x.queda -= gasto
            }
        }
    }
    Ok(total)
}

pub(super) fn permitir(
    c: &Contexto<'_>,
    id: &str,
    dueno: i64,
    ram: i64,
    max: i64,
) -> Result<Option<Cambio>, Error> {
    let bd = c.bd;
    let t = c.ahora;
    let grupos = grupos_de(bd, dueno)?;
    let mut consulta=bd.prepare("SELECT r.id,r.nombre,r.activo,r.obligatoria,r.unidades FROM recursos r JOIN usa u ON u.recurso=r.id WHERE u.escritorio=?
        UNION ALL SELECT id,nombre,activo,obligatoria,unidades FROM recursos WHERE id='memoria' AND activo=1")?;
    let mut recursos = consulta.query([id])?;
    while let Some(r) = recursos.next()? {
        let recurso: String = r.get(0)?;
        let nombre: String = r.get(1)?;
        if !r.get::<_, bool>(2)? {
            return Ok(Some(conflicto(&format!(
                "«{nombre}» está desactivado en este servidor. Quítalo del escritorio para poder iniciarlo."
            ))));
        }
        let memoria = recurso == "memoria";
        let (gasto, capacidad, margen) = if memoria {
            (ram, max, 900.)
        } else {
            (1, r.get::<_, i64>(4)?, 0.)
        };
        let mut reservas=bd.prepare("SELECT persona,ambito='grupo',objeto,inicio,fin,unidades FROM reservas WHERE recurso=? AND fin>? AND inicio<? ORDER BY inicio,id")?
            .query_map(params![recurso,t,t+366.*86400.],|r|Ok(Reserva{persona:r.get(0)?,grupo:r.get(1)?,objeto:r.get(2)?,inicio:r.get(3)?,fin:r.get(4)?,queda:r.get(5)?}))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let cubre = |x: &Reserva| x.cubre(id, dueno, &grupos);
        let mut activas = reservas
            .iter_mut()
            .filter(|x| x.inicio <= t + margen)
            .collect::<Vec<_>>();
        activas.sort_by_key(|x| x.grupo);
        let total = repartir(bd, &recurso, id, &mut activas)?;
        let mia = activas
            .iter()
            .find(|x| x.queda >= gasto && cubre(x))
            .map(|x| x.fin);
        let hasta = if let Some(fin) = mia {
            let mut seguido: f64 = 0.;
            for x in &reservas {
                if x.inicio < t + 2. * 86400. && x.inicio <= seguido.max(t) + 60. && cubre(x) {
                    seguido = seguido.max(x.fin)
                }
            }
            seguido.max(fin)
        } else {
            if r.get::<_, bool>(3)?
                && !bd
                    .prepare("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase<>'hecho'")?
                    .exists([id])?
            {
                let siguiente = if let Some(x) = reservas.iter().find(|x| x.inicio > t && cubre(x))
                {
                    format!("La tuya empieza el {}.", dia_hora(x.inicio)?)
                } else {
                    "Hazla en «Reservas».".to_owned()
                };
                return Ok(Some(conflicto(&format!(
                    "Este escritorio necesita una reserva de «{nombre}». {siguiente}"
                ))));
            }
            let apartado: i64 = activas.iter().map(|x| x.queda).sum();
            let libre = (capacidad - total - apartado).max(0);
            if gasto > libre {
                if apartado > 0 {
                    let hora = fecha(activas.iter().map(|x| x.fin).fold(t, f64::max))?;
                    let cuanto = if memoria {
                        encendido::gb(libre)
                    } else if libre == 1 {
                        "1 unidad".into()
                    } else {
                        format!("{libre} unidades")
                    };
                    return Ok(Some(conflicto(&format!(
                        "«{nombre}» está con reserva hasta las {}. Para lo demás quedan {cuanto}.",
                        hora.format("%H:%M")
                    ))));
                }
                return Ok(Some(conflicto(&format!(
                    "No queda sitio de «{nombre}» ahora mismo."
                ))));
            }
            0.
        };
        bd.execute(
            "UPDATE usa SET hasta=? WHERE escritorio=? AND recurso=?",
            params![hasta, id, recurso],
        )?;
    }
    Ok(None)
}
