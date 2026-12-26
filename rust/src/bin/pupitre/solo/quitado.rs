//! Quien pierde una plantilla, un medio, una red o un recurso se entera: un solo aviso por persona y operación.
//! Se apunta con el propio cambio: si se deshace, no hay aviso. A quien lo quita no se le dice.
use super::*;
use std::collections::{BTreeMap, BTreeSet};

pub(super) struct Cosa<'a> {
    pub(super) tipo: &'static str,
    pub(super) id: &'a str,
    pub(super) nombre: &'a str,
    pub(super) dueno: Option<i64>,
}

#[derive(Default)]
pub(super) struct Cambia {
    /// Quiénes la tenían antes: ver `tienen`.
    pub(super) antes: BTreeSet<i64>,
    pub(super) borrada: bool,
    /// Los escritorios de cada cual a los que les afecta, con su nombre.
    pub(super) suyos: BTreeMap<i64, Vec<String>>,
    /// A quienes la misma operación ya ha avisado.
    pub(super) avisados: BTreeSet<i64>,
}

/// Su dueño y aquellos con quienes se comparte. Administración lo ve todo de todos modos: no cuenta.
pub(super) fn tienen(bd: &Connection, cosa: &Cosa) -> rusqlite::Result<BTreeSet<i64>> {
    let gente = bd
        .prepare("SELECT id,rol,categoria FROM personas WHERE activa=1")?
        .query_map([], |f| {
            Ok((
                f.get::<_, i64>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, String>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = BTreeSet::new();
    for (id, rol, categoria) in gente {
        let Ok(rol) = serde_json::from_value::<Rol>(json!(rol)) else {
            continue;
        };
        let p = Persona { id, categoria, rol };
        if cosa.dueno == Some(id)
            || rol != Rol::Admin && p.accesible(bd, cosa.tipo, cosa.id, None)?
        {
            res.insert(id);
        }
    }
    Ok(res)
}

/// La consulta da dueño y nombre de cada escritorio.
pub(super) fn escritorios(
    bd: &Connection,
    sql: &str,
    p: impl rusqlite::Params,
) -> rusqlite::Result<BTreeMap<i64, Vec<String>>> {
    let mut res = BTreeMap::<i64, Vec<String>>::new();
    for x in bd
        .prepare(sql)?
        .query_map(p, |f| Ok((f.get::<_, i64>(0)?, f.get::<_, String>(1)?)))?
    {
        let (dueno, nombre) = x?;
        res.entry(dueno).or_default().push(nombre);
    }
    Ok(res)
}

/// «a», «a» y «b», «a», «b» y «c».
fn lista(l: &[String]) -> String {
    let mut x = l.iter().map(|n| format!("«{n}»")).collect::<Vec<_>>();
    let ultimo = x.pop().unwrap_or_default();
    if x.is_empty() {
        ultimo
    } else {
        format!("{} y {ultimo}", x.join(", "))
    }
}

/// `perdida`: la tenía y ya no. Sin eso no se nombra lo que quizá nunca vio; una red sí, que sus escritorios la llevan puesta.
fn texto(cosa: &Cosa, borrada: bool, perdida: bool, suyos: &[String]) -> String {
    let (la, un) = match cosa.tipo {
        "plantilla" => ("la plantilla", "una plantilla"),
        "red" => ("la red", "una red"),
        "medio" => ("el medio", "un medio"),
        _ => ("el recurso", "un recurso"),
    };
    let nombre = cosa.nombre;
    let pide = "Si te hace falta, pídelo a quien lo gestiona.";
    let (l, varios) = (lista(suyos), suyos.len() > 1);
    // Una red del centro que se deja de compartir no se desconecta hasta el siguiente inicio.
    if !borrada && !suyos.is_empty() {
        let n = if varios { "n" } else { "" };
        return format!(
            "Desde el próximo inicio, {l} no se conectará{n} a la red «{nombre}»: ya no se comparte contigo. {pide}"
        );
    }
    let cabeza = if !borrada {
        format!("Ya no puedes usar {la} «{nombre}»: ha cambiado con quién se comparte.")
    } else if perdida {
        format!("Se ha eliminado {la} «{nombre}», que podías usar.")
    } else if cosa.tipo == "red" {
        format!("Se ha eliminado la red «{nombre}».")
    } else {
        format!("Se ha eliminado {un}.")
    };
    if suyos.is_empty() {
        return format!("{cabeza} {pide}");
    }
    let n = if varios { "n" } else { "" };
    match cosa.tipo {
        "plantilla" => {
            let (tus, ellos) = if varios {
                ("tus escritorios", "de ellos")
            } else {
                ("tu escritorio", "de él")
            };
            format!(
                "{cabeza} Con ella se ha{n} eliminado {tus} {l}. Si necesitas algo {ellos}, pídelo cuanto antes: puede que aún esté en la papelera."
            )
        }
        "red" => format!("{cabeza} {l} ya no está{n} en ella. {pide}"),
        "medio" => format!("{cabeza} {l} se ha{n} quedado sin él. {pide}"),
        _ => format!("{cabeza} {l} ya no lo tendrá{n}. {pide}"),
    }
}

/// Se llama con el cambio ya hecho, dentro de su misma transacción.
pub(super) fn avisar(c: &Contexto<'_>, cosa: &Cosa, x: Cambia) -> rusqlite::Result<()> {
    let ahora = if x.borrada {
        BTreeSet::new()
    } else {
        tienen(c.bd, cosa)?
    };
    let perdida = x.antes.difference(&ahora).copied().collect::<BTreeSet<_>>();
    // Viendo el portal como otra persona, quien lo hace es administración.
    let actor: i64 = c.bd.query_row(
        "SELECT coalesce((SELECT admin FROM suplencias WHERE huella=?),?)",
        params![c.huella, c.persona.id],
        |f| f.get(0),
    )?;
    let correo = sesion::ajuste(c.bd, "correo")
        .is_ok_and(|v| v["servidor"].as_str().is_some_and(|s| !s.is_empty()));
    let gente = perdida
        .iter()
        .chain(x.suyos.keys())
        .copied()
        .collect::<BTreeSet<_>>();
    for persona in gente {
        if persona == actor || x.avisados.contains(&persona) {
            continue;
        }
        let suyos = x.suyos.get(&persona).map_or(&[][..], Vec::as_slice);
        let t = texto(cosa, x.borrada, perdida.contains(&persona), suyos);
        c.bd.execute(
            "INSERT INTO recados(persona,cuando,texto) VALUES(?,?,?)",
            params![persona, c.ahora, t],
        )?;
        if correo {
            c.bd.execute(
                "INSERT INTO correos_quitado(persona,cuando,texto)
                 SELECT id,?2,?3 FROM personas WHERE id=?1 AND correo<>'' AND activa=1 AND avisos=1",
                params![persona, c.ahora, t],
            )?;
        }
    }
    Ok(())
}
