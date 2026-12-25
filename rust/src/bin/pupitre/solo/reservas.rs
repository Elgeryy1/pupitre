//! Al iniciar, una asignación individual se descuenta antes que la del grupo.
use super::*;
use chrono::{Datelike, Local, TimeZone};
use rusqlite::OptionalExtension;

use pupitre::permisos::grupos_de;
use std::collections::BTreeSet;

/// La memoria de una clase se aparta un poco antes, para que pueda ir arrancando.
const MARGEN: f64 = 900.;
const GRACIA: f64 = 90.;
/// Una reserva para un despliegue es de grupo, con esto delante de su identificador. La barra la separa como un grupo.
pub(super) const DESPLIEGUE: &str = "despliegue:/";

/// Los grupos de quien lo tiene y, si es de un despliegue, el suyo.
fn etiquetas(bd: &Connection, id: &str, dueno: i64) -> rusqlite::Result<BTreeSet<String>> {
    let mut g = grupos_de(bd, dueno)?;
    let suyo: Option<String> = bd
        .query_row("SELECT despliegue FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })
        .optional()?
        .flatten();
    g.extend(
        suyo.filter(|d| !d.is_empty())
            .map(|d| format!("{DESPLIEGUE}{d}")),
    );
    Ok(g)
}

pub(super) struct Reserva {
    pub(super) id: i64,
    pub(super) persona: i64,
    pub(super) grupo: bool,
    pub(super) objeto: String,
    pub(super) inicio: f64,
    pub(super) fin: f64,
    pub(super) unidades: i64,
    /// Lo que aún no ha gastado nadie.
    pub(super) queda: i64,
}

impl Reserva {
    fn cubre(&self, id: &str, dueno: i64, grupos: &BTreeSet<String>) -> bool {
        if self.grupo {
            // La de un grupo sirve también para los de quien la hizo; la de un despliegue, solo para él.
            self.persona == dueno && !self.objeto.starts_with(DESPLIEGUE)
                || grupos.contains(&self.objeto)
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
    // La gráfica la tiene quien la tiene puesta, no quien la acaba de marcar estando ya en marcha.
    let sql = if recurso == graficas::RECURSO {
        "SELECT e.id,e.dueno,1 FROM escritorios e JOIN graficas_puestas g ON g.escritorio=e.id WHERE e.id<>?1 AND ?2='tarjeta' AND e.estado IN('arrancando','listo','apagando')"
    } else if memoria {
        // La memoria que se reserva es la del principal.
        "SELECT id,dueno,ram+iif(ram<1024,64,0) FROM escritorios WHERE id<>?1 AND estado IN('arrancando','listo','apagando','guardando','suspendiendo') AND id NOT IN (SELECT escritorio FROM nodo_escritorios)"
    } else {
        "SELECT e.id,e.dueno,1 FROM escritorios e JOIN usa u ON u.escritorio=e.id WHERE e.id<>?1 AND u.recurso=?2 AND e.estado IN('arrancando','listo','apagando','suspendiendo')"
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
        cubrir(bd, &e, p, gasto, activas)?;
    }
    Ok(total)
}

/// Si cabe entero en una de las reservas, lo gasta de ella.
pub(super) fn cubrir(
    bd: &Connection,
    id: &str,
    dueno: i64,
    gasto: i64,
    activas: &mut [&mut Reserva],
) -> rusqlite::Result<bool> {
    if activas.is_empty() {
        return Ok(false);
    }
    let grupos = etiquetas(bd, id, dueno)?;
    let suya = activas
        .iter_mut()
        .find(|x| x.queda >= gasto && x.cubre(id, dueno, &grupos));
    Ok(suya.map(|x| x.queda -= gasto).is_some())
}

pub(super) fn leer(
    bd: &Connection,
    recurso: &str,
    t: f64,
    tope: f64,
) -> rusqlite::Result<Vec<Reserva>> {
    bd.prepare("SELECT persona,ambito='grupo',objeto,inicio,fin,unidades,id FROM reservas WHERE recurso=? AND fin>? AND inicio<? ORDER BY inicio,id")?
        .query_map(params![recurso,t,tope],|r|Ok(Reserva{persona:r.get(0)?,grupo:r.get(1)?,objeto:r.get(2)?,inicio:r.get(3)?,fin:r.get(4)?,unidades:r.get(5)?,queda:r.get(5)?,id:r.get(6)?}))?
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
    let grupos = etiquetas(bd, id, dueno)?;
    let mut consulta=bd.prepare("SELECT r.id,r.nombre,r.activo,r.obligatoria,r.unidades FROM recursos r JOIN usa u ON u.recurso=r.id WHERE u.escritorio=?1
        UNION ALL SELECT id,nombre,activo,obligatoria,unidades FROM recursos WHERE id='memoria' AND activo=1 AND ?1 NOT IN (SELECT escritorio FROM nodo_escritorios)")?;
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
        let tarjeta = recurso == graficas::RECURSO;
        if tarjeta && let Some(m) = graficas::vetado(bd, dueno)? {
            return Ok(Some(m));
        }
        let (gasto, capacidad, margen) = if memoria {
            (ram, max, MARGEN)
        } else if tarjeta {
            (1, graficas::cedibles().len() as i64, 0.)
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
                if tarjeta {
                    let reservada = activas
                        .iter()
                        .filter(|x| x.queda > 0)
                        .map(|x| x.fin)
                        .reduce(f64::min);
                    return Ok(Some(graficas::ocupada(bd, id, t, capacidad, reservada)?));
                }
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
        JOIN escritorios e ON e.id=u.escritorio WHERE u.hasta>0 AND r.obligatoria=1 AND r.id<>'tarjeta' AND e.estado IN('arrancando','listo')",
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
        let grupos = etiquetas(bd, &id, dueno)?;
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

/// Las gráficas. Quien arrancó con reserva se para al acabarla, como con lo demás. Quien no, sigue hasta que la
/// tarjeta que tiene esté reservada por otra persona. En los dos casos `usa.hasta` dice cuándo, y se avisa antes.
/// Cada una, con la causa que se apunta y el aviso que se le deja.
pub(super) fn vencidas(
    bd: &Connection,
    t: f64,
) -> Result<Vec<(String, &'static str, &'static str)>, Error> {
    struct Puesta {
        id: String,
        dueno: i64,
        hasta: f64,
        reserva: bool,
        nuevo: f64,
    }
    let mut puestas = bd
        .prepare(
            "SELECT e.id,e.dueno,u.hasta,g.reserva FROM graficas_puestas g JOIN escritorios e ON e.id=g.escritorio
            JOIN usa u ON u.escritorio=e.id AND u.recurso='tarjeta' WHERE e.estado IN('arrancando','listo') ORDER BY e.encendido,e.id",
        )?
        .query_map([], |r| {
            Ok(Puesta {
                id: r.get(0)?,
                dueno: r.get(1)?,
                hasta: r.get(2)?,
                reserva: r.get(3)?,
                nuevo: 0.,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if puestas.is_empty() {
        return Ok(vec![]);
    }
    let reservas = leer(bd, graficas::RECURSO, t, t + 2. * 86400.)?;
    let capacidad = graficas::cedibles().len() as i64;
    let mut res = vec![];
    let mut grupos = vec![];
    for x in &mut puestas {
        let suyos = grupos_de(bd, x.dueno)?;
        let fin = seguido(&reservas, t, |r| r.cubre(&x.id, x.dueno, &suyos));
        if fin > 0. {
            (x.reserva, x.nuevo) = (true, fin);
        } else if x.reserva {
            // La han anulado: desde ahora cuenta el margen.
            x.nuevo = x.hasta.min(t);
            if t > x.nuevo + GRACIA {
                res.push((
                    x.id.clone(),
                    "reserva",
                    "Ha terminado la reserva de la gráfica.",
                ));
            }
        }
        grupos.push(suyos);
    }
    // Las libres de reserva: la última en empezar es la primera en dejar sitio.
    for cuando in reservas.iter().map(|r| r.inicio) {
        let activas = reservas
            .iter()
            .filter(|r| r.inicio <= cuando && cuando < r.fin)
            .collect::<Vec<_>>();
        let mut queda = activas.iter().map(|r| r.queda).collect::<Vec<_>>();
        let apartado: i64 = queda.iter().sum();
        let mut sin = vec![];
        for (n, x) in puestas.iter().enumerate() {
            let suya = activas
                .iter()
                .zip(&mut queda)
                .find(|(r, q)| **q > 0 && r.cubre(&x.id, x.dueno, &grupos[n]));
            match suya {
                Some((_, q)) => *q -= 1,
                None if !x.reserva && x.nuevo == 0. => sin.push(n),
                None => {}
            }
        }
        let sobran = (apartado + sin.len() as i64 - capacidad).clamp(0, sin.len() as i64);
        for n in sin.into_iter().rev().take(sobran as usize) {
            puestas[n].nuevo = cuando;
        }
    }
    for x in puestas {
        if !x.reserva && x.nuevo > 0. && t > x.nuevo + GRACIA {
            res.push((
                x.id.clone(),
                "grafica",
                "La gráfica está reservada por otra persona.",
            ));
        }
        if x.nuevo != x.hasta {
            bd.execute(
                "UPDATE usa SET hasta=? WHERE escritorio=? AND recurso='tarjeta'",
                params![x.nuevo, x.id],
            )?;
        }
        bd.execute(
            "UPDATE graficas_puestas SET reserva=? WHERE escritorio=?",
            params![x.reserva, x.id],
        )?;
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
        &format!(
            "SELECT coalesce(sum{},0) FROM escritorios WHERE estado IN('apagando','guardando','suspendiendo') AND {}",
            minimas::COSTE,
            nodos::AQUI
        ),
        [],
        |r| r.get(0),
    )?;
    let mut falta =
        total - yendose + activas.iter().map(|x| x.queda).sum::<i64>() - encendido::memoria()?;
    let mut res = vec![];
    let mut consulta = bd.prepare("SELECT id,ram,dueno FROM escritorios WHERE estado IN('listo','arrancando') AND id NOT IN (SELECT escritorio FROM nodo_escritorios) ORDER BY coalesce(visto,0)")?;
    let mut filas = consulta.query([])?;
    while let Some(r) = filas.next()? {
        if falta <= 0 {
            break;
        }
        let (id, ram, dueno): (String, i64, i64) = (r.get(0)?, r.get(1)?, r.get(2)?);
        let grupos = etiquetas(bd, &id, dueno)?;
        if !protegido(&id)? && !activas.iter().any(|x| x.cubre(&id, dueno, &grupos)) {
            res.push(id);
            falta -= minimas::coste(ram);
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
    // La suya obligatoria se termina antes. La de la gráfica dice además cuándo la va a dejar quien la tiene puesta.
    let propia: Option<(String, f64, bool)> = bd
        .query_row(
            "SELECT r.nombre,u.hasta,r.id=?3 AND NOT coalesce(g.reserva,0) FROM usa u JOIN recursos r ON r.id=u.recurso
            LEFT JOIN graficas_puestas g ON g.escritorio=u.escritorio
            WHERE u.escritorio=?1 AND u.hasta>0 AND u.hasta<?2 AND (r.obligatoria=1 AND r.id<>?3 OR r.id=?3 AND g.escritorio IS NOT NULL)
            ORDER BY u.hasta LIMIT 1",
            params![id, hasta, graficas::RECURSO],
            |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
        )
        .optional()?;
    if let Some((nombre, fin, ajena)) = propia {
        let hora = fecha(fin)?.format("%H:%M");
        return Ok(Some(if ajena {
            format!("La gráfica está reservada por otra persona desde las {hora}.")
        } else {
            format!("Tu reserva de «{nombre}» termina a las {hora}.")
        }));
    }
    let (dueno, ram): (i64, i64) =
        bd.query_row("SELECT dueno,ram FROM escritorios WHERE id=?", [id], |f| {
            Ok((f.get(0)?, f.get(1)?))
        })?;
    let recursos = bd
        .prepare("SELECT r.id,r.nombre,r.unidades FROM recursos r JOIN usa u ON u.recurso=r.id WHERE u.escritorio=?
            UNION ALL SELECT id,nombre,unidades FROM recursos WHERE id='memoria' AND activo=1")?
        .query_map([id], |f| {
            Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?, f.get::<_, i64>(2)?))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (recurso, nombre, unidades) in recursos {
        // La gráfica ya está mirada: «hasta» sale del mismo reparto que la va a parar.
        if recurso == graficas::RECURSO {
            continue;
        }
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
            momentos.extend(arranques.iter().map(|x| x.0.max(t)));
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
            // Lo suyo sale primero de una reserva que lo cubra: no se cuenta dos veces.
            let suyo = if memoria { minimas::coste(ram) } else { 1 };
            cubrir(bd, id, dueno, suyo, &mut activas)?;
            uso += suyo;
            let mut viene: i64 = activas.iter().map(|x| x.queda).sum();
            if memoria {
                let mut otros = BTreeSet::new();
                for (_, l) in arranques.iter().filter(|x| x.0 <= m) {
                    otros.extend(l.iter().filter(|x| *x != id));
                }
                for otro in otros {
                    viene += bd
                        .query_row(
                            &format!(
                                "SELECT {} FROM escritorios WHERE id=? AND estado IN('apagado','error','suspendido') AND {}",
                                minimas::COSTE,
                                nodos::AQUI
                            ),
                            [otro],
                            |f| f.get::<_, i64>(0),
                        )
                        .optional()?
                        .unwrap_or(0);
                }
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
