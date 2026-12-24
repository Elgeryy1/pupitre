//! Al iniciar, una asignación individual se descuenta antes que la del grupo.
use super::*;
use chrono::{Datelike, Local, TimeZone};

use pupitre::permisos::grupos_de;
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;

/// La memoria de una clase se aparta un poco antes, para que pueda ir arrancando.
const MARGEN: f64 = 900.;
const GRACIA: f64 = 90.;

pub(super) struct Reserva {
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

pub(super) fn repartir(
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

fn leer(bd: &Connection, recurso: &str, t: f64, tope: f64) -> rusqlite::Result<Vec<Reserva>> {
    bd.prepare("SELECT persona,ambito='grupo',objeto,inicio,fin,unidades FROM reservas WHERE recurso=? AND fin>? AND inicio<? ORDER BY inicio,id")?
        .query_map(params![recurso,t,tope],|r|Ok(Reserva{persona:r.get(0)?,grupo:r.get(1)?,objeto:r.get(2)?,inicio:r.get(3)?,fin:r.get(4)?,queda:r.get(5)?}))?
        .collect()
}

/// Hasta cuándo está cubierto el uso si se suman las reservas seguidas. Cero si no lo está.
fn seguido(reservas: &[Reserva], t: f64, cubre: impl Fn(&Reserva) -> bool) -> f64 {
    let mut fin: f64 = 0.;
    for x in reservas {
        if x.inicio < t + 2. * 86400. && x.inicio <= fin.max(t) + 60. && cubre(x) {
            fin = fin.max(x.fin)
        }
    }
    fin
}

pub(super) fn permitir(
    c: &Contexto<'_>,
    id: &str,
    dueno: i64,
    ram: i64,
    max: i64,
) -> Result<Option<String>, Error> {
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
            return Ok(Some(format!(
                "«{nombre}» está desactivado en este servidor. Quítalo del escritorio para poder iniciarlo."
            )));
        }
        let memoria = recurso == "memoria";
        let (gasto, capacidad, margen) = if memoria {
            (ram, max, MARGEN)
        } else {
            (1, r.get::<_, i64>(4)?, 0.)
        };
        let mut reservas = leer(bd, &recurso, t, t + 366. * 86400.)?;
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
            seguido(&reservas, t, cubre).max(fin)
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
                return Ok(Some(format!(
                    "Este escritorio necesita una reserva de «{nombre}». {siguiente}"
                )));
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
                    return Ok(Some(format!(
                        "«{nombre}» está con reserva hasta las {}. Para lo demás quedan {cuanto}.",
                        hora.format("%H:%M")
                    )));
                }
                return Ok(Some(format!("No queda sitio de «{nombre}» ahora mismo.")));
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

/// Actualiza el plazo de lo que se inició con reserva y devuelve lo que ya no la tiene.
pub(super) fn vencidos(bd: &Connection, t: f64) -> Result<Vec<(String, String)>, Error> {
    let mut consulta = bd.prepare(
        "SELECT u.recurso,u.hasta,r.nombre,e.id,e.dueno FROM usa u JOIN recursos r ON r.id=u.recurso
        JOIN escritorios e ON e.id=u.escritorio WHERE u.hasta>0 AND r.obligatoria=1 AND e.estado IN('arrancando','listo')",
    )?;
    let filas = consulta
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, f64>(1)?,
                r.get(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, i64>(4)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = vec![];
    for (recurso, hasta, nombre, id, dueno) in filas {
        let grupos = grupos_de(bd, dueno)?;
        let reservas = leer(bd, &recurso, t, t + 2. * 86400.)?;
        let fin = seguido(&reservas, t, |x| x.cubre(&id, dueno, &grupos));
        // La han alargado o la han anulado.
        if fin > 0. && fin != hasta || fin == 0. && hasta > t {
            bd.execute(
                "UPDATE usa SET hasta=? WHERE escritorio=? AND recurso=?",
                params![if fin > 0. { fin } else { t }, id, recurso],
            )?;
        } else if fin == 0. && t > hasta + GRACIA {
            res.push((id, nombre));
        }
    }
    Ok(res)
}

/// Lo que hay que parar ya para que quepa una clase que ha pedido sitio.
pub(super) fn estorban(
    bd: &Connection,
    t: f64,
    protegido: impl Fn(&str) -> Result<bool, Error>,
) -> Result<Vec<String>, Error> {
    let (cuando, sobran) = sobran(bd, t, protegido)?;
    // Aún no ha empezado: se avisa, pero no se para nada.
    Ok(if cuando > t { vec![] } else { sobran })
}

/// Lo que no cabrá cuando empiece una clase que ha pedido sitio, y a qué hora empieza.
pub(super) fn sobran(
    bd: &Connection,
    t: f64,
    protegido: impl Fn(&str) -> Result<bool, Error>,
) -> Result<(f64, Vec<String>), Error> {
    let cuando: Option<f64> = bd.query_row("SELECT min(inicio) FROM reservas WHERE recurso='memoria' AND sitio=1 AND inicio<=? AND fin>?",[t+MARGEN,t],|r|r.get(0))?;
    let Some(cuando) = cuando else {
        return Ok((t, vec![]));
    };
    let mut reservas = leer(bd, "memoria", t, t + MARGEN + 1.)?;
    let mut activas = reservas
        .iter_mut()
        .filter(|x| x.inicio <= t + MARGEN)
        .collect::<Vec<_>>();
    activas.sort_by_key(|x| x.grupo);
    let total = repartir(bd, "memoria", "", &mut activas)?;
    // Lo que se está apagando o guardando ya va a dejar su sitio.
    let yendose: i64 = bd.query_row(
        "SELECT coalesce(sum(ram),0) FROM escritorios WHERE estado IN('apagando','guardando')",
        [],
        |r| r.get(0),
    )?;
    let mut falta =
        total - yendose + activas.iter().map(|x| x.queda).sum::<i64>() - encendido::memoria()?;
    let mut res = vec![];
    let mut consulta = bd.prepare("SELECT id,ram,dueno FROM escritorios WHERE estado IN('listo','arrancando') ORDER BY coalesce(visto,0)")?;
    let mut filas = consulta.query([])?;
    while let Some(r) = filas.next()? {
        if falta <= 0 {
            break;
        }
        let (id, ram, dueno): (String, i64, i64) = (r.get(0)?, r.get(1)?, r.get(2)?);
        let grupos = grupos_de(bd, dueno)?;
        if !protegido(&id)? && !activas.iter().any(|x| x.cubre(&id, dueno, &grupos)) {
            res.push(id);
            falta -= ram;
        }
    }
    Ok((cuando, res))
}

/// Lo que impide tener este escritorio encendido hasta «hasta» sin quitar sitio a lo que viene: una clase
/// o una reserva de otros. `arranques` son los que iniciará un horario, con su hora.
pub(super) fn sin_sitio(
    bd: &Connection,
    id: &str,
    t: f64,
    hasta: f64,
    arranques: &[(f64, Vec<String>)],
) -> Result<Option<String>, Error> {
    let max = encendido::memoria()?;
    // La suya obligatoria se termina antes.
    let propia: Option<(String, f64)> = bd
        .query_row(
            "SELECT r.nombre,u.hasta FROM usa u JOIN recursos r ON r.id=u.recurso AND r.obligatoria=1
            WHERE u.escritorio=? AND u.hasta>0 AND u.hasta<? ORDER BY u.hasta LIMIT 1",
            params![id, hasta],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?;
    if let Some((nombre, fin)) = propia {
        return Ok(Some(format!(
            "Tu reserva de «{nombre}» termina a las {}.",
            fecha(fin)?.format("%H:%M")
        )));
    }
    let recursos = bd
        .prepare("SELECT r.id,r.nombre,r.unidades FROM recursos r JOIN usa u ON u.recurso=r.id WHERE u.escritorio=?
            UNION ALL SELECT id,nombre,unidades FROM recursos WHERE id='memoria' AND activo=1")?
        .query_map([id], |f| {
            Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?, f.get::<_, i64>(2)?))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (recurso, nombre, unidades) in recursos {
        let memoria = recurso == "memoria";
        let margen = if memoria { MARGEN } else { 0. };
        let capacidad = if memoria { max } else { unidades };
        // Los momentos en que empieza algo, y ahora, por si hay una clase que aún no ha entrado.
        let mut momentos = vec![t];
        momentos.extend(
            leer(bd, &recurso, t, hasta + margen)?
                .iter()
                .map(|x| x.inicio - margen)
                .filter(|x| *x > t && *x < hasta),
        );
        if memoria {
            momentos.extend(arranques.iter().map(|x| x.0));
        }
        momentos.sort_by(f64::total_cmp);
        for m in momentos {
            let mut reservas = leer(bd, &recurso, m, hasta + margen)?;
            let mut activas = reservas
                .iter_mut()
                .filter(|x| x.inicio <= m + margen)
                .collect::<Vec<_>>();
            activas.sort_by_key(|x| x.grupo);
            let mut uso = repartir(bd, &recurso, id, &mut activas)?;
            let mut viene: i64 = activas.iter().map(|x| x.queda).sum();
            if memoria {
                let mut otros = BTreeSet::new();
                for (_, l) in arranques.iter().filter(|x| x.0 <= m) {
                    otros.extend(l.iter().filter(|x| *x != id));
                }
                for otro in otros {
                    viene += bd
                        .query_row(
                            "SELECT ram FROM escritorios WHERE id=? AND estado IN('apagado','error')",
                            [otro],
                            |f| f.get::<_, i64>(0),
                        )
                        .optional()?
                        .unwrap_or(0);
                }
                uso += bd.query_row(
                    "SELECT coalesce(sum(ram),0) FROM escritorios WHERE id=? AND estado IN('arrancando','listo','apagando','guardando')",
                    [id],
                    |f| f.get::<_, i64>(0),
                )?;
            } else {
                uso += 1;
            }
            if viene > 0 && uso + viene > capacidad {
                let que = if memoria {
                    "No queda memoria para lo que viene".to_owned()
                } else {
                    format!("«{nombre}» está reservado para otros")
                };
                return Ok(Some(format!(
                    "{que}: a las {} hace falta su sitio.",
                    fecha((m + margen).min(hasta))?.format("%H:%M")
                )));
            }
        }
    }
    Ok(None)
}
