//! Seguir un rato más cuando una regla va a parar un escritorio.
//!
//! Lo que puede hacer quien lo usa lo dicen las reglas: cuántos minutos y cuántas veces cada vez que se
//! enciende. Sin ninguna regla que hable de prórrogas sigue lo de siempre: con el tiempo máximo alarga el
//! personal y, por falta de uso, basta con decir que se está usando. Nunca se alarga por encima de un
//! horario que lo apague, de una reserva de otros o de la memoria que va a hacer falta.
use super::*;
use chrono::{Local, TimeZone};
use pupitre::horarios::instante;
use sesion::consultas::horarios_de;

/// Los minutos de la prórroga del personal, cuando no hay regla.
const DE_SIEMPRE: i64 = 30;

/// Qué se puede hacer con el aviso.
pub(in crate::solo) enum Que {
    /// Solo dice que lo está usando: no alarga nada.
    Usando,
    /// Alarga esos minutos. Las de una regla se cuentan.
    Alargar { minutos: i64, contar: bool },
    /// No se puede, y por qué.
    No(StatusCode, String),
}

impl Que {
    pub(in crate::solo) fn boton(&self) -> Option<String> {
        match self {
            Self::Usando => Some("Seguir usándolo".into()),
            Self::Alargar {
                minutos,
                contar: true,
            } => Some(format!("Seguir {minutos} minutos más")),
            Self::Alargar { minutos, .. } => Some(format!("Dar {minutos} minutos más")),
            Self::No(..) => None,
        }
    }
    pub(in crate::solo) fn motivo(&self) -> Option<&str> {
        match self {
            Self::No(_, m) => Some(m),
            _ => None,
        }
    }
}

/// Las prórrogas que lleva desde que se encendió.
fn usadas(bd: &Connection, id: &str) -> rusqlite::Result<i64> {
    Ok(bd
        .query_row(
            "SELECT u.veces FROM apagado_prorrogadas u JOIN escritorios e ON e.id=u.escritorio AND e.encendido IS u.encendido
             WHERE u.escritorio=?",
            [id],
            |f| f.get(0),
        )
        .optional()?
        .unwrap_or(0))
}

/// Lo que no deja alargarlo hasta esa hora.
fn estorbo(bd: &Connection, id: &str, ahora: f64, hasta: f64) -> Result<Option<String>, Error> {
    let local = |t: f64| {
        Local
            .timestamp_opt(t as i64, 0)
            .earliest()
            .map(|d| d.naive_local())
            .ok_or("Fecha no válida.")
    };
    let (desde, fin) = (local(ahora)?, local(hasta)?);
    let h = horarios_de(bd);
    if let Some((t, nombre)) = h
        .cierra(id, desde, fin)
        .map_err(|_| "No se han podido leer los horarios.")?
    {
        return Ok(Some(format!(
            "El horario «{nombre}» lo apaga a las {}.",
            t.format("%H:%M")
        )));
    }
    // Con arranque por tandas un horario empieza unos minutos antes de su hora: 15 como mucho.
    let mut arranques = vec![];
    for (t, horario, l) in h
        .encendidos(desde, local(hasta + 900.)?)
        .map_err(|_| "No se han podido leer los horarios.")?
    {
        let Some(t) = instante(t) else { continue };
        let antes = tandas::pedido(bd, "horario", horario)?.unwrap_or(0);
        let t = (t - antes * 60) as f64;
        if t <= hasta {
            arranques.push((t, l));
        }
    }
    // La memoria, las reservas y lo que viene que se miran son del principal: en otro servidor no dicen nada.
    if nodos::de(bd, id)?.is_some() {
        return Ok(None);
    }
    // Y lo que ya espera su turno en una tanda abierta va a arrancar en cuanto pueda.
    let esperan = bd
        .prepare("SELECT p.escritorio FROM tanda_puestos p JOIN tandas t ON t.id=p.tanda WHERE t.cerrada=0 AND p.hecho=0")?
        .query_map([], |f| f.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    arranques.push((ahora, esperan));
    reservas::sin_sitio(bd, id, ahora, hasta, &arranques)
}

/// Lo que puede hacer esta persona con un escritorio que se va a parar a las `fin`.
pub(in crate::solo) fn que(
    bd: &Connection,
    p: &Persona,
    id: &str,
    (fin, tiempo): (f64, bool),
    ahora: f64,
) -> Result<Que, Error> {
    let (d, _) = reglas::dueno(bd, id)?;
    let regla = reglas::Reglas::leer(bd)?.prorroga(bd, &d)?;
    let (minutos, contar) = match regla {
        // La regla es para quien lo usa. El personal sigue pudiendo dar tiempo a los suyos.
        Some((minutos, veces)) if d.persona == p.id => {
            if minutos == 0 {
                return Ok(Que::No(
                    StatusCode::FORBIDDEN,
                    "Las reglas de apagado no dejan prorrogarlo.".into(),
                ));
            }
            if usadas(bd, id)? >= veces {
                let s = if veces == 1 { "vez" } else { "veces" };
                return Ok(Que::No(
                    StatusCode::CONFLICT,
                    format!("Ya lo has prorrogado {veces} {s}, que es lo que se puede."),
                ));
            }
            (minutos, true)
        }
        _ if !tiempo => return Ok(Que::Usando),
        _ if !p.al_menos(Rol::Docente) => {
            return Ok(Que::No(
                StatusCode::FORBIDDEN,
                "Ha llegado al tiempo máximo. Pide más a tu docente.".into(),
            ));
        }
        _ => (DE_SIEMPRE, false),
    };
    Ok(match estorbo(bd, id, ahora, fin + minutos as f64 * 60.)? {
        Some(m) => Que::No(StatusCode::CONFLICT, m),
        None => Que::Alargar { minutos, contar },
    })
}

/// Apunta la prórroga. La hora nueva se guarda con el escritorio y sobrevive a un reinicio del portal.
pub(super) fn alargar(bd: &Connection, id: &str, hasta: f64, contar: bool) -> rusqlite::Result<()> {
    bd.execute(
        "UPDATE escritorios SET prorroga=? WHERE id=?",
        params![hasta as i64, id],
    )?;
    if contar {
        let veces = usadas(bd, id)? + 1;
        bd.execute(
            "INSERT OR REPLACE INTO apagado_prorrogadas SELECT id,encendido,? FROM escritorios WHERE id=?",
            params![veces, id],
        )?;
    }
    Ok(())
}
