//! Fichas y permisos de las entradas cuando no hay servicios de invitado.
use super::*;
use rusqlite::{OptionalExtension, params_from_iter, types::Value as Dato};
use sesion::consultas::gobierna;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["entradas", "companeros"]) => {
            Some(Ruta::nueva(Rol::Alumno, companeros))
        }
        (&Method::GET | &Method::HEAD, ["entradas", id]) if !id.is_empty() && *id != "clase" => {
            Some(Ruta::nueva(Rol::Alumno, ficha))
        }
        (&Method::GET, ["entradas", id, "puertos"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, puertos))
        }
        (&Method::HEAD, ["entradas", id, "puertos"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, puertos_head))
        }
        _ => None,
    }
}

pub(super) fn alcance(c: &Contexto<'_>) -> (String, Vec<Dato>) {
    alcance_persona(c.persona)
}

pub(super) fn alcance_persona(p: &Persona) -> (String, Vec<Dato>) {
    let (mut donde, mut args) = p.alcance("p");
    if p.rol == Rol::Docente {
        donde = format!("({donde} OR e.despliegue IN (
            SELECT id FROM despliegues WHERE dueno=? UNION SELECT despliegue FROM codocentes WHERE persona=?
        ))");
        args.extend([Dato::Integer(p.id), Dato::Integer(p.id)]);
    }
    (donde, args)
}

pub(super) fn visible(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    let p = c.persona;
    let (donde, mut args) = alcance(c);
    args.insert(0, Dato::Text(id.to_owned()));
    let Some((dueno, despliegue)) =
        c.bd.query_row(
            &format!(
                "SELECT e.dueno,e.despliegue FROM escritorios e JOIN personas p ON p.id=e.dueno
                 WHERE e.id=? AND e.estado<>'papelera' AND {donde}"
            ),
            params_from_iter(args),
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?)),
        )
        .optional()?
    else {
        return Ok(false);
    };
    if dueno == p.id
        && let Some(d) = despliegue.as_deref().filter(|d| !d.is_empty())
        && gobierna(c.bd, p, d)? == Some(false)
    {
        return Ok(!c.bd.prepare(
            "SELECT 1 FROM escritorios e WHERE e.id=?1 AND (
                EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND d.visible=0)
                OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)
            )",
        )?.exists([id])?);
    }
    Ok(true)
}

fn comprobar(c: &Contexto<'_>, ver: bool) -> Result<Option<Cambio>, Error> {
    let id = c.camino[1];
    if !visible(c, id)? {
        return Ok(Some(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Ese escritorio no existe.",
        )));
    }
    escritorios::limite_examen(c, id, if ver { "ver" } else { "cambiar" })
}

fn ficha(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(fallo) = comprobar(c, true)? {
        return Ok(fallo);
    }
    let (nombre, persona, dueno, estado, compartida, suplente) = c.bd.query_row(
        "SELECT e.nombre,p.nombre,e.dueno,e.estado,w.puerto,
         EXISTS(SELECT 1 FROM suplencias WHERE huella=?2)
         FROM escritorios e JOIN personas p ON p.id=e.dueno
         LEFT JOIN web_compartida w ON w.escritorio=e.id WHERE e.id=?1",
        params![c.camino[1], c.huella],
        |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, Option<i64>>(4)?,
                r.get::<_, bool>(5)?,
            ))
        },
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "nombre": nombre, "persona": persona, "propio": dueno == c.persona.id && !suplente,
            "estado": estado, "web": false, "compartida": compartida
        }),
        None,
    ))
}

fn puertos(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    puertos_con_permiso(c, true)
}

fn puertos_head(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    puertos_con_permiso(c, false)
}

fn puertos_con_permiso(c: &Contexto<'_>, ver: bool) -> Result<Cambio, Error> {
    Ok(comprobar(c, ver)?.unwrap_or_else(|| {
        Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Aquí no se puede entrar así. Pídeselo a tu docente.",
        )
    }))
}

fn companeros(_: &mut Contexto<'_>) -> Result<Cambio, Error> {
    Ok(Cambio::json(StatusCode::OK, json!([]), None))
}
